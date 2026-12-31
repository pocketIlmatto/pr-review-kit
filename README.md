# pr-review-kit

An advisory second reviewer for your GitHub pull requests, run by **Gemini through the Antigravity CLI on your own
Mac or Linux machine**, signed in with your own Google AI plan. No API key, no cloud bill, no GitHub-hosted minutes.

When a pull request opens or gets a new push, GitHub queues a job; a self-hosted runner on your Mac (or in rootless
Podman on Linux) picks it up and asks `agy` to review the change. The result comes back as:

- one review with inline comments, each tagged P0 to P3 with a confidence, and
- a `gemini-review` check: green with no findings, grey (neutral) with findings, red only if the repository asks for
  that (`fail_on`).

If the machine is asleep the job waits in GitHub's queue (up to 24 hours) and nothing else is held up: the check is not
required unless you make it so. You can also register runners on more than one machine (Macs, Linux hosts, or a mix)
with the same `gemini` label: GitHub dispatches each job to whichever runner is online and idle.

```
PR opened or pushed ──> GitHub queues "gemini-review" ──> self-hosted runner (Mac user "reviewer", or Linux Podman)
                                                             │  reads the diff and the repo's rules (API, as text)
                                                             │  agy acp, in an empty folder, read-only profile
                                                             ▼
                              review with inline comments + gemini-review check on the PR
```

## Add it to a repository

1. Copy [`examples/gemini-review.yml`](examples/gemini-review.yml) to `.github/workflows/gemini-review.yml`, with
   the `uses:` line pinned to a commit of this kit.
2. Optionally copy [`examples/settings.yml`](examples/settings.yml) to `.github/gemini-review.yml` and set the
   repository's own rules (below).
3. Add a runner for the repository on your Mac (`mac/add-repo.sh OWNER/REPO`, see [the Mac setup](#the-mac-one-time))
   or on Linux in rootless Podman (`podman/add-repo.sh OWNER/REPO`, see
   [Linux in rootless Podman](#linux-in-rootless-podman)).

GitHub gives personal accounts runners per repository only (organizations get shared ones), so each host runs one
small runner per repository. Each idles at about 50 MB.

## Each repository's own rules

Like Codex reads `AGENTS.md`, the reviewer reads the repository's own rules, **always from the default branch**,
never from the pull request, so a pull request can't loosen the review it gets.

- **Guidelines files** (default `AGENTS.md`): their text goes into the prompt as the repository's review rules. A
  "Review guidelines" section that says what to flag as P1 works well.
- **`.github/gemini-review.yml`** (all optional):

| Key | Default | What it does |
|---|---|---|
| `guidelines` | `[AGENTS.md]` | Files the reviewer follows as this repository's rules |
| `instructions` | empty | Extra instructions, after the guidelines |
| `min_severity` | `P2` | Findings below this (P0 worst .. P3 nits) are not posted |
| `min_confidence` | `3` | Findings rated below this confidence (1 to 5) are not posted |
| `verify` | `true` | A second pass re-checks each finding against the whole file and drops false alarms |
| `skip_paths` | none | Globs of changed files to leave out (`docs/**`, `*.lock`) |
| `max_diff_lines` | `3000` | Larger pull requests are not reviewed |
| `min_diff_lines` | `0` | Smaller pull requests are skipped (the check says so); `0` reviews every one. A run by hand always reviews |
| `always_review_paths` | none | Globs of changed files that get a review however small the change (`.github/**`) |
| `model` | the runner's pick, else `gemini-4-neon-high` | Antigravity model id; leave it out to use the model picked when the runner was set up |
| `fail_on` | `never` | `P0`, `P1` or `P2` turns the check red on a finding that bad |
| `review_drafts` | `false` | Review draft pull requests too |
| `earlier_threads` | `true` | Show the reviewer its own earlier inline threads on the pull request, with their replies, so it doesn't repeat a finding that was fixed, answered or shown not to reproduce. Off when `fail_on` is set, so a finding left out as a repeat can't turn the check green |
| `after_close` | `comment` | If the pull request merges or closes while the review runs: `comment` lists the findings in one plain comment (no inline threads); `check` puts them on the check only |

The file is simple YAML (keys, values, lists, `|` blocks). A mistake in it shows on the check, by name. The check
always names the model that reviewed.

The check counts findings after verification and filtering. If none survive, the kit posts only the check.
“No problems found” means the reviewer returned an empty list. “No findings kept” means it proposed findings
but the kit dropped all of them. Open **Dropped findings** in the check or the workflow summary to see each
original severity, location, title, and reason, including the verifier’s explanation when available. Dropped
findings never open threads or count toward `fail_on`.

## The Mac, one time

You need: an Apple silicon or Intel Mac, `python3` 3.9 or newer (Apple's Command Line Tools give one:
`xcode-select --install`), and an Antigravity plan.

1. **Make a separate standard user**, for example `reviewer`: System Settings > Users & Groups > Add User, type
   Standard; or `sudo sysadminctl -addUser reviewer -fullName "PR reviewer" -password -`. Give it nothing else:
   no SSH keys, no `gh` login, no cloud folders. The review only ever has this user's rights.
2. **Log in as `reviewer`** (Fast User Switching from Control Center is fine) and open Terminal there.
3. **Install the Antigravity CLI** for this user following Google's instructions, run `agy` once, and **sign in**
   with your Google account. In your plan's settings, set AI credit overages to **Never** so a busy day can't cost
   money.
4. **Get the kit:** `git clone https://github.com/pocketIlmatto/pr-review-kit ~/pr-review-kit`
5. **Check:** `~/pr-review-kit/mac/doctor.sh` should end with "OK: agy answered and is signed in." (one tiny prompt).
6. **Add a runner per repository:** `~/pr-review-kit/mac/add-repo.sh OWNER/REPO`. It asks for a registration token:
   the repository's Settings > Actions > Runners > New self-hosted runner shows one (it lasts an hour), or run
   `gh api -X POST repos/OWNER/REPO/actions/runners/registration-token --jq .token` in **your own** account.
   It downloads GitHub's runner, checks its SHA-256, registers it with the label `gemini`, installs the job guard
   (below), lists the models your login offers and asks which to review with (Enter keeps `gemini-4-neon-high`),
   and starts it as a launchd service. Change the model later with `~/pr-review-kit/mac/set-model.sh OWNER/REPO`.
7. **Switch back** to your own account and leave `reviewer` logged in. The runners run while it is logged in; after
   a restart, log in to `reviewer` once again.

`mac/doctor.sh` shows each runner, whether it is running, and whether its guard is on.
`mac/remove-repo.sh OWNER/REPO` removes one (pass `--local` after a repository transfer or manual deletion on GitHub,
when deregistration returns 404).

**Administering `reviewer` from your admin account:** while `reviewer` is already logged in at the desktop, you can
open a shell inside its `Aqua` session (so `svc.sh` and `agy`'s login keychain work, without needing `reviewer`'s
password) with:

```bash
sudo launchctl asuser "$(id -u reviewer)" sudo -u reviewer -i
```

A plain `sudo -u reviewer -i` lands in the wrong launchd session on macOS and cannot reach `reviewer`'s login
keychain or LaunchAgents.

## Linux in rootless Podman

You need: Linux (`x86_64` or `arm64`), rootless `podman`, `curl`, `python3` 3.9 or newer, and an Antigravity plan.
No root or `sudo` is needed.

1. **Get the kit:** `git clone https://github.com/pocketIlmatto/pr-review-kit ~/pr-review-kit`
2. **Build the image and sign in once:** `~/pr-review-kit/podman/setup.sh`. It builds `localhost/pr-review-kit:latest`
   from [`podman/Containerfile`](podman/Containerfile), creates a persistent `prkit-agy-home` volume, and opens an
   interactive shell inside the container as the non-root `reviewer` user. Inside that shell, install `agy` (for
   example into `~/.local/bin/agy`), run `agy acp --login` (or `agy`) to sign in with your Google account, set AI
   credit overages to **Never** in your plan settings, and type `exit`.
3. **Check:** `~/pr-review-kit/podman/doctor.sh` should end with "OK: agy answered and is signed in."
4. **Add a runner per repository:** `~/pr-review-kit/podman/add-repo.sh OWNER/REPO`. It downloads and verifies
   GitHub's Linux runner into a per-repository volume (`prkit-runner-OWNER-REPO`), mounts the job-started guard
   read-only at `/hooks/job-started.sh`, asks which model to review with, and starts a hardened container
   (`--read-only`, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, non-root `reviewer` user) managed by
   `systemd --user` (or detached with `--restart=unless-stopped` if `systemd --user` isn't available).
5. **Keep it running when logged out (optional):** `loginctl enable-linger "$USER"`.

`podman/doctor.sh`, `podman/set-model.sh OWNER/REPO`, and `podman/remove-repo.sh OWNER/REPO [--local]` mirror the
Mac scripts. Make sure the repository's `.github/workflows/gemini-review.yml` uses `runs-on: [self-hosted, gemini]`
(without `macOS`) so Linux runners can pick up jobs alongside any Mac runners in your pool.

## Why it is safe to run on your machine

- **The workflow comes from the default branch.** It runs on `pull_request_target`, so a pull request can't change
  the workflow or the kit version that runs, and it skips forks, Dependabot and drafts.
- **No pull request code runs.** Nothing is checked out. The review reads the diff, title and description through
  the API as text and gives them to `agy` inside fences, marked as data; the prompt tells it to flag text that tries
  to steer it.
- **agy is boxed in** ([`prkit/agy.py`](prkit/agy.py), after OpenQodex's tested recipe): it runs over the Agent
  Client Protocol in a new, empty folder outside any git repository (so no `AGENTS.md`, `GEMINI.md` or `.agents/`
  can load), with a fresh settings folder holding one read-only profile (no shell, no subagents), an environment
  without the GitHub token, every permission request refused, and any tool call beyond reading inside its empty
  folder stops the run.
- **The runner only runs the review.** A job-started hook (`mac/job-started.sh`) fails every job that is not the
  review workflow, from the default branch, of the runner's own repository, before any step runs. So no other
  workflow, and no workflow a pull request adds, can use your Mac, even in a public repository.
- **A separate standard macOS user or rootless Podman container** holds only the `agy` login. On macOS, the runner
  runs under a standard user with no SSH keys, `gh` login or cloud folders; on Linux, each runner runs as a non-root
  user inside a read-only, capability-dropped rootless Podman container with its job guard mounted read-only. The
  GitHub token the job gets can only read the repository and write comments and checks, and expires with the job.

## When something goes wrong

The check says what happened, in its title:

| Check title | What to do |
|---|---|
| Antigravity is not signed in on the runner | Log in as `reviewer`, run `agy`, sign in, re-run the job. The job log shows agy's own error output and log (secrets taken out) and the macOS session the runner is in: a session other than `Aqua` means `reviewer` isn't logged in at the desktop, so agy may not reach its login keychain. `mac/doctor.sh` also flags a runner whose service starts it in a new security session (`SessionCreate`), which can't reach the keychain either; `mac/add-repo.sh` removes that setting |
| The Gemini plan's usage limit was reached | Wait for the quota window; re-run later |
| The model is not available to this login | Set `model` in `.github/gemini-review.yml` to one your plan has |
| agy is not installed for the runner's user | Install it as `reviewer`, or set the action's `agy-path` |
| Too large to review | Raise `max_diff_lines`, or skip generated files with `skip_paths` |

To review an open pull request again, run the workflow by hand (Actions > gemini-review > Run workflow, with its
number). Closed or merged pull requests are skipped. A pull request that merges while its review runs gets the
findings in one plain comment instead of inline threads (`after_close`).

## Terms

Google's Antigravity FAQ (December 2026) allows running the unmodified CLI headless, including from another tool,
on a personal plan; it does not allow lifting its sign-in tokens into other software, using it as a raw model proxy,
or sharing one plan between people. This kit runs the CLI itself, on your own Mac, for your own repositories.
Reviews share your plan's quota with your own Antigravity use.

## Security

Report problems privately: see [SECURITY.md](SECURITY.md).

## Development

Standard library only, Python 3.9+: `python3 -m unittest discover -s tests -t .`. The tests drive a stand-in agy
(`tests/fake_agy.py`) through the real protocol code. See [AGENTS.md](AGENTS.md) for the rules and
[NOTICE](NOTICE) for credits.
