import asyncio
from collections import Counter
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

from stackslib import __version__
from stackslib.game import *
from stackslib.protocol import (
    card_from_dict,
    card_to_dict,
    game_view_for_player,
    lobby_view,
    state_message,
)
from stackslib.rules import DEFAULT_RULES, load_rules, normalize_rules
from stackslib.server import Room, UnoServer, main


class ServerRecordingWebSocket:
    def __init__(self, incoming_messages: list[str] | None = None):
        self.messages = []
        self.closed = False
        self._incoming = list(incoming_messages or [])

    async def send(self, message):
        self.messages.append(json.loads(message))

    async def recv(self):
        if not self._incoming:
            raise EOFError("No more messages")
        return self._incoming.pop(0)

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._incoming:
            raise StopAsyncIteration
        return self._incoming.pop(0)

    async def close(self):
        self.closed = True


class ScriptedDeck(Deck):
    def __init__(self, cards: list[Card]):
        self._cards = list(cards)

    def draw(self, number: int = 1) -> list[Card]:
        drawn = []
        for _ in range(number):
            if self._cards:
                drawn.append(self._cards.pop(0))
            else:
                drawn.append(self.stack)
        return drawn


class RulesTest(unittest.TestCase):
    def test_default_rules_do_not_contain_cheats(self):
        self.assertNotIn('cheats', DEFAULT_RULES)
        self.assertEqual(
            set(DEFAULT_RULES.keys()),
            {
                'starting_cards',
                'card_stacking',
                'draw_card_stacking',
                'draw_card_queuing',
                'draw_until_playable',
                'allow_pass',
                'keep_turn_after_draw_penalty',
                'skip_card_queuing',
                'skip_multiple_turns',
                'skip_multiple_players',
            },
        )
        self.assertFalse(DEFAULT_RULES['keep_turn_after_draw_penalty'])
        self.assertFalse(DEFAULT_RULES['skip_card_queuing'])
        self.assertFalse(DEFAULT_RULES['skip_multiple_turns'])
        self.assertFalse(DEFAULT_RULES['skip_multiple_players'])

    def test_normalize_rules_merges_with_defaults(self):
        rules = normalize_rules({'starting_cards': 5, 'allow_pass': False})
        self.assertEqual(rules['starting_cards'], 5)
        self.assertFalse(rules['allow_pass'])
        self.assertEqual(rules['card_stacking'], DEFAULT_RULES['card_stacking'])
        self.assertEqual(rules['draw_card_stacking'], DEFAULT_RULES['draw_card_stacking'])
        self.assertEqual(rules['draw_card_queuing'], DEFAULT_RULES['draw_card_queuing'])
        self.assertEqual(rules['draw_until_playable'], DEFAULT_RULES['draw_until_playable'])
        self.assertEqual(
            rules['keep_turn_after_draw_penalty'],
            DEFAULT_RULES['keep_turn_after_draw_penalty'],
        )
        self.assertEqual(rules['skip_card_queuing'], DEFAULT_RULES['skip_card_queuing'])
        self.assertEqual(rules['skip_multiple_turns'], DEFAULT_RULES['skip_multiple_turns'])
        self.assertEqual(rules['skip_multiple_players'], DEFAULT_RULES['skip_multiple_players'])

    def test_normalize_rules_rejects_cheats_and_unknown_rules(self):
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'cheats': True})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'unknown_rule': True})

    def test_normalize_rules_validates_types_and_bounds(self):
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'starting_cards': 1})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'starting_cards': True})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'card_stacking': 'yes'})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'allow_pass': 1})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'keep_turn_after_draw_penalty': 'true'})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'skip_card_queuing': 'yes'})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'skip_multiple_turns': 1})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'skip_multiple_players': 1})
        with self.assertRaises(InvalidRulesError):
            normalize_rules({'skip_multiple_turns': True, 'skip_multiple_players': True})

    def test_load_rules_from_json_string(self):
        rules = load_rules(json.dumps({
            'starting_cards': 4,
            'card_stacking': False,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
            'draw_until_playable': False,
            'allow_pass': False,
            'keep_turn_after_draw_penalty': True,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
            'skip_multiple_players': False,
        }))
        self.assertEqual(rules, {
            'starting_cards': 4,
            'card_stacking': False,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
            'draw_until_playable': False,
            'allow_pass': False,
            'keep_turn_after_draw_penalty': True,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
            'skip_multiple_players': False,
        })

    def test_load_rules_from_json_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / 'rules.json'
            path.write_text(json.dumps({'starting_cards': 6, 'draw_card_queuing': True}), encoding='utf-8')
            rules = load_rules(str(path))
            self.assertEqual(rules['starting_cards'], 6)
            self.assertTrue(rules['draw_card_queuing'])
            self.assertEqual(rules['allow_pass'], DEFAULT_RULES['allow_pass'])

    def test_load_rules_rejects_invalid_sources(self):
        with self.assertRaises(InvalidRulesError):
            load_rules('{invalid json')
        with self.assertRaises(InvalidRulesError):
            load_rules('[]')
        with self.assertRaises(InvalidRulesError):
            load_rules('/nonexistent/path/to/rules.json')
        with self.assertRaises(InvalidRulesError):
            load_rules('   ')


class GameEngineTest(unittest.TestCase):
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
            Card(CardType.CARD_WILDCARD, None) in (CardType.CARD_WILDCARD, CardType.CARD_PLUS_4)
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
            {'card_stacking': True, 'starting_cards': 10}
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
            {'card_stacking': True, 'starting_cards': 10}
        )
        for _ in range(10):
            table.set_next_turn()

        table.reverse_queue()
        table.set_next_turn()
        table.set_next_turn()

        self.assertEqual(table.turn.name, "Human2")

    def test_regular_card_stacking_enabled_and_disabled(self):
        alice = Player("alice")
        bob = Player("bob")

        table_enabled = Table([alice, bob], {'starting_cards': 2, 'card_stacking': True})
        table_enabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_5, CardColor.BLUE),
            Card(CardType.CARD_5, CardColor.GREEN),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ]
        event = table_enabled.play(Card(CardType.CARD_5, CardColor.BLUE), alice)
        self.assertEqual(event.type, GameEventType.STACKING_ACTIVE)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_5, CardColor.GREEN)])
        self.assertEqual(alice.hand, [Card(CardType.CARD_9, CardColor.YELLOW)])

        table_disabled = Table([alice, bob], {'starting_cards': 2, 'card_stacking': False})
        table_disabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_5, CardColor.BLUE),
            Card(CardType.CARD_5, CardColor.GREEN),
        ]
        event = table_disabled.play(Card(CardType.CARD_5, CardColor.BLUE), alice)
        self.assertEqual(event.type, GameEventType.NO_EVENT)
        self.assertEqual(alice.hand, [Card(CardType.CARD_5, CardColor.GREEN)])

    def test_wildcard_stacking_enabled_and_disabled(self):
        alice = Player("alice")
        bob = Player("bob")

        table_enabled = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': False,
        })
        table_enabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        event = table_enabled.play(Card(CardType.CARD_WILDCARD, None), alice)
        self.assertEqual(event.type, GameEventType.AWAIT_COLOR_INPUT)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_WILDCARD, None)])
        self.assertEqual(
            alice.hand,
            [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_9, CardColor.GREEN)],
        )
        self.assertEqual(table_enabled.history[-1].stacked_count, 1)

        table_enabled.turn_index = 0
        alice.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        event = table_enabled.play(
            Card(CardType.CARD_WILDCARD, None),
            alice,
            chosen_color=CardColor.BLUE,
        )
        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertEqual(event.payload['new_color'], CardColor.BLUE)
        self.assertEqual(
            event.payload['stacked_cards'],
            [Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_WILDCARD, None)],
        )
        self.assertEqual(table_enabled.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.BLUE))
        self.assertEqual(alice.hand, [Card(CardType.CARD_1, CardColor.BLUE)])
        self.assertEqual(table_enabled.history[-1].stacked_count, 2)

        bot = Player("Computer")
        table_bot = Table([bot, bob], {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': False,
        })
        table_bot.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        event = table_bot.play(Card(CardType.CARD_WILDCARD, None), bot)
        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertEqual(event.payload['new_color'], CardColor.GREEN)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_WILDCARD, None)])
        self.assertEqual(table_bot.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.GREEN))
        self.assertEqual(bot.hand, [Card(CardType.CARD_9, CardColor.GREEN)])

        table_disabled = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': True,
        })
        table_disabled.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_WILDCARD, None),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ]
        event = table_disabled.play(
            Card(CardType.CARD_WILDCARD, None),
            alice,
            chosen_color=CardColor.YELLOW,
        )
        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertNotIn('stacked_cards', event.payload)
        self.assertEqual(
            alice.hand,
            [Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_9, CardColor.YELLOW)],
        )

    def test_draw_card_stacking_disabled_does_not_stack_plus_2_or_plus_4(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': False,
            'draw_card_queuing': False,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)

        self.assertEqual(event.type, GameEventType.NO_EVENT)
        self.assertEqual(len(alice.hand), 2)
        self.assertIn(Card(CardType.CARD_PLUS_2, CardColor.BLUE), alice.hand)
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 2)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 3)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

        alice.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_4, None), alice)

        self.assertEqual(event.type, GameEventType.AWAIT_COLOR_INPUT)
        self.assertNotIn('stacked_cards', event.payload)
        self.assertEqual(len(alice.hand), 2)
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 4)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 5)
        self.assertEqual(table.pending_draw, 0)

    def test_draw_card_stacking_enabled_stacks_plus_2_and_plus_4(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': True,
            'draw_card_queuing': False,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)

        self.assertEqual(event.type, GameEventType.STACKING_ACTIVE)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_PLUS_2, CardColor.BLUE)])
        self.assertEqual(alice.hand, [Card(CardType.CARD_9, CardColor.GREEN)])
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 4)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 5)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

        alice.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_PLUS_4, None), alice)

        self.assertEqual(event.type, GameEventType.AWAIT_COLOR_INPUT)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_PLUS_4, None)])
        self.assertEqual(alice.hand, [Card(CardType.CARD_9, CardColor.GREEN)])
        self.assertEqual(table.turn, bob)
        self.assertEqual(table.pending_draw, 8)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(bob.hand), 1)
        table.draw_card(bob)
        self.assertEqual(len(bob.hand), 9)
        self.assertEqual(table.pending_draw, 0)

    def test_computer_stacks_plus_4_and_sets_color_with_queuing(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_1, CardColor.GREEN)]

        event = table.play(Card(CardType.CARD_PLUS_4, None), bot)

        self.assertEqual(event.type, GameEventType.COLOR_CHANGED)
        self.assertEqual(event.payload['new_color'], CardColor.GREEN)
        self.assertEqual(event.payload['stacked_cards'], [Card(CardType.CARD_PLUS_4, None)])
        self.assertEqual(table.last_played_card, Card(CardType.CARD_PLUS_4, CardColor.GREEN))
        self.assertEqual(table.pending_draw, 8)
        self.assertEqual(table.pending_draw_card_type, CardType.CARD_PLUS_4)
        self.assertEqual(table.turn, bob)

    def test_draw_card_queuing_plus_2_chain_across_five_players(self):
        players = [Player(f"p{i}") for i in range(1, 6)]
        table = Table(players, {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        players[0].hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        players[1].hand = [Card(CardType.CARD_PLUS_2, CardColor.GREEN), Card(CardType.CARD_2, CardColor.BLUE)]
        players[2].hand = [Card(CardType.CARD_PLUS_2, CardColor.YELLOW), Card(CardType.CARD_3, CardColor.BLUE)]
        players[3].hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.YELLOW),
        ]
        players[4].hand = [Card(CardType.CARD_8, CardColor.YELLOW)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), players[0])
        self.assertEqual(table.pending_draw, 2)
        self.assertEqual(table.pending_draw_card_type, CardType.CARD_PLUS_2)
        self.assertEqual(table.turn, players[1])
        self.assertEqual(len(players[1].hand), 2)

        table.play(Card(CardType.CARD_PLUS_2, CardColor.GREEN), players[1])
        self.assertEqual(table.pending_draw, 4)
        self.assertEqual(table.turn, players[2])

        table.play(Card(CardType.CARD_PLUS_2, CardColor.YELLOW), players[2])
        self.assertEqual(table.pending_draw, 6)
        self.assertEqual(table.turn, players[3])

        # Player 4 cannot counter +2 with +4 or normal card, nor pass
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_PLUS_4, None), players[3])
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_9, CardColor.YELLOW), players[3])
        with self.assertRaises(TurnPassNotAllowedError):
            table.pass_turn(players[3])

        # Player 4 draws the accumulated 6 cards and turn advances to player 5
        drawn = table.draw_card(players[3])
        self.assertEqual(len(drawn), 6)
        self.assertEqual(len(players[3].hand), 8)
        self.assertEqual(table.pending_draw, 0)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(table.turn, players[4])

    def test_draw_card_queuing_plus_4_chain_and_type_restriction(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table = Table([p1, p2, p3], {
            'starting_cards': 2,
            'draw_card_stacking': False,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.BLUE)]
        p2.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_2, CardColor.BLUE)]
        p3.hand = [Card(CardType.CARD_PLUS_2, CardColor.GREEN), Card(CardType.CARD_3, CardColor.GREEN)]

        table.play(Card(CardType.CARD_PLUS_4, None), p1)
        table.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.GREEN)
        self.assertEqual(table.pending_draw, 4)
        self.assertEqual(table.pending_draw_card_type, CardType.CARD_PLUS_4)
        self.assertEqual(table.turn, p2)

        table.play(Card(CardType.CARD_PLUS_4, None), p2)
        table.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.GREEN)
        self.assertEqual(table.pending_draw, 8)
        self.assertEqual(table.turn, p3)

        # +2 cannot be played on queued +4 even if color matches
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_PLUS_2, CardColor.GREEN), p3)

        drawn = table.draw_card(p3)
        self.assertEqual(len(drawn), 8)
        self.assertEqual(len(p3.hand), 10)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, p1)

    def test_draw_card_stacking_combined_with_queuing(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table = Table([p1, p2, p3], {
            'starting_cards': 2,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.GREEN),
        ]
        p2.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.YELLOW),
            Card(CardType.CARD_PLUS_2, CardColor.GREEN),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        p3.hand = [Card(CardType.CARD_3, CardColor.RED)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table.pending_draw, 4)
        table.play(Card(CardType.CARD_PLUS_2, CardColor.YELLOW), p2)
        self.assertEqual(table.pending_draw, 8)

        drawn = table.draw_card(p3)
        self.assertEqual(len(drawn), 8)
        self.assertEqual(table.pending_draw, 0)

    def test_draw_until_playable_enabled(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'draw_until_playable': True,
            'allow_pass': False,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_8, CardColor.GREEN),
            Card(CardType.CARD_9, CardColor.YELLOW),
            Card(CardType.CARD_5, CardColor.BLUE),
        ])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.BLUE)]

        # Draw 1: not playable -> still alice's turn
        drawn1 = table.draw_card(alice)
        self.assertEqual(drawn1, [Card(CardType.CARD_8, CardColor.GREEN)])
        self.assertEqual(table.turn, alice)

        # Draw 2: still not playable -> still alice's turn
        drawn2 = table.draw_card(alice)
        self.assertEqual(drawn2, [Card(CardType.CARD_9, CardColor.YELLOW)])
        self.assertEqual(table.turn, alice)

        # Draw 3: playable (5 BLUE matches 5 RED) -> still alice's turn, but cannot draw again
        drawn3 = table.draw_card(alice)
        self.assertEqual(drawn3, [Card(CardType.CARD_5, CardColor.BLUE)])
        self.assertEqual(table.turn, alice)

        with self.assertRaises(DrawNotAllowedError):
            table.draw_card(alice)

        table.play(Card(CardType.CARD_5, CardColor.BLUE), alice)
        self.assertEqual(table.turn, bob)

    def test_draw_until_playable_disabled_max_one_card_per_turn(self):
        alice = Player("alice")
        bob = Player("bob")
        table = Table([alice, bob], {
            'starting_cards': 2,
            'draw_until_playable': False,
            'allow_pass': False,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_8, CardColor.GREEN),
            Card(CardType.CARD_5, CardColor.BLUE),
        ])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        # Alice draws an unplayable card -> turn auto-advances to Bob (no deadlock with allow_pass=False)
        drawn1 = table.draw_card(alice)
        self.assertEqual(drawn1, [Card(CardType.CARD_8, CardColor.GREEN)])
        self.assertEqual(table.turn, bob)

        # Bob draws a playable card -> stays on Bob's turn, but Bob cannot draw a second card
        drawn2 = table.draw_card(bob)
        self.assertEqual(drawn2, [Card(CardType.CARD_5, CardColor.BLUE)])
        self.assertEqual(table.turn, bob)
        self.assertTrue(table.has_drawn_this_turn)

        with self.assertRaises(DrawNotAllowedError):
            table.draw_card(bob)

        table.play(Card(CardType.CARD_5, CardColor.BLUE), bob)
        self.assertEqual(table.turn, alice)
        self.assertFalse(table.has_drawn_this_turn)

    def test_allow_pass_rule(self):
        alice = Player("alice")
        bob = Player("bob")

        table_pass_enabled = Table([alice, bob], {'starting_cards': 2, 'allow_pass': True})
        table_pass_enabled.pass_turn(alice)
        self.assertEqual(table_pass_enabled.turn, bob)

        table_pass_disabled = Table([alice, bob], {'starting_cards': 2, 'allow_pass': False})
        with self.assertRaises(TurnPassNotAllowedError):
            table_pass_disabled.pass_turn(alice)
        self.assertEqual(table_pass_disabled.turn, alice)

    def test_turn_get_result_respects_rules(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'draw_until_playable': False,
            'draw_card_queuing': True,
        })
        table.deck = ScriptedDeck([Card(CardType.CARD_9, CardColor.GREEN)])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        bot.hand = [Card(CardType.CARD_1, CardColor.BLUE)]

        result = Turn(table).get_result()
        self.assertIsNone(result)
        self.assertEqual(len(bot.hand), 2)
        self.assertEqual(table.turn, bob)

        # Pending draw with no matching card causes bot to draw penalty and return None
        table.turn_index = 0
        table.pending_draw = 4
        table.pending_draw_card_type = CardType.CARD_PLUS_2
        bot.hand = [Card(CardType.CARD_1, CardColor.RED)]
        result = Turn(table).get_result()
        self.assertIsNone(result)
        self.assertEqual(len(bot.hand), 5)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, bob)

    def test_keep_turn_after_draw_penalty_without_queuing_plus_2_and_plus_4(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table_skip = Table([p1, p2, p3], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
        })
        table_skip.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        p2.hand = [Card(CardType.CARD_2, CardColor.RED)]
        p3.hand = [Card(CardType.CARD_3, CardColor.RED)]

        table_skip.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table_skip.turn, p2)
        self.assertEqual(table_skip.pending_draw, 2)
        self.assertIsNone(table_skip.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 1)
        # Cannot play cards or pass while penalty draw is pending (even matching +2 when queuing is disabled)
        p2.hand.append(Card(CardType.CARD_PLUS_2, CardColor.BLUE))
        with self.assertRaises(CardNotPlayableError):
            table_skip.play(Card(CardType.CARD_PLUS_2, CardColor.BLUE), p2)
        with self.assertRaises(CardNotPlayableError):
            table_skip.play(Card(CardType.CARD_2, CardColor.RED), p2)
        with self.assertRaisesRegex(TurnPassNotAllowedError, r"^You must draw 2 cards\.$"):
            table_skip.pass_turn(p2)
        p2.hand.pop()

        drawn = table_skip.draw_card(p2)
        self.assertEqual(len(drawn), 2)
        self.assertEqual(len(p2.hand), 3)
        self.assertEqual(table_skip.pending_draw, 0)
        self.assertEqual(table_skip.turn, p3)

        table_skip.turn_index = 0
        p2.hand = [Card(CardType.CARD_2, CardColor.RED), Card(CardType.CARD_PLUS_4, None)]
        table_skip.play(Card(CardType.CARD_PLUS_4, None), p1)
        self.assertEqual(table_skip.turn, p2)
        self.assertEqual(table_skip.pending_draw, 4)
        self.assertIsNone(table_skip.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 2)
        with self.assertRaises(CardNotPlayableError):
            table_skip.play(Card(CardType.CARD_PLUS_4, None), p2)
        with self.assertRaisesRegex(TurnPassNotAllowedError, r"^You must draw 4 cards\.$"):
            table_skip.pass_turn(p2)
        drawn_plus_4 = table_skip.draw_card(p2)
        self.assertEqual(len(drawn_plus_4), 4)
        self.assertEqual(len(p2.hand), 6)
        self.assertEqual(table_skip.pending_draw, 0)
        self.assertEqual(table_skip.turn, p3)

        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table_keep = Table([p1, p2, p3], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': True,
        })
        table_keep.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        p2.hand = [Card(CardType.CARD_2, CardColor.RED), Card(CardType.CARD_8, CardColor.GREEN)]
        p3.hand = [Card(CardType.CARD_3, CardColor.RED)]

        table_keep.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table_keep.turn, p2)
        self.assertEqual(table_keep.pending_draw, 2)
        self.assertIsNone(table_keep.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 2)
        table_keep.draw_card(p2)
        self.assertEqual(len(p2.hand), 4)
        self.assertEqual(table_keep.pending_draw, 0)
        self.assertEqual(table_keep.turn, p2)
        table_keep.play(Card(CardType.CARD_2, CardColor.RED), p2)
        self.assertEqual(table_keep.turn, p3)

        table_keep.turn_index = 0
        p2.hand = [Card(CardType.CARD_8, CardColor.GREEN), Card(CardType.CARD_9, CardColor.YELLOW)]
        table_keep.play(Card(CardType.CARD_PLUS_4, None), p1)
        table_keep.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.GREEN)
        self.assertEqual(table_keep.turn, p2)
        self.assertEqual(table_keep.pending_draw, 4)
        self.assertIsNone(table_keep.pending_draw_card_type)
        self.assertEqual(len(p2.hand), 2)
        table_keep.draw_card(p2)
        self.assertEqual(len(p2.hand), 6)
        self.assertEqual(table_keep.pending_draw, 0)
        self.assertEqual(table_keep.turn, p2)
        table_keep.play(Card(CardType.CARD_8, CardColor.GREEN), p2)
        self.assertEqual(table_keep.turn, p3)

    def test_keep_turn_after_draw_penalty_with_queuing_plus_2_and_plus_4(self):
        p1, p2, p3 = Player("p1"), Player("p2"), Player("p3")
        table = Table([p1, p2, p3], {
            'starting_cards': 2,
            'card_stacking': False,
            'draw_card_stacking': False,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_8, CardColor.YELLOW),
            Card(CardType.CARD_9, CardColor.GREEN),
            Card(CardType.CARD_4, CardColor.BLUE),
            Card(CardType.CARD_6, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.RED),
        ])
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p1.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        p2.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        p3.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_3, CardColor.GREEN)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), p1)
        self.assertEqual(table.pending_draw, 2)
        self.assertEqual(table.turn, p2)

        drawn = table.draw_card(p2)
        self.assertEqual(len(drawn), 2)
        self.assertEqual(table.pending_draw, 0)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertFalse(table.has_drawn_this_turn)
        self.assertEqual(table.turn, p2)

        # p2 can immediately play one of the drawn cards
        table.play(Card(CardType.CARD_7, CardColor.RED), p2)
        self.assertEqual(table.turn, p3)

        # Now p3 plays +4 and sets color to BLUE; p1 draws 4 and keeps turn
        table.play(Card(CardType.CARD_PLUS_4, None), p3)
        table.stack[0] = Card(CardType.CARD_PLUS_4, CardColor.BLUE)
        self.assertEqual(table.pending_draw, 4)
        self.assertEqual(table.turn, p1)

        drawn_plus_4 = table.draw_card(p1)
        self.assertEqual(len(drawn_plus_4), 4)
        self.assertEqual(table.pending_draw, 0)
        self.assertFalse(table.has_drawn_this_turn)
        self.assertEqual(table.turn, p1)

        table.play(Card(CardType.CARD_4, CardColor.BLUE), p1)
        self.assertEqual(table.turn, p2)

    def test_keep_turn_after_draw_penalty_allows_regular_draw_when_still_unplayable(self):
        p1, p2 = Player("p1"), Player("p2")
        table = Table([p1, p2], {
            'starting_cards': 2,
            'draw_card_queuing': True,
            'draw_until_playable': False,
            'allow_pass': False,
            'keep_turn_after_draw_penalty': True,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_3, CardColor.GREEN),
            Card(CardType.CARD_4, CardColor.YELLOW),
            Card(CardType.CARD_7, CardColor.RED),
        ])
        table.stack = [Card(CardType.CARD_PLUS_2, CardColor.RED)]
        table.turn_index = 1
        table.pending_draw = 2
        table.pending_draw_card_type = CardType.CARD_PLUS_2
        p2.hand = [Card(CardType.CARD_1, CardColor.BLUE)]

        penalty_drawn = table.draw_card(p2)
        self.assertEqual(len(penalty_drawn), 2)
        self.assertEqual(table.turn, p2)
        self.assertFalse(table.has_drawn_this_turn)

        # Still unplayable, so p2 can take their normal turn draw without deadlock
        normal_drawn = table.draw_card(p2)
        self.assertEqual(normal_drawn, [Card(CardType.CARD_7, CardColor.RED)])
        self.assertEqual(table.turn, p2)
        self.assertTrue(table.has_drawn_this_turn)

        table.play(Card(CardType.CARD_7, CardColor.RED), p2)
        self.assertEqual(table.turn, p1)

    def test_turn_get_result_keeps_turn_after_draw_penalty(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'draw_card_queuing': True,
            'draw_until_playable': False,
            'keep_turn_after_draw_penalty': True,
        })
        table.deck = ScriptedDeck([
            Card(CardType.CARD_7, CardColor.RED),
            Card(CardType.CARD_8, CardColor.GREEN),
        ])
        table.stack = [Card(CardType.CARD_PLUS_2, CardColor.RED)]
        table.pending_draw = 2
        table.pending_draw_card_type = CardType.CARD_PLUS_2
        bot.hand = [Card(CardType.CARD_1, CardColor.BLUE)]

        result = Turn(table).get_result()
        self.assertEqual(result, Card(CardType.CARD_7, CardColor.RED))
        self.assertEqual(len(bot.hand), 3)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, bot)

    def test_skip_multiple_turns_blocks_next_player_for_stacked_skips(self):
        a, b, c, d = Player("a"), Player("b"), Player("c"), Player("d")
        table = Table([a, b, c, d], {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        b.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]
        c.hand = [Card(CardType.CARD_3, CardColor.YELLOW)]
        d.hand = [Card(CardType.CARD_4, CardColor.YELLOW)]

        event = table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        self.assertEqual(event.type, GameEventType.STACKING_ACTIVE)
        self.assertEqual(len(event.payload['stacked_cards']), 3)
        # B is skipped immediately (1st blocked turn), 3 blocked turns remain
        self.assertEqual(table.turn, c)
        self.assertEqual(table.get_skipped_turns(b), 3)

        # Rounds 2, 3, 4: B is skipped each time turn passes from A -> B -> C
        for expected_remaining in (2, 1, 0):
            table.pass_turn(c)
            self.assertEqual(table.turn, d)
            table.pass_turn(d)
            self.assertEqual(table.turn, a)
            table.pass_turn(a)
            self.assertEqual(table.turn, c)
            self.assertEqual(table.get_skipped_turns(b), expected_remaining)

        # Round 5: B has served all 4 skipped turns and gets their turn
        table.pass_turn(c)
        table.pass_turn(d)
        table.pass_turn(a)
        self.assertEqual(table.turn, b)
        self.assertEqual(table.get_skipped_turns(b), 0)

    def test_skip_multiple_turns_in_two_player_game(self):
        a, b = Player("a"), Player("b")
        table = Table([a, b], {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        b.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        # Skip #1 consumed immediately -> still A's turn, 3 left
        self.assertEqual(table.turn, a)
        self.assertEqual(table.get_skipped_turns(b), 3)

        for expected_remaining in (2, 1, 0):
            table.pass_turn(a)
            self.assertEqual(table.turn, a)
            self.assertEqual(table.get_skipped_turns(b), expected_remaining)

        # After 4 skipped turns, B finally gets their turn
        table.pass_turn(a)
        self.assertEqual(table.turn, b)

    def test_skip_multiple_players_skips_consecutive_players_and_wraps_around(self):
        players = [Player(name) for name in ("a", "b", "c", "d", "e", "f")]
        table = Table(players, {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_players': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        players[0].hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]

        table.play(Card(CardType.CARD_SKIP, CardColor.RED), players[0])
        # B, C, D, E are each skipped for 1 turn -> F's turn, no lingering blocked turns
        self.assertEqual(table.turn, players[5])
        self.assertEqual(table.skipped_turns, {})

        # Wrap-around when skip_count >= number of players: [A, B, C] + 4 skips -> skips B, C, A, B -> C
        a, b, c = Player("a"), Player("b"), Player("c")
        small_table = Table([a, b, c], {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_players': True,
        })
        small_table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        small_table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        self.assertEqual(small_table.turn, c)

        # Reversed direction wrap-around: [A, B, C], direction=-1, A plays 4 skips -> skips C, B, A, C -> B
        a2, b2, c2 = Player("a"), Player("b"), Player("c")
        rev_table = Table([a2, b2, c2], {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': False,
            'skip_multiple_players': True,
        })
        rev_table.direction = -1
        rev_table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a2.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        rev_table.play(Card(CardType.CARD_SKIP, CardColor.RED), a2)
        self.assertEqual(rev_table.turn, b2)

    def test_skip_card_queuing_with_multiple_turns_and_multiple_players(self):
        # Mode 1: skip_card_queuing + skip_multiple_turns + allow_pass=False
        a, b, c, d = Player("a"), Player("b"), Player("c"), Player("d")
        table = Table([a, b, c, d], {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        a.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        b.hand = [
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        c.hand = [Card(CardType.CARD_3, CardColor.YELLOW)]
        d.hand = [Card(CardType.CARD_4, CardColor.YELLOW)]

        table.play(Card(CardType.CARD_SKIP, CardColor.RED), a)
        self.assertEqual(table.pending_skips, 2)
        self.assertEqual(table.turn, b)

        # Non-skip card and drawing are rejected while pending_skips > 0
        with self.assertRaises(CardNotPlayableError):
            table.play(Card(CardType.CARD_2, CardColor.BLUE), b)
        with self.assertRaises(DrawNotAllowedError):
            table.draw_card(b)

        # B counters with 2 Skips -> pending_skips becomes 4, turn moves to C
        table.play(Card(CardType.CARD_SKIP, CardColor.GREEN), b)
        self.assertEqual(table.pending_skips, 4)
        self.assertEqual(table.turn, c)

        # C has no Skip -> accepts via pass_turn (allowed even with allow_pass=False)
        table.pass_turn(c)
        self.assertEqual(table.pending_skips, 0)
        self.assertEqual(table.turn, d)
        self.assertEqual(table.get_skipped_turns(c), 3)

        # Mode 2: skip_card_queuing + skip_multiple_players (including wrap-around)
        p = [Player(name) for name in ("a", "b", "c")]
        table2 = Table(p, {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
            'skip_multiple_players': True,
        })
        table2.stack = [Card(CardType.CARD_5, CardColor.RED)]
        p[0].hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.YELLOW),
        ]
        p[1].hand = [Card(CardType.CARD_2, CardColor.YELLOW)]
        p[2].hand = [Card(CardType.CARD_3, CardColor.YELLOW)]

        table2.play(Card(CardType.CARD_SKIP, CardColor.RED), p[0])
        self.assertEqual(table2.pending_skips, 4)
        self.assertEqual(table2.turn, p[1])

        # B accepts 4 skips -> skips B, C, A, B -> lands on C
        table2.pass_turn(p[1])
        self.assertEqual(table2.pending_skips, 0)
        self.assertEqual(table2.turn, p[2])

        # Mode 3: skip_card_queuing alone (both multi-skip rules disabled) -> victim loses 1 turn
        x, y, z = Player("x"), Player("y"), Player("z")
        table3 = Table([x, y, z], {
            'starting_cards': 2,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
        })
        table3.stack = [Card(CardType.CARD_5, CardColor.RED)]
        x.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        y.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        z.hand = [Card(CardType.CARD_3, CardColor.BLUE)]
        table3.play(Card(CardType.CARD_SKIP, CardColor.RED), x)
        self.assertEqual(table3.pending_skips, 2)
        self.assertEqual(table3.turn, y)
        table3.pass_turn(y)
        self.assertEqual(table3.pending_skips, 0)
        self.assertEqual(table3.skipped_turns, {})
        self.assertEqual(table3.turn, z)

    def test_turn_get_result_handles_pending_skips(self):
        bot = Player("Computer")
        bob = Player("bob")
        table = Table([bot, bob], {
            'starting_cards': 2,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_SKIP, CardColor.RED)]
        table.pending_skips = 2
        bot.hand = [Card(CardType.CARD_SKIP, CardColor.GREEN), Card(CardType.CARD_1, CardColor.RED)]

        result = Turn(table).get_result()
        self.assertEqual(result, Card(CardType.CARD_SKIP, CardColor.GREEN))

        # Without a Skip card, bot accepts the skip and returns None
        bot.hand = [Card(CardType.CARD_1, CardColor.RED)]
        result = Turn(table).get_result()
        self.assertIsNone(result)
        self.assertEqual(table.pending_skips, 0)
        self.assertEqual(table.get_skipped_turns(bot), 1)
        self.assertEqual(table.turn, bob)

    def test_queued_draw_cancels_when_all_other_players_are_blocked(self):
        alice = Player("alice")
        hans = Player("hans")
        rules = {
            'starting_cards': 2,
            'card_stacking': True,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        table = Table([alice, hans], rules)
        table.deck = ScriptedDeck([Card(CardType.CARD_1, CardColor.RED)] * 8)
        table.stack = [Card(CardType.CARD_5, CardColor.GREEN)]
        alice.hand = [
            Card(CardType.CARD_SKIP, CardColor.GREEN),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_9, CardColor.BLUE),
        ]
        hans.hand = [
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_3, CardColor.GREEN),
            Card(CardType.CARD_4, CardColor.GREEN),
        ]

        # Alice plays Green Skip -> Hans counters with Blue Skip -> Alice accepts 2 blocked turns
        table.play(Card(CardType.CARD_SKIP, CardColor.GREEN), alice)
        table.play(Card(CardType.CARD_SKIP, CardColor.BLUE), hans)
        table.pass_turn(alice)
        self.assertEqual(table.turn, hans)
        self.assertEqual(table.get_skipped_turns(alice), 1)
        alice_hand_before = list(alice.hand)

        # Hans stacks 2x +4 -> Alice is blocked (immune, consumes 1 skip), wraps to Hans -> penalty cancelled
        table.play(Card(CardType.CARD_PLUS_4, None), hans, chosen_color=CardColor.GREEN)
        self.assertEqual(table.pending_draw, 0)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(table.turn, hans)
        self.assertEqual(table.get_skipped_turns(alice), 0)
        self.assertEqual(alice.hand, alice_hand_before)

        # Hans plays a normal card -> Alice has served her skip, so turn passes to Alice
        table.play(Card(CardType.CARD_3, CardColor.GREEN), hans)
        self.assertEqual(table.turn, alice)

    def test_queued_draw_bypasses_blocked_player_in_multiplayer(self):
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        rules = {
            'starting_cards': 2,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': False,
            'skip_multiple_turns': True,
        }
        table = Table([alice, bob, charlie], rules)
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table.skipped_turns[bob] = 2
        alice.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.RED),
            Card(CardType.CARD_PLUS_2, CardColor.YELLOW),
            Card(CardType.CARD_1, CardColor.BLUE),
        ]
        bob.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.BLUE),
            Card(CardType.CARD_2, CardColor.BLUE),
        ]
        charlie.hand = [
            Card(CardType.CARD_PLUS_2, CardColor.GREEN),
            Card(CardType.CARD_3, CardColor.BLUE),
        ]
        bob_hand_before = list(bob.hand)

        # Alice plays +2 -> Bob is immune (cannot counter, skip 2 -> 1) -> Charlie gets +2
        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)
        self.assertEqual(table.turn, charlie)
        self.assertEqual(table.pending_draw, 2)
        self.assertEqual(table.get_skipped_turns(bob), 1)
        self.assertEqual(bob.hand, bob_hand_before)

        # Charlie counters with +2 -> Alice gets +4
        table.play(Card(CardType.CARD_PLUS_2, CardColor.GREEN), charlie)
        self.assertEqual(table.turn, alice)
        self.assertEqual(table.pending_draw, 4)

        # Alice counters with +2 -> Bob still has 1 skip left (immune, skip 1 -> 0) -> Charlie gets +6
        table.play(Card(CardType.CARD_PLUS_2, CardColor.YELLOW), alice)
        self.assertEqual(table.turn, charlie)
        self.assertEqual(table.pending_draw, 6)
        self.assertEqual(table.get_skipped_turns(bob), 0)
        self.assertEqual(bob.hand, bob_hand_before)

        # Charlie draws 6 and loses turn -> Alice's turn, then Bob is finally unblocked
        drawn = table.draw_card(charlie)
        self.assertEqual(len(drawn), 6)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

    def test_non_queued_draw_bypasses_blocked_player_and_cancels_when_all_others_blocked(self):
        # 3-player, keep_turn_after_draw_penalty=False: blocked player is skipped, next unblocked draws and loses turn
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        table = Table([alice, bob, charlie], {
            'starting_cards': 2,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
            'skip_multiple_turns': True,
        })
        table.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table.skipped_turns[bob] = 1
        alice.hand = [Card(CardType.CARD_PLUS_2, CardColor.RED), Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        charlie.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        table.play(Card(CardType.CARD_PLUS_2, CardColor.RED), alice)
        self.assertEqual(len(bob.hand), 1)
        self.assertEqual(table.get_skipped_turns(bob), 0)
        self.assertEqual(table.turn, charlie)
        self.assertEqual(table.pending_draw, 2)
        self.assertIsNone(table.pending_draw_card_type)
        self.assertEqual(len(charlie.hand), 1)
        table.draw_card(charlie)
        self.assertEqual(len(charlie.hand), 3)
        self.assertEqual(table.pending_draw, 0)
        self.assertEqual(table.turn, alice)

        # 3-player, keep_turn_after_draw_penalty=True: blocked player is skipped, next unblocked draws and keeps turn
        alice2, bob2, charlie2 = Player("alice"), Player("bob"), Player("charlie")
        table2 = Table([alice2, bob2, charlie2], {
            'starting_cards': 2,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': True,
            'skip_multiple_turns': True,
        })
        table2.stack = [Card(CardType.CARD_5, CardColor.RED)]
        table2.skipped_turns[bob2] = 1
        alice2.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.BLUE)]
        bob2.hand = [Card(CardType.CARD_2, CardColor.BLUE)]
        charlie2.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        table2.play(Card(CardType.CARD_PLUS_4, None), alice2, chosen_color=CardColor.RED)
        self.assertEqual(len(bob2.hand), 1)
        self.assertEqual(table2.get_skipped_turns(bob2), 0)
        self.assertEqual(table2.turn, charlie2)
        self.assertEqual(table2.pending_draw, 4)
        self.assertIsNone(table2.pending_draw_card_type)
        self.assertEqual(len(charlie2.hand), 1)
        table2.draw_card(charlie2)
        self.assertEqual(len(charlie2.hand), 5)
        self.assertEqual(table2.pending_draw, 0)
        self.assertEqual(table2.turn, charlie2)

        # 2-player, opponent blocked: penalty is cancelled (neither player draws), skip consumed, turn stays on caster
        a3, b3 = Player("alice"), Player("hans")
        table3 = Table([a3, b3], {
            'starting_cards': 2,
            'draw_card_stacking': True,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
            'skip_multiple_turns': True,
        })
        table3.stack = [Card(CardType.CARD_5, CardColor.GREEN)]
        table3.turn_index = 1
        table3.skipped_turns[a3] = 2
        a3.hand = [Card(CardType.CARD_1, CardColor.BLUE)]
        b3.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_2, CardColor.GREEN),
        ]

        table3.play(Card(CardType.CARD_PLUS_4, None), b3, chosen_color=CardColor.GREEN)
        self.assertEqual(len(a3.hand), 1)
        self.assertEqual(len(b3.hand), 1)
        self.assertEqual(table3.get_skipped_turns(a3), 1)
        self.assertEqual(table3.turn, b3)

    def test_queued_skip_bypasses_blocked_player_and_cancels_when_all_others_blocked(self):
        # 2-player: opponent blocked -> queued skip consumes 1 skip, wraps back to caster and cancels
        alice = Player("alice")
        hans = Player("hans")
        rules = {
            'starting_cards': 2,
            'card_stacking': True,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        table = Table([alice, hans], rules)
        table.stack = [Card(CardType.CARD_5, CardColor.BLUE)]
        table.turn_index = 1  # Hans's turn
        table.skipped_turns[alice] = 1
        alice.hand = [Card(CardType.CARD_SKIP, CardColor.GREEN), Card(CardType.CARD_1, CardColor.BLUE)]
        hans.hand = [
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_2, CardColor.RED),
        ]

        table.play(Card(CardType.CARD_SKIP, CardColor.BLUE), hans)
        self.assertEqual(table.turn, hans)
        self.assertEqual(table.pending_skips, 0)
        self.assertEqual(table.get_skipped_turns(alice), 0)

        # 3-player: middle player blocked -> bypassed (skip 1 -> 0), third player receives queued skip
        a, b, c = Player("a"), Player("b"), Player("c")
        table3 = Table([a, b, c], rules)
        table3.stack = [Card(CardType.CARD_5, CardColor.BLUE)]
        table3.skipped_turns[b] = 1
        a.hand = [Card(CardType.CARD_SKIP, CardColor.BLUE), Card(CardType.CARD_1, CardColor.BLUE)]
        b.hand = [Card(CardType.CARD_SKIP, CardColor.RED), Card(CardType.CARD_2, CardColor.BLUE)]
        c.hand = [Card(CardType.CARD_3, CardColor.BLUE)]

        table3.play(Card(CardType.CARD_SKIP, CardColor.BLUE), a)
        self.assertEqual(table3.turn, c)
        self.assertEqual(table3.pending_skips, 1)
        self.assertEqual(table3.get_skipped_turns(b), 0)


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


class ServerTest(unittest.TestCase):
    def test_remove_connection_removes_player_from_room(self):
        room = Room("test", normalize_rules({'starting_cards': 3, 'card_stacking': False}))
        websocket = object()
        player = Player("alice")
        room.players[player.name] = player
        room.connections[player.name] = websocket

        removed_players = room.remove_connection(websocket)

        self.assertEqual(removed_players, [player])
        self.assertEqual(room.players, {})
        self.assertEqual(room.connections, {})

    def test_game_ends_when_less_than_two_players_remain(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        room.players = {alice.name: alice}
        room.game = Game([alice, bob], rules)

        asyncio.run(server._remove_players_from_game(room, [bob]))

        self.assertEqual(room.game.players, [alice])
        self.assertFalse(room.game.active)

    def test_disconnecting_current_turn_player_clears_pending_draw(self):
        rules = {'starting_cards': 3, 'draw_card_queuing': True}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        room.players = {alice.name: alice, charlie.name: charlie}
        room.game = Game([alice, bob, charlie], rules)
        room.game.turn_index = 1
        room.game.pending_draw = 6
        room.game.pending_draw_card_type = CardType.CARD_PLUS_2

        asyncio.run(server._remove_players_from_game(room, [bob]))

        self.assertEqual(room.game.pending_draw, 0)
        self.assertIsNone(room.game.pending_draw_card_type)
        self.assertEqual(room.game.turn, charlie)

    def test_start_replaces_active_game_that_already_has_winner(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        old_game = Game([alice, bob], rules)
        alice.hand = []
        room.game = old_game

        asyncio.run(server._start_game(room))

        self.assertIsNot(room.game, old_game)
        self.assertTrue(room.game.active)
        self.assertEqual(alice_socket.messages[0], {'type': 'info', 'message': 'Game started.'})
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'Game started.'})

    def test_start_announces_game_chat_command(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._start_game(room))

    def test_chat_broadcasts_to_every_connected_player(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._handle_message(room, alice, '{"action": "chat", "message": "hello"}'))

        self.assertEqual(alice_socket.messages[0], {'type': 'chat', 'player': 'alice', 'message': 'hello'})
        self.assertEqual(bob_socket.messages[0], {'type': 'chat', 'player': 'alice', 'message': 'hello'})

    def test_blank_chat_returns_error_to_sender(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        alice_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice}
        room.connections = {alice.name: alice_socket}

        asyncio.run(server._handle_message(room, alice, '{"action": "chat", "message": "   "}'))

        self.assertEqual(alice_socket.messages[0], {'type': 'error', 'message': 'Chat message cannot be empty.'})

    def test_play_card_broadcasts_info_to_every_connected_player(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_7, CardColor.RED), Card(CardType.CARD_9, CardColor.BLUE)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_7", "color": "RED"}}',
        ))

        expected = {
            'type': 'play',
            'player': 'alice',
            'card': {'type': 'CARD_7', 'color': 'RED'},
        }
        self.assertEqual(alice_socket.messages[0], expected)
        self.assertEqual(bob_socket.messages[0], expected)

    def test_room_rules_override_server_defaults_independently(self):
        default_rules = {'starting_cards': 4, 'allow_pass': False, 'draw_card_queuing': True}
        server = UnoServer(default_rules)

        ws1 = ServerRecordingWebSocket([
            json.dumps({'action': 'join', 'room': 'room-a', 'name': 'alice', 'rules': {'allow_pass': True}}),
        ])
        ws2 = ServerRecordingWebSocket([
            json.dumps({'action': 'join', 'room': 'room-b', 'name': 'bob'}),
        ])

        async def run_joins():
            await server.handler(ws1)
            await server.handler(ws2)

        asyncio.run(run_joins())

        lobby_a = [msg for msg in ws1.messages if msg.get('type') == 'lobby'][0]
        lobby_b = [msg for msg in ws2.messages if msg.get('type') == 'lobby'][0]
        self.assertTrue(lobby_a['rules']['allow_pass'])
        self.assertEqual(lobby_a['rules']['starting_cards'], 4)
        self.assertEqual(lobby_b['rules'], server.default_rules)
        self.assertFalse(lobby_b['rules']['allow_pass'])

    def test_server_pass_rejected_when_allow_pass_disabled(self):
        rules = {'starting_cards': 3, 'allow_pass': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)

        asyncio.run(server._handle_message(room, alice, '{"action": "pass"}'))

        self.assertEqual(alice_socket.messages[0]['type'], 'error')
        self.assertEqual(room.game.turn, alice)

    def test_server_draw_queuing_and_stacking_plus_4(self):
        rules = {
            'starting_cards': 3,
            'draw_card_stacking': True,
            'draw_card_queuing': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_PLUS_4, None),
            Card(CardType.CARD_1, CardColor.GREEN),
        ]
        bob.hand = [Card(CardType.CARD_2, CardColor.BLUE)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "BLUE"}',
        ))

        self.assertEqual(room.game.pending_draw, 8)
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_PLUS_4, CardColor.BLUE))
        self.assertEqual(room.game.turn, bob)
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['top_card'], {'type': 'CARD_PLUS_4', 'color': 'BLUE'})
        event_types = [
            msg['event']['type']
            for msg in bob_socket.messages
            if msg.get('type') == 'event'
        ]
        self.assertIn('STACKING_ACTIVE', event_types)
        self.assertIn('COLOR_CHANGED', event_types)

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "draw"}'))

        self.assertEqual(len(bob.hand), 9)
        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(room.game.turn, alice)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'bob drew 8 cards.'})
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_PLUS_4, CardColor.BLUE))

    def test_server_non_queued_draw_requires_manual_draw_and_blocks_countering(self):
        rules = {
            'starting_cards': 3,
            'draw_card_queuing': False,
            'keep_turn_after_draw_penalty': False,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.GREEN)]
        bob.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_2, CardColor.BLUE)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "BLUE"}',
        ))

        self.assertEqual(room.game.pending_draw, 4)
        self.assertIsNone(room.game.pending_draw_card_type)
        self.assertEqual(room.game.turn, bob)
        self.assertEqual(len(bob.hand), 2)
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['pending_draw'], 4)
        self.assertIsNone(state_msgs[-1]['state']['pending_draw_card_type'])
        self.assertTrue(state_msgs[-1]['state']['your_turn'])

        # Bob cannot counter with +4 or pass when draw_card_queuing is disabled
        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "RED"}',
        ))
        self.assertEqual(bob_socket.messages[0]['type'], 'error')

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "pass"}'))
        self.assertEqual(
            bob_socket.messages[0],
            {'type': 'error', 'message': 'You must draw 4 cards.'},
        )

        # Bob explicitly draws the 4 penalty cards and loses turn
        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "draw"}'))
        self.assertEqual(len(bob.hand), 6)
        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(room.game.turn, alice)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'bob drew 4 cards.'})

    def test_server_keep_turn_after_draw_penalty_lets_human_continue_playing(self):
        rules = {
            'starting_cards': 3,
            'draw_card_queuing': True,
            'keep_turn_after_draw_penalty': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.deck = ScriptedDeck([
            Card(CardType.CARD_7, CardColor.BLUE),
            Card(CardType.CARD_8, CardColor.GREEN),
            Card(CardType.CARD_9, CardColor.YELLOW),
            Card(CardType.CARD_3, CardColor.RED),
        ])
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_PLUS_4, None), Card(CardType.CARD_1, CardColor.GREEN)]
        bob.hand = [Card(CardType.CARD_2, CardColor.RED)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_PLUS_4", "color": null}, "color": "BLUE"}',
        ))
        self.assertEqual(room.game.pending_draw, 4)
        self.assertEqual(room.game.turn, bob)

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(room, bob, '{"action": "draw"}'))

        self.assertEqual(len(bob.hand), 5)
        self.assertEqual(room.game.pending_draw, 0)
        self.assertEqual(room.game.turn, bob)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'bob drew 4 cards.'})
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertTrue(state_msgs[-1]['state']['your_turn'])
        self.assertEqual(state_msgs[-1]['state']['pending_draw'], 0)
        self.assertFalse(state_msgs[-1]['state']['has_drawn_this_turn'])

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_7", "color": "BLUE"}}',
        ))
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_7, CardColor.BLUE))
        self.assertEqual(room.game.turn, alice)

    def test_server_skip_card_queuing_and_multiple_turns(self):
        rules = {
            'starting_cards': 3,
            'card_stacking': True,
            'allow_pass': False,
            'skip_card_queuing': True,
            'skip_multiple_turns': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice, bob, charlie = Player("alice"), Player("bob"), Player("charlie")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        charlie_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob, charlie.name: charlie}
        room.connections = {
            alice.name: alice_socket,
            bob.name: bob_socket,
            charlie.name: charlie_socket,
        }
        room.game = Game([alice, bob, charlie], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [
            Card(CardType.CARD_SKIP, CardColor.RED),
            Card(CardType.CARD_SKIP, CardColor.BLUE),
            Card(CardType.CARD_1, CardColor.GREEN),
        ]
        bob.hand = [
            Card(CardType.CARD_SKIP, CardColor.YELLOW),
            Card(CardType.CARD_2, CardColor.GREEN),
        ]
        charlie.hand = [Card(CardType.CARD_3, CardColor.YELLOW)]

        # Alice stacks 2 skips -> pending_skips=2, Bob's turn
        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_SKIP", "color": "RED"}}',
        ))
        self.assertEqual(room.game.pending_skips, 2)
        self.assertEqual(room.game.turn, bob)

        # Bob counters with 1 skip -> pending_skips=3, Charlie's turn
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_SKIP", "color": "YELLOW"}}',
        ))
        self.assertEqual(room.game.pending_skips, 3)
        self.assertEqual(room.game.turn, charlie)

        # Charlie cannot draw while skip is pending
        charlie_socket.messages.clear()
        asyncio.run(server._handle_message(room, charlie, '{"action": "draw"}'))
        self.assertEqual(charlie_socket.messages[0]['type'], 'error')

        # Charlie accepts via pass (even with allow_pass=False) -> blocked for 3 turns (2 remaining)
        charlie_socket.messages.clear()
        asyncio.run(server._handle_message(room, charlie, '{"action": "pass"}'))
        self.assertEqual(room.game.pending_skips, 0)
        self.assertEqual(room.game.get_skipped_turns(charlie), 2)
        self.assertEqual(room.game.turn, alice)
        self.assertEqual(
            charlie_socket.messages[0],
            {'type': 'info', 'message': 'charlie was skipped for 3 turns.'},
        )
        state_msgs = [msg for msg in charlie_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['pending_skips'], 0)
        self.assertEqual(state_msgs[-1]['state']['skipped_turns'], {'charlie': 2})

    def test_server_wildcard_preserves_type_and_chosen_color_on_top_card(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_WILDCARD, None), Card(CardType.CARD_1, CardColor.BLUE)]
        bob.hand = [Card(CardType.CARD_2, CardColor.GREEN), Card(CardType.CARD_3, CardColor.YELLOW)]

        asyncio.run(server._handle_message(
            room,
            alice,
            '{"action": "play", "card": {"type": "CARD_WILDCARD", "color": null}, "color": "GREEN"}',
        ))

        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_WILDCARD, CardColor.GREEN))
        state_msgs = [msg for msg in bob_socket.messages if msg.get('type') == 'state']
        self.assertEqual(state_msgs[-1]['state']['top_card'], {'type': 'CARD_WILDCARD', 'color': 'GREEN'})

        # Non-matching color is rejected, matching color is accepted
        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_3", "color": "YELLOW"}}',
        ))
        self.assertEqual(bob_socket.messages[0]['type'], 'error')

        bob_socket.messages.clear()
        asyncio.run(server._handle_message(
            room,
            bob,
            '{"action": "play", "card": {"type": "CARD_2", "color": "GREEN"}}',
        ))
        self.assertEqual(room.game.last_played_card, Card(CardType.CARD_2, CardColor.GREEN))
        self.assertEqual(room.game.turn, alice)

    def test_server_draw_until_playable_disabled_enforces_limit(self):
        rules = {
            'starting_cards': 3,
            'draw_until_playable': False,
            'allow_pass': True,
        }
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}
        room.game = Game([alice, bob], rules)
        room.game.deck = ScriptedDeck([Card(CardType.CARD_5, CardColor.BLUE)])
        room.game.stack = [Card(CardType.CARD_5, CardColor.RED)]
        alice.hand = [Card(CardType.CARD_1, CardColor.GREEN)]
        bob.hand = [Card(CardType.CARD_2, CardColor.YELLOW)]

        asyncio.run(server._handle_message(room, alice, '{"action": "draw"}'))
        self.assertEqual(room.game.turn, alice)

        alice_socket.messages.clear()
        asyncio.run(server._handle_message(room, alice, '{"action": "draw"}'))
        self.assertEqual(alice_socket.messages[0]['type'], 'error')

    def test_cli_main_accepts_rules_json_and_file(self):
        captured = {}

        async def fake_serve(host, port, rules):
            captured['host'] = host
            captured['port'] = port
            captured['rules'] = rules

        with patch('stackslib.server.serve', side_effect=fake_serve):
            with patch('sys.argv', ['stackslib-server', '--rules', '{"starting_cards": 5, "allow_pass": false}']):
                main()

        self.assertEqual(captured['rules']['starting_cards'], 5)
        self.assertFalse(captured['rules']['allow_pass'])

        with tempfile.TemporaryDirectory() as tmpdir:
            rules_file = Path(tmpdir) / 'custom_rules.json'
            rules_file.write_text(json.dumps({'draw_card_queuing': True, 'draw_card_stacking': True}), encoding='utf-8')
            with patch('stackslib.server.serve', side_effect=fake_serve):
                with patch('sys.argv', ['stackslib-server', '--rules', str(rules_file)]):
                    main()

        self.assertTrue(captured['rules']['draw_card_queuing'])
        self.assertTrue(captured['rules']['draw_card_stacking'])

    def test_cli_main_rejects_removed_flags_and_invalid_rules(self):
        with redirect_stderr(io.StringIO()):
            with patch('sys.argv', ['stackslib-server', '--disable-card-stacking']):
                with self.assertRaises(SystemExit):
                    main()

            with patch('sys.argv', ['stackslib-server', '--starting-cards', '5']):
                with self.assertRaises(SystemExit):
                    main()

            with patch('sys.argv', ['stackslib-server', '--rules', '{"cheats": true}']):
                with self.assertRaises(SystemExit):
                    main()

    def test_leave_broadcasts_info_to_every_connected_player(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._handle_message(room, alice, '{"action": "leave"}'))

        self.assertTrue(alice_socket.closed)
        self.assertEqual(alice_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})

    def test_departure_announcement_is_not_duplicated(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        bob_socket = ServerRecordingWebSocket()
        room.players = {bob.name: bob}
        room.connections = {bob.name: bob_socket}

        asyncio.run(server._announce_player_left(room, alice))
        asyncio.run(server._announce_player_left(room, alice))

        self.assertEqual(len(bob_socket.messages), 1)
        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})

    def test_departure_announcement_is_logged_on_server(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())

        with self.assertLogs(level='INFO') as logs:
            asyncio.run(server._announce_player_left(room, Player("alice")))

        self.assertIn("INFO:root:alice left room test", logs.output)

    def test_leave_is_announced_before_game_is_ended(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        bob_socket = ServerRecordingWebSocket()
        room.players = {bob.name: bob}
        room.connections = {bob.name: bob_socket}
        room.game = Game([alice, bob], rules)

        removed_players = [alice]

        async def remove_player():
            for removed_player in removed_players:
                await server._announce_player_left(room, removed_player)
            await server._remove_players_from_game(room, removed_players)

        asyncio.run(remove_player())

        self.assertEqual(bob_socket.messages[0], {'type': 'info', 'message': 'alice left test.'})
        self.assertEqual(
            bob_socket.messages[1],
            {'type': 'info', 'message': 'Game ended because fewer than two players remain.'},
        )

    def test_room_lobby_and_state_broadcasts_include_server_version(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        self.assertEqual(server.version, __version__)
        self.assertNotEqual(server.version, 'unknown')

        ws = ServerRecordingWebSocket([
            json.dumps({'action': 'join', 'room': 'ver-room', 'name': 'alice'}),
        ])
        asyncio.run(server.handler(ws))

        lobby_msgs = [msg for msg in ws.messages if msg.get('type') == 'lobby']
        self.assertTrue(lobby_msgs)
        self.assertEqual(lobby_msgs[0]['server_version'], __version__)

        room = Room("test", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        alice_socket = ServerRecordingWebSocket()
        bob_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice, bob.name: bob}
        room.connections = {alice.name: alice_socket, bob.name: bob_socket}

        asyncio.run(server._start_game(room))

        state_msgs = [msg for msg in alice_socket.messages if msg.get('type') == 'state']
        self.assertTrue(state_msgs)
        self.assertEqual(state_msgs[-1]['server_version'], __version__)

    def test_joining_after_finished_game_clears_stale_game_and_broadcasts_full_lobby(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("aftergame", server.rules.copy())
        alice = Player("alice")
        alice_socket = ServerRecordingWebSocket()
        room.players = {alice.name: alice}
        room.connections = {alice.name: alice_socket}
        room.game = Game([alice], rules)
        room.game.end()
        server.rooms[room.name] = room

        class QueuedWebSocket(ServerRecordingWebSocket):
            def __init__(self):
                super().__init__()
                self._queue: asyncio.Queue[str | None] = asyncio.Queue()
                self._received = asyncio.Event()

            async def send(self, message):
                await super().send(message)
                self._received.set()

            async def wait_for_type(self, msg_type: str):
                while not any(m.get('type') == msg_type for m in self.messages):
                    self._received.clear()
                    await self._received.wait()

            async def recv(self):
                item = await self._queue.get()
                if item is None:
                    raise EOFError("Closed")
                return item

            async def __anext__(self):
                item = await self._queue.get()
                if item is None:
                    raise StopAsyncIteration
                return item

            def push(self, payload: dict[str, object] | None):
                self._queue.put_nowait(json.dumps(payload) if payload is not None else None)

        async def run_scenario():
            bob_ws = QueuedWebSocket()
            charlie_ws = QueuedWebSocket()
            dave_ws = QueuedWebSocket()

            bob_ws.push({'action': 'join', 'room': 'aftergame', 'name': 'bob'})
            bob_task = asyncio.create_task(server.handler(bob_ws))
            await bob_ws.wait_for_type('lobby')

            self.assertIsNone(room.game)
            self.assertEqual(bob_ws.messages[-1]['type'], 'lobby')
            self.assertEqual(
                [p['name'] for p in bob_ws.messages[-1]['players']],
                ['alice', 'bob'],
            )

            charlie_ws.push({'action': 'join', 'room': 'aftergame', 'name': 'charlie'})
            charlie_task = asyncio.create_task(server.handler(charlie_ws))
            await charlie_ws.wait_for_type('lobby')

            self.assertEqual(charlie_ws.messages[-1]['type'], 'lobby')
            self.assertEqual(
                [p['name'] for p in charlie_ws.messages[-1]['players']],
                ['alice', 'bob', 'charlie'],
            )

            dave_ws.push({'action': 'join', 'room': 'aftergame', 'name': 'dave'})
            dave_task = asyncio.create_task(server.handler(dave_ws))
            await dave_ws.wait_for_type('lobby')

            self.assertEqual(dave_ws.messages[-1]['type'], 'lobby')
            self.assertEqual(
                [p['name'] for p in dave_ws.messages[-1]['players']],
                ['alice', 'bob', 'charlie', 'dave'],
            )

            bob_ws.push(None)
            charlie_ws.push(None)
            dave_ws.push(None)
            await asyncio.gather(bob_task, charlie_task, dave_task)

        asyncio.run(run_scenario())

    def test_leaving_after_finished_game_broadcasts_lobby_without_crashing(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)

        class QueuedWebSocket(ServerRecordingWebSocket):
            def __init__(self):
                super().__init__()
                self._queue: asyncio.Queue[str | None] = asyncio.Queue()
                self._received = asyncio.Event()

            async def send(self, message):
                await super().send(message)
                self._received.set()

            async def wait_for_type(self, msg_type: str):
                while not any(m.get('type') == msg_type for m in self.messages):
                    self._received.clear()
                    await self._received.wait()

            async def recv(self):
                item = await self._queue.get()
                if item is None:
                    raise EOFError("Closed")
                return item

            async def __anext__(self):
                item = await self._queue.get()
                if item is None:
                    raise StopAsyncIteration
                return item

            def push(self, payload: dict[str, object] | None):
                self._queue.put_nowait(json.dumps(payload) if payload is not None else None)

        async def run_scenario():
            alice_ws = QueuedWebSocket()
            bob_ws = QueuedWebSocket()

            alice_ws.push({'action': 'join', 'room': 'afterleave', 'name': 'alice'})
            alice_task = asyncio.create_task(server.handler(alice_ws))
            await alice_ws.wait_for_type('lobby')

            bob_ws.push({'action': 'join', 'room': 'afterleave', 'name': 'bob'})
            bob_task = asyncio.create_task(server.handler(bob_ws))
            await bob_ws.wait_for_type('lobby')

            room = server.rooms['afterleave']
            room.game = Game([room.players['alice']], rules)
            room.game.end()

            alice_ws.push(None)
            await alice_task

            self.assertIsNone(room.game)
            self.assertEqual(bob_ws.messages[-1]['type'], 'lobby')
            self.assertEqual([p['name'] for p in bob_ws.messages[-1]['players']], ['bob'])

            bob_ws.push(None)
            await bob_task

        asyncio.run(run_scenario())

    def test_broadcast_room_state_falls_back_to_lobby_when_game_has_no_players(self):
        rules = {'starting_cards': 3, 'card_stacking': False}
        server = UnoServer(rules)
        room = Room("emptygame", server.rules.copy())
        alice = Player("alice")
        bob = Player("bob")
        bob_socket = ServerRecordingWebSocket()
        room.players = {bob.name: bob}
        room.connections = {bob.name: bob_socket}
        room.game = Game([alice], rules)
        room.game.players.clear()
        room.game.end()

        asyncio.run(server._broadcast_room_state(room))

        self.assertEqual(bob_socket.messages[-1]['type'], 'lobby')
        self.assertEqual([p['name'] for p in bob_socket.messages[-1]['players']], ['bob'])


if __name__ == '__main__':
    unittest.main()
