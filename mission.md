# Mission: 1.6 Adaptive recrawl

The current feature. The mission of Drishti is in [universal/mission.md](universal/mission.md), the long version is in [universal/1.6_mission.md](universal/1.6_mission.md), the plan is in [universal/1.6_plan.md](universal/1.6_plan.md), and the tasks are in [CHECKLIST.md](CHECKLIST.md#16-adaptive-recrawl).

**Drishti learns how often each page really changes, and visits it that often.**

## Why

Today every page of a site has the same fixed interval, `crawl_interval_seconds`. For most sites that is 1 day or 30 days. With 30 days, a change can be seen a month late. With 1 day, a page that never changes is visited 365 times a year for nothing.

## Goal

Find at least as many changes as today, with fewer visits.

## In

- A step rule for every page, and an estimate for pages with enough data.
- Sitemap dates, so that a page is visited soon after its site says that it changed.
- Rotating ads do not cause more visits.
- Limits for all pages (6 hours to 30 days) and own limits for a site.
- A simulation that compares the new schedule with the fixed one.

## Out

- A visit budget. It is in Phase 3 of the checklist.
- Job files (1.7) and plugins (1.8).
- Machine learning, and anything that needs a new service.

## Decided

| Question | Answer |
| --- | --- |
| Rule | Half the interval after a real change, one and a half times after none. The estimate takes over with enough data |
| Limits | 6 hours to 30 days |
| Rotating ads | Do not count, but `drishti changes` shows them |
| `unsure` changes | The interval stays |
| No row in the `change` table | The interval stays |
| New pages | Start with the interval of their site |
