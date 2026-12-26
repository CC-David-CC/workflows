"""Session-local Qcodex fleet actions backed by the same graph as the MCP tools."""

import hashlib
import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

from .ahead import ahead
from .graph import graph, selected
from .runtime import Limits, WorkflowError, WriterBusy, check_name, check_text, open_run, request_count


def clean(text):
    return "".join(c for c in text if c in "\n\t" or not unicodedata.category(c).startswith("C"))


def arguments(text):
    """Parse leading options only. Preserve apostrophes and whitespace in the question."""
    source, name, whole, quotes = "base", None, [], []
    flags, limits = set(), {}
    while text:
        field, *tail = text.split(maxsplit=1)
        if field in ("--tools", "--ahead"):
            flags.add(field)
            text = tail[0] if tail else ""
            continue
        if field == "--":
            text = tail[0] if tail else ""
            break
        if not field.startswith("--"):
            break
        if not tail or field not in (
            "--from",
            "--as",
            "--evidence",
            "--quote",
            "--max-requests",
            "--max-tokens",
        ):
            raise WorkflowError(
                "Use --tools, --ahead, --max-requests N, --max-tokens N, --from NAME, "
                '--as NAME, --evidence NAME or --quote NAME "text".'
            )
        value, *rest = tail[0].split(maxsplit=1)
        text = rest[0] if rest else ""
        if field in ("--max-requests", "--max-tokens"):
            if not value.isdecimal() or len(value) > 7 or int(value) < 1:
                raise WorkflowError(f"Use a positive integer for {field}.")
            limits[field[2:].replace("-", "_")] = int(value)
            continue
        check_name(value)
        if field == "--from":
            source = value
        elif field == "--as":
            name = value
        elif field == "--evidence":
            whole.append(value)
        else:
            try:
                quote, end = json.JSONDecoder().raw_decode(text)
            except ValueError:
                raise WorkflowError(
                    'Use --quote NAME "exact text" followed by your question.'
                ) from None
            check_text(quote)
            quotes.append((value, quote))
            text = text[end:].lstrip()
    check_text(text)
    tools = "--tools" in flags
    request_count(tools, limits.get("max_requests"))
    if limits.get("max_tokens", 1) > 16384:
        raise WorkflowError("Use at most 16384 output tokens per request.")
    evidence = selected(whole, quotes)
    if not name:
        key = [source, text, evidence] + (["tools"] if tools else [])
        if limits:
            key.append(limits)
        fingerprint = json.dumps(key, sort_keys=bool(limits)).encode()
        name = "aside-" + hashlib.sha256(fingerprint).hexdigest()[:12]
    return dict(
        name=name,
        source=source,
        prompt=text,
        evidence=evidence,
        tools=tools,
        ahead="--ahead" in flags,
        **limits,
    )


def option(label, detail="", **action):
    return dict(label=label, detail=clean(detail), action=action)


def browse(run, action):
    view = graph(run)
    nodes = {n["name"]: n for n in view["nodes"]}
    options = []
    limits = view["limits"]
    forks = sum(1 for e in view["edges"] if e["kind"] == "fork")
    title = f"PCC · {run.state.name} · {forks}/{limits['branches']} forks"
    subtitle = f"{view['reserved_tokens']:,}/{limits['tokens']:,} output tokens reserved · {view['settled_usage']['cc']:,} CC"
    if nodes["base"]["status"] == "unprepared" and len(nodes) == 1:
        return {
            "body": "Use /tree pcc anchor for this chat, /btw --on pcc --base CONTEXT for separate facts, or ask the agent to call pcc_prepare."
        }
    name = action.get("node")
    bring = action.get("bring")
    if bring:
        if nodes.get(bring, {}).get("status") not in ("complete", "evidence"):
            raise WorkflowError("Only a complete answer can be carried to a different checkpoint.")
        title = f"Bring {bring} to another checkpoint"
        subtitle = "Select a context parent. Edit the draft and add a question before submitting."
        for key, node in nodes.items():
            if key != bring and node["status"] in ("ready", "complete"):
                options.append(
                    option(
                        key,
                        f"Include the answer from {bring}",
                        draft=f"/btw --on pcc --from {key} --evidence {bring} ",
                    )
                )
                options.append(
                    option(
                        f"{key} · quote",
                        "Add one or more exact passages",
                        draft=f'/btw --on pcc --from {key} --quote {bring} "',
                    )
                )
    elif name:
        if name not in nodes:
            raise WorkflowError("Unknown node.")
        current = graph(run, name)
        node = next(n for n in current["nodes"] if n["name"] == name)
        if node["status"] in ("ready", "complete"):
            options.append(
                option(
                    "Fork from here",
                    "Draft a question with the same PCC prefix",
                    draft=f"/btw --on pcc --from {name} ",
                )
            )
        if node["status"] in ("complete", "evidence"):
            options.append(
                option(
                    "Bring answer elsewhere",
                    "Choose another context and reuse all or part",
                    op="pcc-view",
                    bring=name,
                )
            )
        for edge in current["edges"]:
            other = edge["from"] if edge["to"] == name else edge["to"]
            direction = "from" if edge["to"] == name else "to"
            options.append(option(f"{edge['kind']} {direction} {other}", op="pcc-view", node=other))
        options.append(option("All checkpoints", op="pcc-view"))
        body = "\n".join(
            [
                f"{name} · {node['status']}",
                node.get("context", node.get("prompt", "")),
                receipt(node),
                node.get("text", ""),
            ]
        )
        return dict(title=name, subtitle=subtitle, options=options, body=clean(body))
    else:
        incoming = {e["to"]: e["from"] for e in view["edges"] if e["kind"] == "fork"}
        for key, node in nodes.items():
            parent = incoming.get(key)
            refs = [e["from"] for e in view["edges"] if e["to"] == key and e["kind"] == "evidence"]
            label = f"{parent} → {key}" if parent else key
            detail = node["status"] + (" · evidence from " + ", ".join(refs) if refs else "")
            options.append(option(label, detail, op="pcc-view", node=key))
    return dict(title=title, subtitle=subtitle, options=options)


def receipt(row):
    usage = row.get("usage")
    if not usage:
        return ""
    if row.get("error") == "worker_unavailable":
        return f"{usage['cc']:,} CC · Worker unavailable (HTTP 503). Check /workers before retrying."
    return (
        f"{usage['cc']:,} CC · {usage['reused_tokens']:,}/{usage['input_tokens']:,} input tokens reused "
        f"({usage['reuse_percent']}%) · {usage['accepted']:,} generated"
        + (f" · {usage['requests']} requests" if usage["requests"] > 1 else "")
        + (" · older turn without tool manifest" if usage.get("prefix") == "legacy" else "")
    )


def current_turn(op, original, thread, model):
    if not (original and thread and model):
        raise WorkflowError("Complete a local Qcodex turn first.")
    try:
        response = subprocess.run(
            [original, "--workflow-turn"],
            input=json.dumps(dict(action=op, thread=thread, model=model)),
            text=True,
            capture_output=True,
            check=True,
            timeout=90,
        )
        item = json.loads(response.stdout)
        if (
            item["thread"] != thread
            or not item["turn"]
            or item["event"] != ("anchor" if op == "anchor" else "answer")
        ):
            raise ValueError
        if op == "export" and not isinstance(item["text"], str):
            raise ValueError
        return item
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise WorkflowError("Wait for a completed answer in the current local Qcodex thread.") from exc


def save_answer(state, limits, args, original, thread, model):
    if len(args) != 3 or not (thread and model and original):
        raise WorkflowError(
            'In a local chat, use /tree pcc save NAME or /tree pcc save NAME "exact quote".'
        )
    name, *tail = args[2].split(maxsplit=1)
    check_name(name)
    try:
        quote = json.loads(tail[0]) if tail else None
    except ValueError:
        raise WorkflowError("Enclose the exact quote in double quotes.") from None
    if tail:
        check_text(quote)
    item = current_turn("export", original, thread, model)
    text, turn = item["text"], item["turn"]
    if quote and quote not in text:
        raise WorkflowError("The quote does not match the latest completed answer.")
    with open_run(state, limits) as run:
        run.save_finding(name, thread, turn, quote or text)
    return {"body": f"Saved {name} as evidence. View with /tree pcc {name} or use --evidence {name}."}


def route(state, limits, action, *, original=None, thread=None, model=None):
    op = action.get("op")
    args = action.get("args", "").split(maxsplit=2)
    if op == "tree" and args == ["pcc", "anchor"]:
        item = current_turn("anchor", original, thread, model)
        with open_run(state, limits) as run:
            run.anchor(thread, item["turn"], model)
        return {
            "body": "Pinned the latest completed turn as base. New graph forks can read its history."
        }
    if op == "tree" and args[:2] == ["pcc", "save"]:
        return save_answer(state, limits, args, original, thread, model)
    if op == "btw" and args[:2] == ["--on", "pcc"]:
        if len(args) != 3:
            raise WorkflowError("Use /btw --on pcc QUESTION.")
        question = args[2]
        with open_run(state, limits) as run:
            if question.startswith("--base "):
                base = run.prepare(question[7:].strip())
                return {
                    "body": f"PCC base {base['status']}. Use /tree pcc to explore it.\n" + receipt(base)
                }
            request = arguments(question)
            if request.pop("ahead"):
                plan = ahead(run, **request)
                rows = plan["forks"]
            else:
                if run.status()["base"]["status"] == "unprepared":
                    if request["source"] != "base":
                        raise WorkflowError("Prepare a base before referencing another branch.")
                    from .graph import with_evidence

                    with_evidence(run, request["prompt"], "base", request["evidence"])
                    base = run.prepare(
                        "Answer the explicit side questions. State any missing assumptions."
                    )
                    if base["status"] == "failed":
                        return {"body": "PCC base failed. " + receipt(base)}
                rows = [run.fork(**request)]
            lines = [
                f"{r['source']} → {r['name']} · {r['status']} {r.get('error', '')} {receipt(r)}"
                for r in rows
            ]
            if any(r.get("error") == "request_limit" for r in rows):
                lines.append(
                    "The model needed another request. Use a new name and raise --max-requests with --tools."
                )
            if "usage" in run.status("base"):
                base = run.status("base")
                lines.insert(0, f"Shared base · {base['status']} " + receipt(base))
            lines.append(rows[-1].get("text", "Inspect /tree pcc for the last completed turn."))
            if state.parent.name == "graphs":
                lines.append(f"Reopen with qcodex --graph {state.name}")
            return {"body": clean("\n".join(lines))}
    if op == "pcc-view" or (op in ("tree", "jobs") and args[:1] == ["pcc"]):
        with open_run(state, limits, offline=True) as run:
            if op != "pcc-view" and len(args) > 1:
                action = {"node": args[1]}
            return browse(run, action)
    return None


def main():
    original, folder, branches, tokens, chunk, *args = sys.argv[1:]
    if args != ["fleet-ui"]:
        os.execv(original, [original, *args])
    raw = sys.stdin.buffer.read()
    try:
        payload = json.loads(raw)
        view = route(
            Path(folder),
            Limits(int(branches), int(tokens), int(chunk)),
            payload["action"],
            original=original,
            thread=payload.get("thread"),
            model=payload.get("model"),
        )
    except WriterBusy:
        view = {"error": "This PCC run is busy. Wait for its current operation, then check /tree pcc."}
    except WorkflowError as exc:
        view = {"error": str(exc)}
    except Exception as exc:
        view = {"error": f"PCC {type(exc).__name__}. Check /jobs pcc before retrying."}
    if view is None:
        return subprocess.run([original, *args], input=raw).returncode
    print(json.dumps(view))
    return 0


if __name__ == "__main__":
    sys.exit(main())
