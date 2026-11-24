import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


PATH = Path(__file__).parents[1] / 'dataset' / 'math' / 'validate.py'
SPEC = importlib.util.spec_from_file_location('math_validate', PATH)
validate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validate)


class MathValidationTests(unittest.TestCase):
    def setUp(self):
        self.cases = {'a': {'task_id': 'a', 'problem': 'Compute 1+1'}, 'b': {'task_id': 'b', 'problem': 'Compute 2+2'}}

    def test_execute_subset_and_goal_complete(self):
        self.assertTrue(validate.check('{"answer":{"a":"2"}}', self.cases)['ok'])
        with self.assertRaisesRegex(ValueError, 'cover all'):
            validate.check('{"answer":{"a":"2"}}', self.cases, complete=True)
        self.assertTrue(validate.check('{"answer":{"a":"2","b":"4"}}', self.cases, complete=True)['ok'])

    def test_unknown_and_nonstring_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unknown'):
            validate.check('{"answer":{"x":"2"}}', self.cases)
        with self.assertRaisesRegex(ValueError, 'nonempty string'):
            validate.check('{"answer":{"a":2}}', self.cases)

    def test_single_latex_backslash_control_character_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'control character'):
            validate.check(r'{"answer":{"a":"\boxed{2}"}}', self.cases)
        valid = json.dumps({"answer": {"a": r"\boxed{2}"}})
        self.assertTrue(validate.check(valid, self.cases)['ok'])

    def test_public_case_fields_and_task_id_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'manifest.json').write_text(json.dumps({'cases': [{'task_id': 'a', 'path': 'a.json'}]}))
            case = root / 'a.json'
            case.write_text(json.dumps({'task_id': 'a', 'problem': 'Compute'}))
            self.assertEqual(validate.cases_from_input(root), {'a': {'task_id': 'a', 'problem': 'Compute'}})
            case.write_text(json.dumps({'task_id': 'a', 'problem': 'Compute', 'solution': 'SECRET'}))
            with self.assertRaisesRegex(ValueError, 'only task_id and problem'):
                validate.cases_from_input(root)
            case.write_text(json.dumps({'task_id': 'b', 'problem': 'Compute'}))
            with self.assertRaisesRegex(ValueError, 'does not match'):
                validate.cases_from_input(root)

    def test_path_escape_and_source_segment_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'outside.json').write_text(json.dumps({'task_id': 'a', 'problem': 'P'}))
            for relative in ('../outside.json', 'source/a.json'):
                (root / 'manifest.json').write_text(json.dumps({'cases': [{'task_id': 'a', 'path': relative}]}))
                with self.assertRaisesRegex(ValueError, 'Unsafe'):
                    validate.cases_from_input(root)

    def test_duplicate_ids_and_manifest_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'a.json').write_text(json.dumps({'task_id': 'a', 'problem': 'P'}))
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({'cases': [
                {'task_id': 'a', 'path': 'a.json'}, {'task_id': 'a', 'path': 'a.json'}]}))
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                validate.cases_from_input(root)
            manifest.unlink()
            target = root / 'manifest-real.json'
            target.write_text(json.dumps({'cases': [{'task_id': 'a', 'path': 'a.json'}]}))
            manifest.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'manifest'):
                validate.cases_from_input(root)



class MathSubmissionFeedbackTests(unittest.TestCase):
    def test_non_json_feedback_names_expected_prediction_format(self):
        cases = {"math/test/00001": {"task_id": "math/test/00001", "problem": "Compute a value"}}
        with self.assertRaisesRegex(ValueError, 'JSON prediction document') as caught:
            validate.check(r"\boxed{10}", cases)
        self.assertIn('math/test/00001', str(caught.exception))
        self.assertIn('answer', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
