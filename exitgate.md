# Exit gate: 1.6 Adaptive recrawl

The current feature is done when every box here is ticked and [universal/exitgate.md](universal/exitgate.md) holds.

## Decided

- [ ] The six questions in [mission.md](mission.md#to-decide-together) have answers
- [ ] An ADR explains the rule, its limits and the other options

## Proven in the simulation

- [ ] Finds at least as many changes as the fixed interval
- [ ] Needs fewer visits than the fixed interval
- [ ] Tried with pages that never change, change rarely, change daily, change in bursts, and only have rotating ads
- [ ] The numbers are published in an experiment record

## Works in the crawler

- [ ] A real change makes the interval shorter, and no change makes it longer
- [ ] The interval never leaves its minimum and maximum
- [ ] The limits of a single site win over the general ones
- [ ] `small` and `parser` changes do not make visits more frequent
- [ ] A `304` answer counts as a check without a change
- [ ] Errors, blocks and `Retry-After` still follow their own rules
- [ ] Without a running indexer, no page is treated as unchanged by mistake
- [ ] Saving a page is not slower than before

## Upgrade

- [ ] A database from 0.2.0 upgrades, and its pages do not all become due at once

## Closed

- [ ] The formula and the trade-off are described in `docs/scheduler-and-leases/`
- [ ] 1.6 is ticked in [CHECKLIST.md](CHECKLIST.md#16-adaptive-recrawl)
