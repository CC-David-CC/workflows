import json
import tempfile
import unittest
from pathlib import Path

from peer import vision_peer
from test_graph import png

from workflows.images import partitions
from workflows.runtime import Limits, WorkflowError, open_run
from workflows.vision import check_models, validate_catalog


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(vision_peer(self.folder))
        self.run_state = self.enterContext(open_run(self.folder / "state", Limits()))
        self.policy = self.run_state.image_policy()

    def test_settings_follow_worker_and_swap_check(self):
        self.assertIsNone(self.policy["max_images"])
        models = [
            dict(id=name, webos=dict(vision=True, image_policy=self.policy, context_tokens=window))
            for name, window in [("old", 1024), ("replacement", 2048)]
        ]
        self.assertEqual(validate_catalog({"data": models})["image_policy"], self.policy)
        models[-1]["webos"]["image_policy"] = dict(self.policy, max_tokens_per_image=7)
        with self.assertRaisesRegex(WorkflowError, "max_tokens_per_image"):
            validate_catalog(models)
        models[0]["webos"]["maintenance"] = True
        self.assertEqual(validate_catalog(models)["image_policy"]["max_tokens_per_image"], 7)
        del models[-1]["webos"]["image_policy"]
        with self.assertRaisesRegex(WorkflowError, "does not advertise"):
            validate_catalog(models)

    def test_gallery_reads_pixel_and_byte_limits(self):
        path = self.folder / "screen.png"
        path.write_bytes(png(7))
        files = [path] * 9
        for policy in (
            dict(self.policy, max_request_pixels=2 * 16 * 16),
            dict(self.policy, max_request_bytes=8 * ((len(png(7)) + 2) // 3)),
        ):
            batches = list(partitions(files, None, policy))
            self.assertEqual([len(items) for _, items, _ in batches], [2, 2, 2, 2, 1])
        with self.assertRaises(WorkflowError):
            list(partitions(files, None, dict(self.policy, max_request_pixels=1)))

    def test_worker_report_checks_an_independent_encoder_and_allows_smaller_gateway(self):
        catalog = self.folder / "catalog.json"
        report = self.folder / "worker.json"
        gateway = dict(self.policy, max_request_bytes=self.policy["max_request_bytes"] // 2)
        group = dict(vision=True, image_policy=gateway, native_context_tokens=100)
        catalog.write_text(json.dumps([dict(id="a", worker_group=group)]))
        report.write_text(json.dumps(dict(limits=dict(image_policy=self.policy))))
        result = check_models(catalog, [("a", report)])
        self.assertTrue(result["workers"]["a"]["report_checked"])
        for field in ("max_tokens_per_image", "max_request_bytes"):
            stale = dict(self.policy, **{field: gateway[field] - 1})
            report.write_text(json.dumps(dict(model="a", image_policy=stale)))
            with self.assertRaisesRegex(WorkflowError, field):
                check_models(catalog, [("a", report)])
        report.write_text(json.dumps(dict(model="other", image_policy=self.policy)))
        with self.assertRaisesRegex(WorkflowError, "another model"):
            check_models(catalog, [("a", report)])

    def test_many_placements_and_order_on_the_native_http_route(self):
        images = [png(1), png(2)] * 128 + [png(3)]
        base = self.run_state.prepare("Count the panels.", images)
        self.assertEqual(len(base["image_ids"]), 257)
        self.assertNotEqual(base["image_ids"][0], base["image_ids"][1])
        self.assertEqual(base["image_ids"][0], base["image_ids"][2])
