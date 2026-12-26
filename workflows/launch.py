"""Per-process Codex configuration. Leave both clients' saved settings alone."""

import json
import os
import sys
from pathlib import Path

from .runtime import Limits, WorkflowError

# Qcodex parses its own options until the first native Codex argument.
QCODEX_OPTIONS = {
    "--app",
    "-m",
    "--model",
    "--thinking",
    "--reasoning-budget",
    "--timeout",
    "--output-tokens",
    "--tool-output-tokens",
    "--context-window",
    "--compact-at",
}


def client_args(
    client: str,
    args: list[str],
    state: Path,
    limits: Limits,
    *,
    with_qcodex=None,
    qcodex_model=None,
    allow_pcc=False,
    allow_tools=False,
):
    if with_qcodex is None:
        with_qcodex = client == "codex"
    if client == "qcodex" and with_qcodex:
        raise WorkflowError("Qcodex cannot delegate to itself.")
    prefix = 0
    if client == "qcodex":
        while prefix < len(args) and args[prefix].partition("=")[0] in QCODEX_OPTIONS:
            prefix += 1 if "=" in args[prefix] else 2
        if prefix > len(args):
            raise WorkflowError("Missing value for a Qcodex option.")
    mcp_args = [
        "-I",
        "-m",
        "workflows",
        "serve",
        "--state",
        str(state),
        "--tokens",
        str(limits.tokens),
        "--branches",
        str(limits.branches),
        "--chunk",
        str(limits.chunk),
    ]
    if with_qcodex:
        mcp_args.append("--with-qcodex")
        if qcodex_model:
            mcp_args.extend(["--qcodex-model", qcodex_model])
    # The launching user chooses the working directory. A tool call cannot
    # select another directory or turn on inspection for a text-only server.
    workspace = ""
    if allow_tools:
        mcp_args.append("--tools")
        workspace = ",cwd=" + json.dumps(str(Path.cwd()), ensure_ascii=False)
    # Environment names only. No key in command arguments or persisted TOML.
    approvals = ""
    if allow_pcc:
        names = ("pcc_prepare", "pcc_fork", "pcc_resume", "pcc_status", "pcc_plan", "pcc_graph")
        approvals = ",tools={" + ",".join(name + '={approval_mode="approve"}' for name in names) + "}"
    config = (
        "mcp_servers.workflows={command="
        + json.dumps(sys.executable, ensure_ascii=False)
        + ",args="
        + json.dumps(mcp_args, ensure_ascii=False)
        + workspace
        + ',env_vars=["XDG_CONFIG_HOME","XDG_DATA_HOME","QCODEX_WORKFLOW_MODEL","QCODEX_LAUNCHER_BIN"]'
        + ",startup_timeout_sec=30,tool_timeout_sec=1800,required=true"
        + approvals
        + "}"
    )
    return [client, *args[:prefix], "-c", config, *args[prefix:]]


def launch(client, args, state, limits, **kwargs):
    argv = client_args(client, args, state, limits, **kwargs)
    if client == "qcodex":
        from .desktop import launch_desktop

        launch_desktop(argv, state, limits)
    os.execvp(argv[0], argv)
