# History 1.3 — Save what today's parser reads

December 28, 2026 · Status: done.

## What was built

`drishti replay --apply` saves the texts that the [preview](replay-preview.md) shows. It downloads nothing. [ADR-0064](../../../docs/document-writer/ADR-0064-save-replayed-text-only-for-parser-changes.md) has the rules and the reasons.

1. A text is saved only if a newer parser is the only reason for the difference. Everything else is counted with its reason and left to the next crawl. [Replay](../../../crawler/replay.py)
2. A new text becomes a new version with the mark `replayed`, and the indexer picks up the page. The older versions stay. [Writer](../../../crawler/writer/documents.py)
3. If the text is the same, only the proof is saved: `confirmed_extractor_version` of the newest version.
4. `drishti versions` marks these versions, `drishti diff` says that the page is the same, and `drishti changes` only counts them.
5. Pages are saved in small groups under the locks of the crawler, and compared again there.

The [execution plan](execplan-replay-save.md) has the steps and decisions.

## Measured result

3,000 generated pages like those of a documentation site, 308 KB on average, with the default of 10 cores on a processor with 20:

| Run | Time | Pages per second | Processor time of the first process |
| --- | --- | --- | --- |
| Preview, every text differs | 91 s | 33 | 5% of one core |
| `--apply`, every text differs | 93 s | 32 | 15% of one core |
| `--apply` again, nothing to save | 94 s | 32 | 5% of one core |
| `--apply`, every text is the same | 94 s | 32 | 8% of one core |

Saving costs almost nothing next to parsing. The first process needs a little more memory, 0.13 GB instead of 0.12. 3,000 new versions made the table 70 MB larger.

## Cases that needed care

- **The same text needs a second number.** The first idea was to raise `extractor_version` of a version that today's parser confirms. An earlier real change of that page would then look like a change of the parser. So the proof has its own column.
- **The same parser version with another text is not saved.** It means that the parser changed without a new number, or that something is wrong. The output says so.
- **A crawler can save the page between reading and saving.** The replay waits for its lock, compares again, and reads the page again if it moved.
- **An indexer can hold the document at that moment.** The new `updated_at` is the time after the wait, not before it. Otherwise the indexer could miss the change.
- **An old crawler brings the old text back.** The command cannot see that, so all crawlers must be restarted first.
