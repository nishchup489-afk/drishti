# Exit gate: 1.6 Adaptive recrawl

The current feature is done when every box here is ticked and [universal/exitgate.md](universal/exitgate.md) holds. How each box is proven is in [universal/1.6_exitgate.md](universal/1.6_exitgate.md).

## Decided

- [x] The questions about the rule, limits, ads, `unsure` changes, missing rows and new pages have answers
- [ ] An ADR explains the rule, its limits and the other options

## Proven in the simulation

- [ ] Finds at least as many changes as the fixed interval
- [ ] Needs fewer visits than the fixed interval
- [ ] Tried with pages that never change, change rarely, change daily, change in bursts, change their habits, and only have rotating ads
- [ ] The estimate is better than the step rule alone, or it is left out
- [ ] The numbers are published in an experiment record

## Step rule and estimate

- [ ] A real change makes the interval shorter, and no change makes it longer
- [ ] A `304` answer and a `small` change count as "no change", and `parser` rows do not count at all
- [ ] The interval stays between its limits, and the limits of a site win over the general ones
- [ ] Errors, blocks and `Retry-After` still follow the retry timer
- [ ] Without a running indexer, no page is treated as unchanged by mistake
- [ ] One change counts once, also after a kill and with two indexers

## Rotating ads

- [ ] An ad that changes on each visit does not make visits more frequent
- [ ] `drishti changes` still shows it

## Sitemap dates

- [ ] `lastmod` is read, and broken or future dates are ignored
- [ ] A newer date makes the visit earlier, and no date makes it later
- [ ] The dates of a site that are often wrong are ignored
- [ ] A sitemap that puts a new date on all pages does not cause a rush on the site
- [ ] Measured on real sites how often the dates are right

## Speed and upgrade

- [ ] Saving a page is not slower than before
- [ ] A database from 0.2.0 upgrades, and its pages do not all become due at once

## Closed

- [ ] The formula and the trade-off are described in `docs/scheduler-and-leases/`
- [ ] 1.6 is ticked in [CHECKLIST.md](CHECKLIST.md#16-adaptive-recrawl)
