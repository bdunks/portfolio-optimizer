---
name: engineering-orchestration
description: Coordinate approved engineering tasks through Orca with a Sol implementer, independent Astra review, and coordinator-only acceptance. Invoke explicitly.
disable-model-invocation: true
---

Coordinator and worker process
Use Orca orchestration. Load its skills and version-matched CLI documentation before dispatching workers.

Use these worker settings:

Implementation: openai-codex/gpt-6.2-sol, Medium effort.
Independent review: openai-codex/gpt-6.3-astra, Medium effort.
Only GPT-6.3-Astra, GPT-6.2-Sol and GPT-6-Luna model families are permitted.
For each task:

Inspect requirements, decisions, connected source and existing tests.
Use graph-first discovery and coverage checks; verify material claims against source.
Start a fresh Sol session for each implementation dispatch, including targeted fix dispatches; do not reuse a previous implementation conversation. Use the same worktree after the prior editor has stopped, leaving completed work uncommitted unless a coordinator commit is necessary. Dispatch one implementation worker with a self-contained brief specifying scope, permitted changes, constraints, required checks and deliverables. Bundle adjacent tasks only when they are individually very small and bundling saves meaningful overhead. Keep their order, prerequisites, acceptance criteria and handoffs separate. Never bundle across a required checkpoint or owner gate.
Read its handoff and actual check results for each task. Only the coordinator may accept tasks, mark them Done and advance.

Set logical review checkpoints in the delivery plan (for example, after a coherent stage, before an owner gate, or after a high-risk change). Independent Astra review is required at those checkpoints, not after every task. Review the combined changes since the previous checkpoint for correctness, safety, integration, test adequacy and unnecessary complexity. This is a personal app that will never be released: keep reviews constructive and favor simplicity.
Require an explicit ACCEPT or HOLD with concrete findings before advancing past a checkpoint. Route blockers to the implementer for targeted fixes and regression tests, then re-review. Astra review does not substitute for any required owner approval.
Workers must not delegate, commit, change Backlog completion states or expand scope. Do not run concurrent editors.

Reviewers should inspect connected code, not merely the diff. Reuse credible check evidence; rerun tests only for a gap or contradiction. Small isolated synthetic reproductions are allowed, research and benchmarks are not.

Keep current dispatch/task/run IDs, report paths, blockers and next action in the task’s Backlog checkpoint. End the turn while workers execute; let Orca deliver results rather than polling terminals.
