"""Ordinary Codex sessions need just a task and an optional prior result."""

import asyncio
import json
import os
import tempfile
import tomllib
import unittest
from contextlib import chdir
from pathlib import Path
from unittest.mock import patch

from peer import peer

from workflows.assist import assistant
from workflows.launch import connect
from workflows.overlay import overlay
from workflows.runtime import WorkflowError, json_body, open_run


class ConnectionTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.home)))
        self.config = self.home / "config.toml"

    def test_idempotent_and_preserves_existing_settings(self):
        original = (
            '# local preferences\nmodel = "fixture"\napproval_policy = "never"\n'
            'mcp_optional_startup_grace_ms = 2500\n[mcp_servers.other]\ncommand = "other"\n'
        )
        self.config.write_text(original)
        connect(allow_tools=True)
        content = self.config.read_text()
        self.assertTrue(content.startswith(original))
        config = tomllib.loads(content)["mcp_servers"]["workflows"]
        self.assertEqual(config["args"], ["-I", "-m", "workflows", "assist", "--tools"])
        for key in ("tools", "env", "cwd", "required"):
            self.assertNotIn(key, config)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        connect(allow_tools=True)
        with self.assertRaises(WorkflowError):
            connect()
        self.assertEqual(self.config.read_text(), content)

    def test_connect_is_text_only_unless_granted_and_never_clobbers(self):
        connect()
        config = tomllib.loads(self.config.read_text())
        self.assertNotIn("--tools", config["mcp_servers"]["workflows"]["args"])
        self.assertIn("mcp_optional_startup_grace_ms", config)
        for original in ('[mcp_servers.workflows]\ncommand="mine"', 'model="unfinished'):
            self.config.write_text(original)
            with self.assertRaises(WorkflowError):
                connect(allow_tools=True)
            self.assertEqual(self.config.read_text(), original)


class AssistantTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.trace = self.enterContext(peer(self.home))
        self.enterContext(patch.dict(os.environ, XDG_STATE_HOME=str(self.home)))
        self.graphs = self.home / "workflows/graphs"
        self.app = assistant(allow_tools=True)

    async def ask(self, task, **kw):
        response = await self.app.call_tool("qcodex", dict(task=task, **kw))
        return json.loads(response[0].text)

    async def test_lazy_and_host_permissions(self):
        self.app = assistant()
        (tool,) = await self.app.list_tools()
        self.assertEqual(tool.name, "qcodex")
        self.assertEqual(tool.inputSchema["required"], ["task"])
        self.assertNotIn("tools", tool.inputSchema["properties"])
        with self.assertRaisesRegex(Exception, "disabled"):
            await self.ask("write", files=["example.txt"])
        for args in (dict(task="  "), dict(task="a" * 65536), dict(task="read", after="../old")):
            with self.assertRaises(Exception):
                await self.ask(**args)
        self.assertFalse(self.graphs.exists())
        self.assertFalse(self.trace.rows)
        result = await self.ask("solve")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["usage"]["requests"], 2)
        with open_run(self.graphs / result["graph"], offline=True) as run:
            self.assertNotIn("tool_workspace", run.inputs("goal-q1-1"))

    async def test_siblings_followup_and_fresh_inspection(self):
        first = await self.ask("solve")
        self.assertEqual(first["stop"], "done")
        self.assertFalse(first["verified"])
        self.assertEqual(first["usage"]["cc"], 70)
        self.assertEqual(first["usage"]["reuse_percent"], 60)
        self.assertEqual(first["graph_usage"]["cc"], 90)
        again = await self.ask("solve")
        self.assertNotEqual(first["ref"], again["ref"])
        await self.ask("resume", after=first["ref"])
        await self.ask("resume", after=first["ref"])
        self.assertEqual(len(self.trace.rows), 7)
        self.assertNotIn("solve", self.trace.rows[0]["prompt"])
        self.assertEqual(self.trace[0]["parent"], self.trace[2]["parent"])
        for fork in (self.trace[4], self.trace[5]):
            self.assertEqual(fork["parent"]["turn"], self.trace[1]["turn"])
        self.app = assistant(allow_tools=True)
        with self.assertRaisesRegex(Exception, "session"):
            await self.ask("resume", after=first["ref"])
        self.assertEqual(len(self.trace.rows), 7)

    async def test_reconcile_unsettled_and_avoid_false_success(self):
        first = await self.ask("receipt")
        self.assertEqual(first["stop"], "unsettled")
        self.assertNotIn("ref", first)
        retry = await self.ask("receipt")
        self.assertEqual(retry["graph"], first["graph"])
        self.assertEqual(retry["reports"][0]["branch"], first["pending"])
        self.assertEqual(len(self.trace), 2)
        for task, stop in (
            ("failure", "worker_unavailable"),
            ("malformed", "invalid_report"),
            ("ask", "needs_approval"),
            ("blocked", "blocked"),
        ):
            reply = await self.ask(task)
            self.assertEqual(reply["status"], "incomplete")
            self.assertEqual(reply["stop"], stop)

    async def test_serialize_and_rotate_before_an_independent_task_runs_out(self):
        a, b, c, d = await asyncio.gather(*(self.ask("keep going") for _ in range(4)))
        self.assertEqual(a["graph"], b["graph"])
        self.assertEqual(b["graph"], c["graph"])
        self.assertNotEqual(c["graph"], d["graph"])
        self.assertEqual(len(self.trace.rows), 17)
        self.assertEqual(self.trace[12]["parent"], self.trace[0]["parent"])
        self.assertEqual(d["stop"], "step_limit")
        self.assertEqual(d["status"], "incomplete")
        self.assertEqual(d["reports"][-1]["step"], 4)
        follow = await self.ask("resume", after=a["ref"])
        self.assertNotIn(follow["graph"], (a["graph"], d["graph"]))
        self.assertEqual(self.trace[-1]["parent"]["turn"], self.trace[3]["turn"])
        with open_run(self.graphs / follow["graph"], offline=True) as run:
            self.assertEqual(run.get("data_home"), str(self.graphs / a["graph"] / "data"))
            self.assertTrue(run.status("base")["anchored"])
        await self.ask("resume")
        self.assertEqual(self.trace[-1]["parent"], self.trace[0]["parent"])
        self.assertEqual(len(self.trace.rows), 19)

    async def test_private_edits_checks_and_reconciliation(self):
        self.enterContext(chdir(self.home))
        source = Path("example.txt")
        source.write_text("old\n")
        files = ["example.txt"]
        pending = await self.ask("lost", files=files)
        self.assertEqual(pending["pending"], "edit-q1")
        source.write_text("newer\n")
        result = await self.ask("lost", files=files)
        self.assertIn("-old\n+lost\n", result["diff"])
        self.assertEqual(result["reports"][0]["evidence"], ["lost"])
        self.assertEqual(result["usage"]["requests"], 3)
        self.assertEqual(result["graph_usage"]["requests"], 4)
        self.assertFalse(result["applied_to_project"])
        self.assertEqual(result["stop"], "done")
        self.assertEqual(len(self.trace), 2)
        self.assertEqual(self.trace[1]["parent"]["turn"], self.trace[0]["turn"])
        check = await self.ask("failed", files=files)
        self.assertEqual(check["stop"], "blocked")
        missing = await self.ask("unchecked", files=files)
        self.assertEqual(missing["stop"], "missing_check")
        self.assertEqual(missing["status"], "incomplete")
        invalid = await self.ask("escape", files=files)
        self.assertEqual(invalid["stop"], "invalid_patch")
        self.assertNotIn("diff", invalid)
        self.assertEqual(source.read_text(), "newer\n")
        source.unlink()
        new = await self.ask("fresh", files=files)
        self.assertIn("--- /dev/null", new["diff"])
        self.assertFalse(source.exists())

    async def test_deny_unselected_sources_before_billing(self):
        project = self.home / "project"
        project.mkdir()
        self.enterContext(chdir(project))
        Path("link").symlink_to(self.home)
        os.mkfifo("pipe")
        for files in (
            [],
            ["../file"],
            ["/file"],
            [".git/config"],
            ["link"],
            ["link/requests"],
            ["a", "a/b"],
            ["a", "a"],
            ["pipe"],
        ):
            with self.assertRaises(Exception):
                await self.ask("make changes", files=files)
        self.assertFalse(self.trace.rows)

    def test_only_a_single_json_block(self):
        self.assertEqual(json.loads(json_body('```json\n{"ok":true}\n```')), {"ok": True})
        for raw in ("prefix\n```json\n{}\n```", "```\n{}\n```\nextra", "```\n{}\n```\n```\n{}\n```"):
            with self.assertRaises(ValueError):
                json.loads(json_body(raw))

    def test_draft_accepts_only_the_selected_files_and_discards_notes(self):
        view = {"app.py": "a"}
        for body in ('{"app.py":"b"}', '{"replace":{"app.py":"b"}}'):
            text = body + "\n\nDiff for app.py:\npretend tests passed"
            self.assertEqual(overlay(text, view, draft_format=True), {"app.py": "b"})
            with self.assertRaises(ValueError):
                overlay(text, view)
        for body in (
            '{"app.py":"a","app.py":"b"}',
            '{"replace":{"../other":"x"}}',
            '{"app.py":"changed","other":"bad"}',
            '{"app.py":"a"}',
            '{"app.py":"b"}\n\n{"app.py":"c"}',
            'I did it.\n{"app.py":"b"}',
        ):
            with self.assertRaises(ValueError):
                overlay(body, view, draft_format=True)
