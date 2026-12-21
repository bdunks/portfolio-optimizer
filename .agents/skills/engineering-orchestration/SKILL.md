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
Dispatch one implementation worker with a self-contained brief specifying scope, permitted changes, constraints, required checks and deliverables.
Read its handoff and actual check results.
Dispatch an independent Astra reviewer to assess correctness, safety, integration, test adequacy and unnecessary complexity.  Review should always consider this is a personal app that will never be released. Always focus on simplicity and avoiding over-engineering. Reviews should be constructive not adversarial. 
Require an explicit ACCEPT or HOLD with concrete findings.
Route blockers to the implementer for targeted fixes and regression tests, then re-review.
Only the coordinator may accept the task, mark it Done and advance to its dependent task.
Workers must not delegate, commit, change Backlog completion states or expand scope. Do not run concurrent editors on financially coupled code.

Reviewers should inspect connected code, not merely the diff. Reuse credible check evidence; rerun tests only for a gap or contradiction. Small isolated synthetic reproductions are allowed, research and benchmarks are not.

Keep current dispatch/task/run IDs, report paths, blockers and next action in the task’s Backlog checkpoint. End the turn while workers execute; let Orca deliver results rather than polling terminals.
