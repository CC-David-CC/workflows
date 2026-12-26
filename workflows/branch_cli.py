"""Host-only CLI. Nothing in a model reply grants execution or promotion."""

import asyncio
from pathlib import Path

from pydantic import TypeAdapter

from .branches import Branches, Capacity, Job
from .overlay import require
from .runtime import open_run


def flags(commands):
    cmd = commands.add_parser(
        "branches", help="Schedule isolated turns on an existing base", allow_abbrev=False
    )
    cmd.add_argument(
        "action",
        choices=["queue", "execute", "status", "cancel", "reconcile", "answer", "review", "trace"],
    )
    cmd.add_argument("--graph")
    cmd.add_argument("--state", type=Path)
    cmd.add_argument("--plan", type=Path)
    cmd.add_argument("--name")
    cmd.add_argument("--grant-read", type=Path)
    cmd.add_argument("--repository", type=Path)
    cmd.add_argument("--file", action="append", default=[])
    cmd.add_argument("--allow-model", action="append", default=[])
    cmd.add_argument("--portable-text", type=Path)
    cmd.add_argument("--parallel", type=int, default=4)
    cmd.add_argument("--outputs", type=int, default=16384)
    cmd.add_argument("--requests", type=int, default=64)
    cmd.add_argument("--branches", type=int, default=32)
    cmd.add_argument("--seconds", type=int, default=300)


def branch_main(state, args):
    action = args.action
    require((args.plan is not None) == (action == "queue"), "Use --plan only with queue.")
    named = ("answer", "review", "cancel", "reconcile")
    require(bool(args.name) == (action in named), "Use --name for answer, review, cancel or reconcile.")
    inspect = action in ("status", "answer", "trace", "review")
    with open_run(state, offline=inspect) as run:
        if inspect:
            tree = Branches.inspect(run)
        else:
            capacity = Capacity(**{k: getattr(args, k) for k in Capacity.model_fields})
            tree = Branches(
                run,
                capacity,
                models=args.allow_model,
                read_root=args.grant_read,
                repo=args.repository,
                files=args.file,
                portable_context=args.portable_text.read_text() if args.portable_text else None,
            )
        if action == "queue":
            tree.submit(TypeAdapter(list[Job]).validate_json(args.plan.read_bytes(), strict=True))
        if action == "execute":
            asyncio.run(tree.execute())
        if action == "trace":
            return tree.trajectory()
        if action == "reconcile":
            asyncio.run(tree.reconcile(args.name))
        if action == "cancel":
            require(tree.cancel(args.name), "No queued job to cancel.")
        if action == "answer":
            return {"answer": tree.result(args.name)["text"]}
        if action == "review":
            return tree.review(args.name)
        result = tree.summary()
        if action == "execute" and set(result["states"]) - {"complete"}:
            result["status"] = "incomplete"
        return result
