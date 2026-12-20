import asyncio
import argparse
import json
import logging
from dataclasses import dataclass, field
from typing import Any

from stackslib import __version__
from stackslib.ai import AIDecision, parse_ai_difficulty
from stackslib.enums import AIDifficulty, CardColor, GameEventType
from stackslib.exceptions import (
    CardNotInPossessionError,
    CardNotPlayableError,
    DrawNotAllowedError,
    InvalidRulesError,
    TurnPassNotAllowedError,
)
from stackslib.game import Card, Game, GameEvent, Player, Turn
from stackslib.protocol import (
    card_from_dict,
    card_to_dict,
    error_message,
    event_to_dict,
    info_message,
    lobby_view,
    state_message,
)
from stackslib.rules import DEFAULT_RULES, load_rules, normalize_rules, parse_rules_input


@dataclass
class Room:
    name: str
    rules: dict[str, Any]
    players: dict[str, Player] = field(default_factory=dict)
    connections: dict[str, Any] = field(default_factory=dict)
    announced_departures: set[str] = field(default_factory=set)
    game: Game | None = None
    computer_turn_in_progress: bool = False

    @property
    def started(self) -> bool:
        return self.game is not None and not self.finished

    @property
    def finished(self) -> bool:
        return (
            self.game is not None
            and (
                not self.game.active
                or self.game.winner is not None
                or self.game.get_winner() is not None
            )
        )

    def add_player(self, name: str, websocket: Any) -> Player:
        if self.started:
            raise ValueError("This game has already started.")
        if name in self.players:
            raise ValueError("That player name is already taken in this room.")
        self.announced_departures.discard(name)
        player = Player(name, is_computer=False)
        self.players[name] = player
        self.connections[name] = websocket
        return player

    def _next_computer_name(self) -> str:
        index = 1
        while f"computer{index}" in self.players:
            index += 1
        return f"computer{index}"

    def add_computer(
        self,
        name: str | None = None,
        difficulty: AIDifficulty | str | None = None,
    ) -> Player:
        if self.started:
            raise ValueError("This game has already started.")
        parsed_difficulty = parse_ai_difficulty(difficulty)
        if name is not None:
            normalized_name = name.strip().lower()
            if not normalized_name:
                raise ValueError("Computer name cannot be empty.")
            if normalized_name in self.players:
                raise ValueError("That player name is already taken in this room.")
            computer_name = normalized_name
        else:
            computer_name = self._next_computer_name()
        player = Player(computer_name, is_computer=True, ai_difficulty=parsed_difficulty)
        self.players[computer_name] = player
        return player

    def remove_computer(self, name: str | None = None) -> Player:
        if self.started:
            raise ValueError("This game has already started.")
        if name is not None:
            normalized_name = name.strip().lower()
            player = self.players.get(normalized_name)
            if player is None:
                raise ValueError("Computer player not found.")
            if not player.is_computer:
                raise ValueError("Only computer players can be removed.")
            del self.players[normalized_name]
            return player

        computer_names = [
            player_name for player_name, player in self.players.items()
            if player.is_computer
        ]
        if not computer_names:
            raise ValueError("There are no computer players in this room.")
        last_name = computer_names[-1]
        return self.players.pop(last_name)

    def set_rules(self, rules: dict[str, Any] | str) -> dict[str, Any]:
        if self.started:
            raise ValueError("This game has already started.")
        self.rules = parse_rules_input(rules, base=self.rules)
        return self.rules

    def reset_rules(self, default_rules: dict[str, Any]) -> dict[str, Any]:
        if self.started:
            raise ValueError("This game has already started.")
        self.rules = normalize_rules(default_rules)
        return self.rules

    def remove_connection(self, websocket: Any) -> list[Player]:
        disconnected = [
            name for name, connection in self.connections.items()
            if connection == websocket
        ]
        removed_players = []
        for name in disconnected:
            del self.connections[name]
            player = self.players.pop(name, None)
            if player is not None:
                removed_players.append(player)
        return removed_players


class UnoServer:
    def __init__(self, rules: dict[str, Any] | None = None, computer_turn_delay: float = 0.5) -> None:
        self.rooms: dict[str, Room] = {}
        self.default_rules = normalize_rules(rules)
        self.computer_turn_delay = computer_turn_delay
        self.version = __version__

    @property
    def rules(self) -> dict[str, Any]:
        return self.default_rules

    async def handler(self, websocket: Any) -> None:
        room: Room | None = None
        player: Player | None = None
        try:
            join_message = await self._receive_json(websocket)
            if join_message.get('action') != 'join':
                await self._send(websocket, error_message("First message must be a join action."))
                return

            room_name = str(join_message.get('room') or 'default')
            player_name = str(join_message.get('name') or '').strip().lower()
            if not player_name:
                await self._send(websocket, error_message("Player name is required."))
                return

            existing_room = self.rooms.get(room_name)
            if existing_room is None:
                raw_rules = join_message.get('rules')
                if raw_rules is not None:
                    room_rules = parse_rules_input(raw_rules, base=self.default_rules)
                else:
                    room_rules = self.default_rules.copy()
                room = Room(room_name, room_rules)
                self.rooms[room_name] = room
            else:
                room = existing_room

            player = room.add_player(player_name, websocket)
            if room.finished:
                room.game = None
            logging.info("%s joined room %s", player.name, room.name)
            await self._broadcast_room(room, info_message(f"{player.name} joined {room.name}."))
            await self._broadcast_room_state(room)

            async for raw_message in websocket:
                await self._handle_message(room, player, raw_message)
        except ValueError as error:
            await self._send(websocket, error_message(str(error)))
        except Exception:
            logging.exception("Unhandled websocket error")
            await self._send(websocket, error_message("Internal server error."))
        finally:
            if room is not None:
                removed_players = room.remove_connection(websocket)
                if removed_players:
                    for removed_player in removed_players:
                        await self._announce_player_left(room, removed_player)
                    if room.finished:
                        room.game = None
                    else:
                        await self._remove_players_from_game(room, removed_players)
                    await self._broadcast_room_state(room)
                if not room.connections:
                    self.rooms.pop(room.name, None)

    async def _handle_message(self, room: Room, player: Player, raw_message: str) -> None:
        try:
            message = json.loads(raw_message)
        except json.JSONDecodeError:
            await self._send(room.connections[player.name], error_message("Invalid JSON."))
            return

        action = message.get('action')
        if action == 'start':
            await self._start_game(room)
        elif action == 'set_rules':
            await self._set_rules(room, player, message)
        elif action == 'reset_rules':
            await self._reset_rules(room, player)
        elif action == 'add_computer':
            await self._add_computer(room, player, message)
        elif action == 'remove_computer':
            await self._remove_computer(room, player, message)
        elif action == 'play':
            await self._play_card(room, player, message)
        elif action == 'draw':
            await self._draw_card(room, player)
        elif action == 'pass':
            await self._pass_turn(room, player)
        elif action == 'chat':
            await self._chat(room, player, message)
        elif action == 'leave':
            await self._announce_player_left(room, player)
            await room.connections[player.name].close()
        else:
            await self._send(room.connections[player.name], error_message(f"Unknown action: {action}"))

    async def _set_rules(self, room: Room, player: Player, message: dict[str, Any]) -> None:
        raw_rules = message.get('rules')
        if raw_rules is None:
            await self._send(room.connections[player.name], error_message("Rules are required."))
            return
        try:
            room.set_rules(raw_rules)
        except ValueError as error:
            await self._send(room.connections[player.name], error_message(str(error)))
            return

        if room.finished:
            room.game = None

        logging.info("%s updated rules in room %s", player.name, room.name)
        await self._broadcast_room(room, info_message(f"{player.name} updated the room rules."))
        await self._broadcast_room_state(room)

    async def _reset_rules(self, room: Room, player: Player) -> None:
        try:
            room.reset_rules(self.default_rules)
        except ValueError as error:
            await self._send(room.connections[player.name], error_message(str(error)))
            return

        if room.finished:
            room.game = None

        logging.info("%s reset rules in room %s", player.name, room.name)
        await self._broadcast_room(room, info_message(f"{player.name} reset the room rules to server defaults."))
        await self._broadcast_room_state(room)

    async def _add_computer(self, room: Room, player: Player, message: dict[str, Any]) -> None:
        count = message.get('count', 1)
        name = message.get('name')
        raw_difficulty = message.get('difficulty', message.get('ai_difficulty'))
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            await self._send(room.connections[player.name], error_message("Computer count must be a positive integer."))
            return
        if name is not None and count != 1:
            await self._send(
                room.connections[player.name],
                error_message("Cannot specify a single name when adding multiple computers."),
            )
            return
        try:
            difficulty = parse_ai_difficulty(raw_difficulty)
        except ValueError as error:
            await self._send(room.connections[player.name], error_message(str(error)))
            return

        added_computers: list[Player] = []
        try:
            for _ in range(count):
                computer = room.add_computer(
                    str(name) if name is not None else None,
                    difficulty=difficulty,
                )
                added_computers.append(computer)
        except ValueError as error:
            for computer in added_computers:
                room.players.pop(computer.name, None)
            await self._send(room.connections[player.name], error_message(str(error)))
            return

        if room.finished:
            room.game = None

        for computer in added_computers:
            logging.info("%s (computer) joined room %s", computer.name, room.name)
            await self._broadcast_room(room, info_message(f"{computer.name} joined {room.name}."))
        await self._broadcast_room_state(room)

    async def _remove_computer(self, room: Room, player: Player, message: dict[str, Any]) -> None:
        name = message.get('name')
        try:
            computer = room.remove_computer(str(name) if name is not None else None)
        except ValueError as error:
            await self._send(room.connections[player.name], error_message(str(error)))
            return

        if room.finished:
            room.game = None

        logging.info("%s (computer) left room %s", computer.name, room.name)
        await self._broadcast_room(room, info_message(f"{computer.name} left {room.name}."))
        await self._broadcast_room_state(room)

    async def _start_game(self, room: Room) -> None:
        if room.started:
            await self._broadcast_room(room, error_message("Game has already started."))
            return
        if len(room.players) < 2:
            await self._broadcast_room(room, error_message("At least two players are required."))
            return

        room.game = Game(list(room.players.values()), room.rules.copy())
        await self._broadcast_room(room, info_message("Game started."))
        await self._broadcast_room_state(room)
        await self._run_computer_turns(room)

    async def _chat(self, room: Room, player: Player, message: dict[str, Any]) -> None:
        text = str(message.get('message') or '').strip()
        if not text:
            await self._send(room.connections[player.name], error_message("Chat message cannot be empty."))
            return
        await self._broadcast_room(room, {
            'type': 'chat',
            'player': player.name,
            'message': text,
        })

    async def _play_card(self, room: Room, player: Player, message: dict[str, Any]) -> None:
        game = await self._active_game(room, player)
        if game is None:
            return
        if game.turn != player:
            await self._send(room.connections[player.name], error_message("It is not your turn."))
            return

        try:
            card = card_from_dict(message['card'])
            selected_color = None
            if card.is_wild:
                color_name = message.get('color')
                if color_name is None:
                    await self._send(room.connections[player.name], error_message("Wild cards require a color."))
                    return
                selected_color = CardColor[color_name]
            event = game.play(card, player, chosen_color=selected_color)
            stacked_cards = (
                event.payload.pop('stacked_cards', None)
                if event.type == GameEventType.COLOR_CHANGED
                else None
            )
            await self._broadcast_room(room, {
                'type': 'play',
                'player': player.name,
                'card': card_to_dict(card),
            })
            if stacked_cards and game.get_winner() is None:
                await self._broadcast_room(room, {
                    'type': 'event',
                    'event': event_to_dict(GameEvent(
                        GameEventType.STACKING_ACTIVE,
                        {'stacked_cards': stacked_cards},
                    )),
                })
            await self._finish_turn(room, event)
            await self._run_computer_turns(room)
        except KeyError:
            await self._send(room.connections[player.name], error_message("Invalid card or color."))
        except (CardNotPlayableError, CardNotInPossessionError) as error:
            await self._send(room.connections[player.name], error_message(str(error)))

    async def _draw_card(self, room: Room, player: Player) -> None:
        game = await self._active_game(room, player)
        if game is None:
            return
        if game.turn != player:
            await self._send(room.connections[player.name], error_message("It is not your turn."))
            return
        try:
            drawn_cards = game.draw_card(player)
        except DrawNotAllowedError as error:
            await self._send(room.connections[player.name], error_message(str(error)))
            return
        count = len(drawn_cards)
        if count == 1:
            await self._broadcast_room(room, info_message(f"{player.name} drew a card."))
        else:
            await self._broadcast_room(room, info_message(f"{player.name} drew {count} cards."))
        await self._broadcast_room_state(room)
        await self._run_computer_turns(room)

    @staticmethod
    def _format_skip_accepted_message(game: Game, player: Player, skipped_count: int) -> str:
        if game.rules['skip_multiple_turns'] and skipped_count > 1:
            return f"{player.name} was skipped for {skipped_count} turns."
        if game.rules['skip_multiple_players'] and skipped_count > 1:
            return f"{skipped_count} turns were skipped starting with {player.name}."
        return f"{player.name} was skipped."

    async def _pass_turn(self, room: Room, player: Player) -> None:
        game = await self._active_game(room, player)
        if game is None:
            return
        if game.turn != player:
            await self._send(room.connections[player.name], error_message("It is not your turn."))
            return
        pending_skips = game.pending_skips
        try:
            game.pass_turn(player)
        except TurnPassNotAllowedError as error:
            await self._send(room.connections[player.name], error_message(str(error)))
            return
        if pending_skips > 0:
            await self._broadcast_room(
                room,
                info_message(self._format_skip_accepted_message(game, player, pending_skips)),
            )
        else:
            await self._broadcast_room(room, info_message(f"{player.name} passed."))
        await self._broadcast_room_state(room)
        await self._run_computer_turns(room)

    async def _run_computer_turns(self, room: Room) -> None:
        if room.computer_turn_in_progress:
            return
        room.computer_turn_in_progress = True
        try:
            while (
                room.game is not None
                and room.game.active
                and room.game.turn.is_computer
                and any(not p.is_computer for p in room.game.players)
            ):
                if self.computer_turn_delay > 0:
                    await asyncio.sleep(self.computer_turn_delay)
                if (
                    room.game is None
                    or not room.game.active
                    or not room.game.turn.is_computer
                    or not any(not p.is_computer for p in room.game.players)
                ):
                    break
                await self._execute_computer_turn(room, room.game.turn)
        finally:
            room.computer_turn_in_progress = False

    async def _execute_computer_turn(self, room: Room, computer: Player) -> None:
        game = room.game
        if game is None or not game.active or game.turn != computer:
            return

        decision: AIDecision | None = None
        if game.pending_skips > 0:
            decision = Turn(game).choose_decision()
            if decision is None:
                skipped_count = game.pending_skips
                game.pass_turn(computer)
                await self._broadcast_room(
                    room,
                    info_message(self._format_skip_accepted_message(game, computer, skipped_count)),
                )
                await self._broadcast_room_state(room)
                return
        elif game.pending_draw > 0:
            decision = Turn(game).choose_decision()
            if decision is None:
                drawn_cards = game.draw_card(computer)
                count = len(drawn_cards)
                if count == 1:
                    await self._broadcast_room(room, info_message(f"{computer.name} drew a card."))
                else:
                    await self._broadcast_room(room, info_message(f"{computer.name} drew {count} cards."))
                await self._broadcast_room_state(room)
                if game.turn != computer:
                    return

        if decision is None:
            decision = Turn(game).choose_decision()
            if decision is None:
                if game.rules['draw_until_playable']:
                    while not Turn(game).playable_cards:
                        game.draw_card(computer)
                        await self._broadcast_room(room, info_message(f"{computer.name} drew a card."))
                        await self._broadcast_room_state(room)
                    decision = Turn(game).choose_decision()
                else:
                    game.draw_card(computer)
                    await self._broadcast_room(room, info_message(f"{computer.name} drew a card."))
                    await self._broadcast_room_state(room)
                    if game.turn != computer or not Turn(game).playable_cards:
                        return
                    decision = Turn(game).choose_decision()

        if decision is None:
            return

        event = game.play(decision.card, computer, chosen_color=decision.chosen_color)
        stacked_cards = (
            event.payload.pop('stacked_cards', None)
            if event.type == GameEventType.COLOR_CHANGED
            else None
        )
        await self._broadcast_room(room, {
            'type': 'play',
            'player': computer.name,
            'card': card_to_dict(decision.card),
        })
        if stacked_cards and game.get_winner() is None:
            await self._broadcast_room(room, {
                'type': 'event',
                'event': event_to_dict(GameEvent(
                    GameEventType.STACKING_ACTIVE,
                    {'stacked_cards': stacked_cards},
                )),
            })
        await self._finish_turn(room, event)

    async def _finish_turn(self, room: Room, event: Any) -> None:
        if room.game is None:
            return
        winner = room.game.get_winner()
        if winner is not None:
            room.game.win(winner)
            await self._broadcast_room(room, info_message(f"{winner.name} won."))
        elif event.type != GameEventType.NO_EVENT:
            await self._broadcast_room(room, {'type': 'event', 'event': event_to_dict(event)})
        await self._broadcast_room_state(room)

    async def _active_game(self, room: Room, player: Player) -> Game | None:
        if room.game is None:
            await self._send(room.connections[player.name], error_message("Game has not started."))
            return None
        if not room.game.active:
            await self._send(room.connections[player.name], error_message("Game is over."))
            return None
        return room.game

    async def _broadcast_room_state(self, room: Room) -> None:
        if room.game is None or not room.game.players:
            await self._broadcast_room(
                room,
                lobby_view(
                    room.name,
                    list(room.players.values()),
                    room.rules.copy(),
                    server_version=self.version,
                ),
            )
            return
        for player_name, websocket in list(room.connections.items()):
            player = room.players.get(player_name)
            if player is None:
                continue
            await self._send(websocket, state_message(room.game, player, server_version=self.version))

    async def _remove_players_from_game(self, room: Room, players: list[Player]) -> None:
        if room.game is None:
            return

        for player in players:
            if player not in room.game.players:
                continue
            removed_index = room.game.players.index(player)
            was_current_turn = removed_index == room.game.turn_index
            room.game.players.remove(player)
            room.game.skipped_turns.pop(player, None)
            if room.game.players:
                if removed_index < room.game.turn_index:
                    room.game.turn_index -= 1
                room.game.turn_index %= len(room.game.players)
                if was_current_turn:
                    room.game.has_drawn_this_turn = False
                    room.game.pending_draw = 0
                    room.game.pending_draw_card_type = None
                    room.game.pending_skips = 0
                    room.game._consume_skipped_turns()
            else:
                room.game.turn_index = 0
                room.game.has_drawn_this_turn = False
                room.game.pending_draw = 0
                room.game.pending_draw_card_type = None
                room.game.pending_skips = 0

        if room.game.active and len(room.game.players) < 2:
            room.game.end()
            await self._broadcast_room(room, info_message("Game ended because fewer than two players remain."))
        elif room.game.active and not any(not p.is_computer for p in room.game.players):
            room.game.end()
            await self._broadcast_room(room, info_message("Game ended because no human players remain."))
        elif room.game.active and room.game.turn.is_computer:
            await self._run_computer_turns(room)

    async def _announce_player_left(self, room: Room, player: Player) -> None:
        if player.name in room.announced_departures:
            return
        room.announced_departures.add(player.name)
        logging.info("%s left room %s", player.name, room.name)
        await self._broadcast_room(room, info_message(f"{player.name} left {room.name}."))

    async def _broadcast_room(self, room: Room, message: dict[str, Any]) -> None:
        await asyncio.gather(
            *(self._send(websocket, message) for websocket in list(room.connections.values())),
            return_exceptions=True,
        )

    async def _send(self, websocket: Any, message: dict[str, Any]) -> None:
        await websocket.send(json.dumps(message))

    async def _receive_json(self, websocket: Any) -> dict[str, Any]:
        return json.loads(await websocket.recv())


async def serve(host: str = '127.0.0.1', port: int = 8765, rules: dict[str, Any] | None = None) -> None:
    try:
        import websockets
    except ImportError as error:
        raise RuntimeError("Install the 'websockets' package to run the stackslib server.") from error

    server = UnoServer(rules)
    async with websockets.serve(server.handler, host, port):
        logging.info("stackslib %s server listening on ws://%s:%s", server.version, host, port)
        await asyncio.Future()


def main() -> None:
    argparser = argparse.ArgumentParser()
    argparser.add_argument('--host', default='127.0.0.1')
    argparser.add_argument('--port', type=int, default=8765)
    argparser.add_argument(
        '--rules',
        default=None,
        help='Default game rules for new rooms as a JSON string or path to a JSON file.',
    )
    arguments = argparser.parse_args()
    try:
        rules = load_rules(arguments.rules)
    except InvalidRulesError as error:
        raise SystemExit(str(error)) from error

    logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')
    try:
        asyncio.run(serve(
            arguments.host,
            arguments.port,
            rules,
        ))
    except KeyboardInterrupt:
        logging.info("stackslib server stopped.")


if __name__ == '__main__':
    main()
