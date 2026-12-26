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

On [the three-GPU Qcodex client](https://github.com/CC-David-CC/codex/blob/d084662f159bf5d5a758873984ae2139713545d9/codex-rs/tui/src/chatwidget/protocol.rs#L559-L571) a successful live `qwen4-` turn requests a usage receipt if the placement helper is present. A goal is unnecessary. That check excludes NemoChonk and replayed or interrupted turns. The [launcher](https://github.com/CC-David-CC/codex/blob/d084662f159bf5d5a758873984ae2139713545d9/qcodex/qcodex.py#L1098-L1128) polls a pending summary up to five times. The provider can settle later. A missing or pending receipt does not mean zero cost.

```bash
qcodex turn-usage --thread THREAD_UUID --turn TURN_UUID --summary
```

Use the original provider's receipt for CC, resident, RAM, disk, newly evaluated and generated counts. The native graph reports its own output and reservation counts. It cannot infer WebOS billing.

### Stream failures

For a transport timeout or an interrupted Chat Completions stream, save the thread and turn IDs, timestamps, model, last completed tool result and whether input was queued. Check whether a long-running command already completed before rerunning it. Correlate the turn with request admission, first prefill, decode, tool execution, final response and charge settlement. A queued follow-up and a simultaneous GPU request are both useful reproduction cases. Neither observation alone identifies the cause. Workflows serializes writes to one graph. Separate conversations and worker scheduling remain the provider's responsibility.

Full filesystem access alone does not establish that a particular shell command will run. Check [Codex command rules](https://developers.openai.com/codex/rules/), the active [approval and sandbox settings](https://developers.openai.com/codex/agent-approvals-security/), OS permissions, and the exact denial. There is no Workflows-wide ban on deletion commands. The optional advisor has no shell.

## Qcodex desktop builds

Keep Qcodex release production in [the Codex fork](https://github.com/CC-David-CC/codex/tree/qcodex/notebook-mcp). Its [Ubuntu and Windows 11 instructions](https://github.com/CC-David-CC/codex/blob/246e7786cb9b5230e780c9f293282fa56ffcbe4a/README.md#build-qcodex-in-ubuntu) cover prerequisites. The Linux and WSL 2 path uses a paired launcher and native runtime. Native Windows packaging remains open. The BranchWrite ledger currently uses POSIX locks.

`workflows-client` checks and selects trusted releases for future Workflows launches only. It leaves the installed Qcodex shortcuts, existing processes, credentials and Codex settings in place. The default follows `qcodex` on PATH. Use the Linux filesystem for builds and state under WSL.

```bash
workflows-client status
workflows-client build /path/to/clean-codex-checkout
workflows-client check /path/to/paired-release
workflows-client use /path/to/paired-release
workflows-client reset
```

`build` runs the fork's package builder for x86-64 Linux and prints the staged release path. It requires the Rust build toolchain and sufficient space for the full build. Supply that path to `check` and `use`, or use an existing trusted directory with `launcher/qcodex.py` and `runtime/bin/codex`. Verification runs the executable with `--version`. It checks the launcher protocol and files, not the authenticity of arbitrary executables. Keep the previous directory to roll back with `use`. `reset` returns to PATH.

The paired launcher layouts follow [three-gpu-context](https://github.com/CC-David-CC/codex/tree/d084662f159bf5d5a758873984ae2139713545d9/qcodex) and [notebook-mcp](https://github.com/CC-David-CC/codex/tree/246e7786cb9b5230e780c9f293282fa56ffcbe4a/qcodex). Workflows stages a temporary copy of a recognized launcher, reuses its original runtime and modules and relays existing placement actions. A different launcher on PATH gets MCP without the desktop actions. Test new launcher hashes against the fleet protocol before adding them.

## Verification

```bash
scripts/test
```

This fetches [the test revision of PCC](https://github.com/CC-David-CC/Private_Context_COW/commit/0c87f776177348345c08faff9c840d56bd05702c) in the user cache and runs lint, formatting checks and unit tests. Set `PCC_ROOT` to a local PCC checkout to test another revision. The suite starts authenticated loopback HTTP services with PCC's CPU fixtures and exercises the real BranchWrite client, kernel and MCP stdio transport. Optional tests are reported as skipped unless enabled.

```bash
CODEX_BIN=$(command -v codex) \
QCODEX_BIN=/path/to/paired-release/runtime/bin/codex \
QCODEX_LAUNCHER_BIN=$(command -v qcodex) \
WORKFLOWS_TEST_200=1 scripts/test
```

The two `*_BIN` runtime paths must be native executables that accept a test provider. The launcher path is separate. The client tests use a temporary home and scripted loopback Responses events. They exercise delegation, recovery and isolation without account traffic, model weights or GPU execution. The desktop test runs the placement helper and native version command. It does not drive a live WebOS conversation.

For one real, separately billed development probe after connecting PCC, use `workflows probe math.add.carry --seed 2`. S³ generates the public prompt and grades the returned answer locally. The report includes the implementation identity, profile, result and evidence hashes. A failed grade is a test result. The deterministic fixture deliberately gives a wrong arithmetic answer to exercise that path.
