"""Tests for the Mac and Linux Podman runner scripts and job-started guard."""

import os
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class ShellSyntaxTest(unittest.TestCase):
    def test_all_mac_and_podman_scripts_parse_with_bash(self):
        for folder in ("mac", "podman"):
            dirpath = os.path.join(ROOT, folder)
            for name in sorted(os.listdir(dirpath)):
                if not name.endswith(".sh"):
                    continue
                path = os.path.join(dirpath, name)
                res = subprocess.run(["bash", "-n", path], capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0, f"bash -n failed for {folder}/{name}: {res.stderr}")


class JobStartedGuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hook = os.path.join(self.tmp.name, "hook.sh")
        rendered = (
            read("mac", "job-started.sh")
            .replace("__REPO__", "MyOrg/MyRepo")
            .replace("__WORKFLOW__", "gemini-review.yml")
            .replace("__BRANCH__", "main")
        )
        with open(self.hook, "w", encoding="utf-8") as f:
            f.write(rendered)
        os.chmod(self.hook, 0o500)

    def tearDown(self):
        self.tmp.cleanup()

    def run_hook(self, repo, event, workflow_ref):
        env = {"PATH": "/usr/bin:/bin"}
        if repo is not None:
            env["GITHUB_REPOSITORY"] = repo
        if event is not None:
            env["GITHUB_EVENT_NAME"] = event
        if workflow_ref is not None:
            env["GITHUB_WORKFLOW_REF"] = workflow_ref
        return subprocess.run([self.hook], env=env, capture_output=True, text=True, check=False)

    def test_allows_exact_and_case_insensitive_repo_names(self):
        for repo in ("MyOrg/MyRepo", "myorg/myrepo", "MYORG/MYREPO"):
            for event in ("pull_request_target", "workflow_dispatch"):
                ref = f"{repo}/.github/workflows/gemini-review.yml@refs/heads/main"
                res = self.run_hook(repo, event, ref)
                self.assertEqual(res.returncode, 0, f"expected allow for {repo} {event}: {res.stderr}")

    def test_allows_mixed_case_between_repo_and_workflow_ref(self):
        res = self.run_hook(
            "myorg/myrepo",
            "pull_request_target",
            "MyOrg/MyRepo/.github/workflows/gemini-review.yml@refs/heads/main",
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_refuses_wrong_repo_event_workflow_branch_or_injection(self):
        bad_cases = [
            ("other/repo", "pull_request_target", "other/repo/.github/workflows/gemini-review.yml@refs/heads/main"),
            ("myorg/myrepo", "pull_request", "myorg/myrepo/.github/workflows/gemini-review.yml@refs/heads/main"),
            ("myorg/myrepo", "push", "myorg/myrepo/.github/workflows/gemini-review.yml@refs/heads/main"),
            ("myorg/myrepo", "pull_request_target", "myorg/myrepo/.github/workflows/other.yml@refs/heads/main"),
            ("myorg/myrepo", "pull_request_target", "myorg/myrepo/.github/workflows/gemini-review.yml@refs/heads/Main"),
            ("myorg/myrepo", "pull_request_target", "myorg/myrepo/.github/workflows/gemini-review.yml@refs/heads/feat"),
            ("myorg/myrepo", "pull_request_target", "evil/myorg/myrepo/.github/workflows/gemini-review.yml@refs/heads/main"),
            ("myorg/myrepo", "pull_request_target", "myorg/myrepo/.github/workflows/gemini-review.yml@refs/heads/main@extra"),
            (None, "pull_request_target", "myorg/myrepo/.github/workflows/gemini-review.yml@refs/heads/main"),
            ("myorg/myrepo", "pull_request_target", None),
        ]
        for repo, event, ref in bad_cases:
            res = self.run_hook(repo, event, ref)
            self.assertNotEqual(res.returncode, 0, f"should refuse {(repo, event, ref)}")
            self.assertIn("refuses the job", res.stderr)


class RemoveRepoScriptTest(unittest.TestCase):
    def _make_fake_mac_runner(self, home, slug, config_exit=0):
        runner_dir = os.path.join(home, "actions-runners", slug)
        hooks_dir = os.path.join(home, "actions-runners", "hooks")
        launch_dir = os.path.join(home, "Library", "LaunchAgents")
        os.makedirs(runner_dir)
        os.makedirs(hooks_dir)
        os.makedirs(launch_dir)
        plist = os.path.join(launch_dir, f"actions.runner.{slug}.host-gemini-repo.plist")
        with open(plist, "w", encoding="utf-8") as f:
            f.write("<plist/>")
        with open(os.path.join(runner_dir, ".service"), "w", encoding="utf-8") as f:
            f.write(plist + "\n")
        hook = os.path.join(hooks_dir, f"{slug}.sh")
        with open(hook, "w", encoding="utf-8") as f:
            f.write("#!/bin/bash\nexit 0\n")
        for script_name, code in (("svc.sh", 0), ("config.sh", config_exit)):
            p = os.path.join(runner_dir, script_name)
            with open(p, "w", encoding="utf-8") as f:
                f.write(f"#!/bin/bash\nexit {code}\n")
            os.chmod(p, 0o700)
        return runner_dir, hook, plist

    def test_mac_remove_local_cleans_up_without_token(self):
        with tempfile.TemporaryDirectory() as home:
            runner_dir, hook, plist = self._make_fake_mac_runner(home, "OldOrg-MyRepo", config_exit=99)
            env = {"HOME": home, "PATH": "/usr/bin:/bin"}
            res = subprocess.run(
                [os.path.join(ROOT, "mac", "remove-repo.sh"), "OldOrg/MyRepo", "--local"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(os.path.exists(runner_dir))
            self.assertFalse(os.path.exists(hook))
            self.assertFalse(os.path.exists(plist))

    def test_mac_remove_suggests_local_when_github_deregistration_fails(self):
        with tempfile.TemporaryDirectory() as home:
            runner_dir, hook, _ = self._make_fake_mac_runner(home, "OldOrg-MyRepo", config_exit=1)
            env = {"HOME": home, "PATH": "/usr/bin:/bin"}
            res = subprocess.run(
                [os.path.join(ROOT, "mac", "remove-repo.sh"), "OldOrg/MyRepo"],
                input="fake-token\n",
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("--local", res.stderr)
            self.assertTrue(os.path.exists(runner_dir))
            self.assertTrue(os.path.exists(hook))


class PodmanSetupTest(unittest.TestCase):
    def test_containerfile_and_scripts_keep_hardening_invariants(self):
        cf = read("podman", "Containerfile")
        self.assertIn("USER reviewer", cf)
        self.assertNotIn("RUNNER_ALLOW_RUNASROOT", cf)
        self.assertIn("AGY_ACP_FORCE_FILE_STORAGE=1", cf)

        common = read("podman", "_common.sh")
        for flag in ("--cap-drop=ALL", "--security-opt=no-new-privileges:true", "--read-only", "/hooks/job-started.sh"):
            self.assertIn(flag, common)

        add = read("podman", "add-repo.sh")
        self.assertIn("sha256sum -c -", add)
        self.assertIn("mac/job-started.sh", add)
        self.assertIn("ACTIONS_RUNNER_HOOK_JOB_STARTED=/hooks/job-started.sh", add)
        self.assertNotIn("RUNNER_ALLOW_RUNASROOT", add)

    def test_podman_remove_local_cleans_up_state_and_unit(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = os.path.join(tmp, "bin")
            data_dir = os.path.join(tmp, "data")
            cfg_dir = os.path.join(tmp, "cfg")
            os.makedirs(bindir)
            sdir = os.path.join(data_dir, "pr-review-kit", "runners", "OldOrg-MyRepo")
            unit_dir = os.path.join(cfg_dir, "systemd", "user")
            os.makedirs(sdir)
            os.makedirs(unit_dir)
            with open(os.path.join(sdir, "runner.env"), "w", encoding="utf-8") as f:
                f.write("ACTIONS_RUNNER_HOOK_JOB_STARTED=/hooks/job-started.sh\n")
            unit = os.path.join(unit_dir, "prkit-runner-OldOrg-MyRepo.service")
            with open(unit, "w", encoding="utf-8") as f:
                f.write("[Unit]\n")

            fake_podman = os.path.join(bindir, "podman")
            log_file = os.path.join(tmp, "podman.log")
            with open(fake_podman, "w", encoding="utf-8") as f:
                f.write(f'#!/bin/bash\necho "$@" >> "{log_file}"\nexit 0\n')
            os.chmod(fake_podman, stat.S_IRWXU)

            env = {
                "HOME": tmp,
                "XDG_DATA_HOME": data_dir,
                "XDG_CONFIG_HOME": cfg_dir,
                "PRKIT_PODMAN": fake_podman,
                "PATH": f"{bindir}:/usr/bin:/bin",
            }
            res = subprocess.run(
                [os.path.join(ROOT, "podman", "remove-repo.sh"), "OldOrg/MyRepo", "--local"],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertFalse(os.path.exists(sdir))
            self.assertFalse(os.path.exists(unit))
            with open(log_file, encoding="utf-8") as f:
                calls = f.read()
            self.assertIn("volume rm -f prkit-runner-OldOrg-MyRepo", calls)


if __name__ == "__main__":
    unittest.main()
