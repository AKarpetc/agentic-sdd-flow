"""asf-console: runs tests/console_page in headless Chrome where playwright-core and Chrome are installed."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

import _paths

SUITE = Path(__file__).resolve().parent / "console_page" / "page.test.mjs"
CHROME = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/opt/google/chrome/chrome")


def playwright_core() -> str | None:
    """The playwright-core of the html-docs skill: this checkout's, else an installed core plugin's."""
    tail = Path("skills") / "html-docs" / "scripts" / "node_modules" / "playwright-core"
    installed = Path.home() / ".claude" / "plugins" / "cache" / "agentic-sdd-flow" / "agentic-sdd-flow"
    found = [Path(_paths.CORE_ROOT) / tail, *(version / tail for version in installed.glob("*"))]
    return os.environ.get("ASF_PLAYWRIGHT_CORE") or next((str(p) for p in found if p.is_dir()), None)


@unittest.skipUnless(shutil.which("node") and playwright_core() and any(map(os.path.exists, CHROME)),
                     "needs Node, Chrome and the html-docs node_modules")
class BrowserTest(unittest.TestCase):
    def test_the_page_in_a_browser(self):
        out = subprocess.run(["node", "--test", "--test-reporter=tap", str(SUITE)], capture_output=True, text=True,
                             env={**os.environ, "ASF_PLAYWRIGHT_CORE": playwright_core() or ""}, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertGreater(int(re.search(r"^# pass (\d+)", out.stdout, re.MULTILINE).group(1)), 10)


if __name__ == "__main__":
    unittest.main()
