"""Add one placement helper to a paired Qcodex desktop release for this launch."""

import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Compatibility pins for tested launcher layouts.
PREFIX_LAUNCHER = "70fb437e9ac37c5d5080b8196c1fa4082ff8f8ce516e7acdc44cc4a52a66893b"
WORKFLOW_LAUNCHER = "a8df86983fc6666360623aa9e70cb1eaa833dfe9c78240d20fbab2bc007c0057"
LAUNCHERS = {
    PREFIX_LAUNCHER,
    WORKFLOW_LAUNCHER,
    "d47b628e242ed5b94270ac827f3082de5ec4cfa207866d8f509193bddc260bd9",  # catalog-receipts
    "d3279d75850676266b8bfd1f14d3a9b0997908e8e9567cf296d74abf18a0eeba",  # three-gpu-context
    "65e6877ff3d8d37daa8e6fa7da95c66a5c0e994ba4fb7d02a5173e7530c63ecc",  # notebook-mcp
}
CRAFT = "9840998019935043742a9eec115cc20a9e26eaedc7b36fabf1674f7a424482a8"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def script(path, line):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n" + line + ' "$@"\n')
    path.chmod(0o700)


def stage(entry, destination, state, limits, *, managed=None):
    """Keep the release's launcher, provider, native binary and Craft shortcuts together."""
    craft = digest(entry) == CRAFT
    original = managed or (entry.with_name("qcodex-base") if craft else entry).resolve()
    native = original.parent.parent / "runtime/bin/codex"
    if (
        original.name != "qcodex.py"
        or not os.access(native, os.X_OK)
        or digest(original) not in LAUNCHERS
    ):
        return None
    launcher = destination / "launcher/qcodex.py"
    launcher.parent.mkdir()
    # The launcher uses its own resolved location to discover a paired runtime.
    shutil.copyfile(original, launcher)
    launcher.chmod(0o700)
    for neighbor in original.parent.iterdir():
        if neighbor != original and neighbor.suffix in {".py", ".json"}:
            (launcher.parent / neighbor.name).symlink_to(neighbor)
    helper = destination / "workflows-helper"
    args = [
        sys.executable,
        "-I",
        "-m",
        "workflows.fleet",
        str(original),
        str(state),
        str(limits.branches),
        str(limits.tokens),
        str(limits.chunk),
    ]
    script(helper, "exec " + shlex.join(args))
    script(
        destination / "runtime/bin/codex",
        "export QCODEX_PLACEMENT_HELPER="
        + shlex.quote(str(helper))
        + "\nexec "
        + shlex.quote(str(native)),
    )
    if not craft:
        return launcher
    (destination / "qcodex-base").symlink_to(launcher)
    for name in ("qcodex", "qcodex-all"):
        (destination / name).symlink_to(entry.with_name(name))
    return destination / "qcodex"


def launch_desktop(argv, state, limits):
    from .release import selected_launcher

    managed = selected_launcher()
    original = os.environ.pop("WORKFLOWS_QCODEX_ENTRY", None)
    if original:
        managed = Path(original).resolve(strict=True)
    if managed:
        os.environ["QCODEX_LAUNCHER_BIN"] = str(managed)
    os.environ["QCODEX_WORKFLOWS"] = "off"
    entry = shutil.which(argv[0]) or managed
    if not entry:
        raise FileNotFoundError("Install Qcodex on PATH to launch the local agent.")
    with tempfile.TemporaryDirectory(prefix="workflows-client-") as temp:
        program = stage(Path(entry).absolute(), Path(temp), state, limits, managed=managed)
        if program:
            raise SystemExit(subprocess.run([str(program), *argv[1:]]).returncode)
        if managed:
            raise FileNotFoundError("Check the selected release with workflows-client check.")
        print("Unrecognized Qcodex launcher. Native tools are available via MCP only.", file=sys.stderr)
