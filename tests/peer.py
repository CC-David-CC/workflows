"""Run the public PCC HTTP service with its CPU-only deterministic FlowModel."""

import json
import os
import threading
from contextlib import contextmanager
from unittest.mock import patch

from context_time_travel.coordinator import ContextCoordinator
from context_time_travel.pools import PoolConfig
from serve.cow_adapter import CowAdapter
from serve.cow_http import make_server
from serve.cow_text_adapter import CowTextAdapter
from serve.cow_workspace import CowWorkspace
from serve.test_cow_presentation_flow import (
    ByteTokenizer,
    FlowModel,
    append_initial_user_suffix,
    append_user_suffix,
    encode,
    initial_root_mode,
    render,
)


class AnswerModel(FlowModel):
    def run_greedy_request(self, sid, ids, count, *, stream, **kwargs):
        state = self.store.get_snapshot(sid)["controller"]
        if state["status"] == "active":
            tokens = (258, 299)
        elif state["status"] == "stopped":
            tokens = (260, 299)
        else:
            tokens = (257, 299)
        self.plans[stream] = tokens
        return super().run_greedy_request(sid, ids, count, stream=stream, **kwargs)


@contextmanager
def peer(folder):
    store = folder / "pcc"
    gate = threading.Event()
    gate.set()
    trace = []
    info = dict(model_contract_id="a" * 64, execution_profile_id="b" * 64, eos_tokens=[299])

    def factory(gpu):
        model = AnswerModel(store, gpu, (0,), trace, gate)
        model.profile.update(
            model_contract_id=info["model_contract_id"],
            execution_profile_id=info["execution_profile_id"],
        )
        model.profile["execution"]["capacity"] = 32768
        model.plans = {}
        return model

    config = PoolConfig(gpus=(0,), ram_bytes=2**20, disk_bytes=2**23, min_available_bytes=0)
    coordinator = ContextCoordinator(store, config, factory)
    try:
        coordinator.ready(5)
        adapter = CowAdapter(coordinator)
        text = CowTextAdapter(
            adapter,
            ByteTokenizer(),
            render,
            encode,
            append_user_suffix=append_user_suffix,
            append_initial_user_suffix=append_initial_user_suffix,
            initial_root_mode=initial_root_mode,
            renderer_id="b" * 64,
        )
        with serve(folder, coordinator, adapter, text, info):
            yield trace
    finally:
        coordinator.close()


@contextmanager
def serve(folder, coordinator, adapter, text, info):
    workspace = CowWorkspace(
        coordinator.store, text.tokenizer, root_mode_resolver=text.root_mode_for_projection
    )
    key = "test-only-" + os.urandom(16).hex()
    with make_server(
        adapter,
        host="127.0.0.1",
        port=0,
        api_key=key,
        text_adapter=text,
        workspace=workspace,
        connection_info=info,
    ) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.03,), daemon=True)
        thread.start()
        try:
            settings = folder / "connection.json"
            settings.write_text(
                json.dumps(
                    dict(
                        endpoint_url=f"http://127.0.0.1:{server.server_port}",
                        endpoint_pin="cpu",
                        **info,
                    )
                )
            )
            with patch.dict(os.environ, BW_COW_CONNECTION=str(settings), BW_COW_API_KEY=key):
                yield
        finally:
            server.shutdown()
            thread.join(5)


@contextmanager
def vision_peer(folder):
    from context_time_travel.real import BranchingModel
    from context_time_travel.store import Store
    from serve.test_cow_vision_text_flow import (
        ROOT,
        ChatTemplate,
        CowImageNormalizer,
        CowPromptEncoder,
        CowVisionPreparer,
        CowVisionPromptEncoder,
        EncoderFixture,
        TextCPUBackend,
        TextTokenizer,
    )

    store = Store(folder / "pcc")
    tokenizer = TextTokenizer()
    encoder = EncoderFixture()
    renderer = CowPromptEncoder(
        tokenizer, ChatTemplate(ROOT / "serve/chat_template.jinja"), {"enable_thinking": False}
    )
    mixed = CowVisionPromptEncoder(renderer, renderer_id="c" * 64)
    preparer = CowVisionPreparer(
        store, CowImageNormalizer(), mixed, encoder, original_bytes_limit=64 * 1024**2
    )
    info = dict(model_contract_id="a" * 64, execution_profile_id="b" * 64, eos_tokens=[257])
    profile = dict(
        model_contract_id=info["model_contract_id"],
        execution_profile_id=info["execution_profile_id"],
        model_weights_sha256="a" * 64,
        execution=dict(
            GPU=[0],
            resume_contract="identical-mixed-native-operators-v1",
            generated_operator="normal-verifier-decode",
            native_request_protocol="consumed-greedy-ack-v1",
            # MixedCPUBackend records each prefill as one chunk, up to capacity.
            prefill_chunk=65536,
            embedding_width=4,
            capacity=65536,
            eos_tokens=[257],
        ),
    )

    def factory(gpu):
        from context_time_travel.capabilities import NativeCapabilities

        backend = TextCPUBackend(profile)
        backend.capabilities = lambda: NativeCapabilities(
            "cpu-fixture",
            "test",
            info["model_contract_id"],
            info["execution_profile_id"],
            ("text", "image"),
            "synthetic",
            profile["execution"]["resume_contract"],
            65536,
            None,
            None,
            None,
        )

        backend.next_token = 257
        return BranchingModel(store.root, backend, profile)

    config = PoolConfig(gpus=(0,), ram_bytes=2**30, disk_bytes=64 * 1024**2, min_available_bytes=0)
    coordinator = ContextCoordinator(store.root, config, factory, input_preparer=preparer)
    try:
        coordinator.ready(5)
        adapter = CowAdapter(coordinator)
        text = CowTextAdapter(
            adapter,
            tokenizer,
            renderer.render,
            renderer.encode_rendered,
            append_user_suffix=renderer.append_user_suffix,
            append_initial_user_suffix=renderer.append_initial_user_suffix,
            initial_root_mode=renderer.initial_root_mode,
            renderer_id="c" * 64,
            vision_preparer=preparer,
            mixed_renderer=mixed,
        )
        with serve(folder, coordinator, adapter, text, info):
            yield encoder
    finally:
        coordinator.close()
