import json
import tempfile
import unittest
from pathlib import Path

from stackslib.exceptions import InvalidRulesError
from stackslib.rules import DEFAULT_RULES, load_rules, normalize_rules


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
        self.assertEqual(DEFAULT_RULES['starting_cards'], 7)
        for key, value in DEFAULT_RULES.items():
            if key != 'starting_cards':
                self.assertIs(value, False, f"Expected default rule '{key}' to be False")

    def test_normalize_rules_merges_with_defaults(self):
        rules = normalize_rules({'starting_cards': 5, 'allow_pass': True})
        self.assertEqual(rules['starting_cards'], 5)
        self.assertTrue(rules['allow_pass'])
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


if __name__ == '__main__':
    unittest.main()
