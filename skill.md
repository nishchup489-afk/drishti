# Skill: 1.6 Adaptive recrawl

The current feature. How we build every feature is in [universal/skill.md](universal/skill.md), and the whole plan is in [universal/1.6_plan.md](universal/1.6_plan.md).

## Know this first

- **Change rate:** how often a page changes, for example once in 10 days.
- **We only see changes when we look.** Five changes between two visits look like one, so a page that changes often seems calmer than it is.
- **The trade-off:** more visits find changes sooner, but cost bandwidth and load on the site.
- **Two ways:** make the interval shorter or longer step by step, or compute it from an estimated change rate. We start with the first, and add the second only if it is better.
- **Compare at the same number of visits.** Who visits more often always finds more.

## Read before coding

- [ADR-0066](docs/document-writer/ADR-0066-one-row-for-each-change.md): the `change` table and its four kinds
- [EXP-0014](docs/document-writer/EXP-0014-noise-rules-on-real-pages.md): which noise still counts as a change
- [ADR-0059](docs/fetcher/ADR-0059-verify-unchanged-answers-with-full-downloads.md): the full download after 15 days
- [Scheduler and leases](docs/scheduler-and-leases/overview.md): how addresses are chosen, and the rules to keep

## Order of work

One pull request each. Details are in [the plan](universal/1.6_plan.md#order-of-work).

1. Simulation
2. Step rule, with the answers of the indexer
3. Read sitemap dates, and measure them on real sites
4. Use sitemap dates, if they are right often enough
5. Rotating places, if they pass their tests
6. Estimate, if it is better
7. Final check

The second step needs an ADR and an execution plan, because it changes the database.

## Easy to get wrong

- Counting `small` or `parser` rows as changes.
- Calling something an ad only because it changes in the same place. A price does that too.
- Computing a change rate without the time between the visits.
- Setting the interval before it is known if the text is new.
- Losing or repeating an answer of the indexer that comes late.
- Taking a missing row for "no change".
- Counting a change twice, or counting changes from before the upgrade.
- Making every page of a site due at the same moment.
- An interval that grows after an error or a block.
- Trusting a sitemap date that says nothing changed.
