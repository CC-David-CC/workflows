"""One on-demand Qcodex tool for an ordinary Codex session."""

import asyncio

from mcp.server.fastmcp import FastMCP

from . import draft
from .objective import instruction, pursue
from .runtime import Limits, WorkflowError, check_text, new_state, open_run, request_count

BASE = "Independent project checks. Use only the task, its inherited context and permitted evidence."
OUTPUT = 1024


def receipt(events):
    fields = ("cc", "accepted", "evaluated", "reused_tokens", "requests")
    usage = {key: sum(e["usage"][key] for e in events if "usage" in e) for key in fields}
    total = usage["evaluated"] + usage["reused_tokens"]
    return dict(
        usage,
        input_tokens=total,
        reuse_percent=round(100 * usage["reused_tokens"] / total, 2) if total else 0,
    )


async def prepare(run):
    base = run.status("base")
    if base["status"] == "unprepared":
        await asyncio.to_thread(run.worker)
        run._admit_base(BASE)
    if base["status"] in {"pending", "unprepared"}:
        async with asyncio.timeout(600):
            await run._drive_async("base")
        base = run.status("base")
    return base


async def execute(run, name, task, source, steps, tools, edit):
    workspace, patch = None, None
    if edit:
        node = "edit-" + name
        run._admit_fork(node, edit["prompt"], source, OUTPUT * request_count(True, None))
        try:
            async with asyncio.timeout(600):
                await run._drive_async(node)
        except (TimeoutError, WorkflowError, OSError, ValueError, KeyError, TypeError):
            return dict(status="incomplete", stop="unsettled", pending=node)
        change = run.status(node)
        if change["status"] != "complete":
            return dict(status="incomplete", stop=change["error"])
        try:
            workspace, patch = draft.stage(run, name, edit, change["text"])
        except ValueError:
            return dict(status="incomplete", stop="invalid_patch")
        source, task = node, draft.CHECK
        steps -= 1
    answer = await pursue(
        run, name, task, steps, source=source, tools=tools, max_tokens=OUTPUT, workspace=workspace
    )
    result = {k: answer[k] for k in ("status", "stop", "reports")}
    if answer["pending"]:
        result["pending"] = answer["pending"]
    if patch:
        result["diff"] = patch
        result["applied_to_project"] = False
        checked = any(
            event.get("type") == "commandExecution" and event.get("status") == "completed"
            for report in answer["reports"]
            for event in run.describe(report["branch"])["usage"]["tool_events"]
        )
        if result["stop"] == "done" and not checked:
            result.update(status="incomplete", stop="missing_check")
    return result


class Session:
    def __init__(self, tools):
        self.tools = tools
        per_turn = request_count(tools, None) * OUTPUT
        defaults = Limits()
        # Each invocation has its own output allowance. Independent tasks can share a
        # neutral prefix without inheriting one another's questions or tool results.
        self.steps = min(defaults.branches, defaults.tokens // per_turn)
        self.limits = Limits(tokens=defaults.chunk + defaults.branches * per_turn)
        self.current = None
        self.references = {}
        self.unsettled = {}
        self.serial = 0

    def source_for(self, after):
        state, source = self.references[after] if after else (self.current, "base")
        if state is None:
            self.current = state = new_state()
        else:
            with open_run(state, offline=True) as prior:
                if len(prior.jobs) + self.steps > prior.limits.branches:
                    state = new_state()
                    with open_run(state, self.limits) as run:
                        run.inherit(prior, source)
                    source = "base"
                    if after:
                        self.references[after] = state, source
                    else:
                        self.current = state
        return state, source

    async def ask(self, task, after, files):
        check_text(task)
        instruction(task, self.steps, self.steps)
        if after is not None and after not in self.references:
            raise WorkflowError("Use a ref returned by this session or omit after for a fresh check.")
        if files is not None and not self.tools:
            raise WorkflowError("The host has disabled project access.")
        key = task, after, tuple(files) if files is not None else None
        if key in self.unsettled:
            state, source, name, edit = self.unsettled[key]
        else:
            edit = draft.capture(task, files) if files is not None else None
            state, source = self.source_for(after)
            self.serial += 1
            name = f"q{self.serial}"
        try:
            with open_run(state, self.limits) as run:
                self.unsettled[key] = state, source, name, edit
                base = await prepare(run)
                if base["status"] != "ready":
                    result = dict(status="incomplete", stop=base["error"])
                    if state == self.current:
                        self.current = None
                else:
                    result = await execute(run, name, task, source, self.steps, self.tools, edit)
                if not result.get("pending"):
                    self.unsettled.pop(key)
                    if result.get("reports"):
                        ref = f"{state.name}/{name}"
                        self.references[ref] = state, result["reports"][-1]["branch"]
                        result["ref"] = ref
                forks = run.status()["forks"]
                turns = [
                    f
                    for f in forks
                    if f["name"] == "edit-" + name or f["name"].startswith(f"goal-{name}-")
                ]
                return dict(
                    result,
                    graph=state.name,
                    model=run.profile["model"],
                    verified=False,
                    usage=receipt(turns),
                    graph_usage=receipt([base, *forks]),
                )
        except WorkflowError as exc:
            raise WorkflowError(f"Graph {state.name}. {exc}") from None
        except Exception as exc:
            raise WorkflowError(
                f"{type(exc).__name__} in graph {state.name}. Check status before retrying."
            ) from None


def assistant(*, allow_tools=False):
    access = (
        "By default Qcodex can inspect the current project read-only. To implement a change, "
        "include files, a list of relative paths to small UTF-8 files to edit or create. "
        "Qcodex writes and checks a private copy of only these files. Review the returned diff, "
        "apply accepted edits yourself and verify them in the actual project."
        if allow_tools
        else "Qcodex receives only the supplied text. Do not specify files."
    )
    app = FastMCP(
        "workflows",
        log_level="ERROR",
        instructions=(
            "Use qcodex when a local investigation, implementation or second opinion will help. "
            "Give it a concrete task directly. You own verification, project edits and the final answer."
        ),
    )
    session = Session(allow_tools)
    lock = asyncio.Lock()

    @app.tool(
        description=(
            "Delegate a focused task to the local Qcodex model. Supply the task with relevant "
            "context. " + access + " Task and observations go to the configured PCC service and "
            "incur CC. Exclude secrets. Omit after for an independent task, or pass a previous "
            "ref from this session to continue or branch. Verify evidence independently. Repeat "
            "identical inputs to reconcile a pending result. Settled calls incur new charges if repeated."
        )
    )
    async def qcodex(task: str, after: str | None = None, files: list[str] | None = None) -> dict:
        async with lock:
            return await session.ask(task, after, files)

    return app
