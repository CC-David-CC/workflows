"""A single BranchWrite workflow with a bounded set of independent PCC forks."""

import hashlib
import json
import os
import re
import stat
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from branchwrite.client_setup import connection_path, key_for_connection, read_connection
from branchwrite.cow_client import BranchHead, CowClient, OperationIndeterminate, OperationJournal
from branchwrite.cow_fork import dispatch_fork, fork_call
from branchwrite.image_policy import ImageBudget
from branchwrite.kernel import CallSpec, FrameKernel, ResultContract
from branchwrite.model_dispatch import ModelAdapter, admit_model, step_model
from branchwrite.records import Artifact, RuntimeLog, decode, encode


class WorkflowError(ValueError):
    """An error safe to show to the caller."""


@dataclass(frozen=True)
class Limits:
    branches: int = 12
    tokens: int = 16384
    chunk: int = 512

    def __post_init__(self):
        for value, maximum in ((self.branches, 64), (self.tokens, 1048576), (self.chunk, 4096)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise WorkflowError(f"Expected a positive integer up to {maximum}.")


def check_text(text):
    if type(text) is not str or not text.strip() or len(text.encode()) > 65536:
        raise WorkflowError("Supply nonempty text up to 65536 UTF-8 bytes.")


def check_name(name):
    if type(name) is not str or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", name):
        raise WorkflowError("Use 1–48 letters, digits, underscores or hyphens, starting with a letter.")


def image_ids(images, policy):
    budget = ImageBudget(policy)
    result = []
    for image in images:
        try:
            budget.add(image)
        except ValueError as exc:
            raise WorkflowError(str(exc)) from exc
        result.append(hashlib.sha256(image).hexdigest())
    return result


def image_parts(images, text):
    return [*({"type": "image", "image_id": key} for key in images), {"type": "text", "text": text}]


def connect(state: Path):
    """Use BranchWrite's own settings and key binding. Never take an endpoint from MCP."""
    path = connection_path()
    if not path.is_file():
        raise WorkflowError("Configure BranchWrite first or set BW_COW_CONNECTION.")
    config = read_connection(path)
    key = key_for_connection(config)
    if not key:
        raise WorkflowError("Set BW_COW_API_KEY or use the matching saved BranchWrite credential.")
    client = CowClient.http(
        config["endpoint_url"],
        journal=OperationJournal(state / "operations"),
        api_key=key,
        endpoint_pin=config["endpoint_pin"],
        # Bound a single HTTP read while allowing slow prefill and cold restores.
        timeout=900,
    )
    return client, {k: config[k] for k in ("model_contract_id", "execution_profile_id", "eos_tokens")}


def check_service(client, profile):
    report = client.require_capabilities(
        profile["model_contract_id"],
        profile["execution_profile_id"],
        required=("text", "branches", "controllers"),
    )
    info = client.transport.request("GET", "/cow/info").json_value
    if (
        not isinstance(info, dict)
        or info.get("service") != "context-cow"
        or any(info.get(k) != v for k, v in profile.items())
    ):
        raise WorkflowError("PCC model, profile or EOS tokens differ from the BranchWrite connection.")
    return {
        "service": "context-cow",
        **profile,
        "scheduling": report.get("scheduling"),
        "image_policy": client.image_policy,
        "features": {
            k: report["features"][k]
            for k in ("images", "physical_prefix_sharing", "native_residency", "pause_resume")
            if k in report["features"]
        },
    }


@contextmanager
def open_run(state: Path, limits: Limits | None = None, *, offline=False):
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = state.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise WorkflowError("Use a private state directory owned by you with mode 0700.")
    with RuntimeLog(state / "ledger") as log:
        client, profile = (None, None) if offline else connect(state)
        yield Run(FrameKernel(log), client, profile, limits)


class Run:
    """The BranchWrite kernel is the only index of requests and their dispositions."""

    def __init__(self, kernel, client, profile, limits):
        self.kernel = kernel
        self.log = kernel.log
        self.client = client
        saved = self.inputs("run") if kernel.frames() else None
        self.limits = limits or (Limits(**saved["limits"]) if saved else Limits())
        self.jobs = {f["id"][4:]: f["id"] for f in kernel.frames() if f["id"].startswith("job-")}
        if client is None:
            self.profile = saved["profile"] if saved else {}
            self.id = saved["id"] if saved else None
            return
        self.profile = profile
        self.id = saved["id"] if saved else "wf-" + uuid.uuid4().hex
        self.adapter = ModelAdapter(
            client,
            run_id=self.id,
            model_contract_id=profile["model_contract_id"],
            execution_profile_id=profile["execution_profile_id"],
            eos_tokens=tuple(profile["eos_tokens"]),
        )
        self.config = {
            "id": self.id,
            "version": 1,
            "adapter": self.adapter.identity,
            "limits": asdict(self.limits),
            "profile": profile,
        }
        if saved and saved != self.config:
            raise WorkflowError("This run has different limits, endpoint or model bindings.")

    def put(self, data):
        return self.log.put_artifact(encode(data))

    def inputs(self, frame):
        return decode(self.log.read_artifact(Artifact(*self.kernel.frame(frame)["inputs"])))

    def result(self, frame):
        item = self.kernel.frame(frame)
        if item["state"] != "Closed":
            raise WorkflowError("Only completed results can be used as sources.")
        return self.kernel.slot_value(item["parent"], item["parent_epoch"], item["slot"])

    def image_policy(self):
        # Reuse BranchWrite's validated response while planning the gallery.
        # prepare and fork refresh capabilities before issuing new work.
        if self.client.image_policy is None:
            check_service(self.client, self.profile)
        return self.client.image_policy

    def upload(self, namespace, images, ids):
        verified = set()
        for image, expected in zip(images, ids, strict=True):
            if expected in verified:
                continue
            uploaded = self.client.upload_image(namespace, image)
            if uploaded.image_id != expected:
                raise WorkflowError("Image upload digest changed.")
            verified.add(expected)

    def prepare(self, context, images=()):
        check_text(context)
        ids = image_ids(images, self.image_policy() if images else None)
        root_input = {"context": context, "image_ids": ids}
        k = self.kernel
        if not k.frames():
            k.create_root(
                "run",
                "attempt-run",
                self.put(("workflows", 1, root_input)),
                self.put(self.config),
                ResultContract("Session", "record"),
            )
        root = k.frame("run")
        if decode(self.log.read_artifact(Artifact(*root["definition"]))) != (
            "workflows",
            1,
            root_input,
        ):
            raise WorkflowError("The base is immutable. Start another run for a new context.")
        if root["epoch"] == 0:
            # Reserve independent scopes up front. An unfinished native call owns its
            # own scope and can never be mistaken for a completed sibling.
            definition = self.put(("workflows.scope", 1))
            inputs = self.put(self.config)
            calls = [
                CallSpec(
                    "base",
                    "attempt-base",
                    "base",
                    "EXPAND",
                    definition,
                    self.put(root_input),
                    ResultContract("Context", "record"),
                )
            ]
            for name in ["advisor", *(f"slot-{i}" for i in range(self.limits.branches))]:
                calls.append(
                    CallSpec(
                        name,
                        "attempt-" + name,
                        name,
                        "FLOW",
                        definition,
                        inputs,
                        ResultContract("Branch", "record"),
                    )
                )
            k.spawn("run", expected_epoch=0, calls=tuple(calls), next_pc=1)
        base = k.frame("base")
        if base["state"] != "Closed":
            op = self.id + "-context"
            if base["dispatch"] is None:
                service = check_service(self.client, self.profile)
                if images and not service["features"].get("images", {}).get("enabled"):
                    raise WorkflowError("The selected PCC service does not support image input.")
                ns = self.client.create_namespace("Workflows " + self.id, self.id + "-namespace")
                messages = [{"role": "system", "content": context}]
                if images:
                    self.upload(ns["namespace_id"], images, ids)
                    parts = image_parts(ids, "Use these images as shared reference material.")
                    messages.append({"role": "user", "content": parts})
                request = {"namespace": ns["namespace_id"], "messages": messages}
                k.dispatch("base", op, self.put(request))
                ready = self.client.load_context(self.id, ns["namespace_id"], messages, op)
            else:
                ready = self.client.read_completed_generation(op)
            self._record_base(ready, op)
        return {"name": "base", "status": "ready", **self.result("base")}

    def _record_base(self, ready, op):
        receipt = ready.receipt
        if (
            receipt.branch.name != self.id
            or receipt.branch.revision != 1
            or any(
                receipt.raw.get(key) != self.profile[key]
                for key in ("model_contract_id", "execution_profile_id")
            )
        ):
            raise WorkflowError("PCC returned a different context or model binding.")
        self.kernel.record_result(
            "base",
            op,
            {
                "head": asdict(receipt.branch),
                "operation_id": op,
                "image_ids": self.inputs("base")["image_ids"],
            },
        )

    def parent(self, source):
        if source == "base" and self.kernel.frames() and self.kernel.frame("run")["epoch"]:
            return BranchHead.parse(self.result("base")["head"])
        if source not in self.jobs:
            raise WorkflowError("Unknown source. Prepare the base or choose a completed fork.")
        return BranchHead.parse(self.result(self.jobs[source])["head"])

    def reserved(self):
        return sum(self.inputs(frame)["max_tokens"] for frame in self.jobs.values())

    def fork(self, name, prompt, source="base", max_tokens=1024, evidence=(), *, images=()):
        from .graph import normalize, with_evidence

        evidence = normalize(evidence)
        check_name(name)
        check_text(prompt)
        check_name(source)
        if name == "base":
            raise WorkflowError("The name base is reserved.")
        if type(max_tokens) is not int or not 1 <= max_tokens <= min(16384, self.limits.chunk * 64):
            raise WorkflowError("Invalid output allowance for the configured request size.")
        head = self.parent(source)
        content = with_evidence(self, prompt, source, evidence)
        ids = image_ids(images, self.image_policy() if images else None)
        request = {
            "source": source,
            "head": asdict(head),
            "prompt": prompt,
            "max_tokens": max_tokens,
            "evidence": list(evidence),
            "content": image_parts(ids, content) if ids else content,
            "image_ids": ids,
        }
        if name in self.jobs:
            if request != self.inputs(self.jobs[name]):
                raise WorkflowError("That name is bound to a different request. Choose a new name.")
            return self._step(name)

        if len(self.jobs) >= self.limits.branches or self.reserved() + max_tokens > self.limits.tokens:
            raise WorkflowError("Session branch or token budget exceeded.")
        service = check_service(self.client, self.profile)
        mode = "ask" if source == "base" else "append_user"
        check = self.client.text_context_preflight(head, mode, content, max_tokens)
        if any(
            check[key] != self.profile[key] for key in ("model_contract_id", "execution_profile_id")
        ):
            raise WorkflowError("PCC preflight has a different model binding.")
        if not check["fits"]:
            raise WorkflowError(
                f"Only {check['available_output_tokens']} output tokens fit this context."
            )
        if images:
            if not service["features"].get("images", {}).get("enabled"):
                raise WorkflowError("The selected PCC service does not support image input.")
            # Each placement needs at least one position. PCC checks the real
            # grids, separators and remaining output before committing the fork.
            if check["available_output_tokens"] < max_tokens + len(ids):
                raise WorkflowError("No room for the images and requested output.")
            self.upload(self.client.image_namespace(head), images, ids)
        slot = f"slot-{len(self.jobs)}"
        job = "job-" + name
        call = CallSpec(
            job,
            "attempt-job-" + name,
            "job",
            "FLOW",
            self.put(("workflows.fork", 1)),
            self.put(request),
            ResultContract("Answer", "record"),
        )
        self.kernel.spawn(slot, expected_epoch=0, calls=(call,), next_pc=1)
        self.jobs[name] = job
        return self._step(name)

    def _step(self, name):
        k = self.kernel
        job = self.jobs[name]
        request = self.inputs(job)
        parent = BranchHead.parse(request["head"])
        frame = k.frame(job)
        if frame["epoch"] == 0:
            call = fork_call(
                k,
                self.adapter,
                child_id="fork-" + name,
                attempt_id="copy-" + name,
                slot="fork",
                source=parent,
                snapshot=parent.tip,
                name=self.id + "-" + name,
            )
            k.spawn(job, expected_epoch=0, calls=(call,), next_pc=1)
        if k.frame(job)["epoch"] == 1:
            forked = dispatch_fork(k, self.adapter, "fork-" + name)
            k.resume(job, 1)
            plan = self.adapter.freeze(
                BranchHead.parse(forked["branch"]),
                mode="ask" if request["source"] == "base" else "append_user",
                content=request["content"],
                request_tokens=self.limits.chunk,
                max_requests=64,
                max_output_tokens=request["max_tokens"],
                max_result_bytes=65536,
                context_preflight=not request["image_ids"],
            )
            admit_model(
                k,
                self.adapter,
                job,
                expected_epoch=1,
                child_id="model-" + name,
                attempt_id="answer-" + name,
                slot="answer",
                next_pc=2,
                plan=plan,
            )
        if k.frame(job)["state"] != "Closed":
            while True:
                step = step_model(k, self.adapter, "model-" + name)
                if step.status == "budget_exhausted":
                    return self.describe(name)
                if step.status == "complete":
                    break
                if step.status != "partial":
                    raise WorkflowError("Unexpected BranchWrite model state.")
            k.resume(job, 2)
            answer = k.slot_value(job, 2, "answer")
            head = BranchHead.parse(answer["native_receipt"])
            k.finish(
                job,
                {"head": asdict(head), "text": answer["text"]},
                provenance=tuple(
                    Artifact(*k.frame(prefix + name)["result"]) for prefix in ("fork-", "model-")
                ),
            )
        slot = frame["parent"]
        if k.frame(slot)["state"] != "Closed":
            k.resume(slot, 1)
            k.finish(slot, {"name": name}, provenance=(Artifact(*k.frame(job)["result"]),))
        return self.describe(name, include_text=True)

    def describe(self, name, *, include_text=False):
        if name not in self.jobs:
            raise WorkflowError("Unknown fork name.")
        k = self.kernel
        job = self.jobs[name]
        request = self.inputs(job)
        summary = {
            "name": name,
            "source": request["source"],
            "evidence": request["evidence"],
            "image_ids": request["image_ids"],
            "source_snapshot": request["head"]["tip"],
            "max_tokens": request["max_tokens"],
            "consumed_tokens": 0,
            "operations": [],
            "status": "pending",
        }
        children = [f for f in k.frames() if f["parent"] in (job, "model-" + name)]
        for child in children:
            if not child["dispatch"]:
                continue
            op = child["dispatch"][0]
            summary["operations"].append(op)
            if child["state"] != "Closed":
                summary["unresolved"] = op
            elif child["contract"][0] == "COWNativeReceipt":
                response = self.result(child["id"])["response"]
                payload = json.loads(self.log.read_artifact(Artifact(*response)))
                summary["consumed_tokens"] += len(payload["answer"]["tokens"])
        if k.frame(job)["state"] == "Closed":
            answer = self.result(job)
            summary.update(status="complete", head=answer["head"])
            if include_text:
                summary["text"] = answer["text"]
        elif (
            summary["consumed_tokens"] >= request["max_tokens"]
            or len(summary["operations"]) >= 65
            and "unresolved" not in summary
        ):
            summary["status"] = "budget_exhausted"
        return summary

    def status(self, name=None):
        if name is not None:
            return self.describe(name, include_text=True)
        base = {"status": "unprepared"}
        if self.kernel.frames() and self.kernel.frame("run")["epoch"]:
            frame = self.kernel.frame("base")
            if frame["state"] == "Closed":
                base = {"status": "ready", **self.result("base")}
            else:
                base = {
                    "status": "pending",
                    "operation_id": self.id + ("-context" if frame["dispatch"] else "-namespace"),
                }
        advice = next((f for f in self.kernel.frames() if f["id"] == "advice"), None)
        return {
            "qcodex_task": advice["state"] if advice else None,
            "base": base,
            "profile": self.profile,
            "limits": asdict(self.limits),
            "reserved_tokens": self.reserved(),
            "forks": [self.describe(n) for n in self.jobs],
        }

    def resume(self, name):
        """Recover only this scope's original operation. Never guess from a newer head."""
        if name == "base":
            if not self.kernel.frames() or not self.kernel.frame("run")["epoch"]:
                raise WorkflowError("Prepare the base first.")
            base = self.kernel.frame("base")
            if base["state"] != "Closed":
                if not base["dispatch"]:
                    inputs = self.inputs("base")
                    if inputs["image_ids"]:
                        raise WorkflowError(
                            "Supply the original images again to finish preparing the base."
                        )
                    return self.prepare(inputs["context"])
                op = base["dispatch"][0]
                self.client.reconcile_generation(op)
                self._record_base(self.client.read_completed_generation(op), op)
            return {"name": "base", "status": "ready", **self.result("base")}
        current = self.describe(name, include_text=True)
        if current["status"] == "complete":
            return current
        if op := current.get("unresolved"):
            if self.client.journal.read(op) is None:
                raise OperationIndeterminate("Original intent unavailable")
            if self.kernel.frame("fork-" + name)["state"] != "Closed":
                if not self.client.recover(op).durable:
                    raise OperationIndeterminate("Original fork is unsettled")
            else:
                self.client.reconcile_generation(op)
        return self._step(name)
