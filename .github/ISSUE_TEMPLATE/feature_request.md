---
name: Feature request
about: Suggest a useful change to the benchmark tool
title: "feat: "
labels: enhancement
assignees: ""
---

## Problem

What are you trying to do that the tool does not support today? Describe the use case, not just the solution.

## Proposed solution

What would you like to see? Include the affected area if you know it: discovery, model lifecycle, hardware telemetry, benchmark suites, scoring, leaderboard, advisor, CSV export, finder, auth, or frontend.

## Alternatives considered

Other approaches you thought about and why they did not work.

## Impact

Who benefits, and how does this change affect benchmark fairness or strict sequential execution? Changes to scoring or task prompts must keep results comparable across runs.

## Scope and effort

Rough estimate of the files or components involved, and whether you are willing to implement it.

## Acceptance criteria

- [ ] The feature works with live Ollama and LM Studio data, not hardcoded values.
- [ ] Strict sequential model execution and memory release still hold.
- [ ] All content is in English.
- [ ] Tests, lint, and build gates pass.
