"""
Browser tests of the website (navigation, search, history, watchlist, cameras,
failures, responsive layouts, PWA) - see tests/e2e/run.mjs for the scenarios.

They need Node.js 22+ and Chrome or Edge, and are skipped when either is missing
or when SENTRIX_E2E=0. Set SENTRIX_E2E_SHOTS=<folder> to keep screenshots.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BROWSERS = [
    os.environ.get("SENTRIX_E2E_BROWSER", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    shutil.which("google-chrome") or "", shutil.which("chromium") or "", shutil.which("chromium-browser") or "",
]


def find_browser() -> str:
    return next((path for path in BROWSERS if path and Path(path).is_file()), "")


def node_version() -> int:
    node = shutil.which("node")
    if not node:
        return 0
    try:
        text = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=20).stdout
        return int(text.strip().lstrip("v").split(".")[0])
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0


class BrowserTests(unittest.TestCase):
    def test_dashboard_in_a_real_browser(self):
        if os.environ.get("SENTRIX_E2E", "1") == "0":
            self.skipTest("switched off with SENTRIX_E2E=0")
        browser = find_browser()
        if not browser:
            self.skipTest("Chrome or Edge not found (set SENTRIX_E2E_BROWSER)")
        if node_version() < 22:
            self.skipTest("Node.js 22 or newer not found")

        command = [shutil.which("node"), str(ROOT / "tests" / "e2e" / "run.mjs"),
                   "--browser", browser, "--python", sys.executable]
        if os.environ.get("SENTRIX_E2E_SHOTS"):
            command += ["--shots", os.environ["SENTRIX_E2E_SHOTS"]]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=900,
                              encoding="utf-8", errors="replace")
        lines = [line for line in done.stdout.strip().splitlines() if line.startswith("{")]
        self.assertTrue(lines, f"no result from the browser run:\n{done.stderr[-2000:]}")
        summary = json.loads(lines[-1])
        failures = [f"{r['name']}: {r.get('error', '')}" for r in summary["results"] if not r["ok"]]
        self.assertEqual(failures, [], "\n" + "\n".join(failures))
        self.assertGreaterEqual(summary["passed"], 16)


if __name__ == "__main__":
    unittest.main()
