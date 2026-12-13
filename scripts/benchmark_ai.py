#!/usr/bin/env python3
"""
Benchmark script for comparing stackslib AI difficulties (easy, medium, hard)
across different rule sets and player counts.
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import random
import sys
import time
from typing import Any

SRC_DIR = Path(__file__).resolve().parent.parent / 'src'
if SRC_DIR.is_dir() and str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from stackslib.enums import AIDifficulty
from stackslib.game import Game, Player, Turn
from stackslib.rules import DEFAULT_RULES, load_rules


def play_bot_game(
    difficulties: list[AIDifficulty],
    rules: dict[str, Any],
    max_turns: int = 500,
) -> tuple[str | None, dict[str, list[float]]]:
    """
    Runs a single automated game between bots of the specified difficulties.
    Returns (winner_label, per_difficulty_decision_times_ms).
    """
    players = [
        Player(f"{diff.name.lower()}_{idx}", is_computer=True, ai_difficulty=diff)
        for idx, diff in enumerate(difficulties, start=1)
    ]
    game = Game(players, rules)
    timings_ms: dict[str, list[float]] = {diff.name.lower(): [] for diff in set(difficulties)}

    turns = 0
    while game.active and turns < max_turns:
        current = game.turn
        label = current.ai_difficulty.name.lower()
        start = time.perf_counter()
        decision = Turn(game).get_decision()
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        timings_ms[label].append(elapsed_ms)

        if decision is not None:
            game.play(decision.card, current, chosen_color=decision.chosen_color)
            winner = game.get_winner()
            if winner is not None:
                game.win(winner)
                return winner.ai_difficulty.name.lower(), timings_ms
        turns += 1

    return None, timings_ms


def run_matchup(
    title: str,
    difficulties: list[AIDifficulty],
    rules: dict[str, Any],
    games: int,
    seed: int = 42,
) -> None:
    random.seed(seed)
    wins: Counter[str] = Counter()
    all_timings: dict[str, list[float]] = {d.name.lower(): [] for d in set(difficulties)}
    draws = 0

    for game_idx in range(games):
        # Rotate seating order each game so first-player advantage cancels out
        shift = game_idx % len(difficulties)
        rotated = difficulties[shift:] + difficulties[:shift]
        winner, timings = play_bot_game(rotated, rules)
        if winner is None:
            draws += 1
        else:
            wins[winner] += 1
        for label, values in timings.items():
            all_timings[label].extend(values)

    print(f"\n=== {title} ({games} games) ===")
    for diff_label in sorted(set(d.name.lower() for d in difficulties)):
        count = wins[diff_label]
        pct = 100.0 * count / games
        times = all_timings[diff_label]
        avg_ms = sum(times) / max(len(times), 1)
        print(f"  {diff_label:8s}: {count:4d}/{games} wins ({pct:5.1f}%) | avg decision: {avg_ms:6.3f} ms")
    if draws:
        print(f"  timeouts: {draws:4d}/{games}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark stackslib AI difficulties.")
    parser.add_argument('--games', type=int, default=200, help='Number of games per matchup (default: 200).')
    parser.add_argument('--seed', type=int, default=42, help='Random seed (default: 42).')
    parser.add_argument('--rules', default=None, help='Optional JSON rules string or file path.')
    args = parser.parse_args()

    default_rules = DEFAULT_RULES.copy()
    repo_rules_path = Path(__file__).resolve().parent.parent / 'rules.json'
    advanced_rules = (
        load_rules(args.rules)
        if args.rules is not None
        else (load_rules(repo_rules_path) if repo_rules_path.is_file() else default_rules)
    )

    run_matchup("1v1 Default Rules: MEDIUM vs EASY", [AIDifficulty.MEDIUM, AIDifficulty.EASY], default_rules, args.games, args.seed)
    run_matchup("1v1 Advanced Rules: MEDIUM vs EASY", [AIDifficulty.MEDIUM, AIDifficulty.EASY], advanced_rules, args.games, args.seed + 1)
    run_matchup(
        "4-player Default Rules: 1x MEDIUM vs 3x EASY",
        [AIDifficulty.MEDIUM, AIDifficulty.EASY, AIDifficulty.EASY, AIDifficulty.EASY],
        default_rules,
        args.games,
        args.seed + 2,
    )
    run_matchup("1v1 Default Rules: HARD vs EASY", [AIDifficulty.HARD, AIDifficulty.EASY], default_rules, min(args.games, 120), args.seed + 3)
    run_matchup("1v1 Default Rules: HARD vs MEDIUM", [AIDifficulty.HARD, AIDifficulty.MEDIUM], default_rules, min(args.games, 150), args.seed + 4)
    run_matchup("1v1 Advanced Rules: HARD vs MEDIUM", [AIDifficulty.HARD, AIDifficulty.MEDIUM], advanced_rules, min(args.games, 150), args.seed + 5)


if __name__ == '__main__':
    main()
