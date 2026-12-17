from __future__ import annotations

from typing import TYPE_CHECKING, Optional, Sequence

from stackslib.enums import (
    CardColor,
    CardType,
    UNO_CARD_POOL,
    UNO_WILD_CARD_TYPES,
)

if TYPE_CHECKING:
    from stackslib.game import Card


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

# Compact integer encoding for the 54 distinct UNO card kinds:
# 0..51 = 13 colored CardTypes x 4 CardColors (cid = tid * 4 + color_id)
# 52..53 = 2 wild CardTypes (CARD_WILDCARD, CARD_PLUS_4)
_COLORED_CARD_TYPES: tuple[CardType, ...] = tuple(ct for ct in ALL_CARD_TYPES if ct not in WILD_TYPES)
_SIM_CARD_TYPES: tuple[CardType, ...] = _COLORED_CARD_TYPES + WILD_TYPES
_TYPE_TO_ID: dict[CardType, int] = {ct: i for i, ct in enumerate(_SIM_CARD_TYPES)}
_COLOR_TO_ID: dict[CardColor, int] = {c: i for i, c in enumerate(ALL_COLORS)}

_NUM_COLORED_TYPES: int = len(_COLORED_CARD_TYPES)  # 13
_NUM_CARD_TYPES: int = len(_SIM_CARD_TYPES)         # 15
_NUM_COLORS: int = len(ALL_COLORS)                  # 4
_NUM_COLORED_CIDS: int = _NUM_COLORED_TYPES * _NUM_COLORS  # 52
_WILD_CID_OFFSET: int = _NUM_COLORED_CIDS - _NUM_COLORED_TYPES  # 39
_NUM_CARD_IDS: int = _NUM_COLORED_CIDS + len(WILD_TYPES)  # 54
_ALL_CARD_IDS: tuple[int, ...] = tuple(range(_NUM_CARD_IDS))

_TID_PLUS_2: int = _TYPE_TO_ID[CardType.CARD_PLUS_2]
_TID_SKIP: int = _TYPE_TO_ID[CardType.CARD_SKIP]
_TID_REVERSE: int = _TYPE_TO_ID[CardType.CARD_REVERSE]
_TID_WILDCARD: int = _TYPE_TO_ID[CardType.CARD_WILDCARD]
_TID_PLUS_4: int = _TYPE_TO_ID[CardType.CARD_PLUS_4]
_CID_WILDCARD: int = _TID_WILDCARD + _WILD_CID_OFFSET
_CID_PLUS_4: int = _TID_PLUS_4 + _WILD_CID_OFFSET

_ACTION_COLORED_TIDS: tuple[int, ...] = (_TID_PLUS_2, _TID_SKIP, _TID_REVERSE)


def _card_to_id(card_type: Optional[CardType], card_color: Optional[CardColor]) -> int:
    if card_type is None:
        return -1
    tid = _TYPE_TO_ID[card_type]
    if tid >= _NUM_COLORED_TYPES:
        return tid + _WILD_CID_OFFSET
    if card_color is None:
        return -1
    return (tid << 2) + _COLOR_TO_ID[card_color]


_UNO_CARD_ID_POOL: tuple[int, ...] = tuple(_card_to_id(ct, cc) for ct, cc in UNO_CARD_POOL)
_UNO_CARD_ID_PROBS: tuple[float, ...] = tuple(
    _UNO_CARD_ID_POOL.count(cid) / len(_UNO_CARD_ID_POOL)
    for cid in range(_NUM_CARD_IDS)
)


class _HandSummary:
    """
    Single-pass O(N) summary of a hand enabling O(1) candidate move simulation and scoring.
    """
    __slots__ = (
        'counts',
        't_counts',
        'c_counts',
        'total',
        'total_colored',
        'first_pos',
        'last_pos',
        'last_color',
        'second_last_color',
    )

    def __init__(
        self,
        counts: list[int],
        t_counts: list[int],
        c_counts: list[int],
        total: int,
        total_colored: int,
        first_pos: list[int],
        last_pos: list[int],
        last_color: list[int],
        second_last_color: list[int],
    ) -> None:
        self.counts = counts
        self.t_counts = t_counts
        self.c_counts = c_counts
        self.total = total
        self.total_colored = total_colored
        self.first_pos = first_pos
        self.last_pos = last_pos
        self.last_color = last_color
        self.second_last_color = second_last_color

    @classmethod
    def from_cards(cls, hand: Sequence['Card']) -> '_HandSummary':
        counts = [0] * _NUM_CARD_IDS
        t_counts = [0] * _NUM_CARD_TYPES
        c_counts = [0] * _NUM_COLORS
        first_pos = [-1] * _NUM_CARD_IDS
        last_pos = [-1] * _NUM_COLORED_TYPES
        last_color = [-1] * _NUM_COLORED_TYPES
        second_last_color = [-1] * _NUM_COLORED_TYPES
        total_colored = 0
        type_to_id = _TYPE_TO_ID
        color_to_id = _COLOR_TO_ID

        for idx, card in enumerate(hand):
            ct = card.card_type
            cc = card.color
            if ct is None:
                if cc is not None:
                    c_counts[color_to_id[cc]] += 1
                    total_colored += 1
                continue
            tid = type_to_id[ct]
            if tid >= _NUM_COLORED_TYPES:
                cid = tid + _WILD_CID_OFFSET
                counts[cid] += 1
                t_counts[tid] += 1
                if first_pos[cid] == -1:
                    first_pos[cid] = idx
            elif cc is not None:
                col = color_to_id[cc]
                cid = (tid << 2) + col
                counts[cid] += 1
                t_counts[tid] += 1
                c_counts[col] += 1
                total_colored += 1
                if first_pos[cid] == -1:
                    first_pos[cid] = idx
                second_last_color[tid] = last_color[tid]
                last_color[tid] = col
                last_pos[tid] = idx

        return cls(
            counts=counts,
            t_counts=t_counts,
            c_counts=c_counts,
            total=len(hand),
            total_colored=total_colored,
            first_pos=first_pos,
            last_pos=last_pos,
            last_color=last_color,
            second_last_color=second_last_color,
        )

    def predict_play(
        self,
        card: 'Card',
        stack_regular: bool,
        stack_draw: bool,
        chosen_color: Optional[CardColor],
    ) -> tuple[int, int, int, int, int]:
        """
        Mirrors Table.play()'s auto-stacking semantics in O(1), returning:
        (cards_played, top_tid, top_col_id, removed_tid, removed_cid).
        Exactly one of removed_tid or removed_cid is >= 0.
        """
        tid = _TYPE_TO_ID[card.card_type]  # type: ignore[index]
        if tid >= _NUM_COLORED_TYPES:
            cid = tid + _WILD_CID_OFFSET
            should_stack = stack_draw if tid == _TID_PLUS_4 else stack_regular
            if should_stack:
                cards_played = self.t_counts[tid]
                removed_tid = tid
                removed_cid = -1
            else:
                cards_played = 1
                removed_tid = -1
                removed_cid = cid
            top_col_id = _COLOR_TO_ID[chosen_color] if chosen_color is not None else -1
            return cards_played, tid, top_col_id, removed_tid, removed_cid

        col = _COLOR_TO_ID[card.color]  # type: ignore[index]
        cid = (tid << 2) + col
        should_stack = stack_draw if tid == _TID_PLUS_2 else stack_regular
        if should_stack and self.t_counts[tid] > 1:
            cards_played = self.t_counts[tid]
            if self.first_pos[cid] == self.last_pos[tid]:
                top_col_id = self.second_last_color[tid]
            else:
                top_col_id = self.last_color[tid]
            return cards_played, tid, top_col_id, tid, -1
        return 1, tid, col, -1, cid
