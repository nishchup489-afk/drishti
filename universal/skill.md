# Skill: how we build a feature

True for every feature. What the current feature needs is in [skill.md](../skill.md). The rules for code, tests and Git are in [AGENTS.md](../AGENTS.md).

## Steps

1. **Pick** the next open feature in [CHECKLIST.md](../CHECKLIST.md). One feature at a time, in order.
2. **Fill the four root files** for it: `mission.md`, `techstack.md`, `skill.md`, `exitgate.md`.
3. **Decide together.** Open questions are answered before any code is written.
4. **Plan.** A change that adds a table or crosses packages needs an execution plan ([PLAN.md](../PLAN.md)).
5. **Build** on a new branch with a plain name, such as `adaptive-recrawl`. Tests first.
6. **Review and test** against both exit gates.
7. **Pull request.** One change each. Merge when the checks are green and every review comment is answered.
8. **Close.** Tick the checklist, then fill the root files for the next feature. Git keeps the old ones.

## Who does what

- The owner decides what is built, and when it is merged and released.
- The main session plans, reviews and reports.
- Child sessions write the code.

## Habits

- Measure before saying that something is fast.
- Test on real pages too, not only on invented ones.
- Never use the real crawl database or `data/warc` for a test.
- Write in plain, simple English.
- Say what was not tested.
