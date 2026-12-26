"""Batch input for the same operations exposed individually over MCP."""

from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from .graph import Evidence, names, normalize, passages, validate_evidence
from .runtime import Run, WorkflowError, check_name, check_text, request_count


class Fork(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    prompt: str
    source: str = "base"
    evidence: list[Evidence] = Field(default_factory=list)
    max_tokens: Annotated[int, Field(ge=1, le=16384)] = 1024


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    context: str | None = None
    forks: Annotated[list[Fork], Field(min_length=1, max_length=64)]

    def execute(self, run: Run, images=(), *, tools=False, max_requests=None):
        # Reject an invalid graph, changed request or impossible aggregate budget
        # before the first network call. Context capacity still depends on PCC.
        capacity = request_count(tools, max_requests)
        available = {"base"}
        if self.context is not None:
            check_text(self.context)
        elif images:
            raise WorkflowError("Supply context to prepare an image base.")
        else:
            run.parent("base")
            existing = {n for n in run.jobs if run.describe(n)["status"] == "complete"}
            available.update(existing - {f.name for f in self.forks})
        complete = available.copy()
        tokens = run.reserved() + run.base_reservation()
        branches = len(run.jobs)
        for fork in self.forks:
            check_name(fork.name)
            check_text(fork.prompt)
            evidence = normalize(fork.evidence)
            validate_evidence(evidence, fork.source, available | run.findings.keys())
            if fork.name in run.findings:
                raise WorkflowError("A saved finding already uses this name.")
            for ref, name in zip(evidence, names(evidence)):
                if name in run.findings:
                    passages(run.findings[name]["text"], ref)
                if name in run.jobs and run.describe(name)["status"] == "complete":
                    passages(run.result(run.jobs[name])["text"], ref)
            if fork.name in available or fork.source not in available:
                raise WorkflowError("Use distinct names and reference only base or earlier forks.")
            if fork.name in run.jobs:
                prior = run.inputs(run.jobs[fork.name])
                if (
                    prior.get("tool_workspace") != (str(Path.cwd()) if tools else None)
                    or prior.get("max_requests", 1) != capacity
                    or prior["image_ids"]
                    or any(prior[k] != v for k, v in fork.model_dump(exclude={"name"}).items())
                ):
                    raise WorkflowError("The plan changed an existing fork.")
            else:
                tokens += capacity * fork.max_tokens
                branches += 1
            available.add(fork.name)
        if tokens > run.limits.tokens or branches > run.limits.branches:
            raise WorkflowError("Plan exceeds the session budget.")
        base = run.prepare(self.context, images) if self.context is not None else run.status()["base"]
        if base["status"] != "ready":
            complete.discard("base")
        answers = []
        for fork in self.forks:
            if fork.source not in complete or any(
                n not in complete and n not in run.findings for n in names(normalize(fork.evidence))
            ):
                answers.append({"name": fork.name, "source": fork.source, "status": "blocked"})
                continue
            answer = run.fork(**fork.model_dump(), tools=tools, max_requests=capacity)
            answers.append(answer)
            if answer["status"] == "complete":
                complete.add(fork.name)
        return {
            "status": "complete" if complete == available else "incomplete",
            "base": base,
            "forks": answers,
            "reserved_tokens": run.reserved(),
            **run.profile,
        }
