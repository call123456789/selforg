import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from dataset.math.evaluate import boxed_answer, evaluate, final_answer
from dataset.prepare import prepare, project
from selforg.cli import assert_answer_free_input


class MathEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.gold = self.root / 'test.jsonl.gz'
        self.rows = [
            {'task_id': 'math/test/00000', 'problem': 'A problem', 'solution': r'Work. \boxed{\frac{1}{2}}', 'type': 'Algebra', 'level': 'Level 1'},
            {'task_id': 'math/test/00001', 'problem': 'Another problem', 'solution': r'Work. \boxed{2}', 'type': 'Geometry', 'level': 'Level 2'},
            {'task_id': 'math/test/00002', 'problem': 'A third problem', 'solution': r'Work. \boxed{3}', 'type': 'Algebra', 'level': 'Level 2'},
        ]
        with gzip.open(self.gold, 'wt', encoding='utf-8') as stream:
            for row in self.rows:
                stream.write(json.dumps(row) + '\n')
        self.predictions = self.root / 'predictions.json'

    def tearDown(self):
        self.tmp.cleanup()

    def test_nested_boxes_last_box_and_malformed_predictions(self):
        self.assertEqual(boxed_answer(r'\boxed{1} then \fbox{\frac{a}{b}}'), r'\frac{a}{b}')
        self.assertEqual(boxed_answer(r'\boxed{\{1,2\}}'), r'\{1,2\}')
        self.assertIsNone(boxed_answer(r'\boxed{broken'))
        self.assertIsNone(final_answer(''))
        self.assertIsNone(final_answer(2))
        self.assertEqual(final_answer('$2$'), '2')

    def test_original_normalization_and_fixed_denominator(self):
        self.predictions.write_text(json.dumps({'answer': {'math/test/00000': '0.5', 'math/test/00001': 2}}))
        result = evaluate(self.predictions, gold_path=self.gold)
        self.assertEqual((result['count'], result['correct'], result['missing_answers'], result['invalid_answers']), (3, 1, 1, 1))
        self.assertEqual(result['accuracy'], 1 / 3)
        self.assertEqual(result['by_subject']['Geometry']['accuracy'], 0)
        result = evaluate(self.predictions, task_ids=['math/test/00000', 'math/test/00001'], gold_path=self.gold)
        self.assertEqual(result['count'], 2)
        self.assertEqual(result['accuracy'], 0.5)

    def test_unknown_ids_duplicate_keys_and_out_of_scope_predictions_fail(self):
        self.predictions.write_text('{"answer":{"math/test/00000":"0.5","math/test/00000":"2"}}')
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            evaluate(self.predictions, gold_path=self.gold)
        self.predictions.write_text('{"answer":{"unknown":"2"}}')
        with self.assertRaisesRegex(ValueError, 'outside'):
            evaluate(self.predictions, gold_path=self.gold)
        with self.assertRaises(ValueError):
            evaluate(self.predictions, task_ids=['unknown'], gold_path=self.gold)

    def test_prepare_whitelist_excludes_solutions_and_metadata(self):
        self.assertEqual(set(project('math', self.rows[0])), {'task_id', 'problem'})
        destination = self.root / 'public'
        with patch.dict('dataset.prepare.SOURCES', {'math': self.gold}):
            self.assertEqual(prepare('math', destination, 2), 2)
        assert_answer_free_input(destination)
        files = sorted((destination / 'math' / 'cases').rglob('*.json'))
        self.assertEqual(len(files), 2)
        for path in files:
            self.assertEqual(set(json.loads(path.read_text())), {'task_id', 'problem'})
        guide = (destination / 'math' / 'AGENT.md').read_text()
        self.assertIn(r'\boxed{...}', guide)
        self.assertNotIn('\b', guide)


if __name__ == '__main__':
    unittest.main()
