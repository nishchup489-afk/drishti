# Mission: 1.6 Adaptive recrawl

The current feature. The mission of Drishti is in [universal/mission.md](universal/mission.md), the long version is in [universal/1.6_mission.md](universal/1.6_mission.md), the plan is in [universal/1.6_plan.md](universal/1.6_plan.md), and the tasks are in [CHECKLIST.md](CHECKLIST.md#16-adaptive-recrawl).

**Drishti learns how often each page really changes, and visits it that often.**

## Why

Today every page of a site has the same fixed interval, `crawl_interval_seconds`. For most sites that is 1 day or 30 days. With 30 days, a change can be seen a month late. With 1 day, a page that never changes is visited 365 times a year for nothing.

## Goal

Find clearly more changes than a fixed interval with the same number of visits, and need no more visits in total than today.

## In

- A step rule for every page.
- Sitemap dates, so that a page is visited soon after its site says that it changed.
- Places that change on each visit, such as ads, cause at most one visit a day.
- An estimate for pages with enough data.
- Limits for all pages (6 hours to 30 days) and own limits for a site.
- A simulation that compares the new schedule with the fixed one.

Sitemap dates, rotating places and the estimate are left out if they fail their tests.

## Out

- A visit budget. It is in Phase 3 of the checklist.
- Job files (1.7) and plugins (1.8).
- Machine learning, and anything that needs a new service.

## Decided

| Question | Answer |
| --- | --- |
| Rule | Half the interval after a real change, one and a half times after none. The estimate takes over with enough data, if it is better |
| Limits | 6 hours to 30 days |
| Rotating ads | They count, but cause at most one visit a day |
| `unsure` changes | The interval stays |
| No row in the `change` table yet | The interval stays, and the page waits for the answer |
| New pages | Start with the interval of their site |
