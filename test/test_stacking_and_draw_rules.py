import unittest

from stackslib.enums import CardColor, CardType, GameEventType
from stackslib.exceptions import CardNotPlayableError, DrawNotAllowedError, TurnPassNotAllowedError
from stackslib.game import Card, Player, Table, Turn

try:
    from test.helpers import ScriptedDeck
except ImportError:
    from helpers import ScriptedDeck


class StackingAndDrawRulesTest(unittest.TestCase):
    def test_regular_card_stacking_enabled_and_disabled(self):
        alice = Player("alice")
        bob = Player("bob")

        table_enabled = Table([alice, bob], {'starting_cards': 2, 'card_stacking': True})
        table_enabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_5, CardColor.BLUE),
            Card(CardType.CARD_5, CardColor.GREEN),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ]
        event = table_enabled.play(Card(CardType.CARD_5, CardColor.BLUE), alice)
        self.assertEqual(event.type, GameEventType.STACKING_ACTIVE)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_5, CardColor.GREEN)])
        self.assertEqual(alice.hand, [Card(CardType.CARD_9, CardColor.YELLOW)])

        table_disabled = Table([alice, bob], {'starting_cards': 2, 'card_stacking': False})
        table_disabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_5, CardColor.BLUE),
            Card(CardType.CARD_5, CardColor.GREEN),
        ]
        event = table_disabled.play(Card(CardType.CARD_5, CardColor.BLUE), alice)
        self.assertEqual(event.type, GameEventType.NO_EVENT)
        self.assertEqual(alice.hand, [Card(CardType.CARD_5, CardColor.GREEN)])

    def test_wildcard_stacking_enabled_and_disabled(self):
        alice = Player("alice")
        bob = Player("bob")

        table_enabled = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': False,
        })
        table_enabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        event = table_enabled.play(Card(CardType.CARD_WILDCARD, None), alice)
        self.assertEqual(event.type, GameEventType.AWAIT_COLOR_INPUT)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_WILDCARD, None)])
        self.assertEqual(
            alice.hand,
            [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_9, CardColor.GREEN)],
        )
        self.assertEqual(table_enabled.history[-1].stacked_count, 1)

        table_enabled.turn_index = 0
        alice.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        event = table_enabled.play(
            Card(CardType.CARD_WILDCARD, None),
            alice,
            chosen_color=CardColor.BLUE,
        )
        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertEqual(event.payload['new_color'], CardColor.BLUE)
        self.assertEqual(
            event.payload['stacked_cards'],
            [Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_WILDCARD, None)],
        )
        self.assertEqual(table_enabled.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.BLUE))
        self.assertEqual(alice.hand, [Card(CardType.CARD_1, CardColor.BLUE)])
        self.assertEqual(table_enabled.history[-1].stacked_count, 2)

        bot = Player("Computer")
        table_bot = Table([bot, bob], {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': False,
        })
        table_bot.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        event = table_bot.play(Card(CardType.CARD_WILDCARD, None), bot)
        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertEqual(event.payload['new_color'], CardColor.GREEN)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_WILDCARD, None)])
        self.assertEqual(table_bot.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.GREEN))
        self.assertEqual(bot.hand, [Card(CardType.CARD_9, CardColor.GREEN)])

        table_disabled = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': True,
        })
        table_disabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ]
        event = table_disabled.play(
            Card(CardType.CARD_WILDCARD, None),
            alice,
            chosen_color=CardColor.YELLOW,
        )
        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertNotIn('stacked_cards', event.payload)
        self.assertEqual(
            alice.hand,
            [Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_9, CardColor.YELLOW)],
        )

    def test_draw_card_stacking_disabled_does_not_stack_plus_2_or_plus_4(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': False,
            'draw_card_queuing': False,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)

        self.assertEqual(event.type, GameEventType.NO_EVENT)
        self.assertEqual(len(alice.hand), 2)
        self.assertIn(Card(CardType.CARD_PLUS_2, CardColor.BLUE), alice.hand)
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 2)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 3)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

        alice.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_4, None), alice)

        self.assertEqual(event.type, GameEventType.AWAIT_COLOR_INPUT)
        self.assertNotIn('stacked_cards', event.payload)
        self.assertEqual(len(alice.hand), 2)
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 4)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 5)
        self.assertEqual(table.pending_draw, 0)

    def test_draw_card_stacking_enabled_stacks_plus_2_and_plus_4(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': True,
            'draw_card_queuing': False,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)

        self.assertEqual(event.type, GameEventType.STACKING_ACTIVE)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_PLUS_2, CardColor.BLUE)])
        self.assertEqual(alice.hand, [Card(CardType.CARD_9, CardColor.GREEN)])
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 4)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 5)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

        alice.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_4, None), alice)

        self.assertEqual(event.type, GameEventType.AWAIT_COLOR_INPUT)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_PLUS_4, None)])
        self.assertEqual(alice.hand, [Card(CardType.CARD_9, CardColor.GREEN)])
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 8)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 9)
        self.assertEqual(table.pending_draw, 0)

    def test_computer_stacks_plus_4_and_sets_color_with_queuing(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.GREEN)]

        event = table.play(Card(CardType.CARD_PLUS_4, None), bot)

        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertEqual(event.payload['new_color'], CardColor.GREEN)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_PLUS_4, None)])
        self.assertEqual(table.last_played_card, Card(CardType.CARD_PLUS_4, CardColor.GREEN))
        self.assertEqual(table.pending_draw, 8)
        self.assertEqual(table.pending_draw_card_type, CardType.CARD_PLUS_4)
        self.assertEqual(table.turn, bob)

    def test_draw_card_queuing_plus_2_chain_across_five_players(self):
        players = [Player(f"p{i}") for i in range(1, 6)]
        table = Table(players, {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        players[0].hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        players[1].hand = [Card(CardType.CARD_PLUS_2, CardColor.GREEN), Card(CardType.CARD_2, CardColor.BLUE)]
        players[2].hand = [Card(CardType.CARD_PLUS_2, CardColor.YELLOW), Card(CardType.CARD_3, CardColor.BLUE)]
        players[3].hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ]
        players[4].hand = [Card(CardType.CARD_8, CardColor.YELLOW)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), players[0])
        self.assertEqual(table.pending_draw, 2)
        self.assertEqual(table.pending_draw_card_type, CardType.CARD_PLUS_2)
        self.assertEqual(table.turn, players[1])
        self.assertEqual(len(players[1].hand), 2)

        table.play(Card(CardType.CARD_PLUS_2, CardColor.GREEN), players[1])
        self.assertEqual(table.pending_draw, 4)
        self.assertEqual(table.turn, players[2])

        table.play(Card(CardType.CARD_PLUS_2, CardColor.YELLOW), players[2])
        self.assertEqual(table.pending_draw, 6)
        self.assertEqual(table.turn, players[3])

        # Player 4 cannot counter +2 with +4 or normal card, nor pass
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_PLUS_4, None), players[3])
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_9, CardColor.YELLOW), players[3])
        with self.assertRaises(TurnPassNotAllowedError):
            table.pass_turn(players[3])

        # Player 4 draws the accumulated 6 cards and turn advances to player 5
        drawn = table.draw_card(players[3])
        self.assertEqual(len(drawn), 6)
        self.assertEqual(len(players[3].hand), 8)
        self.assertEqual(table.pending_draw, 0)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(table.turn, players[4])

    def test_draw_card_queuing_plus_4_chain_and_type_restriction(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table = Table([p1, p2, p3], {
            'starting_cards': 2,
            'draw_card_stacking': False,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.BLUE)]
        p2.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_2, CardColor.BLUE)]
        p3.hand = [Card(CardType.CARD_PLUS_2, CardColor.GREEN), Card(CardType.CARD_3, CardColor.GREEN)]

        table.play(Card(CardType.CARD_PLUS_4, None), p1)
        table.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.GREEN)
        self.assertEqual(table.pending_draw, 4)
        self.assertEqual(table.pending_draw_card_type, CardType.CARD_PLUS_4)
        self.assertEqual(table.turn, p2)

        table.play(Card(CardType.CARD_PLUS_4, None), p2)
        table.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.GREEN)
        self.assertEqual(table.pending_draw, 8)
        self.assertEqual(table.turn, p3)

        # +2 cannot be played on queued +4 even if color matches
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_PLUS_2, CardColor.GREEN), p3)

        drawn = table.draw_card(p3)
        self.assertEqual(len(drawn), 8)
        self.assertEqual(len(p3.hand), 10)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, p1)

    def test_draw_card_stacking_combined_with_queuing(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table = Table([p1, p2, p3], {
            'starting_cards': 2,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.GREEN),
        ]
        p2.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.YELLOW),
            Card(CardType.CARD_PLUS_2, CardColor.GREEN),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        p3.hand = [Card(CardType.CARD_3, CardColor.RED)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table.pending_draw, 4)
        table.play(Card(CardType.CARD_PLUS_2, CardColor.YELLOW), p2)
        self.assertEqual(table.pending_draw, 8)

        drawn = table.draw_card(p3)
        self.assertEqual(len(drawn), 8)
        self.assertEqual(table.pending_draw, 0)

    def test_draw_until_playable_enabled(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'draw_until_playable': True,
            'allow_pass': False,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_8, CardColor.GREEN),
            Card(CardType.CARD_9, CardColor.YELLOW),
            Card(CardType.CARD_5, CardColor.BLUE),
        ])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.BLUE)]

        # Draw 1: not playable -> still alice's turn
        drawn1 = table.draw_card(alice)
        self.assertEqual(drawn1, [Card(CardType.CARD_8, CardColor.GREEN)])
        self.assertEqual(table.turn, alice)

        # Draw 2: still not playable -> still alice's turn
        drawn2 = table.draw_card(alice)
        self.assertEqual(drawn2, [Card(CardType.CARD_9, CardColor.YELLOW)])
        self.assertEqual(table.turn, alice)

        # Draw 3: playable (5 BLUE matches 5 RED) -> still alice's turn, but cannot draw again
        drawn3 = table.draw_card(alice)
        self.assertEqual(drawn3, [Card(CardType.CARD_5, CardColor.BLUE)])
        self.assertEqual(table.turn, alice)

        with self.assertRaises(DrawNotAllowedError):
            table.draw_card(alice)

        table.play(Card(CardType.CARD_5, CardColor.BLUE), alice)
        self.assertEqual(table.turn, bob)

    def test_draw_until_playable_disabled_max_one_card_per_turn(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'draw_until_playable': False,
            'allow_pass': False,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_8, CardColor.GREEN),
            Card(CardType.CARD_5, CardColor.BLUE),
        ])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        # Alice draws an unplayable card -> turn auto-advances to Bob (no deadlock with allow_pass=False)
        drawn1 = table.draw_card(alice)
        self.assertEqual(drawn1, [Card(CardType.CARD_8, CardColor.GREEN)])
        self.assertEqual(table.turn, bob)

        # Bob draws a playable card -> stays on Bob's turn, but Bob cannot draw a second card
        drawn2 = table.draw_card(bob)
        self.assertEqual(drawn2, [Card(CardType.CARD_5, CardColor.BLUE)])
        self.assertEqual(table.turn, bob)
        self.assertTrue(table.has_drawn_this_turn)

        with self.assertRaises(DrawNotAllowedError):
            table.draw_card(bob)

        table.play(Card(CardType.CARD_5, CardColor.BLUE), bob)
        self.assertEqual(table.turn, alice)
        self.assertFalse(table.has_drawn_this_turn)

    def test_allow_pass_rule(self):
        alice = Player("alice")
        bob = Player("bob")

        table_pass_enabled = Table([alice, bob], {'starting_cards': 2, 'allow_pass': True})
        table_pass_enabled.pass_turn(alice)
        self.assertEqual(table_pass_enabled.turn, bob)

        table_pass_disabled = Table([alice, bob], {'starting_cards': 2, 'allow_pass': False})
        with self.assertRaises(TurnPassNotAllowedError):
            table_pass_disabled.pass_turn(alice)
        self.assertEqual(table_pass_disabled.turn, alice)

    def test_turn_get_result_respects_rules(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'draw_until_playable': False,
            'draw_card_queuing': True,
        })
        table.deck = ScriptedDeck([Card(CardType.CARD_9, CardColor.GREEN)])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [Card(CardType.CARD_1, CardColor.BLUE)]

        result = Turn(table).get_result()
        self.assertIsNone(result)
        self.assertEqual(len(bot.hand), 2)
        self.assertEqual(table.turn, bob)

        # Pending draw with no matching card causes bot to draw penalty and return None
        table.turn_index = 0
        table.pending_draw = 4
        table.pending_draw_card_type = CardType.CARD_PLUS_2
        bot.hand = [Card(CardType.CARD_1, CardColor.RED)]
        result = Turn(table).get_result()
        self.assertIsNone(result)
        self.assertEqual(len(bot.hand), 5)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, bob)

    def test_keep_turn_after_draw_penalty_without_queuing_plus_2_and_plus_4(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table_skip = Table([p1, p2, p3], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
        })
        table_skip.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        p2.hand = [Card(CardType.CARD_2, CardColor.RED)]
        p3.hand = [Card(CardType.CARD_3, CardColor.RED)]

        table_skip.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table_skip.turn, p2)
        self.assertEqual(table_skip.pending_draw, 2)
        self.assertIsNone(table_skip.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 1)
        # Cannot play cards or pass while penalty draw is pending (even matching +2 when queuing is disabled)
        p2.hand.append(Card(CardType.CARD_PLUS_2, CardColor.BLUE))
        with self.assertRaises(CardNotPlayableError):
            table_skip.play(Card(CardType.CARD_PLUS_2, CardColor.BLUE), p2)
        with self.assertRaises(CardNotPlayableError):
            table_skip.play(Card(CardType.CARD_2, CardColor.RED), p2)
        with self.assertRaisesRegex(TurnPassNotAllowedError, r"^You must draw 2 cards\.$"):
            table_skip.pass_turn(p2)
        p2.hand.pop()

        drawn = table_skip.draw_card(p2)
        self.assertEqual(len(drawn), 2)
        self.assertEqual(len(p2.hand), 3)
        self.assertEqual(table_skip.pending_draw, 0)
        self.assertEqual(table_skip.turn, p3)

        table_skip.turn_index = 0
        p2.hand = [Card(CardType.CARD_2, CardColor.RED), Card(CardType.CARD_PLUS_4, None)]
        table_skip.play(Card(CardType.CARD_PLUS_4, None), p1)
        self.assertEqual(table_skip.turn, p2)
        self.assertEqual(table_skip.pending_draw, 4)
        self.assertIsNone(table_skip.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 2)
        with self.assertRaises(CardNotPlayableError):
            table_skip.play(Card(CardType.CARD_PLUS_4, None), p2)
        with self.assertRaisesRegex(TurnPassNotAllowedError, r"^You must draw 4 cards\.$"):
            table_skip.pass_turn(p2)
        drawn_plus_4 = table_skip.draw_card(p2)
        self.assertEqual(len(drawn_plus_4), 4)
        self.assertEqual(len(p2.hand), 6)
        self.assertEqual(table_skip.pending_draw, 0)
        self.assertEqual(table_skip.turn, p3)

        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table_keep = Table([p1, p2, p3], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': True,
        })
        table_keep.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        p2.hand = [Card(CardType.CARD_2, CardColor.RED), Card(CardType.CARD_8, CardColor.GREEN)]
        p3.hand = [Card(CardType.CARD_3, CardColor.RED)]

        table_keep.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table_keep.turn, p2)
        self.assertEqual(table_keep.pending_draw, 2)
        self.assertIsNone(table_keep.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 2)
        table_keep.draw_card(p2)
        self.assertEqual(len(p2.hand), 4)
        self.assertEqual(table_keep.pending_draw, 0)
        self.assertEqual(table_keep.turn, p2)
        table_keep.play(Card(CardType.CARD_2, CardColor.RED), p2)
        self.assertEqual(table_keep.turn, p3)

        table_keep.turn_index = 0
        p2.hand = [Card(CardType.CARD_8, CardColor.GREEN), Card(CardType.CARD_9, CardColor.YELLOW)]
        table_keep.play(Card(CardType.CARD_PLUS_4, None), p1)
        table_keep.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.GREEN)
        self.assertEqual(table_keep.turn, p2)
        self.assertEqual(table_keep.pending_draw, 4)
        self.assertIsNone(table_keep.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 2)
        table_keep.draw_card(p2)
        self.assertEqual(len(p2.hand), 6)
        self.assertEqual(table_keep.pending_draw, 0)
        self.assertEqual(table_keep.turn, p2)
        table_keep.play(Card(CardType.CARD_8, CardColor.GREEN), p2)
        self.assertEqual(table_keep.turn, p3)

    def test_keep_turn_after_draw_penalty_with_queuing_plus_2_and_plus_4(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table = Table([p1, p2, p3], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_8, CardColor.YELLOW),
            Card(CardType.CARD_9, CardColor.GREEN),
            Card(CardType.CARD_4, CardColor.BLUE),
            Card(CardType.CARD_6, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.RED),
        ])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        p2.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        p3.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_3, CardColor.GREEN)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table.pending_draw, 2)
        self.assertEqual(table.turn, p2)

        drawn = table.draw_card(p2)
        self.assertEqual(len(drawn), 2)
        self.assertEqual(table.pending_draw, 0)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertFalse(table.has_drawn_this_turn)
        self.assertEqual(table.turn, p2)

        # p2 can immediately play one of the drawn cards
        table.play(Card(CardType.CARD_7, CardColor.RED), p2)
        self.assertEqual(table.turn, p3)

        # Now p3 plays +4 and sets color to BLUE; p1 draws 4 and keeps turn
        table.play(Card(CardType.CARD_PLUS_4, None), p3)
        table.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.BLUE)
        self.assertEqual(table.pending_draw, 4)
        self.assertEqual(table.turn, p1)

        drawn_plus_4 = table.draw_card(p1)
        self.assertEqual(len(drawn_plus_4), 4)
        self.assertEqual(table.pending_draw, 0)
        self.assertFalse(table.has_drawn_this_turn)
        self.assertEqual(table.turn, p1)

        table.play(Card(CardType.CARD_4, CardColor.BLUE), p1)
        self.assertEqual(table.turn, p2)

    def test_keep_turn_after_draw_penalty_allows_regular_draw_when_still_unplayable(self):
        p1, p2 = Player("p1"), Player("p2")
        table = Table([p1, p2], {
            'starting_cards': 2,
            'draw_card_queuing': True,
            'draw_until_playable': False,
            'allow_pass': False,
            'keep_turn_after_draw_penalty': True,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_3, CardColor.GREEN),
            Card(CardType.CARD_4, CardColor.YELLOW),
            Card(CardType.CARD_7, CardColor.RED),
        ])
        table.stack = [Card(CardType.CARD_PLUS_2, CardColor.RED)]
        table.turn_index = 1
        table.pending_draw = 2
        table.pending_draw_card_type = CardType.CARD_PLUS_2
        p2.hand = [Card(CardType.CARD_1, CardColor.BLUE)]

        penalty_drawn = table.draw_card(p2)
        self.assertEqual(len(penalty_drawn), 2)
        self.assertEqual(table.turn, p2)
        self.assertFalse(table.has_drawn_this_turn)

        # Still unplayable, so p2 can take their normal turn draw without deadlock
        normal_drawn = table.draw_card(p2)
        self.assertEqual(normal_drawn, [Card(CardType.CARD_7, CardColor.RED)])
        self.assertEqual(table.turn, p2)
        self.assertTrue(table.has_drawn_this_turn)

        table.play(Card(CardType.CARD_7, CardColor.RED), p2)
        self.assertEqual(table.turn, p1)

    def test_turn_get_result_keeps_turn_after_draw_penalty(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'draw_card_queuing': True,
            'draw_until_playable': False,
            'keep_turn_after_draw_penalty': True,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_8, CardColor.GREEN),
        ])
        table.stack = [Card(CardType.CARD_PLUS_2, CardColor.RED)]
        table.pending_draw = 2
        table.pending_draw_card_type = CardType.CARD_PLUS_2
        bot.hand = [Card(CardType.CARD_1, CardColor.BLUE)]

        result = Turn(table).get_result()
        self.assertEqual(result, Card(CardType.CARD_7, CardColor.RED))
        self.assertEqual(len(bot.hand), 3)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, bot)


if __name__ == '__main__':
    unittest.main()
