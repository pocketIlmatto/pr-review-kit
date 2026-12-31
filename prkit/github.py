"""The few GitHub REST calls the review needs, with the standard library only."""

from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"


class GitHubError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub answered {status}: {message}")
        self.status = status


class GitHub:
    def __init__(self, token: str, repo: str, api: str = API, opener=None):
        self.token = token
        self.repo = repo
        self.api = api.rstrip("/")
        self._open = opener or urllib.request.urlopen

    def _request(self, method: str, path: str, body=None, accept: str = "application/vnd.github+json"):
        url = path if path.startswith("http") else f"{self.api}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", accept)
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "pr-review-kit")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for attempt in range(3):
            try:
                with self._open(req, timeout=60) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                text = e.read().decode("utf-8", "replace")[:500]
                # Back off on server errors and secondary rate limits; give up on the rest.
                if attempt < 2 and (e.code >= 500 or (e.code == 403 and "rate limit" in text.lower())):
                    time.sleep(5 * (attempt + 1))
                    continue
                raise GitHubError(e.code, text) from None
            except urllib.error.URLError:
                if attempt < 2:
                    time.sleep(5 * (attempt + 1))
                    continue
                raise
        raise AssertionError("unreachable")

    def get(self, path: str):
        return self._request("GET", path)

    def post(self, path: str, body: dict):
        return self._request("POST", path, body)

    def patch(self, path: str, body: dict):
        return self._request("PATCH", path, body)

    # --- reads ---------------------------------------------------------------------------------------------------

    def pull(self, number: int) -> dict:
        return self.get(f"/repos/{self.repo}/pulls/{number}")

    def pull_files(self, number: int, limit: int = 3000) -> list:
        """Every changed file (GitHub lists at most 3000), a page of 100 at a time."""
        out: list = []
        page = 1
        while len(out) < limit:
            batch = self.get(f"/repos/{self.repo}/pulls/{number}/files?per_page=100&page={page}")
            if not batch:
                break
            out.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return out

    def file_text(self, path: str, ref: str) -> str | None:
        """A file's text at a ref, or None when it is not there (or not a file)."""
        q = urllib.parse.quote(path)
        try:
            data = self.get(f"/repos/{self.repo}/contents/{q}?ref={urllib.parse.quote(ref, safe='')}")
        except GitHubError as e:
            if e.status == 404:
                return None
            raise
        if not isinstance(data, dict) or data.get("type") != "file":
            return None
        if data.get("encoding") == "base64" and isinstance(data.get("content"), str):
            return base64.b64decode(data["content"]).decode("utf-8", "replace")
        return None

    def review_comments(self, number: int, limit: int = 500) -> list:
        """The pull request's newest inline review comments (at most `limit`), returned oldest first.

        Read newest first, so on a very long pull request the latest findings and replies are the ones kept.
        """
        out: list = []
        page = 1
        while len(out) < limit:
            batch = self.get(f"/repos/{self.repo}/pulls/{number}/comments?sort=created&direction=desc"
                             f"&per_page=100&page={page}")
            if not batch:
                break
            out.extend(batch)
            if len(batch) < 100:
                break
            page += 1
        return list(reversed(out[:limit]))

    def reviews(self, number: int) -> list:
        return self.get(f"/repos/{self.repo}/pulls/{number}/reviews?per_page=100") or []

    # --- writes --------------------------------------------------------------------------------------------------

    def start_check(self, name: str, head_sha: str, title: str, details_url: str | None) -> int:
        body = {
            "name": name,
            "head_sha": head_sha,
            "status": "in_progress",
            "external_id": "pr-review-kit",
            "output": {"title": title, "summary": title},
        }
        if details_url:
            body["details_url"] = details_url
        return int(self.post(f"/repos/{self.repo}/check-runs", body)["id"])

    def finish_check(self, check_id: int, conclusion: str, title: str, summary: str, text: str = "") -> None:
        output = {"title": title[:255], "summary": summary[:65000]}
        if text:
            output["text"] = text
        self.patch(
            f"/repos/{self.repo}/check-runs/{check_id}",
            {"status": "completed", "conclusion": conclusion, "output": output},
        )

    def post_comment(self, number: int, body: str) -> dict:
        return self.post(f"/repos/{self.repo}/issues/{number}/comments", {"body": body})

    def post_review(self, number: int, head_sha: str, body: str, comments: list) -> dict:
        return self.post(
            f"/repos/{self.repo}/pulls/{number}/reviews",
            {"commit_id": head_sha, "event": "COMMENT", "body": body, "comments": comments},
        )
