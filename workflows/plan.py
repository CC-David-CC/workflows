"""Batch input for the same operations exposed individually over MCP."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from .graph import Evidence, names, normalize, passages, validate_evidence
from .runtime import Run, WorkflowError, check_name, check_text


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

    def execute(self, run: Run, images=()):
        # Reject an invalid graph, changed request or impossible aggregate budget
        # before the first network call. Context capacity still depends on PCC.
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
        tokens = run.reserved()
        branches = len(run.jobs)
        for fork in self.forks:
            check_name(fork.name)
            check_text(fork.prompt)
            evidence = normalize(fork.evidence)
            validate_evidence(evidence, fork.source, available)
            for ref, name in zip(evidence, names(evidence)):
                if name in run.jobs and run.describe(name)["status"] == "complete":
                    passages(run.result(run.jobs[name])["text"], ref)
            if fork.name in available or fork.source not in available:
                raise WorkflowError("Use distinct names and reference only base or earlier forks.")
            if fork.max_tokens > run.limits.chunk * 64:
                raise WorkflowError("A fork would require more than 64 native requests.")
            if fork.name in run.jobs:
                prior = run.inputs(run.jobs[fork.name])
                if prior["image_ids"] or any(
                    prior[k] != v for k, v in fork.model_dump(exclude={"name"}).items()
                ):
                    raise WorkflowError("The plan changed an existing fork.")
            else:
                tokens += fork.max_tokens
                branches += 1
            available.add(fork.name)
        if tokens > run.limits.tokens or branches > run.limits.branches:
            raise WorkflowError("Plan exceeds the session budget.")
        base = run.prepare(self.context, images) if self.context is not None else run.status()["base"]
        answers = []
        for fork in self.forks:
            if fork.source not in complete or any(
                n not in complete for n in names(normalize(fork.evidence))
            ):
                answers.append({"name": fork.name, "source": fork.source, "status": "blocked"})
                continue
            answer = run.fork(**fork.model_dump())
            answers.append(answer)
            if answer["status"] == "complete":
                complete.add(fork.name)
        return {
            "status": "complete" if complete == available else "incomplete",
            "base": base,
            "forks": answers,
            "reserved_tokens": run.reserved(),
            "model_contract_id": run.profile["model_contract_id"],
            "execution_profile_id": run.profile["execution_profile_id"],
        }
