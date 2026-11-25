# Project decisions moved to Backlog

For this implementation, decision `d-0030` is the canonical partial supersession of `d-0009`: only its annotation clauses are superseded. See the Backlog decision record for the canonical body; no decision text is duplicated here.
From the registered project directory, use `backlog decision list --json`, or search using a legacy ID from an older task or brief. For example:

```sh
backlog decision search '[D1]' --status all --archive all --json
backlog decision show d-0004 --json
```

See the [decision discovery skill](../.agents/skills/backlog-decisions/SKILL.md) for how to load the relevant records.
