import unittest

from prkit.github import GitHub


class PagedGitHub(GitHub):
    def __init__(self, total):
        super().__init__("t", "owner/repo")
        self.comments = [{"id": i} for i in range(1, total + 1)]  # oldest first, as GitHub stores them
        self.paths = []

    def get(self, path):
        self.paths.append(path)
        newest_first = list(reversed(self.comments))
        page = int(path.rsplit("page=", 1)[1])
        return newest_first[(page - 1) * 100:page * 100]


class ReviewCommentsTest(unittest.TestCase):
    def test_a_long_pull_request_keeps_the_newest_comments_oldest_first(self):
        gh = PagedGitHub(650)
        got = gh.review_comments(7, limit=500)
        self.assertEqual([c["id"] for c in got], list(range(151, 651)))
        self.assertIn("direction=desc", gh.paths[0])

    def test_a_short_pull_request_reads_one_page(self):
        gh = PagedGitHub(3)
        self.assertEqual([c["id"] for c in gh.review_comments(7)], [1, 2, 3])
        self.assertEqual(len(gh.paths), 1)


if __name__ == "__main__":
    unittest.main()
