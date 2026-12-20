import unittest

from stackslib import __version__
from stackslib.enums import CardColor, CardType
from stackslib.game import Card, Game, Player
from stackslib.protocol import (
    card_from_dict,
    card_to_dict,
    game_view_for_player,
    lobby_view,
    state_message,
)
from stackslib.rules import normalize_rules


class ProtocolTest(unittest.TestCase):
    def test_card_round_trip(self):
        for card, expected_dict in [
            (Card(CardType.CARD_7, CardColor.RED), {'type': 'CARD_7', 'color': 'RED'}),
            (Card(CardType.CARD_WILDCARD, None), {'type': 'CARD_WILDCARD', 'color': None}),
            (Card(CardType.CARD_PLUS_4, None), {'type': 'CARD_PLUS_4', 'color': None}),
            (Card(CardType.CARD_WILDCARD, CardColor.YELLOW), {'type': 'CARD_WILDCARD', 'color': 'YELLOW'}),
            (Card(CardType.CARD_PLUS_4, CardColor.RED), {'type': 'CARD_PLUS_4', 'color': 'RED'}),
        ]:
            serialized = card_to_dict(card)
            self.assertEqual(serialized, expected_dict)
            deserialized = card_from_dict(serialized)
            self.assertEqual(deserialized, card)
            self.assertEqual(deserialized.card_type, card.card_type)
            self.assertEqual(deserialized.color, card.color)

    def test_game_view_hides_other_hands(self):
        alice = Player("alice")
        bob = Player("bob")
        game = Game([alice, bob], {'starting_cards': 3, 'card_stacking': False})

        view = game_view_for_player(game, alice)

        self.assertEqual(len(view['you']['hand']), 3)
        self.assertEqual(view['players'][0]['cards'], 3)
        self.assertEqual(view['players'][1]['cards'], 3)
        self.assertNotIn('hand', view['players'][1])
        self.assertEqual(view['pending_draw'], 0)
        self.assertIsNone(view['pending_draw_card_type'])
        self.assertEqual(view['pending_skips'], 0)
        self.assertEqual(view['skipped_turns'], {})
        self.assertFalse(view['has_drawn_this_turn'])
        self.assertNotIn('cheats', view['rules'])

    def test_lobby_view_includes_server_rules(self):
        rules = normalize_rules({'starting_cards': 5, 'card_stacking': False})

        view = lobby_view("test", [Player("alice")], rules)

        self.assertEqual(view['rules'], rules)
        self.assertEqual(view['server_version'], __version__)

    def test_state_message_includes_server_version(self):
        alice = Player("alice")
        bob = Player("bob")
        game = Game([alice, bob], {'starting_cards': 3, 'card_stacking': False})

        state_msg = state_message(game, alice)
        self.assertEqual(state_msg['server_version'], __version__)


if __name__ == '__main__':
    unittest.main()
