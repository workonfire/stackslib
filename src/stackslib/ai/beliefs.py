from __future__ import annotations

from dataclasses import dataclass, field
import random
from typing import Optional

from stackslib.ai.encoding import (
    ALL_CARD_TYPES,
    ALL_COLORS,
    DRAW_TYPES,
    WILD_TYPES,
    _ALL_CARD_IDS,
    _NUM_CARD_IDS,
    _NUM_CARD_TYPES,
    _NUM_COLORED_CIDS,
    _NUM_COLORED_TYPES,
    _NUM_COLORS,
    _SIM_CARD_TYPES,
    _WILD_CID_OFFSET,
)
from stackslib.ai.types import PublicGameView, _should_stack_type
from stackslib.enums import CardColor, CardType, UNO_CARD_TYPE_COUNTS


@dataclass
class OpponentBelief:
    color_weights: dict[CardColor, float] = field(
        default_factory=lambda: {color: 1.0 for color in ALL_COLORS}
    )
    type_weights: dict[CardType, float] = field(
        default_factory=lambda: {card_type: 1.0 for card_type in ALL_CARD_TYPES}
    )
    wild_weight: float = 1.0

    def regress_toward_prior(self, drawn_count: int, approx_hand_size: int) -> None:
        if drawn_count <= 0:
            return
        denom = max(approx_hand_size, drawn_count, 1)
        alpha = min(0.85, drawn_count / denom)
        keep = 1.0 - alpha
        for color in ALL_COLORS:
            self.color_weights[color] = keep * self.color_weights[color] + alpha * 1.0
        for card_type in ALL_CARD_TYPES:
            self.type_weights[card_type] = keep * self.type_weights[card_type] + alpha * 1.0
        self.wild_weight = keep * self.wild_weight + alpha * 1.0

    def sample_hand(self, count: int, rng: random.Random) -> list[tuple[CardType, Optional[CardColor]]]:
        if count <= 0:
            return []

        weighted_cards: list[tuple[CardType, Optional[CardColor]]] = []
        weights: list[float] = []
        num_colors = len(ALL_COLORS)
        for card_type in ALL_CARD_TYPES:
            base_count = UNO_CARD_TYPE_COUNTS[card_type]
            tw = self.type_weights[card_type]
            if card_type in WILD_TYPES:
                weighted_cards.append((card_type, None))
                weights.append(max(0.01, base_count * tw * self.wild_weight))
            else:
                per_color_count = base_count / num_colors
                for color in ALL_COLORS:
                    cw = self.color_weights[color]
                    weighted_cards.append((card_type, color))
                    weights.append(max(0.01, per_color_count * tw * cw))

        return rng.choices(weighted_cards, weights=weights, k=count)

    def build_card_id_distribution(self) -> tuple[list[float], list[float]]:
        """
        Precomputes (probabilities, cumulative_weights) over the 54 compact card IDs
        for O(1) amortized sampling across Monte Carlo determinizations.
        """
        weights: list[float] = [0.0] * _NUM_CARD_IDS
        inv_colors = 1.0 / _NUM_COLORS
        for tid, card_type in enumerate(_SIM_CARD_TYPES):
            base_count = UNO_CARD_TYPE_COUNTS[card_type]
            tw = self.type_weights[card_type]
            if tid >= _NUM_COLORED_TYPES:
                w = base_count * tw * self.wild_weight
                weights[tid + _WILD_CID_OFFSET] = w if w > 0.01 else 0.01
            else:
                per_color_count = base_count * inv_colors
                base_cid = tid << 2
                for col_id, color in enumerate(ALL_COLORS):
                    w = per_color_count * tw * self.color_weights[color]
                    weights[base_cid + col_id] = w if w > 0.01 else 0.01

        total_w = sum(weights)
        inv_total = 1.0 / total_w
        probs = [w * inv_total for w in weights]
        cum_weights: list[float] = []
        acc = 0.0
        for w in weights:
            acc += w
            cum_weights.append(acc)
        return probs, cum_weights


def _sample_compact_hand(
    count: int,
    probs: list[float],
    cum_weights: list[float],
    rng: random.Random,
) -> tuple[list[int], list[int], list[int], int]:
    counts = [0] * _NUM_CARD_IDS
    t_counts = [0] * _NUM_CARD_TYPES
    c_counts = [0] * _NUM_COLORS
    if count <= 0:
        return counts, t_counts, c_counts, 0

    if count <= 300 or not hasattr(rng, 'binomialvariate'):
        for cid in rng.choices(_ALL_CARD_IDS, cum_weights=cum_weights, k=count):
            counts[cid] += 1
            if cid < _NUM_COLORED_CIDS:
                t_counts[cid >> 2] += 1
                c_counts[cid & 3] += 1
            else:
                t_counts[cid - _WILD_CID_OFFSET] += 1
        return counts, t_counts, c_counts, count

    # Exact O(54) sequential binomial draw for large hands (independent of hand size)
    rem = count
    rem_p = 1.0
    binom = rng.binomialvariate
    for cid in range(_NUM_CARD_IDS - 1):
        if rem <= 0:
            break
        prob = probs[cid]
        p = 1.0 if prob >= rem_p else prob / rem_p
        c = binom(rem, p)
        if c:
            counts[cid] = c
            if cid < _NUM_COLORED_CIDS:
                t_counts[cid >> 2] += c
                c_counts[cid & 3] += c
            else:
                t_counts[cid - _WILD_CID_OFFSET] += c
            rem -= c
        rem_p -= prob
    if rem > 0:
        last_cid = _NUM_CARD_IDS - 1
        counts[last_cid] = rem
        t_counts[last_cid - _WILD_CID_OFFSET] += rem
    return counts, t_counts, c_counts, count


class BeliefTracker:
    """
    Infers lightweight probabilistic beliefs over each opponent's hand
    purely from public action history.
    """

    @staticmethod
    def build(view: PublicGameView) -> dict[str, OpponentBelief]:
        beliefs: dict[str, OpponentBelief] = {
            p.name: OpponentBelief()
            for p in view.players
            if p.name != view.player_name
        }
        hand_estimates: dict[str, int] = {
            p.name: max(1, view.rules.get('starting_cards', 7))
            for p in view.players
            if p.name != view.player_name
        }

        for record in view.history:
            belief = beliefs.get(record.player_name)
            if belief is None:
                continue

            if record.action == 'draw':
                if record.was_penalty_draw:
                    if view.rules.get('draw_card_queuing', False) and record.top_card_type_before in DRAW_TYPES:
                        belief.type_weights[record.top_card_type_before] *= 0.1
                else:
                    if record.top_card_color_before is not None:
                        belief.color_weights[record.top_card_color_before] *= 0.15
                    if record.top_card_type_before is not None:
                        belief.type_weights[record.top_card_type_before] *= 0.15
                    belief.wild_weight *= 0.2

                hand_estimates[record.player_name] = hand_estimates.get(record.player_name, 5) + record.drawn_count
                belief.regress_toward_prior(record.drawn_count, hand_estimates[record.player_name])

            elif record.action == 'pass':
                if record.was_skip_accept:
                    belief.type_weights[CardType.CARD_SKIP] *= 0.1

            elif record.action == 'play':
                hand_estimates[record.player_name] = max(
                    1, hand_estimates.get(record.player_name, 5) - (1 + record.stacked_count)
                )
                if record.chosen_color is not None:
                    belief.color_weights[record.chosen_color] = min(
                        2.6, belief.color_weights[record.chosen_color] * 1.55 + 0.45
                    )
                elif record.card_color is not None and record.card_color != record.top_card_color_before:
                    belief.color_weights[record.card_color] = min(
                        2.0, belief.color_weights[record.card_color] * 1.15 + 0.15
                    )

                if (
                    record.card_type is not None
                    and record.stacked_count == 0
                    and _should_stack_type(record.card_type, view.rules)
                ):
                    belief.type_weights[record.card_type] *= 0.12

        return beliefs
