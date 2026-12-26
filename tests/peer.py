"""A real stdio peer for Qcodex's ready/started/complete workflow protocol."""

import hashlib
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4


def send(event, **row):
    print(json.dumps(dict(event=event, **row)), flush=True)


def serve(root):
    assert sys.argv[1:] == ["--workflow-turn"]
    request = json.loads(sys.stdin.readline())
    action = request["action"]
    model = request.get("model") or "model-a"
    if action == "info":
        send(
            "info",
            model=model,
            prefix_reuse=True,
            context_tokens=800000,
            image_policy=dict(
                version=1,
                max_tokens_per_image=4096,
                max_images=None,
                formats=["png", "jpeg"],
                context="prompt_and_output",
                max_image_bytes=1 << 20,
                max_request_bytes=1 << 22,
                max_image_pixels=1000000,
                max_request_pixels=4000000,
                max_decoded_bytes=1 << 24,
            ),
        )
        return
    if action in ("read", "export", "anchor"):
        row = json.loads((root / request["thread"]).read_text())
        if action == "anchor":
            send("anchor", thread=request["thread"], turn=row["usage"]["turn"])
        elif action == "export":
            send("answer", thread=request["thread"], turn=row["usage"]["turn"], text=row["text"])
        else:
            assert request["turn"] == row["usage"]["turn"]
            send("complete", **row)
        return
    assert action == "run"
    thread, turn = str(uuid4()), str(uuid4())
    send(
        "ready",
        thread=thread,
        model=model,
        access="read" if request.get("tools") else "text",
        prefix="inherited" if request["parent"] else "base",
    )
    assert sys.stdin.readline().strip() == thread
    prompt = request["prompt"]
    images = [hashlib.sha256(Path(i).read_bytes()).hexdigest() for i in request["images"]]
    parent = request["parent"]
    depth = 0
    if parent:
        old = json.loads((root / parent["thread"]).read_text())
        assert old["usage"]["turn"] == parent["turn"]
        depth = old["depth"] + 1
    with (root / "requests").open("a") as trace:
        print(
            json.dumps(dict(prompt=prompt, images=images, parent=parent, thread=thread, turn=turn)),
            file=trace,
        )
    if prompt == "drop start":
        return
    send("started", thread=thread, turn=turn)
    answer = "READY" if not parent else "hi" if depth == 1 else "next"
    if prompt.startswith("Draft a working code change."):
        task = prompt.partition("\nTask\n")[2].partition("\nFiles\n")[0]
        if task == "escape":
            answer = json.dumps({"replace": {"../outside": "bad"}})
        else:
            answer = "```json\n" + json.dumps({"replace": {"example.txt": task + "\n"}}) + "\n```"
            if task == "lost":
                prompt = "drop completion"
    if prompt.startswith("Work on this one bounded objective."):
        task = prompt.splitlines()[1]
        decision = {
            "ask": "needs_approval",
            "blocked": "blocked",
            "resume": "done",
            "no evidence": "done",
            "solve": "done" if "Step 2 of " in prompt else "continue",
        }.get(task, "continue")
        answer = json.dumps(
            dict(
                decision=decision,
                result="Local observation",
                evidence=[] if task == "no evidence" else ["Fixture confirmed"],
                proposed_changes=["Review this suggestion"],
            )
        )
        if task == "malformed":
            answer = "not a report"
        if task == "receipt":
            prompt = "drop completion"
        if task == "failure":
            prompt = "reject"
    if prompt == "Readout":
        answer = "First fact. Omit this private line. Last fact. Δ"
    usage = dict(
        workers=[model],
        thread=thread,
        turn=turn,
        requests=1,
        completed=1,
        evaluated=4,
        resident=6 if parent else 0,
        local_disk=0,
        host_ram=0,
        cc=20,
        accepted=1,
    )
    row = dict(text=answer, usage=usage, depth=depth)
    if request.get("tools"):
        usage.update(requests=2, completed=2, accepted=2, cc=35)
        row.update(tools=[{"type": "commandExecution", "status": "completed"}])
        if prompt == "Read fixture":
            row["text"] = Path("fixture.txt").read_text()
        if "Check the code change in the private copy" in prompt:
            seen = Path("example.txt").read_text().strip()
            if seen == "unchecked":
                row["tools"] = []
            report = dict(
                decision="blocked" if seen == "failed" else "done",
                result="Inspected the copy",
                evidence=[seen],
            )
            row["text"] = "```json\n" + json.dumps(report) + "\n```"
    if prompt == "exhaust":
        usage["accepted"] = request["max_tokens"]
        row.update(text=None, failed="output_limit")
    if prompt in ("reject", "reject and drop", "premature", "pending"):
        usage.update(cc=0, completed=0, resident=0, evaluated=0, accepted=0, pending=0)
        if prompt != "premature":
            row.update(text=None, failed="worker_unavailable")
        if prompt == "pending":
            usage["pending"] = 1
    (root / thread).write_text(json.dumps(row))
    if prompt in ("drop completion", "reject and drop"):
        return
    if prompt == "mismatch":
        usage["turn"] = str(uuid4())
    if prompt == "different worker":
        usage["workers"] = ["model-b"]
    if prompt == "overspend":
        usage["accepted"] = request["max_tokens"] + 1
    send("complete", **row)


class Trace:
    def __init__(self, path):
        self.path = path

    @property
    def rows(self):
        return (
            [json.loads(line) for line in self.path.read_text().splitlines()]
            if self.path.exists()
            else []
        )

    @property
    def calls(self):
        return [digest for row in self.rows for digest in row["images"]]

    @property
    def forks(self):
        return [r for r in self.rows if r["parent"]]

    def __len__(self):
        return len(self.forks)

    def __getitem__(self, index):
        return self.forks[index]


@contextmanager
def peer(folder):
    launcher = folder / "test-launcher"
    launcher.write_text(
        f"#!{sys.executable} -I\n" + Path(__file__).read_text() + "\nserve(Path(__file__).parent)\n"
    )
    launcher.chmod(0o700)
    with patch.dict(os.environ, QCODEX_LAUNCHER_BIN=str(launcher), QCODEX_WORKFLOW_MODEL="model-a"):
        yield Trace(folder / "requests")
