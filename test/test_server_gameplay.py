import asyncio
import unittest

from stackslib.enums import CardColor, CardType
from stackslib.game import Card, Game, Player
from stackslib.server import Room, UnoServer

try:
    from test.helpers import RecordingWebSocket, ScriptedDeck
except ImportError:
    from helpers import RecordingWebSocket, ScriptedDeck


class ServerGameplayTest(unittest.TestCase):
    def test_game_ends_when_less_than_two_players_remain(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        room.players = {alice.name: alice}
        room.game = Game([alice, bob], rules)

        asyncio.run(server._remove_players_from_game(room, [bob]))

        self.assertEqual(room.game.players, [alice])
        self.assertFalse(room.game.active)

    def test_disconnecting_current_turn_player_clears_pending_draw(self):
        rules = {'starting_cards': 3, 'draw_card_queuing': True}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        room.players = {alice.name: alice, charlie.name: charlie}
        room.game = Game([alice, bob, charlie], rules)
        room.game.turn_index = 1
        room.game.pending_draw = 6
        room.game.pending_draw_card_type = CardType.CARD_PLUS_2

        asyncio.run(server._remove_players_from_game(room, [bob]))

        self.assertEqual(room.game.pending_draw, 0)
        self.assertIsNone(room.game.pending_draw_card_type)
        self.assertEqual(room.game.turn, charlie)

    def test_play_card_broadcasts_info_to_every_connected_player(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_7, CardColor.RED), Card(CardType.CARD_9, CardColor.BLUE)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_7", "color": "RED"}}',
        ))

        expected = {
            'type': 'play',
            'player': 'alice',
            'card': {'type': 'CARD_7', 'color': 'RED'},
        }
        self.assertEqual(alice_socket.messages[0], expected)
        self.assertEqual(bob_socket.messages[0], expected)

    def test_server_pass_rejected_when_allow_pass_disabled(self):
        rules = {'starting_cards': 3, 'allow_pass': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)

        asyncio.run(server._handle_message(room, alice, '{"action": "pass"}'))

        self.assertEqual(alice_socket.messages[0]['type'], 'error')
        self.assertEqual(room.game.turn, alice)

    def test_server_draw_queuing_and_stacking_plus_4(self):
        rules = {
            'starting_cards': 3,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_1, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_2, CardColor.BLUE)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "BLUE"}',
        ))

        self.assertEqual(room.game.pending_draw, 8)
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_PLUS_4, CardColor.BLUE))
        self.assertEqual(room.game.turn, bob)
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['top_card'], {'type': 'CARD_PLUS_4', 'color': 'BLUE'})
        event_types = [
            msg['event']['type']
            for msg in bob_socket.messages
            if msg.get('type') == 'event'
        ]
        self.assertIn('STACKING_ACTIVE', event_types)
        self.assertIn('COLOR_CHANGED', event_types)

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "draw"}'))

        self.assertEqual(len(bob.hand), 9)
        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(room.game.turn, alice)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'bob drew 8 cards.'})
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_PLUS_4, CardColor.BLUE))

    def test_server_non_queued_draw_requires_manual_draw_and_blocks_countering(self):
        rules = {
            'starting_cards': 3,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.GREEN)]
        bob.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_2, CardColor.BLUE)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "BLUE"}',
        ))

        self.assertEqual(room.game.pending_draw, 4)
        self.assertIsNone(room.game.pending_draw_card_type)
        self.assertEqual(room.game.turn, bob)
        self.assertEqual(len(bob.hand), 2)
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['pending_draw'], 4)
        self.assertIsNone(state_msgs[-1]['state']['pending_draw_card_type'])
        self.assertTrue(state_msgs[-1]['state']['your_turn'])

        # Bob cannot counter with +4 or pass when draw_card_queuing is disabled
        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "RED"}',
        ))
        self.assertEqual(bob_socket.messages[0]['type'], 'error')

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "pass"}'))
        self.assertEqual(
            bob_socket.messages[0],
            {'type': 'error', 'message': 'You must draw 4 cards.'},
        )

        # Bob explicitly draws the 4 penalty cards and loses turn
        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "draw"}'))
        self.assertEqual(len(bob.hand), 6)
        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(room.game.turn, alice)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'bob drew 4 cards.'})

    def test_server_keep_turn_after_draw_penalty_lets_human_continue_playing(self):
        rules = {
            'starting_cards': 3,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.deck = ScriptedDeck([
            Card(CardType.CARD_7, CardColor.BLUE),
            Card(CardType.CARD_8, CardColor.GREEN),
            Card(CardType.CARD_9, CardColor.YELLOW),
            Card(CardType.CARD_3, CardColor.RED),
        ])
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.GREEN)]
        bob.hand = [Card(CardType.CARD_2, CardColor.RED)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "BLUE"}',
        ))
        self.assertEqual(room.game.pending_draw, 4)
        self.assertEqual(room.game.turn, bob)

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "draw"}'))

        self.assertEqual(len(bob.hand), 5)
        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(room.game.turn, bob)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'bob drew 4 cards.'})
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertTrue(state_msgs[-1]['state']['your_turn'])
        self.assertEqual(state_msgs[-1]['state']['pending_draw'], 0)
        self.assertFalse(state_msgs[-1]['state']['has_drawn_this_turn'])

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_7", "color": "BLUE"}}',
        ))
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_7, CardColor.BLUE))
        self.assertEqual(room.game.turn, alice)

    def test_server_skip_card_queuing_and_multiple_turns(self):
        rules = {
            'starting_cards': 3,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        charlie_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob, charlie.name: charlie}
        room.connections = {
            alice.name: alice_socket,
            bob.name: bob_socket,
            charlie.name: charlie_socket,
        }
        room.game = Game([alice, bob, charlie], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.GREEN),
        ]
        bob.hand = [
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_2, CardColor.GREEN),
        ]
        charlie.hand = [Card(CardType.CARD_3, CardColor.YELLOW)]

        # Alice stacks 2 skips -> pending_skips=2, Bob's turn
        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_SKIP", "color": "RED"}}',
        ))
        self.assertEqual(room.game.pending_skips, 2)
        self.assertEqual(room.game.turn, bob)

        # Bob counters with 1 skip -> pending_skips=3, Charlie's turn
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_SKIP", "color": "YELLOW"}}',
        ))
        self.assertEqual(room.game.pending_skips, 3)
        self.assertEqual(room.game.turn, charlie)

        # Charlie cannot draw while skip is pending
        charlie_socket.messages.clear()
        asyncio.run(server._handle_message(room, charlie, '{"action": "draw"}'))
        self.assertEqual(charlie_socket.messages[0]['type'], 'error')

        # Charlie accepts via pass (even with allow_pass=False) -> blocked for 3 turns (2 remaining)
        charlie_socket.messages.clear()
        asyncio.run(server._handle_message(room, charlie, '{"action": "pass"}'))
        self.assertEqual(room.game.pending_skips, 0)
        self.assertEqual(room.game.get_skipped_turns(charlie), 2)
        self.assertEqual(room.game.turn, alice)
        self.assertEqual(
            charlie_socket.messages[0],
            {'type': 'info', 'message': 'charlie was skipped for 3 turns.'},
        )
        state_msgs = [msg for msg in charlie_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['pending_skips'], 0)
        self.assertEqual(state_msgs[-1]['state']['skipped_turns'], {'charlie': 2})

    def test_server_wildcard_preserves_type_and_chosen_color_on_top_card(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.GREEN), Card(CardType.CARD_3, CardColor.YELLOW)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_WILDCARD", "color": null}, "color": "GREEN"}',
        ))

        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.GREEN))
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['top_card'], {'type': 'CARD_WILDCARD', 'color': 'GREEN'})

        # Non-matching color is rejected, matching color is accepted
        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_3", "color": "YELLOW"}}',
        ))
        self.assertEqual(bob_socket.messages[0]['type'], 'error')

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_2", "color": "GREEN"}}',
        ))
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_2, CardColor.GREEN))
        self.assertEqual(room.game.turn, alice)

    def test_server_draw_until_playable_disabled_enforces_limit(self):
        rules = {
            'starting_cards': 3,
            'draw_until_playable': False,
            'allow_pass': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.deck = ScriptedDeck([Card(CardType.CARD_5, CardColor.BLUE)])
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_1, CardColor.GREEN)]
        bob.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        asyncio.run(server._handle_message(room, alice, '{"action": "draw"}'))
        self.assertEqual(room.game.turn, alice)

        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "draw"}'))
        self.assertEqual(alice_socket.messages[0]['type'], 'error')


if __name__ == '__main__':
    unittest.main()
