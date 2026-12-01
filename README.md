# Playwright Post-Login Automation (Python)

A small, robust browser-automation template:

- **Logs in once**, then processes a list of pages: opens each page, reads its content, clicks through a link and comes back.
- **Records every page as success / failed** in a local `results.csv` (timestamp, attempts, error detail).
- **Recovers from problems instead of stopping**:
  - timeouts are retried (configurable),
  - if the browser crashes or closes, it is restarted, the script logs in again and continues,
  - if the session is lost (logged out), it logs in again.
- **Resumable**: pages already marked `success` are skipped on the next run.
- **One command on Windows CMD**. Chromium is downloaded automatically on first run.
- All selectors are kept in one `SELECTORS` dictionary, so existing selectors stay exactly as they are.

The demo targets [quotes.toscrape.com](https://quotes.toscrape.com), a public sandbox site made for scraping practice (any username/password works).

## Run

```
pip install -r requirements.txt
python main.py
```

Options:

| Flag | What it does |
|---|---|
| `--headed` | show the browser window |
| `--fresh` | ignore previous results and process every page again |
| `--simulate-crash` | kill the browser once mid-run to demonstrate automatic recovery |

## Example output

```
python main.py --fresh --simulate-crash
INFO    8 pages total, 0 already done, 8 to process
INFO    Logged in
INFO    [1/8] SUCCESS /page/1/  (10 items; first: ...; clicked through to: Albert Einstein)
INFO    [2/8] SUCCESS /page/2/  (...)
WARNING >>> Simulating a browser crash
WARNING Restarting browser (restart 1)
INFO    Logged in
INFO    [3/8] SUCCESS /page/3/  (...)
...
INFO    [6/8] FAILED  /page/999/  (no items found on page)
...
INFO    Done. 7 success, 1 failed. Results: results.csv
```

`/page/999/` is included on purpose to show how a failed page is recorded.

## Files

| File | Purpose |
|---|---|
| `main.py` | the automation (commented) |
| `config.json` | site URL, login, list of pages, timeouts, retry limits |
| `results.csv` | success / fail list, written as the script runs |
| `run.log` | full log of each run |

## Adapting to another site

1. Put the site URL, login path and page list in `config.json`.
2. Put the site's selectors in `SELECTORS` in `main.py`.
3. Change `process_page()` to do the clicks and checks that site needs.
