import unittest

from prkit import diff
from tests.helpers import PATCH


class DiffTest(unittest.TestCase):
    def test_right_side_lines_are_added_and_context_lines(self):
        self.assertEqual(diff.right_side_lines(PATCH), {1, 2, 3, 4})
        two = "@@ -10,2 +20,2 @@\n a\n-b\n+c\n@@ -50 +60 @@\n-d\n+e\n\\ No newline at end of file\n"
        self.assertEqual(diff.right_side_lines(two), {20, 21, 60})

    def test_build_skips_paths_and_files_without_text(self):
        files = [
            {"filename": "src/a.py", "status": "modified", "patch": PATCH, "additions": 2, "deletions": 1},
            {"filename": "docs/x.md", "status": "added", "patch": "@@ -0,0 +1 @@\n+hi", "additions": 1},
            {"filename": "img.png", "status": "added"},
            {"filename": "Cargo.lock", "status": "modified", "patch": "@@ -1 +1 @@\n-a\n+b"},
            {"filename": "new.py", "status": "renamed", "previous_filename": "old.py", "patch": "@@ -1 +1 @@\n-a\n+b",
             "additions": 1, "deletions": 1},
        ]
        d = diff.build(files, ["docs/**", "*.lock"])
        self.assertEqual([f.path for f in d.files], ["src/a.py", "new.py"])
        self.assertEqual(d.skipped, ["docs/x.md", "Cargo.lock"])
        self.assertEqual(d.no_patch, ["img.png"])
        self.assertEqual(d.changed_lines, 5)
        self.assertIn("diff --git a/old.py b/new.py", d.text())
        self.assertEqual(d.commentable()["src/a.py"], {1, 2, 3, 4})

    def test_folder_globs(self):
        self.assertTrue(diff.matches("docs/a/b.md", ["docs/"]))
        self.assertTrue(diff.matches("docs", ["docs/**"]))
        self.assertFalse(diff.matches("docsx/a.md", ["docs/**"]))
        self.assertTrue(diff.matches("a/b/c.min.js", ["*.min.js"]))


if __name__ == "__main__":
    unittest.main()
