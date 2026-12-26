# Workflows

One agent can explore several answers, follow an idea for multiple turns, and bring selected findings back to an earlier point. [Qcodex](https://github.com/CC-David-CC/codex/tree/workflows/catalog-receipts/qcodex) owns the conversations and native forks. [Private Context COW](https://github.com/CC-David-CC/Private_Context_COW/tree/qwen4/4k-image-default) serves the models, manages the cache and reports usage. Workflows keeps a local index of names, turns, evidence and receipts.

## Use Qcodex from ordinary Codex

Once connected, start `codex` in your project and describe the work.

> Fix the off-by-one error in pagination and test exact multiples.

Astra and other Codex models can choose the `qcodex` tool for a local investigation, second opinion or implementation. To request it explicitly, add “Use the local model.” Workflows handles context preparation, forks and limits. Qcodex can write selected files in a private copy and check them there. Codex receives the diff and evidence, reviews the result and applies accepted changes with its own permissions.

For a new machine, set up [Qcodex](https://github.com/CC-David-CC/codex/tree/workflows/catalog-receipts/qcodex) and its WebOS account on Linux or WSL 2. From this checkout, run the following once with Python 3.11+ and uv.

```bash
uv sync --locked
.venv/bin/workflows doctor
.venv/bin/workflows connect --tools
```

Start a fresh Codex session. The optional MCP server starts without calling the model. Tasks can send selected content to your PCC service, consume CC and return results to the driving model. Omit `--tools` during setup for text alone. See [what the tool can read, write and spend](docs/branches.md#ordinary-codex-sessions).

The [long-running job plan](docs/long-running-jobs.md) describes proposed support for unattended repairs, builds and other workflows that return a compact result to Codex.

## Start in Qcodex

Use Linux or WSL 2 with Python 3.11+, uv and a paired [Qcodex release with workflow support](https://github.com/CC-David-CC/codex/tree/a58f7f5575d8625346ca471badb408fa64697bc6/qcodex). Set up the WebOS account in Qcodex. Run these commands in this checkout.

```bash
uv sync --locked
source .venv/bin/activate
export QCODEX_WORKFLOWS_BIN="$PWD/.venv/bin/workflows"
workflows doctor
workflows check-models
qcodex --graph design
```

The launcher also discovers `~/.local/bin/workflows` automatically. With that executable installed, plain `qcodex` includes the graph controls. Use `QCODEX_WORKFLOWS=off qcodex` for an independent session. The diagnostic commands read configuration without starting generation.

After one completed answer, enter these commands in the main chat. Wait for each operation to finish.

```text
/tree pcc anchor
/btw --on pcc --ahead --as review Check the plan against its most likely failure.
/tree pcc review
```

The anchor pins the latest completed turn. Future forks of this graph can read the history up to that turn. The look-ahead runs three billed turns in order.

1. `review-proposal` starts from the pinned turn.
2. `review-critique` forks the proposal and checks it.
3. `review` returns to the pinned turn with both answers as evidence.

The original chat stays at its prior point. You can follow a child as far as your budget allows. Each new node has one context parent and optional evidence from other nodes. The explicit `--ahead` command runs all three steps without waiting for the model to choose a tool.

To start a separate graph with a curated context, use `/btw --on pcc --base FACTS` in a fresh graph. This costs one acknowledgement turn. With no anchor or explicit facts, a graph question creates a neutral base the same way.

## Choose the right branch

| In the main Qcodex chat | What happens |
| --- | --- |
| `/btw QUESTION` or `/side QUESTION` | Ask a lightweight side question with inherited context and the usual side-chat restrictions. |
| `/fork` | Open a full working chat with its own agent loop and normal tool permissions. |
| `/btw --on pcc --from review --as deeper QUESTION` | Save a read-only inference turn under `deeper`. |
| `/btw --on pcc --tools --as inspect Read README.md and quote the build command.` | Give this branch read-only file and shell access. |
| `/btw --on pcc --tools --ahead --as audit Verify the build instructions.` | Allow inspection during the proposal, critique and revision. |
| `/tree pcc` | Inspect the graph, receipts and available follow-ups. |
| `/tree pcc save finding "exact quote"` | Save a verbatim passage from this chat's latest completed answer. Omit the quote to save the entire answer. |
| `/tree pcc finding` | Read the stored text exactly, without generation. |

`/aside` is unavailable in this build. To save an answer from a full `/fork`, run the save command there. A saved finding is evidence. A completed graph turn can also be a context parent. Plain side questions do not automatically populate the graph.

### Keep the prefix when tool access changes

Qcodex forks a saved thread locally and sends the request to the WebOS Responses API. PCC checks the prefix and reports actual cache hits. The paired runtime preserves the parent turn's tool definitions and reasoning effort on both text and inspection branches. Launch the updated Qcodex pair and complete a fresh turn before anchoring a new graph. Older turns can lack the recorded definitions.

Only an explicit `--tools` enables inspection. Local tools run under the read-only sandbox. Commands and file contents may reach your model. Each new branch defaults to text again. For MCP, the host must first permit inspection at launch. Use a fresh name to inspect files again after a change.

For the same workflow in a shell, start from a freshly anchored graph called `design`. See [live examples](docs/roadmap.md#live-prefix-check) for measured reuse.

```bash
workflows fork --graph design --tools --max-requests 3 inspect "Read README.md. Quote the build command."
workflows fork --graph design --from inspect explain "Explain that command."
workflows ahead --graph design --tools --max-requests 2 audit "Check how the build works."
```

## Bring evidence back

Open `qcodex --graph design` again in a later chat. Select some text in the stored answer and use its exact spelling. Repeat `--quote` for several passages. Use `--evidence NAME` for a whole answer.

```text
/tree pcc deeper
/btw --on pcc --from base --as revision --quote deeper "exact passage" Revise the plan using this finding.
/btw --on pcc --from review --as check --evidence finding Does this change your conclusion?
```

The earlier node stays immutable. Workflows validates each excerpt locally and passes only the selected text from the evidence node. Information already present in the chosen parent's history remains visible. The new answer is generated and can paraphrase or disagree with a quote.

## Use it as an engine

```bash
workflows ahead --graph dates review "How should an exclusive end date be rendered?"
workflows fork --graph dates check "Test a one-day event." --from review
workflows fork --graph dates revision "Revise the rule." --from base --evidence check
workflows status --graph dates revision
workflows graph --graph dates --html dates.html
```

The private HTML file works offline. Select a passage to draft a new fork with exact quotes. The page never submits requests. For an illustrative graph without any model calls, run `python examples/preview.py demo.html`. To execute a JSON plan, use `workflows run --graph calendar examples/review.json`.

## Control the graph explicitly from OpenAI Codex

[Delegate a bounded goal, compare branches and review proposed changes](docs/branches.md)

Use this advanced launcher for direct control of the graph, worker and budgets. It replaces the ordinary one-tool registration for this process. Choose a fresh graph name for a new assignment.

```bash
QCODEX_WORKFLOW_MODEL=nemochonk-llm-60-gpu workflows codex --graph review --tools
```

Try asking Codex to do the following.

> Prepare a PCC context about our build. Give Qcodex a two-step goal with read-only tools to compare README.md with the build scripts. Ask for evidence and a proposed correction. Check the findings yourself before editing anything. Show the stop reason, CC and prefix reuse.

[See a live two-step run with NemoChonk](docs/branches.md#live-coding-check). For graph forks alone, add `--single-agent`. That mode omits both Qcodex delegation tools.

Workflows sends graph inference requests through the local Qcodex app server and the WebOS Responses API. The app server forks the selected Qcodex thread at the saved turn. PCC validates reuse and meters each request. An existing graph keeps its original model. To explore an existing Qcodex conversation, anchor it in Qcodex first, then launch Codex with that graph name.

| MCP tool | What Codex can do |
| --- | --- |
| `pcc_prepare` | Prepare a shared context once on an empty graph. |
| `pcc_fork` | Continue from a saved context and bring in full answers or exact quotes from other branches. |
| `pcc_plan` | Run a sequence of forks such as proposal, critique and revision. |
| `pcc_graph` | Browse the context and evidence links. |
| `pcc_status` | Retrieve saved answers, budgets and receipts. |
| `pcc_resume` | Reconcile a pending turn by its original IDs. |
| `qcodex_goal` | Delegate up to N steps on the graph model and return evidence, costs and a stop reason. Requires delegation enabled. |
| `qcodex_task` | Request one separate read-only opinion per graph. Requires delegation enabled. |

With `--tools`, Codex can pass `tools: true` to `pcc_fork`, `pcc_plan` or `qcodex_goal`. A plan applies the setting to every fork. Set `max_requests` alongside `tools` to adjust the default of four model requests per tool-enabled turn. Omitting `tools` keeps a turn text-only. Without the launch flag, the server rejects inspection before starting inference. The separate `--allow-pcc` flag preapproves graph calls. It cannot grant file or shell access by itself.

`--single-agent` disables `qcodex_goal` and the optional Qcodex advisor. Omit it to enable both. The separate `qcodex_task` tool runs one read-only `qcodex exec` analysis per graph. That advisor can consult saved graph answers and request text forks. Its own usage is separate from graph receipts. Use `--qcodex-model` for the advisor model or `--no-qcodex` to omit both delegation tools. For another MCP host, run `workflows serve --graph review` over stdio and add `--tools` for inspection or `--with-qcodex` for delegation.

OpenAI Codex retains its own provider. Only Qcodex model calls use PCC. Tool results can become part of the driving agent's conversation. Open a graph only with clients that may read its contents, especially after anchoring a private chat. File attachments, saving a local chat answer and selecting a chat anchor are host actions.

See [budgets, recovery and releases](docs/operations.md), [images and model swaps](docs/images.md), and [repository responsibilities](docs/roadmap.md).
