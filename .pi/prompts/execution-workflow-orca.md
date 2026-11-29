---
description: Execute approved tasks through Orca orchestration with bounded parallelism, review, validation, and blocker escalation
argument-hint: "<approved task IDs, requirements, or @requirements-file>"
---

Execute approved tasks through parent-led design, Orca worker implementation, validation, and fresh review. Use dependency-aware parallel waves only for independent milestone tasks; otherwise proceed sequentially. Ask before starting if scope, approval, or acceptance criteria are missing.

### 1. Pre-delegation design (Parent only)
Before spawning an implementation worker, do targeted read-only inspection to resolve **architecture and judgment calls**—do not leave design decisions to the worker, and do not over-specify routine call-site edits:
- **Interfaces & boundaries:** Define the exact public interfaces, fixtures, or module boundaries to introduce or change, plus explicit scope boundaries/exclusions.
- **Judgment calls:** For refactoring, migration, or pruning tasks, decide every **keep / delete / move-destination** call upfront (with brief rationale). **Never delegate open-ended "audit and decide what to keep/prune" work to an implementation worker.**
- **External contracts (when applicable):** Verify real API or file-format contracts from authoritative docs, schemas, or sanitized real captures with known provenance—never invent wire schemas. Stop and ask if missing or conflicting; do not make live requests unless authorized. Offline mocks must match the real contract; include contract sources and evidence limits in both worker and reviewer briefs, and report offline vs. live verification separately.
- **Exit invariants:** Define concrete verification checks beyond tests/lint/typecheck (e.g., grep checks for removed patterns, wiring of new fixtures/helpers, or expected diff shape).

### 2. Roles and delegation
- **Parent (you):** Own targeted audit, architecture/design decisions, judgment calls, sequencing, delegation, and integration verification. Never write implementation code directly (including patches or temporary scripts under `/tmp`). For multi-task milestone runs, keep task selection, dependency scheduling, worktree integration, and Backlog state changes parent-owned.
- **Workers and reviewers:** For a single task, run one implementation worker at a time. For a milestone batch, run up to four independent implementation workers concurrently, each in its own Orca child worktree; never overlap dependent tasks or workers editing the same shared checkout. Workers and reviewers must not redelegate. Workers own mechanical discovery and edits within your design; they do not make architectural or keep/delete judgment calls.
- **Briefs:** Keep worker briefs concise and **decision-complete**: goal, scope & exclusions, interface contracts, keep/delete/destination decisions (when applicable), contract sources, relevant decision IDs (per `AGENTS.md`), and exit invariants. Let the worker handle routine call-site mechanics.
- **Size the work to the run:** If implementation has multiple independently verifiable parts or is unlikely to fit in one run, define an ordered sequence of small slices with a concrete exit for each. Keep coupled edits together (e.g., serialization and its callers); split at boundaries where the working tree can be left coherent. Give each worker only the current slice, exact starting paths, existing diff to preserve, and its focused checks. Reuse the parent's evidence instead of asking the worker to repeat the design audit.
- **Milestone batching:** When the requested scope is a full milestone, inspect its task list and prerequisites first. Build dependency waves from approved, Ready tasks; batch only tasks that are independent and have non-overlapping likely edit surfaces, and keep coupled work together. Create or bind the Orca Run first (`run-create --environment local`), then start up to four workers from one grouped shell launch, each with a self-contained `--spec-file`, `--run "$RUN_ID"`, and `--worktree new-child --name <task-slug>`. Fetch the exact grouped launch pattern with `ORCA skills get orchestration --reference references/parallel-start.md` (using your resolved Orca CLI). Keep tasks with unresolved dependencies or shared-file conflicts for later waves or sequential execution. Do not delegate Draft/blocked tasks or mark tasks Done from a worker report alone.

**Models:**
- **Primary implementation (`implementation-worker`):** GPT `gpt-6-luna` — `high` (average), `max` (complex), `medium` (simple). Antigravity Hydrogen (`gemini-4-hydrogen-medium`, or `gemini-4-hydrogen-high` for complex work) is the fallback execution agent.
- **Primary peer review (`reviewer`):** GPT `gpt-6.2-sol` at `medium` (broad/complex), or GPT `gpt-6-luna` at `max` (narrow/simple). After GPT peer-review iterations converge, run a separate independent task-versus-diff review with Antigravity Neon (`gemini-4-neon-medium`).

**Orca Orchestration (not `pi-subagents`):** Run commands from the parent Orca session. Resolve the Orca CLI executable once (`$ORCA_CLI_COMMAND` if set; otherwise `orca-ide` on Linux outside an Orca-managed terminal—never bare `orca` there; otherwise `orca`) and reuse it everywhere (`orca` below stands for that resolved executable). Pass `--environment local` on `run-create`, `worker-start`, `worker-list`, and `task-*` commands so local work is never routed to a remote paired server. If launching the parent explicitly for critical-thinking work, use `orca agent launch --agent pi --worktree current --model openai-codex/gpt-6.2-sol --effort medium`, then invoke this prompt there. Use `--worktree current` for a serial slice that must see parent changes. For parallel milestone tasks, create a Run first and use one `--worktree new-child --name <task-slug>` per worker; do not have concurrent workers edit the shared current worktree. Orca supports Antigravity workers via `--agent antigravity`; omit `--model` unless selecting a model configured for Antigravity. Start each implementation slice and each fresh review with its own brief file (`--spec-file`, never heredocs) and dispatch.

```bash
# Examples only: issue one stage at a time after the prior stage settles; do not paste-run this block.
# Create a Run upfront (required before any parallel wave so concurrent starts share one Run).
orca orchestration run-create --environment local --objective "<task or milestone goal>" --json

# Fill in RUN_ID, IMPL_BRIEF, GPT_REVIEW_BRIEF, and INDEPENDENT_REVIEW_BRIEF.
# Primary implementation: GPT. Use effort medium (simple), high (average), max (complex).
orca orchestration worker-start --environment local --run "$RUN_ID" --spec-file "$IMPL_BRIEF" \
  --task-title implementation-worker --worktree current --agent pi \
  --model openai-codex/gpt-6-luna --effort high --json

# Run GPT peer review and iterate on findings before independent review.
orca orchestration worker-start --environment local --run "$RUN_ID" --spec-file "$GPT_REVIEW_BRIEF" \
  --task-title gpt-peer-reviewer --worktree current --agent pi \
  --model openai-codex/gpt-6.2-sol --effort medium --json

# After GPT peer-review iterations converge, independently compare the task with the diff.
orca orchestration worker-start --environment local --run "$RUN_ID" --spec-file "$INDEPENDENT_REVIEW_BRIEF" \
  --task-title independent-reviewer --worktree current --agent antigravity \
  --model gemini-4-neon-medium --json
```

Record the Run, Task, Dispatch IDs, and child worktree path/name from each start receipt. These Orca task IDs are separate from approved Backlog task IDs. After launching a worker or parallel wave, **end your turn**—do not poll or block on `check --wait`; Orca wakes you when mail arrives. If a wake names a `check` command (e.g., in a terminal or for an oversized message), run `orca orchestration check --run "$RUN_ID" --json` (without `--wait`). Track every active Dispatch in a wave until all have settled. If needed, inspect recent output with `orca orchestration worker-read --dispatch "$DISPATCH_ID" --json`.

Handle Orca mail by type:
- **`question`:** Answer with `orca orchestration reply --id "$MESSAGE_ID" --body-file "$REPLY_FILE" --json` (or `--body` for short text) when the answer follows from approved scope; otherwise escalate to the user.
- **`escalation`:** Inspect `orca orchestration worker-show --dispatch "$DISPATCH_ID" --json` first. For `exited`, stop if needed and retry on the same Task (`--task "$TASK_ID" --retry-of "$DISPATCH_ID"`). For `lost` or `unverifiable` liveness, the original agent may still be running—do **not** blindly send mail, retry, or launch a second worker; report the uncertainty instead.
- **`worker_done`:** Match completion to the active Dispatch before advancing; never mark a reported `failed` outcome completed.

Tell each worker or reviewer to write its report to a file (avoiding multiline inline quoting/heredocs) and report completion exactly once with `orca orchestration send --type worker_done --subject "<summary>" --body-file "$REPORT_FILE" --task-id "$TASK_ID" --dispatch-id "$DISPATCH_ID" --outcome succeeded --json`, using its assigned Orca IDs and any `--from` supplied by the dispatch preamble. Use `failed` only if it could not finish, not just because a completed review found issues. For review, include the verdict and any findings in the report body.

### 3. Build, validate, and review
- Workers edit only their assigned worktree. In `current`, workers **do not commit**; in isolated `new-child` milestone worktrees, workers commit their task changes and report the commit SHA so the parent can integrate them. Start with the first unchecked edit after targeted inspection; do not return a plan or recap in place of implementation. Run focused tests, lint, and typechecks as soon as the slice is coherent. Fix routine edit and check failures within scope. Return only when the slice passes, a specific blocker requires the parent, or the run is ending; include changed paths, actual check results, commit SHA if applicable, and the first unfinished step if any.
- Validate real caller and user paths, persistence round trips, and compatibility—not only isolated helpers. Add regression tests for fixed bugs.
- Never weaken checks or add suppressions to hide failures. Treat failing checks as work to resolve, not as reasons to hand back an approved task.
- **Parent gate, integration, and teardown:** After each worker finishes, inspect its worktree status/diff and exit invariants. For isolated milestone tasks, integrate successful task commits into the parent checkout; if integration conflicts or task boundaries prove coupled, pause that wave and re-delegate a coherent serial fix rather than editing implementation in the parent. Once a `new-child` task is integrated and no longer needs follow-up, release its worker (`orca orchestration worker-release --dispatch "$DISPATCH_ID" --json`, since `new-child` workers stay open by default) and clean up its merged child worktree when appropriate. Run the fresh reviewers on the integrated task diff before marking that Backlog task Done.
- Once checks and the parent gate pass, run a fresh GPT peer reviewer against the task diff: for serial uncommitted `--worktree current` work, review the full working-tree diff from the task base; for integrated `new-child` commits (where the parent working tree is clean), pass the explicit commit range (`<base_sha>..<head_sha>`). Address findings through GPT peer-review iterations until they converge. Then run a separate Antigravity Neon reviewer (`gemini-4-neon-medium`) with an independent brief to compare the task's goal, scope, and Done-when criteria directly against that same diff/commit range. Include relevant design decisions and contract sources in both briefs; passing tests do not substitute for review.
- Delegate review fixes back to an implementation worker with the specific unresolved findings and exit invariants to satisfy, and re-verify until checks, parent gate, and review all pass. Do not mark work complete while required checks or review findings remain open.

### 4. Own continuation and escalate only real blockers
- **Do not ask the human to type “resume.”** Approved scope stays authorized across worker runs. While a child or wave is active, end your turn and wait for Orca's wake notification (do not poll or block on `check --wait`); on wake, continue the task automatically. Before ending an incomplete task with no active workers, ask yourself: **What must the human do that I cannot do now?** If the answer is only “resume,” take the next action yourself.
- **An incomplete worker result is a checkpoint, not a stop.** Inspect the actual diff and check results, preserve valid edits, and brief the next run on the first unchecked exit condition. To continue a settled worker when its context helps, follow up via `orca orchestration send --to "dispatch:$DISPATCH_ID" --subject "<topic>" --body-file "$FOLLOWUP_FILE" --json`. To start a fresh, narrower worker in an *existing* child worktree, pass `--worktree path:<child_path>` (or `name:<task-slug>`)—not `--worktree new-child` or `--worktree current`. Keep a task's edits isolated; do not integrate or review an incomplete diff. Use the same rule for interrupted validation or review.
- **Reset the approach, not the task.** Measure progress by exit conditions satisfied, working changes verified, or a blocker narrowed with evidence—not by run count. If a run stalls or repeats a failure, diagnose it and change the next attempt (e.g., smaller coherent slice, exact failing command, or fresh child context). Do not repeat an unchanged brief or set a blanket one-retry limit for incomplete work. Follow Orca's recovery rules (`worker-show`, `--retry-of`, and `references/recovery-and-cleanup.md`) for actual launch/runtime failures.
- **Escalate only when no authorized recovery remains.** Stop for a concrete owner decision, missing access/approval, or a repeated failure that cannot be resolved by a different in-scope approach or a fresh child. If a new parent session really is required and you cannot start it under current authorization, say why. Before stopping, save the task/base, run IDs, partial diff and safety risks, last verified checks, attempted recoveries, and the exact next action. Ask for the specific missing decision or action, not generic permission to continue.

### Task
$ARGUMENTS
