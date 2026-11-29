---
description: Execute approved tasks sequentially with workers, review, validation, and blocker escalation
argument-hint: "<approved task IDs, requirements, or @requirements-file>"
---

Execute the approved tasks sequentially through parent-led design, worker implementation, validation, and fresh review. Ask before starting if scope, approval, or acceptance criteria are missing.

### 1. Pre-delegation design (Parent only)
Before spawning an implementation worker, do targeted read-only inspection to resolve **architecture and judgment calls**—do not leave design decisions to the worker, and do not over-specify routine call-site edits:
- **Interfaces & boundaries:** Define the exact public interfaces, fixtures, or module boundaries to introduce or change, plus explicit scope boundaries/exclusions.
- **Judgment calls:** For refactoring, migration, or pruning tasks, decide every **keep / delete / move-destination** call upfront (with brief rationale). **Never delegate open-ended "audit and decide what to keep/prune" work to an implementation worker.**
- **External contracts (when applicable):** Verify real API or file-format contracts from authoritative docs, schemas, or sanitized real captures with known provenance—never invent wire schemas. Stop and ask if missing or conflicting; do not make live requests unless authorized. Offline mocks must match the real contract; include contract sources and evidence limits in both worker and reviewer briefs, and report offline vs. live verification separately.
- **Exit invariants:** Define concrete verification checks beyond tests/lint/typecheck (e.g., grep checks for removed patterns, wiring of new fixtures/helpers, or expected diff shape).

### 2. Roles and delegation
- **Parent (you):** Own targeted audit, architecture/design decisions, judgment calls, sequencing, delegation, and integration verification. Never write implementation code directly (including patches or temporary scripts under `/tmp`).
- **Workers and reviewers:** Run one Orca worker at a time. Workers and reviewers must not redelegate. Workers own mechanical discovery and edits within your design; they do not make architectural or keep/delete judgment calls.
- **Briefs:** Keep worker briefs concise and **decision-complete**: goal, scope & exclusions, interface contracts, keep/delete/destination decisions (when applicable), contract sources, relevant decision IDs (per `AGENTS.md`), and exit invariants. Let the worker handle routine call-site mechanics.
- **Size the work to the run:** If implementation has multiple independently verifiable parts or is unlikely to fit in one run, define an ordered sequence of small slices with a concrete exit for each. Keep coupled edits together (e.g., serialization and its callers); split at boundaries where the working tree can be left coherent. Give each worker only the current slice, exact starting paths, existing diff to preserve, and its focused checks. Reuse the parent's evidence instead of asking the worker to repeat the design audit.

**Models:**
- **Implementation (`implementation-worker`):** `gpt-6-luna` — `thinking: max` (complex), `high` (average), `medium` (simple).
- **Fresh review (`reviewer`):** `gpt-6.2-sol` with `thinking: medium` (broad/complex), or `gpt-6-luna` with `thinking: max` (narrow/simple).

**Orca Orchestration (not `pi-subagents`):** Run these commands from the parent Orca session. If launching the parent explicitly, use `orca agent launch --agent pi --worktree current --model openai-codex/gpt-6.2-sol --effort medium`, then invoke this prompt there. Use `--worktree current` for each worker so it sees the parent's uncommitted changes. Start each implementation slice and each fresh review with its own brief and dispatch; the first `worker-start --spec-file` binds a Run if none exists.

```bash
# Fill in IMPL_BRIEF and REVIEW_BRIEF with the corresponding brief file paths.
# Pick the effort from the model rules above; this example uses average implementation.
orca orchestration worker-start --spec-file "$IMPL_BRIEF" --task-title implementation-worker \
  --worktree current --agent pi --model openai-codex/gpt-6-luna --effort high --json

# Wait for this dispatch and run the parent gate before starting a fresh reviewer.
orca orchestration worker-start --spec-file "$REVIEW_BRIEF" --task-title reviewer \
  --worktree current --agent pi --model openai-codex/gpt-6.2-sol --effort medium --json
```

Record the Run, Task and Dispatch IDs from each start receipt. These Orca task IDs are separate from approved Backlog task IDs. Wait for mail with `orca orchestration check --run "$RUN_ID" --wait --types worker_done,escalation,question --json` instead of polling. Process the returned batch and match completion to the active Dispatch before advancing. If needed, read the result with `orca orchestration worker-read --dispatch "$DISPATCH_ID" --json`.

Tell each worker or reviewer to report completion exactly once with `orca orchestration send --type worker_done --subject "<summary>" --body "<result and checks>" --task-id "$TASK_ID" --dispatch-id "$DISPATCH_ID" --outcome succeeded --json`, using its assigned Orca IDs and any `--from` supplied by the dispatch preamble. Use `failed` if it could not finish, not just because a completed review found issues. For review, include the verdict and any findings in the body.

### 3. Build, validate, and review
- Workers edit files directly in the working tree and **do not commit**. Start with the first unchecked edit after targeted inspection; do not return a plan or recap in place of implementation. Run focused tests, lint, and typechecks as soon as the slice is coherent. Fix routine edit and check failures within scope. Return only when the slice passes, a specific blocker requires the parent, or the run is ending; include changed paths, actual check results, and the first unfinished step if any.
- Validate real caller and user paths, persistence round trips, and compatibility—not only isolated helpers. Add regression tests for fixed bugs.
- Never weaken checks or add suppressions to hide failures. Treat failing checks as work to resolve, not as reasons to hand back an approved task.
- **Parent gate before review:** After a worker finishes, run a quick read-only check (`git status`, `git diff --stat`, and your brief's exit invariants) to verify the design decisions were actually applied before spending a review turn.
- Once checks and the parent gate pass, run a fresh reviewer against the full working-tree diff from the task base (include your design decisions and contract sources in the reviewer brief). Passing tests do not substitute for review acceptance.
- Delegate review fixes back to an implementation worker with the specific unresolved findings and exit invariants to satisfy, and re-verify until checks, parent gate, and review all pass. Do not mark work complete while required checks or review findings remain open.

### 4. Own continuation and escalate only real blockers
- **Do not ask the human to type “resume.”** Approved scope stays authorized across worker runs. While a child is active, use the blocking Orca inbox wait above (do not poll); on completion, continue the task automatically. Before ending an incomplete task, ask yourself: **What must the human do that I cannot do now?** If the answer is only “resume,” take the next action yourself.
- **An incomplete worker result is a checkpoint, not a stop.** Inspect the actual diff and check results, preserve valid edits, and brief the next run on the first unchecked exit condition. Resume the worker if its context helps; use a fresh, narrower worker in the same tree if it stopped prematurely or its context is stale. Keep one child active at a time and do not advance to review with an incomplete diff. Use the same rule for interrupted validation or review.
- **Reset the approach, not the task.** Measure progress by exit conditions satisfied, working changes verified, or a blocker narrowed with evidence—not by run count. If a run stalls or repeats a failure, diagnose it and change the next attempt (e.g., smaller coherent slice, exact failing command, or fresh child context). Do not repeat an unchanged brief or set a blanket one-retry limit for incomplete work. Follow harness-specific recovery rules for actual launch/runtime failures.
- **Escalate only when no authorized recovery remains.** Stop for a concrete owner decision, missing access/approval, or a repeated failure that cannot be resolved by a different in-scope approach or a fresh child. If a new parent session really is required and you cannot start it under current authorization, say why. Before stopping, save the task/base, run IDs, partial diff and safety risks, last verified checks, attempted recoveries, and the exact next action. Ask for the specific missing decision or action, not generic permission to continue.

### Task
$ARGUMENTS
