# Operate a workflow

## State, budget and recovery

Each run uses an owner-only directory under `$XDG_STATE_HOME/workflows` or `~/.local/state/workflows`. A supplied directory must be owned by the caller with mode 0700. Keep it outside version control. BranchWrite stores prompts, outputs, image identities, operation journals and receipts. PCC owns the authoritative histories, image retention and physical checkpoints.

The default allowance is 12 forks, 16,384 reserved output tokens and 512 tokens per native generation request. `--branches`, `--tokens` and `--chunk` set these when starting a run. Reopening reads the original settings. Each fork reserves its full `max_tokens`, even after interruption. The limit for one fork is the smaller of 16,384 and 64 times the chunk size. The aggregate allowance covers PCC output. Inputs, the main agent, an optional advisor, storage and provider billing have separate costs.

One writer coordinates each ledger. The host executes a plan in order. Siblings inherit the same immutable parent even when executed at different times. An exhausted branch cannot serve as a result or evidence. Its dependent nodes are blocked and independent nodes can still run. A transport exception interrupts the call so the original operation can be inspected.

```bash
workflows status --state "$state"
workflows status --state "$state" diagnosis
workflows resume --state "$state" diagnosis
```

Resume using the original name, including `base` for an interrupted context load. Completed calls with identical inputs return the stored answer. A changed prompt, quote, image order or source requires a new name. For an unknown outcome, keep the state and inspect the original operation on PCC. A missing receipt cannot establish failure or authorize duplicate execution. An unsettled advisor turn is never automatically relaunched.

A single native HTTP read has a 900-second timeout. The generated MCP configuration allows 1,800 seconds per tool call. Very long plans may exceed that limit. Split them into smaller extensions of the same graph. A cancelled client wait does not prove the worker stopped. Check the original state first.

## Ordinary Qcodex turns

The [catalog-aware Qcodex client](https://github.com/CC-David-CC/codex/blob/fd65a4163e002c6c32f51286883cfe5c9e611b47/codex-rs/tui/src/chatwidget/protocol.rs#L559-L571) requests a per-turn usage summary after a successful live turn on a catalog worker, including Qwen4 and NemoChonk. This works without a goal. The [launcher](https://github.com/CC-David-CC/codex/blob/fd65a4163e002c6c32f51286883cfe5c9e611b47/qcodex/qcodex.py#L1100-L1130) polls up to five times for settlement. Replays and interrupted turns skip this automatic lookup. A missing or pending receipt does not mean zero cost. Look up the original turn with the following command.

```bash
qcodex turn-usage --thread THREAD_UUID --turn TURN_UUID --summary
```

Use the original provider's receipt for CC, resident, RAM, disk, newly evaluated and generated counts. The native graph reports its own output and reservation counts. It cannot infer WebOS billing. The terminal can request an automatic title in a separate turn. A single receipt describes its own thread and turn only.

On the same worker, `/btw QUESTION` gives the side turn a distinct identity and passes its parent thread to the gateway. The serving worker must validate the prefix. NemoChonk can reuse a resident prompt or reply checkpoint when the owner, lineage, model, tokens, positions and images match. An eviction or mismatch can require a fresh prefill. Structured output takes a separate path. Saved jobs, disk checkpoints and cross-host copies require their own support. A native graph created with `/btw --on pcc` uses the separately configured BranchWrite connection.

See [image budgets and model swaps](images.md#swap-a-worker) for catalog and independent worker checks.

### Stream failures

For a transport timeout or an interrupted Chat Completions stream, save the thread and turn IDs, timestamps, model, last completed tool result and whether input was queued. Check whether a long-running command already completed before rerunning it. Correlate the turn with request admission, first prefill, decode, tool execution, final response and charge settlement. A queued follow-up and a simultaneous GPU request are both useful reproduction cases. Neither observation alone identifies the cause. Workflows serializes writes to one graph. The shared gateway queues work at the worker's concurrency limit. Queuing can still exceed a client deadline, and an interrupted stream needs reconciliation before retry.

Full filesystem access alone does not establish that a particular shell command will run. Check [Codex command rules](https://developers.openai.com/codex/rules/), the active [approval and sandbox settings](https://developers.openai.com/codex/agent-approvals-security/), OS permissions, and the exact denial. There is no Workflows-wide ban on deletion commands. The optional advisor has no shell.

## Qcodex desktop builds

Keep Qcodex release production in [the catalog integration branch](https://github.com/CC-David-CC/codex/tree/workflows/catalog-receipts). Its [Ubuntu and Windows 11 instructions](https://github.com/CC-David-CC/codex/blob/fd65a4163e002c6c32f51286883cfe5c9e611b47/README.md#build-qcodex-in-ubuntu) cover prerequisites. The Linux and WSL 2 path uses a paired launcher and native runtime. Native Windows packaging remains open. The BranchWrite ledger currently uses POSIX locks.

`workflows-client` checks and selects trusted releases for future Workflows launches only. It leaves the installed Qcodex shortcuts, existing processes, credentials and Codex settings in place. The default follows `qcodex` on PATH. Use the Linux filesystem for builds and state under WSL.

```bash
workflows-client status
workflows-client build /path/to/clean-codex-checkout
workflows-client check /path/to/paired-release
workflows-client use /path/to/paired-release
workflows-client reset
```

`build` runs the fork's package builder for x86-64 Linux and prints the staged release path. It requires the Rust build toolchain and sufficient space for the full build. Supply that path to `check` and `use`, or use an existing trusted directory with `launcher/qcodex.py` and `runtime/bin/codex`. Verification runs the executable with `--version`. It checks the launcher protocol and files, not the authenticity of arbitrary executables. Keep the previous directory to roll back with `use`. `reset` returns to PATH.

The tested launcher layouts include [catalog-receipts](https://github.com/CC-David-CC/codex/tree/fd65a4163e002c6c32f51286883cfe5c9e611b47/qcodex), [three-gpu-context](https://github.com/CC-David-CC/codex/tree/d084662f159bf5d5a758873984ae2139713545d9/qcodex) and [notebook-mcp](https://github.com/CC-David-CC/codex/tree/246e7786cb9b5230e780c9f293282fa56ffcbe4a/qcodex). Workflows stages a temporary copy of a recognized launcher, reuses its original runtime and modules and relays existing placement actions. A different launcher on PATH gets MCP without the desktop actions. Test new launcher hashes against the fleet protocol before adding them.

## Verification

```bash
scripts/test
```

This fetches [the test revision of PCC](https://github.com/CC-David-CC/Private_Context_COW/commit/cb9ab527c77c1c3c6573d606e6cce05dcd8f8267) in the user cache and runs lint, formatting checks and unit tests. Set `PCC_ROOT` to a local PCC checkout to test another revision. The suite starts authenticated loopback HTTP services with PCC's CPU fixtures and exercises the real BranchWrite client, kernel and MCP stdio transport. Optional tests are reported as skipped unless enabled.

```bash
CODEX_BIN=$(command -v codex) \
QCODEX_BIN=/path/to/paired-release/runtime/bin/codex \
QCODEX_LAUNCHER_BIN=$(command -v qcodex) \
WORKFLOWS_TEST_TUI=1 WORKFLOWS_TEST_200=1 scripts/test
```

The two `*_BIN` runtime paths must be native executables that accept a test provider. The launcher path is separate. The client tests use a temporary home and scripted loopback Responses events. They exercise delegation, recovery and isolation without account traffic, model weights or GPU execution. The desktop test runs the placement helper and native version command. The optional Linux terminal test checks an ordinary NemoChonk receipt and the parent and child IDs sent for `/btw`. It uses the catalog integration build with a local test provider and a simulated billing helper. The 200-image test checks explicit grouping, prefix reuse and encoder calls with synthetic CPU inputs.

For one real, separately billed development probe after connecting PCC, use `workflows probe math.add.carry --seed 2`. S³ generates the public prompt and grades the returned answer locally. The report includes the implementation identity, profile, result and evidence hashes. A failed grade is a test result. The deterministic fixture deliberately gives a wrong arithmetic answer to exercise that path.
