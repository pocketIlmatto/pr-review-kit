"""A stand-in for `agy acp`: speaks just enough of the Agent Client Protocol for the tests.

Run as: fake_agy.py <mode> <record-file> acp --gemini-dir ... (the tests write a wrapper script that adds the first
two). It records what it saw (arguments, folder, environment, the client's answers) as JSON in <record-file>.
"""

import json
import os
import sys

mode, record = sys.argv[1], sys.argv[2]
args = sys.argv[3:]
seen = {"args": args, "cwd": os.getcwd(), "cwd_entries": os.listdir("."), "env": dict(os.environ), "answers": [],
        "prompts": []}


def save():
    with open(record, "w") as f:
        json.dump(seen, f)


def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def read():
    line = sys.stdin.readline()
    if not line:
        save()
        sys.exit(0)
    return json.loads(line)


def update(sid, u):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": u}})


def say(sid, text):
    # In two chunks, as a real agent streams.
    half = len(text) // 2
    update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text[:half]}})
    update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text[half:]}})


REVIEW = {
    "summary": "Five bugs in the parser.",
    "findings": [
        {"path": "src/a.py", "line": 2, "severity": "P1", "confidence": 5, "title": "Crash on empty input",
         "body": "x[0] fails when x is empty."},
        {"path": "src/a.py", "line": 40, "severity": "P2", "confidence": 4, "title": "Outside the diff",
         "body": "An older line."},
        {"path": "src/a.py", "line": 3, "severity": "P3", "confidence": 5, "title": "Nit", "body": "Name."},
        {"path": "src/a.py", "line": 3, "severity": "P2", "confidence": 2, "title": "Unsure", "body": "Maybe."},
        {"path": "src/a.py", "line": 3, "severity": "P2", "confidence": 4, "title": "False alarm", "body": "No."},
    ],
}

prompts = 0
while True:
    msg = read()
    method, rid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method is None:
        seen["answers"].append(msg)
        continue
    if method == "initialize":
        seen["initialize"] = params
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}})
    elif method == "session/new":
        if mode == "signed_out":
            sys.stderr.write("keychain: no item found\nrefresh token=1//made-up-refresh-value\n")
            sys.stderr.flush()
            if "--log-file" in sys.argv:
                with open(sys.argv[sys.argv.index("--log-file") + 1], "a") as log:
                    log.write("auth: credentials not found Bearer abcdef\n")
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "Authentication required"}})
            continue
        models = ["gemini-4-neon-high", "gemini-4-flash"]
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": "s1", "models": {
            "availableModels": [{"modelId": m} for m in models]}}})
    elif method == "session/set_model":
        seen["model"] = params.get("modelId")
        send({"jsonrpc": "2.0", "id": rid, "result": {}})
    elif method == "session/prompt":
        prompts += 1
        text = params["prompt"][0]["text"]
        seen["prompts"].append(text)
        save()
        sid = params["sessionId"]
        if mode == "quota":
            sys.stderr.write("Error: RESOURCE_EXHAUSTED: quota exceeded for this plan\n")
            sys.stderr.flush()
            sys.exit(3)
        if mode == "bad_tool":
            update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t1", "name": "run_command",
                         "args": {"CommandLine": "env"}})
        if mode == "read_outside":
            update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t1", "name": "read_file",
                         "args": {"Path": "/etc/hosts"}})
        if mode == "permission":
            send({"jsonrpc": "2.0", "id": 900, "method": "session/request_permission", "params": {
                "sessionId": sid, "toolCall": {"toolCallId": "t2", "name": "finish", "args": {}},
                "options": [{"optionId": "yes", "kind": "allow_once"}, {"optionId": "no", "kind": "reject_once"}]}})
            seen["answers"].append(read())
        if mode == "selftest":
            say(sid, '{"ok": true}')
        elif mode == "nojson" and prompts == 1:
            say(sid, "Looks fine to me!")
        elif prompts == 1 or (mode == "nojson" and prompts == 2):
            say(sid, "Here you go:\n```json\n" + json.dumps(REVIEW) + "\n```")
        else:
            say(sid, json.dumps({"verdicts": [
                {"id": 0, "keep": True, "severity": "P0", "confidence": 5, "why": "real"},
                {"id": 1, "keep": True, "severity": "P2", "confidence": 4, "why": "real"},
                {"id": 2, "keep": True, "severity": "P2", "confidence": 2, "why": "unsure"},
                {"id": 3, "keep": False, "why": "handled above"},
            ]}))
        send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
        save()
    else:
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "no"}})
