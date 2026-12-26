import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from peer import peer, vision_peer
from PIL import Image

from workflows.graph import graph
from workflows.images import gallery
from workflows.plan import Plan
from workflows.runtime import Limits, WorkflowError, open_run


def png(i):
    with io.BytesIO() as data:
        Image.new("RGB", (16, 16), (i, 25, 90)).save(data, "PNG")
        return data.getvalue()


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"

    def test_select_an_earlier_parent_and_compare_answers(self):
        trace = self.enterContext(peer(self.root))
        with open_run(self.state, Limits()) as run:
            run.prepare("Shared")
            a = run.fork("a", "First")
            run.fork("deep", "Continue", source="a")
            run.fork("other", "Alternate", source="a")
            plan = Plan.model_validate(
                {
                    "forks": [
                        {"name": "choice", "source": "other", "evidence": ["deep"], "prompt": "Decide"},
                        {"name": "verify", "source": "choice", "prompt": "Check"},
                    ]
                }
            )
            results = plan.execute(run)
            self.assertEqual(results["status"], "complete")
            self.assertEqual(run.status("other")["source_snapshot"], a["head"]["tip"])
            self.assertIn(b'"name": "deep"', bytes(trace[-2][1]))
            self.assertNotIn(b"Alternate", bytes(trace[-2][1]))
            self.assertEqual(len(trace), 5)
        with open_run(self.state, Limits()) as run:
            with patch.object(run.client.transport, "request", side_effect=AssertionError):
                self.assertEqual(plan.execute(run), results)
                self.assertEqual(len(graph(run)["edges"]), 6)
                view = graph(run, "choice")
                self.assertEqual(
                    {n["name"] for n in view["nodes"]}, {"choice", "other", "deep", "verify"}
                )
                self.assertIn({"kind": "evidence", "from": "deep", "to": "choice"}, view["edges"])
                self.assertTrue(all("text" not in node for node in graph(run)["nodes"]))
                with self.assertRaises(WorkflowError):
                    run.fork("choice", "Decide", "other", evidence=[])
                with self.assertRaises(WorkflowError):
                    run.fork("invalid", "Bad", "deep", evidence=["deep"])

    def test_images_are_prepared_once_across_siblings_and_restart(self):
        encoder = self.enterContext(vision_peer(self.root))
        images = [png(1), png(2)]
        with open_run(self.state, Limits()) as run:
            with self.assertRaises(WorkflowError):
                run.prepare("CAD", [b"invalid image"])
            base = run.prepare("CAD", images)
            self.assertEqual(len(base["image_ids"]), 2)
            self.assertEqual(len(encoder.calls), 2)
            for name in ("angle", "label"):
                result = run.fork(name, "Review", max_tokens=5)
                self.assertEqual(result["status"], "complete")
                self.assertEqual(result["source_snapshot"], base["head"]["tip"])
        with open_run(self.state, Limits()) as run:
            self.assertEqual(run.prepare("CAD", images), base)
            with self.assertRaises(WorkflowError):
                run.prepare("CAD", images[::-1])
            self.assertEqual(len(encoder.calls), 2)

    def test_default_gallery_fits_more_than_eight_in_one_request(self):
        encoder = self.enterContext(vision_peer(self.root))
        paths = [self.root / f"{i}.png" for i in range(17)]
        for i, path in enumerate(paths):
            path.write_bytes(png(i))
        with open_run(self.state, Limits()) as run:
            result = gallery(run, paths, "Which view?", context="Test")
            self.assertEqual(result["status"], "complete")
            self.assertEqual([len(row["image_ids"]) for row in result["groups"]], [17])
            self.assertEqual(len(encoder.calls), 17)

    def test_nine_images_and_followup_on_the_combined_prefix(self):
        encoder = self.enterContext(vision_peer(self.root))
        paths = [self.root / f"{i}.png" for i in range(9)]
        for i, path in enumerate(paths):
            path.write_bytes(png(i))
        with open_run(self.state, Limits()) as run:
            result = gallery(run, paths, "Which view?", context="CAD review", batch_size=8, chain=True)
            self.assertEqual(result["status"], "complete")
            self.assertEqual([len(g["image_ids"]) for g in result["groups"]], [8, 1])
            self.assertEqual(len(encoder.calls), 9)
            one, two = result["groups"]
            self.assertEqual(two["source_snapshot"], one["head"]["tip"])
            run.fork("check", "Consider these views", "images-2", max_tokens=8)
            self.assertEqual(
                gallery(run, paths, "Which view?", context="CAD review", batch_size=8, chain=True),
                result,
            )
            self.assertEqual(len(encoder.calls), 9)
            paths[-1].write_bytes(png(33))
            with self.assertRaises(WorkflowError):
                gallery(run, paths, "Which view?", context="CAD review", batch_size=8, chain=True)

    def test_take_only_selected_passages_back_to_an_earlier_snapshot(self):
        from serve.test_cow_presentation_flow import ByteTokenizer

        original = ByteTokenizer.token_bytes

        def piece(self, token):
            if token == 260:
                return "First fact. Omit this private line. Last fact. Δ".encode()
            return original(self, token)

        self.enterContext(patch.object(ByteTokenizer, "token_bytes", piece))
        trace = self.enterContext(peer(self.root))
        with open_run(self.state, Limits()) as run:
            run.prepare("Shared")
            early = run.fork("early", "First hypothesis")
            run.fork("detour", "A private research detour", "early")
            run.fork("discovery", "Readout", "detour")
            with self.assertRaisesRegex(WorkflowError, "quote"):
                run.fork(
                    "bad", "test", "early", evidence=[{"name": "discovery", "quotes": ["altered"]}]
                )
            self.assertEqual(len(trace), 3)
            quotes = ["First fact.", "Last fact. Δ"]
            request = dict(
                name="return",
                prompt="Review",
                source="early",
                evidence=[dict(name="discovery", quotes=quotes)],
            )
            result = run.fork(**request)
            self.assertEqual(result["source_snapshot"], early["head"]["tip"])
            actual = bytes(trace[-1][1]).decode()
            for phrase in quotes:
                self.assertIn(phrase, actual)
            self.assertNotIn("private", actual)
            self.assertNotIn("Readout", actual)
            self.assertEqual(graph(run, "return")["edges"][-1]["quotes"], quotes)
            self.assertEqual(Plan.model_validate({"forks": [request]}).execute(run)["forks"][0], result)
            self.assertEqual(len(trace), 4)

    def test_large_gallery_when_requested(self):
        import os

        if os.environ.get("WORKFLOWS_TEST_200") != "1":
            self.skipTest("Set WORKFLOWS_TEST_200=1 for 25 chained batches")
        encoder = self.enterContext(vision_peer(self.root))
        paths = [self.root / f"frame-{i}.png" for i in range(200)]
        for i, path in enumerate(paths):
            path.write_bytes(png(i))
        with open_run(self.state, Limits(branches=28)) as run:
            records = gallery(run, paths, "Count.", context="Shared", batch_size=8, chain=True)
            self.assertEqual(records["status"], "complete")
            self.assertEqual(len(records["groups"]), 25)
            for source in ("images-25", "images-2"):
                self.assertEqual(
                    run.fork("check-" + source, "Review", source, max_tokens=12)["status"], "complete"
                )
            self.assertEqual(len(encoder.calls), 200)
