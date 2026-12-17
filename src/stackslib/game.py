import logging
import random

from stackslib.ai import (
    AIDecision,
    AIStrategy,
    PublicActionRecord,
    build_public_view,
    create_ai,
    parse_ai_difficulty,
)
from stackslib.enums import *
from stackslib.exceptions import *
from stackslib.rules import DEFAULT_RULES, normalize_rules

from typing import Any, Generator, Optional


class GameEvent:
    def __init__(self, type_: GameEventType, payload: dict[str, Any]):
        self.type: GameEventType = type_
        self.payload: dict[str, Any] = payload


class Card:
    def __init__(self, card_type: Optional[CardType], color: Optional[CardColor]):
        self.card_type: Optional[CardType] = card_type
        self.is_wild: bool = self.card_type in (CardType.CARD_WILDCARD, CardType.CARD_PLUS_4)
        self.is_special: bool = self.is_wild or self.card_type in (CardType.CARD_PLUS_2, CardType.CARD_REVERSE, CardType.CARD_SKIP)
        self.color: Optional[CardColor] = color
        if not isinstance(self.card_type, CardType) and not isinstance(self.color, CardColor):
            raise InvalidCardException

    def __repr__(self) -> str:
        if self.card_type is None and self.color is not None:
            return f'* {self.color.name}'
        card_type_name: str = ' '.join(self.card_type.name.split('_')[1:]).replace('PLUS ', '+')
        return card_type_name if self.color is None else f'{card_type_name} {self.color.name}'

    def __str__(self) -> str:
        color: str = f'[bright_{self.color.name.lower()}]' if self.color is not None else '[bright_white]'
        return color + self.__repr__() + '[bright_white]'

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Card):
            return self.card_type == other.card_type and self.color == other.color
        else:
            return NotImplemented # TODO

    @staticmethod
    def from_str(value: str) -> Optional['Card']:
        try:
            card_type, card_color = value.upper().split(' ')
            card: Optional['Card'] = Card(CardType["CARD_" + card_type.replace('+', 'PLUS_')], CardColor[card_color])
        except ValueError:
            if value.upper() == 'WILDCARD':
                card = Card(CardType.CARD_WILDCARD, None)
            elif value.upper() == '+4':
                card = Card(CardType.CARD_PLUS_4, None)
            else:
                card = None # Raise exception?
        except KeyError:
            card = None
        return card

    def playable(self, comparator: 'Card') -> bool:
        """
        Compares two cards between their types and colors.
        :param comparator: card object
        :return: true, if they're similar
        """
        return (
            self.is_wild
            or (self.card_type is not None and self.card_type == comparator.card_type)
            or (self.color is not None and self.color == comparator.color)
        )


class Deck:
    def draw(self, number: int = 1) -> list[Card]:
        """
        Draws a specified amount of cards.
        :param number: a number of cards that you want to draw. Default is 1.
        :return: a list of cards, if the amount is greater than 1.
        """
        return [self.stack for _ in range(number)]

    @staticmethod
    def _stack() -> Generator[Card, None, None]:
        card_type, color = random.choice(UNO_CARD_POOL)
        yield Card(card_type, color)

    @property
    def stack(self) -> Card:
        return next(self._stack())


class Player:
    def __init__(
        self,
        name: str = '',
        is_computer: Optional[bool] = None,
        ai_difficulty: Optional[AIDifficulty | str] = None,
        ai_strategy: Optional[AIStrategy] = None,
    ):
        self.hand: list[Card] = []
        self.name: str = name
        if is_computer is None:
            self.is_computer: bool = 'computer' in self.name.lower() if self.name is not None else False
        else:
            self.is_computer: bool = is_computer
        self._ai_difficulty: AIDifficulty = parse_ai_difficulty(ai_difficulty)
        self._ai_strategy: Optional[AIStrategy] = ai_strategy

    @property
    def ai_difficulty(self) -> AIDifficulty:
        return self._ai_difficulty

    @ai_difficulty.setter
    def ai_difficulty(self, value: AIDifficulty | str | None) -> None:
        self._ai_difficulty = parse_ai_difficulty(value)
        self._ai_strategy = None

    @property
    def ai_strategy(self) -> AIStrategy:
        if self._ai_strategy is None:
            self._ai_strategy = create_ai(self._ai_difficulty)
        return self._ai_strategy

    @ai_strategy.setter
    def ai_strategy(self, strategy: Optional[AIStrategy]) -> None:
        self._ai_strategy = strategy

    def format_hand_contents(self) -> str:
        return ', '.join([card.__str__() for card in self.hand])

    def __repr__(self) -> str:
        return f'{self.name}: ' + ', '.join([str(self.hand)])


class Table:
    def __init__(self, players: list[Player], rules: Optional[dict[str, Any]] = None):
        self.rules: dict[str, Any] = normalize_rules(rules)
        self.players: list[Player] = players
        self.deck: Deck = Deck()
        self.stack: list[Card] = self.deck.draw()
        self.turn_index: int = 0
        self.direction: int = 1
        self.pending_draw: int = 0
        self.pending_draw_card_type: Optional[CardType] = None
        self.pending_skips: int = 0
        self.skipped_turns: dict[Player, int] = {}
        self.has_drawn_this_turn: bool = False
        self.history: list[PublicActionRecord] = []
        for player in players:
            player.hand = self.deck.draw(self.rules['starting_cards'])

    def _record_history(self, record: PublicActionRecord) -> None:
        self.history.append(record)
        if len(self.history) > 256:
            del self.history[:-256]

    @property
    def last_played_card(self) -> Card:
        return self.stack[0]

    @property
    def turn(self) -> Player:
        return self.players[self.turn_index]

    def is_card_playable(self, card: Card) -> bool:
        """
        Checks whether a card can currently be played considering active draw or skip queues.
        """
        if self.pending_draw > 0:
            return card.card_type == self.pending_draw_card_type
        if self.pending_skips > 0:
            return card.card_type == CardType.CARD_SKIP
        return card.playable(self.last_played_card)

    def play(
        self,
        card: Card,
        player: Player,
        stacking_active: bool = False,
        chosen_color: Optional[CardColor] = None,
    ) -> GameEvent:
        """
        Puts the selected card on top of the stack.
        :param card: card object.
        :param player: player object.
        :param stacking_active: describes if the player is currently in the middle of card-stacking.
        :param chosen_color: optional color selected for a wild card.
        :return: a GameEvent object, could be NO_EVENT, AWAIT_COLOR_INPUT, COLOR_CHANGED or STACKING_ACTIVE
        """
        event: GameEvent = GameEvent(GameEventType.NO_EVENT, {})
        top_card_before: Card = self.last_played_card

        if not stacking_active and not self.is_card_playable(card):
            raise CardNotPlayableError(f"The player {player.name} cannot play with {card}.")
        if card not in player.hand:
            raise CardNotInPossessionError(f"The player {player.name} does not have {card} card.")

        self.stack.insert(0, card)
        player.hand.remove(card)

        draw_amount = 0
        if card.card_type == CardType.CARD_PLUS_2:
            draw_amount = 2
        elif card.card_type == CardType.CARD_PLUS_4:
            draw_amount = 4

        stacked_cards: list[Card] = []
        if not stacking_active:
            if card.card_type in (CardType.CARD_PLUS_2, CardType.CARD_PLUS_4):
                should_stack = self.rules['draw_card_stacking']
            elif card.card_type is not None:
                should_stack = self.rules['card_stacking']
            else:
                should_stack = False

            if should_stack:
                matching_cards = [
                    hand_card for hand_card in list(player.hand)
                    if hand_card.card_type == card.card_type
                ]
                for matching_card in matching_cards:
                    self.play(matching_card, player, stacking_active=True)
                    stacked_cards.append(matching_card)

            total_draw = draw_amount * (1 + len(stacked_cards))
            if total_draw > 0 and self.rules['draw_card_queuing']:
                self.pending_draw += total_draw
                self.pending_draw_card_type = card.card_type

            resolved_wild_color: Optional[CardColor] = None
            if card.is_wild:
                if chosen_color is not None:
                    resolved_wild_color = chosen_color
                    self.stack[0] = Card(card.card_type, resolved_wild_color)
                    payload: dict[str, Any] = {'player': player, 'new_color': resolved_wild_color}
                    if stacked_cards:
                        payload['stacked_cards'] = stacked_cards
                    event = GameEvent(GameEventType.COLOR_CHANGED, payload)
                elif player.is_computer:
                    view = build_public_view(self, player)
                    resolved_wild_color = player.ai_strategy.choose_color(view, remaining_hand=player.hand)
                    self.stack[0] = Card(card.card_type, resolved_wild_color)
                    payload = {'player': player, 'new_color': resolved_wild_color}
                    if stacked_cards:
                        payload['stacked_cards'] = stacked_cards
                    event = GameEvent(GameEventType.COLOR_CHANGED, payload)
                else:
                    payload = {'player': player}
                    if stacked_cards:
                        payload['stacked_cards'] = stacked_cards
                    event = GameEvent(GameEventType.AWAIT_COLOR_INPUT, payload)
                logging.debug(f"Card on stack: {self.stack[0]}")
            elif stacked_cards:
                event = GameEvent(GameEventType.STACKING_ACTIVE, {'stacked_cards': stacked_cards})

            self._record_history(
                PublicActionRecord(
                    player_name=player.name,
                    action='play',
                    card_type=card.card_type,
                    card_color=self.stack[0].color if not card.is_wild else None,
                    stacked_count=len(stacked_cards),
                    chosen_color=resolved_wild_color,
                    top_card_type_before=top_card_before.card_type,
                    top_card_color_before=top_card_before.color,
                )
            )

            self.has_drawn_this_turn = False
            if card.card_type == CardType.CARD_SKIP:
                skip_count = 1 + len(stacked_cards)
                if self.rules['skip_card_queuing']:
                    self.pending_skips += skip_count
                    self.set_next_turn()
                elif self.rules['skip_multiple_turns']:
                    target = self.next_turn
                    self.skipped_turns[target] = self.skipped_turns.get(target, 0) + skip_count
                    self.set_next_turn()
                elif self.rules['skip_multiple_players']:
                    self.skip_players(skip_count)
                else:
                    self.skip_next_player()
            elif card.card_type == CardType.CARD_REVERSE:
                if len(self.players) > 2:
                    self.reverse_queue()
                    self.set_next_turn()
            elif total_draw > 0 and not self.rules['draw_card_queuing']:
                previous_turn_index = self.turn_index
                self.set_next_turn()
                if self.turn_index != previous_turn_index:
                    self.deal_card(self.turn, total_draw)
                    if not self.rules['keep_turn_after_draw_penalty']:
                        self.set_next_turn()
            else:
                self.set_next_turn()

        return event

    def draw_card(self, player: Player) -> list[Card]:
        """
        Draws card(s) for the current player according to the active game rules.
        """
        if player != self.turn:
            raise DrawNotAllowedError("It is not your turn.")

        if self.pending_skips > 0:
            raise DrawNotAllowedError("You must play a skip card or pass to accept the skip.")

        if self.pending_draw > 0:
            top_before = self.last_played_card
            amount = self.pending_draw
            drawn_cards = self.deck.draw(amount)
            player.hand.extend(drawn_cards)
            self.pending_draw = 0
            self.pending_draw_card_type = None
            self._record_history(
                PublicActionRecord(
                    player_name=player.name,
                    action='draw',
                    top_card_type_before=top_before.card_type,
                    top_card_color_before=top_before.color,
                    drawn_count=len(drawn_cards),
                    was_penalty_draw=True,
                )
            )
            if not self.rules['keep_turn_after_draw_penalty']:
                self.set_next_turn()
            else:
                self.has_drawn_this_turn = False
            return drawn_cards

        if self.rules['draw_until_playable']:
            if any(self.is_card_playable(card) for card in player.hand):
                raise DrawNotAllowedError("You already have a playable card.")
            top_before = self.last_played_card
            drawn_cards = self.deck.draw(1)
            player.hand.extend(drawn_cards)
            self.has_drawn_this_turn = True
            self._record_history(
                PublicActionRecord(
                    player_name=player.name,
                    action='draw',
                    top_card_type_before=top_before.card_type,
                    top_card_color_before=top_before.color,
                    drawn_count=len(drawn_cards),
                    was_penalty_draw=False,
                )
            )
            return drawn_cards

        if self.has_drawn_this_turn:
            raise DrawNotAllowedError("You can only draw one card per turn.")

        top_before = self.last_played_card
        drawn_cards = self.deck.draw(1)
        player.hand.extend(drawn_cards)
        self.has_drawn_this_turn = True
        self._record_history(
            PublicActionRecord(
                player_name=player.name,
                action='draw',
                top_card_type_before=top_before.card_type,
                top_card_color_before=top_before.color,
                drawn_count=len(drawn_cards),
                was_penalty_draw=False,
            )
        )
        if not any(self.is_card_playable(card) for card in player.hand):
            self.set_next_turn()
        return drawn_cards

    def pass_turn(self, player: Player) -> None:
        """
        Passes the current player's turn if allowed by the active rules,
        or accepts an active queued skip penalty.
        """
        if player != self.turn:
            raise TurnPassNotAllowedError("It is not your turn.")
        if self.pending_draw > 0:
            raise TurnPassNotAllowedError(f"You must play a draw card or draw {self.pending_draw} cards.")
        if self.pending_skips > 0:
            top_before = self.last_played_card
            skip_count = self.pending_skips
            self.pending_skips = 0
            self._record_history(
                PublicActionRecord(
                    player_name=player.name,
                    action='pass',
                    top_card_type_before=top_before.card_type,
                    top_card_color_before=top_before.color,
                    was_skip_accept=True,
                )
            )
            if self.rules['skip_multiple_turns']:
                if skip_count > 1:
                    self.skipped_turns[player] = self.skipped_turns.get(player, 0) + (skip_count - 1)
                self.set_next_turn()
            elif self.rules['skip_multiple_players']:
                self.skip_players(skip_count - 1)
            else:
                self.set_next_turn()
            return
        if not self.rules['allow_pass']:
            raise TurnPassNotAllowedError("Passing turns is disabled by the game rules.")
        top_before = self.last_played_card
        self._record_history(
            PublicActionRecord(
                player_name=player.name,
                action='pass',
                top_card_type_before=top_before.card_type,
                top_card_color_before=top_before.color,
                was_skip_accept=False,
            )
        )
        self.set_next_turn()

    def deal_card(self, player: Player, amount: int = 1):
        """
        Gives the player a card from the deck.
        """
        cards = self.deck.draw(amount)
        player.hand.extend(cards)

    @property
    def next_turn(self) -> Player:
        return self.players[(self.turn_index + self.direction) % len(self.players)]

    def get_skipped_turns(self, player: Player) -> int:
        return self.skipped_turns.get(player, 0)

    def _consume_skipped_turns(self) -> list[Player]:
        skipped: list[Player] = []
        while self.players and self.skipped_turns.get(self.turn, 0) > 0:
            skipped_player = self.turn
            remaining = self.skipped_turns[skipped_player] - 1
            if remaining > 0:
                self.skipped_turns[skipped_player] = remaining
            else:
                del self.skipped_turns[skipped_player]
            skipped.append(skipped_player)
            self.turn_index = (self.turn_index + self.direction) % len(self.players)
        return skipped

    def set_next_turn(self):
        previous_turn_index = self.turn_index
        self.turn_index = (self.turn_index + self.direction) % len(self.players)
        self._consume_skipped_turns()
        if self.turn_index == previous_turn_index:
            self.pending_draw = 0
            self.pending_draw_card_type = None
            self.pending_skips = 0
        self.has_drawn_this_turn = False

    def reverse_queue(self):
        self.direction *= -1

    def skip_players(self, count: int = 1) -> list[Player]:
        skipped: list[Player] = []
        for _ in range(count):
            self.turn_index = (self.turn_index + self.direction) % len(self.players)
            skipped.append(self.turn)
        self.set_next_turn()
        return skipped

    def skip_next_player(self):
        self.skip_players(1)


class Game(Table):
    def __init__(self, players: list[Player], rules: Optional[dict[str, Any]] = None):
        super().__init__(players, rules)
        self.active: bool = True
        self.winner: Player | None = None
        while self.last_played_card.is_special:
            self.stack = self.deck.draw()

    def end(self):
        """
        Ends the game and sets its status to inactive.
        """
        if not self.active:
            raise RuntimeError("The game is already inactive.")
        self.active: bool = False

    def get_winner(self) -> Optional[Player]:
        """
        Checks if somebody has won the game.
        """
        for player in self.players:
            if not player.hand:
                return player
        return None

    def win(self, player: Player):
        """
        Sets the game winner and ends it.
        :param player: player object
        """
        if self.winner is not None:
            raise WinnerAlreadySetException("The winner has already been set.")
        self.winner = player
        self.end()


class Turn:
    def __init__(self, table: Table, strategy: Optional[AIStrategy] = None):
        self.table: Table = table
        self.last_card: Card = self.table.last_played_card
        self.hand: list[Card] = self.table.turn.hand
        self.strategy: AIStrategy = strategy if strategy is not None else self.table.turn.ai_strategy
        self.last_decision: Optional[AIDecision] = None

    @property
    def playable_cards(self) -> list[Card]:
        return [card for card in self.hand if self.table.is_card_playable(card)]

    @property
    def most_reasonable_color(self) -> CardColor:
        view = build_public_view(self.table, self.table.turn)
        return self.strategy.choose_color(view, remaining_hand=self.hand)

    def choose_decision(self) -> Optional[AIDecision]:
        """
        Chooses the best playable (card, chosen_color) without mutating table state.
        Returns None if no card is currently playable.
        """
        if not self.playable_cards:
            self.last_decision = None
            return None
        view = build_public_view(self.table, self.table.turn)
        self.last_decision = self.strategy.choose_play(view)
        return self.last_decision

    def get_decision(self) -> Optional[AIDecision]:
        """
        Resolves mandatory skips/draws according to active rules and returns the chosen AIDecision,
        or None if the turn ended via draw/pass without playing a card.
        """
        self.last_decision = None
        if self.table.pending_skips > 0:
            if self.playable_cards:
                return self.choose_decision()
            self.table.pass_turn(self.table.turn)
            return None

        if self.table.pending_draw > 0:
            if self.playable_cards:
                return self.choose_decision()
            current_player = self.table.turn
            self.table.draw_card(current_player)
            if self.table.turn != current_player:
                return None

        if self.playable_cards:
            return self.choose_decision()

        if self.table.rules['draw_until_playable']:
            while not self.playable_cards:
                self.table.draw_card(self.table.turn)
            return self.choose_decision()

        current_player = self.table.turn
        self.table.draw_card(current_player)
        if self.table.turn == current_player and self.playable_cards:
            return self.choose_decision()
        return None

    def get_result(self) -> Optional[Card]:
        decision = self.get_decision()
        return decision.card if decision is not None else None
