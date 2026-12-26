"""Run a graph, expose tools over stdio, or launch Qcodex (the default) or Codex."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from pydantic import ValidationError

from .graph import graph, selected
from .images import gallery, originals
from .launch import launch
from .plan import Plan
from .runtime import Limits, WorkflowError, new_state, open_run

EXISTING = {"branches", "goal", "goal-trace", "status", "resume", "graph", "fork"}


def parser():
    root = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)
    from .branch_cli import flags

    flags(commands)
    for name, help_text in (
        ("connect", "Register the Qcodex tool once for ordinary Codex sessions"),
        ("assist", "Serve the single Qcodex task tool over MCP stdio"),
    ):
        cmd = commands.add_parser(name, help=help_text, allow_abbrev=False)
        cmd.add_argument(
            "--tools",
            action="store_true",
            help="Allow project inspection, private file edits and read-only checks",
        )
    for name, help_text in {
        "codex": "Launch Codex with PCC forks, bounded Qcodex goals and a Qcodex advisor",
        "qcodex": "Launch Qcodex with native PCC tools",
        "goal-trace": "Export numbered goal steps with no prompts or responses",
        "goal": "Run a bounded Qcodex goal and hand back the evidence",
        "run": "Execute a JSON plan using Qcodex forks",
        "prepare": "Create one shared PCC context with optional images",
        "fork": "Continue a node or bring selected evidence back to an earlier point",
        "ahead": "Run a proposal, a critique, then a revision from the earlier context",
        "gallery": "Review images in groups within the image budget",
        "graph": "Browse saved context and evidence links offline",
        "serve": "Serve tools over MCP stdio",
        "status": "Inspect local receipts, optionally by fork name",
        "resume": "Recover a named pending operation",
        "probe": "Run one S³ development exercise on PCC",
        "check-models": "Check the active Qcodex catalog against the PCC image policy",
        "doctor": "Check the configured PCC service without inference",
    }.items():
        cmd = commands.add_parser(name, help=help_text, allow_abbrev=False)
        if name == "check-models":
            cmd.add_argument(
                "--catalog", type=Path, help="Read a qcodex models --json or /v1/models file"
            )
            cmd.add_argument(
                "--worker-report",
                action="append",
                nargs=2,
                metavar=("MODEL_ID", "FILE"),
                help="Compare an independent worker health or PCC capabilities report (repeatable)",
            )
            continue
        if name == "doctor":
            continue
        cmd.add_argument(
            "--state",
            type=Path,
            help="Private state directory. Defaults to a new local run.",
        )
        cmd.add_argument("--graph", help="Reuse a named private graph in this or a later chat")
        if name not in EXISTING:
            cmd.add_argument("--branches", type=int, help="Maximum number of forks, default 12")
            cmd.add_argument(
                "--tokens", type=int, help="Aggregate reserved PCC output tokens, default 16384"
            )
            cmd.add_argument(
                "--chunk", type=int, help="Output allowance for the base acknowledgement, default 512"
            )
        if name in ("fork", "ahead", "goal", "codex", "qcodex", "serve"):
            cmd.add_argument(
                "--tools",
                action="store_true",
                help=(
                    "Enable local inspection and shell checks under the read-only sandbox"
                    if name in ("fork", "ahead", "goal")
                    else "Let MCP forks request read-only shell and file access from this directory"
                ),
            )
        if name in ("fork", "ahead", "goal"):
            cmd.add_argument(
                "--max-requests",
                type=int,
                help="Number of model calls per tool-enabled turn, default 4",
            )
        if name in ("codex", "serve"):
            if name == "codex":
                cmd.add_argument(
                    "--single-agent",
                    action="store_true",
                    help="Disable Codex subagents, qcodex_goal and qcodex_task for this launch",
                )
                cmd.add_argument(
                    "--no-qcodex",
                    action="store_false",
                    dest="with_qcodex",
                    help="Omit Qcodex advisor and bounded goal tools",
                )
            else:
                cmd.add_argument(
                    "--with-qcodex",
                    action="store_true",
                    help="Offer advisor and bounded Qcodex goal tools",
                )
            cmd.add_argument("--qcodex-model", help="Qcodex model for the advisor")
        if name in ("prepare", "run", "codex", "qcodex", "fork"):
            cmd.add_argument(
                "--image",
                type=Path,
                action="append",
                default=[],
                help="Explicit local PNG or JPEG in the shared context. Repeat within the image budget.",
            )
            if name not in ("run", "fork"):
                cmd.add_argument("--context", required=name == "prepare", help="Shared context for PCC")
        if name in ("codex", "qcodex"):
            cmd.add_argument(
                "--allow-pcc",
                action="store_true",
                help="Preapprove the six PCC graph tools only. Goal and advisor calls remain separate.",
            )
            cmd.add_argument("args", nargs=argparse.REMAINDER, help="Pass client arguments after --")
        elif name == "run":
            cmd.add_argument("plan", type=Path)
        elif name == "goal-trace":
            cmd.add_argument("--name", required=True)
        elif name == "goal":
            cmd.add_argument("goal")
            cmd.add_argument("--name", required=True)
            cmd.add_argument("--steps", type=int, required=True)
            cmd.add_argument("--seconds", type=int, default=600)
            cmd.add_argument("--source", default="base")
            cmd.add_argument("--max-tokens", type=int, default=512)
        elif name == "ahead":
            cmd.add_argument("name")
            cmd.add_argument("prompt")
            cmd.add_argument("--from", dest="source", default="base")
            cmd.add_argument(
                "--max-tokens", type=int, help="Output per request, default 3,072 or 1,024 with --tools"
            )
        elif name == "gallery":
            cmd.add_argument("paths", nargs="+", type=Path)
            cmd.add_argument("--context", help="Shared context for a new gallery")
            cmd.add_argument("--question", required=True, help="Question for each group")
            cmd.add_argument("--from", dest="source", default="base")
            cmd.add_argument("--prefix", default="images")
            cmd.add_argument("--batch-size", type=int, help="Optional maximum group size")
            cmd.add_argument("--max-tokens", type=int, default=512)
            cmd.add_argument(
                "--chain", action="store_true", help="Keep previous images in the next group's context"
            )
        elif name == "probe":
            cmd.add_argument("skill")
            cmd.add_argument("--index", type=int, default=0)
            cmd.add_argument("--seed", type=int, default=0)
            cmd.add_argument("--max-tokens", type=int, default=1024)
        elif name in ("status", "graph"):
            cmd.add_argument("name", nargs="?")
            if name == "graph":
                cmd.add_argument("--html", type=Path, help="Write a private, interactive offline graph")
        elif name in ("resume", "fork"):
            cmd.add_argument("name")
            if name == "fork":
                cmd.add_argument("prompt")
                cmd.add_argument("--from", dest="source", default="base")
                cmd.add_argument("--evidence", action="append", default=[], metavar="NAME")
                cmd.add_argument(
                    "--quote", action="append", nargs=2, default=[], metavar=("NAME", "EXCERPT")
                )
                cmd.add_argument("--max-tokens", type=int, default=1024)
    return root


def run(args):
    cmd = args.command
    if cmd == "connect":
        from .launch import connect

        return connect(allow_tools=args.tools)
    if cmd == "assist":
        from .assist import assistant

        return assistant(allow_tools=args.tools).run(transport="stdio")
    if cmd == "check-models":
        from .vision import check_models

        return check_models(args.catalog, args.worker_report or ())
    if cmd == "doctor":
        from .live import info

        return info()
    if args.graph is not None:
        from .runtime import check_name

        check_name(args.graph)
        if args.state:
            raise WorkflowError("Choose a named graph or a state directory.")
        root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        args.state = root / "workflows" / "graphs" / args.graph
    if cmd in EXISTING and not args.state:
        raise WorkflowError("Select the existing run with --graph or --state.")
    state = args.state.expanduser().absolute() if args.state else new_state()
    exists = (state / "graph.sqlite3").is_file()
    if cmd in EXISTING and not exists:
        raise WorkflowError("No graph in the specified state directory.")
    if cmd == "goal-trace":
        from .objective import trajectory

        with open_run(state, offline=True) as session:
            return trajectory(session, args.name)
    if cmd == "branches":
        from .branch_cli import branch_main

        return branch_main(state, args)
    if cmd in ("graph", "status"):
        with open_run(state, offline=True) as session:
            if cmd == "status":
                return session.status(args.name)
            data = graph(session, args.name, details=bool(args.html))
            if args.html:
                from .viewer import export

                return export(data, args.html)
            return data
    limits = Limits()
    if exists:
        with open_run(state, offline=True) as session:
            limits = session.limits
    limits = Limits(
        **{
            k: getattr(args, k, None) if getattr(args, k, None) is not None else getattr(limits, k)
            for k in ("branches", "tokens", "chunk")
        }
    )
    options = dict(
        with_qcodex=getattr(args, "with_qcodex", False),
        qcodex_model=getattr(args, "qcodex_model", None),
        allow_tools=getattr(args, "tools", False),
    )
    if cmd == "codex" and args.single_agent:
        options["with_qcodex"] = False
    if options["qcodex_model"] and not options["with_qcodex"]:
        raise WorkflowError("The selected mode does not include the Qcodex advisor.")
    print(f"Workflows state {state}", file=sys.stderr, flush=True)
    if cmd == "serve":
        from .server import server

        return server(state, limits, **options).run(transport="stdio")
    if cmd in ("codex", "qcodex"):
        tail = args.args[1:] if args.args[:1] == ["--"] else args.args
        if cmd == "codex" and args.single_agent:
            tail = ["-c", "features.multi_agent=false", "-c", "features.multi_agent_v2=false", *tail]
        if cmd == "qcodex":
            for i, arg in enumerate(tail):
                if arg in ("-m", "--model") and i + 1 < len(tail):
                    os.environ["QCODEX_WORKFLOW_MODEL"] = tail[i + 1]
                    break
                if arg.startswith("--model="):
                    os.environ["QCODEX_WORKFLOW_MODEL"] = arg.split("=", 1)[1]
                    break
        if args.context is not None or args.image:
            with open_run(state, limits) as session:
                session.prepare(
                    args.context or "Review the attached reference images.",
                    originals(args.image, session),
                )
        return launch(cmd, tail, state, limits, allow_pcc=args.allow_pcc, **options)
    with open_run(state, limits) as session:
        if cmd == "run":
            return Plan.model_validate_json(args.plan.read_bytes()).execute(
                session, originals(args.image, session)
            )
        if cmd == "prepare":
            return session.prepare(args.context, originals(args.image, session))
        if cmd == "fork":
            return session.fork(
                args.name,
                args.prompt,
                args.source,
                args.max_tokens,
                selected(args.evidence, args.quote),
                images=originals(args.image, session),
                tools=args.tools,
                max_requests=args.max_requests,
            )
        if cmd == "goal":
            from .objective import pursue

            return asyncio.run(
                pursue(
                    session,
                    args.name,
                    args.goal,
                    args.steps,
                    source=args.source,
                    tools=args.tools,
                    max_requests=args.max_requests,
                    max_tokens=args.max_tokens,
                    seconds=args.seconds,
                )
            )
        if cmd == "ahead":
            from .ahead import ahead

            return ahead(
                session,
                args.name,
                args.prompt,
                args.source,
                max_tokens=args.max_tokens,
                tools=args.tools,
                max_requests=args.max_requests,
            )
        if cmd == "gallery":
            return gallery(
                session,
                args.paths,
                args.question,
                context=args.context,
                source=args.source,
                prefix=args.prefix,
                batch_size=args.batch_size,
                max_tokens=args.max_tokens,
                chain=args.chain,
            )
        if cmd == "probe":
            from .probe import probe

            return probe(session, args.skill, args.index, args.seed, args.max_tokens)
        if cmd == "resume":
            return session.resume(args.name)


def main():
    argv = sys.argv[1:]
    if not argv or argv[0] == "--":
        argv.insert(0, "qcodex")
    args = parser().parse_args(argv)
    try:
        result = run(args)
        if result is not None:
            print(json.dumps(result, ensure_ascii=True, indent=2))
            if result.get("status") in {
                "fail",
                "failed",
                "unavailable",
                "incomplete",
                "budget_exhausted",
            }:
                return 1
        return 0
    except (WorkflowError, FileNotFoundError, FileExistsError) as exc:
        print(f"workflows error — {exc}", file=sys.stderr)
    except ValidationError as exc:
        print(exc.json(include_input=False, include_context=False), file=sys.stderr)
    except Exception as exc:
        print(
            f"workflows error — {type(exc).__name__}. Check the Qcodex connection "
            "and inspect the original run before retrying.",
            file=sys.stderr,
        )
    return 2


if __name__ == "__main__":
    sys.exit(main())
