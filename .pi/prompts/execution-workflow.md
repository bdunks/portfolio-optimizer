---
description: Execute approved tasks sequentially with workers, review, validation, and human handoffs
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
- **Workers and reviewers:** Run one subagent at a time. Subagents cannot redelegate. Workers own mechanical discovery and edits within your design; they do not make architectural or keep/delete judgment calls.
- **Briefs:** Keep worker briefs concise and **decision-complete**: goal, scope & exclusions, interface contracts, keep/delete/destination decisions (when applicable), contract sources, relevant decision IDs (per `AGENTS.md`), and exit invariants. Let the worker handle routine call-site mechanics.

**Models:**
- **Implementation (`implementation-worker`):** `gpt-6-luna` — `thinking: max` (complex), `high` (average), `medium` (simple).
- **Fresh review (`reviewer`):** `gpt-6.2-sol` with `thinking: medium` (broad/complex), or `gpt-6-luna` with `thinking: max` (narrow/simple).

### 3. Build, validate, and review
- Workers edit files directly in the working tree and **do not commit**. They should run relevant tests, lint, and typechecks early and report environment or scope blockers immediately.
- Validate real caller and user paths, persistence round trips, and compatibility—not only isolated helpers. Add regression tests for fixed bugs.
- Never weaken checks or add suppressions to hide failures. Treat failing tests, lint, and typechecks as normal feedback to fix within scope; stop and report if blocked, requirements are ambiguous, or retries make no progress.
- **Parent gate before review:** After a worker finishes, run a quick read-only check (`git status`, `git diff --stat`, and your brief's exit invariants) to verify the design decisions were actually applied before spending a review turn.
- Once checks and the parent gate pass, run a fresh reviewer against the full working-tree diff from the task base (include your design decisions and contract sources in the reviewer brief). Passing tests do not substitute for review acceptance.
- Delegate review fixes back to an implementation worker with the specific unresolved findings and exit invariants to satisfy, and re-verify until checks, parent gate, and review all pass. Do not mark work complete while required checks or review findings remain open.

### Task
$ARGUMENTS
