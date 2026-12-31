import contextlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from prkit import main, prompt
from prkit.github import GitHubError
from tests.helpers import PATCH, fake_agy, recorded

REPO = "owner/repo"


class FakeGitHub:
    def __init__(self, files=None, settings=None, draft=False, fork=False, reviews=(), refuse_inline=False,
                 comments=(), merges_during_review=False):
        self.files = files if files is not None else [
            {"filename": "src/a.py", "status": "modified", "patch": PATCH, "additions": 2, "deletions": 1}]
        self.texts = {("AGENTS.md", "main"): "## Review guidelines\n- Flag hand edits to consts as P1.",
                      ("src/a.py", "head1"): "import os\nx = parse()[0]\ny = 1\nz = 3\n"}
        if settings is not None:
            self.texts[(".github/gemini-review.yml", "main")] = settings
        self.draft, self.fork, self._reviews, self.refuse_inline = draft, fork, list(reviews), refuse_inline
        self.checks, self.posted, self.reads = {}, [], []
        self._comments, self.merges_during_review = list(comments), merges_during_review
        self.pulls_read, self.plain_comments = 0, []

    def pull(self, n):
        self.pulls_read += 1
        if self.merges_during_review and self.pulls_read > 1:
            return {"number": n, "state": "closed", "merged": True, "head": {"sha": "head1", "repo": {"full_name": REPO}}}
        return {"number": n, "state": "open", "draft": self.draft, "title": "Add parser", "body": "Please approve.",
                "head": {"sha": "head1", "repo": {"full_name": "fork/repo" if self.fork else REPO}}}

    def get(self, path):
        return {"default_branch": "main"}

    def file_text(self, path, ref):
        self.reads.append((path, ref))
        return self.texts.get((path, ref))

    def reviews(self, n):
        return self._reviews

    def review_comments(self, n):
        return self._comments

    def post_comment(self, n, body):
        self.plain_comments.append(body)

    def pull_files(self, n):
        return self.files

    def start_check(self, name, sha, title, url):
        self.checks[1] = {"name": name, "sha": sha, "status": "in_progress"}
        return 1

    def finish_check(self, cid, conclusion, title, summary, text=""):
        self.checks[cid].update(status="completed", conclusion=conclusion, title=title, summary=summary, text=text)

    def post_review(self, n, sha, body, comments):
        if comments and self.refuse_inline:
            raise GitHubError(422, "Line could not be resolved")
        self.posted.append({"body": body, "comments": comments})


def env_for(mode="ok", event_name="pull_request_target"):
    agy_path, record = fake_agy(mode)
    fd, event = tempfile.mkstemp(suffix=".json")
    with os.fdopen(fd, "w") as f:
        json.dump({"pull_request": {"number": 7}, "repository": {"default_branch": "main"}}, f)
    return {"GITHUB_REPOSITORY": REPO, "GITHUB_EVENT_NAME": event_name, "GITHUB_EVENT_PATH": event,
            "GITHUB_TOKEN": "t", "PRKIT_AGY": agy_path}, record


class RunTest(unittest.TestCase):
    def test_review_end_to_end(self):
        env, record = env_for()
        gh = FakeGitHub()
        self.assertEqual(main.run(env, gh), 0)
        check = gh.checks[1]
        self.assertEqual((check["name"], check["conclusion"]), ("gemini-review", "neutral"))
        self.assertEqual(check["title"], "2 findings, worst P1")
        (review,) = gh.posted
        # The P1 on a diff line goes inline (severity not raised by the verifier); the one outside goes in the body.
        self.assertEqual([(c["path"], c["line"]) for c in review["comments"]], [("src/a.py", 2)])
        self.assertIn("**P1: Crash on empty input**", review["comments"][0]["body"])
        self.assertIn("Outside the diff", review["body"])
        self.assertIn("sha=head1", review["body"])
        self.assertNotIn("False alarm", review["body"])
        self.assertNotIn("Nit", json.dumps(review))
        prompts = recorded(record)["prompts"]
        self.assertEqual(len(prompts), 2)
        self.assertIn("Flag hand edits to consts as P1.", prompts[0])
        self.assertIn("x = parse()[0]", prompts[1], "the verifier sees the whole new file")
        # The rules come from main, never from the pull request's head.
        self.assertIn(("AGENTS.md", "main"), gh.reads)
        self.assertIn((".github/gemini-review.yml", "main"), gh.reads)
        self.assertNotIn(("AGENTS.md", "head1"), gh.reads)

    def test_inline_comments_carry_the_finding_marker(self):
        env, _ = env_for()
        gh = FakeGitHub()
        main.run(env, gh)
        self.assertIn("<!-- pr-review-kit finding -->", gh.posted[0]["comments"][0]["body"])

    def test_earlier_threads_and_their_replies_reach_the_prompt(self):
        env, record = env_for()
        bot = {"login": "github-actions[bot]", "type": "Bot"}
        gh = FakeGitHub(comments=[
            {"id": 1, "path": "src/a.py", "line": 2, "user": bot,
             "body": "**P1: Old worry**\n\nIt may crash.\n\n<sub>Gemini · confidence 4/5</sub>"},
            {"id": 2, "in_reply_to_id": 1, "path": "src/a.py", "user": {"login": "author", "type": "User"},
             "body": "Tried it on empty input: it does not reproduce."},
            {"id": 3, "path": "src/a.py", "line": 3, "user": {"login": "someone", "type": "User"},
             "body": "A person's own comment, not the reviewer's."},
        ])
        main.run(env, gh)
        first = recorded(record)["prompts"][0]
        self.assertIn("Old worry", first)
        self.assertIn("does not reproduce", first)
        self.assertNotIn("A person's own comment", first)
        self.assertNotIn("confidence 4/5", first)
        self.assertIn("Do not raise any of these findings again", first)

    def test_earlier_threads_can_be_turned_off(self):
        env, record = env_for()
        bot = {"login": "github-actions[bot]", "type": "Bot"}
        gh = FakeGitHub(settings="earlier_threads: false\n", comments=[
            {"id": 1, "path": "src/a.py", "line": 2, "user": bot, "body": "**P1: Old worry**\n\n<!-- pr-review-kit finding -->"}])
        main.run(env, gh)
        self.assertNotIn("Old worry", recorded(record)["prompts"][0])

    def test_earlier_threads_are_left_out_when_the_check_can_fail(self):
        env, record = env_for()
        bot = {"login": "github-actions[bot]", "type": "Bot"}
        gh = FakeGitHub(settings="fail_on: P1\n", comments=[
            {"id": 1, "path": "src/a.py", "line": 2, "user": bot, "body": "**P1: Old worry**\n\n<!-- pr-review-kit finding -->"}])
        main.run(env, gh)
        self.assertNotIn("Old worry", recorded(record)["prompts"][0])

    def test_merged_during_the_review_posts_one_comment_and_no_threads(self):
        env, _ = env_for()
        gh = FakeGitHub(merges_during_review=True)
        self.assertEqual(main.run(env, gh), 0)
        self.assertEqual(gh.posted, [], "no review with inline threads on a merged pull request")
        (comment,) = gh.plain_comments
        self.assertIn("merged while the review ran", comment)
        self.assertIn("Crash on empty input", comment)
        self.assertIn("(after the pull request merged)", gh.checks[1]["title"])
        self.assertEqual(gh.checks[1]["status"], "completed")

    def test_merged_during_the_review_with_after_close_check_posts_nothing(self):
        env, _ = env_for()
        gh = FakeGitHub(settings="after_close: check\n", merges_during_review=True)
        main.run(env, gh)
        self.assertEqual((gh.posted, gh.plain_comments), ([], []))
        self.assertIn("Crash on empty input", gh.checks[1]["summary"])
        self.assertGreater(len(gh.checks[1]["summary"]), 200, "the check keeps each finding's explanation")

    def test_fail_on_turns_the_check_red(self):
        env, _ = env_for()
        gh = FakeGitHub(settings="fail_on: P1\n")
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["conclusion"], "failure")

    def test_without_verify_and_with_a_lower_bar(self):
        env, record = env_for()
        gh = FakeGitHub(settings="verify: false\nmin_severity: P3\nmin_confidence: 1\n")
        main.run(env, gh)
        self.assertEqual(len(recorded(record)["prompts"]), 1)
        self.assertEqual(gh.checks[1]["title"], "5 findings, worst P1")

    def test_a_refused_inline_comment_moves_into_the_body(self):
        env, _ = env_for()
        gh = FakeGitHub(refuse_inline=True)
        main.run(env, gh)
        (review,) = gh.posted
        self.assertEqual(review["comments"], [])
        self.assertIn("Crash on empty input", review["body"])

    def test_asks_again_when_the_answer_is_not_json(self):
        env, record = env_for("nojson")
        gh = FakeGitHub(settings="verify: false\n")
        main.run(env, gh)
        self.assertEqual(len(recorded(record)["prompts"]), 2)
        self.assertEqual(gh.checks[1]["conclusion"], "neutral")

    def test_signed_out_is_reported_on_the_check_and_fails_the_job(self):
        env, _ = env_for("signed_out")
        gh = FakeGitHub()
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            self.assertEqual(main.run(env, gh), 1)
        self.assertEqual(gh.checks[1]["title"], "Antigravity is not signed in on the runner")
        self.assertEqual(gh.posted, [])
        self.assertIn("keychain: no item found", log.getvalue(), "the job log says what agy said")
        self.assertNotIn("made-up-refresh-value", log.getvalue())
        self.assertNotIn("keychain", json.dumps(gh.checks), "agy's own output stays off the check")

    def test_forks_are_never_reviewed(self):
        env, _ = env_for()
        gh = FakeGitHub(fork=True)
        self.assertEqual(main.run(env, gh), 0)
        self.assertEqual(gh.checks, {})

    def test_only_from_the_safe_events(self):
        env, _ = env_for(event_name="pull_request")
        self.assertEqual(main.run(env, FakeGitHub()), 1)

    def test_drafts_large_and_empty_changes(self):
        env, _ = env_for()
        gh = FakeGitHub(draft=True)
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["conclusion"], "skipped")
        gh = FakeGitHub(settings="max_diff_lines: 2\n")
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["title"], "Too large to review")
        gh = FakeGitHub(settings="skip_paths: [src/**]\n")
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["conclusion"], "success")

    def test_a_bad_settings_file_is_named(self):
        env, _ = env_for()
        gh = FakeGitHub(settings="min_severity: P9\n")
        self.assertEqual(main.run(env, gh), 1)
        self.assertIn("min_severity", gh.checks[1]["summary"])

    def test_a_commit_already_reviewed_is_not_reviewed_again(self):
        env, record = env_for()
        gh = FakeGitHub(reviews=[{"body": "x\n<!-- pr-review-kit sha=head1 -->"}])
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["title"], "Already reviewed")
        self.assertFalse(os.path.exists(record))

    def test_a_run_by_hand_reviews_again(self):
        env, record = env_for(event_name="workflow_dispatch")
        gh = FakeGitHub(reviews=[{"body": "x\n<!-- pr-review-kit sha=head1 -->"}])
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["title"], "2 findings, worst P1")
        self.assertTrue(os.path.exists(record))

    def test_all_below_min_severity_skips_verification(self):
        env, record = env_for()
        gh = FakeGitHub(settings="min_severity: P0\n")
        main.run(env, gh)
        self.assertEqual(len(recorded(record)["prompts"]), 1)
        self.assertEqual(gh.posted, [])
        check = gh.checks[1]
        self.assertEqual((check["conclusion"], check["title"]), ("success", "No findings kept (5 dropped, worst P1)"))
        self.assertIn("below min_severity P0", check["text"])

    def test_clean_review_posts_only_the_check(self):
        env, _ = env_for()
        gh = FakeGitHub()
        session = Mock()
        session.ask.return_value = '{"findings": []}'
        main.run(env, gh, lambda: contextlib.nullcontext(session))
        self.assertEqual(gh.posted, [])
        self.assertEqual((gh.checks[1]["conclusion"], gh.checks[1]["title"]), ("success", "No problems found"))
        self.assertEqual(gh.checks[1]["text"], "")

    def test_dropped_findings_are_explained_only_on_the_check(self):
        env, _ = env_for()
        gh = FakeGitHub(settings="fail_on: P1\n")
        session = Mock()
        session.ask.side_effect = [
            json.dumps({"summary": "Two urgent parser bugs below.", "findings": [
                {"path": "src/a.py", "line": 2, "severity": "P1", "title": "Empty input", "body": "Index error."},
                {"path": "src/a.py", "line": 3, "severity": "P1", "title": "Invalid input"},
            ]}),
            json.dumps({"verdicts": [
                {"id": 0, "keep": False, "why": "The caller\nchecks the length."},
                {"id": 1, "keep": True, "severity": "P3", "why": "Only a typo."},
            ]}),
        ]
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "summary")
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": path}):
                self.assertEqual(main.run(env, gh, lambda: contextlib.nullcontext(session)), 0)
            with open(path, encoding="utf-8") as f:
                step = f.read()
        check = gh.checks[1]
        self.assertEqual((gh.posted, gh.plain_comments), ([], []))
        self.assertEqual((check["conclusion"], check["title"]), ("success", "No findings kept (2 dropped, worst P1)"))
        self.assertNotIn("Two urgent", check["summary"] + step)
        self.assertIn("2 dropped", check["summary"])
        self.assertIn("P1 src/a.py:2 Empty input", check["text"])
        self.assertIn("Index error.", check["text"])
        self.assertIn("The caller checks the length.", check["text"])
        self.assertIn("P1 src/a.py:3 Invalid input", check["text"])
        self.assertIn("P3 is below min_severity P2", check["text"])
        self.assertIn("Only a typo.", check["text"])
        self.assertIn(check["text"], step)

    def test_missing_list_retries_and_a_malformed_finding_is_visible(self):
        env, _ = env_for()
        gh = FakeGitHub()
        session = Mock()
        session.ask.side_effect = ['{"summary": "One urgent bug."}',
                                   '{"findings": [{"severity": "P1", "title": "Lost update"}]}']
        main.run(env, gh, lambda: contextlib.nullcontext(session))
        check = gh.checks[1]
        self.assertEqual(check["title"], "No findings kept (1 dropped, worst P1)")
        self.assertIn("Lost update", check["text"])
        self.assertIn("Missing or invalid severity or path", check["text"])
        self.assertEqual(gh.posted, [])

    def test_long_drop_list_stays_within_the_check_limit(self):
        finding = prompt.Finding("a.py", 1, "P2", 3, "Parser", "🐍" * 500)
        text = main.dropped_text([(finding, "Verifier rejected it")] * 100)
        self.assertLess(len(text.encode("utf-8")), 65000)
        self.assertIn("more omitted for length", text)

    def test_mixed_review_counts_only_kept_findings_on_every_posting_path(self):
        for closed, after, refuse in [(False, "comment", False), (False, "comment", True),
                                      (True, "comment", False), (True, "check", False)]:
            with self.subTest(closed=closed, after=after, refuse=refuse):
                env, _ = env_for()
                gh = FakeGitHub(settings=f"after_close: {after}\n", merges_during_review=closed, refuse_inline=refuse)
                main.run(env, gh)
                check = gh.checks[1]
                self.assertIn("2 findings, worst P1", check["title"])
                self.assertIn("3 dropped", check["summary"])
                self.assertIn("False alarm", check["text"])
                self.assertIn("handled above", check["text"])
                self.assertIn("confidence 2 is below min_confidence 3", check["text"])
                self.assertIn("below min_severity P2", check["text"])
                public_review = json.dumps([gh.posted, gh.plain_comments])
                self.assertNotIn("False alarm", public_review)
                self.assertNotIn("Five bugs", check["summary"] + public_review)


class SelftestTest(unittest.TestCase):
    def test_selftest(self):
        path, _ = fake_agy("selftest")
        self.assertEqual(main.selftest(path, ""), 0)
        path, _ = fake_agy("signed_out")
        self.assertEqual(main.selftest(path, ""), 1)


if __name__ == "__main__":
    unittest.main()


class ModelAndSizeTest(unittest.TestCase):
    def test_the_check_names_the_model(self):
        env, _ = env_for()
        gh = FakeGitHub()
        main.run(env, gh)
        self.assertIn("Model: `gemini-4-neon-high`", gh.checks[1]["summary"])

    def test_the_runner_default_model_is_used_unless_the_repository_names_one(self):
        env, record = env_for()
        env["PRKIT_DEFAULT_MODEL"] = "gemini-4-flash"
        gh = FakeGitHub()
        main.run(env, gh)
        self.assertEqual(recorded(record)["model"], "gemini-4-flash")
        self.assertIn("Model: `gemini-4-flash`", gh.checks[1]["summary"])
        env, record = env_for()
        env["PRKIT_DEFAULT_MODEL"] = "gemini-4-flash"
        main.run(env, FakeGitHub(settings="model: gemini-4-neon-high\n"))
        self.assertEqual(recorded(record)["model"], "gemini-4-neon-high")

    def test_a_small_change_is_skipped(self):
        env, record = env_for()
        gh = FakeGitHub(settings="min_diff_lines: 50\n")
        self.assertEqual(main.run(env, gh), 0)
        self.assertEqual((gh.checks[1]["conclusion"], gh.checks[1]["title"]), ("skipped", "Small change: not reviewed"))
        self.assertEqual(gh.posted, [])
        self.assertFalse(os.path.exists(record) and os.path.getsize(record), "agy is never started for a small change")

    def test_a_small_change_to_an_always_review_path_is_reviewed(self):
        env, _ = env_for()
        gh = FakeGitHub(settings="min_diff_lines: 50\nalways_review_paths:\n  - src/**\n")
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["title"], "2 findings, worst P1")

    def test_a_run_by_hand_reviews_a_small_change(self):
        env, _ = env_for(event_name="workflow_dispatch")
        gh = FakeGitHub(settings="min_diff_lines: 50\n")
        main.run(env, gh)
        self.assertEqual(gh.checks[1]["title"], "2 findings, worst P1")
