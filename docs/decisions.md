# Project decisions moved to Backlog

From the registered project directory, use `backlog decision list --json`, or search using a legacy ID from an older task or brief. For example:

```sh
backlog decision search '[D1]' --status all --archive all --json
backlog decision show d-0004 --json
```

See the [decision discovery skill](../.agents/skills/backlog-decisions/SKILL.md) for how to load the relevant records.
