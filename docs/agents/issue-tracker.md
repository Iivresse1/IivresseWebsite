# GitHub Issues

Use `gh` from the repo root. The `origin` remote points to `Iivresse1/IivresseWebsite`.

- Publish a ticket or spec with `gh issue create --title "..." --body-file <file>`.
- Fetch a ticket with `gh issue view <number> --comments`. Use `--json number,title,body,labels,comments` for structured output.
- Find tickets with `gh issue list --state open`, adding `--label` filters as needed.
- Comment with `gh issue comment <number> --body-file <file>`.
- Apply or remove labels with `gh issue edit <number> --add-label <label>` or `--remove-label <label>`.
- Close a ticket with `gh issue close <number> --comment "..."`.

## Pull requests as a triage surface

**PRs as a request surface: no.**

## Wayfinding

- Create a map issue with the `wayfinder:map` label and sections for Notes, Decisions-so-far, and Fog.
- Link child tickets as GitHub sub-issues and use `wayfinder:research`, `wayfinder:prototype`, `wayfinder:grilling`, or `wayfinder:task`. If sub-issues are unavailable, use a task list in the map and add `Part of #<map>` to each child.
- Use GitHub issue dependencies to record blockers. If dependencies are unavailable, add a `Blocked by: #<number>` line to the child. A ticket becomes unblocked when all blockers are closed.
- Claim the first open, unblocked, unassigned child in map order with `gh issue edit <number> --add-assignee @me`.
- Resolve the child by posting the answer, closing the issue, and adding a summary and issue reference to the map’s Decisions-so-far.
