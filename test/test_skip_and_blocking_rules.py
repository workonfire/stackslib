import unittest

from stackslib.enums import CardColor, CardType, GameEventType
from stackslib.exceptions import CardNotPlayableError, DrawNotAllowedError
from stackslib.game import Card, Player, Table, Turn

try:
    from test.helpers import ScriptedDeck
except ImportError:
    from helpers import ScriptedDeck


class SkipAndBlockingRulesTest(unittest.TestCase):
    def test_skip_multiple_turns_blocks_next_player_for_stacked_skips(self):
        a, b, c, d = Player("a"), Player("b"), Player("c"), Player("d")
        table = Table([a, b, c, d], {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': True,
            'skip_card_queuing': False,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        b.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]
        c.hand = [Card(CardType.CARD_3, CardColor.YELLOW)]
        d.hand = [Card(CardType.CARD_4, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        self.assertEqual(event.type, GameEventType.STACKING_ACTIVE)
        self.assertEqual(len(event.payload['stacked_cards']), 3)
        # B is skipped immediately (1st blocked turn), 3 blocked turns remain
        self.assertEqual(table.turn, c)
        self.assertEqual(table.get_skipped_turns(b), 3)

        # Rounds 2, 3, 4: B is skipped each time turn passes from A -> B -> C
        for expected_remaining in (2, 1, 0):
            table.pass_turn(c)
            self.assertEqual(table.turn, d)
            table.pass_turn(d)
            self.assertEqual(table.turn, a)
            table.pass_turn(a)
            self.assertEqual(table.turn, c)
            self.assertEqual(table.get_skipped_turns(b), expected_remaining)

        # Round 5: B has served all 4 skipped turns and gets their turn
        table.pass_turn(c)
        table.pass_turn(d)
        table.pass_turn(a)
        self.assertEqual(table.turn, b)
        self.assertEqual(table.get_skipped_turns(b), 0)

    def test_skip_multiple_turns_in_two_player_game(self):
        a, b = Player("a"), Player("b")
        table = Table([a, b], {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': True,
            'skip_card_queuing': False,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        b.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        # Skip #1 consumed immediately -> still A's turn, 3 left
        self.assertEqual(table.turn, a)
        self.assertEqual(table.get_skipped_turns(b), 3)

        for expected_remaining in (2, 1, 0):
            table.pass_turn(a)
            self.assertEqual(table.turn, a)
            self.assertEqual(table.get_skipped_turns(b), expected_remaining)

        # After 4 skipped turns, B finally gets their turn
        table.pass_turn(a)
        self.assertEqual(table.turn, b)

    def test_skip_multiple_players_skips_consecutive_players_and_wraps_around(self):
        players = [Player(name) for name in ("a", "b", "c", "d", "e", "f")]
        table = Table(players, {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_players': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        players[0].hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]

        table.play(Card(CardType.CARD_SKIP, CardColor.RED), players[0])
        # B, C, D, E are each skipped for 1 turn -> F's turn, no lingering blocked turns
        self.assertEqual(table.turn, players[5])
        self.assertEqual(table.skipped_turns, {})

        # Wrap-around when skip_count >= number of players: [A, B, C] + 4 skips -> skips B, C, A, B -> C
        a, b, c = Player("a"), Player("b"), Player("c")
        small_table = Table([a, b, c], {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_players': True,
        })
        small_table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        small_table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        self.assertEqual(small_table.turn, c)

        # Reversed direction wrap-around: [A, B, C], direction=-1, A plays 4 skips -> skips C, B, A, C -> B
        a2, b2, c2 = Player("a"), Player("b"), Player("c")
        rev_table = Table([a2, b2, c2], {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_players': True,
        })
        rev_table.direction = -1
        rev_table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a2.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        rev_table.play(Card(CardType.CARD_SKIP, CardColor.RED), a2)
        self.assertEqual(rev_table.turn, b2)

    def test_skip_card_queuing_with_multiple_turns_and_multiple_players(self):
        # Mode 1: skip_card_queuing + skip_multiple_turns + allow_pass=False
        a, b, c, d = Player("a"), Player("b"), Player("c"), Player("d")
        table = Table([a, b, c, d], {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        b.hand = [
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        c.hand = [Card(CardType.CARD_3, CardColor.YELLOW)]
        d.hand = [Card(CardType.CARD_4, CardColor.YELLOW)]

        table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        self.assertEqual(table.pending_skips, 2)
        self.assertEqual(table.turn, b)

        # Non-skip card and drawing are rejected while pending_skips > 0
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_2, CardColor.BLUE), b)
        with self.assertRaises(DrawNotAllowedError):
            table.draw_card(b)

        # B counters with 2 Skips -> pending_skips becomes 4, turn moves to C
        table.play(Card(CardType.CARD_SKIP, CardColor.GREEN), b)
        self.assertEqual(table.pending_skips, 4)
        self.assertEqual(table.turn, c)

        # C has no Skip -> accepts via pass_turn (allowed even with allow_pass=False)
        table.pass_turn(c)
        self.assertEqual(table.pending_skips, 0)
        self.assertEqual(table.turn, d)
        self.assertEqual(table.get_skipped_turns(c), 3)

        # Mode 2: skip_card_queuing + skip_multiple_players (including wrap-around)
        p = [Player(name) for name in ("a", "b", "c")]
        table2 = Table(p, {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
            'skip_multiple_players': True,
        })
        table2.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p[0].hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        p[1].hand = [Card(CardType.CARD_2, CardColor.YELLOW)]
        p[2].hand = [Card(CardType.CARD_3, CardColor.YELLOW)]

        table2.play(Card(CardType.CARD_SKIP, CardColor.RED), p[0])
        self.assertEqual(table2.pending_skips, 4)
        self.assertEqual(table2.turn, p[1])

        # B accepts 4 skips -> skips B, C, A, B -> lands on C
        table2.pass_turn(p[1])
        self.assertEqual(table2.pending_skips, 0)
        self.assertEqual(table2.turn, p[2])

        # Mode 3: skip_card_queuing alone (both multi-skip rules disabled) -> victim loses 1 turn
        x, y, z = Player("x"), Player("y"), Player("z")
        table3 = Table([x, y, z], {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
        })
        table3.stack = [Card(CardType.CARD_5, CardColor.RED)]
        x.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        y.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        z.hand = [Card(CardType.CARD_3, CardColor.BLUE)]
        table3.play(Card(CardType.CARD_SKIP, CardColor.RED), x)
        self.assertEqual(table3.pending_skips, 2)
        self.assertEqual(table3.turn, y)
        table3.pass_turn(y)
        self.assertEqual(table3.pending_skips, 0)
        self.assertEqual(table3.skipped_turns, {})
        self.assertEqual(table3.turn, z)

    def test_turn_get_result_handles_pending_skips(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_SKIP, CardColor.RED)]
        table.pending_skips = 2
        bot.hand = [Card(CardType.CARD_SKIP, CardColor.GREEN), Card(CardType.CARD_1, CardColor.RED)]

        result = Turn(table).get_result()
        self.assertEqual(result, Card(CardType.CARD_SKIP, CardColor.GREEN))

        # Without a Skip card, bot accepts the skip and returns None
        bot.hand = [Card(CardType.CARD_1, CardColor.RED)]
        result = Turn(table).get_result()
        self.assertIsNone(result)
        self.assertEqual(table.pending_skips, 0)
        self.assertEqual(table.get_skipped_turns(bot), 1)
        self.assertEqual(table.turn, bob)

    def test_queued_draw_cancels_when_all_other_players_are_blocked(self):
        alice = Player("alice")
        hans = Player("hans")
        rules = {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        table = Table([alice, hans], rules)
        table.deck = ScriptedDeck([Card(CardType.CARD_1, CardColor.RED)] * 8)
        table.stack = [Card(CardType.CARD_5, CardColor.GREEN)]
        alice.hand = [
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.BLUE),
        ]
        hans.hand = [
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_3, CardColor.GREEN),
            Card(CardType.CARD_4, CardColor.GREEN),
        ]

        # Alice plays Green Skip -> Hans counters with Blue Skip -> Alice accepts 2 blocked turns
        table.play(Card(CardType.CARD_SKIP, CardColor.GREEN), alice)
        table.play(Card(CardType.CARD_SKIP, CardColor.BLUE), hans)
        table.pass_turn(alice)
        self.assertEqual(table.turn, hans)
        self.assertEqual(table.get_skipped_turns(alice), 1)
        alice_hand_before = list(alice.hand)

        # Hans stacks 2x +4 -> Alice is blocked (immune, consumes 1 skip), wraps to Hans -> penalty cancelled
        table.play(Card(CardType.CARD_PLUS_4, None), hans, chosen_color=CardColor.GREEN)
        self.assertEqual(table.pending_draw, 0)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(table.turn, hans)
        self.assertEqual(table.get_skipped_turns(alice), 0)
        self.assertEqual(alice.hand, alice_hand_before)

        # Hans plays a normal card -> Alice has served her skip, so turn passes to Alice
        table.play(Card(CardType.CARD_3, CardColor.GREEN), hans)
        self.assertEqual(table.turn, alice)

    def test_queued_draw_bypasses_blocked_player_in_multiplayer(self):
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        rules = {
            'starting_cards': 2,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': False,
            'skip_multiple_turns': True,
        }
        table = Table([alice, bob, charlie], rules)
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table.skipped_turns[bob] = 2
        alice.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        bob.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        charlie.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.GREEN),
            Card(CardType.CARD_3, CardColor.BLUE),
        ]
        bob_hand_before = list(bob.hand)

        # Alice plays +2 -> Bob is immune (cannot counter, skip 2 -> 1) -> Charlie gets +2
        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)
        self.assertEqual(table.turn, charlie)
        self.assertEqual(table.pending_draw, 2)
        self.assertEqual(table.get_skipped_turns(bob), 1)
        self.assertEqual(bob.hand, bob_hand_before)

        # Charlie counters with +2 -> Alice gets +4
        table.play(Card(CardType.CARD_PLUS_2, CardColor.GREEN), charlie)
        self.assertEqual(table.turn, alice)
        self.assertEqual(table.pending_draw, 4)

        # Alice counters with +2 -> Bob still has 1 skip left (immune, skip 1 -> 0) -> Charlie gets +6
        table.play(Card(CardType.CARD_PLUS_2, CardColor.YELLOW), alice)
        self.assertEqual(table.turn, charlie)
        self.assertEqual(table.pending_draw, 6)
        self.assertEqual(table.get_skipped_turns(bob), 0)
        self.assertEqual(bob.hand, bob_hand_before)

        # Charlie draws 6 and loses turn -> Alice's turn, then Bob is finally unblocked
        drawn = table.draw_card(charlie)
        self.assertEqual(len(drawn), 6)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

    def test_non_queued_draw_bypasses_blocked_player_and_cancels_when_all_others_blocked(self):
        # 3-player, keep_turn_after_draw_penalty=False: blocked player is skipped, next unblocked draws and loses turn
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        table = Table([alice, bob, charlie], {
            'starting_cards': 2,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table.skipped_turns[bob] = 1
        alice.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        charlie.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)
        self.assertEqual(len(bob.hand), 1)
        self.assertEqual(table.get_skipped_turns(bob), 0)
        self.assertEqual(table.turn, charlie)
        self.assertEqual(table.pending_draw, 2)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(charlie.hand), 1)
        table.draw_card(charlie)
        self.assertEqual(len(charlie.hand), 3)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

        # 3-player, keep_turn_after_draw_penalty=True: blocked player is skipped, next unblocked draws and keeps turn
        alice2, bob2, charlie2 = Player("alice"), Player("bob"), Player("charlie")
        table2 = Table([alice2, bob2, charlie2], {
            'starting_cards': 2,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': True,
            'skip_multiple_turns': True,
        })
        table2.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table2.skipped_turns[bob2] = 1
        alice2.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.BLUE)]
        bob2.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        charlie2.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        table2.play(Card(CardType.CARD_PLUS_4, None), alice2, chosen_color=CardColor.RED)
        self.assertEqual(len(bob2.hand), 1)
        self.assertEqual(table2.get_skipped_turns(bob2), 0)
        self.assertEqual(table2.turn, charlie2)
        self.assertEqual(table2.pending_draw, 4)
        self.assertIsNone(table2.pending_draw_card_type)
        self.assertEqual(len(charlie2.hand), 1)
        table2.draw_card(charlie2)
        self.assertEqual(len(charlie2.hand), 5)
        self.assertEqual(table2.pending_draw, 0)
        self.assertEqual(table2.turn, charlie2)

        # 2-player, opponent blocked: penalty is cancelled (neither player draws), skip consumed, turn stays on caster
        a3, b3 = Player("alice"), Player("hans")
        table3 = Table([a3, b3], {
            'starting_cards': 2,
            'draw_card_stacking': True,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
            'skip_multiple_turns': True,
        })
        table3.stack = [Card(CardType.CARD_5, CardColor.GREEN)]
        table3.turn_index = 1
        table3.skipped_turns[a3] = 2
        a3.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        b3.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_2, CardColor.GREEN),
        ]

        table3.play(Card(CardType.CARD_PLUS_4, None), b3, chosen_color=CardColor.GREEN)
        self.assertEqual(len(a3.hand), 1)
        self.assertEqual(len(b3.hand), 1)
        self.assertEqual(table3.get_skipped_turns(a3), 1)
        self.assertEqual(table3.turn, b3)

    def test_queued_skip_bypasses_blocked_player_and_cancels_when_all_others_blocked(self):
        # 2-player: opponent blocked -> queued skip consumes 1 skip, wraps back to caster and cancels
        alice = Player("alice")
        hans = Player("hans")
        rules = {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        table = Table([alice, hans], rules)
        table.stack = [Card(CardType.CARD_5, CardColor.BLUE)]
        table.turn_index = 1  # Hans's turn
        table.skipped_turns[alice] = 1
        alice.hand = [Card(CardType.CARD_SKIP, CardColor.GREEN), Card(CardType.CARD_1, CardColor.BLUE)]
        hans.hand = [
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_2, CardColor.RED),
        ]

        table.play(Card(CardType.CARD_SKIP, CardColor.BLUE), hans)
        self.assertEqual(table.turn, hans)
        self.assertEqual(table.pending_skips, 0)
        self.assertEqual(table.get_skipped_turns(alice), 0)

        # 3-player: middle player blocked -> bypassed (skip 1 -> 0), third player receives queued skip
        a, b, c = Player("a"), Player("b"), Player("c")
        table3 = Table([a, b, c], rules)
        table3.stack = [Card(CardType.CARD_5, CardColor.BLUE)]
        table3.skipped_turns[b] = 1
        a.hand = [Card(CardType.CARD_SKIP, CardColor.BLUE), Card(CardType.CARD_1, CardColor.BLUE)]
        b.hand = [Card(CardType.CARD_SKIP, CardColor.RED), Card(CardType.CARD_2, CardColor.BLUE)]
        c.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        table3.play(Card(CardType.CARD_SKIP, CardColor.BLUE), a)
        self.assertEqual(table3.turn, c)
        self.assertEqual(table3.pending_skips, 1)
        self.assertEqual(table3.get_skipped_turns(b), 0)


if __name__ == '__main__':
    unittest.main()
