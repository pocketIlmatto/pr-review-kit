"""The examples people copy stay safe and match what the code reads."""

import os
import re
import unittest

from prkit.settings import Settings, load

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class ExamplesTest(unittest.TestCase):
    def test_settings_example_parses_to_the_defaults_it_documents(self):
        s = load(read("examples", "settings.yml"))
        d = Settings()
        self.assertEqual((s.min_severity, s.min_confidence, s.verify, s.max_diff_lines, s.min_diff_lines, s.fail_on, s.review_drafts),
                         (d.min_severity, d.min_confidence, d.verify, d.max_diff_lines, d.min_diff_lines, d.fail_on,
                          d.review_drafts))
        self.assertEqual(s.guidelines, d.guidelines)

    def test_caller_runs_from_main_and_never_from_the_pull_request(self):
        text = read("examples", "gemini-review.yml")
        events = re.findall(r"^  (\w+):", text.split("permissions:")[0], re.M)
        self.assertEqual(events, ["pull_request_target", "workflow_dispatch"])
        self.assertIn("permissions: {}", text)
        self.assertIn("head.repo.full_name == github.repository", text)
        self.assertNotIn("actions/checkout", text)
        self.assertNotIn("run:", text)
        self.assertRegex(text, r"uses: pocketIlmatto/pr-review-kit@[0-9a-f]{40} # v\d+\.\d+\.\d+")

    def test_action_passes_no_event_text_to_the_shell(self):
        action = read("action.yml")
        run = action.split("run: |", 1)[1]
        self.assertNotIn("${{", run)
        self.assertIn("-I", run)

    def test_runner_guard_allows_only_the_review_workflow(self):
        guard = read("mac", "job-started.sh")
        self.assertIn("pull_request_target | workflow_dispatch", guard)
        self.assertIn('@refs/heads/$ALLOWED_BRANCH"', guard)


if __name__ == "__main__":
    unittest.main()
