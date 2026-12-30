# Exit gate: every feature

A feature is done when every line here and every line in the root [exitgate.md](../exitgate.md) is true. Do not tick this file. It is the same list for each feature.

## Works

- The "Done when" line of the feature in [CHECKLIST.md](../CHECKLIST.md) is shown with a test or a command.
- It survives a kill in the middle, and two runs at the same time.
- It was tried on real pages.
- Its speed was measured against the version before it.

## Checks

- All tests pass, and a skipped database test does not count as passed.
- `poetry run ruff check .` is clean.
- `poetry run pyright crawler indexer db core config` shows no more errors than before.
- A migration was tested up, down and up again, and on a database that already has data.
- All checks on GitHub are green.

## Safe

- No version and no newest original is lost.
- robots.txt, the pause between requests to one site, and the block of private addresses still hold.
- No secrets, cookies or full pages in the logs or in the repository.

## Written down

- An ADR for each real decision, and an experiment record for each measurement.
- README, CHECKLIST and the project log say what is true now.
- The upgrade steps are clear, and it is written down what was not tested.
