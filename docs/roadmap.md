# Integration boundaries and next checks

## Current division of work

| Owner | Responsibility |
| --- | --- |
| [Workflows](https://github.com/CC-David-CC/workflows) | Agent entry points, graph exploration, evidence selection, budget and recovery views |
| [Codex and Qcodex](https://github.com/CC-David-CC/codex) | Conversations, approvals, shell and file tools, live threads, native UI and client builds |
| [BranchWrite](https://github.com/CC-David-CC/branchwrite) | Workflow frames, native calls, branching, dispatch journals, completion contracts |
| [Private Context COW](https://github.com/CC-David-CC/Private_Context_COW) | Canonical history, controller state, checkpoint sharing, restore, native inference and image limits |
| [S³](https://github.com/CC-David-CC/sss) | Exercises, tests, scoring and evidence |
| [WebOS](https://github.com/CC-David-CC/WebOS) | Authenticated client routing, worker admission, stream lifecycle and billing |

## Model changes

PCC defines the inference limits. The selected encoder or deployment can lower those limits and WebOS publishes the effective policy. BranchWrite reads PCC capabilities, Qcodex reads the worker catalog, and Workflows compares the two through [operator-supplied reports](images.md#swap-a-worker). Changes take effect when the policy and compatible native binaries are deployed. The clients do not need a copy of each model's defaults.

## Next checks

1. Run an authenticated small graph on the target PCC worker. Confirm the execution identity, immutable sibling histories, actual prefix work and checkpoint residency. Restart the worker and compare the next answer with the uninterrupted path. Record the tested hardware and revision.
2. Measure Qwen4 image quality, memory, prefill and restore with real screenshots near 1,024, 2,048 and 4,096 rows. Include thin annotations and crops. Test many distinct inputs around the byte, pixel and context boundaries. Compare both models using the same admission policy and their own grids.
3. Test a single long tool call, a queued message during decode, competing prefill and decode on a single GPU, and two unrelated workers. Correlate worker receipts with stream events and terminal usage. Require one durable completion and one charge per accepted operation. Unknown outcomes need reconciliation before retry.
4. Bind a completed Qcodex turn to a native checkpoint only through an authenticated mapping of model, profile, owner, turn and exact prefix. Keep the existing Qcodex side-question route for chat history until the gateway can prove that binding. Chat IDs and PCC snapshot IDs cannot be interchanged.
5. Evaluate concurrent siblings against serialized execution under the same global budget. Measure memory pressure, latency and interference. For branch-specific tool loops, use a separate read-only project view or isolated worktree with explicit approval for effects. An inference checkpoint alone cannot isolate files.
6. Test versioned client upgrades on Linux and Windows under WSL, then qualify a native Windows locking and process implementation separately. Validate interrupted updates and rollback before unattended delivery.
