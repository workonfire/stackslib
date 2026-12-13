from enum import Enum, auto
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from stackslib.game import Card


class Type(Enum):
    def __str__(self) -> str:
        return self.name


class GameEventType(Type):
    AWAIT_COLOR_INPUT = auto()
    COLOR_CHANGED = auto()
    STACKING_ACTIVE = auto()
    NO_EVENT = auto()


class CardColor(Type):
    BLUE = auto()
    RED = auto()
    GREEN = auto()
    YELLOW = auto()


class CardType(Type):
    CARD_0 = auto()
    CARD_1 = auto()
    CARD_2 = auto()
    CARD_3 = auto()
    CARD_4 = auto()
    CARD_5 = auto()
    CARD_6 = auto()
    CARD_7 = auto()
    CARD_8 = auto()
    CARD_9 = auto()
    CARD_PLUS_2 = auto()
    CARD_PLUS_4 = auto()
    CARD_SKIP = auto()
    CARD_WILDCARD = auto()
    CARD_REVERSE = auto()


UNO_WILD_CARD_TYPES: tuple[CardType, ...] = (
    CardType.CARD_WILDCARD,
    CardType.CARD_PLUS_4,
)

# Official 108-card UNO deck counts per card type:
# - 1x 0 per color (4 total)
# - 2x each of 1-9, +2, Skip, Reverse per color (8 each, 96 total)
# - 4x Wild and 4x +4 (8 total)
UNO_CARD_TYPE_COUNTS: dict[CardType, int] = {
    CardType.CARD_0: 4,
    CardType.CARD_1: 8,
    CardType.CARD_2: 8,
    CardType.CARD_3: 8,
    CardType.CARD_4: 8,
    CardType.CARD_5: 8,
    CardType.CARD_6: 8,
    CardType.CARD_7: 8,
    CardType.CARD_8: 8,
    CardType.CARD_9: 8,
    CardType.CARD_PLUS_2: 8,
    CardType.CARD_PLUS_4: 4,
    CardType.CARD_SKIP: 8,
    CardType.CARD_WILDCARD: 4,
    CardType.CARD_REVERSE: 8,
}

UNO_CARD_POOL: tuple[tuple[CardType, Optional[CardColor]], ...] = tuple(
    (card_type, None)
    for card_type in UNO_WILD_CARD_TYPES
    for _ in range(UNO_CARD_TYPE_COUNTS[card_type])
) + tuple(
    (card_type, color)
    for card_type, total_count in UNO_CARD_TYPE_COUNTS.items()
    if card_type not in UNO_WILD_CARD_TYPES
    for color in CardColor
    for _ in range(total_count // len(CardColor))
)


class AIDifficulty(Type):
    EASY = auto()
    MEDIUM = auto()
    HARD = auto()
