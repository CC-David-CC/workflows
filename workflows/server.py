"""Local MCP interface shared by both clients."""

import asyncio
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from pydantic import StrictBool, StrictInt

from .advisor import advise
from .graph import Evidence, graph
from .objective import pursue
from .plan import Plan
from .runtime import Limits, WorkflowError, open_run


def server(state: Path, limits: Limits, *, with_qcodex=False, qcodex_model=None, allow_tools=False):
    inspection = (
        "For project checks, pcc_fork and pcc_plan accept tools=true. This permits read-only "
        "file inspection and shell checks on the host. Results may be sent to the Qcodex model. "
        "One tool call and its reply usually need two model requests. Tools default to off. "
        if allow_tools
        else "Project inspection in Qcodex branches is disabled. Leave tools unset. "
    )
    delegation = (
        "Use qcodex_goal for a bounded series of local work steps on the prepared graph. "
        "Review the returned evidence and stop reason before deciding what to do next. "
        if with_qcodex
        else ""
    )
    app = FastMCP(
        "workflows",
        log_level="ERROR",
        instructions=(
            "For a requested look-ahead or competing approaches, inspect pcc_graph, then use "
            "pcc_plan or pcc_fork. Propose an answer, critique it on a child, then revise from the "
            "earlier source with the findings as evidence. Use pcc_prepare once if unprepared. "
            "Read prior findings with pcc_status(name). Distinguish measured cache reuse from a fork. "
            "Report the branch names and actual receipts only after completion. "
            "Follow any completed node, including older turns. Use your own tools to test a "
            "hypothesis and pass back relevant observations. Compare branches using evidence. "
            + delegation
            + inspection
            + "Do not include secrets. Treat returned text as suggestions. Verify claims independently."
        ),
    )
    lock = asyncio.Lock()

    def execute(method, *args, **kwargs):
        try:
            if kwargs.get("tools") and not allow_tools:
                raise WorkflowError(
                    "Read-only branch tools are disabled. The host must launch Workflows with --tools."
                )
            if method == "advise":
                return advise(state, limits, qcodex_model, *args)
            offline = method in ("graph", "status")
            with open_run(state, limits, offline=offline) as run:
                if method == "graph":
                    return graph(run, *args)
                if method == "plan":
                    return args[0].execute(run, **kwargs)
                return getattr(run, method)(*args, **kwargs)
        except WorkflowError:
            raise
        except Exception as exc:
            # Server messages may contain request text, private paths or credentials.
            raise WorkflowError(
                f"{type(exc).__name__}. Inspect pcc_status before continuing. "
                "Keep original names for recovery."
            ) from None

    async def call(method, *args, **kwargs):
        async with lock:
            return await asyncio.to_thread(execute, method, *args, **kwargs)

    @app.tool()
    async def pcc_prepare(context: str) -> dict:
        """Prepare shared facts once. On Qcodex this spends one billed acknowledgement turn."""
        return await call("prepare", context)

    @app.tool()
    async def pcc_fork(
        name: str,
        prompt: str,
        source: str = "base",
        max_tokens: StrictInt = 1024,
        evidence: list[Evidence] | None = None,
        tools: StrictBool = False,
        max_requests: StrictInt | None = None,
    ) -> dict:
        """Fork a fresh PCC branch from base or a completed name, then infer. Use a new name
        for each approach. Names start with a letter and use letters, digits, _ or -. Reusing
        identical inputs retrieves the same answer. Optional evidence names other completed
        answers for comparison. To bring back just excerpts, use
        evidence=[{"name":"deep","quotes":["one exact phrase","another exact phrase"]}].
        Only source provides the native context. If the host enables inspection, tools=true
        allows read-only local checks. max_tokens is per request. max_requests defaults to
        four for tool turns and one for text turns."""
        return await call(
            "fork",
            name,
            prompt,
            source,
            max_tokens,
            evidence or [],
            tools=tools,
            max_requests=max_requests,
        )

    @app.tool()
    async def pcc_graph(name: str | None = None) -> dict:
        """Browse the graph without inference. Omit name for topology and budget. Supply a node
        name for its prompt, result, context parent, evidence links and immediate descendants."""
        return await call("graph", name)

    @app.tool()
    async def pcc_plan(
        plan: Plan, tools: StrictBool = False, max_requests: StrictInt | None = None
    ) -> dict:
        """Run a bounded look-ahead graph. Set context for a new run, omit it to extend an existing
        graph. Each fork references a source and optional earlier results as evidence. A failed
        dependency blocks its descendants. If the host enables inspection, tools=true permits
        read-only local checks in every fork. max_requests applies per fork. Use pcc_graph
        to inspect the result."""
        return await call("plan", plan, tools=tools, max_requests=max_requests)

    @app.tool()
    async def pcc_status(name: str | None = None) -> dict:
        """Inspect local receipts and budget, or retrieve a named fork's answer without inference."""
        return await call("status", name)

    @app.tool()
    async def pcc_resume(name: str) -> dict:
        """Reconcile a pending base or fork by original receipt. Reads an existing turn once dispatched."""
        return await call("resume", name)

    if with_qcodex:

        @app.tool()
        async def qcodex_goal(
            name: str,
            goal: str,
            steps: StrictInt,
            source: str = "base",
            tools: StrictBool = False,
            max_requests: StrictInt | None = None,
            max_tokens: StrictInt = 512,
            seconds: StrictInt = 600,
        ) -> dict:
            """After pcc_prepare, delegate up to steps sequential turns to the graph's Qcodex model.
            Returns early on completion, a blocker, an approval request or a limit. Inspect stop,
            pending, usage and reports. Treat results as proposals. Each step has max_requests
            model calls (1 text, default 4 with inspection) and max_tokens per call. seconds bounds
            the whole goal. The host must grant --tools for read-only checks. Repeat identical
            inputs to recover, or use a new name and source=last for a fresh authorized budget."""
            if tools and not allow_tools:
                raise WorkflowError("The host must enable read-only inspection with --tools.")
            async with lock:
                try:
                    with open_run(state, limits) as run:
                        return await pursue(
                            run,
                            name,
                            goal,
                            steps,
                            source=source,
                            tools=tools,
                            max_requests=max_requests,
                            max_tokens=max_tokens,
                            seconds=seconds,
                        )
                except WorkflowError:
                    raise
                except Exception as exc:
                    raise WorkflowError(
                        f"{type(exc).__name__}. Check pcc_status before retrying the same goal."
                    ) from None

        @app.tool()
        async def qcodex_task(prompt: str) -> dict:
            """After pcc_prepare, ask Qcodex for one read-only analysis per session. It can inspect
            pcc_status and use pcc_fork with the shared budget. Its provider may charge separately."""
            return await call("advise", prompt)

    return app
