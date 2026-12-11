import os
import time
import unittest

from prkit import agy
from tests.helpers import fake_agy, recorded


def session(mode, model=""):
    path, record = fake_agy(mode)
    return agy.Session(path, model, time.monotonic() + 60), record


class AgySessionTest(unittest.TestCase):
    def test_runs_in_an_empty_folder_with_a_bare_profile_and_no_job_secrets(self):
        os.environ["GITHUB_TOKEN"] = "ghs_secret"
        try:
            s, record = session("selftest")
            with s:
                self.assertEqual(s.ask("hi"), '{"ok": true}')
                base = s.base
        finally:
            del os.environ["GITHUB_TOKEN"]
        seen = recorded(record)
        self.assertEqual(seen["cwd_entries"], [])
        self.assertEqual(seen["args"][0], "acp")
        self.assertIn("--gemini-dir", seen["args"])
        self.assertNotIn("GITHUB_TOKEN", seen["env"])
        self.assertEqual(seen["env"]["AGY_CLI_DISABLE_AUTO_UPDATE"], "true")
        self.assertEqual(seen["initialize"]["clientCapabilities"],
                         {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False})
        self.assertEqual(seen["model"], agy.DEFAULT_MODEL)
        self.assertFalse(os.path.exists(base), "the session's folder is removed")

    def test_user_and_home_are_filled_in_when_launchd_leaves_them_out(self):
        import pwd
        me = pwd.getpwuid(os.getuid())
        env = agy.build_env("/opt/agy/bin/agy", "/tmp/h", base={"PATH": "/x", "GITHUB_TOKEN": "t"})
        self.assertEqual((env["USER"], env["LOGNAME"], env["HOME"]), (me.pw_name, me.pw_name, me.pw_dir))
        self.assertNotIn("GITHUB_TOKEN", env)
        env = agy.build_env("/opt/agy/bin/agy", "/tmp/h", base={"USER": "someone", "HOME": "/h"})
        self.assertEqual((env["USER"], env["HOME"]), ("someone", "/h"))

    def test_signed_out(self):
        s, _ = session("signed_out")
        with self.assertRaises(agy.AgyError) as e:
            s.__enter__()
        self.assertEqual(e.exception.kind, "signed-out")
        detail = e.exception.detail
        self.assertIn("keychain: no item found", detail)
        self.assertIn("auth: credentials not found", detail)
        self.assertNotIn("made-up-refresh-value", detail)
        self.assertNotIn("abcdef", detail)

    def test_redact(self):
        self.assertEqual(agy.redact("x Authorization: Bearer abc y"), "x Authorization: [redacted]")
        self.assertEqual(agy.redact("Authorization: Basic dXNlcjpwYXNz"), "Authorization: [redacted]")
        self.assertEqual(agy.redact('{"password": "two words"}'), '{"password": [redacted]')
        self.assertEqual(agy.redact("Cookie: a=1; b=2\nnext"), "Cookie: [redacted]\nnext")
        self.assertEqual(agy.redact("sent bearer abc def"), "sent bearer [redacted]")
        self.assertEqual(agy.redact("got ya29.a0Made-Up_value ok"), "got [redacted] ok")
        self.assertEqual(agy.redact("k " + "A" * 40), "k [redacted]")
        self.assertEqual(agy.redact("no item found in keychain"), "no item found in keychain")

    def test_listing_models_picks_none(self):
        s, record = session("selftest")
        s.model = None
        with s:
            self.assertEqual(s.offered, ["gemini-4-neon-high", "gemini-4-flash"])
        self.assertNotIn("model", recorded(record))

    def test_a_model_the_login_lacks(self):
        s, _ = session("selftest", model="gemini-9")
        with self.assertRaises(agy.AgyError) as e:
            s.__enter__()
        self.assertEqual(e.exception.kind, "model")

    def test_a_tool_it_was_not_given_stops_it(self):
        for mode in ("bad_tool", "read_outside"):
            with self.subTest(mode=mode):
                s, _ = session(mode)
                with s, self.assertRaises(agy.AgyError) as e:
                    s.ask("review")
                self.assertEqual(e.exception.kind, "breach")

    def test_permission_requests_are_refused(self):
        s, record = session("permission")
        with s:
            s.ask("review")
        answer = recorded(record)["answers"][0]
        self.assertEqual(answer["result"], {"outcome": {"outcome": "selected", "optionId": "no"}})

    def test_quota_on_its_error_output(self):
        s, _ = session("quota")
        with s, self.assertRaises(agy.AgyError) as e:
            s.ask("review")
        self.assertEqual(e.exception.kind, "quota")

    def test_check_tool_call(self):
        work = "/tmp/w"
        self.assertIsNone(agy.check_tool_call(work, "finish", {}))
        self.assertIsNone(agy.check_tool_call(work, "read_file", {"args": {"Path": "a.txt"}}))
        self.assertIsNotNone(agy.check_tool_call(work, "read_file", {"args": {"Path": "../x"}}))
        self.assertIsNotNone(agy.check_tool_call(work, "read_file", {"args": {"Path": "a"}, "locations": [{"path": "/etc"}]}))
        self.assertIsNotNone(agy.check_tool_call(work, None, {}))


if __name__ == "__main__":
    unittest.main()
