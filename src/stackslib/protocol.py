from typing import Any

from stackslib import __version__
from stackslib.enums import CardColor, CardType, GameEventType
from stackslib.game import Card, Game, GameEvent, Player


def card_to_dict(card: Card) -> dict[str, str | None]:
    return {
        'type': card.card_type.name if card.card_type is not None else None,
        'color': card.color.name if card.color is not None else None,
    }


def card_from_dict(data: dict[str, str | None]) -> Card:
    card_type = CardType[data['type']] if data.get('type') is not None else None
    color = CardColor[data['color']] if data.get('color') is not None else None
    return Card(card_type, color)


def event_to_dict(event: GameEvent) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key, value in event.payload.items():
        if isinstance(value, CardColor):
            payload[key] = value.name
        elif isinstance(value, Player):
            payload[key] = value.name
        elif isinstance(value, list) and all(isinstance(item, Card) for item in value):
            payload[key] = [card_to_dict(item) for item in value]
        else:
            payload[key] = value
    return {'type': event.type.name, 'payload': payload}


def player_public_view(player: Player) -> dict[str, Any]:
    return {
        'name': player.name,
        'cards': len(player.hand),
        'is_computer': player.is_computer,
        'ai_difficulty': player.ai_difficulty.name.lower() if player.is_computer else None,
    }


def game_view_for_player(game: Game, player: Player) -> dict[str, Any]:
    winner = game.get_winner()
    return {
        'active': game.active,
        'winner': winner.name if winner is not None else None,
        'you': {
            'name': player.name,
            'hand': [card_to_dict(card) for card in player.hand],
        },
        'players': [player_public_view(table_player) for table_player in game.players],
        'turn': game.turn.name,
        'your_turn': game.turn == player,
        'top_card': card_to_dict(game.last_played_card),
        'direction': game.direction,
        'pending_draw': game.pending_draw,
        'pending_draw_card_type': (
            game.pending_draw_card_type.name
            if game.pending_draw_card_type is not None
            else None
        ),
        'pending_skips': game.pending_skips,
        'skipped_turns': {
            table_player.name: turns
            for table_player, turns in game.skipped_turns.items()
            if turns > 0
        },
        'has_drawn_this_turn': game.has_drawn_this_turn,
        'rules': game.rules,
    }


def lobby_view(
    room_name: str,
    players: list[Player],
    rules: dict[str, Any] | None = None,
    server_version: str = __version__,
) -> dict[str, Any]:
    return {
        'type': 'lobby',
        'room': room_name,
        'players': [player_public_view(player) for player in players],
        'rules': rules or {},
        'server_version': server_version,
    }


def state_message(
    game: Game,
    player: Player,
    server_version: str = __version__,
) -> dict[str, Any]:
    return {
        'type': 'state',
        'state': game_view_for_player(game, player),
        'server_version': server_version,
    }


def error_message(message: str) -> dict[str, str]:
    return {'type': 'error', 'message': message}


def info_message(message: str) -> dict[str, str]:
    return {'type': 'info', 'message': message}
