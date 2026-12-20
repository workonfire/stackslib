from collections import Counter
import random
from typing import Any
import unittest

from stackslib.enums import CardColor, CardType, UNO_CARD_POOL, UNO_CARD_TYPE_COUNTS
from stackslib.exceptions import CardNotPlayableError, InvalidCardException
from stackslib.game import Card, Deck, Player, Table


class CardDeckTableTest(unittest.TestCase):
    def test_card(self):
        card: Card = Card(CardType.CARD_PLUS_2, CardColor.YELLOW)
        second_card: Card = Card(CardType.CARD_5, CardColor.RED)
        self.assertEqual(card.playable(second_card), False)

        card = Card(CardType.CARD_PLUS_4, None)
        second_card = Card(CardType.CARD_PLUS_4, None)
        self.assertEqual(card.playable(second_card), True)

        card = Card(CardType.CARD_PLUS_4, None)
        second_card = Card(CardType.CARD_4, CardColor.BLUE)
        self.assertEqual(card.playable(second_card), True)

        card = Card(CardType.CARD_6, CardColor.GREEN)
        second_card = Card(CardType.CARD_WILDCARD, None)
        self.assertEqual(second_card.playable(card), True)

        card = Card(None, CardColor.GREEN)
        second_card = Card(CardType.CARD_WILDCARD, None)
        self.assertEqual(second_card.playable(card), True)

        card = Card(CardType.CARD_WILDCARD, None)
        second_card = Card(CardType.CARD_7, CardColor.GREEN)
        self.assertEqual(second_card.playable(card), False)

        card = Card(None, CardColor.GREEN)
        second_card = Card(CardType.CARD_7, CardColor.YELLOW)
        self.assertEqual(second_card.playable(card), False)

        colored_plus_4 = Card(CardType.CARD_PLUS_4, CardColor.RED)
        self.assertTrue(Card(CardType.CARD_7, CardColor.RED).playable(colored_plus_4))
        self.assertFalse(Card(CardType.CARD_7, CardColor.BLUE).playable(colored_plus_4))
        self.assertTrue(Card(CardType.CARD_WILDCARD, None).playable(colored_plus_4))
        self.assertTrue(Card(CardType.CARD_PLUS_4, None).playable(colored_plus_4))

        colored_wild = Card(CardType.CARD_WILDCARD, CardColor.GREEN)
        self.assertTrue(Card(CardType.CARD_2, CardColor.GREEN).playable(colored_wild))
        self.assertFalse(Card(CardType.CARD_2, CardColor.YELLOW).playable(colored_wild))

    def test_card_creation(self):
        self.assertEqual(Card(CardType.CARD_6, CardColor.RED).__repr__(), "6 RED")
        self.assertEqual(Card(CardType.CARD_WILDCARD, None).__repr__(), "WILDCARD")
        self.assertEqual(Card(CardType.CARD_WILDCARD, CardColor.BLUE).__repr__(), "WILDCARD BLUE")
        self.assertEqual(Card(CardType.CARD_PLUS_4, None).__repr__(), "+4")
        self.assertEqual(Card(CardType.CARD_PLUS_4, CardColor.GREEN).__repr__(), "+4 GREEN")
        self.assertEqual(Card(None, CardColor.GREEN).__repr__(), "* GREEN")
        with self.assertRaises(InvalidCardException):
            self.assertEqual(Card(None, None).__repr__(), "* GREEN")
            self.assertEqual(Card('test', 'test').__repr__(), "* GREEN")

    def test_card_from_str(self):
        self.assertEqual(Card.from_str('6 BLUE'), Card(CardType.CARD_6, CardColor.BLUE))
        self.assertEqual(Card.from_str('69 GREEN'), None)
        self.assertEqual(Card.from_str('hello'), None)
        self.assertEqual(Card.from_str('3 HELLOW'), None)
        self.assertEqual(Card.from_str('WILDCARD'), Card(CardType.CARD_WILDCARD, None))
        self.assertEqual(Card.from_str('+4'), Card(CardType.CARD_PLUS_4, None))
        self.assertEqual(Card.from_str('+4 RED'), Card(CardType.CARD_PLUS_4, CardColor.RED))
        self.assertEqual(Card.from_str('WILDCARD BLUE'), Card(CardType.CARD_WILDCARD, CardColor.BLUE))

    def test_wildcard(self):
        colored_wild = Card(CardType.CARD_WILDCARD, CardColor.GREEN)
        self.assertEqual(colored_wild.color, CardColor.GREEN)
        self.assertEqual(colored_wild.card_type, CardType.CARD_WILDCARD)
        self.assertTrue(colored_wild.is_wild)

        colored_plus_4 = Card(CardType.CARD_PLUS_4, CardColor.RED)
        self.assertEqual(colored_plus_4.color, CardColor.RED)
        self.assertEqual(colored_plus_4.card_type, CardType.CARD_PLUS_4)
        self.assertTrue(colored_plus_4.is_wild)

        wildcard: Card = Card(CardType.CARD_WILDCARD, None)
        self.assertEqual(wildcard.is_wild, True)
        self.assertIsNone(wildcard.color)
        second_wildcard: Card = Card(CardType.CARD_PLUS_4, None)
        self.assertEqual(second_wildcard.is_wild, True)
        self.assertIsNone(second_wildcard.color)
        not_wildcard: Card = Card(CardType.CARD_4, CardColor.RED)
        self.assertEqual(not_wildcard.is_wild, False)

        self.assertEqual(Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_WILDCARD, None))
        self.assertNotEqual(Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_WILDCARD, CardColor.RED))
        self.assertEqual(
            Card(CardType.CARD_6, None).is_wild,
            Card(CardType.CARD_WILDCARD, None) in (CardType.CARD_WILDCARD, CardType.CARD_PLUS_4),
        )

    def test_deck(self):
        deck: Deck = Deck()
        deck.draw(10)
        drawn = deck.draw(300)
        self.assertEqual(len(drawn), 300)
        for card in drawn:
            if card.is_wild:
                self.assertIsNone(card.color)
            else:
                self.assertIsInstance(card.color, CardColor)

    def test_uno_card_pool_composition(self):
        self.assertEqual(set(UNO_CARD_TYPE_COUNTS.keys()), set(CardType))
        self.assertEqual(sum(UNO_CARD_TYPE_COUNTS.values()), 108)
        self.assertEqual(len(UNO_CARD_POOL), 108)

        counts = Counter(UNO_CARD_POOL)
        self.assertEqual(counts[(CardType.CARD_WILDCARD, None)], 4)
        self.assertEqual(counts[(CardType.CARD_PLUS_4, None)], 4)

        for color in CardColor:
            self.assertEqual(counts[(CardType.CARD_0, color)], 1)
            for card_type in (
                CardType.CARD_1,
                CardType.CARD_2,
                CardType.CARD_3,
                CardType.CARD_4,
                CardType.CARD_5,
                CardType.CARD_6,
                CardType.CARD_7,
                CardType.CARD_8,
                CardType.CARD_9,
                CardType.CARD_PLUS_2,
                CardType.CARD_SKIP,
                CardType.CARD_REVERSE,
            ):
                self.assertEqual(counts[(card_type, color)], 2)

    def test_deck_official_uno_probabilities(self):
        deck = Deck()
        sample_size = 54000
        rng_state = random.getstate()
        try:
            random.seed(12345)
            drawn = deck.draw(sample_size)
        finally:
            random.setstate(rng_state)

        self.assertEqual(len(drawn), sample_size)
        type_counts = Counter(card.card_type for card in drawn)
        card_counts = Counter((card.card_type, card.color) for card in drawn)

        for card_type, expected_deck_count in UNO_CARD_TYPE_COUNTS.items():
            expected_prob = expected_deck_count / 108
            observed_prob = type_counts[card_type] / sample_size
            self.assertAlmostEqual(
                observed_prob,
                expected_prob,
                delta=0.004,
                msg=f"Unexpected probability for {card_type}: {observed_prob:.5f} vs {expected_prob:.5f}",
            )

        # Verify specific card+color probabilities (1/108 for 0, 2/108 for 1-9/action, 4/108 for wild/+4)
        expected_card_counts = Counter(UNO_CARD_POOL)
        for card_key, expected_deck_count in expected_card_counts.items():
            expected_prob = expected_deck_count / 108
            observed_prob = card_counts[card_key] / sample_size
            self.assertAlmostEqual(
                observed_prob,
                expected_prob,
                delta=0.0025,
                msg=f"Unexpected probability for {card_key}: {observed_prob:.5f} vs {expected_prob:.5f}",
            )

    def test_player(self):
        player: Player = Player("Computer")
        self.assertEqual(player.name, 'Computer')
        self.assertEqual(player.hand, [])
        self.assertEqual(player.is_computer, True)

    def test_player_deal(self):
        player: Player = Player("Test")
        player.hand = [Card(CardType.CARD_5, CardColor.GREEN), Card(CardType.CARD_6, CardColor.YELLOW)]
        new_cards: list[Card] = Deck().draw(5)
        for card in new_cards:
            player.hand.append(card)
        self.assertEqual(len(player.hand), 7)

    def test_table(self):
        players: list[Player] = [Player("Human"), Player("Computer")]
        rules: dict[str, Any] = {'card_stacking': False, 'starting_cards': 10}
        table: Table = Table(players, rules)

        try:
            card: Card = random.choice(table.turn.hand)
            table.play(card, table.turn)
            self.assertEqual(len(table.stack), 2)
        except CardNotPlayableError:
            self.assertEqual(len(table.stack), 1)

        self.assertEqual(type(table.turn), Player)

    def test_queue_order_starting_with_human(self):
        table: Table = Table(
            [Player("Human1"), Player("Computer1"), Player("Human2"), Player("Human3"), Player("Computer2")],
            {'card_stacking': True, 'starting_cards': 10},
        )
        for _ in range(10):
            table.set_next_turn()

        table.reverse_queue()
        table.set_next_turn()
        table.set_next_turn()

        self.assertEqual(table.turn.name, "Human3")

    def test_queue_order_starting_with_computer(self):
        table: Table = Table(
            [Player("Computer1"), Player("Computer2"), Player("Human1"), Player("Human2"), Player("Human3")],
            {'card_stacking': True, 'starting_cards': 10},
        )
        for _ in range(10):
            table.set_next_turn()

        table.reverse_queue()
        table.set_next_turn()
        table.set_next_turn()

        self.assertEqual(table.turn.name, "Human2")


if __name__ == '__main__':
    unittest.main()
