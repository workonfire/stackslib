from collections import Counter
import random
import time
import unittest

from stackslib.ai import (
    ALL_COLORS,
    HeuristicAI,
    MonteCarloAI,
    OpponentBelief,
    _CompactSimState,
    _FastSimState,
    _HandSummary,
    _NUM_CARD_TYPES,
    _TID_PLUS_2,
    _TID_PLUS_4,
    _predict_turn_outcome,
    _simulate_play_hand_and_top,
    build_public_view,
)
from stackslib.ai.encoding import _CID_WILDCARD, _TID_WILDCARD
from stackslib.ai.heuristic import _IMMEDIATE_WIN_SCORE
from stackslib.enums import AIDifficulty, CardColor, CardType, UNO_CARD_TYPE_COUNTS
from stackslib.game import Card, Player, Table


class AISimulatorTest(unittest.TestCase):
    def test_monte_carlo_hard_ai_returns_valid_smart_decisions(self):
        bot = Player("bot", is_computer=True, ai_difficulty="hard")
        opp = Player("opp", is_computer=True, ai_difficulty="easy")
        table = Table([bot, opp], {
            'starting_cards': 5,
            'card_stacking': True,
            'draw_card_queuing': True,
            'skip_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        opp.hand = [Card(CardType.CARD_1, CardColor.GREEN)]

        strategy = MonteCarloAI(rng=random.Random(42), simulations_per_move=12)
        view = build_public_view(table, bot)
        decision = strategy.choose_play(view)
        self.assertIn(decision.card, view.playable_cards)
        if decision.card.is_wild:
            self.assertIsNotNone(decision.chosen_color)

        # Immediate win must be picked immediately by HARD AI as well
        bot.hand = [Card(CardType.CARD_7, CardColor.RED)]
        win_decision = strategy.choose_play(build_public_view(table, bot))
        self.assertEqual(win_decision.card, Card(CardType.CARD_7, CardColor.RED))

    def test_ai_prediction_and_rollout_bypass_blocked_players_for_draw_and_skip(self):
        # 1. 2-player queued draw when opponent is blocked -> skip consumed, penalty cancelled, extra turn
        alice = Player("alice", is_computer=False)
        hans = Player("hans", is_computer=True, ai_difficulty=AIDifficulty.HARD)
        rules = {
            'starting_cards': 2,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        table = Table([alice, hans], rules)
        table.stack = [Card(CardType.CARD_5, CardColor.GREEN)]
        table.turn_index = 1
        table.skipped_turns[alice] = 1
        alice.hand = [Card(CardType.CARD_1, CardColor.RED)]
        hans.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_2, CardColor.GREEN),
        ]

        view = build_public_view(table, hans)
        next_idx, _, victim_idx, gets_extra = _predict_turn_outcome(view, CardType.CARD_PLUS_4, 2)
        self.assertEqual(next_idx, 1)
        self.assertIsNone(victim_idx)
        self.assertTrue(gets_extra)

        sim = _FastSimState(
            hands=[
                [(CardType.CARD_1, CardColor.RED)],
                [
                    (CardType.CARD_PLUS_4, None),
                    (CardType.CARD_PLUS_4, None),
                    (CardType.CARD_2, CardColor.GREEN),
                ],
            ],
            top_type=CardType.CARD_5,
            top_color=CardColor.GREEN,
            turn_index=1,
            direction=1,
            pending_draw=0,
            pending_draw_type=None,
            pending_skips=0,
            skipped_turns=[1, 0],
            has_drawn=False,
            rules=rules,
        )
        sim.apply_play(0, CardColor.GREEN, random.Random(0))
        self.assertEqual(sim.turn_index, 1)
        self.assertEqual(sim.pending_draw, 0)
        self.assertIsNone(sim.pending_draw_type)
        self.assertEqual(sim.skipped_turns[0], 0)

        # 2. 3-player queued draw & queued skip bypass blocked middle player to player 2
        p0 = Player("p0", is_computer=True, ai_difficulty=AIDifficulty.HARD)
        p1 = Player("p1", is_computer=False)
        p2 = Player("p2", is_computer=False)
        table3 = Table([p0, p1, p2], rules)
        table3.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table3.skipped_turns[p1] = 1
        p0.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        p1.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        p2.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        view3 = build_public_view(table3, p0)
        self.assertEqual(_predict_turn_outcome(view3, CardType.CARD_PLUS_2, 1), (2, 1, 2, False))
        self.assertEqual(_predict_turn_outcome(view3, CardType.CARD_SKIP, 1), (2, 1, 2, False))

        sim3_draw = _FastSimState(
            hands=[
                [(CardType.CARD_PLUS_2, CardColor.RED), (CardType.CARD_1, CardColor.BLUE)],
                [(CardType.CARD_2, CardColor.BLUE)],
                [(CardType.CARD_3, CardColor.BLUE)],
            ],
            top_type=CardType.CARD_5,
            top_color=CardColor.RED,
            turn_index=0,
            direction=1,
            pending_draw=0,
            pending_draw_type=None,
            pending_skips=0,
            skipped_turns=[0, 1, 0],
            has_drawn=False,
            rules=rules,
        )
        sim3_draw.apply_play(0, None, random.Random(0))
        self.assertEqual(sim3_draw.turn_index, 2)
        self.assertEqual(sim3_draw.pending_draw, 2)
        self.assertEqual(sim3_draw.skipped_turns[1], 0)

        sim3_skip = _FastSimState(
            hands=[
                [(CardType.CARD_SKIP, CardColor.RED), (CardType.CARD_1, CardColor.BLUE)],
                [(CardType.CARD_2, CardColor.BLUE)],
                [(CardType.CARD_3, CardColor.BLUE)],
            ],
            top_type=CardType.CARD_5,
            top_color=CardColor.RED,
            turn_index=0,
            direction=1,
            pending_draw=0,
            pending_draw_type=None,
            pending_skips=0,
            skipped_turns=[0, 1, 0],
            has_drawn=False,
            rules=rules,
        )
        sim3_skip.apply_play(0, None, random.Random(0))
        self.assertEqual(sim3_skip.turn_index, 2)
        self.assertEqual(sim3_skip.pending_skips, 1)
        self.assertEqual(sim3_skip.skipped_turns[1], 0)

        # 3. 3-player non-queued draw deals to unblocked player 2 (not blocked player 1)
        rules_no_queue = {
            'starting_cards': 2,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
            'skip_multiple_turns': True,
        }
        table3_nq = Table([p0, p1, p2], rules_no_queue)
        table3_nq.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table3_nq.skipped_turns[p1] = 1
        view3_nq = build_public_view(table3_nq, p0)
        self.assertEqual(_predict_turn_outcome(view3_nq, CardType.CARD_PLUS_2, 1), (0, 1, 2, True))

        sim3_nq = _FastSimState(
            hands=[
                [(CardType.CARD_PLUS_2, CardColor.RED), (CardType.CARD_1, CardColor.BLUE)],
                [(CardType.CARD_2, CardColor.BLUE)],
                [(CardType.CARD_3, CardColor.BLUE)],
            ],
            top_type=CardType.CARD_5,
            top_color=CardColor.RED,
            turn_index=0,
            direction=1,
            pending_draw=0,
            pending_draw_type=None,
            pending_skips=0,
            skipped_turns=[0, 1, 0],
            has_drawn=False,
            rules=rules_no_queue,
        )
        sim3_nq.apply_play(0, None, random.Random(0))
        self.assertEqual(sim3_nq.turn_index, 2)
        self.assertEqual(sim3_nq.pending_draw, 2)
        self.assertIsNone(sim3_nq.pending_draw_type)
        self.assertEqual(sim3_nq.skipped_turns[1], 0)
        self.assertEqual(sim3_nq._sim.totals[1], 1)
        self.assertEqual(sim3_nq._sim.totals[2], 1)
        sim3_nq.step_turn(random.Random(0))
        self.assertEqual(sim3_nq.turn_index, 0)
        self.assertEqual(sim3_nq.pending_draw, 0)
        self.assertEqual(sim3_nq._sim.totals[1], 1)
        self.assertEqual(sim3_nq._sim.totals[2], 3)

    def test_ai_sampling_priors_match_official_uno_probabilities(self):
        sample_size = 54000
        belief_samples = OpponentBelief().sample_hand(sample_size, random.Random(12345))
        belief_counts = Counter(card_type for card_type, _ in belief_samples)

        sim_rng = random.Random(67890)
        sim_samples = [_FastSimState._random_card(sim_rng) for _ in range(sample_size)]
        sim_counts = Counter(card_type for card_type, _ in sim_samples)

        for card_type, expected_deck_count in UNO_CARD_TYPE_COUNTS.items():
            expected_prob = expected_deck_count / 108
            self.assertAlmostEqual(belief_counts[card_type] / sample_size, expected_prob, delta=0.004)
            self.assertAlmostEqual(sim_counts[card_type] / sample_size, expected_prob, delta=0.004)

    def test_large_hand_stacking_dumps_cards_instead_of_playing_wildcard(self):
        rng = random.Random(2026)
        rules = {
            'starting_cards': 500,
            'card_stacking': True,
            'draw_card_stacking': False,
        }
        players = [
            Player(f"bot_{i}", is_computer=True, ai_difficulty=AIDifficulty.HARD)
            for i in range(4)
        ]
        # Deterministic 500-card hands
        random.seed(2026)
        table = Table(players, rules)
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]

        view = build_public_view(table, players[0])

        med_decision = HeuristicAI(rng=random.Random(1)).choose_play(view)
        self.assertNotEqual(med_decision.card.card_type, CardType.CARD_WILDCARD)
        med_same_type = sum(1 for c in players[0].hand if c.card_type == med_decision.card.card_type)
        self.assertGreaterEqual(med_same_type, 10)

        hard_decision = MonteCarloAI(rng=rng).choose_play(view)
        self.assertNotEqual(hard_decision.card.card_type, CardType.CARD_WILDCARD)
        hard_same_type = sum(1 for c in players[0].hand if c.card_type == hard_decision.card.card_type)
        self.assertGreaterEqual(hard_same_type, 10)

        # Also verify when +4 is absent so WILDCARD is the only wild option
        players[0].hand = [c for c in players[0].hand if c.card_type != CardType.CARD_PLUS_4]
        view_no_p4 = build_public_view(table, players[0])
        hard_no_p4 = MonteCarloAI(rng=random.Random(99)).choose_play(view_no_p4)
        self.assertNotEqual(hard_no_p4.card.card_type, CardType.CARD_WILDCARD)

    def test_hand_summary_predict_play_matches_simulate_play(self):
        random.seed(77)
        bot = Player("bot", is_computer=True)
        opp = Player("opp")
        for stack_reg in (False, True):
            for stack_draw in (False, True):
                rules = {'starting_cards': 40, 'card_stacking': stack_reg, 'draw_card_stacking': stack_draw}
                table = Table([bot, opp], rules)
                summary = _HandSummary.from_cards(bot.hand)
                seen = set()
                for card in bot.hand:
                    key = (card.card_type, card.color)
                    if key in seen:
                        continue
                    seen.add(key)
                    chosen = CardColor.GREEN if card.is_wild else None
                    rem, played, top_t, top_c = _simulate_play_hand_and_top(
                        bot.hand, card, rules, chosen_color=chosen
                    )
                    p_played, p_tid, p_col, _, _ = summary.predict_play(
                        card, stack_reg, stack_draw, chosen
                    )
                    self.assertEqual(p_played, played)
                    self.assertEqual(len(bot.hand) - p_played, len(rem))
                    if top_c is not None:
                        self.assertEqual(ALL_COLORS[p_col], top_c)

    def test_large_hand_hard_ai_performance_and_non_saturation(self):
        random.seed(123)
        for card_stacking in (True, False):
            rules = {'starting_cards': 500, 'card_stacking': card_stacking}
            players = [Player(f"bot_{i}", is_computer=True, ai_difficulty="hard") for i in range(4)]
            table = Table(players, rules)
            table.stack = [Card(CardType.CARD_5, CardColor.RED)]

            view = build_public_view(table, players[0])
            strategy = MonteCarloAI(rng=random.Random(42))
            t0 = time.perf_counter()
            decision = strategy.choose_play(view)
            elapsed = time.perf_counter() - t0

            self.assertIn(decision.card, view.playable_cards)
            # Previously >12s without stacking; now should complete well under 1s even on slow CI
            self.assertLess(elapsed, 1.0)

    def test_compact_sim_state_eval_does_not_saturate_on_large_hands(self):
        random.seed(55)
        rules = {'starting_cards': 500, 'card_stacking': True, 'draw_card_stacking': False}
        players = [Player("bot", is_computer=True), Player("opp")]
        table = Table(players, rules)

        stackable_type = tuple(
            (False if tid in (_TID_PLUS_2, _TID_PLUS_4) else True)
            for tid in range(_NUM_CARD_TYPES)
        )

        # Build two states: state_dump has dumped 40 cards of type 5; state_wild dumped 1 wildcard
        hand_a = [c for c in players[0].hand if c.card_type != CardType.CARD_5]
        hand_b = list(players[0].hand)
        for i, c in enumerate(hand_b):
            if c.card_type == CardType.CARD_WILDCARD:
                hand_b.pop(i)
                break

        def make_sim(bot_hand):
            s_bot = _HandSummary.from_cards(bot_hand)
            s_opp = _HandSummary.from_cards(players[1].hand)
            return _CompactSimState(
                counts=[s_bot.counts.copy(), s_opp.counts.copy()],
                t_counts=[s_bot.t_counts.copy(), s_opp.t_counts.copy()],
                c_counts=[s_bot.c_counts.copy(), s_opp.c_counts.copy()],
                totals=[s_bot.total, s_opp.total],
                top_type=0,
                top_color=0,
                turn_index=1,
                direction=1,
                pending_draw=0,
                pending_draw_type=-1,
                pending_skips=0,
                skipped_turns=[0, 0],
                has_drawn=False,
                stack_regular=True,
                stack_draw=False,
                stackable_type=stackable_type,
                draw_queuing=False,
                draw_until_playable=True,
                keep_turn_after_draw=False,
                skip_queuing=False,
                skip_multi_turns=False,
                skip_multi_players=False,
            )

        val_dump = MonteCarloAI._evaluate_compact_state(make_sim(hand_a), 0)
        val_wild = MonteCarloAI._evaluate_compact_state(make_sim(hand_b), 0)
        self.assertGreater(val_dump, val_wild)
        self.assertLess(val_dump, 0.95)

    def test_ai_and_simulator_stack_wildcards_under_card_stacking(self):
        bot = Player("bot", is_computer=True)
        opp = Player("opp")
        rules_on = {'starting_cards': 2, 'card_stacking': True, 'draw_card_stacking': False}
        rules_off = {'starting_cards': 2, 'card_stacking': False, 'draw_card_stacking': True}
        table_on = Table([bot, opp], rules_on)
        table_on.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
        ]
        opp.hand = [Card(CardType.CARD_1, CardColor.BLUE)]

        view_on = build_public_view(table_on, bot)
        heur = HeuristicAI(rng=random.Random(1))
        self.assertEqual(
            heur.score_decision(view_on, Card(CardType.CARD_WILDCARD, None), CardColor.RED),
            _IMMEDIATE_WIN_SCORE,
        )

        table_off = Table([bot, opp], rules_off)
        table_off.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
        ]
        view_off = build_public_view(table_off, bot)
        self.assertLess(
            heur.score_decision(view_off, Card(CardType.CARD_WILDCARD, None), CardColor.RED),
            _IMMEDIATE_WIN_SCORE,
        )

        sim_on = _CompactSimState.from_sim_hands(
            hands=[
                [(CardType.CARD_WILDCARD, None), (CardType.CARD_WILDCARD, None)],
                [(CardType.CARD_1, CardColor.BLUE)],
            ],
            top_type=CardType.CARD_5,
            top_color=CardColor.RED,
            turn_index=0,
            direction=1,
            pending_draw=0,
            pending_draw_type=None,
            pending_skips=0,
            skipped_turns=[0, 0],
            has_drawn=False,
            rules=rules_on,
        )
        self.assertTrue(sim_on.stackable_type[_TID_WILDCARD])
        sim_on.apply_play(_CID_WILDCARD, 0, random.Random(1))
        self.assertEqual(sim_on.totals[0], 0)
        self.assertEqual(sim_on.winner, 0)

        sim_off = _CompactSimState.from_sim_hands(
            hands=[
                [(CardType.CARD_WILDCARD, None), (CardType.CARD_WILDCARD, None)],
                [(CardType.CARD_1, CardColor.BLUE)],
            ],
            top_type=CardType.CARD_5,
            top_color=CardColor.RED,
            turn_index=0,
            direction=1,
            pending_draw=0,
            pending_draw_type=None,
            pending_skips=0,
            skipped_turns=[0, 0],
            has_drawn=False,
            rules=rules_off,
        )
        self.assertFalse(sim_off.stackable_type[_TID_WILDCARD])
        sim_off.apply_play(_CID_WILDCARD, 0, random.Random(1))
        self.assertEqual(sim_off.totals[0], 1)
        self.assertEqual(sim_off.winner, -1)


if __name__ == '__main__':
    unittest.main()
