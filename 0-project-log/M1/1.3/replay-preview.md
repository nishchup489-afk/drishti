# History 1.3 — Read saved pages again with today's parser

December 28, 2026 · Status: part 1 done, part 2 open.

## What was built

`drishti replay` reads saved originals again and shows what today's parser would change. It downloads nothing and saves nothing. [ADR-0063](../../../docs/document-writer/ADR-0063-preview-what-todays-parser-would-change.md) has the rules and the reasons.

1. With a URL, it compares one page and shows the difference like `drishti diff`. Without a URL, it reads every page and prints a summary. [Command](../../../crawler/monitor.py)
2. Each original takes the same way as a downloaded page, and the comparison is the one that the writer uses. [Replay](../../../crawler/replay.py)
3. Pages that cannot be replayed are counted by reason, and one bad page does not stop the others.
4. Feeds, sitemaps and API answers are skipped and counted.
5. `--cores` sets how many processor cores read all pages. Without it, half of them are used, but at most 16. [Processes](../../../crawler/_worker_processes.py)

The [execution plan](execplan-replay-preview.md) has the steps and decisions.

## What is open

Part 2 adds `--apply`, which saves changed text as a new version, and an `extractor_version` column on `document`.

## Measured result

3,000 generated pages like those of a documentation site, 300 KB on average, on a processor with 20 cores:

| Cores | Pages per second | Compared with one core | Memory of all processes that read pages |
| --- | --- | --- | --- |
| 1 | 4.2 | 1 | 0.2 GB |
| 2 | 9.6 | 2.3 | 0.4 GB |
| 4 | 18.7 | 4.5 | 0.8 GB |
| 10 (the default here) | 36.4 | 8.7 | 1.9 GB |
| 20 | 54.4 | 13 | 3.7 GB |

The first version used one core. Its measurement of 53 pages per second was made with small, simple pages. Real ones take much longer, which is why `--cores` exists.

## Cases that needed care

- **The same body can come with new headers.** A server can add `X-Robots-Tag: noindex` or another charset to an unchanged page. The crawler parsed it again then, so the replay takes the headers from that visit and the body from the older one.
- **Two addresses can be one page.** Only the address that wrote the saved text is compared. The other one is counted as "not compared".
- **The newest visit can find no text in a page that has some saved**, for example after a new layout. The preview first counted such a page as a change, even if today's parser found the saved text again. A test now compares the preview with the real writer for many histories. It found the same mistake for a page with two addresses, and for a new canonical URL that already has the same text.
- **An address can bring another page than before.** The page it brought first keeps its text but has no original of its own. This is counted, too.
- **A page can have no text to save**, for example because of `noindex`. It is counted apart from "same text".
- **A noise line is a real difference here.** The original is the same, so a changed date line comes from the parser. Nothing is hidden.
- **Ctrl+C reaches every process of a terminal.** Without care, each one prints an error. The others now never see it, and the first one ends them.
- **A killed command left its processes behind.** Each one now watches the first and ends with it.
- **Windows does not wake a waiting program for Ctrl+C.** The command looks up five times per second.
- **Pages are crawled while the replay runs.** After reading, the pages are looked up again, and changed ones are read again.
