"""A scripted `agy acp` stand-in: answers the client's calls and plays the scenario in FAKE_ACP_SCENARIO.

Everything it receives is appended to the scenario's `record` file as JSON lines."""
import json
import os
import sys

scenario = json.load(open(os.environ["FAKE_ACP_SCENARIO"], encoding="utf-8"))
record = open(scenario["record"], "a", encoding="utf-8")


def note(obj):
    record.write(json.dumps(obj) + "\n")
    record.flush()


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def receive():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    msg = json.loads(line)
    note(msg)
    return msg


def ask(req_id, method, params):
    send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        msg = receive()
        if msg.get("id") == req_id and "method" not in msg:
            return msg


def update(sid, body):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": body}})


PROMPTS = []


def prompt(msg, sid):
    PROMPTS.append(msg)
    if len(PROMPTS) > 1:
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "end_turn"}})
        return
    for body in scenario.get("updates", []):
        update(sid, body)
    for used in scenario.get("usage", []):
        update(sid, {"sessionUpdate": "usage_update", "used": used, "size": scenario.get("size", 1000)})
    if scenario.get("wait_cancel"):
        import select
        deadline = __import__("time").monotonic() + 10
        while __import__("time").monotonic() < deadline:
            ready, _, _ = select.select([sys.stdin], [], [], 0.2)
            if not ready:
                continue
            got = receive()
            if got.get("method") == "session/cancel":
                send({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "cancelled"}})
                return
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "end_turn"}})
        return
    if scenario.get("garbage"):
        sys.stdout.write("not json at all\n")
        sys.stdout.flush()
    if scenario.get("unknown_request"):
        ask("u1", "fs/read_text_file", {"sessionId": sid, "path": "/etc/hosts"})
    if scenario.get("permission"):
        params = {"sessionId": sid,
                  "toolCall": {"toolCallId": "c9", "title": "git push origin HEAD", "kind": "execute",
                               "rawInput": {"CommandLine": "git push origin HEAD"}},
                  "options": [{"optionId": "allow", "name": "Allow", "kind": "allow_once"},
                              {"optionId": "deny", "name": "Deny", "kind": "reject_once"}],
                  "_meta": {"antigravity": {"autoReview": {"trigger": {"type": "force_ask_hook",
                                                                       "detail": "git push: needs the owner's yes"}}}}}
        if scenario.get("end_turn_while_asking"):
            send({"jsonrpc": "2.0", "id": "p1", "method": "session/request_permission", "params": params})
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"stopReason": "cancelled"}})
            return
        if scenario.get("two_permissions"):
            second = dict(params, toolCall=dict(params["toolCall"], toolCallId="c10", title="glab mr create"))
            send({"jsonrpc": "2.0", "id": "p1", "method": "session/request_permission", "params": params})
            send({"jsonrpc": "2.0", "id": "p2", "method": "session/request_permission", "params": second})
            answered = set()
            while len(answered) < 2:
                got = receive()
                if got.get("id") in ("p1", "p2") and "method" not in got:
                    answered.add(got["id"])
        elif scenario.get("exit_on_permission"):
            send({"jsonrpc": "2.0", "id": "p1", "method": "session/request_permission", "params": params})
            sys.exit(3)
        else:
            ask("p1", "session/request_permission", params)
    send({"jsonrpc": "2.0", "id": msg["id"], "result": {
        "stopReason": scenario.get("stop", "end_turn"),
        "usage": {"inputTokens": 120, "outputTokens": 30, "cachedReadTokens": 50, "thoughtTokens": 10,
                  "totalTokens": 200}}})


def main():
    sid = scenario.get("session", "s-new")
    while True:
        msg = receive()
        method = msg.get("method")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"protocolVersion": 1}})
        elif method == "session/new":
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": sid}})
        elif method == "session/load":
            sid = msg["params"]["sessionId"]
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {"sessionId": sid}})
        elif method == "session/set_config_option" and scenario.get("bad_model"):
            send({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32602, "message": "Unknown model ID: x"}})
        elif method in ("session/set_mode", "session/set_config_option"):
            send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
        elif method == "session/prompt":
            prompt(msg, sid)


main()
