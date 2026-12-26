# Integration boundaries

| Repository | Responsibility |
| --- | --- |
| [Codex and Qcodex](https://github.com/CC-David-CC/codex/tree/workflows/catalog-receipts) | Chat, tools, user permissions, side questions, persisted threads, exact-turn forks and Qcodex's WebOS login |
| [Private Context COW](https://github.com/CC-David-CC/Private_Context_COW/tree/qwen4/4k-image-default) | Inference, prefix validation, cache storage, effective image policy and usage accounting |
| [Workflows](https://github.com/CC-David-CC/workflows) | Local names, evidence, graph display, output reservations, turn recovery, CLI and MCP |
| [SSS](https://github.com/CC-David-CC/sss) | Exercise generation, independent checks, scoring and reproducible evidence |

Qcodex can run by itself. With Workflows installed, a single agent can explore a graph of Qcodex turns. Clients use the same launcher, WebOS account and catalog. A graph branch can inspect local files under the read-only sandbox when the user supplies `--tools`. Use a working chat for edits and explicitly save the answer or a quote.

In [ordinary Codex sessions](branches.md#ordinary-codex-sessions), the driving agent can also send a task and selected paths to Qcodex. Workflows writes the proposed files in a private directory. A native fork checks that copy. Codex reviews the diff and controls edits to the actual workspace.

## Live prefix check

After a completed chat turn, anchor it, ask for a label in the history, then ask a second fork to read a file with `--tools`. Run a look-ahead from the original anchor. In one live run, the following percentages came from the turn receipts. The tool turn covered the request for a command and the answer after it ran. The final revision returned to the original anchor with the proposal and critique as evidence.

| Worker | First text fork | File read and reply | Critique of proposal | Final revision |
| --- | ---: | ---: | ---: | ---: |
| Qwen4 on llm-49 | 95.72% | 98.07% | 98.03% | 94.30% |
| NemoChonk on llm-60 | 95.97% | 98.35% | 98.10% | 95.10% |

In a second run, the original chat had workspace write access and every inspection branch ran a local command under the read-only sandbox. Each of the percentages below covers two model requests. After the client exited, another fork of the original anchor read the file and recovered the chat label.

| Worker | Tool aside | Proposal | Critique | Revision | After restart |
| --- | ---: | ---: | ---: | ---: | ---: |
| Qwen4 on llm-49 | 96.90% | 96.85% | 98.47% | 95.30% | 96.89% |
| NemoChonk on llm-60 | 97.14% | 97.10% | 98.13% | 96.08% | 97.14% |

The initial chat has its own bill. Reuse varies with context, tool output and cache residency. See [receipts](operations.md#understand-receipts).

PCC owns the constraint values. Both workers advertise the same policy structure. Client preflight uses those advertised limits. The worker decides actual context fit. The graph stores the selected model once and checks receipts against it. See [model replacement checks](images.md#swap-a-worker).

## Open work

- [Long-running Qcodex jobs](long-running-jobs.md) cover local execution through verification, recovery after disconnects, adaptive forks and compact results for Astra. The [implementation order](long-running-jobs.md#implementation-order) lists the checks for each milestone.
- Exercise queue contention, delayed tool responses and interrupted streams across concurrent chats. Graph recovery protects individual requests. It cannot repair a lost provider stream.
- Keep Linux and WSL release checks aligned with Qcodex. Native Windows packaging and file locking still need a Windows implementation and tests.

Use `workflows probe math.add.carry --index 0 --seed 2` for a paid SSS development check. Only the public exercise goes to the model. SSS scores a completed answer locally and produces an evidence digest.
