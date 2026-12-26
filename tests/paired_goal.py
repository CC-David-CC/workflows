"""Run the paired Qcodex app server against the test's loopback Responses socket.

This helper is used only from a private test HOME. Provider output and billing
are scripted. Qcodex handles real requests, tool access, thread forks and turns.
"""

import asyncio
import json
import os
import sys
from pathlib import Path


def main(launcher, native, port, count_path):
    assert sys.argv[1:] == ["--workflow-turn"]
    sys.path.insert(0, launcher)
    import qcodex as q
    import workflow_turn as protocol

    request = json.loads(sys.stdin.readline())
    model = "qwen4-llm-49-gpu"
    if request["action"] == "info":
        protocol.send("info", model=model, prefix_reuse=True, context_tokens=800000)
        return
    assert request["model"] == model and request["action"] == "run"
    home = q.prepare_codex_home()
    manifests = q.private_dir(home / "pcc-prefix-v1")
    os.environ.update(
        CODEX_HOME=str(home), QCODEX_LOCAL_TOKEN="loopback", QCODEX_PCC_MANIFESTS=str(manifests)
    )
    (home / "config.toml").write_text(
        f'check_for_update_on_startup=false\n[projects.{json.dumps(str(Path.cwd()))}]\ntrust_level="trusted"\n'
    )
    catalog = home / "catalog.json"
    catalog.write_text(json.dumps(q.catalog_payload(q.resolved_models(q.load_registry()))))

    def command(q, model, limit):
        return q.codex_command(native, port, catalog, model, ["-c", "features.plugins=false"], 30)

    def count():
        return int(Path(count_path).read_text())

    start = count()

    def usage(thread, turn, settled):
        calls = count() - start
        return dict(
            thread=thread,
            turn=turn,
            workers=[model],
            pending=0,
            requests=calls,
            completed=calls,
            evaluated=10 * calls,
            resident=0,
            local_disk=0,
            host_ram=0,
            accepted=2 * calls,
            cc=0,
        )

    q.turn_usage = usage
    protocol.server_args = command
    asyncio.run(protocol.exchange(q, model, request))
