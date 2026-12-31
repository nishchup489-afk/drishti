# Mission: 1.6 Adaptive recrawl

The current feature. The mission of Drishti is in [universal/mission.md](universal/mission.md), and the tasks are in [CHECKLIST.md](CHECKLIST.md#16-adaptive-recrawl).

**Visit pages that change often more often, and pages that never change rarely.**

## Why

Today every page of a site has the same fixed interval, `crawl_interval_seconds`. For most sites that is 1 day or 30 days. With 30 days, a change can be seen a month late. With 1 day, a page that never changes is visited 365 times a year for nothing.

## Goal

Find at least as many changes as today, with fewer visits.

## In

- Count checks and real changes for each address.
- A shorter interval after a real change and a longer one after no change, between a minimum and a maximum.
- Own limits for a site, for example at least 6 hours for price pages.
- A simulation that compares the new schedule with the fixed one.

## Out

- Job files (1.7) and plugins (1.8).
- Machine learning, and anything that needs a new service.

## To decide together

1. **Rotating ads.** On a Swift article, only the sponsor text changed, and Drishti counted it as a real change. How do we stop ads from causing more visits?
2. **The rule.** A simple one, such as half the interval after a change and one and a half times after none, or an estimated change rate?
3. **The limits.** What are the shortest and the longest interval if a site sets none?
4. **`unsure` changes.** Do they count, or are they ignored? So far, only `real` is meant to count.
5. **No row yet.** The indexer fills the `change` table. What happens to the schedule if it is not running? A missing row must not mean "no change".
6. **New pages.** Which interval do they start with?
