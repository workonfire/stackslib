from __future__ import annotations

from dataclasses import dataclass, field
import math
import random
from typing import TYPE_CHECKING, Any, Optional, Sequence

from stackslib.enums import (
    AIDifficulty,
    CardColor,
    CardType,
    UNO_CARD_POOL,
    UNO_CARD_TYPE_COUNTS,
    UNO_WILD_CARD_TYPES,
)

if TYPE_CHECKING:
    from stackslib.game import Card, Player, Table


ALL_COLORS: tuple[CardColor, ...] = tuple(CardColor)
ALL_CARD_TYPES: tuple[CardType, ...] = tuple(CardType)
WILD_TYPES: tuple[CardType, ...] = UNO_WILD_CARD_TYPES
DRAW_TYPES: tuple[CardType, ...] = (CardType.CARD_PLUS_2, CardType.CARD_PLUS_4)
SPECIAL_TYPES: tuple[CardType, ...] = (
    CardType.CARD_WILDCARD,
    CardType.CARD_PLUS_4,
    CardType.CARD_PLUS_2,
    CardType.CARD_SKIP,
    CardType.CARD_REVERSE,
)
DEFAULT_AI_DIFFICULTY: AIDifficulty = AIDifficulty.MEDIUM


def parse_ai_difficulty(value: AIDifficulty | str | None) -> AIDifficulty:
    """
    Parses an AI difficulty from an AIDifficulty enum value, string, or None (defaults to MEDIUM).
    """
    if value is None:
        return DEFAULT_AI_DIFFICULTY
    if isinstance(value, AIDifficulty):
        return value
    if isinstance(value, str):
        normalized = value.strip().upper()
        if normalized in AIDifficulty.__members__:
            return AIDifficulty[normalized]
    valid = ', '.join(diff.name.lower() for diff in AIDifficulty)
    raise ValueError(f"Invalid AI difficulty: {value!r}. Choose from: {valid}.")


@dataclass(frozen=True)
class PublicPlayerState:
    name: str
    card_count: int
    is_computer: bool
    skipped_turns: int = 0


@dataclass(frozen=True)
class PublicActionRecord:
    player_name: str
    action: str  # 'play', 'draw', 'pass'
    card_type: Optional[CardType] = None
    card_color: Optional[CardColor] = None
    stacked_count: int = 0
    chosen_color: Optional[CardColor] = None
    top_card_type_before: Optional[CardType] = None
    top_card_color_before: Optional[CardColor] = None
    drawn_count: int = 0
    was_penalty_draw: bool = False
    was_skip_accept: bool = False


@dataclass(frozen=True)
class PublicGameView:
    """
    Fair, public-only snapshot of table state from the acting player's perspective.
    Never exposes other players' hands.
    """
    player_name: str
    player_index: int
    hand: tuple['Card', ...]
    players: tuple[PublicPlayerState, ...]
    top_card: 'Card'
    direction: int
    pending_draw: int
    pending_draw_card_type: Optional[CardType]
    pending_skips: int
    has_drawn_this_turn: bool
    rules: dict[str, Any]
    history: tuple[PublicActionRecord, ...] = ()

    @property
    def playable_cards(self) -> list['Card']:
        return [card for card in self.hand if is_card_playable_in_view(card, self)]


@dataclass(frozen=True)
class AIDecision:
    card: 'Card'
    chosen_color: Optional[CardColor] = None


def is_card_playable_raw(
    card_type: Optional[CardType],
    card_color: Optional[CardColor],
    top_type: Optional[CardType],
    top_color: Optional[CardColor],
    pending_draw: int,
    pending_draw_card_type: Optional[CardType],
    pending_skips: int,
) -> bool:
    if pending_draw > 0:
        return card_type == pending_draw_card_type
    if pending_skips > 0:
        return card_type == CardType.CARD_SKIP
    if card_type in WILD_TYPES:
        return True
    if card_type is not None and card_type == top_type:
        return True
    if card_color is not None and card_color == top_color:
        return True
    return False


def is_card_playable_in_view(card: 'Card', view: PublicGameView) -> bool:
    return is_card_playable_raw(
        card.card_type,
        card.color,
        view.top_card.card_type,
        view.top_card.color,
        view.pending_draw,
        view.pending_draw_card_type,
        view.pending_skips,
    )


def build_public_view(table: 'Table', player: Optional['Player'] = None) -> PublicGameView:
    """
    Builds a PublicGameView from a Table without leaking any opponent's cards.
    """
    acting_player = player if player is not None else table.turn
    try:
        player_index = table.players.index(acting_player)
    except ValueError:
        player_index = table.turn_index

    players_state = tuple(
        PublicPlayerState(
            name=p.name,
            card_count=len(p.hand),
            is_computer=p.is_computer,
            skipped_turns=table.get_skipped_turns(p),
        )
        for p in table.players
    )
    history = tuple(getattr(table, 'history', ()))
    return PublicGameView(
        player_name=acting_player.name,
        player_index=player_index,
        hand=tuple(acting_player.hand),
        players=players_state,
        top_card=table.last_played_card,
        direction=table.direction,
        pending_draw=table.pending_draw,
        pending_draw_card_type=table.pending_draw_card_type,
        pending_skips=table.pending_skips,
        has_drawn_this_turn=table.has_drawn_this_turn,
        rules=dict(table.rules),
        history=history,
    )


def _should_stack_type(card_type: Optional[CardType], rules: dict[str, Any]) -> bool:
    if card_type in DRAW_TYPES:
        return bool(rules.get('draw_card_stacking', False))
    if card_type not in WILD_TYPES:
        return bool(rules.get('card_stacking', False))
    return False


def _simulate_play_hand_and_top(
    hand: Sequence['Card'],
    card: 'Card',
    rules: dict[str, Any],
    chosen_color: Optional[CardColor] = None,
) -> tuple[list['Card'], int, Optional[CardType], Optional[CardColor]]:
    """
    Mirrors Table.play()'s auto-stacking semantics to determine:
    (remaining_hand, cards_played_count, resulting_top_type, resulting_top_color).
    """
    remaining = list(hand)
    remaining.remove(card)
    played_count = 1
    last_type = card.card_type
    last_color = card.color

    if _should_stack_type(card.card_type, rules):
        matching = [c for c in remaining if c.card_type == card.card_type]
        if matching:
            remaining = [c for c in remaining if c.card_type != card.card_type]
            played_count += len(matching)
            last_type = matching[-1].card_type
            last_color = matching[-1].color

    if card.is_wild and chosen_color is not None:
        last_color = chosen_color

    return remaining, played_count, last_type, last_color


def _advance_turn_index(
    start_idx: int,
    direction: int,
    skipped_counts: list[int],
    num_players: int,
) -> int:
    idx = (start_idx + direction) % num_players
    guard = 0
    while num_players > 0 and skipped_counts[idx] > 0 and guard < 100:
        skipped_counts[idx] -= 1
        idx = (idx + direction) % num_players
        guard += 1
    return idx


def _predict_turn_outcome(
    view: PublicGameView,
    card_type: Optional[CardType],
    cards_played: int,
) -> tuple[int, int, Optional[int], bool]:
    """
    Predicts (next_player_idx, new_direction, penalty_victim_idx, gets_extra_turn)
    after playing `cards_played` cards of `card_type`.
    """
    num_players = len(view.players)
    if num_players == 0:
        return 0, view.direction, None, False

    idx = view.player_index
    direction = view.direction
    rules = view.rules
    skipped = [p.skipped_turns for p in view.players]
    victim_idx: Optional[int] = None

    if card_type == CardType.CARD_SKIP:
        if rules.get('skip_card_queuing', False):
            victim_idx = (idx + direction) % num_players
            next_idx = victim_idx
        elif rules.get('skip_multiple_turns', False):
            victim_idx = (idx + direction) % num_players
            skipped[victim_idx] += cards_played
            next_idx = _advance_turn_index(idx, direction, skipped, num_players)
        elif rules.get('skip_multiple_players', False):
            victim_idx = (idx + direction) % num_players
            temp_idx = (idx + cards_played * direction) % num_players
            next_idx = _advance_turn_index(temp_idx, direction, skipped, num_players)
        else:
            victim_idx = (idx + direction) % num_players
            temp_idx = (idx + direction) % num_players
            next_idx = _advance_turn_index(temp_idx, direction, skipped, num_players)
    elif card_type == CardType.CARD_REVERSE:
        if num_players > 2:
            direction = -direction
            next_idx = _advance_turn_index(idx, direction, skipped, num_players)
        else:
            next_idx = idx
    elif card_type in DRAW_TYPES:
        victim_idx = (idx + direction) % num_players
        if rules.get('draw_card_queuing', False):
            next_idx = victim_idx
        elif not rules.get('keep_turn_after_draw_penalty', False):
            temp_idx = (idx + direction) % num_players
            next_idx = _advance_turn_index(temp_idx, direction, skipped, num_players)
        else:
            next_idx = _advance_turn_index(idx, direction, skipped, num_players)
    else:
        next_idx = _advance_turn_index(idx, direction, skipped, num_players)

    return next_idx, direction, victim_idx, (next_idx == idx)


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

        # Base stateless Deck prior matching the standard 108-card UNO deck:
        # 1 per color for 0, 2 per color for 1-9/+2/Skip/Reverse, and 4 each for Wild and +4.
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
                    # Voluntarily switched color via matching type -> mild signal they hold this color
                    belief.color_weights[record.card_color] = min(
                        2.0, belief.color_weights[record.card_color] * 1.15 + 0.15
                    )

                if (
                    record.card_type is not None
                    and record.stacked_count == 0
                    and _should_stack_type(record.card_type, view.rules)
                ):
                    # With auto-stacking enabled, playing 1 copy proves they hold no more of this type
                    belief.type_weights[record.card_type] *= 0.12

        return beliefs


class AIStrategy:
    """
    Base interface for all computer player strategies.
    """

    def choose_play(self, view: PublicGameView) -> AIDecision:
        raise NotImplementedError

    def choose_color(self, view: PublicGameView, remaining_hand: Optional[Sequence['Card']] = None) -> CardColor:
        raise NotImplementedError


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

    def _score_color_choice(
        self,
        color: CardColor,
        remaining_hand: Sequence['Card'],
        next_opp: Optional[PublicPlayerState],
        beliefs: dict[str, OpponentBelief],
        rules: dict[str, Any],
    ) -> float:
        color_cards = [c for c in remaining_hand if c.color == color]
        score = 0.0

        # Favor colors with more cards and distinct play opportunities
        score += 4.5 * len(color_cards)
        distinct_types = {c.card_type for c in color_cards}
        score += 2.0 * len(distinct_types)

        # Bonus for stackable pairs/triples in this color
        if rules.get('card_stacking', False):
            for c in color_cards:
                if c.card_type not in WILD_TYPES and c.card_type not in DRAW_TYPES:
                    same_type_count = sum(1 for other in remaining_hand if other.card_type == c.card_type)
                    if same_type_count > 1:
                        score += 1.5 * (same_type_count - 1)

        # Bonus for having bridge numbers (same type in another color)
        other_color_types = {
            c.card_type for c in remaining_hand
            if c.color is not None and c.color != color and c.card_type not in SPECIAL_TYPES
        }
        bridges = sum(1 for c in color_cards if c.card_type in other_color_types)
        score += 1.2 * bridges

        # Small bonus for having an action card in the chosen color
        if any(c.card_type in (CardType.CARD_PLUS_2, CardType.CARD_SKIP, CardType.CARD_REVERSE) for c in color_cards):
            score += 1.0

        if not color_cards and any(c.color is not None for c in remaining_hand):
            score -= 7.0

        # Opponent belief adjustment: prefer colors next opponent likely lacks, avoid colors they chose
        if next_opp is not None and next_opp.name in beliefs:
            opp_weight = beliefs[next_opp.name].color_weights[color]
            threat = self._threat_level(next_opp.card_count)
            draw_penalty_scale = 1.4 if rules.get('draw_until_playable', True) else 0.8
            # opp_weight < 1 => opponent likely lacks color => positive bonus!
            # opp_weight > 1 => opponent likely holds color => penalty!
            score += (1.0 - opp_weight) * (4.0 + 9.0 * threat) * draw_penalty_scale

        return score

    def score_decision(
        self,
        view: PublicGameView,
        card: 'Card',
        chosen_color: Optional[CardColor],
        beliefs: Optional[dict[str, OpponentBelief]] = None,
    ) -> float:
        rules = view.rules
        if beliefs is None:
            beliefs = BeliefTracker.build(view) if self.use_beliefs else {}

        remaining, cards_played, top_type, top_color = _simulate_play_hand_and_top(
            view.hand, card, rules, chosen_color=chosen_color
        )

        # 1. Immediate win
        if not remaining:
            return 10000.0

        next_idx, new_direction, victim_idx, gets_extra_turn = _predict_turn_outcome(
            view, card.card_type, cards_played
        )

        # 2. Guaranteed extra-turn winning chain
        if gets_extra_turn and len(remaining) <= 5:
            if self._can_finish_in_extra_turn_chain(remaining, top_type, top_color, view, depth=4):
                return 5000.0 + (10 - len(remaining))

        score = 0.0
        num_players = len(view.players)
        normal_next_idx = (view.player_index + view.direction) % num_players if num_players else 0
        normal_next_opp = view.players[normal_next_idx] if num_players else None
        actual_next_player = view.players[next_idx] if num_players else None
        victim_player = view.players[victim_idx] if victim_idx is not None and num_players else None

        opponents = [p for i, p in enumerate(view.players) if i != view.player_index]
        min_opp_cards = min((p.card_count for p in opponents), default=7)
        max_threat = self._threat_level(min_opp_cards)
        normal_next_threat = self._threat_level(normal_next_opp.card_count) if normal_next_opp else 0.0

        # 3. Auto-stacking / shedding multiple cards in one turn
        if cards_played > 1:
            score += 22.0 * (cards_played - 1)

        # 4. Extra turn value
        if gets_extra_turn:
            score += 22.0
            has_followup = any(
                is_card_playable_raw(c.card_type, c.color, top_type, top_color, 0, None, 0)
                for c in remaining
            )
            if has_followup:
                score += 12.0
            else:
                # Extra turn with no playable follow-up forces us to draw!
                score -= 16.0 if rules.get('draw_until_playable', True) else 7.0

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
                # Defending against queued draw: stacking more draw cards is great
                score += 12.0 + 3.5 * total_draw
            else:
                queuing = bool(rules.get('draw_card_queuing', False))
                skips_victim = not queuing and not rules.get('keep_turn_after_draw_penalty', False)

                # Offensive value scales with victim threat (and is strong baseline when uncounterable)
                base_factor = 0.65 if not queuing else 0.35
                score += (2.0 * total_draw) * (base_factor + 2.4 * victim_threat)
                if skips_victim:
                    score += 7.0 + 18.0 * victim_threat

                # Defensive insurance: if draw_card_queuing is enabled, keep 1 draw card when safe
                same_draw_remaining = sum(1 for c in remaining if c.card_type == card.card_type)
                if queuing and same_draw_remaining == 0 and victim_threat < 0.5 and len(remaining) > 1:
                    score -= 9.0 if card.card_type == CardType.CARD_PLUS_2 else 11.0

                # Check if victim is believed to lack a counter card
                if queuing and victim_player is not None and victim_player.name in beliefs:
                    counter_weight = beliefs[victim_player.name].type_weights[card.card_type]
                    score += (1.0 - counter_weight) * (4.0 + 8.0 * victim_threat)

        elif card.card_type == CardType.CARD_SKIP:
            if view.pending_skips > 0:
                score += 10.0 + 4.0 * cards_played
            else:
                if rules.get('skip_multiple_players', False):
                    # Explicitly check who actually gets the turn after wrap-around
                    if not gets_extra_turn and actual_next_player is not None:
                        actual_next_threat = self._threat_level(actual_next_player.card_count)
                        # Good if we skipped a threatened player and landed on a safer one
                        score += 18.0 * (normal_next_threat - actual_next_threat)
                        # Penalty if we skipped ourselves via wrap-around without getting extra turn
                        if cards_played >= num_players:
                            score -= 10.0
                elif rules.get('skip_multiple_turns', False):
                    score += (5.0 + 16.0 * normal_next_threat) * cards_played
                else:
                    score += 5.0 + 18.0 * normal_next_threat

                # Defensive Skip insurance when skip_card_queuing is enabled
                if (
                    rules.get('skip_card_queuing', False)
                    and not any(c.card_type == CardType.CARD_SKIP for c in remaining)
                    and normal_next_threat < 0.5
                    and len(remaining) > 1
                ):
                    score -= 6.0

        elif card.card_type == CardType.CARD_REVERSE:
            if num_players > 2 and actual_next_player is not None and normal_next_opp is not None:
                new_next_threat = self._threat_level(actual_next_player.card_count)
                # Great if reversing avoids a 1-2 card opponent and hands turn to a safer player
                score += 22.0 * (normal_next_threat - new_next_threat)
                score += 1.2 * (actual_next_player.card_count - normal_next_opp.card_count)

        # 6. Wildcard conservation vs endgame setup (only hoard the LAST wild!)
        if card.is_wild and view.pending_draw == 0:
            remaining_wilds = sum(1 for c in remaining if c.is_wild)
            if len(remaining) == 1:
                score -= 2.0
            elif remaining_wilds == 0:
                conservation_penalty = 13.0 if card.card_type == CardType.CARD_WILDCARD else 14.0
                if card.card_type == CardType.CARD_PLUS_4 and gets_extra_turn:
                    # In 2-player uncounterable +4, it's an extra turn + 4 cards to opponent
                    conservation_penalty *= 0.25
                elif card.card_type == CardType.CARD_PLUS_4 and normal_next_threat >= 0.65:
                    conservation_penalty *= 0.2
                elif max_threat >= 0.65:
                    conservation_penalty *= 0.55
                score -= conservation_penalty
            else:
                # We still have another wild in reserve -> only mild conservation
                score -= 3.5 if card.card_type == CardType.CARD_WILDCARD else 2.0

        # 7. Keeping a Wild as the very last card guarantees an unblockable win next turn!
        if len(remaining) == 1:
            if remaining[0].is_wild:
                score += 22.0
            elif top_color is not None and remaining[0].color == top_color:
                score += 10.0
            elif remaining[0].card_type == top_type:
                score += 6.0
        elif len(remaining) == 2 and any(c.is_wild for c in remaining):
            score += 5.0

        # 8. Resulting top color quality & hand structure
        next_opp_for_color = (
            actual_next_player
            if actual_next_player is not None and actual_next_player.name != view.player_name
            else None
        )
        if top_color is not None:
            score += self._score_color_choice(top_color, remaining, next_opp_for_color, beliefs, rules)

        # Prefer shedding singleton colors / low-flexibility cards when not hurting top color
        if not card.is_wild and card.color is not None:
            remaining_same_color = sum(1 for c in remaining if c.color == card.color)
            if remaining_same_color == 0 and top_color != card.color:
                score += 2.5

        # Prefer keeping hand compact (fewer distinct colors = fewer dead draws later)
        distinct_remaining_colors = len({c.color for c in remaining if c.color is not None})
        score -= 1.2 * distinct_remaining_colors

        # Prefer playing plain number cards before defensive action cards when no threat exists
        if not card.is_special and max_threat < 0.5:
            score += 1.5

        # Penalize giving away a color/type that next_opp is likely holding when they're close to winning
        if (
            next_opp_for_color is not None
            and next_opp_for_color.name in beliefs
            and top_type is not None
            and not gets_extra_turn
        ):
            opp_type_w = beliefs[next_opp_for_color.name].type_weights[top_type]
            opp_threat = self._threat_level(next_opp_for_color.card_count)
            score += (1.0 - opp_type_w) * (1.5 + 4.0 * opp_threat)

        return score

    def choose_color(self, view: PublicGameView, remaining_hand: Optional[Sequence['Card']] = None) -> CardColor:
        hand = remaining_hand if remaining_hand is not None else view.hand
        beliefs = BeliefTracker.build(view) if self.use_beliefs else {}
        num_players = len(view.players)
        next_opp = (
            view.players[(view.player_index + view.direction) % num_players]
            if num_players > 1
            else None
        )
        if next_opp is not None and next_opp.name == view.player_name:
            next_opp = None

        scored = [
            (self._score_color_choice(color, hand, next_opp, beliefs, view.rules), color)
            for color in ALL_COLORS
        ]
        best_score = max(s for s, _ in scored)
        best_colors = [c for s, c in scored if math.isclose(s, best_score, abs_tol=1e-6)]
        return self.rng.choice(best_colors)

    def candidate_decisions(self, view: PublicGameView) -> list[tuple[float, AIDecision]]:
        playable = view.playable_cards
        if not playable:
            raise ValueError("No playable cards available for AI decision.")

        beliefs = BeliefTracker.build(view) if self.use_beliefs else {}
        seen_cards: set[tuple[Optional[CardType], Optional[CardColor]]] = set()
        candidates: list[tuple[float, AIDecision]] = []

        for card in playable:
            key = (card.card_type, card.color)
            if key in seen_cards:
                continue
            seen_cards.add(key)

            if card.is_wild:
                for color in ALL_COLORS:
                    score = self.score_decision(view, card, color, beliefs)
                    candidates.append((score, AIDecision(card=card, chosen_color=color)))
            else:
                score = self.score_decision(view, card, None, beliefs)
                candidates.append((score, AIDecision(card=card, chosen_color=None)))

        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates

    def choose_play(self, view: PublicGameView) -> AIDecision:
        candidates = self.candidate_decisions(view)
        best_score = candidates[0][0]
        best_moves = [decision for score, decision in candidates if score >= best_score - 1e-6]
        return self.rng.choice(best_moves)


# --- Lightweight fast simulator for HARD (Determinized Monte Carlo) AI ---

SimCard = tuple[CardType, Optional[CardColor]]


class _FastSimState:
    """
    Minimal, allocation-light replica of Table rules used strictly for Monte Carlo rollouts.
    """
    __slots__ = (
        'hands',
        'top_type',
        'top_color',
        'turn_index',
        'direction',
        'pending_draw',
        'pending_draw_type',
        'pending_skips',
        'skipped_turns',
        'has_drawn',
        'rules',
        'winner',
    )

    def __init__(
        self,
        hands: list[list[SimCard]],
        top_type: Optional[CardType],
        top_color: Optional[CardColor],
        turn_index: int,
        direction: int,
        pending_draw: int,
        pending_draw_type: Optional[CardType],
        pending_skips: int,
        skipped_turns: list[int],
        has_drawn: bool,
        rules: dict[str, Any],
    ) -> None:
        self.hands = hands
        self.top_type = top_type
        self.top_color = top_color
        self.turn_index = turn_index
        self.direction = direction
        self.pending_draw = pending_draw
        self.pending_draw_type = pending_draw_type
        self.pending_skips = pending_skips
        self.skipped_turns = skipped_turns
        self.has_drawn = has_drawn
        self.rules = rules
        self.winner: Optional[int] = None

    @staticmethod
    def _random_card(rng: random.Random) -> SimCard:
        return rng.choice(UNO_CARD_POOL)

    def _draw_random(self, player_idx: int, count: int, rng: random.Random) -> None:
        hand = self.hands[player_idx]
        for _ in range(count):
            hand.append(self._random_card(rng))

    def _set_next_turn(self) -> None:
        n = len(self.hands)
        self.turn_index = (self.turn_index + self.direction) % n
        if self.pending_draw == 0 and self.pending_skips == 0:
            guard = 0
            while self.skipped_turns[self.turn_index] > 0 and guard < 100:
                self.skipped_turns[self.turn_index] -= 1
                self.turn_index = (self.turn_index + self.direction) % n
                guard += 1
        self.has_drawn = False

    def _skip_players(self, count: int) -> None:
        n = len(self.hands)
        self.turn_index = (self.turn_index + count * self.direction) % n
        self._set_next_turn()

    def playable_indices(self, player_idx: int) -> list[int]:
        hand = self.hands[player_idx]
        return [
            i for i, (ct, cc) in enumerate(hand)
            if is_card_playable_raw(
                ct, cc, self.top_type, self.top_color,
                self.pending_draw, self.pending_draw_type, self.pending_skips,
            )
        ]

    def apply_play(self, card_idx: int, chosen_color: Optional[CardColor], rng: random.Random) -> None:
        p_idx = self.turn_index
        hand = self.hands[p_idx]
        card_type, card_color = hand.pop(card_idx)
        n = len(self.hands)
        rules = self.rules

        stacked_count = 0
        last_color = card_color
        if _should_stack_type(card_type, rules):
            matching = [c for c in hand if c[0] == card_type]
            if matching:
                stacked_count = len(matching)
                last_color = matching[-1][1]
                self.hands[p_idx] = [c for c in hand if c[0] != card_type]
                hand = self.hands[p_idx]

        total_played = 1 + stacked_count
        self.top_type = card_type
        if card_type in WILD_TYPES:
            self.top_color = chosen_color if chosen_color is not None else self._fast_best_color(hand, rng)
        else:
            self.top_color = last_color

        draw_amount = 0
        if card_type == CardType.CARD_PLUS_2:
            draw_amount = 2 * total_played
        elif card_type == CardType.CARD_PLUS_4:
            draw_amount = 4 * total_played

        if draw_amount > 0:
            if rules.get('draw_card_queuing', False):
                self.pending_draw += draw_amount
                self.pending_draw_type = card_type
            else:
                next_idx = (p_idx + self.direction) % n
                self._draw_random(next_idx, draw_amount, rng)

        if not hand:
            self.winner = p_idx
            return

        self.has_drawn = False
        if card_type == CardType.CARD_SKIP:
            if rules.get('skip_card_queuing', False):
                self.pending_skips += total_played
                self._set_next_turn()
            elif rules.get('skip_multiple_turns', False):
                target = (p_idx + self.direction) % n
                self.skipped_turns[target] += total_played
                self._set_next_turn()
            elif rules.get('skip_multiple_players', False):
                self._skip_players(total_played)
            else:
                self._skip_players(1)
        elif card_type == CardType.CARD_REVERSE:
            if n > 2:
                self.direction *= -1
                self._set_next_turn()
        elif (
            draw_amount > 0
            and not rules.get('draw_card_queuing', False)
            and not rules.get('keep_turn_after_draw_penalty', False)
        ):
            self._skip_players(1)
        else:
            self._set_next_turn()

    @staticmethod
    def _fast_best_color(hand: list[SimCard], rng: random.Random) -> CardColor:
        counts = {c: 0 for c in ALL_COLORS}
        for _, cc in hand:
            if cc is not None:
                counts[cc] += 1
        max_c = max(counts.values())
        if max_c == 0:
            return rng.choice(ALL_COLORS)
        best = [c for c, v in counts.items() if v == max_c]
        return rng.choice(best)

    def _choose_fast_rollout_play(self, player_idx: int, playable: list[int], rng: random.Random) -> tuple[int, Optional[CardColor]]:
        hand = self.hands[player_idx]
        if len(playable) == 1:
            idx = playable[0]
            ct = hand[idx][0]
            color = self._fast_best_color([c for i, c in enumerate(hand) if i != idx], rng) if ct in WILD_TYPES else None
            return idx, color

        n = len(self.hands)
        next_idx = (player_idx + self.direction) % n
        next_cards = len(self.hands[next_idx])
        threat = next_cards <= 2
        rules = self.rules

        best_score = -1e9
        best_idx = playable[0]
        queuing = bool(rules.get('draw_card_queuing', False))
        keep_turn = bool(rules.get('keep_turn_after_draw_penalty', False))
        wild_count = sum(1 for c in hand if c[0] in WILD_TYPES)

        for idx in playable:
            ct, cc = hand[idx]
            stack_n = (
                sum(1 for c in hand if c[0] == ct)
                if _should_stack_type(ct, rules)
                else 1
            )
            if stack_n >= len(hand):
                return idx, (self._fast_best_color([], rng) if ct in WILD_TYPES else None)

            s = 10.0 * (stack_n - 1)
            if ct in DRAW_TYPES:
                extra_2p = (n == 2 and not queuing and not keep_turn)
                if ct == CardType.CARD_PLUS_4:
                    s += (16.0 if (threat or extra_2p) else (2.0 if wild_count > 1 else -4.0))
                else:
                    s += (13.0 if (threat or extra_2p) else (3.5 if not queuing else 0.5))
            elif ct == CardType.CARD_WILDCARD:
                s += (-9.0 if wild_count == 1 and len(hand) > 2 else -1.5)
            elif ct == CardType.CARD_SKIP:
                s += 13.0 if (threat or (n == 2 and not rules.get('skip_card_queuing', False))) else 2.5
            elif ct == CardType.CARD_REVERSE:
                if n == 2:
                    s += 14.0
                else:
                    prev_cards = len(self.hands[(player_idx - self.direction) % n])
                    s += 11.0 if (threat and prev_cards > next_cards) else (-7.0 if prev_cards <= 2 else 1.0)
            else:
                s += 2.0
                if cc is not None:
                    s += 1.8 * sum(1 for c in hand if c[1] == cc)

            if len(hand) - stack_n == 1:
                # Prefer leaving a wild as the final card
                if wild_count > (1 if ct in WILD_TYPES else 0):
                    s += 10.0

            # Tiny jitter for rollout diversity
            s += rng.uniform(-0.4, 0.4)
            if s > best_score:
                best_score = s
                best_idx = idx

        ct = hand[best_idx][0]
        if ct in WILD_TYPES:
            rem = [c for i, c in enumerate(hand) if i != best_idx]
            if _should_stack_type(ct, rules):
                rem = [c for c in rem if c[0] != ct]
            return best_idx, self._fast_best_color(rem, rng)
        return best_idx, None

    def step_turn(self, rng: random.Random) -> None:
        if self.winner is not None:
            return
        p_idx = self.turn_index
        rules = self.rules

        if self.pending_skips > 0:
            playable = self.playable_indices(p_idx)
            if playable:
                idx, color = self._choose_fast_rollout_play(p_idx, playable, rng)
                self.apply_play(idx, color, rng)
            else:
                skip_count = self.pending_skips
                self.pending_skips = 0
                if rules.get('skip_multiple_turns', False):
                    if skip_count > 1:
                        self.skipped_turns[p_idx] += skip_count - 1
                    self._set_next_turn()
                elif rules.get('skip_multiple_players', False):
                    self._skip_players(skip_count - 1)
                else:
                    self._set_next_turn()
            return

        if self.pending_draw > 0:
            playable = self.playable_indices(p_idx)
            if playable:
                idx, color = self._choose_fast_rollout_play(p_idx, playable, rng)
                self.apply_play(idx, color, rng)
                return
            self._draw_random(p_idx, self.pending_draw, rng)
            self.pending_draw = 0
            self.pending_draw_type = None
            if not rules.get('keep_turn_after_draw_penalty', False):
                self._set_next_turn()
                return
            self.has_drawn = False

        playable = self.playable_indices(p_idx)
        if playable:
            idx, color = self._choose_fast_rollout_play(p_idx, playable, rng)
            self.apply_play(idx, color, rng)
            return

        if rules.get('draw_until_playable', True):
            draws = 0
            while not playable and draws < 25:
                self._draw_random(p_idx, 1, rng)
                draws += 1
                playable = self.playable_indices(p_idx)
            if playable:
                idx, color = self._choose_fast_rollout_play(p_idx, playable, rng)
                self.apply_play(idx, color, rng)
            else:
                self._set_next_turn()
            return

        self._draw_random(p_idx, 1, rng)
        self.has_drawn = True
        playable = self.playable_indices(p_idx)
        if playable:
            idx, color = self._choose_fast_rollout_play(p_idx, playable, rng)
            self.apply_play(idx, color, rng)
        else:
            self._set_next_turn()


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
    def _effective_hand_size(hand: list[SimCard], rules: dict[str, Any]) -> float:
        if not hand:
            return 0.0
        if not rules.get('card_stacking', False) and not rules.get('draw_card_stacking', False):
            return float(len(hand))
        seen_stackable: set[CardType] = set()
        eff = 0.0
        for ct, _ in hand:
            if _should_stack_type(ct, rules):
                if ct not in seen_stackable:
                    seen_stackable.add(ct)
                    eff += 1.0
                else:
                    eff += 0.15
            else:
                eff += 1.0
        return eff

    @classmethod
    def _evaluate_sim_state(cls, sim: _FastSimState, bot_idx: int) -> float:
        if sim.winner == bot_idx:
            return 1.0
        if sim.winner is not None:
            return -1.0

        bot_hand = sim.hands[bot_idx]
        bot_eff = cls._effective_hand_size(bot_hand, sim.rules)
        opp_effs = [
            cls._effective_hand_size(h, sim.rules)
            for i, h in enumerate(sim.hands)
            if i != bot_idx
        ]
        min_opp = min(opp_effs, default=7.0)
        avg_opp = sum(opp_effs) / max(len(opp_effs), 1)

        # Advantage based on effective turns remaining vs closest threat and table average
        card_diff = 0.65 * (min_opp - bot_eff) + 0.35 * (avg_opp - bot_eff)

        # Bonus for holding flexible wildcards
        wild_bonus = 0.4 * sum(1 for ct, _ in bot_hand if ct in WILD_TYPES)
        # Penalty for being stuck with skipped turns
        skip_penalty = -0.5 * sim.skipped_turns[bot_idx]
        # Bonus if it's currently our turn without a penalty
        turn_bonus = 0.3 if (sim.turn_index == bot_idx and sim.pending_draw == 0 and sim.pending_skips == 0) else 0.0
        # Penalty if we're currently facing an unanswered draw penalty
        penalty_drag = -0.25 * sim.pending_draw if sim.turn_index == bot_idx else 0.0

        raw = (card_diff + wild_bonus + skip_penalty + turn_bonus + penalty_drag) / 5.5
        return max(-0.85, min(0.85, math.tanh(raw)))

    def choose_color(self, view: PublicGameView, remaining_hand: Optional[Sequence['Card']] = None) -> CardColor:
        return self.heuristic.choose_color(view, remaining_hand)

    def choose_play(self, view: PublicGameView) -> AIDecision:
        ranked = self.heuristic.candidate_decisions(view)

        # Trivial decision or guaranteed win / winning chain -> instant return
        if len(ranked) == 1 or ranked[0][0] >= 4900.0:
            return ranked[0][1]

        top_candidates = ranked[: self.max_candidates]
        beliefs = BeliefTracker.build(view)
        bot_idx = view.player_index
        bot_hand_raw: list[SimCard] = [(c.card_type, c.color) for c in view.hand]  # type: ignore[misc]

        # Pre-compute normalized heuristic prior in [-1, 1] for tie-breaking / variance reduction
        scores = [s for s, _ in top_candidates]
        s_min, s_max = min(scores), max(scores)
        s_span = max(s_max - s_min, 1.0)

        best_total = -1e9
        best_decisions: list[AIDecision] = []

        # Sample shared determinizations across candidates (Common Random Numbers reduces variance!)
        determinizations: list[list[list[SimCard]]] = []
        for _ in range(self.simulations_per_move):
            hands: list[list[SimCard]] = []
            for i, p in enumerate(view.players):
                if i == bot_idx:
                    hands.append(list(bot_hand_raw))
                else:
                    belief = beliefs.get(p.name)
                    if belief is not None:
                        hands.append(belief.sample_hand(p.card_count, self.rng))
                    else:
                        hands.append(OpponentBelief().sample_hand(p.card_count, self.rng))
            determinizations.append(hands)

        for heur_score, decision in top_candidates:
            target_card_raw: SimCard = (decision.card.card_type, decision.card.color)  # type: ignore[assignment]
            card_pos = bot_hand_raw.index(target_card_raw)

            mc_sum = 0.0
            for det_hands in determinizations:
                sim = _FastSimState(
                    hands=[list(h) for h in det_hands],
                    top_type=view.top_card.card_type,
                    top_color=view.top_card.color,
                    turn_index=bot_idx,
                    direction=view.direction,
                    pending_draw=view.pending_draw,
                    pending_draw_type=view.pending_draw_card_type,
                    pending_skips=view.pending_skips,
                    skipped_turns=[p.skipped_turns for p in view.players],
                    has_drawn=view.has_drawn_this_turn,
                    rules=view.rules,
                )
                sim.apply_play(card_pos, decision.chosen_color, self.rng)
                for _ in range(self.rollout_depth):
                    if sim.winner is not None:
                        break
                    sim.step_turn(self.rng)
                mc_sum += self._evaluate_sim_state(sim, bot_idx)

            mc_avg = mc_sum / self.simulations_per_move
            heur_norm = 2.0 * ((heur_score - s_min) / s_span) - 1.0
            combined = 0.80 * mc_avg + 0.20 * heur_norm

            if combined > best_total + 1e-6:
                best_total = combined
                best_decisions = [decision]
            elif abs(combined - best_total) <= 1e-6:
                best_decisions.append(decision)

        return self.rng.choice(best_decisions)


def create_ai(
    difficulty: AIDifficulty | str | None = None,
    rng: Optional[random.Random] = None,
) -> AIStrategy:
    parsed = parse_ai_difficulty(difficulty)
    if parsed == AIDifficulty.EASY:
        return RandomAI(rng=rng)
    if parsed == AIDifficulty.MEDIUM:
        return HeuristicAI(rng=rng)
    if parsed == AIDifficulty.HARD:
        return MonteCarloAI(rng=rng)
    raise ValueError(f"Unsupported AI difficulty: {parsed}")
