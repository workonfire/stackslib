from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional, Sequence

from stackslib.ai.encoding import DRAW_TYPES, WILD_TYPES
from stackslib.enums import AIDifficulty, CardColor, CardType

if TYPE_CHECKING:
    from stackslib.game import Card, Player, Table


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


class AIStrategy:
    """
    Base interface for all computer player strategies.
    """

    def choose_play(self, view: PublicGameView) -> AIDecision:
        raise NotImplementedError

    def choose_color(self, view: PublicGameView, remaining_hand: Optional[Sequence['Card']] = None) -> CardColor:
        raise NotImplementedError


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
        return pending_draw_card_type is not None and card_type == pending_draw_card_type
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
    if card_type is None:
        return False
    if card_type in DRAW_TYPES:
        return bool(rules.get('draw_card_stacking', False))
    return bool(rules.get('card_stacking', False))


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
            next_idx = _advance_turn_index(idx, direction, skipped, num_players)
            victim_idx = next_idx if next_idx != idx else None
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
        target_idx = _advance_turn_index(idx, direction, skipped, num_players)
        if target_idx == idx:
            victim_idx = None
            next_idx = idx
        else:
            victim_idx = target_idx
            if rules.get('draw_card_queuing', False) or rules.get('keep_turn_after_draw_penalty', False):
                next_idx = target_idx
            else:
                next_idx = _advance_turn_index(target_idx, direction, skipped, num_players)
    else:
        next_idx = _advance_turn_index(idx, direction, skipped, num_players)

    return next_idx, direction, victim_idx, (next_idx == idx)
