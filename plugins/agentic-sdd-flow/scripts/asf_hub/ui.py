"""Local page of the session hub: sessions, runs, locks, notes, the feed and a form to message sessions.

The server binds 127.0.0.1 only; every route needs the per-run token, and writes also need a local Host."""
from __future__ import annotations

import hashlib
import hmac
import html
import http.server
import json
import sqlite3
from collections.abc import Callable, Sequence
from urllib.parse import parse_qs, urlencode, urlsplit

from . import dispatch, notes
from .store import KINDS, Hub, HubError, age_text, local_time

HOST = "127.0.0.1"
PAGE_SENDER = "human"
POLL_MS = 15000
RUNS_LIMIT = 20
MAX_BODY = 64 * 1024
STATE_COLOR = {"working": "#16a34a", "blocked": "#dc2626", "waiting": "#d97706", "idle": "#a8a29e",
               "done": "#2563eb"}

CSS = """
:root{--bg:#f5f5f4;--fg:#1c1917;--mut:#78716c;--line:#e7e5e4;--acc:#2563eb;--card:#fff;--attn:#fffbeb}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--mut:#a8a29e;--line:#3f3a36;--acc:#60a5fa;--card:#262220;--attn:#2a2113}}
*{box-sizing:border-box}
body{background:var(--bg);color:var(--fg);font:15px/1.45 -apple-system,system-ui,sans-serif;max-width:1040px;margin:0 auto;padding:24px 16px 64px}
header{display:flex;gap:12px;align-items:flex-end;justify-content:space-between;flex-wrap:wrap;margin-bottom:12px}
h1{font-size:24px;margin:0} h2{font-size:17px;margin:24px 0 8px} .meta{color:var(--mut);font-size:12px}
a{color:var(--acc)} .ok{color:var(--mut);margin:0} .err{color:#dc2626} .mono{font-family:ui-monospace,monospace}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden;font-size:13px}
td,th{text-align:left;padding:6px 12px;border-bottom:1px solid var(--line);vertical-align:top} th{color:var(--mut);font-weight:500}
button{font:inherit;font-size:13px;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;padding:4px 12px;cursor:pointer}
input,select,textarea{font:inherit;font-size:13px;border:1px solid var(--line);background:var(--bg);color:var(--fg);border-radius:6px;padding:4px 8px}
textarea{width:100%;min-height:60px;margin:8px 0}
.st{font-size:12px;font-weight:600;color:#fff;border-radius:4px;padding:1px 8px;background:var(--c)}
tr.lost td{color:var(--mut)} tr.lost .nm::after{content:" · lost";color:#dc2626;font-weight:400}
tr.away .nm::after{content:" · away";color:var(--mut);font-weight:400}
tr.stale td{color:var(--mut);background:var(--attn)}
.tag{font-size:11px;border:1px solid var(--line);border-radius:4px;padding:0 6px;margin-left:6px}
.msg{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 14px;margin:6px 0}
.msg.k-alert{border-color:#dc2626} .msg.k-event{border-left:4px solid #7c3aed}
.msg.k-request,.msg.k-question{border-left:4px solid #d97706} .msg.k-done{border-left:4px solid #2563eb}
td .text{margin:4px 0;white-space:pre-wrap;overflow-wrap:anywhere} .notes .mono{overflow-wrap:anywhere}
.msg .text{margin:4px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}
form.new{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px;margin:10px 0}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.chips{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px}
a.chip{text-decoration:none;border:1px solid var(--line);border-radius:999px;padding:1px 10px;font-size:13px}
a.chip.on{background:var(--acc);color:#fff;border-color:var(--acc)}
"""

JS = """
const Q=s=>document.querySelector(s),MSG=Q('#msg');
async function api(path,fields){const b=new URLSearchParams({...fields,token:TOKEN});
 try{const r=await fetch('/api/'+path,{method:'POST',body:b});
  if(r.ok)return r.json();const j=await r.json().catch(()=>({}));MSG.textContent=j.error||('error '+r.status)}
 catch(e){MSG.textContent='the hub page server is not answering'}return null}
const F=Q('form.new');
F.onsubmit=async e=>{e.preventDefault();if(!F.text.value.trim())return F.text.focus();
 const f={to:F.to.value||'all',kind:F.kind.value,project:F.project.value,text:F.text.value};
 if(await api('post',f))location.reload()};
F.text.onkeydown=e=>{if(e.key==='Enter'&&(e.metaKey||e.ctrlKey)){e.preventDefault();F.requestSubmit()}};
document.querySelectorAll('button.unlock').forEach(b=>b.onclick=async()=>{
 if(b.dataset.stale!=='1'&&!confirm('Unlock '+b.dataset.key+'? Its holder is still active.'))return;
 if(await api('unlock',{key:b.dataset.key}))location.reload()});
document.querySelectorAll('button.archive').forEach(b=>b.onclick=async()=>{
 if(await api('archive',{id:b.dataset.id}))location.reload()});
setInterval(async()=>{if(F.text.value.trim()||document.activeElement===F.text)return;
 try{const q=new URLSearchParams({since:HUB.last,project:HUB.project,token:TOKEN});
  const r=await fetch('/api/feed?'+q);if(!r.ok)return;const j=await r.json();
  if(j.page_version!==HUB.version)location.reload()}catch(e){}},POLL);
"""


def _e(value: object) -> str:
    """Text escaped for HTML content and quoted attributes."""
    return html.escape(str(value if value is not None else ""), quote=True)


def _js(value: object) -> str:
    """A value as a JavaScript literal that cannot close the surrounding script element."""
    return json.dumps(value, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")


def page_version(snapshot: dict, runs: list[dict], found: Sequence[dict]) -> str:
    """Changes when the snapshot, a run's state or a note changes, so the polling page knows to redraw."""
    sig = [snapshot["version"], [(r["id"], r["state"], r["alive"], r["exit_code"]) for r in runs],
           [(n["id"], n["updated_at"]) for n in found]]
    return hashlib.sha1(json.dumps(sig).encode()).hexdigest()[:16]


def _sessions(sessions: list[dict]) -> str:
    """The sessions table; the row class is the session's presence."""
    if not sessions:
        return "<p class=ok>No sessions yet.</p>"
    rows = "".join(
        f'<tr class="{_e(s["presence"])}"><td class=nm>{_e(s["name"])}</td><td>{_e(s["tool"])}</td>'
        f'<td>{_e(s["project"])}</td><td><span class=st style="--c:{STATE_COLOR.get(s["state"], "#a8a29e")}">'
        f'{_e(s["state"])}</span></td><td>{_e(s["status"])}'
        + (f'<div class=meta>{_e(s["task"])}</div>' if s["task"] else "")
        + f'</td><td class=meta>{_e(age_text(s["age_min"]))}</td></tr>' for s in sessions)
    return ("<table><tr><th>Session</th><th>Tool</th><th>Project</th><th>State</th><th>Status and task</th>"
            f"<th>Seen</th></tr>{rows}</table>")


def _runs(runs: list[dict]) -> str:
    """The recent worker runs table."""
    if not runs:
        return "<p class=ok>No runs.</p>"
    rows = "".join(
        f'<tr><td>#{_e(r["id"])}</td><td class=nm>{_e(r["name"])}</td><td>{_e(r["tool"])}</td>'
        f'<td>{_e(r["card"])}' + (f'<div class=meta>{_e(r["branch"])}</div>' if r.get("branch") else "")
        + f'</td><td>{_e(r["state"])}</td><td>'
        + ("alive" if r["alive"] else (f'code {_e(r["exit_code"])}' if r["exit_code"] is not None else "—"))
        + f'</td><td class=meta>{_e(local_time(r["started_at"]))}</td><td class="meta mono">{_e(r["log"])}</td></tr>'
        for r in runs)
    return ("<table><tr><th>Run</th><th>Worker</th><th>Tool</th><th>Task</th><th>State</th><th>Process</th>"
            f"<th>Started</th><th>Log</th></tr>{rows}</table>")


def _locks(locks: list[dict]) -> str:
    """The locks table; a stale lock (holder lost or done) is marked, and every lock has an Unlock button."""
    if not locks:
        return "<p class=ok>No locks.</p>"
    rows = "".join(
        f'<tr class="{"stale" if lk.get("stale") else "live"}"><td class=mono>{_e(lk["key"])}</td>'
        f'<td>{_e(lk["owner"])}'
        + (f'<div class=meta>stale: {_e(lk["stale_reason"])}</div>' if lk.get("stale") else "")
        + f'</td><td>{_e(local_time(lk["expires_at"]))}</td><td>{_e(lk["note"])}</td>'
        f'<td><button class=unlock data-key="{_e(lk["key"])}" data-stale="{1 if lk.get("stale") else 0}">Unlock</button>'
        '</td></tr>' for lk in locks)
    return f"<table><tr><th>Key</th><th>Held by</th><th>Until</th><th>Note</th><th></th></tr>{rows}</table>"


def _notes(found: Sequence[dict]) -> str:
    """The notes table; Archive takes a note that no longer holds out of it."""
    if not found:
        return "<p class=ok>No notes.</p>"
    def link(target: str) -> str:
        shown = f'<a href="{_e(target)}" rel=noreferrer>{_e(target)}</a>' if notes.URL_RE.match(target) else _e(target)
        return f"<div class='meta mono'>{shown}</div>"
    rows = "".join(
        f'<tr><td>#{_e(n["id"])}</td><td>{_e(n["project"])}<div class=meta>{_e(n["ref"])}</div></td>'
        f'<td><b>{_e(n["title"])}</b><div class=text>{_e(n["text"])}</div>{"".join(map(link, n["links"]))}</td>'
        f'<td class=meta>{_e(local_time(n["updated_at"]))}<br>{_e(n["updated_by"])}</td>'
        f'<td><button class=archive data-id="{_e(n["id"])}">Archive</button></td></tr>' for n in found)
    return f"<table class=notes><tr><th>Note</th><th>Project</th><th>What</th><th>Updated</th><th></th></tr>{rows}</table>"


def _message(m: dict) -> str:
    """One feed message."""
    where = f'<span class=tag>{_e(m["project"])}</span>' if m["project"] else ""
    ref = f' · <span class=mono>{_e(m["ref"])}</span>' if m.get("ref") else ""
    return (f'<div class="msg k-{_e(m["kind"])}" id="m-{_e(m["id"])}"><div class=meta>#{_e(m["id"])} · '
            f'{_e(local_time(m["at"]))} · <b>{_e(m["sender"])}</b> → {_e(m["recipient"])}'
            f'<span class=tag>{_e(m["kind"])}</span>{where}{ref}</div><div class=text>{_e(m["text"])}</div></div>')


def _chips(projects: list[str], project: str, token: str) -> str:
    """Project filter links; the empty project is every project."""
    def href(p: str) -> str:
        return "/?" + urlencode({"token": token, **({"project": p} if p else {})})
    return "".join(f'<a class="chip{" on" if p == project else ""}" href="{_e(href(p))}">{_e(p) or "all"}</a>'
                   for p in ["", *projects])


def _form(sessions: list[dict], projects: list[str], project: str) -> str:
    """The form that posts a message from the page as the `human` session."""
    names = "".join(f'<option value="{_e(s["name"])}">' for s in sessions)
    kinds = "".join(f"<option>{k}</option>" for k in KINDS)
    plist = "".join(f'<option value="{_e(p)}">' for p in projects)
    return (f'<form class=new><div class=row><label class=meta>to <input name=to list=names value=all></label>'
            f'<label class=meta>project <input name=project list=projects value="{_e(project)}"></label>'
            f'<label class=meta>kind <select name=kind>{kinds}</select></label></div>'
            f'<textarea name=text placeholder="Message to the sessions (Cmd/Ctrl+Enter sends)"></textarea>'
            f'<div class=row><button>Send</button><span class=meta>sent as {PAGE_SENDER}</span></div></form>'
            f'<datalist id=names><option value=all>{names}</datalist><datalist id=projects>{plist}</datalist>')


def render_page(snapshot: dict, runs: list[dict], token: str, project: str | None,
                found: Sequence[dict] = ()) -> str:
    """The whole page: sessions, runs, locks, notes, the message form and the feed, polling /api/feed every 15 s."""
    project = project or ""
    sessions, locks, messages = snapshot["sessions"], snapshot["locks"], snapshot["messages"]
    used = {s["project"] for s in sessions} | {m["project"] for m in messages} | {n["project"] for n in found} | {project}
    projects = sorted((p for p in used if p), key=str.lower)
    feed = "".join(_message(m) for m in reversed(messages)) or "<p class=ok>No messages.</p>"
    hub = {"last": snapshot["last_id"], "version": page_version(snapshot, runs, found), "project": project}
    return (f'<!doctype html><html lang=en><head><meta charset=utf-8>'
            f'<meta name=viewport content="width=device-width,initial-scale=1"><title>Session hub</title>'
            f'<style>{CSS}</style></head><body><header><div><h1>Session hub</h1><div class=meta>who works on what, '
            f'locks and messages of the agent sessions · a session unseen for over 2 h is lost · refreshes every '
            f'15 s</div></div><span id=msg class=err></span></header>'
            f'<h2>Sessions · {len(sessions)}</h2>{_sessions(sessions)}'
            f'<h2>Runs · {len(runs)}</h2>{_runs(runs)}'
            f'<h2>Locks · {len(locks)}</h2>{_locks(locks)}'
            f'<h2>Notes · {len(found)}</h2>{_notes(found)}'
            f'<h2>Message sessions</h2>{_form(sessions, projects, project)}'
            f'<h2>Feed</h2><div class=chips>{_chips(projects, project, token)}</div>{feed}'
            f'<script>const TOKEN={_js(token)},HUB={_js(hub)},POLL={POLL_MS};{JS}</script></body></html>')


def _found(h: Hub, project: str | None) -> list[dict]:
    return notes.find(h, [project] if project else None)


def page_url(port: int, token: str, project: str | None) -> str:
    """The page address the `ui` command prints."""
    return f"http://{HOST}:{port}/?" + urlencode({"token": token, **({"project": project} if project else {})})


class Handler(http.server.BaseHTTPRequestHandler):
    """Routes of the page; the server carries the token and the hub factory."""

    server: PageServer
    timeout = 10

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002  (the base class's name)
        """Requests carry the token in the query, so they are not logged."""

    def _send(self, code: int, body: str, ctype: str = "application/json") -> None:
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code: int, data: object) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False))

    def _allowed(self, token: str | None) -> bool:
        """The Host names this server (against DNS rebinding) and the token matches."""
        port = self.server.server_address[1]
        host_ok = self.headers.get("Host", "") in (f"{HOST}:{port}", f"localhost:{port}")
        return host_ok and hmac.compare_digest((token or "").encode(), self.server.token.encode())

    def _hub(self, action: Callable[[Hub], tuple[int, object]]) -> None:
        """Runs one action on a fresh hub connection; hub errors become 400, a database error 500."""
        try:
            h = self.server.hub_factory()
        except (HubError, sqlite3.Error) as exc:
            return self._json(500, {"error": f"hub database: {exc}"})
        try:
            code, data = action(h)
        except HubError as exc:
            code, data = 400, {"error": str(exc)}
        except sqlite3.Error as exc:
            code, data = 500, {"error": f"hub database: {exc}"}
        finally:
            h.close()
        if isinstance(data, str):
            return self._send(code, data, "text/html")
        return self._json(code, data)

    def do_GET(self) -> None:  # noqa: N802  (http.server's name)
        url = urlsplit(self.path)
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path not in ("/", "/api/feed"):
            return self._json(404, {"error": "no such page"})
        if not self._allowed(qs.get("token")):
            return self._json(403, {"error": "forbidden: open the address asf-hub ui printed"})
        project = qs.get("project") or None
        if url.path == "/":
            def page(h: Hub) -> tuple[int, object]:
                return 200, render_page(h.snapshot(0, project), dispatch.runs(h, limit=RUNS_LIMIT),
                                        self.server.token, project, _found(h, project))
            return self._hub(page)
        try:
            since = int(qs.get("since") or 0)
        except ValueError:
            return self._json(400, {"error": "since: a message id"})

        def feed(h: Hub) -> tuple[int, object]:
            snap, runs = h.snapshot(since, project), dispatch.runs(h, limit=RUNS_LIMIT)
            return 200, {**snap, "runs": runs, "page_version": page_version(snap, runs, _found(h, project))}
        return self._hub(feed)

    def do_POST(self) -> None:  # noqa: N802  (http.server's name)
        path = urlsplit(self.path).path
        if path not in ("/api/unlock", "/api/post", "/api/archive"):
            return self._json(404, {"error": "no such action"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json(400, {"error": "bad Content-Length"})
        if length < 0 or length > MAX_BODY:
            return self._json(413, {"error": f"the form is larger than {MAX_BODY} bytes"})
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode("utf-8", "replace")).items()}
        if not self._allowed(form.get("token")):
            return self._json(403, {"error": "forbidden: open the address asf-hub ui printed"})
        if path == "/api/unlock":
            return self._hub(lambda h: (200, h.release(PAGE_SENDER, form.get("key", ""), force=True)))

        if path == "/api/archive":
            if not form.get("id", "").isdecimal():
                return self._json(400, {"error": "id: a note's number"})
            return self._hub(lambda h: (200, notes.archive(h, PAGE_SENDER, int(form["id"]))))

        def post(h: Hub) -> tuple[int, object]:
            h.join(PAGE_SENDER, "human")
            return 200, h.post(PAGE_SENDER, form.get("text", ""), form.get("to"), form.get("project"),
                               form.get("kind") or "update")
        return self._hub(post)


class PageServer(http.server.ThreadingHTTPServer):
    """The page server with its token and the hub factory each request opens."""

    daemon_threads = True

    def __init__(self, port: int, token: str, hub_factory: Callable[[], Hub]):
        super().__init__((HOST, port), Handler)
        self.token, self.hub_factory = token, hub_factory


def make_server(port: int, token: str, hub_factory: Callable[[], Hub] = Hub) -> http.server.ThreadingHTTPServer:
    """A page server bound to 127.0.0.1; port 0 picks a free one."""
    return PageServer(port, token, hub_factory)


def _print_now(line: str) -> None:
    """Prints a line and flushes it, so a piped `ui` shows its address before it starts serving."""
    print(line, flush=True)


def serve(port: int, token: str, project: str | None = None, out: Callable[[str], None] = _print_now) -> int:
    """Prints the page address and serves until Ctrl-C; 0 on a clean stop."""
    server = make_server(port, token)
    try:
        out(page_url(server.server_address[1], token, project))
        server.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        server.server_close()
    return 0
