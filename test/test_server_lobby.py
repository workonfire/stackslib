import asyncio
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stackslib import __version__
from stackslib.game import Game, Player
from stackslib.rules import normalize_rules
from stackslib.server import Room, UnoServer, main

try:
    from test.helpers import QueuedWebSocket, RecordingWebSocket
except ImportError:
    from helpers import QueuedWebSocket, RecordingWebSocket


class ServerLobbyTest(unittest.TestCase):
    def test_remove_connection_removes_player_from_room(self):
        room = Room("test", normalize_rules({'starting_cards': 3, 'card_stacking': False}))
        websocket = object()
        player = Player("alice")
        room.players[player.name] = player
        room.connections[player.name] = websocket

        removed_players = room.remove_connection(websocket)

        self.assertEqual(removed_players, [player])
        self.assertEqual(room.players, {})
        self.assertEqual(room.connections, {})

    def test_start_replaces_active_game_that_already_has_winner(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        old_game = Game([alice, bob], rules)
        alice.hand = []
        room.game = old_game

        asyncio.run(server._start_game(room))

        self.assertIsNot(room.game, old_game)
        self.assertTrue(room.game.active)
        self.assertEqual(alice_socket.messages[0], {'type': 'info', 'message': 'Game started.'})
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'Game started.'})

    def test_start_announces_game_chat_command(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._start_game(room))

    def test_chat_broadcasts_to_every_connected_player(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._handle_message(room, alice, '{"action": "chat", "message": "hello"}'))

        self.assertEqual(alice_socket.messages[0], {'type': 'chat', 'player': 'alice', 'message': 'hello'})
        self.assertEqual(bob_socket.messages[0], {'type': 'chat', 'player': 'alice', 'message': 'hello'})

    def test_blank_chat_returns_error_to_sender(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        alice_socket = RecordingWebSocket()
        room.players = {alice.name: alice}
        room.connections = {alice.name: alice_socket}

        asyncio.run(server._handle_message(room, alice, '{"action": "chat", "message": "   "}'))

        self.assertEqual(alice_socket.messages[0], {'type': 'error', 'message': 'Chat message cannot be empty.'})

    def test_room_rules_override_server_defaults_independently(self):
        default_rules = {'starting_cards': 4, 'allow_pass': False, 'draw_card_queuing': True}
        server = UnoServer(default_rules)

        ws1 = RecordingWebSocket([
            json.dumps({'action': 'join', 'room': 'room-a', 'name': 'alice', 'rules': {'allow_pass': True}}),
        ])
        ws2 = RecordingWebSocket([
            json.dumps({'action': 'join', 'room': 'room-b', 'name': 'bob'}),
        ])

        async def run_joins():
            await server.handler(ws1)
            await server.handler(ws2)

        asyncio.run(run_joins())

        lobby_a = [msg for msg in ws1.messages if msg.get('type') == 'lobby'][0]
        lobby_b = [msg for msg in ws2.messages if msg.get('type') == 'lobby'][0]
        self.assertTrue(lobby_a['rules']['allow_pass'])
        self.assertEqual(lobby_a['rules']['starting_cards'], 4)
        self.assertEqual(lobby_b['rules'], server.default_rules)
        self.assertFalse(lobby_b['rules']['allow_pass'])

    def test_cli_main_accepts_rules_json_and_file(self):
        captured = {}

        async def fake_serve(host, port, rules):
            captured['host'] = host
            captured['port'] = port
            captured['rules'] = rules

        with patch('stackslib.server.serve', side_effect=fake_serve):
            with patch('sys.argv', ['stackslib-server', '--rules', '{"starting_cards": 5, "allow_pass": false}']):
                main()

        self.assertEqual(captured['rules']['starting_cards'], 5)
        self.assertFalse(captured['rules']['allow_pass'])

        with tempfile.TemporaryDirectory() as tmpdir:
            rules_file = Path(tmpdir) / 'custom_rules.json'
            rules_file.write_text(json.dumps({'draw_card_queuing': True, 'draw_card_stacking': True}), encoding='utf-8')
            with patch('stackslib.server.serve', side_effect=fake_serve):
                with patch('sys.argv', ['stackslib-server', '--rules', str(rules_file)]):
                    main()

        self.assertTrue(captured['rules']['draw_card_queuing'])
        self.assertTrue(captured['rules']['draw_card_stacking'])

    def test_cli_main_rejects_removed_flags_and_invalid_rules(self):
        with redirect_stderr(io.StringIO()):
            with patch('sys.argv', ['stackslib-server', '--disable-card-stacking']):
                with self.assertRaises(SystemExit):
                    main()

            with patch('sys.argv', ['stackslib-server', '--starting-cards', '5']):
                with self.assertRaises(SystemExit):
                    main()

            with patch('sys.argv', ['stackslib-server', '--rules', '{"cheats": true}']):
                with self.assertRaises(SystemExit):
                    main()

    def test_leave_broadcasts_info_to_every_connected_player(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._handle_message(room, alice, '{"action": "leave"}'))

        self.assertTrue(alice_socket.closed)
        self.assertEqual(alice_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})

    def test_departure_announcement_is_not_duplicated(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        bob_socket = RecordingWebSocket()
        room.players = {bob.name: bob}
        room.connections = {bob.name: bob_socket}

        asyncio.run(server._announce_player_left(room, alice))
        asyncio.run(server._announce_player_left(room, alice))

        self.assertEqual(len(bob_socket.messages), 1)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})

    def test_departure_announcement_is_logged_on_server(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())

        with self.assertLogs(level='INFO') as logs:
            asyncio.run(server._announce_player_left(room, Player("alice")))

        self.assertIn("INFO:root:alice left room test", logs.output)

    def test_leave_is_announced_before_game_is_ended(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        bob_socket = RecordingWebSocket()
        room.players = {bob.name: bob}
        room.connections = {bob.name: bob_socket}
        room.game = Game([alice, bob], rules)

        removed_players = [alice]

        async def remove_player():
            for removed_player in removed_players:
                await server._announce_player_left(room, removed_player)
            await server._remove_players_from_game(room, removed_players)

        asyncio.run(remove_player())

        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})
        self.assertEqual(
            bob_socket.messages[1],
            {'type': 'info', 'message': 'Game ended because fewer than two players remain.'},
        )

    def test_room_lobby_and_state_broadcasts_include_server_version(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        self.assertEqual(server.version, __version__)
        self.assertNotEqual(server.version, 'unknown')

        ws = RecordingWebSocket([
            json.dumps({'action': 'join', 'room': 'ver-room', 'name': 'alice'}),
        ])
        asyncio.run(server.handler(ws))

        lobby_msgs = [msg for msg in ws.messages if msg.get('type') == 'lobby']
        self.assertTrue(lobby_msgs)
        self.assertEqual(lobby_msgs[0]['server_version'], __version__)

        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._start_game(room))

        state_msgs = [msg for msg in alice_socket.messages if msg.get('type') == 'state']
        self.assertTrue(state_msgs)
        self.assertEqual(state_msgs[-1]['server_version'], __version__)

    def test_joining_after_finished_game_clears_stale_game_and_broadcasts_full_lobby(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("aftergame", server.rules.copy())
        alice = Player("alice")
        alice_socket = RecordingWebSocket()
        room.players = {alice.name: alice}
        room.connections = {alice.name: alice_socket}
        room.game = Game([alice], rules)
        room.game.end()
        server.rooms[room.name] = room

        async def run_scenario():
            bob_ws = QueuedWebSocket()
            charlie_ws = QueuedWebSocket()
            dave_ws = QueuedWebSocket()

            bob_ws.push({'action': 'join', 'room': 'aftergame', 'name': 'bob'})
            bob_task = asyncio.create_task(server.handler(bob_ws))
            await bob_ws.wait_for_type('lobby')

            self.assertIsNone(room.game)
            self.assertEqual(bob_ws.messages[-1]['type'], 'lobby')
            self.assertEqual(
                [p['name'] for p in bob_ws.messages[-1]['players']],
                ['alice', 'bob'],
            )

            charlie_ws.push({'action': 'join', 'room': 'aftergame', 'name': 'charlie'})
            charlie_task = asyncio.create_task(server.handler(charlie_ws))
            await charlie_ws.wait_for_type('lobby')

            self.assertEqual(charlie_ws.messages[-1]['type'], 'lobby')
            self.assertEqual(
                [p['name'] for p in charlie_ws.messages[-1]['players']],
                ['alice', 'bob', 'charlie'],
            )

            dave_ws.push({'action': 'join', 'room': 'aftergame', 'name': 'dave'})
            dave_task = asyncio.create_task(server.handler(dave_ws))
            await dave_ws.wait_for_type('lobby')

            self.assertEqual(dave_ws.messages[-1]['type'], 'lobby')
            self.assertEqual(
                [p['name'] for p in dave_ws.messages[-1]['players']],
                ['alice', 'bob', 'charlie', 'dave'],
            )

            bob_ws.push(None)
            charlie_ws.push(None)
            dave_ws.push(None)
            await asyncio.gather(bob_task, charlie_task, dave_task)

        asyncio.run(run_scenario())

    def test_leaving_after_finished_game_broadcasts_lobby_without_crashing(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)

        async def run_scenario():
            alice_ws = QueuedWebSocket()
            bob_ws = QueuedWebSocket()

            alice_ws.push({'action': 'join', 'room': 'afterleave', 'name': 'alice'})
            alice_task = asyncio.create_task(server.handler(alice_ws))
            await alice_ws.wait_for_type('lobby')

            bob_ws.push({'action': 'join', 'room': 'afterleave', 'name': 'bob'})
            bob_task = asyncio.create_task(server.handler(bob_ws))
            await bob_ws.wait_for_type('lobby')

            room = server.rooms['afterleave']
            room.game = Game([room.players['alice']], rules)
            room.game.end()

            alice_ws.push(None)
            await alice_task

            self.assertIsNone(room.game)
            self.assertEqual(bob_ws.messages[-1]['type'], 'lobby')
            self.assertEqual([p['name'] for p in bob_ws.messages[-1]['players']], ['bob'])

            bob_ws.push(None)
            await bob_task

        asyncio.run(run_scenario())

    def test_broadcast_room_state_falls_back_to_lobby_when_game_has_no_players(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("emptygame", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        bob_socket = RecordingWebSocket()
        room.players = {bob.name: bob}
        room.connections = {bob.name: bob_socket}
        room.game = Game([alice], rules)
        room.game.players.clear()
        room.game.end()

        asyncio.run(server._broadcast_room_state(room))

        self.assertEqual(bob_socket.messages[-1]['type'], 'lobby')
        self.assertEqual([p['name'] for p in bob_socket.messages[-1]['players']], ['bob'])


if __name__ == '__main__':
    unittest.main()
