# Workflows

Explore several lines of reasoning with one agent. Start from shared context on [Private Context COW (PCC)](https://github.com/CC-David-CC/Private_Context_COW), follow a promising path, then fork from an earlier checkpoint with just the passages you want to keep.

**Qcodex is the default client.** `workflows codex` gives OpenAI Codex the same native inference tools. `workflows run` executes a graph directly, without either agent. All three paths use [BranchWrite](https://github.com/CC-David-CC/branchwrite) for model calls, native forks and durable receipts. [S³](https://github.com/CC-David-CC/sss) supplies development exercises and local scoring.

## Try the graph offline

Use Python 3.11+ and uv on Linux or inside WSL 2. Run these commands in the checkout.

```bash
uv sync --locked
source .venv/bin/activate
python examples/preview.py preview.html
```

Open `preview.html` in a browser. The answers are illustrative. Select a sentence in **deep-dive**, click **Keep selected text**, then repeat with another sentence. Choose **diagnosis** as the context parent and type a question. **Copy request** copies the arguments for `pcc_fork`. This page works offline and never runs inference.

## Choose a connection

For ordinary Qcodex chat, use `qcodex` and ask a side question with `/btw`. The local model can reuse a matching PCC prefix on its worker. A completed turn can show CC and token reuse even without an active goal. Run `workflows check-models` to compare the Qcodex catalog's image policies without spending inference credits.

For named branches, exact excerpts and durable evidence links use the native graph below. Both agent clients can explore it. A tool call reaches the configured PCC service. OpenAI continues to serve the main Codex conversation.

| Component | Integration branch | Tested source |
| --- | --- | --- |
| PCC owns image limits, inference and checkpoint state | [qwen4/4k-image-default](https://github.com/CC-David-CC/Private_Context_COW/tree/qwen4/4k-image-default) | [cb9ab52](https://github.com/CC-David-CC/Private_Context_COW/commit/cb9ab527c77c1c3c6573d606e6cce05dcd8f8267) |
| BranchWrite reads PCC limits and handles forks and receipts | [workflows/image-budgets](https://github.com/CC-David-CC/BranchWrite/tree/workflows/image-budgets) | [646be7f](https://github.com/CC-David-CC/BranchWrite/commit/646be7f2e193193c46cb225bba3a959eabdc8ad4) |
| Qcodex uses the worker catalog for side turns and usage | [workflows/catalog-receipts](https://github.com/CC-David-CC/codex/tree/workflows/catalog-receipts) | [fd65a41](https://github.com/CC-David-CC/codex/commit/fd65a4163e002c6c32f51286883cfe5c9e611b47) |

## Connect and launch

Workflows uses the same authenticated native `/cow` service as BranchWrite. If BranchWrite is already configured, go straight to `workflows doctor`. Otherwise run `branchwrite connect --save-api` and enter the server origin and key at the prompts. For temporary credentials use `branchwrite connect` with `BW_COW_API_KEY` in the environment. `BW_COW_CONNECTION` selects a different connection file.

```bash
workflows doctor
workflows
```

The doctor checks the service, pinned model, execution profile, EOS tokens and advertised features without generating. Use a trusted endpoint. A WebOS account by itself provides no direct BranchWrite connection. A token-only worker needs PCC text and branch support before it can be used here.

| Command | Who controls the work |
| --- | --- |
| `workflows` or `workflows qcodex` | One local-model Qcodex agent with native PCC tools |
| `workflows -- --app solid` | The same session with an installed SolidCraft shortcut |
| `workflows codex --no-qcodex` | Codex with only the six PCC tools from this server |
| `workflows codex` | Codex with those tools and access to one optional Qcodex analysis |
| `workflows run examples/review.json` | BranchWrite executes the named steps in order |
| `workflows serve` | A stdio MCP server for another host. Add `--with-qcodex` to expose the advisor. |

Client flags follow `--`. Each launch prints a private state directory. Use `--state PATH` to return to the same graph. Launchers register MCP for just that process. The installed `codex` and `qcodex` commands keep their existing settings.

### Ask one agent to explore

> Prepare the calendar bug as shared PCC context. Explore a diagnosis and a separate set of counterexamples. Check the repository with your normal tools. Follow the most interesting counterexample for two more steps. Bring only the relevant quotes back to the original diagnosis. Verify the proposed change and report the evidence.

The agent owns its shell, file access, tests and approvals. A model fork receives the named parent's PCC context and the new input. It can be the parent of any number of further turns within the run budget. The agent can inspect files or try a test between forks and pass back the relevant observations. Filesystem changes remain in the agent's workspace. A PCC fork does **not** roll back files.

A native snapshot has one context parent. Evidence edges carry the specified text across the graph. They leave both source snapshots unchanged. For example, after a twelve-step investigation, the following request creates a new sibling of the original third step.

```json
{
  "name": "revision",
  "source": "step2",
  "prompt": "Revise the design using just these findings.",
  "evidence": [
    {"name": "step12", "quotes": ["Keep all-day values as local dates.", "Stop before the exclusive end date."]},
    {"name": "other-test", "quotes": ["The DST test failed."]}
  ],
  "max_tokens": 1024
}
```

Each quote must match its saved answer exactly, including case and whitespace. A bare name such as `"step12"` in the evidence array includes the whole answer. The answer text is treated as untrusted data. To avoid sending an entire result, use the object form. The view exposes the source links and exact passages. A mismatched quote fails before dispatching that fork.

PCC provides the native fork and may reuse resident state, load a checkpoint or reconstruct from history. Use `workflows doctor` to inspect advertised support. Workflows makes no guarantee of a physical cache hit. The provider serving an OpenAI conversation remains unchanged. The authenticated Qcodex WebOS chat and the selected native PCC base are also separate. Only explicitly supplied context goes to the native graph.

### Qcodex side questions

The supported Linux launchers add these actions through the existing Qcodex placement helper. They use the same state as MCP. Start a conversation first.

```text
/btw --on pcc --base Review inclusive starts and exclusive ends.
/btw --on pcc --as first What is the likely defect?
/btw --on pcc --from first --as detail What happens across a clock change?
/btw --on pcc --from base --as other Propose a different implementation.
/btw --on pcc --from first --evidence other Compare both fixes.
/tree pcc
/jobs pcc detail
```

Open a node in `/tree pcc` and choose **Bring answer elsewhere**. Select an earlier checkpoint to draft the next question. For excerpts use `--quote detail "exact text"` as many times as needed before the question. Unnamed identical questions reuse a stable name. Without a prepared base, the first explicit PCC question starts with neutral instructions. Bare `/btw`, other workers and normal `/tree` actions still use Qcodex. Other launcher versions fall back to the MCP tools.

## Run without an agent

```bash
state=$(mktemp -d)
workflows run --state "$state" examples/review.json
workflows fork --state "$state" --from diagnosis --evidence tests final "Revise the fix."
workflows graph --state "$state" final
workflows graph --state "$state" --html "$state/graph.html"
```

To continue, pass another plan without `context`, or run `workflows qcodex --state "$state"`. In the CLI, `--quote NAME "exact text"` can be repeated, including for the same node. The HTML export contains private questions and answers. It is written with mode 0600 and refuses to replace an existing file.

| MCP tool | Effect |
| --- | --- |
| `pcc_prepare` | Prepare the immutable base once. The launcher can also preload it with `--context` and `--image`. |
| `pcc_fork` | Ask from `base` or any completed node, optionally importing evidence. |
| `pcc_plan` | Execute a bounded graph with look-ahead, follow-ups and comparisons. |
| `pcc_graph` | Browse topology or inspect one node and its incoming and outgoing links. |
| `pcc_status` | Read local receipts, reservations and completed answers. |
| `pcc_resume` | Check the original operation and finish its remaining allowance if safe. |
| `qcodex_task` | On the Codex path, request one separately billed Qcodex turn with the same PCC graph. |

The optional advisor runs in a temporary directory with shell and subagents disabled. It can use the six PCC tools, including forks. It has no recursive advisor tool. Its final usage comes from the completed client turn and is separate from the graph budget. For noninteractive clients, `--allow-pcc` preapproves only the six PCC tools for this launch. Treat this as permission to spend the configured inference budget.

## Images, operations and verification

* The [image guide](docs/images.md) covers Qwen4 and NemoChonk, gallery grouping and independent worker checks.
* [Operations](docs/operations.md) covers limits, interrupted turns, usage, client updates and verification.
* [Integration boundaries and next checks](docs/roadmap.md) separate the agent, workflow, serving and scoring responsibilities.
