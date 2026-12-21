"""The hub's own supervisor may end a worker's turn; nobody else may use its name."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import _paths  # noqa: F401  (puts the core scripts/ on sys.path)
from asf_hub import store
from asf_hub.store import Hub, HubError


class SystemSenderTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.hub = Hub(Path(tmp.name) / "hub.db")
        self.addCleanup(self.hub.close)
        self.hub.join("w1", "claude")

    def test_the_hub_itself_may_interrupt_a_worker(self):
        msg = self.hub.post(store.SYSTEM, "context at 71%: stop here", to="w1", kind="request", mode="interrupt",
                             system=True)
        self.assertEqual((msg["sender"], msg["mode"]), ("asf-hub", "interrupt"))

    def test_nobody_may_join_as_the_hub(self):
        with self.assertRaisesRegex(HubError, 'reserved for the hub itself'):
            self.hub.join(store.SYSTEM, "claude")

    def test_other_sessions_still_may_not_interrupt(self):
        with self.assertRaisesRegex(HubError, "only a human session"):
            self.hub.post("w1", "stop", to="w1", mode="interrupt")


if __name__ == "__main__":
    unittest.main()
