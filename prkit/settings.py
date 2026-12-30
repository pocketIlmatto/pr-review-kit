"""A repository's review settings: its own rules file, read from its default branch.

The file is `.github/gemini-review.yml` unless the caller names another. It is plain YAML of the simple kind (keys,
scalars, lists and `|` blocks), read here without a YAML library, because the Mac's own python3 has none.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

SEVERITIES = ("P0", "P1", "P2", "P3")


@dataclass
class Settings:
    # Files whose text goes into the prompt as the repository's review rules, read from the default branch.
    guidelines: list = field(default_factory=lambda: ["AGENTS.md"])
    # Extra instructions for this repository, added after the guidelines.
    instructions: str = ""
    # Findings below this severity are dropped (P0 is the worst).
    min_severity: str = "P2"
    # Findings the model rates below this confidence (1 to 5) are dropped.
    min_confidence: int = 3
    # A second pass that re-checks each finding against the whole file and drops false alarms.
    verify: bool = True
    # Changed files matching any of these globs are left out of the review.
    skip_paths: list = field(default_factory=list)
    # A pull request with more changed lines than this (after skip_paths) is not reviewed.
    max_diff_lines: int = 3000
    # A pull request with fewer changed lines than this (after skip_paths) is not reviewed, unless it touches
    # always_review_paths. 0 reviews every pull request.
    min_diff_lines: int = 0
    # Changed files matching any of these globs get a review however small the change.
    always_review_paths: list = field(default_factory=list)
    # The Antigravity model id; empty means the kit's default.
    model: str = ""
    # "never": the check is advisory and never fails. "P0" or "P1": the check fails on a finding that bad.
    fail_on: str = "never"
    # Review drafts too.
    review_drafts: bool = False
    # Show the reviewer its own earlier inline threads on the pull request, with the replies, so it doesn't repeat
    # a finding that was fixed, answered or shown not to reproduce.
    earlier_threads: bool = True
    # What to do with findings when the pull request merged or closed while the review ran: "comment" posts them in
    # one plain comment (no inline threads to answer), "check" puts them on the check only.
    after_close: str = "comment"


class SettingsError(ValueError):
    pass


def _scalar(text: str) -> Any:
    t = text.strip()
    if t == "" or t == "~" or t == "null":
        return None
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        inner = t[1:-1]
        return inner.replace("''", "'") if t[0] == "'" else inner.replace('\\"', '"').replace("\\\\", "\\")
    if t in ("true", "True", "yes"):
        return True
    if t in ("false", "False", "no"):
        return False
    if re.fullmatch(r"-?\d+", t):
        return int(t)
    if t.startswith("[") and t.endswith("]"):
        body = t[1:-1].strip()
        return [] if not body else [_scalar(p) for p in body.split(",")]
    return t


def _strip_comment(line: str) -> str:
    """Drops a ` # comment`, outside quotes."""
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i].rstrip()
    return line.rstrip()


def parse_simple_yaml(text: str) -> dict:
    """Top-level `key: value`, `key:` followed by `- item` lines, and `key: |` blocks. Nothing nested deeper."""
    out: dict = {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = _strip_comment(raw)
        i += 1
        if not line.strip() or line.strip() == "---":
            continue
        if line[0] in " \t":
            raise SettingsError(f"line {i}: unexpected indent")
        m = re.fullmatch(r"([A-Za-z_][\w-]*)\s*:\s*(.*)", line)
        if not m:
            raise SettingsError(f"line {i}: expected 'key: value'")
        key, rest = m.group(1).replace("-", "_"), m.group(2)
        if rest in ("|", "|-", ">", ">-"):
            block = []
            while i < len(lines) and (not lines[i].strip() or lines[i][0] in " \t"):
                block.append(lines[i])
                i += 1
            indents = [len(b) - len(b.lstrip()) for b in block if b.strip()]
            cut = min(indents) if indents else 0
            body = [b[cut:] for b in block]
            while body and not body[-1].strip():
                body.pop()
            out[key] = ("\n" if rest.startswith("|") else " ").join(body)
            continue
        if rest == "":
            items = []
            while i < len(lines):
                nxt = _strip_comment(lines[i])
                if not nxt.strip():
                    i += 1
                    continue
                im = re.fullmatch(r"\s+-\s*(.*)", nxt)
                if not im:
                    break
                items.append(_scalar(im.group(1)))
                i += 1
            out[key] = items
            continue
        out[key] = _scalar(rest)
    return out


def _as_list(value: Any, key: str) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return list(value)
    raise SettingsError(f"{key}: expected a list of text")


def from_dict(data: dict) -> Settings:
    s = Settings()
    known = set(s.__dataclass_fields__)
    unknown = sorted(set(data) - known)
    if unknown:
        raise SettingsError("unknown settings: " + ", ".join(unknown))
    if "guidelines" in data:
        s.guidelines = _as_list(data["guidelines"], "guidelines")
    if "skip_paths" in data:
        s.skip_paths = _as_list(data["skip_paths"], "skip_paths")
    if "always_review_paths" in data:
        s.always_review_paths = _as_list(data["always_review_paths"], "always_review_paths")
    if data.get("instructions") is not None:
        s.instructions = str(data["instructions"])
    if data.get("model") is not None:
        s.model = str(data["model"])
    if "min_severity" in data:
        v = str(data["min_severity"]).upper()
        if v not in SEVERITIES:
            raise SettingsError("min_severity: one of P0, P1, P2, P3")
        s.min_severity = v
    if "fail_on" in data:
        v = str(data["fail_on"]).strip()
        v = "never" if v.lower() in ("never", "none", "false") else v.upper()
        if v not in ("never", "P0", "P1", "P2"):
            raise SettingsError("fail_on: never, P0, P1 or P2")
        s.fail_on = v
    if "after_close" in data:
        v = str(data["after_close"]).strip().lower()
        if v not in ("comment", "check"):
            raise SettingsError("after_close: comment or check")
        s.after_close = v
    for key, lo, hi in (("min_confidence", 1, 5), ("max_diff_lines", 1, 200000), ("min_diff_lines", 0, 200000)):
        if key in data:
            v = data[key]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise SettingsError(f"{key}: a whole number from {lo} to {hi}")
            setattr(s, key, v)
    for key in ("verify", "review_drafts", "earlier_threads"):
        if key in data:
            if not isinstance(data[key], bool):
                raise SettingsError(f"{key}: true or false")
            setattr(s, key, data[key])
    return s


def load(text: str | None) -> Settings:
    """The settings from the file's text; the defaults when the repository has no file."""
    if text is None:
        return Settings()
    return from_dict(parse_simple_yaml(text))


def severity_rank(sev: str) -> int:
    return SEVERITIES.index(sev)
