from __future__ import annotations

import random
from typing import Optional

from stackslib.ai.beliefs import BeliefTracker, OpponentBelief
from stackslib.ai.encoding import (
    ALL_CARD_TYPES,
    ALL_COLORS,
    DRAW_TYPES,
    SPECIAL_TYPES,
    WILD_TYPES,
    _NUM_CARD_TYPES,
    _NUM_COLORED_TYPES,
    _TID_PLUS_2,
    _TID_PLUS_4,
    _HandSummary,
)
from stackslib.ai.heuristic import HeuristicAI, RandomAI
from stackslib.ai.monte_carlo import MonteCarloAI
from stackslib.ai.simulator import SimCard, _CompactSimState, _FastSimState
from stackslib.ai.types import (
    DEFAULT_AI_DIFFICULTY,
    AIDecision,
    AIStrategy,
    PublicActionRecord,
    PublicGameView,
    PublicPlayerState,
    _advance_turn_index,
    _predict_turn_outcome,
    _should_stack_type,
    _simulate_play_hand_and_top,
    build_public_view,
    is_card_playable_in_view,
    is_card_playable_raw,
    parse_ai_difficulty,
)
from stackslib.enums import AIDifficulty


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


__all__ = [
    'ALL_CARD_TYPES',
    'ALL_COLORS',
    'DEFAULT_AI_DIFFICULTY',
    'DRAW_TYPES',
    'SPECIAL_TYPES',
    'WILD_TYPES',
    'AIDecision',
    'AIStrategy',
    'BeliefTracker',
    'HeuristicAI',
    'MonteCarloAI',
    'OpponentBelief',
    'PublicActionRecord',
    'PublicGameView',
    'PublicPlayerState',
    'RandomAI',
    'SimCard',
    'build_public_view',
    'create_ai',
    'is_card_playable_in_view',
    'is_card_playable_raw',
    'parse_ai_difficulty',
]
