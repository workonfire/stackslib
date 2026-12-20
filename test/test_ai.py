import asyncio
from collections import Counter
import random
import unittest

from stackslib.ai import (
    AIDecision,
    BeliefTracker,
    HeuristicAI,
    MonteCarloAI,
    OpponentBelief,
    PublicActionRecord,
    RandomAI,
    _FastSimState,
    build_public_view,
    create_ai,
    parse_ai_difficulty,
)
from stackslib.enums import AIDifficulty, CardColor, CardType, UNO_CARD_TYPE_COUNTS
from stackslib.game import Card, Game, Player, Table, Turn
from stackslib.protocol import game_view_for_player, lobby_view
from stackslib.server import Room, UnoServer


class RecordingWebSocket:
    def __init__(self):
        self.messages = []
        self.closed = False

    async def send(self, message):
        import json
        self.messages.append(json.loads(message))

    async def close(self):
        self.closed = True


class AITest(unittest.TestCase):
    def test_parse_ai_difficulty_and_factory(self):
        self.assertEqual(parse_ai_difficulty(None), AIDifficulty.MEDIUM)
        self.assertEqual(parse_ai_difficulty('easy'), AIDifficulty.EASY)
        self.assertEqual(parse_ai_difficulty(' MEDIUM '), AIDifficulty.MEDIUM)
        self.assertEqual(parse_ai_difficulty('Hard'), AIDifficulty.HARD)
        self.assertEqual(parse_ai_difficulty(AIDifficulty.HARD), AIDifficulty.HARD)

        self.assertIsInstance(create_ai('easy'), RandomAI)
        self.assertIsInstance(create_ai('medium'), HeuristicAI)
        self.assertIsInstance(create_ai('hard'), MonteCarloAI)

        for bad in ('impossible', '', 123, True):
            with self.assertRaises(ValueError):
                parse_ai_difficulty(bad)  # type: ignore[arg-type]

    def test_public_view_never_leaks_opponent_hands_and_ai_is_fair(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        opp = Player("opp", is_computer=False)
        table = Table([bot, opp], {'starting_cards': 3, 'card_stacking': False})
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]

        opp.hand = [Card(CardType.CARD_1, CardColor.RED), Card(CardType.CARD_2, CardColor.RED)]
        view_a = build_public_view(table, bot)
        decision_a = HeuristicAI(rng=random.Random(1)).choose_play(view_a)

        # Completely change opponent's hidden cards while preserving card count
        opp.hand = [Card(CardType.CARD_9, CardColor.YELLOW), Card(CardType.CARD_PLUS_4, None)]
        view_b = build_public_view(table, bot)
        decision_b = HeuristicAI(rng=random.Random(1)).choose_play(view_b)

        self.assertEqual(view_a, view_b)
        self.assertEqual(decision_a, decision_b)

    def test_heuristic_always_takes_immediate_win_including_auto_stacking(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        opp = Player("opp")
        table = Table([bot, opp], {'starting_cards': 3, 'card_stacking': True})
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        # Playing 5 BLUE auto-stacks 5 GREEN, leaving 0 cards -> immediate win!
        bot.hand = [
            Card(CardType.CARD_5, CardColor.BLUE),
            Card(CardType.CARD_5, CardColor.GREEN),
        ]
        opp.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card.card_type, CardType.CARD_5)

        # Even with another playable card present, stacking to 0 wins immediately
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_5, CardColor.BLUE),
            Card(CardType.CARD_5, CardColor.GREEN),
        ]
        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card.card_type, CardType.CARD_5)

    def test_heuristic_chooses_stack_order_that_leaves_best_top_color(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        opp = Player("opp")
        table = Table([bot, opp], {'starting_cards': 3, 'card_stacking': True})
        table.stack = [Card(CardType.CARD_5, CardColor.GREEN)]
        # Both 5 RED and 5 BLUE are playable on 5 GREEN.
        # Playing 5 RED first causes 5 BLUE to stack last -> top color becomes BLUE (matches 3 cards in hand!).
        # Playing 5 BLUE first causes 5 RED to stack last -> top color becomes RED (0 RED cards left!).
        bot.hand = [
            Card(CardType.CARD_5, CardColor.RED),
            Card(CardType.CARD_5, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.BLUE),
            Card(CardType.CARD_2, CardColor.BLUE),
            Card(CardType.CARD_3, CardColor.BLUE),
        ]
        opp.hand = [Card(CardType.CARD_9, CardColor.YELLOW)] * 5

        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card, Card(CardType.CARD_5, CardColor.RED))

    def test_heuristic_chains_extra_turn_reverse_to_win_in_two_player_game(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        opp = Player("opp")
        table = Table([bot, opp], {'starting_cards': 3, 'card_stacking': False})
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        # Playing REVERSE RED gives an immediate extra turn -> followed by 7 RED wins right now!
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_REVERSE, CardColor.RED),
        ]
        opp.hand = [Card(CardType.CARD_1, CardColor.RED)]

        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card, Card(CardType.CARD_REVERSE, CardColor.RED))

    def test_heuristic_attacks_threatening_one_card_opponent(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        opp = Player("opp")
        table = Table([bot, opp], {'starting_cards': 3, 'card_stacking': False})
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_2, CardColor.BLUE),
            Card(CardType.CARD_3, CardColor.GREEN),
        ]
        opp.hand = [Card(CardType.CARD_9, CardColor.YELLOW)]  # 1 card left!

        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card, Card(CardType.CARD_PLUS_2, CardColor.RED))

    def test_heuristic_uses_reverse_strategically_in_multiplayer(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        next_opp = Player("next_opp")
        prev_opp = Player("prev_opp")
        table = Table([bot, next_opp, prev_opp], {'starting_cards': 3, 'card_stacking': False})
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_REVERSE, CardColor.RED),
            Card(CardType.CARD_2, CardColor.RED),
        ]

        # Next opponent has 1 card, previous opponent has 6 cards -> REVERSE protects against next_opp!
        next_opp.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        prev_opp.hand = [Card(CardType.CARD_1, CardColor.BLUE)] * 6
        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card, Card(CardType.CARD_REVERSE, CardColor.RED))

        # Swap: next opponent has 6 cards, previous opponent has 1 card -> do NOT reverse into prev_opp!
        next_opp.hand = [Card(CardType.CARD_1, CardColor.BLUE)] * 6
        prev_opp.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertNotEqual(decision.card.card_type, CardType.CARD_REVERSE)

    def test_heuristic_conserves_wild_when_safe_and_saves_wild_for_final_card(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        opp = Player("opp")
        table = Table([bot, opp], {'starting_cards': 3, 'card_stacking': False})
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        opp.hand = [Card(CardType.CARD_1, CardColor.BLUE)] * 6

        # Safe mid-game: play a regular RED card instead of burning WILDCARD
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_2, CardColor.RED),
            Card(CardType.CARD_3, CardColor.RED),
        ]
        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertFalse(decision.card.is_wild)
        self.assertEqual(decision.card.color, CardColor.RED)

        # 2 cards left [7 RED, WILDCARD]: play 7 RED to leave unblockable WILDCARD as final card
        bot.hand = [
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_WILDCARD, None),
        ]
        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card, Card(CardType.CARD_7, CardColor.RED))

    def test_heuristic_understands_skip_multiple_players_wrap_around(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        p2 = Player("p2")
        p3 = Player("p3")
        table = Table([bot, p2, p3], {
            'starting_cards': 3,
            'card_stacking': True,
            'skip_multiple_players': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p2.hand = [Card(CardType.CARD_1, CardColor.BLUE)] * 5
        p3.hand = [Card(CardType.CARD_2, CardColor.BLUE)] * 5

        # 2 skips in 3-player game -> skips p2 and p3 -> extra turn for bot!
        bot.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_9, CardColor.BLUE),
        ]
        decision = Turn(table).choose_decision()
        self.assertIsNotNone(decision)
        self.assertEqual(decision.card.card_type, CardType.CARD_SKIP)

    def test_belief_tracker_infers_missing_and_preferred_colors(self):
        bot = Player("bot", is_computer=True, ai_difficulty="medium")
        opp = Player("opp")
        table = Table([bot, opp], {'starting_cards': 5, 'draw_until_playable': True})
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        # Opponent drew twice on RED (likely has no RED) and previously chose GREEN on a wild
        table.history = [
            PublicActionRecord(
                player_name="opp",
                action="play",
                card_type=CardType.CARD_WILDCARD,
                chosen_color=CardColor.GREEN,
                top_card_type_before=CardType.CARD_3,
                top_card_color_before=CardColor.YELLOW,
            ),
            PublicActionRecord(
                player_name="opp",
                action="draw",
                top_card_type_before=CardType.CARD_5,
                top_card_color_before=CardColor.BLUE,
                drawn_count=1,
                was_penalty_draw=False,
            ),
            PublicActionRecord(
                player_name="opp",
                action="draw",
                top_card_type_before=CardType.CARD_5,
                top_card_color_before=CardColor.BLUE,
                drawn_count=1,
                was_penalty_draw=False,
            ),
        ]
        bot.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_9, CardColor.BLUE),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        opp.hand = [Card(CardType.CARD_1, CardColor.GREEN)]  # 1 card threat!

        view = build_public_view(table, bot)
        beliefs = BeliefTracker.build(view)
        self.assertLess(beliefs["opp"].color_weights[CardColor.BLUE], 1.0)
        self.assertGreater(beliefs["opp"].color_weights[CardColor.GREEN], 1.0)

        # Tied hand between BLUE and GREEN -> bot should pick BLUE (opponent likely lacks BLUE) over GREEN!
        decision = HeuristicAI(rng=random.Random(7)).choose_play(view)
        self.assertEqual(decision.card, Card(CardType.CARD_WILDCARD, None))
        self.assertEqual(decision.chosen_color, CardColor.BLUE)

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

    def test_server_add_computer_difficulty_and_protocol_exposure(self):
        server = UnoServer({'starting_cards': 3}, computer_turn_delay=0)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)

        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer"}'))
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer", "difficulty": "easy"}'))
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer", "name": "pro_bot", "difficulty": "hard"}'))
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer", "count": 2, "difficulty": "hard"}'))

        self.assertEqual(room.players['computer1'].ai_difficulty, AIDifficulty.MEDIUM)
        self.assertEqual(room.players['computer2'].ai_difficulty, AIDifficulty.EASY)
        self.assertEqual(room.players['pro_bot'].ai_difficulty, AIDifficulty.HARD)
        self.assertEqual(room.players['computer3'].ai_difficulty, AIDifficulty.HARD)
        self.assertEqual(room.players['computer4'].ai_difficulty, AIDifficulty.HARD)

        # Invalid difficulty produces error and does not add a bot
        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "add_computer", "difficulty": "godmode"}'))
        self.assertEqual(alice_socket.messages[-1]['type'], 'error')
        self.assertNotIn('computer5', room.players)

        # Lobby and game state views expose ai_difficulty cleanly
        lobby = lobby_view(room.name, list(room.players.values()), room.rules)
        by_name = {p['name']: p for p in lobby['players']}
        self.assertIsNone(by_name['alice']['ai_difficulty'])
        self.assertEqual(by_name['computer1']['ai_difficulty'], 'medium')
        self.assertEqual(by_name['computer2']['ai_difficulty'], 'easy')
        self.assertEqual(by_name['pro_bot']['ai_difficulty'], 'hard')

        game = Game(list(room.players.values()), room.rules)
        state = game_view_for_player(game, alice)
        state_by_name = {p['name']: p for p in state['players']}
        self.assertIsNone(state_by_name['alice']['ai_difficulty'])
        self.assertEqual(state_by_name['pro_bot']['ai_difficulty'], 'hard')

    def test_table_records_human_wild_color_and_draws_in_history(self):
        server = UnoServer({'starting_cards': 3, 'card_stacking': False}, computer_turn_delay=0)
        room = Room("test", server.rules.copy())
        alice_socket = RecordingWebSocket()
        bob_socket = RecordingWebSocket()
        alice = room.add_player("alice", alice_socket)
        bob = room.add_player("bob", bob_socket)
        room.game = Game([alice, bob], room.rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_1, CardColor.YELLOW)]
        bob.hand = [Card(CardType.CARD_2, CardColor.YELLOW), Card(CardType.CARD_3, CardColor.GREEN)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_WILDCARD", "color": null}, "color": "YELLOW"}',
        ))

        self.assertEqual(len(room.game.history), 1)
        record = room.game.history[0]
        self.assertEqual(record.player_name, 'alice')
        self.assertEqual(record.action, 'play')
        self.assertEqual(record.card_type, CardType.CARD_WILDCARD)
        self.assertEqual(record.chosen_color, CardColor.YELLOW)

    def test_ai_prediction_and_rollout_bypass_blocked_players_for_draw_and_skip(self):
        from stackslib.ai import _FastSimState, _predict_turn_outcome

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
        from stackslib.ai import _HandSummary, _simulate_play_hand_and_top, ALL_COLORS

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
        import time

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
        from stackslib.ai import _CompactSimState, _HandSummary, _NUM_CARD_TYPES, _TID_PLUS_2, _TID_PLUS_4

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
        from stackslib.ai import _CompactSimState
        from stackslib.ai.encoding import _CID_WILDCARD, _TID_WILDCARD
        from stackslib.ai.heuristic import _IMMEDIATE_WIN_SCORE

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
