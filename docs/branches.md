# Delegate work to Qcodex

## Ordinary Codex sessions

After [one-time setup](../README.md#use-qcodex-from-ordinary-codex), open `codex` in the project and ask for the result you want. For example, “Fix the page count for exact multiples and add a regression test.” Codex can choose the local tool on its own. Asking for the local model explicitly makes that preference clear. The driving agent keeps its own provider, permissions and responsibility for the finished change.

The `workflows` server advertises one tool. These examples show the calls Codex can make internally.

```python
first_result = qcodex(task="Trace the wrong page count and show a failing input.")
qcodex(task="Check whether the same issue affects empty input.", after=first_result["ref"])
qcodex(task="Fix the page count and check exact multiples.", files=["pages.py"])
```

- **Inspect.** With project access enabled, the default task can use read-only shell and file tools in the Codex working directory. Workflows creates a private graph on first use. Independent calls share a neutral prefix, each with a fresh fork. A repeated settled task can incur new charges and see changed files.
- **Follow up.** Passing a returned `ref` selects that answer as the context parent. Use the same reference twice to try two directions. References belong to this server session. The `graph` and report branch names let you inspect the saved run later with `workflows status --graph NAME` or open it with the advanced launcher.
- **Implement.** Passing `files` selects current project contents, including uncommitted edits. New paths are allowed. Workflows validates Qcodex's replacements, writes only to a private copy, computes a unified diff and forks from the edit for read-only shell checks there. Each new request snapshots the selected paths again. The copy contains only those files. Reads still follow Qcodex's sandbox policy. Select up to 32 UTF-8 files of at most 48,000 bytes each. The entire draft prompt must fit in 65,536 bytes. Use checks that work without writing build artifacts. The host rejects symlinks, absolute paths, traversal, repeated targets, Git metadata and replacements outside the selection.
- **Review.** A tool receipt can show that a command ran. Codex still needs to check the assertion, diff and current project contents, apply the parts it accepts and test the result. A reported success with no completed shell command during the check returns `missing_check`. A failed check can still return a diff. `verified` stays false and `applied_to_project` stays false. The tool has no permission to promote changes, commit, merge or push.

### Configuration and cost

`workflows connect --tools` adds the optional stdio server to `$CODEX_HOME/config.toml` (normally `~/.codex/config.toml`). It uses the installing environment's Python in isolated mode. Keep that environment available. The command preserves existing settings and adds a four-second grace period for optional MCP discovery if none is set. Codex approval rules still apply. Use `codex mcp get workflows` to inspect the registration. To remove it, run `codex mcp remove workflows`. The shared grace setting is separate. Remove `mcp_optional_startup_grace_ms = 4000` if setup added it and you want the previous startup timing.

Use `workflows connect` without `--tools` for text-only access. A different registration under the same name must be removed before switching. Other MCP clients can start `workflows assist --tools` over stdio directly. Give calls time to finish. Codex uses a 1,800-second tool timeout here.

Qcodex uses its configured model or the launch environment's `QCODEX_WORKFLOW_MODEL`. The first task spends one acknowledgement. A task reserves up to 16,384 output tokens. Inspection allows up to four turns, each with up to four requests of 1,024 output tokens. An edit uses one 4,096-token request and leaves up to three turns for checks. Text-only tasks allow up to twelve single-request turns. Tasks stop early on completion, blockers, deadline or errors.

Each graph has twelve fork slots. When another task would exceed that capacity, Workflows pins the selected turn in a fresh graph with no extra acknowledgement. A follow-up keeps the chosen answer's history. An independent question keeps the neutral base. Retain the original graph's private data directory for future forks.

`usage` covers the task, including drafting and checks. `graph_usage` includes preparation and earlier tasks in the same graph. Both count settled requests only. OpenAI usage is separate. If `pending` is present, repeat the same arguments in the same session to reconcile the original receipt. After a disconnect check the saved graph before submitting a new task. Prompts, file contents, model output and staged drafts are private local state. Selected content can reach the PCC service and returned results can reach the driving model. Keep secrets out of tasks.

### Live edit check

On December 26, 2026, an ordinary Codex 0.179.0 session with Astra used the installed tool against Qwen4 on llm-49. The assignment was to fix an off-by-one error in a disposable Python project. Codex supplied one task and `files=["pages.py"]`. The local model produced an integer ceiling division fix. Its check ran a shell command in the private copy and reported six passing cases. Astra accepted the arithmetic change, preserved the project's file ending and independently tested 25,050 combinations, a large integer and division by zero. The final project diff changed one line.

| Local work | Requests | CC | Input reuse |
| --- | ---: | ---: | ---: |
| Draft and check | 3 | 3,812 | 9,496 / 10,472 (90.68%) |
| Including preparation | 4 | 4,565 | 11,552 / 13,121 (88.04%) |

These figures describe one successful run. Earlier trials exposed format differences, including a Markdown fence, a bare file map and commentary after a patch. The adapter now accepts these forms for the respective operations. It validates selected paths and discards trailing draft notes. Inspection of saved responses and offline tests cover those variants. In another live run the proposed edit added unnecessary input checks. Review the scope of a fix even when tests pass.

## Explicit goal controls

Codex chooses an objective and a spending allowance. Workflows advances one Qcodex turn at a time from a saved context. The local model can inspect the project when the host permits it. Codex receives one handoff and decides whether to verify, change direction, authorize more work or stop.

### Start from the project directory

Install this checkout with `uv sync --locked` and use its `.venv/bin/workflows` executable. Start a fresh graph for a new task.

```bash
workflows codex --graph reader-review --tools --branches 24 --tokens 32768
```

A new graph uses the configured Qcodex worker. Select one explicitly through `QCODEX_WORKFLOW_MODEL` before launch if needed. Check that it is the intended local provider. An existing graph stays bound to its original model and limits. Use a project and an account whose data can be shared with the chosen worker and the driving Codex client.

Ask Codex to do the following.

> Prepare a context for the reader regression. Give Qcodex up to five steps and five minutes to trace why the correct row can yield a wrong answer. Allow read-only checks, three requests per step and 512 output tokens per request. Bring back file references, test evidence and a proposed fix. Check the evidence yourself before changing anything.

The corresponding MCP calls are shown below. Skip preparation if a base already exists.

```text
pcc_prepare(context="The model locates the right row but emits the wrong answer. Trace the read and decode path.")
qcodex_goal(name="reader", goal="Locate the first mismatch. Cite code, observations and a minimal regression test.", steps=5, tools=true, max_requests=3, max_tokens=512, seconds=300)
```

An ordinary interactive slash command is unnecessary. The host implements the loop through Qcodex's workflow-turn interface. Codex remains the decision maker. No cloud follow-up turn is needed between local steps. One MCP invocation waits for the handoff. It does not schedule a detached background task.

You can also call the same runner directly in a terminal.

```bash
workflows prepare --graph local-review --context "Check the reader against its documented contract."
workflows goal --graph local-review --name reader --steps 5 --seconds 300 \
    --tools --max-requests 3 --max-tokens 512 \
    "Locate the first mismatch. Cite code, observations and a minimal regression test."
workflows status --graph local-review
workflows goal-trace --graph local-review --name reader
```

## What comes back

- `stop` distinguishes a reported completion, a step limit, a deadline, a blocker, an approval request, a malformed response, missing settlement and provider failures. The CLI returns 0 for reported completion, 1 for incomplete work and 2 for a rejected request or unexpected error.
- `reports` contains up to the last three structured observations with proposed changes. Use `pcc_status(name="goal-reader-1")` for an earlier step. A completion needs evidence. The host always returns `verified=false` until the caller checks that evidence independently.
- `last` identifies the last usable context. To extend it, explicitly give a fresh goal name, use the returned name as `source` and choose a new allowance. Branch from an earlier step to investigate a different hypothesis.
- `pending` names an unconfirmed step. Check status before continuing. Repeating identical inputs preserves the deadline and reconciles an issued turn by its original IDs. Losing the start acknowledgement stops automatic progress. A paid request might still finish after local cancellation. Read that receipt before inferring cost. Repeating a finished goal returns its saved answer, even if the project has changed.
- `usage` includes settled requests, output, new input, reused tokens and CC for this goal. The base and cloud controller are separate. Missing receipts leave costs unknown.

Choose any positive step count that fits the graph. Defaults allow 12 forks and 16,384 reserved output tokens. One step is one Qcodex turn. An inspection and a response usually need at least two model requests. The example authorizes at most 15 local requests and 7,680 output tokens plus any base preparation. The host checks the worst case before starting. Text steps permit one request. The deadline defaults to 600 seconds and is capped at 1,700 seconds within the MCP timeout. Helper cleanup can take additional time. Input, reuse and model rates affect CC. No fixed CC price is guaranteed.

The host must start with `--tools` and the caller must request `tools=true` to enable read-only checks. A tool can expose project data to the selected model. The launcher does not change persistent Codex settings. `--allow-pcc` does not preapprove goal delegation. `--no-qcodex` and `--single-agent` omit both `qcodex_goal` and the separately billed `qcodex_task` advisor.

## Live coding check

On December 26, 2026, the installed OpenAI Codex CLI called `qcodex_goal` once through MCP. Qcodex ran two local steps through its app server and the live WebOS API on `nemochonk-llm-60-gpu`. The exercise used a small Python project with a pagination bug. The host allowed two steps, three model requests per step, 1,536 output tokens per request and 125 seconds.

| Stage | Model requests | Input tokens reused | CC |
| --- | ---: | ---: | ---: |
| Prepare shared context | 1 | 0 / 2,471 | 5,208 |
| Read the implementation and tests | 2 | 5,511 / 6,270 | 7,350 |
| Run the tests and propose a correction | 2 | 7,052 / 7,921 | 5,010 |
| Generate a separate isolated replacement | 1 | 2,492 / 2,751 | 3,206 |

The goal itself used four of six allowed requests, cost 12,360 CC and reused 12,563 of 14,191 input tokens (88.53%). Including preparation and the separate replacement brought local usage to 20,774 CC. The OpenAI controller has separate usage. These numbers describe one run.

Qcodex reported two failing cases out of three and returned `done` for the diagnosis. It proposed replacing `total // size + 1` with `(total + size - 1) // size`. Codex independently read the files and verified the arithmetic in memory. The host then checked that the isolated replacement changed only that line. All three tests, 133,380 integer cases and four invalid inputs passed in the verification workspace. The original files stayed unchanged. Replaying the finished goal with inference disabled returned the identical saved report.

## Explore multiple paths from the same context

The host can authorize a batch independently of the interactive graph budget. Each batch has its own private journal within the graph. Use the same host limits, model permissions and workspace flags every time you write to that journal. A second batch in the same journal shares its cumulative allowances.

```bash
workflows prepare --graph designs --context "Design a small reader that handles changed payloads."
workflows branches queue --graph designs --plan examples/branches.json
workflows branches execute --graph designs
workflows branches status --graph designs
workflows branches answer --graph designs --name critiqueA
workflows branches trace --graph designs
```

The scheduler starts ready siblings in parallel and waits for each declared parent and evidence dependency. The host chooses `--parallel`, `--branches`, `--requests`, `--outputs` and per-turn `--seconds`. Defaults are 4, 32, 64, 16,384 and 300. Reservations survive failures, cancellation and restarts. `cancel --name NAME` cancels a queued job. The in-process `tree.cancel(name)` also stops an active local helper. A second writer cannot interrupt an active batch. Unaffected siblings continue. Use `reconcile --name NAME` with both recorded IDs to read a lost receipt and rerun `execute` to release dependencies.

To create a synthesis job, choose a parent and import only reviewed excerpts from distinct completed siblings. The host checks each quote verbatim. The following example assumes these exact phrases appear in the source answers.

```json
[{"name":"synthesis","parent":"base","prompt":"Compare the two observations and propose a discriminating test.","imports":[{"name":"critiqueA","quotes":["first observation"]},{"name":"critiqueB","quotes":["second observation"]}]}]
```

The parent supplies its full inherited context. Imports add only selected passages. Native forks remain on the parent's model. For cross-model execution explicitly allow the target with `--allow-model` and supply `--portable-text` with a reviewed reference. Changing models starts a fresh physical thread and replays that reference and the ancestor questions and answers. Approve this only if the full ancestor text may cross the boundary. No native parent handle, incompatible KV cache or raw tool transcript is transferred by the replay.

## Inspect changes without touching the checkout

The batch defaults to text. A job with `access="read"` requires `--grant-read PATH` and an explicit request allowance for follow-ups. A job with `access="overlay"` receives only the selected committed UTF-8 files from the repository and inherited replacements. Grant this with `--repository PATH --file relative/path`. Repository flags are separate from read access. Choose small files that fit the prompt. The model proposes full text replacements as JSON. It cannot invoke a writable shell. The branch journal holds the replacements. A sibling starts from its own parent.

Use `branches review --name NAME` for the proposed texts, base, destination and review digest. A host can materialize the allowlisted files temporarily with `tree.workspace(name)`. Independent checks must be chosen by the host. Do not execute untrusted patches in the working checkout.

```python
# tree is a writable Branches instance bound to the same repository and files.
review = tree.review("candidate")
# After explicit approval of this exact digest, destination and changes, pass
# a trusted verifier accepting two read-only mappings of path to text.
receipt = tree.commit("candidate", approved_digest, independent_verifier)
```

The digest identifies the proposal. Authorization belongs to the caller. A successful commit creates a fresh local `workflows/candidate` Git branch, using a temporary index. A changed base, existing destination, wrong digest or failed verification prevents promotion. No MCP tool can approve, commit, merge or push. The original working files and index stay untouched.

## Local checks and interpretation

`branches trace` and `goal-trace` produce `workflows.branch.v1` records for the [SSS audit](https://github.com/CC-David-CC/sss/blob/webos/ascii-residual-r0/docs/residual/SEARCH-30M.md). Numeric identifiers preserve parent and import links. The trace omits prompt text, raw tool output, model names and conversation IDs. Goal step durations are unknown and exported as null. Keep the original graph private. Score correctness through independent task tests.

The paired client test uses the installed Codex client and Qcodex app server with loopback model responses and simulated usage. It reads a temporary file, confirms a write is denied, checks that step two sees the earlier context and verifies the handoff to Codex. Set `CODEX_BIN`, `QCODEX_BIN` and `QCODEX_SOURCE` to the respective binaries and paired launcher source directory to enable it.

The following observations are from one local run with a subprocess protocol fixture and no provider traffic. Reproduce a row with `python tests/branch_stress.py --count 1000 --depth 20 --parallel 12 --cache 4`, substituting the listed count, depth and cache size. The driver checks unique IDs, every parent link, eviction and reopening.

| Turns | Chain depth | Cached records allowed | Peak helpers | Execution seconds | Evict, verify and reopen seconds |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 1 | 2 | 12 | 4.499 | 0.011 |
| 1,000 | 1 | 4 | 12 | 39.711 | 0.095 |
| 100 | 100 | 0 | 1 | 13.057 | 0.011 |
| 1,000 | 20 | 4 | 12 | 38.743 | 0.091 |

This measures scheduling, local record recovery and process overhead. Live GPU contention, server cache eviction, measured prefix reuse, answer quality and cost under load remain open.
