"""Exercise scheduling against the real local workflow-turn handshake without a live worker."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from peer import peer

from workflows import live
from workflows.branches import Branches, Capacity, Job
from workflows.graph import Excerpts
from workflows.overlay import git, overlay, snapshot
from workflows.runtime import WorkflowError, open_run


class Tree(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.peer = self.enterContext(peer(self.folder))
        self.state = self.folder / "run"
        self.run = self.enterContext(open_run(self.state))
        self.run.prepare("Immutable starting point")
        self.base = self.run.parent("base")

    def test_parallel_nested_cross_model_eviction(self):
        active = 0
        high = 0

        async def dispatch(*args, **kw):
            nonlocal active, high
            active += 1
            high = max(high, active)
            try:
                return await live.exchange(*args, **kw)
            finally:
                active -= 1

        tree = Branches(
            self.run,
            Capacity(parallel=2),
            exchange=dispatch,
            cache=1,
            models=["model-b"],
            portable_context="Inspected summary",
        )
        tree.submit(
            [
                Job(name="a", prompt="Readout"),
                Job(name="b", prompt="Independent"),
                Job(
                    name="c",
                    prompt="Critique",
                    parent="b",
                    imports=[Excerpts(name="a", quotes=["First fact."])],
                ),
                Job(name="d", prompt="Compare", parent="c", model="model-b"),
                Job(name="e", prompt="Follow up", parent="d"),
            ]
        )
        summary = asyncio.run(tree.execute())
        self.assertEqual(summary["states"], {"complete": 5})
        self.assertEqual(high, 2)
        self.assertEqual(summary["settled"]["cc"], 100)
        requests = self.peer.rows
        self.assertEqual([r["parent"] for r in requests[1:3]], [self.base, self.base])
        self.assertIn("First fact.", requests[3]["prompt"])
        self.assertNotIn("private line", requests[3]["prompt"])
        self.assertIsNone(requests[4]["parent"])
        self.assertIn("Inspected summary", requests[4]["prompt"])
        self.assertNotIn("private line", requests[4]["prompt"])
        self.assertEqual(requests[5]["parent"], tree.result("d")["head"])
        tree.evict()
        self.assertEqual(tree.result("c")["text"], "next")
        self.assertEqual(self.run.parent("base"), self.base)
        self.assertNotIn("private line", json.dumps(list(tree.events())))
        self.assertEqual(len(self.peer.rows), 6)

    def test_permissions_do_not_flow_down(self):
        (self.folder / "fixture.txt").write_text("Verifiable")
        tree = Branches(self.run, Capacity(), read_root=self.folder)
        tree.submit(
            [
                Job(name="inspect", prompt="Read fixture", access="read", requests=2),
                Job(name="review", parent="inspect", prompt="Critique"),
            ]
        )
        asyncio.run(tree.execute())
        self.assertEqual(tree.result("inspect")["text"], "Verifiable")
        self.assertEqual(tree.result("review")["usage"]["tool_events"], [])
        self.assertEqual(tree.summary()["settled"]["requests"], 3)
        with self.assertRaises(WorkflowError):
            Branches(self.run, Capacity(), read_root=self.folder.parent)

    def test_admission_is_all_or_nothing_and_never_replays(self):
        tree = Branches(self.run, Capacity(requests=2, outputs=512))
        for bad in (
            Job(name="r", prompt="Read", access="read"),
            Job(name="r", prompt="Change", access="overlay"),
            Job(name="r", prompt="Other", model="other"),
            Job(name="r", prompt="Missing", parent="r"),
            Job(name="r", prompt="Over"),
        ):
            with self.assertRaises(WorkflowError):
                tree.submit([Job(name="n", prompt="original"), bad])
            self.assertEqual(list(tree.events()), [])
        tree.submit([Job(name="n", prompt="original")])
        asyncio.run(tree.execute())
        tree.result("n")["head"]["thread"] = "changed"
        with self.assertRaises(WorkflowError):
            tree.submit([Job(name="n", prompt="changed")])
        asyncio.run(tree.execute())
        self.assertEqual(len(self.peer.rows), 2)
        self.assertNotEqual(tree.result("n")["head"]["thread"], "changed")

    def test_local_cancel_and_block_only_dependents(self):
        async def run():
            started = asyncio.Event()

            async def transport(state, request, ready, start, **kwargs):
                if request.get("prompt") == "wait":
                    started.set()
                    await asyncio.Event().wait()
                return await live.exchange(state, request, ready, start, **kwargs)

            tree = Branches(self.run, Capacity(parallel=2), exchange=transport)
            tree.submit(
                [Job(name=x, prompt=x) for x in ("wait", "other", "queued")]
                + [
                    Job(name="blocked", parent="wait", prompt="No"),
                    Job(name="allowed", parent="other", prompt="Yes"),
                ]
            )
            task = asyncio.create_task(tree.execute())
            await started.wait()
            self.assertTrue(tree.cancel("wait"))
            self.assertTrue(tree.cancel("queued"))
            summary = await task
            self.assertEqual(summary["states"], {"cancelled": 2, "blocked": 1, "complete": 2})
            self.assertFalse(tree.cancel("allowed"))
            self.assertEqual(tree.summary()["held_outputs"], 2560)

        asyncio.run(run())

    def test_reopen_after_missing_receipt(self):
        tree = Branches(self.run, Capacity())
        tree.submit(
            [
                Job(name="lost", prompt="drop completion"),
                Job(name="child", parent="lost", prompt="ok"),
                Job(name="unsafe", prompt="drop start"),
                Job(name="failed", prompt="reject"),
            ]
        )
        self.assertEqual(asyncio.run(tree.execute())["pending_receipts"], 2)
        with self.assertRaises(WorkflowError):
            asyncio.run(tree.reconcile("unsafe"))
        tree = Branches(self.run, Capacity(), cache=0)
        asyncio.run(tree.reconcile("lost"))
        summary = asyncio.run(tree.execute())
        self.assertEqual(summary["states"], {"unsettled": 1, "complete": 2, "failed": 1})
        self.assertEqual(sum(r["prompt"] == "drop completion" for r in self.peer.rows), 1)
        self.assertEqual(summary["settled"]["cc"], 40)

    def test_fabricated_import_fails_before_dispatch(self):
        tree = Branches(self.run, Capacity())
        tree.submit(
            [
                Job(name="one", prompt="Question"),
                Job(name="lie", prompt="Review", imports=[Excerpts(name="one", quotes=["false"])]),
                Job(name="blocked", parent="lie", prompt="Never"),
            ]
        )
        self.assertEqual(
            asyncio.run(tree.execute())["states"], {"complete": 1, "failed": 1, "blocked": 1}
        )
        self.assertEqual(len(self.peer.rows), 2)

    def test_no_disclosure_without_portable_context(self):
        tree = Branches(self.run, Capacity(), models=["model-b"])
        with self.assertRaises(WorkflowError):
            tree.submit([Job(name="switch", model="model-b", prompt="Cross")])

    def test_staged_files_do_not_touch_worktree_or_siblings(self):
        repo = self.folder / "repository"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.name", "Local Check")
        git(repo, "config", "user.email", "local@example.invalid")
        f = repo / "test.txt"
        f.write_text("original")
        (repo / "unsafe").symlink_to(f)
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "Initial")
        head = git(repo, "rev-parse", "HEAD")
        with self.assertRaises(WorkflowError):
            snapshot(repo, ["unsafe"])
        f.write_text("unsaved")
        views = []

        async def exchange(state, req, *args, **kw):
            views.append(req["prompt"])
            row = await live.exchange(state, req, *args, **kw)
            row["text"] = json.dumps({"replace": {"test.txt": f"v{len(views)}"}})
            return row

        tree = Branches(
            self.run, Capacity(parallel=1), repo=repo, files=["test.txt"], exchange=exchange
        )
        tree.submit(
            [
                Job(name="a", prompt="Try", access="overlay"),
                Job(name="b", prompt="Other", access="overlay"),
                Job(name="c", parent="a", prompt="Edit", access="overlay"),
            ]
        )
        self.assertEqual(asyncio.run(tree.execute())["states"], {"complete": 3})
        self.assertIn("original", views[1])
        self.assertNotIn("v1", views[1])
        self.assertIn("v1", views[2])
        self.assertNotIn("unsaved", str(views))
        ticket = tree.review("c")["approval"]
        with tree.workspace("c") as project:
            self.assertEqual((project / "test.txt").read_text(), "v3")
            (project / "test.txt").write_text("edited in isolation")
            self.assertFalse((project / ".git").exists())
        self.assertFalse(project.exists())
        self.assertEqual(tree.review("c")["approval"], ticket)
        with open_run(self.state, offline=True) as snapshot_run:
            offline = Branches.inspect(snapshot_run)
            self.assertEqual(offline.review("c")["approval"], ticket)
            with self.assertRaises(WorkflowError):
                offline.commit("c", ticket, lambda *_: True)
        for auth, check in ((tree.review("a")["approval"], True), (ticket, False)):
            with self.assertRaises(WorkflowError):
                tree.commit("c", auth, lambda before, after: check)
        self.assertEqual(git(repo, "branch", "--list", "workflows/*"), "")
        result = tree.commit(
            "c",
            ticket,
            lambda before, after: before["test.txt"] == "original" and after["test.txt"] == "v3",
        )
        self.assertEqual(git(repo, "show", result["ref"] + ":test.txt"), "v3")
        self.assertEqual(git(repo, "rev-parse", "HEAD"), head)
        self.assertEqual(f.read_text(), "unsaved")
        with self.assertRaises(WorkflowError):
            tree.commit("c", ticket, lambda *_: True)

    def test_bad_patches(self):
        for text in (
            '{"replace":{"../x":"y"}}',
            '{"replace":{"x":"a","x":"b"}}',
            '{"replace":{"x":false}}',
            '{"replace":{"x":"same"}}',
        ):
            with self.assertRaises(WorkflowError):
                overlay(text, {"x": "same"})

    def test_redacted_trace_and_saved_read_only_status(self):
        tree = Branches(self.run, Capacity())
        tree.submit(
            [
                Job(name="record", prompt="Readout"),
                Job(name="left", prompt="x"),
                Job(
                    name="right",
                    prompt="compare",
                    parent="left",
                    imports=[Excerpts(name="record", quotes=["First fact."])],
                ),
            ]
        )
        with self.assertRaises(WorkflowError):
            self.run.fork("left", "other")
        asyncio.run(tree.execute())
        with open_run(self.state, offline=True) as run:
            offline = Branches.inspect(run)
            self.assertEqual(offline.summary(), tree.summary())
            trace = offline.trajectory()
            self.assertEqual(trace["schema"], "workflows.branch.v1")
            self.assertEqual(trace["events"][2]["parent"], 2)
            self.assertEqual(trace["events"][2]["imports"], [1])
            for private in ("private", "fact", "right", "model-a", self.base["thread"], "Readout"):
                self.assertNotIn(private, json.dumps(trace))
            with self.assertRaises(WorkflowError):
                offline.cancel("left")


class BranchCommandTests(unittest.TestCase):
    def test_queue_and_cancel_cli(self):
        from workflows.__main__ import parser, run

        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        trace = self.enterContext(peer(root))
        state = root / "state"
        with open_run(state) as session:
            session.prepare("Shared context")

        def invoke(action, *args):
            return run(parser().parse_args(["branches", action, "--state", str(state), *args]))

        plan = root / "plan.json"
        plan.write_text(
            json.dumps([{"name": "a", "prompt": "first"}, {"name": "b", "prompt": "second"}])
        )
        self.assertEqual(invoke("queue", "--plan", str(plan))["states"], {"queued": 2})
        invoke("cancel", "--name", "a")
        self.assertEqual(invoke("execute")["states"], {"cancelled": 1, "complete": 1})
        self.assertEqual(invoke("answer", "--name", "b"), {"answer": "hi"})
        self.assertEqual(len(invoke("trace")["events"]), 2)
        self.assertEqual(invoke("status")["held_outputs"], 1024)
        self.assertEqual(len(trace), 1)
