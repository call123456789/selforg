import unittest

from dataset.workflowarena.benchmark import ACCEPTANCE, GOAL


class WorkflowArenaPromptTests(unittest.TestCase):
    def test_prompt_distinguishes_shell_cwd_from_harness_work_prefix(self):
        self.assertIn("current working directory", GOAL)
        self.assertIn("relative shell paths", GOAL)
        self.assertIn("work/ names the same current shared workspace", GOAL)
        self.assertIn("submission/", ACCEPTANCE)
        self.assertNotIn("container path /workspace is mounted at work/", GOAL)


if __name__ == "__main__":
    unittest.main()
