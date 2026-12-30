---
name: backlog-decisions
description: >-
  Find and load relevant Backlog decision records without dumping all decision
  bodies into context. Use when starting or resuming a Backlog task, reviewing
  work against decisions, changing work scope, or looking up a decision ID.
---

# Backlog decisions

Run project-scoped commands from the registered repository root. From another worktree, pass `--project PROJECT_ID` where supported; get the project ID from `backlog project list --json`. Use `--json` for structured results.

## Load decisions progressively

1. **Read the brief and its references.** Use `backlog task next --json` to select work or `backlog task show TASK_ID --json` for assigned work. Inspect `decision_context.references`, which includes direct task and current milestone links. If `next_offset` is non-null, use the page's `retrieval` command to inspect more references rather than loading bodies wholesale.
2. **Load required and relevant bodies.** Read every decision explicitly required by the project, milestone, or task instructions before the affected work. Use `backlog decision show DECISION_ID --json`, or `backlog task show TASK_ID --expand-decision DECISION_ID --json` for a linked record. Expansion is limited to five linked records and 64 KiB of combined body text; use individual `show` calls when needed. Use `task show`, not `task next`, to expand decisions for an already selected task. If a required decision cannot be read or its applicability is unresolved, report it and pause the affected work.
3. **Search when links are missing or scope changes.** An empty reference list means nothing was linked, not that nothing applies. Start with `backlog decision search 'topic' --excerpt --json`; ranked search defaults to active, current decisions. Try fewer or more distinctive words if needed, or `--literal` for an exact phrase or symbol. Zero hits are not proof of absence. For history use `--status all --archive all`. Retrieve the relevant records with `backlog decision show DECISION_ID --json`. A `matched_via` ID explains which predecessor matched; inspect it if the history matters. Fetch named replacements explicitly when reviewing historical or partial decisions and read any surviving clauses. Search does not move task links. `current` means no native supersession edge, not owner acceptance; confirm applicability against the specs, the record's body, and explicit relationships.
4. **Carry forward what matters.** In a handoff, cite the decision IDs that governed the work and summarize only the applicable rule or unresolved conflict. If delegating with authorization, pass the IDs and relevant constraints to the child; don't assume it has the parent's context or Backlog access.

## Authority and linking

Use Backlog as the canonical decision store; the project specs retain precedence. Linked records supply context, not permission to change a requirement or bypass an `AGENTS.md` safety boundary. Escalate conflicts instead of choosing silently.

### When to create a record

**Default to no new decision record.** Create one only when both are true:

1. A settled choice resolves a consequential, non-obvious trade-off involving financial semantics, safety boundaries, architectural constraints, or competing cross-cutting requirements.
2. Losing the rationale would create a material risk of future error that the specs, code, tests and existing decisions do not already address. Name the likely error before creating a record.

Ordinary application design, UI choices, feature retention, cleanup instructions and delivery scope do not warrant records. For example, keeping the broker recorder belongs in the milestone, even if removal requires owner approval. Permanence, owner direction, implementation complexity and approval requirements are not substitutes for either test.

Keep routine applications of existing rules in code and tests. Do not record provisional or withdrawn proposals; revising a proposal is not a supersession event.

For qualifying decisions, record the choice, rationale and trade-off, and where the current rule lives. Keep together only rules that can be replaced together. Otherwise, use the spec for requirements, the milestone for delivery sequence, and the task or handoff for one-off approvals and delivery context when needed.

Keep mandatory constraints and required reads in the brief; a native link alone is not a required read. Link shared decisions to the relevant milestone and narrow decisions to the affected task.

### When a decision changes

Keep the ID when clarifying the same decision. For a whole replacement, link the native successor; for partial or split replacements, identify the exact surviving clauses and all current homes. Sweep native links and operative text in project, milestone and task briefs and repo docs before archiving obsolete records; preserve IDs and historical citations. Do not create, rewrite or migrate records just to load context.
