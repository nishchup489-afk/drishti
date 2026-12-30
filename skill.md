# Skill: 1.6 Adaptive recrawl

The current feature. How we build every feature is in [universal/skill.md](universal/skill.md).

## Know this first

- **Change rate:** how often a page changes, for example once in 10 days.
- **We only see changes when we look.** Five changes between two visits look like one, so a page that changes often seems calmer than it is.
- **The trade-off:** more visits find changes sooner, but cost bandwidth and load on the site.
- **Two ways:** make the interval shorter or longer step by step, or estimate the change rate and compute the interval.

## Read before coding

- [ADR-0066](docs/document-writer/ADR-0066-one-row-for-each-change.md): the `change` table and its four kinds
- [EXP-0014](docs/document-writer/EXP-0014-noise-rules-on-real-pages.md): which noise still counts as a change
- [ADR-0059](docs/fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md): the full download after 15 days
- [Scheduler and leases](docs/scheduler-and-leases/overview.md): how addresses are chosen, and the rules to keep

## Order of work

1. Answer the questions in [mission.md](mission.md#to-decide-together).
2. Write the simulation, and measure the fixed interval in it.
3. Try the rules in the simulation and choose one with numbers.
4. Write the ADR and the execution plan.
5. Build it into the scheduler.
6. Try it on a copy of a real crawl.

## Easy to get wrong

- Counting `small` or `parser` rows as changes.
- Taking a missing row for "no change".
- Making every page of a site due at the same moment.
- An interval that grows after an error or a block.
