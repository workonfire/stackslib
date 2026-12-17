import asyncio
import json
import unittest

from stackslib.enums import CardColor, CardType
from stackslib.game import Card, Deck, Game, Player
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


class ScriptedDeck(Deck):
    def __init__(self, cards: list[Card]):
        self._cards = list(cards)

    def draw(self, number: int = 1) -> list[Card]:
        drawn = []
        for _ in range(number):
            if self._cards:
                drawn.append(self._cards.pop(0))
            else:
                drawn.append(self.stack)
        return drawn


class MultiplayerComputerTest(unittest.TestCase):
    def test_add_any_number_of_computers_and_remove_them(self):
        server = UnoServer({'starting_cards': 3})
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)

        # Add one default computer
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer"}'))
        # Add 4 more computers at once
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer", "count": 4}'))
        # Add a named computer
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer", "name": "Bot_Anna"}'))

        self.assertEqual(
            list(room.players.keys()),
            ['alice', 'computer1', 'computer2', 'computer3', 'computer4', 'computer5', 'bot_anna'],
        )
        self.assertFalse(room.players['alice'].is_computer)
        for bot_name in ['computer1', 'computer2', 'computer3', 'computer4', 'computer5', 'bot_anna']:
            self.assertTrue(room.players[bot_name].is_computer)
            self.assertNotIn(bot_name, room.connections)

        last_lobby = [msg for msg in alice_socket.messages if msg.get('type') == 'lobby'][-1]
        self.assertEqual(len(last_lobby['players']), 7)

        # Remove a specific computer and then remove the last computer
        asyncio.run(server._handle_message(room, alice, '{"action": "remove_computer", "name": "computer2"}'))
        asyncio.run(server._handle_message(room, alice, '{"action": "remove_computer"}'))

        self.assertEqual(
            list(room.players.keys()),
            ['alice', 'computer1', 'computer3', 'computer4', 'computer5'],
        )

        # Adding another computer reuses the lowest available number (computer2)
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer"}'))
        self.assertIn('computer2', room.players)

    def test_add_and_remove_computer_validation_errors(self):
        server = UnoServer({'starting_cards': 3})
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)

        for payload in [
            '{"action": "add_computer", "count": 0}',
            '{"action": "add_computer", "count": -2}',
            '{"action": "add_computer", "count": true}',
            '{"action": "add_computer", "count": 2, "name": "bot"}',
            '{"action": "add_computer", "name": "alice"}',
            '{"action": "add_computer", "name": "   "}',
            '{"action": "remove_computer"}',
            '{"action": "remove_computer", "name": "alice"}',
            '{"action": "remove_computer", "name": "ghost"}',
        ]:
            alice_socket.messages.clear()
            asyncio.run(server._handle_message(room, alice, payload))
            self.assertEqual(alice_socket.messages[-1]['type'], 'error', f"Expected error for {payload}")

        self.assertEqual(list(room.players.keys()), ['alice'])

    def test_cannot_add_or_remove_computers_after_game_starts(self):
        server = UnoServer({'starting_cards': 3})
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        room.add_computer()
        asyncio.run(server._start_game(room))

        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer"}'))
        self.assertEqual(alice_socket.messages[-1], {'type': 'error', 'message': 'This game has already started.'})

        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "remove_computer"}'))
        self.assertEqual(alice_socket.messages[-1], {'type': 'error', 'message': 'This game has already started.'})

    def test_human_with_computer_in_name_is_not_treated_as_computer(self):
        server = UnoServer({'starting_cards': 3})
        room = Room("test", server.rules.copy())
        socket = RecordingWebSocket()
        player = room.add_player("my_computer", socket)
        self.assertFalse(player.is_computer)

    def test_multiple_computers_automatically_take_turns_in_sequence(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot1 = room.add_computer()
        bot2 = room.add_computer()
        bot3 = room.add_computer()

        room.game = Game([alice, bot1, bot2, bot3], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_6, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot1.hand = [Card(CardType.CARD_7, CardColor.RED), Card(CardType.CARD_2, CardColor.BLUE)]
        bot2.hand = [Card(CardType.CARD_8, CardColor.RED), Card(CardType.CARD_3, CardColor.BLUE)]
        bot3.hand = [Card(CardType.CARD_9, CardColor.RED), Card(CardType.CARD_4, CardColor.BLUE)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_6", "color": "RED"}}',
        ))

        play_events = [msg for msg in alice_socket.messages if msg.get('type') == 'play']
        self.assertEqual(
            [event['player'] for event in play_events],
            ['alice', 'computer1', 'computer2', 'computer3'],
        )
        self.assertEqual(room.game.turn, alice)
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_9, CardColor.RED))

    def test_computers_respect_draw_card_queuing_and_stacking(self):
        rules = {
            'starting_cards': 3,
            'card_stacking': False,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot1 = room.add_computer()
        bot2 = room.add_computer()

        room.game = Game([alice, bot1, bot2], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot1.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.GREEN),
            Card(CardType.CARD_PLUS_2, CardColor.YELLOW),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        bot2.hand = [Card(CardType.CARD_3, CardColor.BLUE), Card(CardType.CARD_4, CardColor.GREEN)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_2", "color": "RED"}}',
        ))

        # Alice plays +2 (+2), bot1 stacks two +2s (+6 total), bot2 cannot counter so draws 6 cards -> Alice's turn
        self.assertEqual(len(bot2.hand), 8)
        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(room.game.turn, alice)
        info_messages = [msg['message'] for msg in alice_socket.messages if msg.get('type') == 'info']
        self.assertIn('computer2 drew 6 cards.', info_messages)

    def test_computer_wild_plus_4_stacking_emits_stacking_and_color_events(self):
        rules = {
            'starting_cards': 3,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot = room.add_computer()

        room.game = Game([alice, bot], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_6, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_6", "color": "RED"}}',
        ))

        self.assertEqual(room.game.pending_draw, 8)
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_PLUS_4, CardColor.GREEN))
        self.assertEqual(room.game.turn, alice)
        state_msgs = [msg for msg in alice_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['top_card'], {'type': 'CARD_PLUS_4', 'color': 'GREEN'})
        event_types = [
            msg['event']['type']
            for msg in alice_socket.messages
            if msg.get('type') == 'event'
        ]
        self.assertIn('STACKING_ACTIVE', event_types)
        self.assertIn('COLOR_CHANGED', event_types)

    def test_wildcard_stacking_emits_stacking_and_color_events(self):
        rules = {
            'starting_cards': 3,
            'card_stacking': True,
            'draw_card_stacking': False,
        }
        server = UnoServer(rules, computer_turn_delay=0)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot = room.add_computer()

        room.game = Game([alice, bot], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        bot.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_WILDCARD", "color": null}, "color": "BLUE"}',
        ))

        self.assertEqual(alice.hand, [Card(CardType.CARD_1, CardColor.BLUE)])
        self.assertEqual(bot.hand, [Card(CardType.CARD_9, CardColor.GREEN)])
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.GREEN))
        self.assertEqual(room.game.turn, alice)
        event_types = [
            msg['event']['type']
            for msg in alice_socket.messages
            if msg.get('type') == 'event'
        ]
        self.assertEqual(event_types.count('STACKING_ACTIVE'), 2)
        self.assertEqual(event_types.count('COLOR_CHANGED'), 2)

    def test_computer_wildcard_preserves_type_and_chosen_color(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot = room.add_computer()

        room.game = Game([alice, bot], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_6, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_6", "color": "RED"}}',
        ))

        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.YELLOW))
        state_msgs = [msg for msg in alice_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['top_card'], {'type': 'CARD_WILDCARD', 'color': 'YELLOW'})

    def test_computer_respects_draw_until_playable_disabled(self):
        rules = {
            'starting_cards': 3,
            'draw_until_playable': False,
            'allow_pass': False,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot = room.add_computer()

        room.game = Game([alice, bot], rules)
        room.game.deck = ScriptedDeck([Card(CardType.CARD_9, CardColor.YELLOW)])
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_6, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot.hand = [Card(CardType.CARD_2, CardColor.GREEN)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_6", "color": "RED"}}',
        ))

        self.assertEqual(len(bot.hand), 2)
        self.assertEqual(room.game.turn, alice)
        info_messages = [msg['message'] for msg in alice_socket.messages if msg.get('type') == 'info']
        self.assertIn('computer1 drew a card.', info_messages)

    def test_computer_can_win_the_game(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot = room.add_computer()

        room.game = Game([alice, bot], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_6, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot.hand = [Card(CardType.CARD_7, CardColor.RED)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_6", "color": "RED"}}',
        ))

        self.assertFalse(room.game.active)
        self.assertEqual(room.game.winner, bot)
        info_messages = [msg['message'] for msg in alice_socket.messages if msg.get('type') == 'info']
        self.assertIn('computer1 won.', info_messages)

    def test_game_ends_when_last_human_disconnects_leaving_only_computers(self):
        rules = {'starting_cards': 3}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot1 = room.add_computer()
        bot2 = room.add_computer()
        room.game = Game([alice, bot1, bot2], rules)

        room.remove_connection(alice_socket)
        asyncio.run(server._remove_players_from_game(room, [alice]))

        self.assertFalse(room.game.active)

    def test_disconnecting_human_advances_to_computer_turn_automatically(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot = room.add_computer()
        bob = room.add_player("bob", bob_socket)

        room.game = Game([alice, bot, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [Card(CardType.CARD_7, CardColor.RED), Card(CardType.CARD_2, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_8, CardColor.RED), Card(CardType.CARD_3, CardColor.BLUE)]

        room.remove_connection(alice_socket)
        asyncio.run(server._remove_players_from_game(room, [alice]))

        self.assertTrue(room.game.active)
        self.assertEqual(room.game.turn, bob)
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_7, CardColor.RED))

    def test_computer_keeps_turn_and_plays_after_queued_draw_penalty(self):
        rules = {
            'starting_cards': 3,
            'card_stacking': False,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
        }
        server = UnoServer(rules, computer_turn_delay=0)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot = room.add_computer()

        room.game = Game([alice, bot], rules)
        room.game.deck = ScriptedDeck([
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_8, CardColor.GREEN),
        ])
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_2", "color": "RED"}}',
        ))

        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(len(bot.hand), 2)
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_7, CardColor.RED))
        self.assertEqual(room.game.turn, alice)
        info_messages = [msg['message'] for msg in alice_socket.messages if msg.get('type') == 'info']
        self.assertIn('computer1 drew 2 cards.', info_messages)
        play_events = [msg for msg in alice_socket.messages if msg.get('type') == 'play']
        self.assertEqual([event['player'] for event in play_events], ['alice', 'computer1'])

    def test_computer_keeps_turn_or_is_skipped_without_queuing_based_on_rule(self):
        # Enabled: bot receives +2 and still plays its turn
        rules_keep = {
            'starting_cards': 3,
            'card_stacking': False,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': True,
        }
        server_keep = UnoServer(rules_keep, computer_turn_delay=0)
        room_keep = Room("keep", server_keep.rules.copy())
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        alice = room_keep.add_player("alice", alice_socket)
        bot = room_keep.add_computer()
        bob = room_keep.add_player("bob", bob_socket)

        room_keep.game = Game([alice, bot, bob], rules_keep)
        room_keep.game.deck = ScriptedDeck([
            Card(CardType.CARD_8, CardColor.GREEN),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ])
        room_keep.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot.hand = [Card(CardType.CARD_7, CardColor.RED), Card(CardType.CARD_2, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        asyncio.run(server_keep._handle_message(
            room_keep,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_2", "color": "RED"}}',
        ))

        self.assertEqual(len(bot.hand), 3)
        self.assertEqual(room_keep.game.last_played_card, Card(CardType.CARD_7, CardColor.RED))
        self.assertEqual(room_keep.game.turn, bob)

        # Disabled: bot receives +2 and is skipped, so turn moves directly to bob
        rules_skip = {
            'starting_cards': 3,
            'card_stacking': False,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
        }
        server_skip = UnoServer(rules_skip, computer_turn_delay=0)
        room_skip = Room("skip", server_skip.rules.copy())
        alice_socket_2 = RecordingWebSocket()
        bob_socket_2 = RecordingWebSocket()
        alice_2 = room_skip.add_player("alice", alice_socket_2)
        bot_2 = room_skip.add_computer()
        bob_2 = room_skip.add_player("bob", bob_socket_2)

        room_skip.game = Game([alice_2, bot_2, bob_2], rules_skip)
        room_skip.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice_2.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bot_2.hand = [Card(CardType.CARD_7, CardColor.RED), Card(CardType.CARD_2, CardColor.BLUE)]
        bob_2.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        asyncio.run(server_skip._handle_message(
            room_skip,
            alice_2,
            '{"action": "play", "card": {"type": "CARD_PLUS_2", "color": "RED"}}',
        ))

        self.assertEqual(len(bot_2.hand), 4)
        self.assertEqual(room_skip.game.last_played_card, Card(CardType.CARD_PLUS_2, CardColor.RED))
        self.assertEqual(room_skip.game.turn, bob_2)

    def test_computers_counter_and_accept_queued_skips(self):
        rules = {
            'starting_cards': 3,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        server = UnoServer(rules, computer_turn_delay=0)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot1 = room.add_computer()
        bot2 = room.add_computer()

        room.game = Game([alice, bot1, bot2], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        bot1.hand = [
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_2, CardColor.YELLOW),
        ]
        bot2.hand = [Card(CardType.CARD_3, CardColor.GREEN)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_SKIP", "color": "RED"}}',
        ))

        # Alice plays 2 Skips, bot1 counters with 1 Skip (total 3), bot2 has no Skip -> skipped for 3 turns (2 remaining), back to Alice
        self.assertEqual(room.game.pending_skips, 0)
        self.assertEqual(room.game.get_skipped_turns(bot2), 2)
        self.assertEqual(room.game.turn, alice)
        info_messages = [msg['message'] for msg in alice_socket.messages if msg.get('type') == 'info']
        self.assertIn('computer2 was skipped for 3 turns.', info_messages)

    def test_computers_respect_skip_multiple_players_rule(self):
        rules = {
            'starting_cards': 3,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_players': True,
        }
        server = UnoServer(rules, computer_turn_delay=0)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bot1 = room.add_computer()
        bot2 = room.add_computer()
        bot3 = room.add_computer()
        bot4 = room.add_computer()

        room.game = Game([alice, bot1, bot2, bot3, bot4], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        for bot in (bot1, bot2, bot3, bot4):
            bot.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_SKIP", "color": "RED"}}',
        ))

        # All 4 bots (computer1..4) are skipped for 1 turn each -> turn returns directly to alice without any bot playing
        play_events = [msg for msg in alice_socket.messages if msg.get('type') == 'play']
        self.assertEqual([event['player'] for event in play_events], ['alice'])
        self.assertEqual(room.game.turn, alice)


if __name__ == '__main__':
    unittest.main()
