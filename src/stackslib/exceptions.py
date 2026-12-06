class InvalidCardException(Exception):
    ...


class CardNotInPossessionError(Exception):
    ...


class CardNotPlayableError(Exception):
    ...


class WinnerAlreadySetException(Exception):
    ...


class InvalidRulesError(ValueError):
    ...


class DrawNotAllowedError(Exception):
    ...


class TurnPassNotAllowedError(Exception):
    ...
