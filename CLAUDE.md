## Skill routing

When the user's request matches an available skill, invoke it via the Skill tool. Route only to skills in the session's available-skills list; answer directly for quick questions or small scoped edits.

Key routing rules:
- Product ideas/brainstorming → invoke /office-hours
- Strategy/scope → invoke /plan-ceo-review
- Architecture → invoke /plan-eng-review
- Design system/plan review → invoke /design-consultation or /plan-design-review
- Full review pipeline → invoke /autoplan
- Bugs/errors → fix them directly: one read-only check of the cause, or a focused failing test first when the cause is unclear; then fix it and run that test
- QA/testing site behavior → invoke /qa or /qa-only
- Code review/diff check → invoke /review
- Visual polish → invoke /design-review
- Building UI → once it renders, invoke /design-review --build <preview url> (opt-in)
- Ship/deploy/PR → invoke /ship (merge + deploy: the user types /land-and-deploy)
- Save progress → invoke /context-save
- Resume context → invoke /context-restore
- Author a backlog-ready spec/issue → invoke /spec

## Working rules

These five rules apply to every build step in this repository.

1. **Done means proven.** Each step has a proof that the owner approved before the work started. A step is reported as done only together with that proof: a screenshot, a command run on real data, or a number. An approved proof is changed only by the owner.
2. **Use it like a real person.** After building, use the thing the way the owner would: open the page and click through it, or run the command from start to finish. Passing tests alone is not proof.
3. **The builder does not grade its own work.** Every step gets a review from a fresh reviewer that did not see the work, and from a second model when one is available. Findings are shown to the owner and not applied without a yes.
4. **One-way doors need the owner.** Always ask first before: pushing to the remote, spending paid credit, a real model run, deleting data, and running the held-out test set. Everything that can be undone is covered by the checks.
5. **Every correction becomes a check.** When the owner corrects the same thing twice, turn it into an automatic check that passes or fails, in place of another written rule.
