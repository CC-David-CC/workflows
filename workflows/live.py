"""Qcodex is the only model client. The host acknowledges each new thread before inference."""

import asyncio
import json
import os
import signal
import subprocess
import uuid
from pathlib import Path

from .release import selected_launcher
from .runtime import WorkflowError
from .vision import advertised


def program():
    return os.environ.get("QCODEX_LAUNCHER_BIN") or selected_launcher() or "qcodex"


def environment():
    names = ("PATH", "HOME", "LANG", "LC_ALL", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")
    return {**{k: os.environ[k] for k in names if k in os.environ}, "QCODEX_WORKFLOWS": "off"}


def info(model=None):
    request = dict(action="info", model=model or os.environ.get("QCODEX_WORKFLOW_MODEL"))
    try:
        response = subprocess.run(
            [program(), "--workflow-turn"],
            input=json.dumps(request).encode(),
            capture_output=True,
            check=True,
            timeout=30,
            env=environment(),
        )
        result = json.loads(response.stdout)
        if result.pop("event") != "info" or not result["model"]:
            raise ValueError
        result["image_policy"] = advertised({"limits": result})
        return dict(backend="qcodex", **result)
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        raise WorkflowError(
            "Check your Qcodex login and selected model. Use a launcher with workflow-turn support."
        ) from exc


async def exchange(state, request, ready, started, *, data_home=None, workspace=None):
    # Only an explicit anchor permits access to the user's existing Qcodex history.
    if workspace:
        work = Path(workspace).resolve(strict=True)
    else:
        work = state / "workspace"
        work.mkdir(mode=0o700, exist_ok=True)
    env = environment()
    env["XDG_DATA_HOME"] = data_home or str((state / "data").absolute())
    proc = await asyncio.create_subprocess_exec(
        program(),
        "--workflow-turn",
        cwd=work,
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=8 * 1024**2,
        start_new_session=True,
    )

    async def receive(expected):
        line = await proc.stdout.readline()
        if not line:
            raise WorkflowError(
                "Qcodex stopped before returning a receipt. Inspect status and resume the same name."
            )
        item = json.loads(line)
        if item["event"] != expected:
            raise WorkflowError("Unexpected Qcodex turn response.")
        return item

    try:
        async with asyncio.timeout(1200):
            proc.stdin.write(json.dumps(request).encode() + b"\n")
            await proc.stdin.drain()
            if request["action"] == "run":
                row = await receive("ready")
                thread = ready(row)
                proc.stdin.write(thread.encode() + b"\n")
                await proc.stdin.drain()
                started(await receive("started"))
            result = await receive("complete")
            if request["action"] == "run" and "prefix" in row:
                result["prefix"] = row["prefix"]
            return result
    finally:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 5)
        except TimeoutError:
            if proc.returncode is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await proc.wait()


def reference(thread, turn):
    return dict(thread=str(uuid.UUID(thread)), turn=str(uuid.UUID(turn)))


def verify(reply, expected, model, limit, max_requests=1):
    usage = reply["usage"]
    if (
        not isinstance(usage, dict)
        or any(usage.get(k) != v for k, v in expected.items())
        or usage.get("workers") != [model]
    ):
        raise WorkflowError("Turn receipt does not match the selected thread, turn and model.")
    fields = (
        "accepted",
        "evaluated",
        "resident",
        "host_ram",
        "local_disk",
        "cc",
        "requests",
        "completed",
    )
    # A terminal provider rejection can be settled without generating any
    # output. Only accept a short count with explicit settlement and no answer.
    rejected = (
        reply.get("failed") in ("turn_failed", "worker_unavailable")
        and reply.get("text") is None
        and usage.get("pending") == 0
    )
    if (
        any(type(usage.get(k)) is not int or usage[k] < 0 for k in fields)
        or not 1 <= usage["requests"] <= max_requests
        or usage.get("pending", 0) != 0
        or usage["completed"] > usage["requests"]
        or (usage["completed"] != usage["requests"] and not rejected)
    ):
        raise WorkflowError(
            "Expected settled model requests within the allowance. Check the original thread."
        )
    if usage["accepted"] > limit * usage["requests"]:
        raise WorkflowError("Turn exceeded its requested output budget. Check the original receipt.")
    reused = sum(usage[k] for k in ("resident", "host_ram", "local_disk"))
    total = usage["evaluated"] + reused
    text = reply["text"]
    failure = reply.get("failed")
    if failure:
        if (
            failure not in ("output_limit", "turn_failed", "request_limit", "worker_unavailable")
            or text is not None
        ):
            raise WorkflowError("Invalid failure receipt.")
    elif not isinstance(text, str) or not text.strip():
        raise WorkflowError("The turn ended without answer text.")
    return dict(
        head=expected,
        text=text,
        failed=failure,
        usage=dict(
            usage,
            tool_events=reply.get("tools", []),
            prefix=reply.get("prefix", "unknown"),
            input_tokens=total,
            reused_tokens=reused,
            reuse_percent=round(100 * reused / total, 2) if total else 0,
        ),
    )
