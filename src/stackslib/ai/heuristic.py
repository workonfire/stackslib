from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Any, Optional, Sequence

from stackslib.ai.beliefs import BeliefTracker, OpponentBelief
from stackslib.ai.encoding import (
    ALL_COLORS,
    DRAW_TYPES,
    _ACTION_COLORED_TIDS,
    _COLOR_TO_ID,
    _NUM_CARD_TYPES,
    _NUM_COLORED_CIDS,
    _NUM_COLORED_TYPES,
    _TID_PLUS_2,
    _TID_PLUS_4,
    _TID_SKIP,
    _TID_WILDCARD,
    _WILD_CID_OFFSET,
    _HandSummary,
)
from stackslib.ai.types import (
    AIDecision,
    AIStrategy,
    PublicGameView,
    PublicPlayerState,
    _predict_turn_outcome,
    _simulate_play_hand_and_top,
    is_card_playable_raw,
)
from stackslib.enums import CardColor, CardType

if TYPE_CHECKING:
    from stackslib.game import Card


_IMMEDIATE_WIN_SCORE: float = 1_000_000_000.0
_WINNING_CHAIN_SCORE: float = 500_000_000.0
_FORCED_WIN_THRESHOLD: float = 400_000_000.0


class RandomAI(AIStrategy):
    """
    EASY difficulty: plays a random legal card and picks the most frequent remaining color.
    """

    def __init__(self, rng: Optional[random.Random] = None) -> None:
        self.rng: random.Random = rng or random.Random()

    def choose_color(self, view: PublicGameView, remaining_hand: Optional[Sequence['Card']] = None) -> CardColor:
        hand = remaining_hand if remaining_hand is not None else view.hand
        colors = [card.color for card in hand if card.color is not None]
        if not colors:
            return self.rng.choice(ALL_COLORS)
        max_count = max(colors.count(c) for c in set(colors))
        best = [c for c in ALL_COLORS if colors.count(c) == max_count]
        return self.rng.choice(best)

    def choose_play(self, view: PublicGameView) -> AIDecision:
        playable = view.playable_cards
        if not playable:
            raise ValueError("No playable cards available for AI decision.")
        card = self.rng.choice(playable)
        chosen_color: Optional[CardColor] = None
        if card.is_wild:
            remaining, _, _, _ = _simulate_play_hand_and_top(view.hand, card, view.rules)
            chosen_color = self.choose_color(view, remaining)
        return AIDecision(card=card, chosen_color=chosen_color)


class HeuristicAI(AIStrategy):
    """
    MEDIUM difficulty: fast rule-aware tactical scoring considering auto-stacking,
    extra turns, threat levels, queuing defense, wild conservation, and opponent beliefs.
    """

    def __init__(self, rng: Optional[random.Random] = None, use_beliefs: bool = True) -> None:
        self.rng: random.Random = rng or random.Random()
        self.use_beliefs: bool = use_beliefs

    @staticmethod
    def _threat_level(card_count: int) -> float:
        if card_count <= 1:
            return 1.0
        if card_count == 2:
            return 0.65
        if card_count == 3:
            return 0.3
        return 0.0

    def _can_finish_in_extra_turn_chain(
        self,
        hand: Sequence['Card'],
        top_type: Optional[CardType],
        top_color: Optional[CardColor],
        view: PublicGameView,
        depth: int = 4,
    ) -> bool:
        if not hand:
            return True
        if depth <= 0:
            return False

        seen: set[tuple[Optional[CardType], Optional[CardColor]]] = set()
        for card in hand:
            key = (card.card_type, card.color)
            if key in seen:
                continue
            seen.add(key)
            if not is_card_playable_raw(card.card_type, card.color, top_type, top_color, 0, None, 0):
                continue

            if card.is_wild:
                colors_to_try = list({c.color for c in hand if c.color is not None}) or [CardColor.RED]
            else:
                colors_to_try = [None]

            for color in colors_to_try:
                remaining, played_count, next_top_type, next_top_color = _simulate_play_hand_and_top(
                    hand, card, view.rules, chosen_color=color
                )
                if not remaining:
                    return True
                _, _, _, extra_turn = _predict_turn_outcome(view, card.card_type, played_count)
                if extra_turn and self._can_finish_in_extra_turn_chain(
                    remaining, next_top_type, next_top_color, view, depth - 1
                ):
                    return True
        return False

    def _score_color_choice_from_summary(
        self,
        col_id: int,
        summary: _HandSummary,
        removed_tid: int,
        removed_cid: int,
        next_opp: Optional[PublicPlayerState],
        beliefs: dict[str, OpponentBelief],
        rules: dict[str, Any],
    ) -> float:
        counts = summary.counts
        t_counts = summary.t_counts
        if removed_tid >= 0:
            rem_total_colored = summary.total_colored - (
                t_counts[removed_tid] if removed_tid < _NUM_COLORED_TYPES else 0
            )
            color_count = summary.c_counts[col_id] - (
                counts[(removed_tid << 2) + col_id] if removed_tid < _NUM_COLORED_TYPES else 0
            )
        elif removed_cid >= 0:
            if removed_cid < _NUM_COLORED_CIDS:
                rem_total_colored = summary.total_colored - 1
                color_count = summary.c_counts[col_id] - (1 if (removed_cid & 3) == col_id else 0)
            else:
                rem_total_colored = summary.total_colored
                color_count = summary.c_counts[col_id]
        else:
            rem_total_colored = summary.total_colored
            color_count = summary.c_counts[col_id]

        removed_cid_tid = (removed_cid >> 2) if (0 <= removed_cid < _NUM_COLORED_CIDS) else -1
        card_stacking = bool(rules.get('card_stacking', False))

        distinct_types = 0
        stackable_extra = 0
        bridge_types = 0
        has_action = False

        if color_count > 0:
            for tid in range(_NUM_COLORED_TYPES):
                if tid == removed_tid:
                    continue
                cid = (tid << 2) + col_id
                in_color = counts[cid] - (1 if cid == removed_cid else 0)
                if in_color <= 0:
                    continue
                distinct_types += 1
                total_of_type = t_counts[tid] - (1 if tid == removed_cid_tid else 0)
                if card_stacking and tid != _TID_PLUS_2 and total_of_type > 1:
                    extra = total_of_type - 1
                    stackable_extra += extra if extra < 3 else 3
                if tid in _ACTION_COLORED_TIDS:
                    has_action = True
                elif total_of_type > in_color:
                    bridge_types += 1

        score = 0.0
        # Favor colors with a high share of remaining hand + bounded depth so large hands
        # never reward keeping extra cards in hand over shedding them.
        if rem_total_colored > 0:
            score += 10.0 * (color_count / rem_total_colored)
        score += 1.2 * (color_count if color_count < 3 else 3)
        score += 2.0 * (distinct_types if distinct_types < 3 else 3)

        if stackable_extra > 0:
            stack_bonus = 1.5 * stackable_extra
            score += stack_bonus if stack_bonus < 6.0 else 6.0

        if bridge_types > 0:
            bridge_bonus = 1.2 * bridge_types
            score += bridge_bonus if bridge_bonus < 3.6 else 3.6

        if has_action:
            score += 1.0

        if color_count == 0 and rem_total_colored > 0:
            score -= 7.0

        # Opponent belief adjustment scaled down when opponent holds a large hand
        if next_opp is not None and next_opp.name in beliefs:
            color = ALL_COLORS[col_id]
            opp_weight = beliefs[next_opp.name].color_weights[color]
            threat = self._threat_level(next_opp.card_count)
            draw_penalty_scale = 1.4 if rules.get('draw_until_playable', False) else 0.8
            belief_relevance = min(1.0, 10.0 / max(next_opp.card_count, 1))
            score += (1.0 - opp_weight) * (4.0 + 9.0 * threat) * draw_penalty_scale * belief_relevance

        return score

    def _score_color_choice(
        self,
        color: CardColor,
        remaining_hand: Sequence['Card'],
        next_opp: Optional[PublicPlayerState],
        beliefs: dict[str, OpponentBelief],
        rules: dict[str, Any],
    ) -> float:
        summary = _HandSummary.from_cards(remaining_hand)
        return self._score_color_choice_from_summary(
            _COLOR_TO_ID[color], summary, -1, -1, next_opp, beliefs, rules
        )

    def score_decision(
        self,
        view: PublicGameView,
        card: 'Card',
        chosen_color: Optional[CardColor],
        beliefs: Optional[dict[str, OpponentBelief]] = None,
        _summary: Optional[_HandSummary] = None,
    ) -> float:
        rules = view.rules
        if beliefs is None:
            beliefs = BeliefTracker.build(view) if self.use_beliefs else {}
        summary = _summary if _summary is not None else _HandSummary.from_cards(view.hand)

        stack_regular = bool(rules.get('card_stacking', False))
        stack_draw = bool(rules.get('draw_card_stacking', False))
        cards_played, top_tid, top_col_id, removed_tid, removed_cid = summary.predict_play(
            card, stack_regular, stack_draw, chosen_color
        )
        rem_total = summary.total - cards_played

        # 1. Immediate win
        if rem_total <= 0:
            return _IMMEDIATE_WIN_SCORE

        next_idx, _, victim_idx, gets_extra_turn = _predict_turn_outcome(
            view, card.card_type, cards_played
        )

        # 2. Guaranteed extra-turn winning chain
        if gets_extra_turn and rem_total <= 5:
            remaining, _, top_type, top_color = _simulate_play_hand_and_top(
                view.hand, card, rules, chosen_color=chosen_color
            )
            if self._can_finish_in_extra_turn_chain(remaining, top_type, top_color, view, depth=4):
                return _WINNING_CHAIN_SCORE + (10 - len(remaining))

        score = 0.0
        num_players = len(view.players)
        normal_next_idx = (view.player_index + view.direction) % num_players if num_players else 0
        normal_next_opp = view.players[normal_next_idx] if num_players else None
        actual_next_player = view.players[next_idx] if num_players else None
        victim_player = view.players[victim_idx] if victim_idx is not None and num_players else None

        min_opp_cards = 7
        has_opp = False
        for i, p in enumerate(view.players):
            if i != view.player_index:
                if not has_opp or p.card_count < min_opp_cards:
                    min_opp_cards = p.card_count
                    has_opp = True
        max_threat = self._threat_level(min_opp_cards)
        normal_next_threat = self._threat_level(normal_next_opp.card_count) if normal_next_opp else 0.0

        counts = summary.counts
        t_counts = summary.t_counts
        c_counts = summary.c_counts

        def _rem_t_count(tid: int) -> int:
            if tid == removed_tid:
                return 0
            if removed_cid >= 0:
                rc_tid = (removed_cid >> 2) if removed_cid < _NUM_COLORED_CIDS else (removed_cid - _WILD_CID_OFFSET)
                if rc_tid == tid:
                    return t_counts[tid] - 1
            return t_counts[tid]

        def _rem_c_count(col: int) -> int:
            if removed_tid >= 0:
                if removed_tid < _NUM_COLORED_TYPES:
                    return c_counts[col] - counts[(removed_tid << 2) + col]
                return c_counts[col]
            if 0 <= removed_cid < _NUM_COLORED_CIDS and (removed_cid & 3) == col:
                return c_counts[col] - 1
            return c_counts[col]

        rem_wilds = _rem_t_count(_TID_WILDCARD) + _rem_t_count(_TID_PLUS_4)

        # 3. Auto-stacking / shedding multiple cards in one turn
        if cards_played > 1:
            score += 22.0 * (cards_played - 1)

        # 4. Extra turn value
        if gets_extra_turn:
            score += 22.0
            has_followup = (
                rem_wilds > 0
                or (top_col_id >= 0 and _rem_c_count(top_col_id) > 0)
                or (0 <= top_tid < _NUM_CARD_TYPES and _rem_t_count(top_tid) > 0)
            )
            if has_followup:
                score += 12.0
            else:
                score -= 16.0 if rules.get('draw_until_playable', False) else 7.0

        # 5. Card-type tactical effects
        if card.card_type in DRAW_TYPES:
            base_draw = 4 if card.card_type == CardType.CARD_PLUS_4 else 2
            total_draw = base_draw * cards_played
            victim_threat = (
                self._threat_level(victim_player.card_count)
                if victim_player is not None and victim_player.name != view.player_name
                else 0.0
            )

            if view.pending_draw > 0:
                score += 12.0 + 3.5 * total_draw
            elif victim_player is not None and victim_player.name != view.player_name:
                queuing = bool(rules.get('draw_card_queuing', False))
                skips_victim = not queuing and not rules.get('keep_turn_after_draw_penalty', False)

                base_factor = 0.65 if not queuing else 0.35
                score += (2.0 * total_draw) * (base_factor + 2.4 * victim_threat)
                if skips_victim:
                    score += 7.0 + 18.0 * victim_threat

                same_draw_remaining = _rem_t_count(top_tid)
                if queuing and same_draw_remaining == 0 and victim_threat < 0.5 and rem_total > 1:
                    score -= 9.0 if card.card_type == CardType.CARD_PLUS_2 else 11.0

                if (
                    queuing
                    and stack_draw
                    and cards_played > 1
                    and victim_player.card_count >= 15
                ):
                    score -= 20.0 * cards_played

                if queuing and victim_player.name in beliefs:
                    counter_weight = beliefs[victim_player.name].type_weights[card.card_type]
                    belief_rel = min(1.0, 10.0 / max(victim_player.card_count, 1))
                    score += (1.0 - counter_weight) * (4.0 + 8.0 * victim_threat) * belief_rel
            else:
                score -= 6.0

        elif card.card_type == CardType.CARD_SKIP:
            if view.pending_skips > 0:
                score += 10.0 + 4.0 * cards_played
            else:
                skip_queuing = bool(rules.get('skip_card_queuing', False))
                if skip_queuing and (victim_player is None or victim_player.name == view.player_name):
                    score -= 4.0
                else:
                    skip_target = (
                        victim_player
                        if skip_queuing and victim_player is not None
                        else normal_next_opp
                    )
                    skip_target_threat = (
                        self._threat_level(skip_target.card_count)
                        if skip_target is not None and skip_target.name != view.player_name
                        else 0.0
                    )
                    if rules.get('skip_multiple_players', False):
                        if not gets_extra_turn and actual_next_player is not None:
                            actual_next_threat = self._threat_level(actual_next_player.card_count)
                            score += 18.0 * (skip_target_threat - actual_next_threat)
                            if cards_played >= num_players:
                                score -= 10.0
                    elif rules.get('skip_multiple_turns', False):
                        if skip_queuing:
                            score += (2.0 + 10.0 * skip_target_threat) * min(cards_played, 3)
                        else:
                            score += (5.0 + 16.0 * skip_target_threat) * cards_played
                    else:
                        score += 5.0 + 18.0 * skip_target_threat

                    if (
                        skip_queuing
                        and _rem_t_count(_TID_SKIP) == 0
                        and skip_target_threat < 0.5
                        and rem_total > 1
                    ):
                        score -= 6.0

                    if (
                        skip_queuing
                        and rules.get('skip_multiple_turns', False)
                        and cards_played > 1
                        and skip_target is not None
                        and skip_target.name != view.player_name
                        and skip_target.card_count >= 15
                    ):
                        score -= 22.0 * cards_played

        elif card.card_type == CardType.CARD_REVERSE:
            if num_players > 2 and actual_next_player is not None and normal_next_opp is not None:
                new_next_threat = self._threat_level(actual_next_player.card_count)
                score += 22.0 * (normal_next_threat - new_next_threat)
                diff = actual_next_player.card_count - normal_next_opp.card_count
                score += 1.2 * max(-10, min(10, diff))

        # 6. Wildcard conservation vs endgame setup (only hoard the LAST wild)
        if card.is_wild and view.pending_draw == 0:
            if rem_total == 1:
                score -= 2.0
            elif rem_wilds == 0:
                conservation_penalty = 13.0 if card.card_type == CardType.CARD_WILDCARD else 14.0
                if card.card_type == CardType.CARD_PLUS_4 and gets_extra_turn:
                    conservation_penalty *= 0.25
                elif card.card_type == CardType.CARD_PLUS_4 and normal_next_threat >= 0.65:
                    conservation_penalty *= 0.2
                elif max_threat >= 0.65:
                    conservation_penalty *= 0.55
                score -= conservation_penalty
            else:
                score -= 3.5 if card.card_type == CardType.CARD_WILDCARD else 2.0

        # 7. Keeping a Wild as the very last card guarantees an unblockable win next turn
        if rem_total == 1:
            if rem_wilds == 1:
                score += 22.0
            elif top_col_id >= 0 and _rem_c_count(top_col_id) == 1:
                score += 10.0
            elif 0 <= top_tid < _NUM_CARD_TYPES and _rem_t_count(top_tid) == 1:
                score += 6.0
        elif rem_total == 2 and rem_wilds > 0:
            score += 5.0

        # 8. Resulting top color quality & hand structure
        next_opp_for_color = (
            actual_next_player
            if actual_next_player is not None and actual_next_player.name != view.player_name
            else None
        )
        if top_col_id >= 0:
            score += self._score_color_choice_from_summary(
                top_col_id, summary, removed_tid, removed_cid, next_opp_for_color, beliefs, rules
            )

        if not card.is_wild and card.color is not None:
            card_col_id = _COLOR_TO_ID[card.color]
            if _rem_c_count(card_col_id) == 0 and top_col_id != card_col_id:
                score += 2.5

        distinct_remaining_colors = (
            (1 if _rem_c_count(0) > 0 else 0)
            + (1 if _rem_c_count(1) > 0 else 0)
            + (1 if _rem_c_count(2) > 0 else 0)
            + (1 if _rem_c_count(3) > 0 else 0)
        )
        score -= 1.2 * distinct_remaining_colors

        if not card.is_special and max_threat < 0.5:
            score += 1.5

        if (
            next_opp_for_color is not None
            and next_opp_for_color.name in beliefs
            and card.card_type is not None
            and not gets_extra_turn
        ):
            opp_type_w = beliefs[next_opp_for_color.name].type_weights[card.card_type]
            opp_threat = self._threat_level(next_opp_for_color.card_count)
            belief_rel = min(1.0, 10.0 / max(next_opp_for_color.card_count, 1))
            score += (1.0 - opp_type_w) * (1.5 + 4.0 * opp_threat) * belief_rel

        return score

    def choose_color(self, view: PublicGameView, remaining_hand: Optional[Sequence['Card']] = None) -> CardColor:
        hand = remaining_hand if remaining_hand is not None else view.hand
        beliefs = BeliefTracker.build(view) if self.use_beliefs else {}
        summary = _HandSummary.from_cards(hand)
        num_players = len(view.players)
        next_opp = (
            view.players[(view.player_index + view.direction) % num_players]
            if num_players > 1
            else None
        )
        if next_opp is not None and next_opp.name == view.player_name:
            next_opp = None

        scored = [
            (
                self._score_color_choice_from_summary(col_id, summary, -1, -1, next_opp, beliefs, view.rules),
                color,
            )
            for col_id, color in enumerate(ALL_COLORS)
        ]
        best_score = max(s for s, _ in scored)
        best_colors = [c for s, c in scored if math.isclose(s, best_score, abs_tol=1e-6)]
        return self.rng.choice(best_colors)

    def candidate_decisions(
        self,
        view: PublicGameView,
        beliefs: Optional[dict[str, OpponentBelief]] = None,
        _summary: Optional[_HandSummary] = None,
    ) -> list[tuple[float, AIDecision]]:
        top_type = view.top_card.card_type
        top_color = view.top_card.color
        pending_draw = view.pending_draw
        pending_draw_type = view.pending_draw_card_type
        pending_skips = view.pending_skips

        unique_playable: list['Card'] = []
        seen_cards: set[tuple[Optional[CardType], Optional[CardColor]]] = set()
        for card in view.hand:
            key = (card.card_type, card.color)
            if key in seen_cards:
                continue
            if is_card_playable_raw(
                card.card_type, card.color, top_type, top_color,
                pending_draw, pending_draw_type, pending_skips,
            ):
                seen_cards.add(key)
                unique_playable.append(card)

        if not unique_playable:
            raise ValueError("No playable cards available for AI decision.")

        if beliefs is None:
            beliefs = BeliefTracker.build(view) if self.use_beliefs else {}
        summary = _summary if _summary is not None else _HandSummary.from_cards(view.hand)
        candidates: list[tuple[float, AIDecision]] = []

        for card in unique_playable:
            if card.is_wild:
                for color in ALL_COLORS:
                    score = self.score_decision(view, card, color, beliefs, _summary=summary)
                    candidates.append((score, AIDecision(card=card, chosen_color=color)))
            else:
                score = self.score_decision(view, card, None, beliefs, _summary=summary)
                candidates.append((score, AIDecision(card=card, chosen_color=None)))

        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates

    def choose_play(self, view: PublicGameView) -> AIDecision:
        candidates = self.candidate_decisions(view)
        best_score = candidates[0][0]
        best_moves = [decision for score, decision in candidates if score >= best_score - 1e-6]
        return self.rng.choice(best_moves)
