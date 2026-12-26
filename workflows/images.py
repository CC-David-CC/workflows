"""Host-selected local image inputs. Never accept filesystem paths from MCP callers."""

from pathlib import Path

from .runtime import WorkflowError, check_name, check_text, image_ids


def originals(paths):
    if len(paths) > 8:
        raise WorkflowError(
            "Each native request accepts up to eight images. Use gallery for larger sets."
        )
    images = []
    for path in paths:
        if not path.is_file():
            raise WorkflowError("An image is missing or is not a regular file.")
        with path.open("rb") as file:
            data = file.read(16 * 1024**2 + 1)
        if not data or len(data) > 16 * 1024**2:
            raise WorkflowError("Choose nonempty images of up to 16 MiB each.")
        images.append(data)
    return images


def gallery(
    run,
    paths: list[Path],
    question,
    *,
    context=None,
    source="base",
    prefix="images",
    batch_size=8,
    max_tokens=512,
    chain=False,
):
    """Inspect independent groups, or append new inputs to the previous completed checkpoint."""
    check_text(question)
    check_name(source)
    if (
        not paths
        or not 1 <= batch_size <= 8
        or not 1 <= max_tokens <= min(16384, run.limits.chunk * 64)
    ):
        raise WorkflowError("Choose a batch of one through eight images and a valid output allowance.")
    count = (len(paths) + batch_size - 1) // batch_size
    if count > run.limits.branches:
        raise WorkflowError("Increase --branches to cover the image groups, up to 64.")
    names = [f"{prefix}-{i + 1}" for i in range(count)]
    check_name(names[-1])
    if source in names:
        raise WorkflowError("Choose a prefix distinct from the gallery source.")
    required = len(set(names) - run.jobs.keys())
    if (
        len(run.jobs) + required > run.limits.branches
        or run.reserved() + required * max_tokens > run.limits.tokens
    ):
        raise WorkflowError("Gallery exceeds the remaining branch or output budget.")
    if context is None:
        run.parent(source)
    elif source != "base":
        raise WorkflowError("Select an existing source or provide a new shared context.")
    # Check file and request identities before any inference. Keep only one group in memory.
    groups = []
    for i, name in enumerate(names):
        start = i * batch_size
        files = paths[start : start + batch_size]
        ids = image_ids(originals(files))
        prompt = f"Images {start + 1} through {start + len(files)} in order.\n{question}"
        check_text(prompt)
        parent = names[i - 1] if chain and i else source
        if name in run.jobs:
            prior = run.inputs(run.jobs[name])
            if (
                prior["source"] != parent
                or prior["prompt"] != prompt
                or prior["image_ids"] != ids
                or prior["max_tokens"] != max_tokens
                or prior["evidence"]
            ):
                raise WorkflowError(
                    "This gallery differs from the saved inputs. Choose another prefix."
                )
        groups.append((name, files, ids, prompt, parent))
    if context is not None:
        run.prepare(context)
    results = []
    for name, files, ids, prompt, parent in groups:
        images = originals(files)
        if image_ids(images) != ids:
            raise WorkflowError("Gallery input changed after validation.")
        row = run.fork(name, prompt, parent, max_tokens, images=images)
        results.append(row)
        if chain and row["status"] != "complete":
            break
    done = all(row["status"] == "complete" for row in results)
    return {"status": "complete" if done else "incomplete", "images": len(paths), "groups": results}
