import unittest

from prkit.settings import Settings, SettingsError, load, parse_simple_yaml


class SettingsTest(unittest.TestCase):
    def test_no_file_means_defaults(self):
        self.assertEqual(load(None), Settings())
        self.assertEqual(load(None).guidelines, ["AGENTS.md"])

    def test_reads_every_kind_of_value(self):
        text = """# Review rules for this repo
guidelines:
  - AGENTS.md
  - docs/review.md   # also this
min_severity: p1
min_confidence: 4
verify: false
skip_paths: [docs/**, "*.lock"]
max-diff-lines: 500
model: "gemini-4-flash"
fail_on: P0
instructions: |
  Flag any hand edit to src/consts.rs as P1.

  Ignore generated files.
review_drafts: yes
"""
        s = load(text)
        self.assertEqual(s.guidelines, ["AGENTS.md", "docs/review.md"])
        self.assertEqual((s.min_severity, s.min_confidence, s.verify), ("P1", 4, False))
        self.assertEqual(s.skip_paths, ["docs/**", "*.lock"])
        self.assertEqual((s.max_diff_lines, s.model, s.fail_on, s.review_drafts), (500, "gemini-4-flash", "P0", True))
        self.assertEqual(s.instructions, "Flag any hand edit to src/consts.rs as P1.\n\nIgnore generated files.")

    def test_size_floor_and_always_review_paths(self):
        s = load("min_diff_lines: 40\nalways_review_paths:\n  - .github/**\n  - worker/\n")
        self.assertEqual((s.min_diff_lines, s.always_review_paths), (40, [".github/**", "worker/"]))
        self.assertEqual(load(None).min_diff_lines, 0)
        with self.assertRaises(SettingsError):
            load("min_diff_lines: -1\n")

    def test_a_single_guideline_may_be_text(self):
        self.assertEqual(load("guidelines: CLAUDE.md").guidelines, ["CLAUDE.md"])

    def test_hash_inside_quotes_is_kept(self):
        self.assertEqual(parse_simple_yaml('instructions: "use # carefully"'), {"instructions": "use # carefully"})

    def test_mistakes_are_named(self):
        for bad in ("min_severity: P9", "min_confidence: 9", "verify: maybe", "colour: red", "fail_on: P3",
                    "after_close: skip", "earlier_threads: maybe", "  indented: 1", "no colon here", "max_diff_lines: 0"):
            with self.subTest(bad=bad), self.assertRaises(SettingsError):
                load(bad)


if __name__ == "__main__":
    unittest.main()
