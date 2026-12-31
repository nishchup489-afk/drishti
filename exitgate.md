# Exit gate: 1.6 Adaptive recrawl

The current feature is done when every box here is ticked and [universal/exitgate.md](universal/exitgate.md) holds. How each box is proven is in [universal/1.6_exitgate.md](universal/1.6_exitgate.md).

## Decided

- [x] The questions about the rule, limits, ads, `unsure` changes, missing rows and new pages have answers
- [ ] An ADR explains the rule, its limits and the other options

## Proven in the simulation

- [ ] At least 25% more changes than a fixed interval with the same number of visits
- [ ] The whole mix of sites: more changes than today, and not more visits
- [ ] Sites with 1 day today: at least 95% of the changes, with at most half the visits
- [ ] Sites with 21 days or more today: more changes, a shorter delay, and the extra visits are reported
- [ ] Every kind of page is reported, also those that get worse
- [ ] The numbers are published in an experiment record

## Step rule

- [ ] A real change makes the interval shorter, and no change makes it longer
- [ ] A `304` answer and a `small` change count as "no change", and `parser` rows do not count at all
- [ ] The interval and the random shift stay between the limits, and the limits of a site win
- [ ] Errors, blocks and `Retry-After` still follow the retry timer

## Answers of the indexer

- [ ] One change counts once, also after a kill, with two indexers and with new noise rules
- [ ] A late answer is not lost, and does not touch a retry or a page that is being crawled
- [ ] Without a running indexer, no new text is treated as unchanged

## Sitemap dates

- [ ] `lastmod` is read, and broken or future dates are ignored
- [ ] Measured on real sites how often the dates are right
- [ ] Used, or left out because they are not right often enough
- [ ] If used: only earlier visits, each date once, no rush, and trust can be lost and won back

## Rotating places and estimate

- [ ] Rotating places are in and pass their tests, also with prices and stock levels, or they are left out
- [ ] The estimate is in and better at the same number of visits, or it is left out

## Speed and upgrade

- [ ] No page waits forever if a site has more due pages than its pause allows
- [ ] Saving a page is not slower than before
- [ ] A database from 0.2.0 upgrades, and its pages do not all become due at once

## Closed

- [ ] The formula and the trade-off are described in `docs/scheduler-and-leases/`
- [ ] 1.6 is ticked in [CHECKLIST.md](CHECKLIST.md#16-adaptive-recrawl)
