# Drishti documentation

Each area below has an overview with its purpose, its rules and a list of its records. Start there.

## Find by question

| Question | Go to |
| --- | --- |
| How do I install and run Drishti? | [Getting started](../README.md#getting-started) |
| Which crawl mode should I use? | [Recommended settings](../config/docs/recommended_settings.md) |
| How do I watch a running crawl? | [Terminal monitor](monitoring-and-telemetry/terminal-monitor.md) |
| Where are the logs, and how do I stop the crawler? | [Crawler logs and shutdown](worker-runtime/ADR-0057-per-process-crawler-logs.md) |
| Why was a page not fetched? | [Robots and politeness](robots-and-politeness/overview.md), [URL safety](url-safety/overview.md), [crawl scope](url-frontier/overview.md) |
| Which page is crawled next, and when is a failed page retried? | [Scheduler and leases](scheduler-and-leases/overview.md) |
| What happens when a page has not changed? | [Fetcher](fetcher/overview.md) |
| What is stored for a page? | [Document persistence](document-writer/overview.md) |
| How do I see the original response of a page? | [Show a stored page](../README.md#show-a-stored-page) |
| How do I see the older versions of a page? | [List the versions of a page](../README.md#list-the-versions-of-a-page) |
| How do I see what changed on a page? | [Show what changed on a page](../README.md#show-what-changed-on-a-page) |
| What happens after a crash or a database restart? | [Worker lifecycle and recovery](worker-runtime/overview.md) |
| What is done and what comes next? | [Checklist](../CHECKLIST.md) |

## Areas, in the order a page passes through them

| Step | Area | Covers |
| --- | --- | --- |
| 1 | [Seeds and discovery](seed-and-discovery/overview.md) | Approved sources and first URLs |
| 2 | [URL frontier](url-frontier/overview.md) | URL identity, duplicates, depth and page limits |
| 3 | [Scheduler and leases](scheduler-and-leases/overview.md) | Which page is claimed next, retries |
| 4 | [URL safety](url-safety/overview.md) | Allowed hosts, private addresses, redirects |
| 5 | [Robots and politeness](robots-and-politeness/overview.md) | `robots.txt` and the pace per host |
| 6 | [Fetcher](fetcher/overview.md) | HTTP requests, size limits, unchanged pages |
| 7 | [Parser](parser/overview.md) | HTML, sitemaps, feeds and JSON |
| 8 | [Content processing](content-processing/overview.md) | Clean text, classification, fingerprints |
| 9 | [Document persistence](document-writer/overview.md) | What is saved, page versions, removed pages |

Two areas cover the whole path: [worker lifecycle and recovery](worker-runtime/overview.md) and [monitoring and telemetry](monitoring-and-telemetry/overview.md).

The indexer is a separate program with [its own guide](../indexer/README.md).

## Kinds of records

| Prefix | Meaning |
| --- | --- |
| `ADR` | A decision: what was chosen, what was rejected, and why |
| `INC` | An incident: what broke, the cause and the fix |
| `EXP` | An experiment: the question, the method and the measured result |

The [project log](../0-project-log/index.md) lists every page and the notes for each checklist item.

## Before you change something

1. Read the area's overview, especially "Rules for future changes".
2. Read [AGENTS.md](../AGENTS.md) for code, test and documentation rules.
3. Start a new record from a [template](../0-project-log/_templates), and add it to the area's overview.
