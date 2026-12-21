"""Claude worker relay in the supervisor: interrupt at the threshold, handoff turn, fallback, successor."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import _paths
import asf_config
from asf_hub import dispatch, store
from test_hub_dispatch import FakeSpawner
from test_relay_steps import ORCH, RelayCase

SCRIPTS = str(Path(_paths.CORE_SCRIPTS))


def worker_script(used: int, seconds: float = 1.0, done: bool = False) -> str:
    """A fake `claude -p`: one init line, one answer with `used` context tokens, then it idles and exits."""
    lines = [{"type": "system", "subtype": "init", "session_id": "0a1b2c3d-1111-2222", "model": "claude-test"},
             {"type": "assistant", "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "x"}],
                                               "usage": {"input_tokens": used, "cache_read_input_tokens": 0,
                                                         "cache_creation_input_tokens": 0, "output_tokens": 1}}}]
    post = ""
    if done:
        post = (f"import sys; sys.path.insert(0, {SCRIPTS!r}); from asf_hub.store import Hub; "
                "Hub().set_status(__import__('os').environ['ASF_HUB_SESSION'], 'done', 'finished'); ")
    return (f"import json, time; {post}" + "".join(f"print(json.dumps({line!r}), flush=True); " for line in lines)
            + f"time.sleep({seconds})")


class ClaudeRelayCase(RelayCase):
    def orch_with(self, **relay) -> dict:
        return asf_config.orchestration_config({"orchestration": {"relay": {"window": {"default": 1000}, **relay}}})

    def handoff_argv(self, write: bool = True):
        def argv(run: dict, conversation: str, prompt: str) -> list[str]:
            self.handoff_calls.append((conversation, prompt))
            if not write:
                return [sys.executable, "-c", "pass"]
            path = str(self.brief.parent / "handoff-1.md")
            code = (f"import sys; sys.path.insert(0, {SCRIPTS!r}); from asf_hub.store import Hub; "
                    f"open({path!r}, 'w').write('## Done\\n- part\\n\\n## Next\\n- rest\\n'); "
                    f"Hub().post({run['name']!r}, 'handoff written', to={ORCH!r}, kind='done', ref={path!r})")
            return [sys.executable, "-c", code]
        return argv

    def supervise(self, script: str, orch: dict, write: bool = True) -> int:
        self.handoff_calls: list[tuple[str, str]] = []
        self.successors = FakeSpawner(pid=5151)
        return dispatch.supervise(self.hub, self.wrun["id"], argv=[sys.executable, "-c", script], orch=orch,
                                  spawner=self.successors, relay_argv=self.handoff_argv(write), poll=0.05)

    def interrupts(self) -> list[dict]:
        return [dict(r) for r in self.hub.db.execute("SELECT * FROM messages WHERE sender = ? AND mode = 'interrupt'",
                                                     (store.SYSTEM,))]


class ClaudeRelayTest(ClaudeRelayCase):
    def test_a_worker_that_finishes_below_the_threshold_ends_as_today(self):
        code = self.supervise(worker_script(100, 0.3, done=True), self.orch_with(at=0.7))
        self.assertEqual(code, 0)
        self.assertEqual(self.interrupts(), [])
        self.assertEqual(self.handoff_calls, [])
        self.assertEqual(self.successors.calls, [])
        self.assertEqual(self.hub.session(self.wrun["name"])["state"], "done")
        self.assertFalse((self.brief.parent / "handoff-1.md").exists())

    def test_crossing_the_threshold_interrupts_runs_the_handoff_turn_and_starts_a_successor(self):
        self.commit("export.py")
        code = self.supervise(worker_script(900, 0.6), self.orch_with(at=0.7))
        self.assertEqual(code, 0)
        self.assertEqual(len(self.interrupts()), 1)
        self.assertEqual(self.interrupts()[0]["recipient"], self.wrun["name"])
        [(conversation, prompt)] = self.handoff_calls
        self.assertEqual(conversation, "0a1b2c3d-1111-2222")
        self.assertIn(str(self.brief.parent / "handoff-1.md"), prompt)
        self.assertEqual(len(self.successors.calls), 1)
        self.assertNotEqual(self.hub.session(self.wrun["name"])["state"], "blocked")
        self.assertIn("handoff turn", Path(self.wrun["log"]).read_text(encoding="utf-8"))

    def test_a_handoff_turn_that_never_posts_done_gets_the_fallback_and_a_successor(self):
        orch = self.orch_with(at=0.7, handoffTimeout="1s")
        self.supervise(worker_script(900, 0.3), orch, write=False)
        text = (self.brief.parent / "handoff-1.md").read_text(encoding="utf-8")
        self.assertIn("written by the supervisor", text)
        self.assertEqual(len(self.successors.calls), 1)

    def test_a_stopped_worker_gets_no_successor(self):
        def stop_soon() -> None:
            time.sleep(0.3)
            self.hub.db.execute("UPDATE runs SET state = 'stopped' WHERE id = ?", (self.wrun["id"],))
        threading.Thread(target=stop_soon).start()
        self.supervise(worker_script(900, 0.8), self.orch_with(at=0.7))
        self.assertEqual(self.successors.calls, [])

    def test_relay_off_never_interrupts(self):
        self.supervise(worker_script(900, 0.3), self.orch_with(at=0))
        self.assertEqual(self.interrupts(), [])
        self.assertEqual(self.handoff_calls, [])
        self.assertEqual(self.successors.calls, [])


if __name__ == "__main__":
    import unittest
    unittest.main()
