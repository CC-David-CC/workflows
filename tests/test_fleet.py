import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peer import peer

from workflows.__main__ import main, parser, run
from workflows.desktop import stage
from workflows.fleet import arguments, route
from workflows.runtime import Limits, WorkflowError


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.folder / "run"
        self.limits = Limits()
        self.entry = os.environ.get("QCODEX_LAUNCHER_BIN")
        self.trace = self.enterContext(peer(self.folder))

    def send(self, op, args):
        return route(self.state, self.limits, dict(op=op, args=args))

    def test_carry_to_an_earlier_checkpoint_via_menu(self):
        self.assertIsNone(self.send("tree", ""))
        self.assertIsNone(self.send("btw", "--on llm-49-gpu Hello"))
        self.assertIn("pcc_prepare", self.send("tree", "pcc")["body"])
        self.send("btw", "--on pcc --base Facts")
        first = self.send("btw", "--on pcc --as origin What's up?")
        self.assertIn("origin · complete", first["body"])
        self.send("btw", "--on pcc --from origin --as deeper What else?")
        menu = self.send("tree", "pcc deeper")
        self.assertIn("next", menu["body"])
        action = next(opt["action"] for opt in menu["options"] if "bring" in opt["action"])
        targets = route(self.state, self.limits, action)
        draft = next(
            opt["action"]["draft"] for opt in targets["options"] if opt["label"] == "origin · quote"
        )
        self.assertEqual(draft, '/btw --on pcc --from origin --quote deeper "')
        answer = self.send("btw", draft[5:] + 'ex" Check.')
        self.assertEqual(self.send("btw", draft[5:] + 'ex" Check.'), answer)
        self.assertIn('"quotes": ["ex"]', self.trace[-1]["prompt"])
        self.assertEqual(len(self.trace), 3)
        self.assertIn("origin", self.send("jobs", "pcc origin")["body"])
        self.assertIn("options", self.send("tree", "pcc"))
        with self.assertRaises(WorkflowError):
            self.send("btw", "--on pcc --quote origin invalid quote")
        self.assertEqual(arguments("don't change   spacing")["prompt"], "don't change   spacing")

    def test_tool_lookahead_from_chat_with_explicit_limits(self):
        for args in ("--max-requests 2", "--tools --max-requests 0", "--max-tokens 20000"):
            with self.assertRaises(WorkflowError):
                self.send("btw", "--on pcc " + args + " Invalid")
        self.assertFalse(self.trace.rows)
        ask = "--on pcc --tools --as review --max-requests 2 --ahead --max-tokens 300 Check."
        reply = self.send("btw", ask)
        self.assertIn("base → review · complete", reply["body"])
        self.assertEqual(reply["body"].count("2 requests"), 3)
        self.assertEqual(self.send("btw", ask), reply)
        self.assertEqual(len(self.trace.rows), 4)
        self.assertNotEqual(arguments("Check.")["name"], arguments("--tools Check.")["name"])

    def test_default_launch_and_strict_mode(self):
        with (
            patch("workflows.__main__.launch") as launch,
            patch("sys.argv", ["workflows"]),
            patch.dict(os.environ, XDG_STATE_HOME=str(self.folder)),
        ):
            launch.return_value = None
            self.assertEqual(main(), 0)
            self.assertEqual(launch.call_args.args[0], "qcodex")
            self.assertFalse(launch.call_args.kwargs["with_qcodex"])
            run(parser().parse_args(["codex"]))
            self.assertTrue(launch.call_args.kwargs["with_qcodex"])
            run(parser().parse_args(["codex", "--single-agent"]))
            self.assertFalse(launch.call_args.kwargs["with_qcodex"])
            self.assertIn("features.multi_agent=false", launch.call_args.args[1])
            self.assertIn("features.multi_agent_v2=false", launch.call_args.args[1])
            run(parser().parse_args(["codex", "--no-qcodex"]))
            self.assertEqual(launch.call_args.args[1], [])
            self.assertFalse(launch.call_args.kwargs["with_qcodex"])

    def test_cli_graph_reopens_offline_and_escapes_prompts(self):
        def invoke(*args):
            return run(parser().parse_args([args[0], "--state", str(self.state), *args[1:]]))

        invoke("prepare", "--context", "</script><script>bad()</script>", "--branches", "4")
        invoke("fork", "a", "First")
        invoke("fork", "b", "Back", "--quote", "a", "h")
        with patch.dict(os.environ, QCODEX_LAUNCHER_BIN="/missing"):
            target = self.folder / "out.html"
            self.assertEqual(invoke("graph", "--html", str(target))["nodes"], 3)
            self.assertEqual(invoke("status")["limits"]["branches"], 4)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertNotIn("</script><script>bad()", target.read_text())
            self.assertNotIn(os.environ["QCODEX_LAUNCHER_BIN"], target.read_text())
            with self.assertRaises(FileExistsError):
                invoke("graph", "--html", str(target))

    @unittest.skipUnless(
        os.getenv("QCODEX_LAUNCHER_BIN"), "Set QCODEX_LAUNCHER_BIN to check the paired release"
    )
    def test_installed_desktop_release_and_helper(self):
        entry = Path(self.entry)
        folder = self.folder / "overlay"
        folder.mkdir()
        staged = stage(entry, folder, self.state, self.limits)
        self.assertIsNotNone(staged)
        # Exercise the staged native wrapper and fleet helper without starting a WebOS session.
        native = folder / "runtime/bin/codex"
        version = subprocess.check_output([native, "--version"], text=True, timeout=10)
        self.assertIn("codex", version.lower())
        helper = folder / "workflows-helper"
        payload = json.dumps(dict(action=dict(op="btw", args="--on pcc Hello")))
        data = subprocess.check_output([helper, "fleet-ui"], input=payload, text=True, timeout=20)
        self.assertIn("complete", json.loads(data)["body"])
        self.assertEqual(len(self.trace), 1)
        self.assertTrue((folder / "launcher/qcodex.py").is_file())

    @unittest.skipUnless(os.getenv("QCODEX_LAUNCHER_BIN"), "Requires a paired release")
    def test_update_never_replaces_working_client_on_failed_check(self):
        from workflows.desktop import CRAFT, digest
        from workflows.release import selected_launcher, use

        entry = Path(self.entry)
        original = (entry.with_name("qcodex-base") if digest(entry) == CRAFT else entry).resolve()
        with patch.dict(os.environ, XDG_DATA_HOME=str(self.folder)):
            self.assertIsNone(selected_launcher())
            self.assertIn("0.179.0", use(original.parent.parent))
            self.assertEqual(selected_launcher(), original)
            with self.assertRaises(ValueError):
                use(self.folder)
            self.assertEqual(selected_launcher(), original)
