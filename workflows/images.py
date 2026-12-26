"""Host-selected local image inputs. Never accept filesystem paths from MCP callers."""

import hashlib
from io import BytesIO
from pathlib import Path

from PIL import Image

from .runtime import WorkflowError, check_name, check_text


class ImageBudget:
    """Preflight placements using the selected worker's advertised limits."""

    def __init__(self, policy):
        self.policy = policy
        self.file_limit = policy["max_image_bytes"]
        self.encoded = self.pixels = self.decoded = 0

    def add(self, data):
        if len(data) > self.file_limit:
            raise ValueError("Image exceeds the advertised file limit.")
        try:
            with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as im:
                if im.format.lower() not in self.policy["formats"] or getattr(im, "is_animated", False):
                    raise ValueError("Choose a supported still image.")
                w, h = im.size
                if w * h > self.policy["max_image_pixels"]:
                    raise ValueError("Image exceeds the pixel limit.")
                im.verify()
        except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("Invalid or oversized image.") from exc
        encoded = self.encoded + 4 * ((len(data) + 2) // 3)
        pixels = self.pixels + w * h
        decoded = self.decoded + 4 * ((w + 31) // 32 * 32) * ((h + 31) // 32 * 32)
        if (
            encoded > self.policy["max_request_bytes"]
            or pixels > self.policy["max_request_pixels"]
            or decoded > self.policy["max_decoded_bytes"]
        ):
            raise ValueError("Images exceed the advertised request budget.")
        self.encoded, self.pixels, self.decoded = encoded, pixels, decoded


def image_ids(images, policy):
    if not images:
        return []
    budget = ImageBudget(policy)
    try:
        for data in images:
            budget.add(data)
    except ValueError as exc:
        raise WorkflowError(str(exc)) from exc
    return [hashlib.sha256(data).hexdigest() for data in images]


def read_image(path, limit):
    if not path.is_file():
        raise WorkflowError("An image is missing or is not a regular file.")
    with path.open("rb") as stream:
        return stream.read(limit + 1)


def originals(paths, session):
    if not paths:
        return []
    budget = ImageBudget(session.image_policy())
    images = []
    for path in paths:
        data = read_image(path, budget.file_limit)
        try:
            budget.add(data)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        images.append(data)
    return images


def partitions(paths, batch_size, policy):
    """Check the entire gallery before inference and keep only digests in memory."""
    start, ids, budget = 0, [], ImageBudget(policy)
    for i, path in enumerate(paths):
        data = read_image(path, budget.file_limit)
        if batch_size and len(ids) == batch_size:
            yield start, paths[start:i], ids
            start, ids, budget = i, [], ImageBudget(policy)
        try:
            budget.add(data)
        except ValueError:
            fresh = ImageBudget(policy)
            try:
                fresh.add(data)
            except ValueError as exc:
                raise WorkflowError(str(exc)) from exc
            yield start, paths[start:i], ids
            start, ids, budget = i, [], fresh
        ids.append(hashlib.sha256(data).hexdigest())
    if ids:
        yield start, paths[start:], ids


def gallery(
    run,
    paths: list[Path],
    question,
    *,
    context=None,
    source="base",
    prefix="images",
    batch_size=None,
    max_tokens=512,
    chain=False,
):
    """Inspect independent groups, or append new inputs to the previous completed checkpoint."""
    check_text(question)
    check_name(source)
    if (
        not paths
        or (batch_size is not None and (type(batch_size) is not int or batch_size < 1))
        or not 1 <= max_tokens <= min(16384, run.limits.chunk * 64)
    ):
        raise WorkflowError("Choose a positive batch size and a valid output allowance.")
    policy = run.image_policy()
    batches = list(partitions(paths, batch_size, policy))
    count = len(batches)
    if count > run.limits.branches:
        raise WorkflowError("Increase --branches to cover the image groups, up to 64.")
    names = [f"{prefix}-{i + 1}" for i in range(count)]
    check_name(names[-1])
    if source in names:
        raise WorkflowError("Choose a prefix distinct from the gallery source.")
    required = len(set(names) - run.jobs.keys())
    if (
        len(run.jobs) + required > run.limits.branches
        or run.reserved() + run.base_reservation() + required * max_tokens > run.limits.tokens
    ):
        raise WorkflowError("Gallery exceeds the remaining branch or output budget.")
    if context is None:
        run.parent(source)
    elif source != "base":
        raise WorkflowError("Select an existing source or provide a new shared context.")
    # Check file and request identities before any inference. Keep only one group in memory.
    groups = []
    for i, name in enumerate(names):
        start, files, ids = batches[i]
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
        images = originals(files, run)
        if image_ids(images, policy) != ids:
            raise WorkflowError("Gallery input changed after validation.")
        row = run.fork(name, prompt, parent, max_tokens, images=images)
        results.append(row)
        if chain and row["status"] != "complete":
            break
    done = all(row["status"] == "complete" for row in results)
    return {"status": "complete" if done else "incomplete", "images": len(paths), "groups": results}
