from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Optional, Sequence

from stackslib.ai.beliefs import BeliefTracker, OpponentBelief, _sample_compact_hand
from stackslib.ai.encoding import (
    _COLOR_TO_ID,
    _NUM_CARD_TYPES,
    _TID_PLUS_2,
    _TID_PLUS_4,
    _TID_WILDCARD,
    _TYPE_TO_ID,
    _HandSummary,
    _card_to_id,
)
from stackslib.ai.heuristic import HeuristicAI, _FORCED_WIN_THRESHOLD
from stackslib.ai.simulator import _CompactSimState
from stackslib.ai.types import AIDecision, AIStrategy, PublicGameView
from stackslib.enums import CardColor

if TYPE_CHECKING:
    from stackslib.game import Card


class MonteCarloAI(AIStrategy):
    """
    HARD difficulty: combines opponent belief modeling with determinized Monte Carlo
    rollouts over a fast rule-exact simulator, backed by HeuristicAI priors.
    """

    def __init__(
        self,
        rng: Optional[random.Random] = None,
        simulations_per_move: int = 18,
        max_candidates: int = 6,
        rollout_depth: int = 12,
    ) -> None:
        self.rng: random.Random = rng or random.Random()
        self.simulations_per_move: int = simulations_per_move
        self.max_candidates: int = max_candidates
        self.rollout_depth: int = rollout_depth
        self.heuristic: HeuristicAI = HeuristicAI(rng=self.rng, use_beliefs=True)

    @staticmethod
    def _evaluate_compact_state(sim: _CompactSimState, bot_idx: int) -> float:
        if sim.winner == bot_idx:
            return 1.0
        if sim.winner >= 0:
            return -1.0

        bot_eff = sim.effective_hand_size(bot_idx)
        min_opp = 1e9
        opp_sum = 0.0
        opp_n = 0
        for i in range(sim.num_players):
            if i != bot_idx:
                eff = sim.effective_hand_size(i)
                if i == sim.turn_index and sim.pending_draw > 0 and not sim.draw_queuing:
                    eff += sim.pending_draw
                if eff < min_opp:
                    min_opp = eff
                opp_sum += eff
                opp_n += 1
        if opp_n == 0:
            min_opp = 7.0
            avg_opp = 7.0
        else:
            avg_opp = opp_sum / opp_n

        card_diff = 0.65 * (min_opp - bot_eff) + 0.35 * (avg_opp - bot_eff)
        bot_t = sim.t_counts[bot_idx]
        wild_count = bot_t[_TID_WILDCARD] + bot_t[_TID_PLUS_4]
        wild_bonus = 0.4 * (wild_count if wild_count < 3 else 3)
        skip_penalty = -0.5 * sim.skipped_turns[bot_idx]
        turn_bonus = 0.3 if (sim.turn_index == bot_idx and sim.pending_draw == 0 and sim.pending_skips == 0) else 0.0
        penalty_drag = -0.25 * sim.pending_draw if sim.turn_index == bot_idx else 0.0

        scale = max(5.5, 0.25 * max(bot_eff, min_opp, avg_opp))
        raw = (card_diff + wild_bonus + skip_penalty + turn_bonus + penalty_drag) / scale
        return 0.95 * math.tanh(raw)

    def choose_color(self, view: PublicGameView, remaining_hand: Optional[Sequence['Card']] = None) -> CardColor:
        return self.heuristic.choose_color(view, remaining_hand)

    def choose_play(self, view: PublicGameView) -> AIDecision:
        beliefs = BeliefTracker.build(view)
        summary = _HandSummary.from_cards(view.hand)
        ranked = self.heuristic.candidate_decisions(view, beliefs=beliefs, _summary=summary)

        # Trivial decision or guaranteed win / winning chain -> instant return
        if len(ranked) == 1 or ranked[0][0] >= _FORCED_WIN_THRESHOLD:
            return ranked[0][1]

        top_candidates = ranked[: self.max_candidates]
        bot_idx = view.player_index
        rules = view.rules

        stack_regular = bool(rules.get('card_stacking', False))
        stack_draw = bool(rules.get('draw_card_stacking', False))
        stackable_type = tuple(
            (stack_draw if tid in (_TID_PLUS_2, _TID_PLUS_4) else stack_regular)
            for tid in range(_NUM_CARD_TYPES)
        )
        draw_queuing = bool(rules.get('draw_card_queuing', False))
        draw_until_playable = bool(rules.get('draw_until_playable', False))
        keep_turn_after_draw = bool(rules.get('keep_turn_after_draw_penalty', False))
        skip_queuing = bool(rules.get('skip_card_queuing', False))
        skip_multi_turns = bool(rules.get('skip_multiple_turns', False))
        skip_multi_players = bool(rules.get('skip_multiple_players', False))

        # Precompute opponent sampling distributions once per move
        default_dist: Optional[tuple[list[float], list[float]]] = None
        player_dists: list[Optional[tuple[list[float], list[float]]]] = []
        for i, p in enumerate(view.players):
            if i == bot_idx:
                player_dists.append(None)
            else:
                belief = beliefs.get(p.name)
                if belief is not None:
                    player_dists.append(belief.build_card_id_distribution())
                else:
                    if default_dist is None:
                        default_dist = OpponentBelief().build_card_id_distribution()
                    player_dists.append(default_dist)

        # Sample shared compact determinizations across candidates (Common Random Numbers)
        determinizations: list[tuple[list[list[int]], list[list[int]], list[list[int]], list[int]]] = []
        rng = self.rng
        for _ in range(self.simulations_per_move):
            det_counts: list[list[int]] = []
            det_t_counts: list[list[int]] = []
            det_c_counts: list[list[int]] = []
            det_totals: list[int] = []
            for i, p in enumerate(view.players):
                if i == bot_idx:
                    det_counts.append(summary.counts)
                    det_t_counts.append(summary.t_counts)
                    det_c_counts.append(summary.c_counts)
                    det_totals.append(summary.total)
                else:
                    probs, cum_w = player_dists[i]  # type: ignore[misc]
                    c, tc, cc, tot = _sample_compact_hand(p.card_count, probs, cum_w, rng)
                    det_counts.append(c)
                    det_t_counts.append(tc)
                    det_c_counts.append(cc)
                    det_totals.append(tot)
            determinizations.append((det_counts, det_t_counts, det_c_counts, det_totals))

        scores = [s for s, _ in top_candidates]
        s_min, s_max = min(scores), max(scores)
        s_span = max(s_max - s_min, 1.0)

        top_type_id = _TYPE_TO_ID[view.top_card.card_type] if view.top_card.card_type is not None else -1
        top_color_id = _COLOR_TO_ID[view.top_card.color] if view.top_card.color is not None else -1
        pending_draw_type_id = (
            _TYPE_TO_ID[view.pending_draw_card_type]
            if view.pending_draw_card_type is not None
            else -1
        )
        base_skipped = [p.skipped_turns for p in view.players]
        rollout_depth = self.rollout_depth
        eval_state = self._evaluate_compact_state

        best_total = -1e9
        best_decisions: list[AIDecision] = []

        for heur_score, decision in top_candidates:
            card_cid = _card_to_id(decision.card.card_type, decision.card.color)
            chosen_col_id = _COLOR_TO_ID[decision.chosen_color] if decision.chosen_color is not None else -1
            _, _, predicted_top_col, _, _ = summary.predict_play(
                decision.card, stack_regular, stack_draw, decision.chosen_color
            )
            forced_col = predicted_top_col if not decision.card.is_wild else -1

            mc_sum = 0.0
            for det_counts, det_t_counts, det_c_counts, det_totals in determinizations:
                sim = _CompactSimState(
                    counts=[c.copy() for c in det_counts],
                    t_counts=[tc.copy() for tc in det_t_counts],
                    c_counts=[cc.copy() for cc in det_c_counts],
                    totals=det_totals.copy(),
                    top_type=top_type_id,
                    top_color=top_color_id,
                    turn_index=bot_idx,
                    direction=view.direction,
                    pending_draw=view.pending_draw,
                    pending_draw_type=pending_draw_type_id,
                    pending_skips=view.pending_skips,
                    skipped_turns=base_skipped.copy(),
                    has_drawn=view.has_drawn_this_turn,
                    stack_regular=stack_regular,
                    stack_draw=stack_draw,
                    stackable_type=stackable_type,
                    draw_queuing=draw_queuing,
                    draw_until_playable=draw_until_playable,
                    keep_turn_after_draw=keep_turn_after_draw,
                    skip_queuing=skip_queuing,
                    skip_multi_turns=skip_multi_turns,
                    skip_multi_players=skip_multi_players,
                )
                sim.apply_play(card_cid, chosen_col_id, rng, forced_top_color=forced_col)
                for _ in range(rollout_depth):
                    if sim.winner >= 0:
                        break
                    sim.step_turn(rng)
                mc_sum += eval_state(sim, bot_idx)

            mc_avg = mc_sum / self.simulations_per_move
            heur_norm = 2.0 * ((heur_score - s_min) / s_span) - 1.0
            combined = 0.80 * mc_avg + 0.20 * heur_norm

            if combined > best_total + 1e-6:
                best_total = combined
                best_decisions = [decision]
            elif abs(combined - best_total) <= 1e-6:
                best_decisions.append(decision)

        return rng.choice(best_decisions)
