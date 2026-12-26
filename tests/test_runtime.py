import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branchwrite.cow_client import OperationIndeterminate, RequestRejected
from branchwrite.model_dispatch import ModelReconciliationRequired
from branchwrite.records import CorruptLog, WriterBusy
from peer import peer
from pydantic import ValidationError
from sss.records import digest

from workflows.plan import Plan
from workflows.probe import probe
from workflows.runtime import Limits, WorkflowError, check_service, open_run


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.trace = self.enterContext(peer(self.root))
        self.state = self.root / "state"

    def test_forked_continuations_and_restart(self):
        with open_run(self.state, Limits()) as run:
            base = run.prepare("Shared facts.")
            first = run.fork("a", "First")
            second = run.fork("b", "Second")
            follow = run.fork("follow", "Revise it", "a")
            self.assertEqual(first["text"], "hi")
            self.assertEqual(follow["text"], "next")
            self.assertEqual(base["head"]["tip"], second["source_snapshot"])
            self.assertEqual(first["source_snapshot"], second["source_snapshot"])
            self.assertEqual(follow["source_snapshot"], first["head"]["tip"])
            self.assertNotEqual(first["head"]["tip"], second["head"]["tip"])
            self.assertEqual(run.client.head(base["head"]["name"]).tip, base["head"]["tip"])
            self.assertEqual(run.client.head(first["head"]["name"]).tip, first["head"]["tip"])
            # Only the new suffix was sent for each inference, including the follow-up.
            self.assertEqual(
                [bytes(t[1]).decode() for t in self.trace],
                ["user:First\nassistant:", "user:Second\nassistant:", "\nuser:Revise it\nassistant:"],
            )
        with open_run(self.state, Limits()) as run:
            with patch.object(run.client.transport, "request", side_effect=AssertionError):
                self.assertEqual(run.prepare("Shared facts."), base)
                self.assertEqual(run.fork("a", "First"), first)
                self.assertEqual(run.resume("follow"), follow)
                self.assertEqual(run.status("b"), second)
                with self.assertRaises(WorkflowError):
                    run.prepare("changed")
                with self.assertRaises(WorkflowError):
                    run.fork("a", "changed")
                self.assertEqual(run.status()["reserved_tokens"], 3072)
        for path in self.state.rglob("*"):
            if path.is_file():
                self.assertNotIn(os.environ["BW_COW_API_KEY"].encode(), path.read_bytes())
        self.assertEqual(len(self.trace), 3)

    def test_partial_consumes_multiple_native_requests(self):
        # A one-token first segment and a two-token continuation.
        with open_run(self.state, Limits(chunk=2)) as run:
            run.prepare("Base")
            from peer import AnswerModel

            original = AnswerModel.run_greedy_request

            def smaller_first(model, sid, ids, count, **kwargs):
                return original(model, sid, ids, 1 if ids else count, **kwargs)

            with patch.object(AnswerModel, "run_greedy_request", smaller_first):
                result = run.fork("split", "Hello", max_tokens=3)
            self.assertEqual(result["text"], "hi!")
            self.assertEqual(result["consumed_tokens"], 3)
            self.assertEqual(len(result["operations"]), 3)
            self.assertEqual(self.trace[-1][3], "active")

    def test_exhaustion_never_releases_a_partial_or_blocks_a_sibling(self):
        limits = Limits(tokens=4, branches=3)
        with open_run(self.state, limits) as run:
            run.prepare("Base")
            partial = run.fork("small", "Answer", max_tokens=1)
            self.assertNotIn("text", partial)
            self.assertEqual(partial["status"], "budget_exhausted")
            with self.assertRaises(WorkflowError):
                run.fork("child", "More", "small", 2)
            self.assertEqual(len(self.trace), 1)
            self.assertEqual(run.resume("small"), partial)
            self.assertEqual(run.fork("other", "Try again", max_tokens=3)["status"], "complete")
            with self.assertRaises(WorkflowError):
                run.fork("bad", "More", max_tokens=1)
            self.assertEqual(len(self.trace), 2)
        with self.assertRaises(WorkflowError), open_run(self.state, Limits(tokens=8)):
            pass

    def test_failed_preflight_has_no_inference_or_reservation(self):
        with open_run(self.state, Limits()) as run:
            run.prepare("Base")
            with self.assertRaisesRegex(WorkflowError, "output tokens fit"):
                run.fork("large", "x" * 32500, max_tokens=512)
            self.assertEqual(run.reserved(), 0)
            self.assertFalse(self.trace)

    def test_lost_generation_ack_and_reconciliation(self):
        with open_run(self.state, Limits()) as run:
            run.prepare("Base")
            send = run.client.transport.request

            def lose_reply(method, path, *args, **kwargs):
                response = send(method, path, *args, **kwargs)
                if path == "/cow/text/ask":
                    raise OperationIndeterminate("lost acknowledgement")
                return response

            with patch.object(run.client.transport, "request", lose_reply):
                with self.assertRaises(OperationIndeterminate):
                    run.fork("lost", "First")
            op = run.status("lost")["unresolved"]
        with open_run(self.state, Limits()) as run:
            with self.assertRaises(ModelReconciliationRequired):
                run.fork("lost", "First")
            self.assertEqual(len(self.trace), 1)
            result = run.resume("lost")
            self.assertEqual(result["text"], "hi")
            self.assertEqual(result["operations"][-1], op)
            self.assertEqual(len(self.trace), 1)

    def test_missing_remote_operation_stays_pending(self):
        with open_run(self.state, Limits()) as run:
            run.prepare("Base")
            send = run.client.transport.request

            def lose_request(method, path, *args, **kwargs):
                if path == "/cow/text/ask":
                    raise OperationIndeterminate("lost request")
                return send(method, path, *args, **kwargs)

            with patch.object(run.client.transport, "request", lose_request):
                with self.assertRaises(OperationIndeterminate):
                    run.fork("lost", "Never arrived")
            before = run.status("lost")
            with self.assertRaises(OperationIndeterminate):
                run.resume("lost")
            self.assertEqual(run.status("lost"), before)
            self.assertFalse(self.trace)

    def test_auth_and_profile_mismatch(self):
        with patch.dict(os.environ, BW_COW_API_KEY="incorrect"), open_run(self.state, Limits()) as run:
            with self.assertRaises(RequestRejected):
                run.prepare("No access")
        with open_run(self.state, Limits()) as run:
            with self.assertRaises(WorkflowError):
                check_service(run.client, dict(run.profile, eos_tokens=[1]))
        self.assertFalse(self.trace)

    def test_corruption_and_writer_exclusion(self):
        with open_run(self.state, Limits()) as run:
            run.prepare("Base")
            with self.assertRaises(WriterBusy), open_run(self.state, Limits()):
                pass
        with (self.state / "ledger/events.bwl").open("ab") as out:
            out.write(b"broken")
        with self.assertRaises(CorruptLog), open_run(self.state, Limits()):
            pass

    def test_plan_validates_before_dispatch_and_blocks_only_descendants(self):
        data = {
            "context": "Task",
            "forks": [
                {"name": "short", "prompt": "a", "max_tokens": 1},
                {"name": "child", "source": "short", "prompt": "b", "max_tokens": 3},
                {"name": "second", "prompt": "c", "max_tokens": 3},
            ],
        }
        with open_run(self.state, Limits(tokens=7)) as run:
            for invalid in [
                {"source": "none"},
                {"name": "short"},
                {"max_tokens": 4},
                {"name": "../other"},
                {"max_tokens": True},
                {"endpoint": "other"},
            ]:
                broken = json.loads(json.dumps(data))
                broken["forks"][1].update(invalid)
                with self.assertRaises((WorkflowError, ValidationError)):
                    Plan.model_validate(broken).execute(run)
                self.assertFalse(run.kernel.frames())
            result = Plan.model_validate(data).execute(run)
            self.assertEqual(
                [row["status"] for row in result["forks"]], ["budget_exhausted", "blocked", "complete"]
            )
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(len(self.trace), 2)

    def test_sss_scores_only_the_returned_answer(self):
        with open_run(self.state, Limits()) as run:
            result = probe(run, "math.add.carry", 0, 2, 256)
            # The CPU fixture replies "hi" to every first question.
            self.assertEqual(result["status"], "fail")
            self.assertNotIn("text", result["inference"])
            self.assertEqual(result.pop("evidence_sha256"), digest(result))
            self.assertEqual(len(self.trace), 1)

    def test_lost_fork_ack_recovers_the_original_branch(self):
        with open_run(self.state, Limits()) as run:
            run.prepare("Shared context")
            send = run.client.transport.request

            def lose_reply(method, path, *args, **kwargs):
                value = send(method, path, *args, **kwargs)
                if path == "/cow/fork":
                    raise OperationIndeterminate("lost reply")
                return value

            with patch.object(run.client.transport, "request", lose_reply):
                with self.assertRaises(OperationIndeterminate):
                    run.fork("lost", "First")
            operation = run.status("lost")["unresolved"]
            self.assertFalse(self.trace)
        with open_run(self.state, Limits()) as run:
            answer = run.resume("lost")
            self.assertEqual(answer["operations"][0], operation)
            self.assertEqual(answer["text"], "hi")
            self.assertEqual(len(self.trace), 1)
