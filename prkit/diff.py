"""The pull request's changes, built from GitHub's list of changed files, as data for the prompt.

Also works out which lines of the new files a review comment may point at: GitHub takes an inline comment only on
a line that appears in the diff (an added line or a context line, on the RIGHT side).
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


@dataclass
class ChangedFile:
    path: str
    status: str
    patch: str | None
    additions: int = 0
    deletions: int = 0
    previous_path: str | None = None


@dataclass
class Diff:
    files: list = field(default_factory=list)  # ChangedFile, reviewed
    skipped: list = field(default_factory=list)  # paths left out by skip_paths
    no_patch: list = field(default_factory=list)  # paths GitHub gave no text diff for (binary, too large)

    @property
    def changed_lines(self) -> int:
        return sum(f.additions + f.deletions for f in self.files)

    def text(self) -> str:
        parts = []
        for f in self.files:
            old = f.previous_path or f.path
            parts.append(f"diff --git a/{old} b/{f.path}\n--- a/{old}\n+++ b/{f.path}\n{f.patch}\n")
        return "".join(parts)

    def commentable(self) -> dict:
        """path -> set of new-file line numbers that GitHub accepts an inline comment on."""
        return {f.path: right_side_lines(f.patch or "") for f in self.files}


def right_side_lines(patch: str) -> set:
    lines: set = set()
    new = None
    for line in patch.splitlines():
        m = HUNK.match(line)
        if m:
            new = int(m.group(1))
            continue
        if new is None or line.startswith("\\"):
            continue
        if line.startswith("-"):
            continue
        lines.add(new)
        new += 1
    return lines


def matches(path: str, globs: list) -> bool:
    for g in globs:
        if fnmatch.fnmatchcase(path, g):
            return True
        # "docs/" or "docs/**" style: anything under a folder.
        base = g[:-3] if g.endswith("/**") else g[:-1] if g.endswith("/") else None
        if base and (path == base or path.startswith(base + "/")):
            return True
    return False


def build(files_json: list, skip_paths: list) -> Diff:
    d = Diff()
    for item in files_json:
        path = item.get("filename", "")
        if not isinstance(path, str) or not path:
            continue
        if matches(path, skip_paths):
            d.skipped.append(path)
            continue
        patch = item.get("patch")
        if not isinstance(patch, str) or not patch:
            d.no_patch.append(path)
            continue
        d.files.append(
            ChangedFile(
                path=path,
                status=str(item.get("status", "")),
                patch=patch,
                additions=int(item.get("additions") or 0),
                deletions=int(item.get("deletions") or 0),
                previous_path=item.get("previous_filename") if isinstance(item.get("previous_filename"), str) else None,
            )
        )
    return d
