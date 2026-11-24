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
3. **Search when links are missing or scope changes.** An empty reference list means nothing was linked, not that nothing applies. For work outside Backlog, a new domain, or an old citation, use `backlog decision search 'topic or legacy ID' --excerpt --json`. Inspect matches and retrieve only relevant bodies. For a historical lookup, include `--status all --archive all`. If a relevant record has `superseded_by`, fetch the replacement explicitly; it is not automatically loaded. Check the body for surviving clauses or partial replacements: `current` means no native supersession edge, not owner acceptance.
4. **Carry forward what matters.** In a handoff, cite the decision IDs that governed the work and summarize only the applicable rule or unresolved conflict. If delegating with authorization, pass the IDs and relevant constraints to the child; don't assume it has the parent's context or Backlog access.

## Authority and linking

Use Backlog as the canonical decision store; the project specs retain precedence. Linked records supply context, not permission to change a requirement or bypass an `AGENTS.md` safety boundary. Escalate conflicts instead of choosing silently.

When asked to author or link decisions, use a task link for narrow relevance and a milestone link for shared relevance. Put mandatory constraints and any required decision reads directly in task or milestone instructions; a link alone is not a required read. Preserve legacy IDs and aliases. For new decisions, state the approval status, area, durable rule or boundary, and spec or authority references; keep each record scoped to rules that can be replaced together. Do not migrate or mutate records just to load context.
