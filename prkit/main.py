"""Reviews one pull request with Antigravity and posts the result: a review with inline comments and a check.

Run by the kit's action on a self-hosted runner, from a `pull_request_target` workflow. It reads everything about
the pull request through the API as data and never checks out or runs the pull request's code. The repository's
rules (its guidelines files and settings file) are read from its default branch, never from the pull request, so a
pull request can't loosen its own review.

    python3 -m prkit.main             # in the action
    python3 -m prkit.main --selftest  # on the Mac: is agy installed and signed in for this user?
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import sys
import time

from . import agy, diff, prompt
from .github import GitHub, GitHubError
from .settings import SettingsError, load, severity_rank

MARKER = "<!-- pr-review-kit"
EXTRA_PATH = ["~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin", "~/.antigravity/bin"]


class Stop(Exception):
    """The job was cancelled (a newer push, or by hand)."""


def find_agy(given: str = "") -> str | None:
    if given:
        return given if os.path.isfile(given) and os.access(given, os.X_OK) else None
    path = os.pathsep.join([os.environ.get("PATH", "")] + [os.path.expanduser(p) for p in EXTRA_PATH])
    return shutil.which("agy", path=path)


def comment_body(f: prompt.Finding, reviewer: str) -> str:
    return (f"**{f.severity}: {f.title}**\n\n{f.body}\n\n<sub>{reviewer} · confidence {f.confidence}/5</sub>\n"
            f"{prompt.FINDING_MARKER}")


def place(findings: list, the_diff: diff.Diff):
    """(inline comments, findings that point outside the diff)."""
    ok = the_diff.commentable()
    inline, other = [], []
    for f in findings:
        path = f.path
        if path not in ok and path.startswith("b/") and path[2:] in ok:
            path = f.path = path[2:]
        if path in ok and f.line in ok[path]:
            inline.append(f)
        else:
            other.append(f)
    return inline, other


def review_text(inline: list, other: list, head_sha: str, reviewer: str, model: str,
                notes: list, closed: str = "") -> str:
    lines = [f"### {reviewer} review (advisory)", ""]
    if closed:
        lines += [f"This pull request {closed} while the review ran, so the findings are listed here rather than as "
                  "threads on the code. Fix any that matter in a new pull request.", ""]
    total = len(inline) + len(other)
    counts = {}
    for f in inline + other:
        counts[f.severity] = counts.get(f.severity, 0) + 1
    if total:
        lines.append(f"{total} finding{'s' if total != 1 else ''}: " + ", ".join(f"{n} {s}" for s, n in sorted(counts.items())) + ".")
    if other:
        lines += ["", "Findings:" if closed else "Findings on lines outside the diff:"]
        for f in other:
            where = f"`{f.path}`" + (f" line {f.line}" if f.line else "")
            lines.append(f"- **{f.severity}: {f.title}** ({where}): {f.body}")
    if notes:
        lines += ["", "Not reviewed: " + "; ".join(notes) + "."]
    lines += ["", f"<sub>{model} via Antigravity CLI on a self-hosted runner, commit {head_sha[:7]}. "
                  "Advisory: it does not approve or block.</sub>", f"{MARKER} sha={head_sha} -->"]
    return "\n".join(lines)


def dropped_text(dropped: list) -> str:
    """Keep untrusted text on one indented code line per finding, within the check's byte limit."""
    if not dropped:
        return ""

    def short(value: str, limit: int) -> str:
        line = " ".join(value.split())
        return line if len(line) <= limit else line[:limit - 1] + "…"

    lines = ["### Dropped findings", ""]
    size = 0
    for i, (f, reason) in enumerate(dropped):
        where = short(f.path, 250) + (f":{f.line}" if f.line else "")
        line = f"    {f.original_severity} {where} {short(f.title, 200)}"
        if f.body:
            line += " — " + short(f.body, 240)
        line += " — " + reason
        if f.why:
            line += ". " + short(f.why, 400)
        size += len(line.encode("utf-8")) + 1
        if size > 64000:
            lines += ["", f"{len(dropped) - i} more omitted for length."]
            break
        lines.append(line)
    return "\n".join(lines)


def conclusion_for(findings: list, fail_on: str) -> str:
    if fail_on != "never" and any(severity_rank(f.severity) <= severity_rank(fail_on) for f in findings):
        return "failure"
    return "neutral" if findings else "success"


def write_summary(text: str) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def pr_number(event: dict) -> int:
    given = os.environ.get("PRKIT_PR", "").strip()
    if given:
        return int(given)
    return int(event["pull_request"]["number"])


def run(env: dict, gh: GitHub | None = None, session_factory=None) -> int:
    repo = env["GITHUB_REPOSITORY"]
    event_name = env.get("GITHUB_EVENT_NAME", "")
    if event_name not in ("pull_request_target", "workflow_dispatch"):
        print(f"pr-review-kit runs only from pull_request_target or workflow_dispatch, not {event_name or 'nothing'}.")
        return 1
    with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
        event = json.load(f)
    gh = gh or GitHub(env["GITHUB_TOKEN"], repo, env.get("GITHUB_API_URL", "https://api.github.com"))
    number = pr_number(event)
    check_name = env.get("PRKIT_CHECK_NAME") or "gemini-review"
    reviewer = env.get("PRKIT_REVIEWER_NAME") or "Gemini"
    run_url = None
    if env.get("GITHUB_RUN_ID"):
        run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{env['GITHUB_RUN_ID']}"

    pull = gh.pull(number)
    head_sha = pull["head"]["sha"]
    head_repo = ((pull.get("head") or {}).get("repo") or {}).get("full_name") or ""
    if head_repo.lower() != repo.lower():
        print("Not reviewing a pull request from a fork.")
        return 0
    if pull.get("state") != "open":
        print("The pull request is closed.")
        return 0
    default_branch = (event.get("repository") or {}).get("default_branch") or gh.get(f"/repos/{repo}")["default_branch"]

    check_id = gh.start_check(check_name, head_sha, f"{reviewer} is reviewing", run_url)

    used = {"model": ""}

    def finish(conclusion: str, title: str, summary: str, code: int = 0, *, details: str = "") -> int:
        if used["model"]:
            summary += f"\n\nModel: `{used['model']}` (Antigravity CLI)."
        gh.finish_check(check_id, conclusion, title, summary, details)
        if details:
            summary += "\n\n" + details
        write_summary(f"## {check_name}\n\n**{title}**\n\n{summary}")
        print(f"{conclusion}: {title}")
        return code

    try:
        settings_file = env.get("PRKIT_SETTINGS_FILE") or ".github/gemini-review.yml"
        try:
            settings = load(gh.file_text(settings_file, default_branch))
        except SettingsError as e:
            return finish("neutral", "The review settings file has an error",
                          f"`{settings_file}` on `{default_branch}`: {e}", 1)
        model = choose_model(env, settings)
        if pull.get("draft") and not settings.review_drafts:
            return finish("skipped", "Draft pull request", "Drafts are not reviewed (set `review_drafts: true` to change that).")

        # A run by hand is a request to review again, so only automatic runs skip a commit already reviewed.
        if event_name != "workflow_dispatch" and settings.fail_on == "never" and any(
            MARKER in (r.get("body") or "") and f"sha={head_sha}" in (r.get("body") or "") for r in gh.reviews(number)
        ):
            return finish("neutral", "Already reviewed", f"Commit {head_sha[:7]} already has a {reviewer} review.")

        the_diff = diff.build(gh.pull_files(number), settings.skip_paths)
        notes = []
        if the_diff.skipped:
            notes.append(f"{len(the_diff.skipped)} file(s) matched skip_paths")
        if the_diff.no_patch:
            notes.append("no text diff for " + ", ".join(f"`{p}`" for p in the_diff.no_patch[:20]))
        if not the_diff.files:
            return finish("success", "Nothing to review", "No text changes left after skip_paths.")
        if event_name != "workflow_dispatch" and the_diff.changed_lines < settings.min_diff_lines:
            touched = [f.path for f in the_diff.files if diff.matches(f.path, settings.always_review_paths)]
            if not touched:
                return finish("skipped", "Small change: not reviewed",
                              f"{the_diff.changed_lines} changed lines, under min_diff_lines ({settings.min_diff_lines}), "
                              "and no file in always_review_paths. Run the workflow by hand to review it anyway.")
        if the_diff.changed_lines > settings.max_diff_lines:
            return finish("neutral", "Too large to review",
                          f"{the_diff.changed_lines} changed lines, over max_diff_lines ({settings.max_diff_lines}).")

        guidelines = {}
        for path in settings.guidelines:
            text = gh.file_text(path, default_branch)
            if text is not None:
                guidelines[path] = text

        agy_bin = find_agy(env.get("PRKIT_AGY", ""))
        if agy_bin is None:
            return finish("neutral", "agy is not installed for the runner's user",
                          "Install the Antigravity CLI for the user the runner runs as, then re-run.", 1)

        used["model"] = model
        minutes = float(env.get("PRKIT_TIMEOUT_MINUTES") or 20)
        deadline = time.monotonic() + minutes * 60
        factory = session_factory or (lambda: agy.Session(agy_bin, model, deadline))
        threads = []
        # With fail_on set, the check's colour comes from this run's findings alone, so an earlier finding left out
        # as a repeat could turn the check green while the bug is still there. Like the already-reviewed skip, repeat
        # suppression is for advisory reviews only.
        if settings.earlier_threads and settings.fail_on == "never":
            try:
                threads = prompt.earlier_threads(gh.review_comments(number), reviewer)
            except GitHubError as e:
                notes.append(f"earlier threads could not be read (HTTP {e.status})")
        text = prompt.review_prompt(repo, pull.get("title", ""), pull.get("body") or "", the_diff.text(), guidelines,
                                    settings, notes, threads)
        with factory() as s:
            answer = s.ask(text)
            dropped = []
            try:
                _, findings = prompt.parse_review(answer, dropped)
            except ValueError:
                _, findings = prompt.parse_review(
                    s.ask("That answer was not the JSON object asked for. Answer again with only the JSON object."), dropped)
            findings = prompt.keep(findings, settings, dropped, before_verify=True)
            if settings.verify and findings:
                contexts = {}
                for path in sorted({f.path for f in findings}):
                    if any(cf.path == path for cf in the_diff.files):
                        t = gh.file_text(path, head_sha)
                        if t is not None:
                            contexts[path] = t
                try:
                    verdicts = s.ask(prompt.verify_prompt(findings, contexts))
                    findings = prompt.apply_verdicts(findings, verdicts, dropped)
                except ValueError as e:
                    notes.append(f"the verify pass gave no usable answer ({e}), so findings are unverified")
        findings = prompt.keep(findings, settings, dropped)
        inline, other = place(findings, the_diff)
        conclusion = conclusion_for(findings, settings.fail_on)
        # The review can take minutes: if the pull request merged or closed meanwhile, inline threads would land on
        # a finished pull request where nobody answers them.
        closed = ""
        if findings:
            now = gh.pull(number)
            if now.get("state") != "open":
                closed = "merged" if now.get("merged") or now.get("merged_at") else "was closed"
        if findings and closed:
            if settings.after_close == "comment":
                gh.post_comment(number, review_text([], inline + other, head_sha, reviewer, model, notes, closed=closed))
        elif findings:
            body = review_text(inline, other, head_sha, reviewer, model, notes)
            comments = [{"path": f.path, "line": f.line, "side": "RIGHT", "body": comment_body(f, reviewer)} for f in inline]
            try:
                gh.post_review(number, head_sha, body, comments)
            except GitHubError as e:
                if e.status != 422:
                    raise
                # GitHub refused a comment's place: post them all in the body instead.
                gh.post_review(number, head_sha, review_text([], inline + other, head_sha, reviewer, model, notes), [])

        # Only the final findings count. The first pass cannot know what verification and the thresholds will drop.
        dropped.sort(key=lambda item: item[0].original_severity)  # P0 to P3, then unknown
        drop_count = ""
        if dropped:
            worst = dropped[0][0].original_severity
            drop_count = f"{len(dropped)} dropped"
            if worst != "unknown":
                drop_count += f", worst {worst}"
        if findings:
            title = f"{len(findings)} finding{'s' if len(findings) != 1 else ''}, worst {findings[0].severity}"
            if closed:
                title += f" (after the pull request {closed})"
        else:
            title = f"No findings kept ({drop_count})" if dropped else "No problems found"
        summary = f"{len(findings)} kept. See Dropped findings below ({drop_count})." if dropped else title + "."
        if notes:
            summary += "\n\nNot reviewed: " + "; ".join(notes) + "."
        if closed and settings.after_close == "check":
            # The check is the only place these findings appear, so it keeps each one's whole explanation.
            summary += "\n\n" + "\n\n".join(
                f"**{f.severity}: {f.title}** (`{f.path}`" + (f" line {f.line}" if f.line else "") +
                f")\n\n{f.body}" for f in findings)
        elif findings:
            summary += "\n\n" + "\n".join(f"- {f.severity} `{f.path}`:{f.line} {f.title}" for f in findings)
        return finish(conclusion, title, summary, details=dropped_text(dropped))
    except agy.AgyError as e:
        titles = {
            "signed-out": "Antigravity is not signed in on the runner",
            "quota": "The Gemini plan's usage limit was reached",
            "model": "The model is not available to this login",
            "timeout": "The review ran out of time",
            "breach": "The reviewer stepped outside its sandbox and was stopped",
        }
        code = 1 if e.kind in ("signed-out", "start", "breach", "model") else 0
        explain(e)
        return finish("neutral", titles.get(e.kind, "The reviewer failed"), str(e), code)
    except Stop:
        gh.finish_check(check_id, "cancelled", "Cancelled", "A newer push or a person cancelled this review.")
        return 1
    except Exception as e:  # the check must not stay in progress
        finish("neutral", "The review failed", f"{type(e).__name__}: {str(e)[:500]}")
        raise


def explain(e: "agy.AgyError") -> None:
    """For sign-in and start failures, say in the job log what agy said and what kind of session it ran in."""
    if e.kind not in ("signed-out", "exited"):
        return
    kind = agy.session_kind()
    if kind:
        print(f"macOS session: {kind}" + ("" if kind == "Aqua" else
              " (not a logged-in desktop: agy may not reach the login keychain)"), file=sys.stderr)
    if e.detail:
        print(e.detail, file=sys.stderr)


def choose_model(env: dict, settings) -> str:
    """The caller's model input, else the repository's settings, else the runner's (set when it was installed),
    else the kit's default."""
    return (env.get("PRKIT_MODEL") or settings.model or env.get("PRKIT_DEFAULT_MODEL") or agy.DEFAULT_MODEL).strip()


def list_models(agy_path: str) -> int:
    """Prints the model ids this Antigravity login offers, one per line, the kit's default first. Sends no prompt."""
    agy_bin = find_agy(agy_path)
    if agy_bin is None:
        print("agy was not found on PATH or in ~/.local/bin, /opt/homebrew/bin, /usr/local/bin.", file=sys.stderr)
        return 1
    try:
        with agy.Session(agy_bin, None, time.monotonic() + 120) as s:
            offered = list(s.offered)
    except agy.AgyError as e:
        print(f"FAILED ({e.kind}): {e}", file=sys.stderr)
        explain(e)
        return 1
    if agy.DEFAULT_MODEL in offered:
        offered.remove(agy.DEFAULT_MODEL)
        offered.insert(0, agy.DEFAULT_MODEL)
    for m in offered:
        print(m)
    return 0 if offered else 1


def selftest(agy_path: str, model: str) -> int:
    agy_bin = find_agy(agy_path)
    if agy_bin is None:
        print("agy was not found on PATH or in ~/.local/bin, /opt/homebrew/bin, /usr/local/bin.")
        return 1
    print(f"agy: {agy_bin}")
    print(f"model: {model or agy.DEFAULT_MODEL}")
    try:
        with agy.Session(agy_bin, model or agy.DEFAULT_MODEL, time.monotonic() + 300) as s:
            answer = s.ask('Answer with only this JSON object: {"ok": true}', 240)
    except agy.AgyError as e:
        print(f"FAILED ({e.kind}): {e}")
        explain(e)
        return 1
    ok = prompt.extract_json(answer) == {"ok": True}
    print("OK: agy answered and is signed in." if ok else f"agy answered, but not as asked: {answer[:200]!r}")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="prkit")
    ap.add_argument("--selftest", action="store_true", help="check that agy runs and is signed in, then exit")
    ap.add_argument("--list-models", action="store_true", help="print the models this login offers, then exit")
    ap.add_argument("--agy", default=os.environ.get("PRKIT_AGY", ""))
    ap.add_argument("--model", default=os.environ.get("PRKIT_MODEL", ""))
    args = ap.parse_args(argv)
    if args.list_models:
        return list_models(args.agy)
    if args.selftest:
        return selftest(args.agy, args.model or os.environ.get("PRKIT_DEFAULT_MODEL", ""))

    def stop(*_):
        raise Stop()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    return run(dict(os.environ))


if __name__ == "__main__":
    sys.exit(main())
