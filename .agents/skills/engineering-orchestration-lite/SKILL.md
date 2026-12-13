---
name: engineering-orchestration-lite
description: Run one approved engineering task with a Sol implementer, mandatory Gemini diff review, and fixes by the same Sol session. Invoke explicitly.
disable-model-invocation: true
---

# Engineering orchestration lite

The current session coordinates; only the implementer edits. Workers do not redelegate. Follow repository instructions and the installed Orca orchestration guide (`ORCA skills get orchestration`, resolving `ORCA` per the installed skill). Continue on Orca wakes; do not poll.

1. **Implement.** Confirm scope and acceptance criteria, then record the task baseline. Start an Orca worker with `--environment local --agent pi --model openai-codex/gpt-6.2-sol --effort medium`. Use the current worktree for serial work unless existing edits conflict; never overwrite user edits. Brief the worker on what to change, project constraints, and required checks. Ask for changed paths and actual check results.
2. **Review every diff.** Once implementation settles, freeze the task-only diff and start a fresh read-only worker in the same worktree with `--environment local --agent antigravity --model gemini-4-neon-medium` (omit `--effort`). Give it the requirements, diff endpoints, and check results. Review for correctness, missed requirements, regressions, and test quality. Tests must assert observable outcomes, not private helpers, call sequences, or other implementation details. Flag tests that merely assert an unrequested feature does not exist; keep negative cases that enforce a required public behavior. Ask for `PASS`, `CHANGES_REQUIRED`, or `BLOCKED`, with actionable findings and file locations.
3. **Validate and fix.** Send Gemini’s verdict and findings to the original Sol dispatch (`orchestration send --to dispatch:<id> --type handoff`). Sol validates the findings against the requirements and code, fixes the valid ones, explains any it rejects, and reruns affected checks. If the diff changes, send the updated snapshot to a fresh Gemini reviewer and repeat. Do not start another Sol reviewer.
4. **Finish.** Confirm the final diff has current Gemini review, passing required checks, and no unresolved blockers. Report the outcome, checks, and anything still blocked. Follow applicable Backlog and acceptance rules; review does not replace required human verification.

Verify worker routing in each launch receipt and record the dispatch IDs. No model fallback or skipped review: if required routing or the original Sol session cannot be recovered through Orca, report the blocker.
