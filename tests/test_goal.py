"""Bounded cloud-to-local delegation, using a local workflow-turn peer."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peer import peer

from workflows.objective import pursue, trajectory
from workflows.runtime import Limits, WorkflowError, open_run
from workflows.server import server


class GoalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.trace = self.enterContext(peer(self.root))
        self.state = self.root / "state"
        with open_run(self.state) as run:
            run.prepare("Shared reference")

    def goal(self, *args, **opts):
        with open_run(self.state) as run:
            return asyncio.run(pursue(run, *args, **opts))

    def test_steps_are_independent_of_provider_requests(self):
        reply = self.goal("review", "solve", 5, tools=True, max_requests=3)
        self.assertEqual((reply["steps_completed"], reply["stop"]), (2, "done"))
        self.assertFalse(reply["verified"])
        self.assertEqual(reply["usage"]["requests"], 4)
        self.assertEqual(reply["usage"]["cc"], 70)
        self.assertEqual(reply["authorized_requests"], 15)
        self.assertEqual(reply["reserved_tokens"], 512 + 2 * 3 * 512)
        self.assertEqual(self.trace[1]["parent"]["turn"], self.trace[0]["turn"])
        self.assertEqual(self.goal("review", "solve", 5, tools=True, max_requests=3), reply)
        self.assertEqual(len(self.trace), 2)
        with self.assertRaises(WorkflowError):
            self.goal("review", "solve", 6, tools=True, max_requests=3)
        with self.assertRaises(WorkflowError):
            self.goal("review", "other", 5, tools=True, max_requests=3)
        self.assertEqual(len(self.trace), 2)

    def test_handoff_and_new_authorization(self):
        reply = self.goal("first", "keep going", 6)
        self.assertEqual(reply["stop"], "step_limit")
        self.assertEqual(reply["steps_completed"], 6)
        self.assertEqual(reply["prior_reports"], 3)
        self.assertEqual([r["step"] for r in reply["reports"]], [4, 5, 6])
        self.assertEqual(reply["last"], "goal-first-6")
        self.assertEqual(reply["status"], "incomplete")
        self.assertEqual(len(self.trace), 6)
        with open_run(self.state, offline=True) as run:
            self.assertIn("Fixture confirmed", run.status("goal-first-1")["text"])
            trace = trajectory(run, "first")
            self.assertEqual(trace["events"][5]["parent"], 5)
            self.assertEqual(trace["events"][5]["usage"]["cc"], 20)
            for secret in ("first", "keep going", "Fixture confirmed", "model-a"):
                self.assertNotIn(secret, json.dumps(trace))
        followup = self.goal("next", "resume", 2, source=reply["last"])
        self.assertEqual(followup["stop"], "done")
        self.assertEqual(self.trace[-1]["parent"]["turn"], self.trace[-2]["turn"])
        self.assertEqual(len(self.trace), 7)

    def test_no_automatic_retries_or_model_granted_permission(self):
        for i, (task, stop) in enumerate(
            [
                ("blocked", "blocked"),
                ("ask", "needs_approval"),
                ("malformed", "invalid_report"),
                ("failure", "worker_unavailable"),
                ("no evidence", "invalid_report"),
            ]
        ):
            name = f"task{i}"
            first = self.goal(name, task, 3)
            self.assertEqual(first["stop"], stop)
            self.assertEqual(first["status"], "incomplete")
            self.assertEqual(self.goal(name, task, 3), first)
        self.assertEqual(len(self.trace), 5)

    def test_uncertain_receipt_is_recovered_without_duplicate(self):
        args = ("audit", "receipt", 1)
        result = self.goal(*args)
        self.assertEqual(result["pending"], "goal-audit-1")
        self.assertEqual(result["stop"], "unsettled")
        self.assertEqual(result["usage"]["requests"], 0)
        settled = self.goal(*args)
        self.assertEqual(settled["stop"], "step_limit")
        self.assertEqual(settled["usage"]["requests"], 1)
        self.assertEqual(len(self.trace), 1)

    def test_deadline_does_not_reset(self):
        async def wait(*args, **kwargs):
            await asyncio.Event().wait()

        with patch("workflows.live.exchange", wait):
            result = self.goal("clock", "work", 2, seconds=1)
        self.assertEqual(result["stop"], "deadline")
        self.assertEqual(result["pending"], "goal-clock-1")
        again = self.goal("clock", "work", 2, seconds=1)
        self.assertEqual(again["deadline"], result["deadline"])
        with open_run(self.state) as run, self.assertRaisesRegex(WorkflowError, "goal"):
            run.resume(again["pending"])
        self.assertEqual(len(self.trace), 0)

    def test_admission_before_work(self):
        for n, k in [
            (True, {}),
            (0, {}),
            (13, {}),
            (1, {"seconds": 0}),
            (1, {"max_requests": 2}),
            (8, {"tools": True}),
            (1, {"tools": "on"}),
            (1, {"source": "unknown"}),
        ]:
            with self.assertRaises(WorkflowError):
                self.goal("budget", "work", n, **k)
        self.assertEqual(len(self.trace), 0)

    def test_host_grant_and_mcp_result(self):
        async def test():
            app = server(self.state, Limits(), with_qcodex=True)
            call = dict(name="look", goal="solve", steps=4)
            with self.assertRaisesRegex(Exception, "--tools"):
                await app.call_tool("qcodex_goal", dict(call, tools=True))
            with self.assertRaises(Exception):
                await app.call_tool("qcodex_goal", dict(call, steps=True))
            self.assertEqual(len(self.trace), 0)
            response = await app.call_tool("qcodex_goal", call)
            answer = json.loads(response[0].text)
            self.assertEqual(answer["last"], "goal-look-2")
            self.assertEqual(answer["reports"][-1]["evidence"], ["Fixture confirmed"])
            self.assertEqual(len(self.trace), 2)

        asyncio.run(test())

    def test_goal_cli(self):
        p = subprocess.run(
            [
                sys.executable,
                "-I",
                "-m",
                "workflows",
                "goal",
                "--state",
                str(self.state),
                "--name",
                "sample",
                "--steps",
                "3",
                "solve",
            ],
            text=True,
            env=os.environ,
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(json.loads(p.stdout)["stop"], "done")
        self.assertEqual(len(self.trace), 2)
