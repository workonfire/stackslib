import json
from pathlib import Path
from typing import Any

from stackslib.exceptions import InvalidRulesError


DEFAULT_RULES: dict[str, Any] = {
    'starting_cards': 7,
    'card_stacking': False,
    'draw_card_stacking': False,
    'draw_card_queuing': False,
    'draw_until_playable': False,
    'allow_pass': False,
    'keep_turn_after_draw_penalty': False,
    'skip_card_queuing': False,
    'skip_multiple_turns': False,
    'skip_multiple_players': False,
}

RULE_TYPES: dict[str, type] = {
    'starting_cards': int,
    'card_stacking': bool,
    'draw_card_stacking': bool,
    'draw_card_queuing': bool,
    'draw_until_playable': bool,
    'allow_pass': bool,
    'keep_turn_after_draw_penalty': bool,
    'skip_card_queuing': bool,
    'skip_multiple_turns': bool,
    'skip_multiple_players': bool,
}


def normalize_rules(
    rules: dict[str, Any] | None = None,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Validates and merges custom rules on top of base rules (defaults to DEFAULT_RULES).
    """
    normalized = DEFAULT_RULES.copy() if base is None else normalize_rules(base)
    if rules is None:
        return normalized
    if not isinstance(rules, dict):
        raise InvalidRulesError("Rules must be a dictionary.")

    for key, value in rules.items():
        if key not in RULE_TYPES:
            raise InvalidRulesError(f"Unknown rule: '{key}'.")
        expected_type = RULE_TYPES[key]
        if expected_type is bool:
            if not isinstance(value, bool):
                raise InvalidRulesError(f"Rule '{key}' must be a boolean.")
        elif expected_type is int:
            if not isinstance(value, int) or isinstance(value, bool):
                raise InvalidRulesError(f"Rule '{key}' must be an integer.")
        normalized[key] = value

    if normalized['starting_cards'] < 2:
        raise InvalidRulesError("Starting cards can't be lower than 2.")

    if normalized['skip_multiple_turns'] and normalized['skip_multiple_players']:
        raise InvalidRulesError(
            "Rules 'skip_multiple_turns' and 'skip_multiple_players' cannot both be enabled."
        )

    return normalized


def parse_rules_input(
    raw_rules: dict[str, Any] | str,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Parses and validates rules provided as a dict or JSON object string (without filesystem access).
    """
    if isinstance(raw_rules, dict):
        return normalize_rules(raw_rules, base=base)
    if isinstance(raw_rules, str):
        raw = raw_rules.strip()
        if not raw:
            raise InvalidRulesError("Rules input cannot be empty.")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as error:
            raise InvalidRulesError(f"Invalid rules JSON: {error}") from error
        if not isinstance(data, dict):
            raise InvalidRulesError("Rules JSON must be an object.")
        return normalize_rules(data, base=base)
    raise InvalidRulesError("Rules must be a dictionary or JSON object string.")


def _load_rules_from_file(path: Path, base: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        content = path.read_text(encoding='utf-8')
    except OSError as error:
        raise InvalidRulesError(f"Could not read rules file '{path}': {error}") from error
    try:
        data = json.loads(content)
    except json.JSONDecodeError as error:
        raise InvalidRulesError(f"Invalid JSON in rules file '{path}': {error}") from error
    if not isinstance(data, dict):
        raise InvalidRulesError("Rules JSON must be an object.")
    return normalize_rules(data, base=base)


def load_rules(
    source: str | Path | None,
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Loads and validates rules from a JSON string or a path to a JSON file.
    """
    if source is None:
        return normalize_rules(None, base=base)
    if isinstance(source, Path):
        return _load_rules_from_file(source, base=base)
    if not isinstance(source, str):
        raise InvalidRulesError("Rules source must be a JSON string or file path.")

    raw = source.strip()
    if not raw:
        raise InvalidRulesError("Rules input cannot be empty.")

    path = Path(source)
    is_file = False
    try:
        is_file = path.is_file()
    except OSError:
        is_file = False

    if is_file:
        return _load_rules_from_file(path, base=base)

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        if raw.startswith('{') or raw.startswith('['):
            raise InvalidRulesError(f"Invalid rules JSON: {error}") from error
        raise InvalidRulesError(f"Rules file not found or invalid JSON: {source}") from error

    if not isinstance(data, dict):
        raise InvalidRulesError("Rules JSON must be an object.")
    return normalize_rules(data, base=base)
