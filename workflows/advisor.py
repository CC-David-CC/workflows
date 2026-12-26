"""Optional, single read-only Qcodex turn under the same host-owned workflow."""

import json
import os
import signal
import subprocess
import tempfile
from pathlib import Path

from branchwrite.kernel import CallSpec, ResultContract
from branchwrite.records import Artifact

from .launch import client_args
from .release import selected_launcher
from .runtime import Limits, WorkflowError, check_text, open_run


def _turn(raw: bytes):
    reply = None
    usage = None
    started = False
    for line in raw.splitlines():
        event = json.loads(line)
        kind = event["type"]
        if kind in ("error", "turn.failed") or usage is not None:
            raise WorkflowError("Qcodex did not produce one clean completed turn.")
        if kind == "turn.started":
            if started:
                raise WorkflowError("Unexpected second Qcodex turn.")
            started = True
        elif kind == "item.completed" and started:
            item = event["item"]
            if item["type"] == "agent_message" and item.get("phase") in (None, "final_answer"):
                reply = item["text"]
        elif kind == "turn.completed":
            usage = event.get("usage")
            if (
                not started
                or not isinstance(usage, dict)
                or any(
                    type(usage.get(k)) is not int or usage[k] < 0
                    for k in ("input_tokens", "output_tokens")
                )
            ):
                raise WorkflowError("Qcodex returned invalid terminal usage.")
    if usage is None:
        raise WorkflowError("Qcodex has no terminal usage receipt.")
    check_text(reply)
    return {
        "status": "complete",
        "text": reply,
        "usage": {k: v for k, v in usage.items() if type(v) is int and v >= 0},
    }


def _execute(state, limits, model, prompt):
    options = ["-m", model] if model else []
    args = [
        *options,
        "--no-daemon",
        "--disable",
        "shell_tool",
        "--disable",
        "unified_exec",
        "exec",
        "--no-subagents",
        "--sandbox",
        "read-only",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--json",
        "-",
    ]
    # Child has only the native tools. It cannot call qcodex_task recursively.
    argv = client_args("qcodex", args, state, limits, allow_pcc=True)
    if launcher := selected_launcher():
        argv[0] = str(launcher)
    env = {
        k: os.environ[k]
        for k in (
            "HOME",
            "PATH",
            "LANG",
            "LC_ALL",
            "XDG_CONFIG_HOME",
            "XDG_DATA_HOME",
            "XDG_STATE_HOME",
            "BW_COW_API_KEY",
            "BW_COW_CONNECTION",
        )
        if k in os.environ
    }
    with (
        tempfile.TemporaryDirectory(prefix="workflows-advice-") as cwd,
        tempfile.TemporaryFile() as out,
    ):
        with subprocess.Popen(
            argv,
            cwd=cwd,
            env=env,
            start_new_session=True,
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=subprocess.DEVNULL,
        ) as proc:
            try:
                proc.communicate(prompt.encode(), timeout=900)
            except BaseException:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGKILL)
                raise
        if proc.returncode or out.tell() > 8 * 1024 * 1024:
            raise WorkflowError("Qcodex failed or exceeded its event limit. Inspect the original run.")
        out.seek(0)
        return _turn(out.read())


def advise(state: Path, limits: Limits, model: str | None, prompt: str):
    check_text(prompt)
    intent = {"prompt": prompt, "model": model}
    with open_run(state, limits) as run:
        run.parent("base")
        kernel = run.kernel
        if kernel.frame("advisor")["epoch"] == 0:
            task = CallSpec(
                "advice",
                "attempt-advice",
                "turn",
                "ACT",
                run.put(("workflows.qcodex", 1)),
                run.put(intent),
                ResultContract("Advice", "record"),
            )
            kernel.spawn("advisor", expected_epoch=0, calls=(task,), next_pc=1)
        if intent != run.inputs("advice"):
            raise WorkflowError("Only one Qcodex task is allowed per session.")
        frame = kernel.frame("advice")
        if frame["state"] == "Closed":
            return run.result("advice")
        if frame["dispatch"]:
            raise WorkflowError("The original Qcodex task is unsettled. It will not be repeated.")
        op = run.id + "-advice"
        kernel.dispatch("advice", op, Artifact(*frame["inputs"]))

    # Release the BranchWrite writer while the child uses the same native scopes.
    answer = _execute(state, limits, model, prompt)
    with open_run(state, limits) as run:
        proof = run.kernel.record_result("advice", op, answer)
        run.kernel.resume("advisor", 1)
        run.kernel.finish("advisor", {"operation_id": op}, provenance=(proof,))
        return answer
