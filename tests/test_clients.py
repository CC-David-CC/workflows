"""Protocol tests. Only the final optional tests need installed client executables."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from contextlib import chdir, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from peer import peer

from workflows.advisor import _turn, advise
from workflows.launch import client_args, connect
from workflows.runtime import Limits, WorkflowError, open_run


class ClientTests(unittest.TestCase):
    def test_qcodex_options_first_and_session_only_approvals(self):
        native = ["exec", "--no-subagents", "A prompt with -m in it"]
        options = ["--app", "word", "-m", "worker", "--thinking=low", "--compact-at", "40000"]
        cmd = client_args(
            "qcodex", options + native, Path('/tmp/"example folder"'), Limits(), allow_pcc=True
        )
        self.assertEqual(cmd[: len(options) + 1], ["qcodex", *options])
        self.assertEqual(cmd[-len(native) :], native)
        config = tomllib.loads(cmd[cmd.index("-c") + 1])["mcp_servers"]["workflows"]
        self.assertEqual(len(config["tools"]), 6)
        self.assertNotIn("qcodex_task", config["tools"])
        self.assertNotIn("--with-qcodex", config["args"])
        self.assertNotIn("--tools", config["args"])
        self.assertNotIn("cwd", config)
        self.assertNotIn("env", config)
        self.assertIn("QCODEX_LAUNCHER_BIN", config["env_vars"])
        self.assertIn('/tmp/"example folder"', config["args"])
        self.assertNotIn("approval_mode", str(client_args("codex", [], Path("/state"), Limits())))

    def test_read_only_mcp_access_is_separate_from_tool_approvals(self):
        def config(**kwargs):
            cmd = client_args("codex", [], Path("/state"), Limits(), **kwargs)
            return tomllib.loads(cmd[cmd.index("-c") + 1])["mcp_servers"]["workflows"]

        self.assertNotIn("--tools", config(allow_pcc=True)["args"])
        enabled = config(allow_tools=True, with_qcodex=False)
        self.assertEqual(enabled["cwd"], str(Path.cwd()))
        self.assertIn("--tools", enabled["args"])
        self.assertNotIn("--with-qcodex", enabled["args"])
        self.assertNotIn("tools", enabled)

    def test_mcp_stdio(self):
        async def requests(state):
            env = {k: os.environ[k] for k in ("QCODEX_LAUNCHER_BIN", "QCODEX_WORKFLOW_MODEL")}
            peer_args = StdioServerParameters(
                command=sys.executable,
                args=["-I", "-m", "workflows", "serve", "--state", state],
                env=env,
            )
            async with stdio_client(peer_args) as streams, ClientSession(*streams) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                self.assertEqual(
                    names,
                    {"pcc_prepare", "pcc_fork", "pcc_plan", "pcc_status", "pcc_resume", "pcc_graph"},
                )
                fork = {"name": "denied", "prompt": "Read fixture"}
                for method, args in [
                    ("pcc_fork", fork),
                    ("pcc_plan", {"plan": {"context": "Unauthorised", "forks": [fork]}}),
                ]:
                    denied = await session.call_tool(method, {**args, "tools": True})
                    self.assertTrue(denied.isError)
                    self.assertIn("--tools", denied.content[0].text)
                self.assertFalse(trace.rows)
                response = await session.call_tool(
                    "pcc_plan",
                    {
                        "plan": {
                            "context": "A task",
                            "forks": [{"name": "alpha", "prompt": "A question"}],
                        }
                    },
                )
                self.assertFalse(response.isError, response.content)
                self.assertEqual(json.loads(response.content[0].text)["forks"][0]["text"], "hi")
                bad = await session.call_tool(
                    "pcc_fork", {"name": "e", "prompt": "Hi", "max_tokens": True}
                )
                self.assertTrue(bad.isError)
                changed = await session.call_tool("pcc_fork", {"name": "alpha", "prompt": "different"})
                self.assertTrue(changed.isError)
                bad_quote = await session.call_tool(
                    "pcc_fork",
                    {
                        "name": "return",
                        "prompt": "Review",
                        "evidence": [{"name": "alpha", "quotes": ["invented"]}],
                    },
                )
                self.assertTrue(bad_quote.isError)
                reply = await session.call_tool(
                    "pcc_fork",
                    {
                        "name": "return",
                        "prompt": "Review",
                        "evidence": [{"name": "alpha", "quotes": ["h"]}],
                    },
                )
                self.assertFalse(reply.isError, reply.content)
                view = await session.call_tool("pcc_graph", {"name": "return"})
                self.assertEqual(json.loads(view.content[0].text)["edges"][-1]["quotes"], ["h"])
                status = await session.call_tool("pcc_status", {})
                self.assertEqual(json.loads(status.content[0].text)["forks"][0]["name"], "alpha")

        with tempfile.TemporaryDirectory() as d, peer(Path(d)) as trace:
            asyncio.run(requests(str(Path(d) / "state")))
            self.assertEqual(len(trace), 2)

    def test_mcp_inspection_uses_launch_directory_and_returns_to_text(self):
        async def requests(project, state):
            params = StdioServerParameters(
                command=sys.executable,
                args=["-I", "-m", "workflows", "serve", "--state", str(state), "--tools"],
                cwd=project,
                env={k: os.environ[k] for k in ("QCODEX_LAUNCHER_BIN", "QCODEX_WORKFLOW_MODEL")},
            )
            async with stdio_client(params) as streams, ClientSession(*streams) as session:
                await session.initialize()

                async def invoke(method, **args):
                    reply = await session.call_tool(method, args)
                    self.assertFalse(reply.isError, reply.content)
                    return json.loads(reply.content[0].text)

                await invoke("pcc_prepare", context="Test")
                ask = dict(name="inspect", prompt="Read fixture", tools=True, max_requests=2)
                response = await invoke("pcc_fork", **ask)
                self.assertEqual(response["text"], "TARRAGON")
                self.assertEqual(response["usage"]["requests"], 2)
                self.assertEqual(response["usage"]["tool_events"][0]["status"], "completed")
                self.assertEqual(await invoke("pcc_fork", **ask), response)
                plan = {"forks": [{"name": "check", "source": "inspect", "prompt": "Read fixture"}]}
                checked = await invoke("pcc_plan", plan=plan, tools=True, max_requests=2)
                self.assertEqual(checked["forks"][0]["text"], "TARRAGON")
                result = await invoke("pcc_fork", name="back", prompt="Compare", evidence=["check"])
                self.assertEqual(result["usage"]["requests"], 1)
                self.assertFalse(result["usage"]["tool_events"])
                self.assertEqual((await invoke("pcc_status"))["reserved_tokens"], 5632)

        with tempfile.TemporaryDirectory() as d, peer(Path(d)) as trace:
            project = Path(d) / "project"
            project.mkdir()
            (project / "fixture.txt").write_text("TARRAGON")
            asyncio.run(requests(project, Path(d) / "state"))
            self.assertEqual(len(trace), 3)

    def test_usage_requires_a_terminal_answer(self):
        answer = dict(
            type="item.completed", item=dict(type="agent_message", text="Progress", phase="commentary")
        )
        usage = dict(type="turn.completed", usage={"input_tokens": 42, "output_tokens": 7})
        events = [dict(type="turn.started"), answer, usage]

        def result():
            return _turn(b"\n".join(json.dumps(row).encode() for row in events))

        with self.assertRaises(WorkflowError):
            result()
        answer["item"].update(phase="final_answer", text="Final")
        self.assertEqual(result()["usage"], usage["usage"])
        usage["usage"]["output_tokens"] = True
        with self.assertRaises(WorkflowError):
            result()

    def test_advisor_does_not_resend_an_interrupted_turn(self):
        with tempfile.TemporaryDirectory() as d, peer(Path(d)):
            state = Path(d) / "state"
            with open_run(state, Limits()) as run:
                run.prepare("Review")
            with patch("workflows.advisor._execute", side_effect=TimeoutError) as call:
                with self.assertRaises(TimeoutError):
                    advise(state, Limits(), None, "Question")
                with self.assertRaisesRegex(WorkflowError, "unsettled"):
                    advise(state, Limits(), None, "Question")
                self.assertEqual(call.call_count, 1)

    def test_advisor_rejects_incomplete_or_failed_turn(self):
        events = [
            dict(type="turn.started"),
            dict(type="item.completed", item=dict(type="agent_message", text="claimed")),
        ]
        for extra in ([], [dict(type="turn.failed")]):
            with self.assertRaises(WorkflowError):
                _turn(b"\n".join(json.dumps(row).encode() for row in events + extra))


@contextmanager
def responses(calls, *, provider_name="Offline", model="fixture", scripted=None):
    """Drive installed clients with scripted Responses events on a private loopback port."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            n = len(requests)
            requests.append(request)
            rid = f"resp_{n}"
            if scripted:
                item = scripted(n)
            elif n < len(calls):
                tool, args = calls[n]
                item = dict(
                    type="function_call",
                    namespace="mcp__workflows",
                    name=tool,
                    call_id=f"call_{n}",
                    arguments=json.dumps(args),
                    id=f"fc_{n}",
                )
            else:
                item = dict(
                    type="message",
                    role="assistant",
                    id="final",
                    content=[dict(type="output_text", text="Fixture completed")],
                )
            rows = [
                dict(type="response.created", response=dict(id=rid)),
                dict(type="response.output_item.done", item=item),
                dict(
                    type="response.completed",
                    response=dict(
                        id=rid, usage=dict(input_tokens=10, output_tokens=2, total_tokens=12)
                    ),
                ),
            ]
            reply = "".join("data: " + json.dumps(row) + "\n\n" for row in rows).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{http.server_port}/v1"
            yield (
                requests,
                [
                    "-c",
                    'model_provider="offline"',
                    "-c",
                    "model_providers.offline={name="
                    + json.dumps(provider_name)
                    + ',base_url="'
                    + url
                    + '",wire_api="responses",requires_openai_auth=false,'
                    "request_max_retries=0,stream_max_retries=0}",
                    "-m",
                    model,
                ],
            )
        finally:
            http.shutdown()
            thread.join(5)


class BinaryTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.trace = self.enterContext(peer(root))
        self.state = root / "state"
        self.home = root / "home"
        self.home.mkdir()
        self.env = {k: os.environ[k] for k in ("QCODEX_LAUNCHER_BIN", "QCODEX_WORKFLOW_MODEL", "PATH")}
        self.env.update(HOME=str(self.home), CODEX_HOME=str(self.home / ".codex"))
        (self.home / ".codex").mkdir()

    def install_launcher(self, binary, provider):
        # Replace only the production gateway launcher. Never touch WebOS or a saved account.
        wrapper = self.home / "qcodex"
        wrapper.write_text(
            f"#!{sys.executable} -I\nimport os,sys\n"
            f"os.execv({binary!r}, [{binary!r}, *{provider!r}, *sys.argv[1:]])\n"
        )
        wrapper.chmod(0o700)
        self.env["PATH"] = str(self.home) + os.pathsep + self.env["PATH"]

    @unittest.skipUnless(
        os.environ.get("CODEX_BIN") and os.environ.get("QCODEX_BIN"),
        "Set both runtime binaries for the nested tool test",
    )
    def test_codex_calls_qcodex_which_forks_pcc(self):
        outer = [
            ("pcc_prepare", {"context": "Shared example"}),
            ("qcodex_task", {"prompt": "Review the example"}),
        ]
        inner = [("pcc_fork", {"name": "review", "prompt": "What is wrong?"})]
        with responses(inner) as (child, local), responses(outer) as (parent, driver):
            self.install_launcher(os.environ["QCODEX_BIN"], local)
            argv = client_args(
                os.environ["CODEX_BIN"],
                [
                    "--no-daemon",
                    *driver,
                    "-c",
                    'mcp_servers.workflows.tools.qcodex_task.approval_mode="approve"',
                    "exec",
                    "--sandbox",
                    "read-only",
                    "--ignore-user-config",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--no-subagents",
                    "--json",
                    "-",
                ],
                self.state,
                Limits(),
                with_qcodex=True,
                allow_pcc=True,
            )
            result = subprocess.run(
                argv,
                input="Test",
                capture_output=True,
                env=self.env,
                cwd=self.home,
                timeout=60,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(parent), 3, result.stdout)
            self.assertEqual(len(child), 2, result.stdout)
            self.assertEqual(len(self.trace), 1)
            self.assertIn("Fixture completed", json.dumps(parent[-1]["input"]))
            self.assertIn("consumed_tokens", json.dumps(child[-1]["input"]))
            self.assertNotIn("qcodex_task", json.dumps(child[0]["tools"]))
            with open_run(self.state, Limits()) as run:
                self.assertEqual(run.status()["qcodex_task"], "Closed")
                self.assertEqual(run.status("review")["text"], "hi")

    @unittest.skipUnless(os.environ.get("CODEX_BIN"), "Set CODEX_BIN to test the Codex runtime")
    def test_codex_binary(self):
        # An explicit graph launch must replace the normal one-tool registration.
        with patch.dict(os.environ, self.env):
            connect(allow_tools=True)
        calls = [
            ("pcc_prepare", {"context": "Shared"}),
            ("pcc_fork", {"name": "proposal", "prompt": "Review"}),
        ]
        with responses(calls) as (requests, provider):
            argv = client_args(
                os.environ["CODEX_BIN"],
                [
                    "--no-daemon",
                    *provider,
                    "exec",
                    "--sandbox",
                    "read-only",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--no-subagents",
                    "--json",
                    "-",
                ],
                self.state,
                Limits(),
                allow_pcc=True,
            )
            result = subprocess.run(
                argv,
                input="Test",
                capture_output=True,
                env=self.env,
                cwd=self.home,
                timeout=45,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(requests), 3)
            self.assertNotIn(self.env["QCODEX_LAUNCHER_BIN"], json.dumps(requests))
            self.assertEqual(len(self.trace), 1, result.stdout)
            self.assertIn("consumed_tokens", json.dumps(requests[-1]["input"]))
            self.assertNotIn('"name": "qcodex"', json.dumps(requests[0]["tools"]))

    @unittest.skipUnless(os.environ.get("CODEX_BIN"), "Set CODEX_BIN to test the Codex runtime")
    def test_codex_receives_local_goal_handoff(self):
        self._goal_handoff()
        self.assertEqual(len(self.trace), 2)

    @unittest.skipUnless(
        all(os.environ.get(k) for k in ("CODEX_BIN", "QCODEX_BIN", "QCODEX_SOURCE")),
        "Set both binaries and the paired QCODEX_SOURCE launcher directory",
    )
    def test_codex_to_native_qcodex_goal_with_real_file_read(self):
        self._native_goal(ordinary=False)

    @unittest.skipUnless(
        all(os.environ.get(k) for k in ("CODEX_BIN", "QCODEX_BIN", "QCODEX_SOURCE")),
        "Set both binaries and the paired QCODEX_SOURCE launcher directory",
    )
    def test_plain_codex_to_native_qcodex_with_real_file_read(self):
        self._native_goal(ordinary=True)

    @unittest.skipUnless(
        all(os.environ.get(k) for k in ("CODEX_BIN", "QCODEX_BIN", "QCODEX_SOURCE")),
        "Set both binaries and the paired QCODEX_SOURCE launcher directory",
    )
    def test_plain_codex_asks_qcodex_to_edit_and_check_its_own_copy(self):
        self._native_goal(ordinary=True, edit=True)

    def _native_goal(self, *, ordinary, edit=False):
        count = self.home / "count"
        count.write_text("0")
        (self.home / "sample.txt").write_text("LOCAL-EVIDENCE-413")

        def reply(i):
            count.write_text(str(i + 1))
            if i == (2 if edit else 1):
                return dict(
                    type="function_call",
                    id="fc_1",
                    name="exec_command",
                    call_id="call_1",
                    arguments=json.dumps({"cmd": "cat sample.txt && printf changed > forbidden.txt"}),
                )
            content = (
                "READY"
                if i == 0
                else json.dumps(
                    dict(
                        decision="continue" if i == 2 else "done",
                        result="Review complete",
                        evidence=["Fixture confirmed"],
                    )
                )
            )
            if edit and i == 1:
                content = json.dumps({"sample.txt": "UPDATED-EVIDENCE-619"})
            return dict(
                type="message",
                role="assistant",
                id=f"msg_{i}",
                content=[dict(type="output_text", text=content)],
            )

        with responses([], scripted=reply) as (requests, provider):
            port = (
                tomllib.loads(provider[3])["model_providers"]["offline"]["base_url"]
                .split(":")[-1]
                .split("/")[0]
            )
            source = os.environ["QCODEX_SOURCE"]
            binary = os.environ["QCODEX_BIN"]
            helper = self.home / "local-peer"
            helper.write_text(
                f"#!{sys.executable} -I\n"
                + Path(__file__).with_name("paired_goal.py").read_text()
                + f"\nmain({source!r},{binary!r},{int(port)},{str(count)!r})\n"
            )
            helper.chmod(0o700)
            self.env.update(QCODEX_LAUNCHER_BIN=str(helper), QCODEX_WORKFLOW_MODEL="qwen4-llm-49-gpu")
            if ordinary:
                self._plain_handoff(edit)
                (self.state,) = (self.home / ".local/state/workflows/graphs").iterdir()
            else:
                with chdir(self.home):
                    self._goal_handoff()
            self.assertEqual(len(requests), 4)
            self.assertEqual((self.home / "sample.txt").read_text(), "LOCAL-EVIDENCE-413")
            self.assertFalse((self.home / "forbidden.txt").exists())
            check = requests[3 if edit else 2]["input"][-1]
            self.assertIn("Read-only file system", json.dumps(check))
            if edit:
                self.assertIn("UPDATED-EVIDENCE-619", json.dumps(check))
                self.assertIn("LOCAL-EVIDENCE-413", json.dumps(requests[1]["input"]))
                self.assertIn("Step 1 of 3", json.dumps(requests[3]["input"]))
                with open_run(self.state, offline=True) as run:
                    self.assertEqual(run.status("goal-q1-1")["usage"]["prefix"], "inherited")
                    staged = self.state / run.get("staged:q1")
                    self.assertEqual((staged / "sample.txt").read_text(), "UPDATED-EVIDENCE-619")
                    self.assertFalse((staged / "forbidden.txt").exists())
                return
            self.assertIn("LOCAL-EVIDENCE-413", json.dumps(check))
            self.assertIn("Step 1 of 4", json.dumps(requests[3]["input"]))
            self.assertIn("Step 2 of 4", json.dumps(requests[3]["input"]))
            with open_run(self.state, offline=True) as run:
                name = "q1" if ordinary else "audit"
                self.assertEqual(run.status(f"goal-{name}-1")["usage"]["requests"], 2)
                self.assertEqual(run.status(f"goal-{name}-2")["usage"]["prefix"], "inherited")

    def _plain_handoff(self, edit):
        config = self.home / ".codex/config.toml"
        config.write_text(
            'approval_policy="never"\nsandbox_mode="danger-full-access"\n'
            f'[projects.{json.dumps(str(self.home))}]\ntrust_level="trusted"\n'
        )
        with patch.dict(os.environ, self.env):
            connect(allow_tools=True)
        args = {"task": "solve"}
        if edit:
            args["files"] = ["sample.txt"]
        with responses([("qcodex", args)]) as (requests, provider):
            result = subprocess.run(
                [
                    os.environ["CODEX_BIN"],
                    "--no-daemon",
                    *provider,
                    "exec",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--no-subagents",
                    "--cd",
                    str(self.home),
                    "--json",
                    "-",
                ],
                input="Test",
                capture_output=True,
                env=self.env,
                cwd=self.home.parent,
                timeout=45,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(requests), 2)
            tools = json.dumps(requests[0]["tools"])
            self.assertIn('"name": "qcodex"', tools)
            self.assertNotIn("pcc_prepare", tools)
            self.assertNotIn(self.env["QCODEX_LAUNCHER_BIN"], json.dumps(requests))
            self.assertIn("Fixture confirmed", json.dumps(requests[-1]["input"]), result.stdout)
            if edit:
                self.assertIn("+UPDATED-EVIDENCE-619", json.dumps(requests[-1]["input"]))

    def _goal_handoff(self):
        calls = [
            ("pcc_prepare", {"context": "Shared"}),
            (
                "qcodex_goal",
                {"name": "audit", "goal": "solve", "steps": 4, "tools": True, "max_requests": 3},
            ),
        ]
        with responses(calls) as (requests, provider):
            argv = client_args(
                os.environ["CODEX_BIN"],
                [
                    "--no-daemon",
                    *provider,
                    "-c",
                    'mcp_servers.workflows.tools.qcodex_goal.approval_mode="approve"',
                    "exec",
                    "--sandbox",
                    "read-only",
                    "--ignore-user-config",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "--no-subagents",
                    "--json",
                    "-",
                ],
                self.state,
                Limits(),
                with_qcodex=True,
                allow_tools=True,
                allow_pcc=True,
            )
            result = subprocess.run(
                argv,
                input="Test",
                capture_output=True,
                env=self.env,
                cwd=self.home,
                timeout=45,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(requests), 3)
            self.assertNotIn(self.env["QCODEX_LAUNCHER_BIN"], json.dumps(requests))
            handoff = json.dumps(requests[-1]["input"])
            for field in (
                "goal-audit-2",
                "steps_completed",
                "Fixture confirmed",
                "authorized_requests",
            ):
                self.assertIn(field, handoff)

    @unittest.skipUnless(os.environ.get("QCODEX_BIN"), "Set QCODEX_BIN to the Qcodex runtime binary")
    def test_delegated_qcodex_binary(self):
        binary = os.environ["QCODEX_BIN"]
        calls = [("pcc_fork", {"name": "review", "prompt": "Study the example"})]
        with responses(calls) as (requests, provider):
            self.install_launcher(binary, provider)
            with patch.dict(os.environ, self.env, clear=True):
                with open_run(self.state, Limits()) as run:
                    base = run.prepare("A fixed example")
                result = advise(self.state, Limits(), None, "Check it")
                self.assertEqual(result["text"], "Fixture completed")
                self.assertEqual(advise(self.state, Limits(), None, "Check it"), result)
                self.assertEqual(len(requests), 2)
                self.assertNotIn("qcodex_task", json.dumps(requests[0]["tools"]))
                self.assertNotIn("exec_command", json.dumps(requests[0]["tools"]))
                self.assertEqual(len(self.trace), 1)
                with open_run(self.state, Limits()) as run:
                    self.assertEqual(run.status("review")["source_turn"], base["head"])
                    self.assertEqual(run.status()["qcodex_task"], "Closed")
