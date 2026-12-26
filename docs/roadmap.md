# Integration boundaries

| Repository | Responsibility |
| --- | --- |
| [Codex and Qcodex](https://github.com/CC-David-CC/codex/tree/workflows/catalog-receipts) | Chat, tools, user permissions, side questions, persisted threads, exact-turn forks and Qcodex's WebOS login |
| [Private Context COW](https://github.com/CC-David-CC/Private_Context_COW/tree/qwen4/4k-image-default) | Inference, prefix validation, cache storage, effective image policy and usage accounting |
| [Workflows](https://github.com/CC-David-CC/workflows) | Local names, evidence, graph display, output reservations, turn recovery, CLI and MCP |
| [SSS](https://github.com/CC-David-CC/sss) | Exercise generation, independent checks, scoring and reproducible evidence |

Qcodex can run by itself. With Workflows installed, a single agent can explore a graph of Qcodex turns. Clients use the same launcher, WebOS account and catalog. The agent can use its own tools to investigate a branch. Graph inference turns are read-only. For full tool work use a working chat and explicitly save the answer or a quote.

PCC owns the constraint values. Both workers advertise the same policy structure. Client preflight uses those advertised limits. The worker decides actual context fit. The graph stores the selected model once and checks receipts against it. See [model replacement checks](images.md#swap-a-worker).

## Open work

- Improve measured cache reuse when branching from a chat with a different tool configuration. Compare receipts for siblings and deeper turns separately.
- Exercise queue contention, delayed tool responses and interrupted streams across concurrent chats. Graph recovery protects individual requests. It cannot repair a lost provider stream.
- Keep Linux and WSL release checks aligned with Qcodex. Native Windows packaging and file locking still need a Windows implementation and tests.

Use `workflows probe math.add.carry --index 0 --seed 2` for a paid SSS development check. Only the public exercise goes to the model. SSS scores a completed answer locally and produces an evidence digest.
