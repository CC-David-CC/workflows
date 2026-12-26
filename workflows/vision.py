"""Read the deployment's effective settings without starting an inference turn."""

import json
import os
import subprocess
from pathlib import Path

from .release import selected_launcher
from .runtime import WorkflowError


def advertised(report):
    policy = report["limits"].get("image_policy")
    if policy is None:
        return None
    required = (
        "max_image_bytes",
        "max_request_bytes",
        "max_image_pixels",
        "max_request_pixels",
        "max_decoded_bytes",
        "max_tokens_per_image",
    )
    if (
        not isinstance(policy, dict)
        or type(policy.get("version")) is not int
        or policy["version"] != 1
        or policy.get("context") != "prompt_and_output"
        or "max_images" not in policy
        or policy["max_images"] is not None
        or not isinstance(policy.get("formats"), list)
        or not policy["formats"]
        or any(f not in ("png", "jpeg") for f in policy["formats"])
        or any(type(policy.get(k)) is not int or policy[k] < 1 for k in required)
    ):
        raise ValueError("Unsupported vision settings.")
    return policy


def read_policy(name, info):
    try:
        candidate = advertised({"limits": info})
    except ValueError as exc:
        raise WorkflowError(f"{name} has an invalid image policy.") from exc
    if candidate is None:
        raise WorkflowError(f"{name} does not advertise an image policy.")
    return candidate


def validate_catalog(listing):
    models = listing.get("data") if isinstance(listing, dict) else listing
    if not isinstance(models, list):
        raise WorkflowError("Expected the Qcodex or WebOS model list.")
    policy = None
    workers = {}
    for entry in models:
        if not isinstance(entry, dict):
            raise WorkflowError("Invalid model entry.")
        info = entry.get("webos", entry.get("worker_group"))
        if not isinstance(info, dict) or info.get("maintenance") or not info.get("vision"):
            continue
        name = entry.get("id")
        if not isinstance(name, str) or not name or name in workers:
            raise WorkflowError("Expected unique worker IDs.")
        candidate = read_policy(name, info)
        if policy is not None and policy != candidate:
            changed = sorted(
                k for k in policy.keys() | candidate.keys() if policy.get(k) != candidate.get(k)
            )
            raise WorkflowError(f"{name} differs from {next(iter(workers))} in {', '.join(changed)}.")
        policy = candidate
        window = info.get("native_context_tokens", info.get("context_tokens"))
        if type(window) is not int or window < 2:
            raise WorkflowError(f"{name} has no usable context window.")
        workers[name] = {
            "context_tokens": window,
            "native_forks": info.get("native_forks") is True,
            "prefix_reuse": info.get("prefix_reuse") is True,
            "turn_usage": info.get("turn_usage") is True,
        }
    if not workers:
        raise WorkflowError("No active vision workers in the catalog.")
    return {"workers": workers, "image_policy": policy}


def compare_worker(catalog, name, report):
    worker = catalog["workers"].get(name)
    if worker is None:
        raise WorkflowError(f"{name} is absent from the active vision catalog.")
    if not isinstance(report, dict) or not isinstance(report.get("limits", report), dict):
        raise WorkflowError(f"Invalid worker report for {name}.")
    if report.get("model", name) != name:
        raise WorkflowError(f"Worker report belongs to another model than {name}.")
    policy = read_policy(name, report.get("limits", report))
    # Transport and memory budgets may narrow what the backend accepts.
    for key, value in catalog["image_policy"].items():
        if (
            key
            in {
                "max_image_bytes",
                "max_request_bytes",
                "max_image_pixels",
                "max_request_pixels",
                "max_decoded_bytes",
            }
            and policy[key] >= value
        ):
            continue
        if policy.get(key) != value:
            raise WorkflowError(f"{name} worker and catalog differ in {key}.")
    if "max_context" in report and report["max_context"] != worker["context_tokens"]:
        raise WorkflowError(f"{name} worker and catalog differ in context size.")
    for flag in ("native_forks", "prefix_reuse", "turn_usage"):
        if flag in report and report[flag] is not worker[flag]:
            raise WorkflowError(f"{name} worker and catalog differ in {flag}.")


def live_catalog():
    try:
        result = subprocess.run(
            [
                os.environ.get("QCODEX_LAUNCHER_BIN") or selected_launcher() or "qcodex",
                "models",
                "--json",
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WorkflowError("Could not read the Qcodex model catalog.") from exc
    return result.stdout


def check_models(path=None, reports=()):
    try:
        catalog = validate_catalog(json.loads(path.read_bytes() if path else live_catalog()))
        for name, file in reports:
            compare_worker(catalog, name, json.loads(Path(file).read_bytes()))
            catalog["workers"][name]["report_checked"] = True
        return catalog
    except (json.JSONDecodeError, UnicodeError) as exc:
        raise WorkflowError("Expected JSON in the model catalog and worker reports.") from exc
