# Skill: 1.6 Adaptive recrawl

The current feature. How we build every feature is in [universal/skill.md](universal/skill.md), and the whole plan is in [universal/1.6_plan.md](universal/1.6_plan.md).

## Know this first

- **Change rate:** how often a page changes, for example once in 10 days.
- **We only see changes when we look.** Five changes between two visits look like one, so a page that changes often seems calmer than it is.
- **The trade-off:** more visits find changes sooner, but cost bandwidth and load on the site.
- **Two ways, and we use both:** make the interval shorter or longer step by step, and later compute it from an estimated change rate.

## Read before coding

- [ADR-0066](docs/document-writer/ADR-0066-one-row-for-each-change.md): the `change` table and its four kinds
- [EXP-0014](docs/document-writer/EXP-0014-noise-rules-on-real-pages.md): which noise still counts as a change
- [ADR-0059](docs/fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md): the full download after 15 days
- [Scheduler and leases](docs/scheduler-and-leases/overview.md): how addresses are chosen, and the rules to keep

## Order of work

One pull request each. Details are in [the plan](universal/1.6_plan.md#order-of-work).

1. Simulation: fixed interval, step rule, and step rule with the estimate
2. Counters and step rule
3. Rotating ads
4. Estimate, if the simulation is for it
5. Sitemap dates

The second step needs an ADR and an execution plan, because it changes the database.

## Easy to get wrong

- Counting `small` or `parser` rows, or a rotating ad, as changes.
- Taking a missing row for "no change".
- Counting a change twice, or counting changes from before the upgrade.
- Making every page of a site due at the same moment.
- An interval that grows after an error or a block.
- Trusting a sitemap date that says nothing changed.
