from __future__ import annotations

import random
from typing import Any, Optional

from stackslib.ai.encoding import (
    ALL_COLORS,
    _CID_PLUS_4,
    _CID_WILDCARD,
    _COLOR_TO_ID,
    _NUM_CARD_IDS,
    _NUM_CARD_TYPES,
    _NUM_COLORED_CIDS,
    _NUM_COLORED_TYPES,
    _NUM_COLORS,
    _SIM_CARD_TYPES,
    _TID_PLUS_2,
    _TID_PLUS_4,
    _TID_REVERSE,
    _TID_SKIP,
    _TID_WILDCARD,
    _TYPE_TO_ID,
    _UNO_CARD_ID_POOL,
    _UNO_CARD_ID_PROBS,
    _WILD_CID_OFFSET,
    _card_to_id,
)
from stackslib.enums import CardColor, CardType, UNO_CARD_POOL


SimCard = tuple[CardType, Optional[CardColor]]


class _CompactSimState:
    """
    O(1)-in-hand-size rule-exact UNO rollout simulator representing each player's hand
    as fixed-size integer frequency tables over the 54 distinct UNO card kinds.
    """
    __slots__ = (
        'counts',
        't_counts',
        'c_counts',
        'totals',
        'num_players',
        'top_type',
        'top_color',
        'turn_index',
        'direction',
        'pending_draw',
        'pending_draw_type',
        'pending_skips',
        'skipped_turns',
        'has_drawn',
        'stack_regular',
        'stack_draw',
        'stackable_type',
        'draw_queuing',
        'draw_until_playable',
        'keep_turn_after_draw',
        'skip_queuing',
        'skip_multi_turns',
        'skip_multi_players',
        'winner',
    )

    def __init__(
        self,
        counts: list[list[int]],
        t_counts: list[list[int]],
        c_counts: list[list[int]],
        totals: list[int],
        top_type: int,
        top_color: int,
        turn_index: int,
        direction: int,
        pending_draw: int,
        pending_draw_type: int,
        pending_skips: int,
        skipped_turns: list[int],
        has_drawn: bool,
        stack_regular: bool,
        stack_draw: bool,
        stackable_type: tuple[bool, ...],
        draw_queuing: bool,
        draw_until_playable: bool,
        keep_turn_after_draw: bool,
        skip_queuing: bool,
        skip_multi_turns: bool,
        skip_multi_players: bool,
    ) -> None:
        self.counts = counts
        self.t_counts = t_counts
        self.c_counts = c_counts
        self.totals = totals
        self.num_players = len(totals)
        self.top_type = top_type
        self.top_color = top_color
        self.turn_index = turn_index
        self.direction = direction
        self.pending_draw = pending_draw
        self.pending_draw_type = pending_draw_type
        self.pending_skips = pending_skips
        self.skipped_turns = skipped_turns
        self.has_drawn = has_drawn
        self.stack_regular = stack_regular
        self.stack_draw = stack_draw
        self.stackable_type = stackable_type
        self.draw_queuing = draw_queuing
        self.draw_until_playable = draw_until_playable
        self.keep_turn_after_draw = keep_turn_after_draw
        self.skip_queuing = skip_queuing
        self.skip_multi_turns = skip_multi_turns
        self.skip_multi_players = skip_multi_players
        self.winner: int = -1

    @classmethod
    def from_sim_hands(
        cls,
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
    ) -> '_CompactSimState':
        all_counts: list[list[int]] = []
        all_t_counts: list[list[int]] = []
        all_c_counts: list[list[int]] = []
        totals: list[int] = []
        for hand in hands:
            counts = [0] * _NUM_CARD_IDS
            t_counts = [0] * _NUM_CARD_TYPES
            c_counts = [0] * _NUM_COLORS
            for ct, cc in hand:
                cid = _card_to_id(ct, cc)
                if cid < 0:
                    continue
                counts[cid] += 1
                if cid < _NUM_COLORED_CIDS:
                    t_counts[cid >> 2] += 1
                    c_counts[cid & 3] += 1
                else:
                    t_counts[cid - _WILD_CID_OFFSET] += 1
            all_counts.append(counts)
            all_t_counts.append(t_counts)
            all_c_counts.append(c_counts)
            totals.append(len(hand))

        stack_regular = bool(rules.get('card_stacking', False))
        stack_draw = bool(rules.get('draw_card_stacking', False))
        stackable_type = tuple(
            (stack_draw if tid in (_TID_PLUS_2, _TID_PLUS_4) else stack_regular)
            for tid in range(_NUM_CARD_TYPES)
        )
        return cls(
            counts=all_counts,
            t_counts=all_t_counts,
            c_counts=all_c_counts,
            totals=totals,
            top_type=_TYPE_TO_ID[top_type] if top_type is not None else -1,
            top_color=_COLOR_TO_ID[top_color] if top_color is not None else -1,
            turn_index=turn_index,
            direction=direction,
            pending_draw=pending_draw,
            pending_draw_type=_TYPE_TO_ID[pending_draw_type] if pending_draw_type is not None else -1,
            pending_skips=pending_skips,
            skipped_turns=list(skipped_turns),
            has_drawn=has_drawn,
            stack_regular=stack_regular,
            stack_draw=stack_draw,
            stackable_type=stackable_type,
            draw_queuing=bool(rules.get('draw_card_queuing', False)),
            draw_until_playable=bool(rules.get('draw_until_playable', True)),
            keep_turn_after_draw=bool(rules.get('keep_turn_after_draw_penalty', False)),
            skip_queuing=bool(rules.get('skip_card_queuing', False)),
            skip_multi_turns=bool(rules.get('skip_multiple_turns', False)),
            skip_multi_players=bool(rules.get('skip_multiple_players', False)),
        )

    def _draw_one(self, p_idx: int, rng: random.Random) -> int:
        cid = rng.choice(_UNO_CARD_ID_POOL)
        self.counts[p_idx][cid] += 1
        self.totals[p_idx] += 1
        if cid < _NUM_COLORED_CIDS:
            self.t_counts[p_idx][cid >> 2] += 1
            self.c_counts[p_idx][cid & 3] += 1
        else:
            self.t_counts[p_idx][cid - _WILD_CID_OFFSET] += 1
        return cid

    def _draw_random(self, p_idx: int, count: int, rng: random.Random) -> None:
        if count <= 0:
            return
        if count == 1:
            self._draw_one(p_idx, rng)
            return
        counts = self.counts[p_idx]
        t_counts = self.t_counts[p_idx]
        c_counts = self.c_counts[p_idx]
        self.totals[p_idx] += count
        if count <= 30 or not hasattr(rng, 'binomialvariate'):
            pool = _UNO_CARD_ID_POOL
            choice = rng.choice
            for _ in range(count):
                cid = choice(pool)
                counts[cid] += 1
                if cid < _NUM_COLORED_CIDS:
                    t_counts[cid >> 2] += 1
                    c_counts[cid & 3] += 1
                else:
                    t_counts[cid - _WILD_CID_OFFSET] += 1
            return

        rem = count
        rem_p = 1.0
        binom = rng.binomialvariate
        probs = _UNO_CARD_ID_PROBS
        for cid in range(_NUM_CARD_IDS - 1):
            if rem <= 0:
                break
            prob = probs[cid]
            p = 1.0 if prob >= rem_p else prob / rem_p
            c = binom(rem, p)
            if c:
                counts[cid] += c
                if cid < _NUM_COLORED_CIDS:
                    t_counts[cid >> 2] += c
                    c_counts[cid & 3] += c
                else:
                    t_counts[cid - _WILD_CID_OFFSET] += c
                rem -= c
            rem_p -= prob
        if rem > 0:
            last_cid = _NUM_CARD_IDS - 1
            counts[last_cid] += rem
            t_counts[last_cid - _WILD_CID_OFFSET] += rem

    def _set_next_turn(self) -> None:
        n = self.num_players
        prev_idx = self.turn_index
        self.turn_index = (self.turn_index + self.direction) % n
        skipped = self.skipped_turns
        guard = 0
        while skipped[self.turn_index] > 0 and guard < 100:
            skipped[self.turn_index] -= 1
            self.turn_index = (self.turn_index + self.direction) % n
            guard += 1
        if self.turn_index == prev_idx:
            self.pending_draw = 0
            self.pending_draw_type = -1
            self.pending_skips = 0
        self.has_drawn = False

    def _skip_players(self, count: int) -> None:
        n = self.num_players
        self.turn_index = (self.turn_index + count * self.direction) % n
        self._set_next_turn()

    @staticmethod
    def _fast_best_color(c_counts: list[int], rng: random.Random) -> int:
        c0, c1, c2, c3 = c_counts
        m = c0
        if c1 > m:
            m = c1
        if c2 > m:
            m = c2
        if c3 > m:
            m = c3
        if m == 0:
            return rng.randrange(4)
        best: list[int] = []
        if c0 == m:
            best.append(0)
        if c1 == m:
            best.append(1)
        if c2 == m:
            best.append(2)
        if c3 == m:
            best.append(3)
        return best[0] if len(best) == 1 else rng.choice(best)

    def _playable_cids(self, p_idx: int) -> list[int]:
        counts = self.counts[p_idx]
        t_counts = self.t_counts[p_idx]
        if self.pending_draw > 0:
            pt = self.pending_draw_type
            if pt < 0 or t_counts[pt] == 0:
                return []
            if pt >= _NUM_COLORED_TYPES:
                return [pt + _WILD_CID_OFFSET]
            base = pt << 2
            return [base + c for c in range(4) if counts[base + c]]

        if self.pending_skips > 0:
            if t_counts[_TID_SKIP] == 0:
                return []
            base = _TID_SKIP << 2
            return [base + c for c in range(4) if counts[base + c]]

        res: list[int] = []
        tc = self.top_color
        tt = self.top_type
        if tc >= 0 and self.c_counts[p_idx][tc] > 0:
            for tid in range(_NUM_COLORED_TYPES):
                cid = (tid << 2) + tc
                if counts[cid]:
                    res.append(cid)
        if 0 <= tt < _NUM_COLORED_TYPES and t_counts[tt] > 0:
            base = tt << 2
            for c in range(4):
                if c != tc and counts[base + c]:
                    res.append(base + c)
        if counts[_CID_WILDCARD]:
            res.append(_CID_WILDCARD)
        if counts[_CID_PLUS_4]:
            res.append(_CID_PLUS_4)
        return res

    def apply_play(
        self,
        cid: int,
        chosen_color: int,
        rng: random.Random,
        forced_top_color: int = -1,
    ) -> None:
        p_idx = self.turn_index
        counts = self.counts[p_idx]
        t_counts = self.t_counts[p_idx]
        c_counts = self.c_counts[p_idx]
        n = self.num_players

        if cid >= _NUM_COLORED_CIDS:
            tid = cid - _WILD_CID_OFFSET
            if self.stackable_type[tid]:
                total_played = counts[cid]
                counts[cid] = 0
                t_counts[tid] = 0
                self.totals[p_idx] -= total_played
            else:
                total_played = 1
                counts[cid] -= 1
                t_counts[tid] -= 1
                self.totals[p_idx] -= 1
            self.top_type = tid
            self.top_color = chosen_color if chosen_color >= 0 else self._fast_best_color(c_counts, rng)
        else:
            tid = cid >> 2
            col = cid & 3
            if self.stackable_type[tid] and t_counts[tid] > 1:
                total_played = t_counts[tid]
                base = tid << 2
                if forced_top_color >= 0:
                    last_color = forced_top_color
                else:
                    r = rng.randrange(total_played - 1)
                    last_color = col
                    for c in range(4):
                        rem_c = counts[base + c] - (1 if c == col else 0)
                        if rem_c > 0:
                            if r < rem_c:
                                last_color = c
                                break
                            r -= rem_c
                c0 = counts[base]
                if c0:
                    c_counts[0] -= c0
                    counts[base] = 0
                c1 = counts[base + 1]
                if c1:
                    c_counts[1] -= c1
                    counts[base + 1] = 0
                c2 = counts[base + 2]
                if c2:
                    c_counts[2] -= c2
                    counts[base + 2] = 0
                c3 = counts[base + 3]
                if c3:
                    c_counts[3] -= c3
                    counts[base + 3] = 0
                t_counts[tid] = 0
                self.totals[p_idx] -= total_played
                self.top_color = last_color
            else:
                total_played = 1
                counts[cid] -= 1
                t_counts[tid] -= 1
                c_counts[col] -= 1
                self.totals[p_idx] -= 1
                self.top_color = col
            self.top_type = tid

        draw_amount = 0
        if tid == _TID_PLUS_2:
            draw_amount = 2 * total_played
        elif tid == _TID_PLUS_4:
            draw_amount = 4 * total_played

        if draw_amount > 0 and self.draw_queuing:
            self.pending_draw += draw_amount
            self.pending_draw_type = tid

        if self.totals[p_idx] <= 0:
            self.winner = p_idx
            return

        self.has_drawn = False
        if tid == _TID_SKIP:
            if self.skip_queuing:
                self.pending_skips += total_played
                self._set_next_turn()
            elif self.skip_multi_turns:
                target = (p_idx + self.direction) % n
                self.skipped_turns[target] += total_played
                self._set_next_turn()
            elif self.skip_multi_players:
                self._skip_players(total_played)
            else:
                self._skip_players(1)
        elif tid == _TID_REVERSE:
            if n > 2:
                self.direction = -self.direction
                self._set_next_turn()
        elif draw_amount > 0 and not self.draw_queuing:
            self._set_next_turn()
            if self.turn_index != p_idx:
                self._draw_random(self.turn_index, draw_amount, rng)
                if not self.keep_turn_after_draw:
                    self._set_next_turn()
        else:
            self._set_next_turn()

    def _choose_fast_rollout_play(self, p_idx: int, playable: list[int], rng: random.Random) -> tuple[int, int]:
        c_counts = self.c_counts[p_idx]
        if len(playable) == 1:
            cid = playable[0]
            if cid >= _NUM_COLORED_CIDS:
                return cid, self._fast_best_color(c_counts, rng)
            return cid, -1

        t_counts = self.t_counts[p_idx]
        hand_len = self.totals[p_idx]
        n = self.num_players
        next_idx = (p_idx + self.direction) % n
        next_cards = self.totals[next_idx]
        threat = next_cards <= 2
        prev_cards = self.totals[(p_idx - self.direction) % n] if n > 2 else next_cards

        queuing = self.draw_queuing
        keep_turn = self.keep_turn_after_draw
        skip_queuing = self.skip_queuing
        extra_2p = (n == 2 and not queuing and not keep_turn)
        stackable = self.stackable_type
        wild_count = t_counts[_TID_WILDCARD] + t_counts[_TID_PLUS_4]
        rand = rng.random

        best_score = -1e9
        best_cid = playable[0]

        for cid in playable:
            if cid >= _NUM_COLORED_CIDS:
                tid = cid - _WILD_CID_OFFSET
                col = -1
            else:
                tid = cid >> 2
                col = cid & 3

            stack_n = t_counts[tid] if stackable[tid] else 1
            if stack_n >= hand_len:
                return cid, (self._fast_best_color(c_counts, rng) if cid >= _NUM_COLORED_CIDS else -1)

            s = 10.0 * (stack_n - 1)
            if tid == _TID_PLUS_4:
                s += 16.0 if (threat or extra_2p) else (2.0 if wild_count > 1 else -4.0)
            elif tid == _TID_PLUS_2:
                s += 13.0 if (threat or extra_2p) else (3.5 if not queuing else 0.5)
            elif tid == _TID_WILDCARD:
                s += -9.0 if (wild_count == 1 and hand_len > 2) else -1.5
            elif tid == _TID_SKIP:
                s += 13.0 if (threat or (n == 2 and not skip_queuing)) else 2.5
            elif tid == _TID_REVERSE:
                if n == 2:
                    s += 14.0
                else:
                    s += 11.0 if (threat and prev_cards > next_cards) else (-7.0 if prev_cards <= 2 else 1.0)
            else:
                cc_n = c_counts[col]
                s += 2.0 + 1.8 * (cc_n if cc_n < 6 else 6)

            if hand_len - stack_n == 1:
                if wild_count > (stack_n if cid >= _NUM_COLORED_CIDS else 0):
                    s += 10.0

            s += 0.8 * rand() - 0.4
            if s > best_score:
                best_score = s
                best_cid = cid

        if best_cid >= _NUM_COLORED_CIDS:
            return best_cid, self._fast_best_color(c_counts, rng)
        return best_cid, -1

    def step_turn(self, rng: random.Random) -> None:
        if self.winner >= 0:
            return
        p_idx = self.turn_index

        if self.pending_skips > 0:
            playable = self._playable_cids(p_idx)
            if playable:
                cid, color = self._choose_fast_rollout_play(p_idx, playable, rng)
                self.apply_play(cid, color, rng)
            else:
                skip_count = self.pending_skips
                self.pending_skips = 0
                if self.skip_multi_turns:
                    if skip_count > 1:
                        self.skipped_turns[p_idx] += skip_count - 1
                    self._set_next_turn()
                elif self.skip_multi_players:
                    self._skip_players(skip_count - 1)
                else:
                    self._set_next_turn()
            return

        if self.pending_draw > 0:
            playable = self._playable_cids(p_idx)
            if playable:
                cid, color = self._choose_fast_rollout_play(p_idx, playable, rng)
                self.apply_play(cid, color, rng)
                return
            self._draw_random(p_idx, self.pending_draw, rng)
            self.pending_draw = 0
            self.pending_draw_type = -1
            if not self.keep_turn_after_draw:
                self._set_next_turn()
                return
            self.has_drawn = False

        playable = self._playable_cids(p_idx)
        if playable:
            cid, color = self._choose_fast_rollout_play(p_idx, playable, rng)
            self.apply_play(cid, color, rng)
            return

        if self.draw_until_playable:
            draws = 0
            tt = self.top_type
            tc = self.top_color
            while draws < 25:
                cid = self._draw_one(p_idx, rng)
                draws += 1
                if cid >= _NUM_COLORED_CIDS or (cid >> 2) == tt or (cid & 3) == tc:
                    color = self._fast_best_color(self.c_counts[p_idx], rng) if cid >= _NUM_COLORED_CIDS else -1
                    self.apply_play(cid, color, rng)
                    return
            self._set_next_turn()
            return

        cid = self._draw_one(p_idx, rng)
        self.has_drawn = True
        if cid >= _NUM_COLORED_CIDS or (cid >> 2) == self.top_type or (cid & 3) == self.top_color:
            color = self._fast_best_color(self.c_counts[p_idx], rng) if cid >= _NUM_COLORED_CIDS else -1
            self.apply_play(cid, color, rng)
        else:
            self._set_next_turn()

    def effective_hand_size(self, p_idx: int) -> float:
        total = self.totals[p_idx]
        if total <= 0:
            return 0.0
        if not self.stack_regular and not self.stack_draw:
            return float(total)
        t_counts = self.t_counts[p_idx]
        stackable = self.stackable_type
        eff = 0.0
        for tid in range(_NUM_CARD_TYPES):
            c = t_counts[tid]
            if c:
                if stackable[tid]:
                    eff += 1.0 + 0.15 * (c - 1)
                else:
                    eff += float(c)
        return eff


class _FastSimState:
    """
    Backwards-compatible adapter around _CompactSimState accepting list-of-SimCard hands.
    """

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
        self.rules = rules
        self._sim = _CompactSimState.from_sim_hands(
            hands=hands,
            top_type=top_type,
            top_color=top_color,
            turn_index=turn_index,
            direction=direction,
            pending_draw=pending_draw,
            pending_draw_type=pending_draw_type,
            pending_skips=pending_skips,
            skipped_turns=skipped_turns,
            has_drawn=has_drawn,
            rules=rules,
        )

    @staticmethod
    def _random_card(rng: random.Random) -> SimCard:
        return rng.choice(UNO_CARD_POOL)

    @property
    def turn_index(self) -> int:
        return self._sim.turn_index

    @property
    def direction(self) -> int:
        return self._sim.direction

    @property
    def pending_draw(self) -> int:
        return self._sim.pending_draw

    @property
    def pending_draw_type(self) -> Optional[CardType]:
        pt = self._sim.pending_draw_type
        return _SIM_CARD_TYPES[pt] if pt >= 0 else None

    @property
    def pending_skips(self) -> int:
        return self._sim.pending_skips

    @property
    def skipped_turns(self) -> list[int]:
        return self._sim.skipped_turns

    @property
    def has_drawn(self) -> bool:
        return self._sim.has_drawn

    @property
    def top_type(self) -> Optional[CardType]:
        tt = self._sim.top_type
        return _SIM_CARD_TYPES[tt] if tt >= 0 else None

    @property
    def top_color(self) -> Optional[CardColor]:
        tc = self._sim.top_color
        return ALL_COLORS[tc] if tc >= 0 else None

    @property
    def winner(self) -> Optional[int]:
        return self._sim.winner if self._sim.winner >= 0 else None

    def apply_play(self, card_idx: int, chosen_color: Optional[CardColor], rng: random.Random) -> None:
        ct, cc = self.hands[self._sim.turn_index][card_idx]
        cid = _card_to_id(ct, cc)
        col_id = _COLOR_TO_ID[chosen_color] if chosen_color is not None else -1
        self._sim.apply_play(cid, col_id, rng)

    def step_turn(self, rng: random.Random) -> None:
        self._sim.step_turn(rng)
