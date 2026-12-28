# Example pages for `drishti diff`

Each folder in `examples/` is one test. It holds a page before a change, the same page after it, and what `drishti diff` should show.

| File | Content |
| --- | --- |
| `before.html` | The old page |
| `after.html` | The new page |
| `expected.txt` | The output of `drishti diff`, without the URL and the two dates at the top |

## Run them

```powershell
poetry run pytest tests/crawler/page_diff/test_examples.py -q
```

No database is needed.

## Add a pair

1. Make a new folder in `examples/`, for example `examples/my-price-page/`.
2. Save the two pages in it as `before.html` and `after.html`, in UTF-8. Small pages are easier to read. In a page you copied from a site, replace names and addresses with `example.com`.
3. Write `expected.txt`. For one changed line it looks like this:

   ```text
   Text, under "Free plan"
   - The free plan allows 100 requests.
   + The free plan allows 200 requests.
   ```

   If only noise changed, it looks like this:

   ```text
   No real changes.
   1 small change hidden: last updated date. Add --all to see it.
   ```

4. Run the command above. You do not need to change any Python.

You can also leave out `expected.txt`. The test then fails and prints what Drishti shows. Read it carefully. If it is right, save it as `expected.txt`. If it is wrong, write what it should say, and the test fails until the rules are better.

## Names of the folders

| Begins with | Meaning |
| --- | --- |
| `real-` | A real change that must be shown |
| `noise-` | A change that must be hidden |
| `lookalike-` | Looks like noise but must be shown |
| `mixed-` | Noise and a real change together |

The names only help the reader. Any name works.
