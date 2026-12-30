# Mission: Drishti

True for every feature. The mission of the current feature is in [mission.md](../mission.md).

Drishti is a polite web crawler that remembers. It keeps every version of a page and says what changed, and when.

It is for one person or a small team that crawls a chosen part of the web well: thousands of sites and millions of pages, not billions.

## What comes first

1. **Never lose data.** Every version of a text is kept forever, and the newest original of a page is never deleted.
2. **Fresh data before saved bandwidth.** A page is downloaded in full if the last full download is 15 days old.
3. **Speed** is the main goal of 2.0, as long as 1 and 2 hold.
4. **If a rule is not sure, show the change.** Hiding a real change is worse than showing noise.

## What Drishti does not do

- Get around blocks: no fake fingerprints, CAPTCHA solving or residential proxies. A block is recorded, and Drishti backs off.
- Crawl behind a login or a paywall, or crawl social platforms.
- Crawl the whole web.
- Add settings or modes that no real crawl needs yet.
