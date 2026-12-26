"""Private text overlays on pinned Git blobs. Promotion never touches the checkout."""

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path, PurePosixPath
from types import MappingProxyType

from .runtime import WorkflowError


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def require(ok, message):
    if not ok:
        raise WorkflowError(message)


def git(root, *args, data=None, index=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_LITERAL_PATHSPECS="1")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-C", str(root), *args],
        env=env,
        input=data,
        check=True,
        capture_output=True,
    ).stdout.decode()


def snapshot(root, paths):
    """Capture only explicitly requested, committed regular UTF-8 files."""
    root = Path(root).resolve(strict=True)
    require(
        git(root, "rev-parse", "--show-toplevel").strip() == str(root), "Choose the repository root."
    )
    base = git(root, "rev-parse", "--verify", "HEAD^{commit}").strip()
    files = {}
    for path in paths:
        parts = PurePosixPath(path)
        require(
            not parts.is_absolute()
            and path == str(parts)
            and parts.parts
            and not {"..", ".git"}.intersection(p.lower() for p in parts.parts)
            and all(c.isprintable() and c != "\\" for c in path),
            "Unsafe path.",
        )
        row = git(root, "ls-tree", "-z", base, "--", path)
        attr, _, found = row.partition("\t")
        require(
            found == path + "\0" and attr.startswith(("100644 blob ", "100755 blob ")),
            "Select an existing regular file.",
        )
        mode, _, obj = attr.split()
        require(int(git(root, "cat-file", "-s", obj)) <= 48000, "Large source file.")
        text = git(root, "cat-file", "blob", obj)
        require("\0" not in text, "Choose text files.")
        files[path] = dict(mode=mode, blob=obj, text=text)
    require(files and len(files) == len(paths), "Supply distinct files.")
    return dict(root=str(root), head=base, files=files)


def overlay(text, view):
    """A model can only propose full replacements inside the host's list."""

    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "Repeated key.")
        return result

    changes = json.loads(text, object_pairs_hook=unique)
    require(isinstance(changes, dict) and changes.keys() == {"replace"}, "Invalid patch object.")
    updates = changes["replace"]
    require(isinstance(updates, dict) and updates and updates.keys() <= view.keys(), "Unapproved path.")
    require(
        all(
            isinstance(v, str) and "\0" not in v and len(v.encode()) <= 48000 for v in updates.values()
        ),
        "Invalid replacement.",
    )
    require(any(view[k] != v for k, v in updates.items()), "Empty change.")
    return updates


def publish(snapshot, changes, branch, approval, expected, verify):
    """Local commit under a new ref only. No checkout, merge, client callback or push."""
    require(approval == expected, "Review the exact change and destination first.")
    root = snapshot["root"]
    base = snapshot["head"]
    files = snapshot["files"]
    require(changes and changes.keys() <= files.keys(), "Invalid patch.")
    require(
        verify(
            MappingProxyType({k: v["text"] for k, v in files.items()}),
            MappingProxyType({k: changes.get(k, v["text"]) for k, v in files.items()}),
        )
        is True,
        "Independent verification failed.",
    )
    require(git(root, "rev-parse", "HEAD").strip() == base, "Source changed. Review again.")
    ref = "refs/heads/workflows/" + branch
    git(root, "check-ref-format", ref)
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        git(root, "read-tree", base, index=index)
        for name, content in changes.items():
            oid = git(root, "hash-object", "-w", "--stdin", data=content.encode()).strip()
            git(
                root,
                "update-index",
                "--add",
                "--cacheinfo",
                files[name]["mode"],
                oid,
                name,
                index=index,
            )
        tree = git(root, "write-tree", index=index).strip()
        commit = git(
            root, "commit-tree", tree, "-p", base, "-m", "Apply reviewed workflow " + branch
        ).strip()
    git(root, "update-ref", ref, commit, "0" * len(base))
    return {"ref": ref, "commit": commit}
