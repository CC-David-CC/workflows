"""Optional Linux terminal smoke test. The model and billing helper both run on loopback or locally."""

import fcntl
import json
import os
import pty
import select
import struct
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

from test_clients import responses


@unittest.skipUnless(
    os.environ.get("WORKFLOWS_TEST_TUI") == "1" and os.environ.get("QCODEX_BIN"),
    "set WORKFLOWS_TEST_TUI=1 and QCODEX_BIN for the Linux /btw check",
)
class TerminalTests(unittest.TestCase):
    def test_catalog_worker_requests_receipts_and_sends_the_fork_parent(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        codex = home / ".codex"
        codex.mkdir()
        (codex / "config.toml").write_text(
            f"check_for_update_on_startup = false\n[projects.{json.dumps(str(home))}]\n"
            'trust_level="trusted"\n'
        )
        helper = home / "helper"
        helper.write_text(
            '#!/bin/sh\nprintf "%s\\n" "$*" >> "$HOME/receipts"\necho "Fixture receipt 12 CC"\n'
        )
        helper.chmod(0o700)
        receipts = home / "receipts"
        model = "nemochonk-llm-60-gpu"
        requests, args = self.enterContext(responses([], provider_name="WebOS Qcodex", model=model))
        env = dict(
            HOME=str(home),
            CODEX_HOME=str(codex),
            PATH=os.environ["PATH"],
            TERM="xterm-256color",
            LANG="C.UTF-8",
            QCODEX_LAUNCHER="qcodex",
            QCODEX_PLACEMENT_HELPER=str(helper),
            QCODEX_WORKERS=model,
        )
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 45, 144, 0, 0))
        # Attach a controlling terminal in a separate process. The HTTP fixture
        # uses a thread, so avoid running Python in a preexec_fn.
        attach = (
            "import fcntl,os,sys,termios\n"
            "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
            "os.execv(sys.argv[1],sys.argv[1:])"
        )
        binary = str(Path(os.environ["QCODEX_BIN"]).resolve())
        try:
            proc = subprocess.Popen(
                [sys.executable, "-I", "-c", attach, binary, "--no-alt-screen", *args, "First turn."],
                env=env,
                cwd=home,
                start_new_session=True,
                stdin=slave,
                stdout=slave,
                stderr=slave,
            )
        finally:
            os.close(slave)
        self.addCleanup(proc.wait, 5)
        self.addCleanup(proc.kill)
        screen, calls, asked = bytearray(), [], False
        deadline = time.monotonic() + 25
        while proc.poll() is None and time.monotonic() < deadline:
            if select.select([master], [], [], 0.1)[0]:
                chunk = os.read(master, 16384)
                if b"\x1b[6n" in chunk:
                    os.write(master, b"\x1b[1;1R")
                screen.extend(chunk)
            if not asked and b"Fixture receipt 12 CC" in screen:
                asked = True
                os.write(master, b"/btw Follow up.")
                time.sleep(0.25)
                os.write(master, b"\r")
            if receipts.exists():
                calls = [s for s in receipts.read_text().splitlines() if s.startswith("turn-usage ")]
                if len(calls) >= 2:
                    break
        self.assertTrue(asked, "the ordinary turn did not display a receipt")
        self.assertEqual(len(calls), 2)
        # Automatic thread titles can generate auxiliary requests with their own IDs.
        metadata = {r["client_metadata"]["turn_id"]: r["client_metadata"] for r in requests}
        parent, child = [metadata[call.split("--turn ")[1].split()[0]] for call in calls]
        for call, turn in zip(calls, (parent, child), strict=True):
            self.assertIn("--thread " + turn["thread_id"], call)
            self.assertIn("--summary", call)
        self.assertNotEqual(parent["thread_id"], child["thread_id"])
        details = json.loads(child["x-codex-turn-metadata"])
        self.assertEqual(details["forked_from_thread_id"], parent["thread_id"])
        self.assertEqual(details["thread_id"], child["thread_id"])
        self.assertEqual(details["turn_id"], child["turn_id"])
