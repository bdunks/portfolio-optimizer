---
name: test-audit
description: >-
  Review or trim unnecessary tests on a branch or in a target test suite.
  Use to find redundant, superseded, or misplaced tests while preserving
  coverage of unique public behavior.
---

# Test audit

**Answer: How many tests are durable and valuable, and how many can we remove or consolidate without losing meaningful coverage?** Be aggressive about cutting redundancy, tests of implementation details, or tests of changes that are point-in-time.  

1. Audit every new or  expanded test against the branch base, including staged, unstaged, and untracked changes, or audit every test in the requested suite. Apply the repository’s testing rules. Check `git log --stat <base>..HEAD` for leftovers from superseded designs.
2. Read the current production code and neighboring tests before classifying each test. **Keep** tests that protect distinct public behavior or a regression at the owning layer. **Remove/consolidate** tests that duplicate coverage, protect superseded behavior, or test implementation details without protecting a public outcome. Name the surviving test or where to move any unique assertion. **Conditional** tests stay only while the compatibility or fallback behavior they cover is supported.
3. Default to read-only review. Report exact counts by bucket, but list only tests recommended for removal, reduction, or consolidation. For each, give the file and line range, rationale, and consolidation target if applicable. Only trim when explicitly asked; preserve unique coverage and report actual results from the relevant test suite, formatter/linter, and typechecker.
