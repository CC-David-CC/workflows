"""Install the single Codex tool once or launch a process with explicit graph controls."""

import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

from .runtime import Limits, WorkflowError

MCP_ENV = [
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_STATE_HOME",
    "QCODEX_WORKFLOW_MODEL",
    "QCODEX_LAUNCHER_BIN",
]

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


def connect(*, allow_tools=False):
    """Add only our server. Preserve unrelated TOML, comments and the caller's approval policy."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "config.toml"
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise WorkflowError("Expected a regular Codex config.toml.")
    original = path.read_bytes() if path.exists() else b""
    args = ["-I", "-m", "workflows", "assist"]
    if allow_tools:
        args.append("--tools")
    config = dict(
        command=sys.executable,
        args=args,
        env_vars=MCP_ENV,
        startup_timeout_sec=30,
        tool_timeout_sec=1800,
    )
    result = dict(
        server="workflows",
        command="codex",
        access="read" if allow_tools else "text",
        private_edits=allow_tools,
    )
    try:
        settings = tomllib.loads(original.decode())
        servers = settings.setdefault("mcp_servers", {})
        if "workflows" in servers:
            if servers["workflows"] == config:
                return dict(status="connected", **result)
            raise WorkflowError("Codex already has a different workflows server. Left it unchanged.")
        servers["workflows"] = config
        # FastMCP can take over a second to import on a cold start. Give the
        # optional catalog time to arrive without making it a login dependency.
        prefix = b""
        if "mcp_optional_startup_grace_ms" not in settings:
            settings["mcp_optional_startup_grace_ms"] = 4000
            prefix = b"mcp_optional_startup_grace_ms = 4000\n"
        block = "\n[mcp_servers.workflows]\n" + "".join(
            f"{k} = {json.dumps(v, ensure_ascii=False)}\n" for k, v in config.items()
        )
        updated = prefix + original + block.encode()
        if tomllib.loads(updated.decode()) != settings:
            raise WorkflowError("Could not preserve existing Codex settings.")
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise WorkflowError("Cannot add the server to this TOML layout. Left it unchanged.") from exc
    with tempfile.NamedTemporaryFile(dir=home, delete=False) as tmp:
        staged = Path(tmp.name)
    try:
        staged.write_bytes(updated)
        if path.is_symlink() or (path.read_bytes() if path.exists() else b"") != original:
            raise WorkflowError("Codex settings changed during setup. Run connect again.")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return dict(status="connected", **result)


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
        + ",env_vars="
        + json.dumps(MCP_ENV)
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
