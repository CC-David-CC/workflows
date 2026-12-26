import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peer import peer
from sss.records import digest

from workflows.ahead import ahead
from workflows.fleet import route
from workflows.graph import graph
from workflows.plan import Plan
from workflows.probe import probe
from workflows.runtime import Limits, WorkflowError, WriterBusy, open_run


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"
        self.trace = self.enterContext(peer(self.root))

    def test_exact_fork_reopens_without_provider(self):
        with open_run(self.state) as run:
            base = run.prepare("Facts")
            a = run.fork("a", "Explore")
            self.assertEqual(a["source_turn"], base["head"])
            self.assertNotEqual(a["head"]["thread"], base["head"]["thread"])
            self.assertEqual(a["usage"]["reuse_percent"], 60)
        with patch.dict(os.environ, QCODEX_LAUNCHER_BIN="/missing"), open_run(self.state) as run:
            self.assertEqual(run.prepare("Facts"), base)
            self.assertEqual(run.fork("a", "Explore"), a)
            self.assertEqual(run.resume("a"), a)
            self.assertEqual(run.status()["settled_usage"]["cc"], 40)
            self.assertEqual(run.status()["reserved_tokens"], 1536)
            with self.assertRaises(WorkflowError):
                run.prepare("Changed")
            with self.assertRaises(WorkflowError):
                run.fork("a", "Changed")
        self.assertEqual(len(self.trace.rows), 2)

    def test_three_step_walk_returns_to_earlier_context(self):
        with open_run(self.state) as run:
            plan = ahead(run, "check", "Consider a change")
            proposal, critique, revision = plan["forks"]
            self.assertEqual(critique["source_turn"], proposal["head"])
            self.assertEqual(revision["source_turn"], plan["base"]["head"])
            self.assertEqual(revision["evidence"], ["check-proposal", "check-critique"])
            self.assertEqual(len(graph(run)["edges"]), 5)
        with open_run(self.state) as run:
            self.assertEqual(ahead(run, "check", "Consider a change"), plan)
        self.assertEqual(len(self.trace.rows), 4)

    def test_budgets_and_invalid_graph_stop_before_billing(self):
        with open_run(self.state, Limits(branches=2)) as run:
            with self.assertRaises(WorkflowError):
                ahead(run, "tooMany", "Question")
            with self.assertRaises(WorkflowError):
                Plan.model_validate(
                    dict(context="C", forks=[dict(name="x", source="later", prompt="Q")])
                ).execute(run)
            self.assertEqual(run.reserved(), 0)
        self.assertFalse(self.trace.rows)
        with open_run(self.state, Limits(tokens=513)) as run:
            run.prepare("Context")
            with self.assertRaises(WorkflowError):
                run.fork("x", "Question", max_tokens=2)
            self.assertEqual(run.reserved(), 512)
        with self.assertRaises(WorkflowError), open_run(self.state, Limits()):
            pass

    def test_reconcile_after_interrupted_stream(self):
        with open_run(self.state) as run:
            run.prepare("Facts")
            with self.assertRaises(WorkflowError):
                run.fork("x", "drop completion")
            status = run.status("x")
            self.assertEqual(status["status"], "pending")
            self.assertIsNotNone(status["turn"])
        with open_run(self.state) as run:
            result = run.resume("x")
            self.assertEqual(result["head"]["turn"], status["turn"])
            self.assertEqual(result["text"], "hi")
        self.assertEqual(len(self.trace), 1)

    def test_unconfirmed_start_cannot_be_repeated(self):
        with open_run(self.state) as run:
            run.prepare("Facts")
            with self.assertRaises(WorkflowError):
                run.fork("x", "drop start")
            with self.assertRaisesRegex(WorkflowError, "not be resubmitted"):
                run.resume("x")
            self.assertEqual(len(self.trace), 1)

    def test_invalid_receipt_cannot_release_answer(self):
        with open_run(self.state) as run:
            run.prepare("Base")
            for name, case in [
                ("id", "mismatch"),
                ("worker", "different worker"),
                ("tokens", "overspend"),
                ("incomplete", "premature"),
                ("unsettled", "pending"),
            ]:
                with self.assertRaises(WorkflowError):
                    run.fork(name, case)
                self.assertNotIn("text", run.status(name))
                self.assertEqual(run.status(name)["status"], "pending")

    def test_settled_rejection_can_be_recovered_without_rebilling(self):
        with open_run(self.state) as run:
            run.prepare("Facts")
            with self.assertRaises(WorkflowError):
                run.fork("try1", "reject and drop")
            for result in (run.resume("try1"), run.fork("try2", "reject")):
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["error"], "worker_unavailable")
                self.assertEqual(result["usage"]["cc"], 0)
                self.assertNotIn("text", result)
            with self.assertRaises(WorkflowError):
                run.fork("try3", "More", source="try1")
            self.assertEqual(run.status()["settled_usage"]["cc"], 20)
            self.assertEqual(len(self.trace), 2)

    def test_billed_exhaustion_blocks_only_descendants(self):
        with open_run(self.state) as run:
            plan = Plan.model_validate(
                dict(
                    context="Facts",
                    forks=[
                        dict(name="a", prompt="exhaust"),
                        dict(name="b", source="a", prompt="Follow"),
                        dict(name="c", prompt="Other"),
                    ],
                )
            )
            result = plan.execute(run)
            self.assertEqual([r["status"] for r in result["forks"]], ["failed", "blocked", "complete"])
            self.assertEqual(run.status("a")["error"], "output_limit")
            self.assertEqual(run.status()["settled_usage"]["cc"], 60)
            with self.assertRaises(WorkflowError):
                run.fork("ignore", "review", evidence=["a"])
            self.assertEqual(plan.execute(run), result)
            self.assertEqual(len(self.trace), 2)

    def test_explicit_local_export_is_evidence_only(self):
        with open_run(self.state) as run:
            run.prepare("Facts")
            answer = run.fork("x", "Readout")
        other = self.root / "other"
        params = dict(
            thread=answer["head"]["thread"], model="model-a", original=os.environ["QCODEX_LAUNCHER_BIN"]
        )
        with self.assertRaises(WorkflowError):
            route(other, None, dict(op="tree", args='pcc save note "invented"'), **params)
        route(other, None, dict(op="tree", args='pcc save note "Last fact. Δ"'), **params)
        with open_run(other, offline=True) as run:
            item = run.status("note")
            self.assertEqual(item["text"], "Last fact. Δ")
            self.assertEqual(item["turn"], answer["head"]["turn"])
            with self.assertRaises(WorkflowError):
                run.parent("note")
        view = route(
            other,
            None,
            dict(op="btw", args='--on pcc --ahead --as verify --quote note "Last fact." Review'),
        )
        self.assertIn("verify-critique", view["body"])
        self.assertIn("CC", view["body"])
        self.assertIn("Last fact.", self.trace[-1]["prompt"])
        self.assertNotIn("private line", self.trace[-1]["prompt"])

    def test_anchor_forks_at_a_real_turn_without_a_paid_base(self):
        with open_run(self.state) as run:
            run.prepare("Facts")
            head = run.fork("old", "Readout")["head"]
        other = self.root / "anchored"
        params = dict(
            thread=head["thread"], model="model-a", original=os.environ["QCODEX_LAUNCHER_BIN"]
        )
        route(other, None, dict(op="tree", args="pcc anchor"), **params)
        with open_run(other) as run:
            self.assertEqual(run.reserved(), 0)
            self.assertEqual(run.parent("base"), head)
            self.assertTrue(graph(run, details=True)["nodes"][0]["anchored"])
            with self.assertRaises(WorkflowError):
                run.prepare("Changed")
            answer = run.fork("question", "Check")
            self.assertEqual(answer["source_turn"], head)
            self.assertEqual(run.status()["settled_usage"]["cc"], 20)
            with open_run(other, offline=True) as reader:
                self.assertEqual(reader.status("question"), answer)
        self.assertEqual(len(self.trace.rows), 3)

    def test_tool_aside_tracks_cost_working_directory_and_authorization(self):
        from contextlib import chdir

        (self.root / "fixture.txt").write_text("selected project")
        with chdir(self.root), open_run(self.state) as run:
            run.prepare("Facts")
            row = run.fork("study", "Read fixture", tools=True)
            self.assertEqual(row["text"], "selected project")
            self.assertEqual(row["usage"]["requests"], 2)
            self.assertEqual(row["usage"]["prefix"], "inherited")
            self.assertEqual(row["usage"]["tool_events"][0]["type"], "commandExecution")
            self.assertEqual(run.status()["settled_usage"]["cc"], 55)
            self.assertEqual(run.reserved(), 512 + 4 * 1024)
            self.assertEqual(run.fork("study", "Read fixture", tools=True), row)
            with self.assertRaises(WorkflowError):
                run.fork("study", "Read fixture")
            with self.assertRaises(WorkflowError):
                run.fork("study", "Read fixture", tools=True, max_requests=3)
            with self.assertRaises(WorkflowError):
                run.fork("new", "test", max_requests=4)
            self.assertEqual(len(self.trace), 1)

    def test_lookahead_tools_preflight_and_receipt_cap(self):
        with open_run(self.state, Limits(tokens=11999)) as run:
            with self.assertRaises(WorkflowError):
                ahead(run, "count", "Inspect", tools=True)
            self.assertFalse(self.trace.rows)
            run.prepare("hello")
            with self.assertRaisesRegex(WorkflowError, "settled"):
                run.fork("count", "Inspect", tools=True, max_requests=1)

    def test_writer_exclusion_and_state_protection(self):
        with open_run(self.state):
            with self.assertRaises(WriterBusy), open_run(self.state):
                pass
        self.state.chmod(0o755)
        with self.assertRaises(WorkflowError), open_run(self.state):
            pass
        link = self.root / "link"
        link.symlink_to(self.state)
        with self.assertRaises(WorkflowError), open_run(link):
            pass

    def test_sss_scores_only_the_returned_answer(self):
        with open_run(self.state) as run:
            result = probe(run, "math.add.carry", 0, 2, 256)
            self.assertEqual(result["status"], "fail")
            self.assertNotIn("text", result["inference"])
            self.assertEqual(result.pop("evidence_sha256"), digest(result))
            self.assertEqual(len(self.trace), 1)
