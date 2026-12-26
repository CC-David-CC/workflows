"""Private graph index. Qcodex owns the saved conversations and PCC owns model state."""

import asyncio
import fcntl
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID


class WorkflowError(ValueError):
    """An error safe to show to the caller."""


@dataclass(frozen=True)
class Limits:
    branches: int = 12
    tokens: int = 16384
    chunk: int = 512

    def __post_init__(self):
        for value, maximum in ((self.branches, 1048576), (self.tokens, 1048576), (self.chunk, 4096)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise WorkflowError(f"Expected a positive integer up to {maximum}.")


def check_text(text):
    if type(text) is not str or not text.strip() or len(text.encode()) > 65536:
        raise WorkflowError("Supply nonempty text up to 65536 UTF-8 bytes.")


def json_body(text):
    """Accept a single Markdown fence. The caller must still validate the entire JSON body."""
    match = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*)\r?\n```", text.strip(), flags=re.S | re.I)
    return match[1] if match else text


def check_name(name):
    if type(name) is not str or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,47}", name):
        raise WorkflowError("Use 1–48 letters, digits, underscores or hyphens, starting with a letter.")


class WriterBusy(WorkflowError):
    pass


def new_state():
    root = (
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "workflows" / "graphs"
    )
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return Path(tempfile.mkdtemp(prefix="run-", dir=root)).absolute()


def request_count(tools, max_requests):
    if type(tools) is not bool:
        raise WorkflowError("Choose whether to enable local inspection.")
    if max_requests is None:
        return 4 if tools else 1
    if type(max_requests) is not int or max_requests < 1 or (not tools and max_requests != 1):
        raise WorkflowError("Only tool-enabled forks may reserve multiple model requests.")
    return max_requests


def image_ids(images, policy):
    from .images import image_ids as ids

    return ids(images, policy) if images else []


@contextmanager
def open_run(state, limits=None, *, offline=False):
    state = state.expanduser().absolute()
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = state.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise WorkflowError("Use a private state directory owned by you with mode 0700.")
    path = state / "graph.sqlite3"
    if (state / "ledger/events.bwl").exists() and not path.exists():
        raise WorkflowError("This directory contains a legacy graph. Choose a fresh graph name.")
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise WorkflowError("The graph database must be a regular file.")
    if offline and path.exists():
        # Snapshot reads can inspect already committed turn IDs while a worker is busy.
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            yield Run(state, db, limits, True)
        return
    # Never wait behind a network call holding the graph. One writer serializes the
    # budget check, the durable dispatch record and receipt reconciliation.
    with os.fdopen(
        os.open(state / "graph.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b"
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise WriterBusy("This graph is busy. Check its status after the current turn.") from exc
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA synchronous=FULL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS nodes (
                    name TEXT PRIMARY KEY, request TEXT NOT NULL, thread TEXT UNIQUE,
                    turn TEXT UNIQUE, result TEXT
                );
                CREATE TABLE IF NOT EXISTS findings (name TEXT PRIMARY KEY, data TEXT NOT NULL);
            """)
            yield Run(state, db, limits, offline)


class Run:
    def __init__(self, state, db, limits, offline):
        self.state, self.db, self.offline = state, db, offline
        saved = self.get("config")
        self.limits = Limits(**saved["limits"]) if saved else limits or Limits()
        if limits and self.limits != limits:
            raise WorkflowError("The saved graph has different limits.")
        self.profile = saved["profile"] if saved else {"backend": "qcodex"}
        self._reserved = None
        self._info = None
        self.jobs = {
            row["name"]: row["name"]
            for row in db.execute("SELECT name FROM nodes WHERE name!='base' ORDER BY rowid")
        }
        self.findings = {
            r["name"]: json.loads(r["data"])
            for r in db.execute("SELECT * FROM findings ORDER BY rowid")
        }

    def get(self, key):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def remember(self, key, value):
        self.db.execute("INSERT INTO settings VALUES (?,?)", (key, json.dumps(value)))

    def _check_branch_name(self, name):
        if (
            self.get("branch_config_v1")
            and self.db.execute("SELECT 1 FROM branch_v1 WHERE id=?", (name,)).fetchone()
        ):
            raise WorkflowError("An isolated branch already uses this name.")

    def save_finding(self, name, thread, turn, text):
        self._check_branch_name(name)
        check_name(name)
        check_text(text)
        item = dict(
            name=name, thread=str(UUID(thread)), turn=str(UUID(turn)), text=text, status="evidence"
        )
        if name == "base" or name in self.jobs:
            raise WorkflowError("Use an unused name for this answer.")
        if name in self.findings:
            if self.findings[name] != item:
                raise WorkflowError("This name is already bound to another answer.")
            return
        self.db.execute("INSERT INTO findings VALUES (?,?)", (name, json.dumps(item)))
        self.findings[name] = item

    def _node(self, name):
        return self.db.execute("SELECT * FROM nodes WHERE name=?", (name,)).fetchone()

    def _insert(self, name, req):
        if self.offline:
            raise WorkflowError("Cannot generate offline.")
        self._check_branch_name(name)
        self.db.execute("INSERT INTO nodes (name,request) VALUES (?,?)", (name, json.dumps(req)))
        if self._reserved is not None:
            self._reserved += req["max_tokens"] * req.get("max_requests", 1)
        if name != "base":
            self.jobs[name] = name

    def inputs(self, name):
        return json.loads(self._node(name)["request"])

    def _record(self, name):
        row = self._node(name)
        if row is None or not row["result"]:
            raise WorkflowError("Choose a completed source or prepare a base first.")
        return json.loads(row["result"])

    def result(self, name):
        record = self._record(name)
        if record.get("failed"):
            raise WorkflowError("Use a completed answer. The selected turn failed.")
        return record

    def worker(self):
        from .live import info

        if self._info is None:
            model = self.profile.get("model")
            self._info = info(model)
            if model and self._info["model"] != model:
                raise WorkflowError("The model bound to this graph is unavailable.")
            self.profile["model"] = self._info["model"]
        return self._info

    def image_policy(self):
        policy = self.worker().get("image_policy")
        if not policy:
            raise WorkflowError("Choose a Qcodex worker with advertised vision support.")
        return policy

    def base_reservation(self):
        return 0 if self._node("base") else self.limits.chunk

    def reserved(self):
        # Requests are append-only under the run's exclusive writer. Long goals check
        # this budget on every step, and every new process rebuilds it from the journal.
        if self._reserved is None:
            self._reserved = sum(
                req["max_tokens"] * req.get("max_requests", 1)
                for req in (json.loads(row[0]) for row in self.db.execute("SELECT request FROM nodes"))
            )
        return self._reserved

    def anchor(self, thread, turn, model):
        """Pin a host-selected Qcodex boundary without recording or charging its history."""
        from .live import info, reference

        head = reference(thread, turn)
        if self._node("base"):
            if self.parent("base") != head:
                raise WorkflowError("This graph already has a different base. Use a new graph.")
            return
        if self.offline or self.get("config"):
            raise WorkflowError("Choose an empty graph for the current turn.")
        self._info = info(model)
        home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share").absolute()
        self._pin(head, self._info["model"], home)

    def inherit(self, prior, source):
        """Retain a saved turn and its private Qcodex history when a session needs a new graph."""
        if self.offline or self.get("config") or self._node("base"):
            raise WorkflowError("Choose a new private graph.")
        home = prior.get("data_home") or prior.state / "data"
        self._pin(prior.parent(source), prior.profile["model"], home)

    def _pin(self, head, model, home):
        self.profile.update(model=model, anchored=True)
        self.db.execute("BEGIN")
        try:
            self.remember("config", dict(profile=self.profile, limits=asdict(self.limits)))
            self.remember("data_home", str(home))
            req = dict(image_ids=[], max_tokens=0)
            self.db.execute(
                "INSERT INTO nodes VALUES (?,?,?,?,?)",
                (
                    "base",
                    json.dumps(req),
                    head["thread"],
                    head["turn"],
                    json.dumps(dict(head=head, anchored=True)),
                ),
            )
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def prepare(self, context, images=()):
        self._admit_base(context, images)
        self._drive("base", images)
        return self._base()

    def _admit_base(self, context, images=()):
        check_text(context)
        if self.limits.chunk > self.limits.tokens:
            raise WorkflowError("Reserve at least one chunk for the base acknowledgement.")
        ids = image_ids(images, self.image_policy() if images else None)
        req = dict(context=context, image_ids=ids, max_tokens=self.limits.chunk)
        if self._node("base"):
            if req != self.inputs("base"):
                raise WorkflowError(
                    "The base is immutable. Choose a new graph for a different context."
                )
        else:
            if not self.get("config"):
                self.worker()
                self.remember("config", dict(profile=self.profile, limits=asdict(self.limits)))
            self._insert("base", req)

    def parent(self, source):
        return self.result(source)["head"]

    def fork(
        self,
        name,
        prompt,
        source="base",
        max_tokens=1024,
        evidence=(),
        *,
        images=(),
        tools=False,
        max_requests=None,
    ):
        self._admit_fork(
            name,
            prompt,
            source,
            max_tokens,
            evidence,
            images=images,
            tools=tools,
            max_requests=max_requests,
        )
        self._drive(name, images, tools=tools)
        return self.describe(name, include_text=True)

    def _admit_fork(
        self,
        name,
        prompt,
        source="base",
        max_tokens=1024,
        evidence=(),
        *,
        images=(),
        tools=False,
        max_requests=None,
        objective=None,
        workspace=None,
    ):
        from .graph import normalize, with_evidence

        check_name(name)
        check_name(source)
        check_text(prompt)
        if name == "base" or name in self.findings:
            raise WorkflowError("Choose an unused fork name.")
        if type(max_tokens) is not int or not 1 <= max_tokens <= 16384:
            raise WorkflowError("Invalid output allowance.")
        refs = normalize(evidence)
        content = with_evidence(self, prompt, source, refs)
        req = dict(
            source=source,
            head=self.parent(source),
            prompt=prompt,
            max_tokens=max_tokens,
            evidence=refs,
            content=content,
            image_ids=image_ids(images, self.image_policy() if images else None),
        )
        if objective:
            req["objective"] = objective
        capacity = request_count(tools, max_requests)
        if tools:
            req.update(tool_workspace=str(workspace or Path.cwd()), max_requests=capacity)
        if name in self.jobs:
            if self.inputs(self.jobs[name]) != req:
                raise WorkflowError("That name is bound to different inputs.")
        else:
            if (
                len(self.jobs) >= self.limits.branches
                or self.reserved() + capacity * max_tokens > self.limits.tokens
            ):
                raise WorkflowError("Session branch or token budget exceeded.")
            self._insert(name, req)

    def _drive(self, name, images=(), *, tools=False):
        asyncio.run(self._drive_async(name, images, tools=tools))

    async def _drive_async(self, name, images=(), *, tools=False, objective=None):
        from .live import exchange, reference, verify

        row = self._node(name)
        if row is None:
            raise WorkflowError("Unknown turn. Prepare the base first.")
        if row["result"]:
            return
        if self.offline:
            raise WorkflowError("Cannot generate offline.")
        req = self.inputs(name)
        model = self.profile["model"]
        parent = req.get("head")
        limit = req["max_tokens"]
        capacity = req.get("max_requests", 1)
        workspace = req.get("tool_workspace")
        payload = dict(model=model, max_tokens=limit, max_requests=capacity, tools=bool(workspace))

        def ready(event):
            thread = str(UUID(event["thread"]))
            if event["model"] != model or parent and thread == parent["thread"]:
                raise WorkflowError("Qcodex did not open a distinct branch on the selected model.")
            if workspace and event.get("access") != "read":
                raise WorkflowError("The paired Qcodex release does not support tool-enabled forks.")
            # Only once SQLite commits this binding may the helper issue turn/start.
            updated = self.db.execute(
                "UPDATE nodes SET thread=? WHERE name=? AND thread IS NULL", (thread, name)
            )
            if updated.rowcount != 1:
                raise WorkflowError("A turn is already bound to this branch.")
            return thread

        def started(event):
            ref = reference(event["thread"], event["turn"])
            updated = self.db.execute(
                "UPDATE nodes SET turn=? WHERE name=? AND thread=? AND turn IS NULL",
                (ref["turn"], name, ref["thread"]),
            )
            if updated.rowcount != 1:
                raise WorkflowError("Qcodex started a different thread or turn.")

        if row["thread"]:
            if not row["turn"]:
                raise WorkflowError(
                    "Lost the start acknowledgement. This request will not be resubmitted."
                )
            payload.update(action="read", thread=row["thread"], turn=row["turn"])
            reply = await exchange(self.state, payload, ready, started, data_home=self.get("data_home"))
        else:
            if req.get("objective") != objective:
                raise WorkflowError("Resume this unstarted step through its bounded goal.")
            if workspace and not tools:
                raise WorkflowError(
                    "Repeat the original --tools request from its project to start this branch."
                )
            if image_ids(images, self.image_policy() if images else None) != req["image_ids"]:
                raise WorkflowError("Supply the original images again to start this operation.")
            prompt = (
                req["content"]
                if parent
                else (
                    "Shared reference for later questions. Acknowledge with READY only.\n\n"
                    + req["context"]
                )
            )
            with tempfile.TemporaryDirectory(dir=self.state) as folder:
                paths = []
                for digest, raw in zip(req["image_ids"], images, strict=True):
                    path = Path(folder) / (digest + (".png" if raw.startswith(b"\x89PNG") else ".jpg"))
                    if not path.exists():
                        path.write_bytes(raw)
                    paths.append(str(path))
                payload.update(action="run", parent=parent, prompt=prompt, images=paths)
                reply = await exchange(
                    self.state,
                    payload,
                    ready,
                    started,
                    data_home=self.get("data_home"),
                    workspace=workspace,
                )
        row = self._node(name)
        record = verify(reply, reference(row["thread"], row["turn"]), model, limit, capacity)
        self.db.execute(
            "UPDATE nodes SET result=? WHERE name=? AND result IS NULL", (json.dumps(record), name)
        )

    def _base(self):
        row = self._node("base")
        if row is None:
            return dict(status="unprepared")
        if not row["result"]:
            return dict(status="pending", thread=row["thread"], turn=row["turn"])
        record = self._record("base")
        if record.get("anchored"):
            return dict(status="ready", name="base", head=record["head"], anchored=True, image_ids=[])
        if record.get("failed"):
            return dict(
                status="failed",
                name="base",
                head=record["head"],
                usage=record["usage"],
                error=record["failed"],
            )
        return dict(
            status="ready",
            name="base",
            head=record["head"],
            usage=record["usage"],
            image_ids=self.inputs("base")["image_ids"],
        )

    def describe(self, name, *, include_text=False):
        if name not in self.jobs:
            raise WorkflowError("Unknown fork name.")
        req = self.inputs(name)
        row = self._node(name)
        summary = dict(
            name=name,
            status="pending",
            source=req["source"],
            source_turn=req["head"],
            image_ids=req["image_ids"],
            evidence=req["evidence"],
            max_tokens=req["max_tokens"],
            consumed_tokens=0,
        )
        if req.get("tool_workspace"):
            summary.update(tools=True, max_requests=req["max_requests"])
        if row["result"]:
            item = self._record(name)
            summary.update(
                status="complete",
                head=item["head"],
                usage=item["usage"],
                consumed_tokens=item["usage"]["accepted"],
            )
            if item.get("failed"):
                summary.update(status="failed", error=item["failed"])
            elif include_text:
                summary["text"] = item["text"]
        else:
            summary.update(thread=row["thread"], turn=row["turn"])
        return summary

    def status(self, name=None):
        if name in self.findings:
            return self.findings[name]
        if name is not None:
            return self._base() if name == "base" else self.describe(name, include_text=True)
        forks = [self.describe(n) for n in self.jobs]
        base = self._base()
        totals = {
            f: sum(row["usage"][f] for row in [base, *forks] if "usage" in row)
            for f in ("cc", "accepted", "evaluated", "reused_tokens")
        }
        advice = "Closed" if self.get("advice_result") else "Waiting" if self.get("advice") else None
        return dict(
            base=base,
            profile=self.profile,
            limits=asdict(self.limits),
            reserved_tokens=self.reserved(),
            forks=forks,
            findings=list(self.findings),
            settled_usage=totals,
            qcodex_task=advice,
        )

    def resume(self, name):
        self._drive(name)
        return self.status(name)
