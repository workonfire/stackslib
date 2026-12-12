import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from stackslib.game import Player
from stackslib.rules import DEFAULT_RULES, normalize_rules, parse_rules_input
from stackslib.exceptions import InvalidRulesError
from stackslib.server import Room, UnoServer


class RecordingWebSocket:
    def __init__(self, incoming_messages: list[str] | None = None):
        self.messages = []
        self.closed = False
        self._incoming = list(incoming_messages or [])

    async def send(self, message):
        self.messages.append(json.loads(message))

    async def recv(self):
        if not self._incoming:
            raise EOFError("No more messages")
        return self._incoming.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._incoming:
            raise StopAsyncIteration
        return self._incoming.pop(0)

    async def close(self):
        self.closed = True


class PerRoomRulesTest(unittest.TestCase):
    def test_normalize_rules_with_base_preserves_base_defaults(self):
        server_defaults = normalize_rules({'starting_cards': 5, 'allow_pass': False})
        room_rules = normalize_rules({'draw_card_queuing': True}, base=server_defaults)

        self.assertEqual(room_rules['starting_cards'], 5)
        self.assertFalse(room_rules['allow_pass'])
        self.assertTrue(room_rules['draw_card_queuing'])
        self.assertEqual(room_rules['card_stacking'], DEFAULT_RULES['card_stacking'])

    def test_parse_rules_input_accepts_dict_and_json_string_but_not_file_paths(self):
        base = normalize_rules({'starting_cards': 6})

        from_dict = parse_rules_input({'allow_pass': False}, base=base)
        self.assertEqual(from_dict['starting_cards'], 6)
        self.assertFalse(from_dict['allow_pass'])

        from_str = parse_rules_input('{"draw_card_stacking": true}', base=base)
        self.assertEqual(from_str['starting_cards'], 6)
        self.assertTrue(from_str['draw_card_stacking'])

        with tempfile.TemporaryDirectory() as tmpdir:
            rules_file = Path(tmpdir) / 'rules.json'
            rules_file.write_text(json.dumps({'starting_cards': 4}), encoding='utf-8')
            with self.assertRaises(InvalidRulesError):
                parse_rules_input(str(rules_file), base=base)

    def test_rooms_inherit_server_defaults_and_can_override_independently_on_join(self):
        server_defaults = {'starting_cards': 4, 'allow_pass': False, 'draw_card_queuing': True}
        server = UnoServer(server_defaults)

        ws_room_a = RecordingWebSocket([
            json.dumps({
                'action': 'join',
                'room': 'room-a',
                'name': 'alice',
                'rules': {'allow_pass': True, 'starting_cards': 9},
            }),
        ])
        ws_room_b = RecordingWebSocket([
            json.dumps({
                'action': 'join',
                'room': 'room-b',
                'name': 'bob',
            }),
        ])

        async def run():
            await server.handler(ws_room_a)
            await server.handler(ws_room_b)

        asyncio.run(run())

        lobby_a = [msg for msg in ws_room_a.messages if msg.get('type') == 'lobby'][0]
        lobby_b = [msg for msg in ws_room_b.messages if msg.get('type') == 'lobby'][0]

        # room-a overrode allow_pass and starting_cards, inherited draw_card_queuing from server defaults
        self.assertTrue(lobby_a['rules']['allow_pass'])
        self.assertEqual(lobby_a['rules']['starting_cards'], 9)
        self.assertTrue(lobby_a['rules']['draw_card_queuing'])

        # room-b inherited unmodified server defaults
        self.assertEqual(lobby_b['rules'], server.default_rules)
        self.assertFalse(lobby_b['rules']['allow_pass'])
        self.assertEqual(lobby_b['rules']['starting_cards'], 4)

    def test_joining_existing_room_does_not_overwrite_room_rules(self):
        server = UnoServer({'starting_cards': 7, 'allow_pass': True})
        room = Room("room-a", normalize_rules({'starting_cards': 5, 'allow_pass': False}))
        alice_socket = RecordingWebSocket()
        room.add_player("alice", alice_socket)
        server.rooms["room-a"] = room

        bob_socket = RecordingWebSocket([
            json.dumps({
                'action': 'join',
                'room': 'room-a',
                'name': 'bob',
                'rules': {'starting_cards': 10, 'allow_pass': True},
            }),
        ])

        asyncio.run(server.handler(bob_socket))

        self.assertEqual(room.rules['starting_cards'], 5)
        self.assertFalse(room.rules['allow_pass'])

    def test_invalid_rules_on_join_returns_error_without_creating_room(self):
        server = UnoServer({'starting_cards': 7})
        ws = RecordingWebSocket([
            json.dumps({
                'action': 'join',
                'room': 'bad-room',
                'name': 'alice',
                'rules': {'starting_cards': 1},
            }),
        ])

        asyncio.run(server.handler(ws))

        self.assertNotIn('bad-room', server.rooms)
        self.assertEqual(ws.messages[0]['type'], 'error')

    def test_set_rules_and_reset_rules_only_affect_target_room(self):
        server = UnoServer({'starting_cards': 7, 'allow_pass': True, 'draw_card_queuing': False})
        room_a = Room("room-a", server.default_rules.copy())
        room_b = Room("room-b", server.default_rules.copy())
        server.rooms["room-a"] = room_a
        server.rooms["room-b"] = room_b

        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        alice = room_a.add_player("alice", alice_socket)
        room_b.add_player("bob", bob_socket)

        # Update room-a with dict
        asyncio.run(server._handle_message(
            room_a,
            alice,
            json.dumps({'action': 'set_rules', 'rules': {'starting_cards': 3, 'allow_pass': False}}),
        ))
        self.assertEqual(room_a.rules['starting_cards'], 3)
        self.assertFalse(room_a.rules['allow_pass'])
        # room-b and server defaults remain untouched
        self.assertEqual(room_b.rules['starting_cards'], 7)
        self.assertTrue(room_b.rules['allow_pass'])
        self.assertEqual(server.default_rules['starting_cards'], 7)

        # Partial update with JSON string keeps previous custom rules in room-a
        asyncio.run(server._handle_message(
            room_a,
            alice,
            json.dumps({'action': 'set_rules', 'rules': '{"draw_card_queuing": true}'}),
        ))
        self.assertEqual(room_a.rules['starting_cards'], 3)
        self.assertFalse(room_a.rules['allow_pass'])
        self.assertTrue(room_a.rules['draw_card_queuing'])

        last_lobby = [msg for msg in alice_socket.messages if msg.get('type') == 'lobby'][-1]
        self.assertEqual(last_lobby['rules'], room_a.rules)

        # Reset room-a back to server defaults
        asyncio.run(server._handle_message(room_a, alice, '{"action": "reset_rules"}'))
        self.assertEqual(room_a.rules, server.default_rules)

    def test_set_rules_validation_and_blocked_during_active_game(self):
        server = UnoServer({'starting_cards': 4})
        room = Room("room-a", server.default_rules.copy())
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        room.add_player("bob", bob_socket)

        for payload in [
            '{"action": "set_rules"}',
            '{"action": "set_rules", "rules": {"cheats": true}}',
            '{"action": "set_rules", "rules": {"starting_cards": 0}}',
            '{"action": "set_rules", "rules": "not json"}',
        ]:
            alice_socket.messages.clear()
            asyncio.run(server._handle_message(room, alice, payload))
            self.assertEqual(alice_socket.messages[-1]['type'], 'error')

        # Start game — rule changes must be rejected while game is active
        asyncio.run(server._start_game(room))
        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "set_rules", "rules": {"allow_pass": false}}'))
        self.assertEqual(alice_socket.messages[-1], {'type': 'error', 'message': 'This game has already started.'})

        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "reset_rules"}'))
        self.assertEqual(alice_socket.messages[-1], {'type': 'error', 'message': 'This game has already started.'})

        # Once the game finishes, rules can be updated again before starting a new game
        room.game.end()
        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "set_rules", "rules": {"starting_cards": 6}}'))
        self.assertEqual(room.rules['starting_cards'], 6)
        self.assertIsNone(room.game)
        self.assertEqual(alice_socket.messages[-1]['type'], 'lobby')
        self.assertEqual(alice_socket.messages[-1]['rules']['starting_cards'], 6)

    def test_two_rooms_play_games_under_their_own_independent_rules(self):
        server = UnoServer({'starting_cards': 7, 'allow_pass': True})
        room_strict = Room("strict", normalize_rules({'starting_cards': 3, 'allow_pass': False}, base=server.default_rules))
        room_relaxed = Room("relaxed", normalize_rules({'starting_cards': 5, 'allow_pass': True}, base=server.default_rules))

        s_a, s_b = RecordingWebSocket(), RecordingWebSocket()
        p_a = room_strict.add_player("alice", s_a)
        room_strict.add_player("bob", s_b)

        r_c, r_d = RecordingWebSocket(), RecordingWebSocket()
        p_c = room_relaxed.add_player("charlie", r_c)
        room_relaxed.add_player("dave", r_d)

        asyncio.run(server._start_game(room_strict))
        asyncio.run(server._start_game(room_relaxed))

        self.assertEqual(len(p_a.hand), 3)
        self.assertEqual(len(p_c.hand), 5)

        # In strict room, passing is rejected
        s_a.messages.clear()
        asyncio.run(server._handle_message(room_strict, p_a, '{"action": "pass"}'))
        self.assertEqual(s_a.messages[-1]['type'], 'error')
        self.assertEqual(room_strict.game.turn, p_a)

        # In relaxed room, passing succeeds
        r_c.messages.clear()
        asyncio.run(server._handle_message(room_relaxed, p_c, '{"action": "pass"}'))
        self.assertEqual(r_c.messages[0], {'type': 'info', 'message': 'charlie passed.'})
        self.assertNotEqual(room_relaxed.game.turn, p_c)

    def test_set_rules_rejects_conflicting_skip_rules(self):
        server = UnoServer({'starting_cards': 4})
        room = Room("room-a", server.default_rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)

        # Reject enabling both skip rules at once
        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "set_rules", "rules": {"skip_multiple_turns": true, "skip_multiple_players": true}}',
        ))
        self.assertEqual(alice_socket.messages[-1]['type'], 'error')
        self.assertFalse(room.rules['skip_multiple_turns'])
        self.assertFalse(room.rules['skip_multiple_players'])

        # Enable skip_multiple_turns first, then reject partial update enabling skip_multiple_players
        alice_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "set_rules", "rules": {"skip_multiple_turns": true}}',
        ))
        self.assertTrue(room.rules['skip_multiple_turns'])

        alice_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "set_rules", "rules": {"skip_multiple_players": true}}',
        ))
        self.assertEqual(alice_socket.messages[-1]['type'], 'error')
        self.assertTrue(room.rules['skip_multiple_turns'])
        self.assertFalse(room.rules['skip_multiple_players'])

        # Switching by explicitly disabling the first succeeds
        alice_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "set_rules", "rules": {"skip_multiple_turns": false, "skip_multiple_players": true}}',
        ))
        self.assertFalse(room.rules['skip_multiple_turns'])
        self.assertTrue(room.rules['skip_multiple_players'])


if __name__ == '__main__':
    unittest.main()
