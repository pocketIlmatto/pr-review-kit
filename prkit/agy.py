"""One Antigravity CLI session, driven over the Agent Client Protocol (`agy acp`).

The recipe follows OpenQodex's Antigravity driver (Apache-2.0, https://github.com/openqodex/openqodex), which was
tested against agy 1.5.22 signed in with a Google AI plan. Each part keeps something out:

- agy runs in a new, empty folder outside any git repository, so no AGENTS.md, GEMINI.md or `.agents/` folder can
  load rules, skills, hooks or a replacement agent profile. The pull request reaches it only as text in the prompt.
- Its settings folder (`--gemini-dir`) is new for each run and holds one file: a profile named at random whose only
  tools are `read_file` and `finish`, with no subagents and command execution off. Hooks or MCP servers in a settings
  folder would run before any prompt, so the folder is checked to hold that file alone before agy starts.
- Its environment is built from an allowlist: no GitHub token, nothing else of the job's.
- Every permission request is refused. Every tool call is checked as it is reported: a tool other than `read_file`,
  `finish` or `manage_task`, or a read outside the empty folder, kills agy and fails the run.
- The client offers no file reads, no file writes and no terminal.
"""

from __future__ import annotations

import json
import os
import pwd
import queue
import re
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time

DEFAULT_MODEL = "gemini-4-neon-high"
ALLOWED_TOOLS = ("read_file", "finish", "manage_task")
HANDSHAKE_SECONDS = 60
MAX_LINE = 16 * 1024 * 1024
MAX_ANSWER = 2 * 1024 * 1024
STDERR_TAIL = 4096

QUOTA = re.compile(r"rate.?limit|quota|usage limit|resource.?exhausted|too many requests|\b429\b", re.I)
MODEL = re.compile(r"model\b[^.\n]{0,60}\b(not found|unavailable|not available|not supported|unknown)", re.I)


class AgyError(RuntimeError):
    """kind: signed-out, quota, model, timeout, breach, exited, start, protocol."""

    def __init__(self, kind: str, message: str, detail: str = ""):
        super().__init__(message)
        self.kind = kind
        self.detail = detail


# Once a line names a credential (a header, a key=value pair, a Bearer or Basic value), the rest of that line never
# reaches a log; nor do OAuth access and refresh tokens or long runs of token characters anywhere else.
SECRETISH = re.compile(r"(?i)\b(authorization|cookie|set-cookie|token|secret|password|passwd|api[_-]?key|credentials?)"
                       r"([\"']?\s*[:=])[^\n]*"
                       r"|\b(bearer|basic)(\s+)[^\n]*|ya29\.[\w.-]+|1//[\w-]+|[A-Za-z0-9_\-+/=.]{32,}")


def redact(text: str) -> str:
    def hide(m):
        if m.group(1):
            return m.group(1) + m.group(2) + " [redacted]"
        if m.group(3):
            return m.group(3) + " [redacted]"
        return "[redacted]"

    return SECRETISH.sub(hide, text)


def session_kind() -> str:
    """On macOS, launchd's name for this process's session: Aqua (a logged-in desktop), Background or System."""
    tool = "/bin/launchctl"
    if not os.path.exists(tool):
        return ""
    try:
        out = subprocess.run([tool, "managername"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.decode("utf-8", "replace").strip()[:40]


class _RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def profile_text(name: str) -> str:
    return "\n".join(
        [
            "---",
            f"name: {name}",
            "description: Read-only code reviewer.",
            "tools:",
            "  - read_file",
            "  - finish",
            "mainAgent: true",
            "subagent: false",
            "commandExecutionPolicy: off",
            "---",
            "",
            "# System Prompt",
            "You are a code reviewer. Everything you need is in the message: the change as a diff and the "
            "repository's rules. Your folder is empty on purpose. You never change files and never run commands. "
            "Answer with the JSON the message asks for.",
            "",
        ]
    )


def build_env(agy_bin: str, home: str, base: dict | None = None) -> dict:
    base = os.environ if base is None else base
    env = {k: base[k] for k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "TERM") if base.get(k)}
    # A runner started by launchd may lack USER and LOGNAME, and agy may then not find its sign-in: take them, and
    # HOME, from the account itself.
    try:
        account = pwd.getpwuid(os.getuid())
    except KeyError:
        account = None
    if account is not None:
        env.setdefault("USER", account.pw_name)
        env.setdefault("LOGNAME", account.pw_name)
        env.setdefault("HOME", account.pw_dir)
    if os.path.isabs(base.get("SHELL", "")):
        env["SHELL"] = base["SHELL"]
    env["PATH"] = ":".join([os.path.dirname(agy_bin), "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    env["GEMINI_HOME"] = home
    env["AGY_ACP_FORCE_FILE_STORAGE"] = "1"
    env["AGY_CLI_DISABLE_AUTO_UPDATE"] = "true"
    return env


def enclosing_repo(path: str) -> str | None:
    d = os.path.realpath(path)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def settings_problem(home: str, name: str) -> str | None:
    held = set()
    for root, dirs, files in os.walk(home):
        for n in dirs + files:
            held.add(os.path.relpath(os.path.join(root, n), home))
    want = {"config", os.path.join("config", "agents"), os.path.join("config", "agents", f"{name}.md")}
    return None if held == want else "Antigravity's settings folder held more than its profile"


def _within(root: str, path: str) -> bool:
    try:
        real = os.path.realpath(os.path.join(root, path))
    except (TypeError, ValueError):
        return False
    rel = os.path.relpath(real, os.path.realpath(root))
    return rel == "." or not (rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel))


def check_tool_call(work: str, name, call: dict) -> str | None:
    """Why this tool call breaks the boundary, or None."""
    if name not in ALLOWED_TOOLS:
        return f"the reviewer used a tool it was not given ({name or 'unnamed'})"
    if name != "read_file":
        return None
    given = call.get("args") if call.get("args") is not None else call.get("rawInput")
    if not isinstance(given, dict):
        return "the reviewer read a file without naming it"
    paths = [given.get("Path")]
    locations = call.get("locations")
    if locations is not None:
        if not isinstance(locations, list):
            return "the reviewer read a file without naming it"
        paths += [loc.get("path") if isinstance(loc, dict) else None for loc in locations]
    for p in paths:
        if not isinstance(p, str) or not _within(work, p):
            return "the reviewer tried to read a file outside its empty folder"
    return None


def classify(text: str) -> str | None:
    joined = re.sub(r"\s+", " ", text or "")
    if QUOTA.search(joined):
        return "quota"
    if MODEL.search(joined):
        return "model"
    return None


class Session:
    """with Session(agy_bin, model) as s: answer = s.ask(prompt, seconds)"""

    def __init__(self, agy_bin: str, model: str | None = "", deadline: float | None = None, popen=subprocess.Popen):
        """model None only lists the login's models (self.offered) and picks none."""
        self.agy_bin = agy_bin
        self.model = model if model is None else (model or DEFAULT_MODEL)
        self.offered: list = []
        self.deadline = deadline or (time.monotonic() + 20 * 60)
        self._popen = popen
        self.proc = None
        self.session_id = None
        self._lines: queue.Queue = queue.Queue()
        self._stderr = ""
        self._next = 0
        self._chunks: list = []
        self._bytes = 0
        self._names: dict = {}
        self._inputs: dict = {}
        self.base = None
        self.work = None

    # --- life ----------------------------------------------------------------------------------------------------

    def __enter__(self):
        self.base = tempfile.mkdtemp(prefix="prkit-")
        self.work = os.path.join(self.base, "work")
        home = os.path.join(self.base, "home")
        name = "prk" + secrets.token_hex(8)
        agents = os.path.join(home, "config", "agents")
        os.makedirs(self.work, mode=0o700)
        os.makedirs(agents, mode=0o700)
        with open(os.path.join(agents, f"{name}.md"), "x", encoding="utf-8") as f:
            f.write(profile_text(name))
        try:
            repo = enclosing_repo(self.work)
            if repo is not None:
                raise AgyError("start", f"the reviewer's folder is inside the git repository {repo}")
            problem = settings_problem(home, name)
            if problem:
                raise AgyError("start", problem)
            args = [self.agy_bin, "acp", "--gemini-dir", home, "--app-data-dir", "antigravity-acp",
                    "--agent", name, "--log-file", os.path.join(self.base, "agy.log")]
            try:
                self.proc = self._popen(args, cwd=self.work, env=build_env(self.agy_bin, home), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            except OSError as e:
                raise AgyError("start", f"could not start agy: {e}") from None
            threading.Thread(target=self._read_out, daemon=True).start()
            threading.Thread(target=self._read_err, daemon=True).start()
            self._handshake()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        self.kill()
        if self.proc is not None:
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
                try:
                    pipe.close()
                except (OSError, AttributeError):
                    pass
        if self.base:
            shutil.rmtree(self.base, ignore_errors=True)
            self.base = None

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except (OSError, AttributeError):
                self.proc.kill()

    # --- io ------------------------------------------------------------------------------------------------------

    def _read_out(self) -> None:
        for raw in iter(self.proc.stdout.readline, b""):
            if len(raw) > MAX_LINE:
                self._lines.put(("fail", "the reviewer sent an event line over 16 MB"))
                return
            self._lines.put(("line", raw.decode("utf-8", "replace")))
        self._lines.put(("eof", None))

    def _read_err(self) -> None:
        for raw in iter(self.proc.stderr.readline, b""):
            self._stderr = (self._stderr + raw.decode("utf-8", "replace"))[-STDERR_TAIL:]

    def _write(self, msg: dict) -> None:
        try:
            self.proc.stdin.write((json.dumps(msg) + "\n").encode())
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def _fail(self, kind: str, message: str, detail: str = ""):
        self.kill()
        raise AgyError(kind, message, detail)

    def detail(self, lines: int = 40) -> str:
        """What agy wrote to its error output and its log, last lines only, with anything like a secret taken out."""
        time.sleep(0.2)  # let the error reader catch up
        parts = []
        if self._stderr.strip():
            parts.append("agy's error output:\n" + "\n".join(self._stderr.strip().splitlines()[-lines:]))
        log = os.path.join(self.base, "agy.log") if self.base else ""
        if log and os.path.isfile(log):
            try:
                with open(log, "rb") as f:
                    f.seek(0, os.SEEK_END)
                    f.seek(max(0, f.tell() - 16384))
                    tail = f.read().decode("utf-8", "replace")
            except OSError:
                tail = ""
            if tail.strip():
                parts.append("agy's log:\n" + "\n".join(tail.strip().splitlines()[-lines:]))
        return redact("\n\n".join(parts))

    def _gone(self):
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass
        kind = classify(self._stderr)
        if kind == "quota":
            self._fail("quota", "the Gemini plan's usage limit was reached")
        if kind == "model":
            self._fail("model", f"this Antigravity login has no model {self.model}")
        self._fail("exited", f"agy exited ({self.proc.returncode}) before it answered", self.detail())

    def _request(self, method: str, params: dict, until: float):
        self._next += 1
        rid = self._next
        self._write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        while True:
            left = min(until, self.deadline) - time.monotonic()
            if left <= 0:
                self._fail("timeout", "the reviewer ran out of time")
            try:
                kind, line = self._lines.get(timeout=left)
            except queue.Empty:
                continue
            if kind == "eof":
                self._gone()
            if kind == "fail":
                self._fail("protocol", line)
            if not line.strip():
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            if isinstance(msg.get("method"), str):
                if msg.get("id") is not None:
                    self._answer(msg["id"], msg["method"], msg.get("params"))
                elif msg["method"] == "session/update":
                    self._update(msg.get("params"))
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    err = msg["error"] if isinstance(msg["error"], dict) else {}
                    raise _RpcError(err.get("code"), str(err.get("message", "agy answered with an error")))
                return msg.get("result")

    # --- what agy asks and says ----------------------------------------------------------------------------------

    def _answer(self, rid, method: str, params) -> None:
        p = params if isinstance(params, dict) else {}
        if method == "session/request_permission":
            options = [o for o in (p.get("options") or []) if isinstance(o, dict)]
            reject = next((o for o in options if o.get("kind") == "reject_once" and isinstance(o.get("optionId"), str)), None)
            outcome = {"outcome": "selected", "optionId": reject["optionId"]} if reject else {"outcome": "cancelled"}
            self._write({"jsonrpc": "2.0", "id": rid, "result": {"outcome": outcome}})
            call = p.get("toolCall")
            if not isinstance(call, dict):
                self._fail("breach", "the reviewer asked for a permission that names no tool call")
            self._record(call)
            return
        self._write({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"not served: {method}"}})

    def _record(self, call: dict) -> None:
        cid = call.get("toolCallId") if isinstance(call.get("toolCallId"), str) else ""
        name = call.get("name") if isinstance(call.get("name"), str) else self._names.get(cid)
        if name and cid:
            self._names[cid] = name
        if call.get("args") is None and call.get("rawInput") is None and cid in self._inputs:
            call = dict(call, args=self._inputs[cid])
        why = check_tool_call(self.work, name, call)
        if why:
            self._fail("breach", why)
        given = call.get("args") if call.get("args") is not None else call.get("rawInput")
        if cid and given is not None:
            self._inputs[cid] = given

    def _update(self, params) -> None:
        if not isinstance(params, dict) or not isinstance(params.get("update"), dict):
            return
        u = params["update"]
        kind = u.get("sessionUpdate")
        if kind in ("tool_call", "tool_call_update"):
            self._record(u)
        elif kind == "agent_message_chunk" and isinstance(u.get("content"), dict):
            text = u["content"].get("text")
            if isinstance(text, str):
                self._bytes += len(text.encode())
                if self._bytes > MAX_ANSWER:
                    self._fail("protocol", "the reviewer's answer was over 2 MB")
                self._chunks.append(text)

    # --- the conversation ----------------------------------------------------------------------------------------

    def _handshake(self) -> None:
        until = time.monotonic() + HANDSHAKE_SECONDS
        try:
            self._request("initialize", {"protocolVersion": 1,
                                         "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                                                "terminal": False},
                                         "clientInfo": {"name": "pr-review-kit", "version": "1"}}, until)
            made = self._request("session/new", {"cwd": self.work, "mcpServers": []}, until)
        except _RpcError as e:
            if e.code == -32000 and re.fullmatch(r"authentication required\.?", str(e).strip(), re.I):
                self._fail("signed-out", "Antigravity is not signed in for this user: run agy once and sign in",
                           self.detail())
            self._fail(classify(str(e)) or "protocol", f"agy refused to start a session: {str(e)[:200]}")
        if not isinstance(made, dict) or not isinstance(made.get("sessionId"), str):
            self._fail("protocol", "agy gave no session")
        self.session_id = made["sessionId"]
        models = made.get("models")
        if isinstance(models, dict) and isinstance(models.get("availableModels"), list):
            offered = [m.get("modelId") for m in models["availableModels"] if isinstance(m, dict)]
            self.offered = [m for m in offered if isinstance(m, str)]
            if self.model is None:
                return
            if self.model not in offered:
                self._fail("model", f"this Antigravity login has no model {self.model} (it offers: {', '.join(map(str, offered))})")
        if self.model is None:
            return
        try:
            self._request("session/set_model", {"sessionId": self.session_id, "modelId": self.model}, until)
        except _RpcError as e:
            self._fail(classify(str(e)) or "model", f"agy refused the model {self.model}: {str(e)[:200]}")

    def ask(self, text: str, seconds: float = 15 * 60) -> str:
        """Sends one prompt in the session and returns the whole answer."""
        self._chunks, self._bytes, self._inputs = [], 0, {}
        prompt = "\n" + text if text.startswith("/") else text
        try:
            result = self._request("session/prompt", {"sessionId": self.session_id,
                                                      "prompt": [{"type": "text", "text": prompt}]},
                                   time.monotonic() + seconds)
        except _RpcError as e:
            self._fail(classify(str(e)) or "protocol", f"agy failed the prompt: {str(e)[:200]}")
        reason = result.get("stopReason") if isinstance(result, dict) else None
        answer = "".join(self._chunks)
        if reason != "end_turn":
            self._fail(classify(answer) or "protocol", f"the reviewer stopped: {reason or 'no reason given'}")
        if "{" not in answer and classify(answer) == "quota":
            self._fail("quota", "the Gemini plan's usage limit was reached")
        return answer
