---
name: engineering-orchestration
description: Execute approved engineering tasks through Orca with explicit GPT/Gemini model routing, dependency-aware delegation, validation and independent review. Invoke explicitly.
disable-model-invocation: true
---

# Engineering orchestration

## Authority and startup

- Parent only. An Orca worker preamble takes precedence; workers must not redelegate.
- Read applicable `AGENTS.md` and Backlog requirements. Use the supplied task IDs or requirements as scope.
- Load and follow the installed Orca guide (`ORCA skills get orchestration`, resolving the executable per Orca). It governs CLI syntax, local execution, spec/body files, parallel starts, mail, wake/no-polling, recovery and teardown. Use Orca workers (not `pi-subagents` or built-in subagents) for implementation and review.
- Explicit invocation authorizes the model/effort flags below, subject to native permissions. Apply newer user steering to the named role only.

## Model routing — mandatory

| Role | Agent | Exact model | Effort |
| --- | --- | --- | --- |
| Implementation and fixes | `pi` | `openai-codex/gpt-6-luna` | `medium` simple; `high` typical; `max` complex/high-risk |
| GPT peer review, broad/complex | `pi` | `openai-codex/gpt-6.2-sol` | `medium` |
| GPT peer review, narrow | `pi` | `openai-codex/gpt-6-luna` | `max` |
| Gemini task-versus-diff review | `antigravity` | `gemini-4-neon-medium` | Omit `--effort` |

**Launch gate (every dispatch):**

- Use the table unless the user explicitly overrides routing for that role. No silent fallback; if the launch rejects the requested routing, stop the affected dispatch and ask for an alternative.
- Pass explicit `--agent`, `--model` and (Pi only) `--effort` on every `worker-start`, including each parallel start. Skip model availability preflights.
- Check and record the launch receipt with the Dispatch ID. Accept equivalent receipt formatting (e.g. Antigravity `gemini-4-neon` + `medium` for `gemini-4-neon-medium`); do not change the launch flags to match. Handle failures or real mismatches per Orca recovery before accepting output.
- Before reusing a worker, verify its recorded routing against latest steering. If changed or unverified, preserve work, settle the dispatch and relaunch explicitly in the same worktree. Reviews always use fresh context.

## Roles and scheduling

- Parent owns design, dependencies, integration, validation, adjudication and Backlog state; never writes implementation/fix code. Read-only discovery and validation scripts are allowed.
- Implementers own in-scope edits, routine internal design, regression tests and local cleanup; escalate contract or scope changes. Reviewers are read-only.
- One coordinator per milestone; one implementer per task. Schedule approved Ready tasks with satisfied prerequisites. Keep coupled edits serial; parallelize up to four independent tasks with non-overlapping edit surfaces (including lockfiles).
- Create/bind the local Run before grouped dispatch. Use `--worktree current` for serial slices needing parent changes (worker does not commit) and for read-only reviewers; use `--worktree new-child --name <slug>` for parallel implementers (worker commits and reports SHA). Never allow concurrent writes to `current`.
- Preserve existing user edits. If dirty files overlap a task, isolate in a child worktree or ask — never discard user edits or mix unrelated changes into a review diff.
- For multi-task runs, keep one compact parent ledger outside the repo (e.g. `/tmp/orca-ledger-<run-id>.md`) tracking only what Orca doesn't store: `task -> state, Dispatch IDs, before/after SHAs, check status, review verdict/findings`. Single tasks stay in context. Reconcile with Orca/Git on wake.

## Task state machine

Advance only when the current gate passes. States reflect active phase (use `BLOCKED` if awaiting an owner decision).

| State | Owner | Gate / action | On failure / loop |
| --- | --- | --- | --- |
| `DESIGN` | Parent | Confirm approved Ready task, prerequisites and acceptance criteria; lock public interfaces, boundaries, compatibility, irreversible keep/delete/move calls, external contracts and exit invariants. | Skip Draft/blocked; resolve via inspection or bounded read-only discovery; ask on missing approval or material decisions. |
| `IMPLEMENT` | Implementer | Launch with verified routing; implement, run focused checks and report actual results. | Incomplete: preserve changes and resume in the same worktree at the first unfinished invariant. |
| `VALIDATE` | Parent | Inspect actual status/diff, worker evidence and exit invariants; integrate one task at a time (finish reviewing task N before integrating N+1); record before/after parent SHAs or task-only delta; verify required project checks. | Incomplete or check failure: `-> IMPLEMENT` (never integrate incomplete work). Merge conflict/coupling: pause affected integration, delegate serial fix and reassess pending slices. |
| `GPT_REVIEW` | Fresh GPT reviewer | Independent peer review of validated task-only diff returns `PASS` (or adjudicated advisories only). | Blockers: `-> IMPLEMENT` (fix loop). |
| `GEMINI_REVIEW` | Fresh Gemini reviewer | When required, independent task-versus-diff review of the validated snapshot after GPT, without seeing GPT's verdict. | Not required: `-> ACCEPTANCE`. Blockers: `-> IMPLEMENT` (fix loop). |
| `ACCEPTANCE` | Parent | Complete task-specific acceptance gates, including owner-participated live checks when required. Offline review is not live acceptance. | Keep the task open and record the specific missing evidence or owner action. |
| `DONE` | Parent | All required checks, reviews and acceptance gates current; no unresolved blockers; update Backlog and release settled workers/worktrees per Orca. | Do not close; complete missing gates. |

## Design, briefs and validation

- Define concrete exit invariants beyond lint/tests (e.g. removed patterns, caller wiring, fixture adoption).
- Verify external contracts from authoritative docs, schemas, or real captures; never invent wire schemas or make unauthorized live requests. Flag real external connections for human testing and report automated vs. live verification separately. If contract evidence is missing or conflicts, pause the affected work; continue safe local work.
- **Worker brief:** scope/exclusions, starting paths, binding decisions, exit invariants, focused checks and whether to commit. Require changed paths, actual commands/results, commit SHA (if applicable) and first unfinished step. Workers implement rather than return a plan, and never weaken checks to pass.
- Parent ensures required integrated checks are covered, including affected callers, compatibility and persistence. Reuse verified worker results from an unchanged serial worktree and environment and rerun only checks a fix could invalidate, subject to repository requirements.

## Independent review and fix loop

- GPT review is mandatory for every implemented task. Gemini is additionally mandatory for financial/tax semantics, broker contracts, migrations with data-loss risk, or explicit repository/user requirement.
- **Review brief:** approved requirements, fixed task-only diff endpoints, binding decisions/contract sources, and verified checks/gaps. Confirm the snapshot is unchanged during review.
- GPT performs code/regression peer review; Gemini independently audits requirements against the diff for omissions, unintended scope and semantic errors. Reviewers rerun checks only to close evidence gaps.
- Require a structured verdict (`PASS`, `CHANGES_REQUIRED`, `BLOCKED`) with blocking vs. advisory findings (location, impact, remedy). Per Orca semantics, a completed review reporting findings succeeds (`failed` means the reviewer could not finish).
- Parent adjudicates findings with evidence: resolve all blocking findings before `DONE`, record rationale for rejecting findings or deferring advisories, and escalate unresolved material disagreements.
- **Fix loop (`-> IMPLEMENT`):** delegate unresolved findings -> validate integrated diff -> fresh required reviews on the updated task-only diff (keep original baseline, refresh endpoint; never reuse review evidence invalidated by a change). Localized fixes that do not widen scope may use the narrow GPT tier (`gpt-6-luna` `max`).
- For copy-only fixes, record why prior reviews still apply, rerun affected checks, and give any pending reviewer the final diff.
- After all milestone tasks reach `DONE`, run required final integrated milestone checks before closing the milestone; reopen affected tasks on failure.

## Continuation and blockers

- Approved scope stays authorized across wakes. Continue automatically on Orca wakes; never ask the user to type "resume".
- Never repeat an unchanged failed brief. After two consecutive zero-progress attempts on the same blocker, escalate unless you have a genuinely different justified approach.
- Escalate only a concrete owner decision, missing access/approval, unavailable required routing or exhausted authorized recovery. Continue unaffected tasks when safe.
- Before stopping, save current IDs, base/partial diff, last checks, attempted recoveries and exact next action, including any repository-required Backlog checkpoint for single tasks. Report final task/milestone state, verified evidence, review outcomes and open blockers.
