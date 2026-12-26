# Operate a workflow

## Private state

A graph lives under `$XDG_STATE_HOME/workflows/graphs/NAME`, defaulting to `~/.local/state/workflows/graphs/NAME`. Without a name the launcher creates a fresh `run-…` directory and prints its location. Reuse the name with `--graph`, or supply a private mode 0700 directory with `--state`. Older ledger directories stay untouched. Use a fresh name for this implementation.

The graph's SQLite file contains prompts, answers, evidence, receipts and exact Qcodex thread and turn IDs. A new standalone graph stores its Qcodex sessions under `data/` in the same directory. An anchored graph references the existing local Qcodex data directory. Keep that history to make more forks. A graph can survive a cold worker cache. Cache eviction can raise the price of a later turn.

Only use `/tree pcc anchor` when every client that opens the graph may consult the inherited history. This stores the identifiers without copying the parent transcript into the graph index. To share a smaller selection, use `/tree pcc save finding "exact quote"` instead. Treat the graph directory and exported HTML as private. They can contain source material or sensitive answers.

## Budget and recovery

For the single `qcodex` tool in [ordinary Codex sessions](branches.md#configuration-and-cost), Workflows names each task, makes its own reservation and starts another graph when needed. A repeated settled task starts a fresh check. The following rules apply to explicitly named operations.

The default budget is 12 forks and 16,384 reserved output tokens. Set `--branches`, `--tokens` and `--chunk` when creating a graph with Workflows. A standalone base reserves one chunk, by default 512 tokens. A pinned chat base reserves zero. A text look-ahead reserves 3 × 3,072 by default. Reservations bound the output of the interactive graph, including bounded goals. The [host-only branch scheduler](branches.md) uses a separately granted cumulative budget. CC also depends on model, new input, reuse and generated tokens.

In a graph question, `--tools` enables the read-only sandbox for one turn or all three steps of `--ahead`. Each such turn reserves four model requests of 1,024 output tokens each by default. The three-step total is 12,288. Specify `--max-requests` per turn and `--max-tokens` per request in chat or on `workflows fork` and `workflows ahead`. Leave at least two requests for a tool call and a reply. If a turn reaches `request_limit`, the tool may already have run. Check its receipt before starting another branch.

One writer can extend a graph at a time. Status and graph reads can inspect committed results during generation. A name binds the complete request including its parent, evidence, images, tool mode, working directory for inspection and output allowance. Identical requests return the saved answer even if files have changed. New inputs need a new name.

```bash
workflows status --graph design
workflows status --graph design review-critique
workflows resume --graph design review-critique
```

Qcodex waits for the host to commit the new thread ID before generation. When both IDs are available, recovery reads the existing turn and checks its receipt. The host does not resubmit a paid turn. If a start acknowledgement was lost, inspect the thread manually before choosing a new name. Before dispatch, an unstarted text request can still start on resume. For an unstarted image or tool request, repeat the original command from the same directory with its files and options.

Failed turns with settled usage show the charge. An output limit includes any thinking tokens. Use a fresh name with a larger allowance if needed. A failed node cannot be a parent or evidence. Plans skip dependent turns and can finish independent siblings. The host allows 1,200 seconds per helper exchange. MCP allows 1,800 seconds per tool call. Split long plans into separate calls to keep them within the deadline.

An unavailable worker can return HTTP 503 with zero completions. When Qcodex has a terminal failure and the API has settled the turn, Workflows records `worker_unavailable` and the actual charge. Use `workflows resume` on a pending turn to retrieve its receipt. Check worker availability before choosing a new name. The graph stays on its original model.

## Understand receipts

`workflows status` includes the model, reserved output and settled totals. Each paid turn reports CC, accepted output, newly evaluated input, resident, RAM and disk tokens. Reuse divides the sum of those three cache counts by all measured input, including follow-up requests after tools. Tool events show the kind and status. The parent chat's earlier bill and separately metered advisor requests are outside the graph total.

Qcodex saves each turn's model, ordered tool declarations and reasoning effort under `pcc-prefix-v1` in its private Codex home. Keep this directory with the saved threads. The native router enforces tool access independently. A text turn cannot run the tools in those declarations. An inspection turn can use available built-in file and image readers and sandboxed shell commands. Tool results can enter the model context and the local thread history.

`usage.prefix` describes how Qcodex prepared a request. An `inherited` turn used the recorded parent definitions. A `legacy` turn had no matching file. Complete a fresh chat turn in the updated launcher and anchor it in a new graph for recorded definitions. A recovered receipt may show `unknown`. Check `usage.reuse_percent` for measured hits. A cold cache, eviction or a different rendered prompt can still cause a miss.

Use the original Qcodex turn and thread IDs for an ordinary chat receipt, including turns outside a goal.

```bash
qcodex turn-usage --thread THREAD_UUID --turn TURN_UUID --summary
```

### Stream failures

For a transport timeout or an interrupted Chat Completions stream, save the thread and turn IDs, timestamps, model, last completed tool result and whether input was queued. Check whether a long-running command already completed before rerunning it. Correlate the turn with request admission, first prefill, decode, tool execution, final response and charge settlement. A queued follow-up and a simultaneous GPU request are both useful reproduction cases. Neither observation alone identifies the cause. Workflows serializes writes to one graph. The shared gateway queues work at the worker's concurrency limit. Queuing can still exceed a client deadline, and an interrupted stream needs reconciliation before retry.

Full filesystem access alone does not establish that a particular shell command will run. Check [Codex command rules](https://developers.openai.com/codex/rules/), the active [approval and sandbox settings](https://developers.openai.com/codex/agent-approvals-security/), OS permissions, and the exact denial. There is no Workflows-wide ban on deletion commands. The optional advisor has no shell.

## Qcodex desktop builds

Keep Qcodex release production in [the catalog integration branch](https://github.com/CC-David-CC/codex/tree/workflows/catalog-receipts). Its [Ubuntu and Windows 11 instructions](https://github.com/CC-David-CC/codex/blob/a58f7f5575d8625346ca471badb408fa64697bc6/README.md#build-qcodex-in-ubuntu) cover prerequisites. The Linux and WSL 2 path uses a paired launcher and native runtime. Native Windows packaging remains open. Workflows uses POSIX file locks.

`workflows-client` checks and selects trusted releases for future Workflows launches only. It leaves the installed Qcodex shortcuts, existing processes, credentials and Codex settings in place. The default follows `qcodex` on PATH. Use the Linux filesystem for builds and state under WSL.

```bash
workflows-client status
workflows-client build /path/to/clean-codex-checkout
workflows-client check /path/to/paired-release
workflows-client use /path/to/paired-release
workflows-client reset
```

`build` runs the fork's package builder for x86-64 Linux and prints the staged release path. It requires the Rust build toolchain and sufficient space for the full build. Supply that path to `check` and `use`, or use an existing trusted directory with `launcher/qcodex.py` and `runtime/bin/codex`. Verification runs the executable with `--version`. Use a trusted source for the executable. The check validates the launcher protocol and required files. Keep the previous directory to roll back with `use`. `reset` returns to PATH.

The paired release must include `launcher/workflow_turn.py` and the matching Qcodex launcher for graph inference. A native binary version check alone cannot establish this. Run `workflows doctor` after switching. Set `QCODEX_WORKFLOW_MODEL` for a new standalone CLI graph or use `qcodex --graph NAME -m MODEL`. Existing graphs retain their original worker. See [image budgets and model swaps](images.md#swap-a-worker).

## Verification

`scripts/test` syncs the locked Python environment and runs lint, formatting checks and the deterministic stdio tests. The optional client tests use installed binaries and local fixtures. To include them and the 200-image gallery test, run the following in a trusted checkout.

```bash
CODEX_BIN=$(command -v codex) \
QCODEX_BIN=/path/to/paired-release/runtime/bin/codex \
QCODEX_SOURCE=/path/to/paired-release/launcher \
QCODEX_LAUNCHER_BIN=$(command -v qcodex) \
WORKFLOWS_TEST_TUI=1 WORKFLOWS_TEST_200=1 scripts/test
```

The two `*_BIN` runtime paths must be native executables that accept a test provider. The launcher path is separate. The client tests use a temporary home and scripted loopback Responses events. They exercise delegation, recovery and isolation without account traffic, model weights or GPU execution. The desktop test runs the placement helper and native version command. The optional Linux terminal test checks an ordinary NemoChonk receipt and the parent and child IDs sent for `/btw`. It uses the catalog integration build with a local test provider and a simulated billing helper. The 200-image test checks grouping, parent selection and the exact image placements passed to a local Qcodex test peer.

For a billed smoke test on an available worker, run `workflows ahead --graph smoke check "Check 5 times 7 minus 4."`. Repeating the exact command should return identical thread IDs and receipts. Check the graph with `workflows status --graph smoke`.
