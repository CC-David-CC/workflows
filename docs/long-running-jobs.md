# Long-running Qcodex jobs

**Implementation plan.** The [installed tool](branches.md#ordinary-codex-sessions) handles short investigations and private edits today. The durable worker, independent checks and completion delivery below are proposed work.

## What the user should experience

> Fix the intermittent export failure, add a regression test and build the Linux package.

Astra hands Qcodex the assignment once. Qcodex reproduces the failure, investigates, edits a private copy, runs the checks, repairs failures and produces the package. Astra gets the result, reviews any decision that needs its authority and finishes the request. The same local runner should serve standalone Qcodex. Nobody has to name a graph, allocate steps or keep asking it to continue.

**First release target.** Finish one real repository repair that takes longer than the current 30-minute MCP timeout, survives a client restart and produces a tested patch with no intermediate Astra inference. See the [implementation order](#implementation-order) and [cost comparison](#decide-when-delegation-pays).

## One request, one result

Keep the existing `qcodex(task, files?, after?)` entry point. The host supplies the project, permitted operations, resource limits and deliverable policy. A task describes the outcome and any acceptance criteria. Workflows records the original instructions and resolves the checks before changing files. The local model can propose a plan within those permissions. It cannot grant itself more access.

An illustrative result for Astra might look like this.

```json
{
  "status": "ready_for_review",
  "result": "Fixed the export race. Linux package built. Two files changed.",
  "checks": "Original failed the regression. Candidate passed 50 repeats and 248 suite tests.",
  "limits": "Windows was not tested.",
  "artifacts": ["patch", "linux-package"],
  "ref": "job_example",
  "usage": {"cc": 18420, "requests": 12, "input": 98000, "reused": 86000, "output": 3100}
}
```

Aim for a few hundred tokens. Include a small diff when it saves another call. Keep long patches, build products, logs, prompts, rejected candidates, intermediate reports and tool transcripts local. Store the full evidence and receipts behind a project-scoped reference. A client can request one artifact, failed check or exact excerpt and continue from a saved point. Never truncate a blocker, a failed required check or an unsettled charge to fit the summary.

Use a reference for data transfer as well as review. An authorized host should be able to apply a reviewed patch by reference without generating every changed line again in Astra. Bind the reference to the project, snapshot, candidate digest, verifier result and destination. Check for changed files and conflicts immediately before applying. Keep the default private. Only mark work applied after a successful application receipt. Commit, push, deployment and other external effects retain their own authorization.

## The local work loop

```mermaid
flowchart TD
    A[Capture goal, access and baseline] --> B[Choose the cheapest useful check]
    B --> C[Work on one private candidate]
    C --> D[Run independent checks]
    D -->|All required checks pass| E[Verify the exact deliverable and return it]
    D -->|Actionable failure| F[Repair from the best saved point]
    F --> C
    D -->|Competing explanations| G[Fork alternatives from a shared turn]
    G --> H[Compare results on the same checks]
    H -->|Useful evidence| F
    H -->|No useful progress| I[Return a partial result or one blocker]
    D -->|Missing permission or exhausted budget| I
```

1. **Establish the baseline.** Capture the actual working tree, including allowed uncommitted files. Record dependencies, test commands and existing failures. Start a job-specific PCC context with stable facts, tool definitions and model identity. Independent jobs must not inherit another job's source or findings.
2. **Try the direct solution.** Prefer a deterministic tool when it can answer the question. Use a single local path first. Give Qcodex a private, writable project with separate build output and enough context to inspect dependencies. Keep the current selected-file path for small changes.
3. **Check the result outside the model.** The host runs approved checks in a sandbox against the exact candidate. Capture the command, exit status, test counts, failure signatures and artifact digests. Protect the acceptance checks from candidate edits. For a regression, demonstrate failure before and success after where reproducible. A completed shell event alone cannot prove success.
4. **Spend another turn only for a reason.** Repair a specific failure on the current branch. When two hypotheses lead to different fixes, fork from the last useful common turn. Give each candidate an independent file snapshot. Run identical checks, discard regressions and prefer the smallest correct change. Skip speculative branches when the first solution passes.
5. **Bring evidence back.** A deep branch may discover one failing input. Validate that excerpt against its saved source and import it into a new child of the earlier turn. Keep the native context parent, imported evidence and file snapshot explicit. Recheck the combined result. A different model must receive an approved portable summary and a fresh context.
6. **Stop deliberately.** Finish when the required checks pass. Pause for one precise decision if a necessary permission or requirement is missing. Stop with the best safe partial result when the job runs out of resources or repeats the same failure without new evidence. A model saying “done” cannot override missing verification.

### Reusable workflows

| Assignment | Local loop | What Astra receives |
| --- | --- | --- |
| Investigate a failure | Reproduce, isolate, test competing causes, minimize the example | Cause, reproducer, decisive evidence, remaining uncertainty |
| Implement a change | Inspect dependencies, write code and regression tests, build, repair, check scope | Reviewed candidate diff or reference, checks, compatibility risks |
| Migrate a repository | Inventory targets, change one group, checkpoint, validate, repeat, test combined result | Combined patch, verified coverage, exceptions |
| Build and package | Check prerequisites, build, inspect failures, repair, smoke-test the exact output | Artifact reference, digest, tested platforms, failures |
| Revise a visual project | Render a baseline, change one copy, compare outputs, inspect regressions | Selected before/after images, changes and unresolved visual judgments |
| Evaluate alternatives | Generate cases with SSS, fork candidates, score locally, rerun finalists on held-out cases | Winner or inconclusive result, comparative scores and evidence reference |

These are recipes for the same runner. A user can describe the desired outcome in ordinary language. The runner selects a recipe and may combine several within one job.

## Survive long builds, busy GPUs and restarts

Persist these transitions. A worker must claim a job before dispatching a turn. After a crash the next worker reconciles the last operation before it claims more work.

| Job state | What happens next |
| --- | --- |
| Queued | Check the snapshot, permissions and remaining resources, then claim the job. |
| Running | Save the current candidate, evidence and next action at each completed operation. |
| Waiting | Resume on a command exit, worker availability or a settled receipt. Keep the original deadline. |
| Needs input | Ask one question with the consequence of each choice, then resume only on a matching answer. |
| Ready for review | Return the verified candidate. Leave its destination unchanged until the host accepts it. |
| Complete, partial, failed or cancelled | Persist the outcome. Repeated retrieval returns that record without starting new inference. |

- **Execution.** Keep the MCP server as a client of a per-user local worker. Store job state separately from the graph writer lock so status and cancellation remain responsive. Persist a unique submission ID, owning project and session, snapshot, budgets, queue position, checkpoints, active turn IDs and result. Deduplicate transport retries by submission ID. A deliberate rerun gets a new ID.
- **Waiting.** A build, test, cache wait or GPU queue needs no model turns. Let local processes signal completion. Persist the process identity and logs. After a restart, reconnect to a known running command or reconcile its recorded outcome. Never blindly rerun an operation with uncertain side effects.
- **Delivery.** Return a compact result directly when it fits the client timeout. For longer jobs, return a durable handle before timeout. A capable Codex client waits outside inference and delivers the final result once to the originating conversation. Test that integration explicitly. A plain stdio tool that has already returned cannot assume it can wake Astra. Provide local completion status and explicit retrieval by reference on unsupported clients. Avoid periodic Astra polling.
- **Isolation.** A client disconnect leaves the job recoverable. Explicit cancellation stops new work and terminates owned helpers where safe. A queued follow-up stays separate unless explicitly attached as a revision. A superseded result must never overwrite newer work. Keep private state owner-only, exclude credentials and define retention and cleanup for snapshots and artifacts.
- **Inference.** Use the existing Qcodex app server and native PCC turn forks. Disable recursive tool delegation. Schedule by worker group across jobs and respect interactive requests, training reservations and actual capacity. Start serially on a single-slot worker. Release the GPU between inference calls while builds run. Defer on pressure. Do not load another model or silently change workers.
- **Recovery and cost.** Save dispatch intent before sending, then bind the actual thread and turn IDs. Read an issued turn by its receipt after a disconnect. When identity or settlement is uncertain, hold the reservation and report it. Carry the same deadline, request, output, storage and spend policy through forks, retries, graph rotation and restarts. Track actual CC separately from estimates. A hard CC ceiling requires reliable pre-dispatch admission. Cache hits come from receipts.

## Implementation order

| Milestone | Build | Evidence required to advance |
| --- | --- | --- |
| 1. Compact results | Extend [assist](../workflows/assist.py) with durable references, selective retrieval and a concise result. Preserve explicit graph tools. | A long transcript and a large diff stay local. One exact excerpt and a patch can be fetched after restart. |
| 2. Durable jobs | Add a local worker and job journal around [runtime](../workflows/runtime.py) and [live](../workflows/live.py). Separate the lifetime of the job from the MCP connection. | Disconnect during prefill, decode, a shell command and delivery. Reattach without duplicate work or charges. Cancel one job without disturbing a sibling. |
| 3. End-to-end repair | Extend [draft](../workflows/draft.py), [overlay](../workflows/overlay.py) and [objective](../workflows/objective.py) with isolated project snapshots, a trusted check runner, patch verification and repair. | Break a real test, detect a false success, repair it locally, survive a long build and reject stale application. Preserve an unrelated dirty file. |
| 4. Adaptive forks | Reuse [branch scheduling](../workflows/branches.py) and [quoted evidence](../workflows/graph.py). Give all operations one job budget and a shared worker queue. | Two approaches diverge, a late observation saves an earlier path, losing edits stay isolated and the winner passes fresh checks. |
| 5. Client delivery and broader workflows | Add completion handling in the Codex fork where supported, test ordinary Codex fallback, and expose the same runner in standalone Qcodex. Add migration, build and evaluation recipes. | A job exceeding 30 minutes finishes with no model polling. The right session receives one result. A restarted client can retrieve it. |

**Ownership.** Workflows owns the job loop, policies, artifacts and receipts. Codex and Qcodex own the client experience, permissions, tool execution and thread integration. PCC owns inference, cache reuse, capability limits and metering. SSS owns independent cases, scoring and evidence. Keep the existing repositories.

## Decide when delegation pays

Run matched cases with Astra alone, Astra plus the current tool, and Astra plus the local job loop. Use the same clean starting snapshot and independent acceptance checks. Include easy edits, hard debugging, long logs, multi-file migrations, interrupted jobs and competing approaches. Repeat runs, vary order and report warm and cold caches separately. Include failures and retries in totals.

Measure correct completions, false success, Astra turns and credits per verified completion, handoff size, local CC, elapsed time, time waiting for a GPU and measured prefix reuse. Compare a single local path with adaptive forks at the same local budget. Keep grading material out of model prompts.

In the first [one-line repair comparison](branches.md#live-edit-check), the direct run used 10,790 uncached input, 31,229 cached input and 397 output tokens on Astra. Delegation used 11,782 uncached input, 43,375 cached input and 499 output tokens on Astra, plus 4,565 local CC. Applying the [Standard GPT-6.3 Astra rate card](https://help.openai.com/en/articles/12642688-chatgpt-rate-card-for-plus-pro-and-business) gave estimates of 2.87 and 3.29 credits respectively. Both passed the same independent checks.

One example cannot establish savings. Keep tiny fixes direct. Favor delegation for a class of work when it maintains correctness and saves Astra usage, or when the user explicitly values another outcome such as better coverage.
