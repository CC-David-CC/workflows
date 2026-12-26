"""Build or select a local Qcodex release for future Workflows sessions on Linux or WSL."""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from .desktop import LAUNCHERS, PREFIX_LAUNCHER, WORKFLOW_LAUNCHER, digest


def location():
    root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not root.is_absolute():
        raise ValueError("Use an absolute XDG_DATA_HOME.")
    return root / "workflows" / "qcodex"


def selected_launcher():
    pointer = location() / "current"
    if pointer.is_symlink():
        return pointer.resolve(strict=True) / "launcher/qcodex.py"
    return None


def check(folder):
    launcher = folder / "launcher/qcodex.py"
    runtime = folder / "runtime/bin/codex"
    if not all(path.is_file() and os.access(path, os.X_OK) for path in (launcher, runtime)):
        raise ValueError("Expected a paired executable launcher/qcodex.py and runtime/bin/codex.")
    if digest(launcher) not in LAUNCHERS:
        raise ValueError("Untested launcher. Check the desktop helper protocol before activation.")
    if (
        digest(launcher) in (PREFIX_LAUNCHER, WORKFLOW_LAUNCHER)
        and not launcher.with_name("workflow_turn.py").is_file()
    ):
        raise ValueError("Incomplete release. Missing workflow_turn.py")
    for filename in (
        "fleet_ui.py",
        "fleet_rpc.py",
        "models.json",
        "side_items.json",
        "thinking_policy.py",
        "webos_hook.py",
    ):
        if not launcher.with_name(filename).is_file():
            raise ValueError("Incomplete release. Missing " + filename)
    version = subprocess.check_output([str(runtime), "--version"], text=True, timeout=15).strip()
    if version.split()[-1:] != ["0.179.0"]:
        raise ValueError("This integration has been checked against Qcodex 0.179.0.")
    return version


def build(checkout):
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise ValueError("Use Ubuntu x86-64, including Ubuntu under WSL 2.")
    source = checkout.resolve(strict=True)
    if digest(source / "qcodex/qcodex.py") not in LAUNCHERS:
        raise ValueError("Choose a supported Qcodex checkout.")
    revision = subprocess.check_output(["git", "-C", source, "rev-parse", "HEAD"], text=True).strip()
    if subprocess.check_output(["git", "-C", source, "status", "--porcelain"]):
        raise ValueError("Build from a clean checkout so the revision identifies its source.")
    root = location() / "versions"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = root / revision
    if dest.exists():
        check(dest)
        return dest
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "release"
        shutil.copytree(
            source / "qcodex", stage / "launcher", ignore=shutil.ignore_patterns("__pycache__")
        )
        subprocess.run(
            [
                sys.executable,
                "scripts/build_codex_package.py",
                "--target",
                "x86_64-unknown-linux-gnu",
                "--package-dir",
                stage / "runtime",
            ],
            env=dict(os.environ, CODEX_REPO_ROOT=str(source)),
            cwd=source,
            check=True,
        )
        check(stage)
        stage.rename(dest)
    return dest


def use(folder):
    folder = folder.resolve(strict=True)
    version = check(folder)
    root = location()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / "current"
    if target.exists() and not target.is_symlink():
        raise ValueError("Current release path is occupied by a regular file or directory.")
    link = root / (".current-" + uuid.uuid4().hex)
    link.symlink_to(folder, target_is_directory=True)
    try:
        link.replace(target)
    finally:
        link.unlink(missing_ok=True)
    return version


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("build", help="Build a clean local Codex fork checkout").add_argument(
        "checkout", type=Path
    )
    commands.add_parser("check", help="Validate an existing trusted release").add_argument(
        "folder", type=Path
    )
    commands.add_parser(
        "use", help="Switch future Workflows launches to this trusted release"
    ).add_argument("folder", type=Path)
    commands.add_parser("reset", help="Use the Qcodex on PATH again")
    commands.add_parser("status", help="Show the selected local release")
    args = parser.parse_args()
    try:
        if args.command == "build":
            print(build(args.checkout))
        elif args.command == "check":
            print(check(args.folder))
        elif args.command == "use":
            print(use(args.folder), selected_launcher())
        elif args.command == "reset":
            current = location() / "current"
            if current.is_symlink():
                current.unlink()
        else:
            print(selected_launcher() or shutil.which("qcodex") or "Qcodex unavailable on PATH")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
