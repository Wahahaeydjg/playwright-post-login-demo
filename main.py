"""
Playwright post-login automation demo.

What it does
------------
1. Logs in once.
2. Visits every page listed in config.json, clicks the required links and
   processes each page.
3. Records every page as success / failed in results.csv (stored locally).
4. Survives problems: timeouts are retried, and if the browser crashes or the
   session is lost, it restarts the browser, logs in again and continues with
   the next page instead of stopping.
5. Resumable: pages already marked "success" are skipped on the next run.

Run from Windows CMD:
    pip install -r requirements.txt
    python main.py

Options:
    --fresh            ignore previous results and process every page again
    --headed           show the browser window
    --simulate-crash   kill the browser once mid-run to demonstrate recovery
"""

import argparse
import csv
import json
import logging
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
RESULTS_FILE = BASE_DIR / "results.csv"
LOG_FILE = BASE_DIR / "run.log"
RESULT_COLUMNS = ["timestamp", "page", "status", "attempts", "detail"]

# All selectors live in one place. In a client project the existing selectors
# are kept here exactly as they are: no renaming, no restructuring.
SELECTORS = {
    "username": "#username",
    "password": "#password",
    "submit": "input[type='submit']",
    "logged_in_marker": "a[href='/logout']",
    "item": "div.quote",
    "item_text": "span.text",
    "item_detail_link": "a[href^='/author/']",
    "detail_page_marker": "h3.author-title",
}

log = logging.getLogger("automation")


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class PageCheckFailed(Exception):
    """The page loaded, but its content is not what we expected.
    Retrying will not help, so the page is recorded as failed right away."""


class SessionLost(Exception):
    """We are no longer logged in. Fixed by restarting and logging in again."""


class TooManyRestarts(Exception):
    """The browser keeps dying. Stop instead of looping forever."""


# --------------------------------------------------------------------------- #
# Setup helpers
# --------------------------------------------------------------------------- #
def setup_logging():
    # Windows consoles can't print every character; never crash on that.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    logfile = logging.FileHandler(LOG_FILE, encoding="utf-8")
    logfile.setFormatter(fmt)
    log.setLevel(logging.INFO)
    log.addHandler(console)
    log.addHandler(logfile)


def load_config():
    with open(CONFIG_FILE, encoding="utf-8") as f:
        return json.load(f)


def ensure_chromium_installed():
    """Download Chromium on first run, so `pip install -r requirements.txt`
    is the only manual setup step."""
    log.info("Chromium not found, installing it once (this takes a minute)...")
    subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)


# --------------------------------------------------------------------------- #
# Results file (success / fail list stored locally)
# --------------------------------------------------------------------------- #
def load_done_pages():
    """Pages whose latest recorded status is 'success'."""
    if not RESULTS_FILE.exists():
        return set()
    latest = {}
    with open(RESULTS_FILE, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            latest[row["page"]] = row["status"]
    return {page for page, status in latest.items() if status == "success"}


def record_result(page, status, attempts, detail):
    """Append one row and flush immediately, so nothing is lost if the
    script is interrupted."""
    is_new = not RESULTS_FILE.exists()
    # utf-8-sig adds a BOM so Excel shows special characters correctly.
    with open(RESULTS_FILE, "a", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_COLUMNS)
        if is_new:
            writer.writeheader()
        writer.writerow({
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "page": page,
            "status": status,
            "attempts": attempts,
            "detail": detail,
        })


# --------------------------------------------------------------------------- #
# Browser session: launch, login, restart
# --------------------------------------------------------------------------- #
class BrowserSession:
    def __init__(self, playwright, cfg, headless):
        self.pw = playwright
        self.cfg = cfg
        self.headless = headless
        self.browser = None
        self.page = None
        self.restarts = 0
        self.started_once = False

    def ensure(self):
        """Return a live, logged-in page, starting the browser if needed."""
        if self.page is None or self.browser is None or not self.browser.is_connected():
            self.restart()
        return self.page

    def restart(self):
        if self.started_once:
            self.restarts += 1
            if self.restarts > self.cfg["max_browser_restarts"]:
                raise TooManyRestarts(f"browser restarted {self.restarts - 1} times, giving up")
            log.warning("Restarting browser (restart %d)", self.restarts)
        self.close()
        self.started_once = True
        self.browser = self._launch()
        context = self.browser.new_context()
        context.set_default_timeout(self.cfg["page_timeout_ms"])
        self.page = context.new_page()
        self.login()

    def _launch(self):
        try:
            return self.pw.chromium.launch(headless=self.headless)
        except PlaywrightError as e:
            if "Executable doesn't exist" not in str(e):
                raise
            ensure_chromium_installed()
            return self.pw.chromium.launch(headless=self.headless)

    def login(self):
        page = self.page
        page.goto(self.cfg["base_url"] + self.cfg["login_path"])
        page.fill(SELECTORS["username"], self.cfg["username"])
        page.fill(SELECTORS["password"], self.cfg["password"])
        page.click(SELECTORS["submit"])
        page.wait_for_selector(SELECTORS["logged_in_marker"])
        log.info("Logged in")

    def kill(self):
        """Used by --simulate-crash: close the browser without warning."""
        log.warning(">>> Simulating a browser crash")
        self.browser.close()

    def close(self):
        try:
            if self.browser is not None and self.browser.is_connected():
                self.browser.close()
        except PlaywrightError:
            pass  # already dead, nothing to clean up
        self.browser = None
        self.page = None


# --------------------------------------------------------------------------- #
# The actual work done on each page
# --------------------------------------------------------------------------- #
def process_page(page, cfg, path):
    """Open one page, check we are still logged in, read its items, click
    through to the first detail link and come back.
    Returns a short summary string for the results file."""
    page.goto(cfg["base_url"] + path)

    if page.locator(SELECTORS["logged_in_marker"]).count() == 0:
        raise SessionLost("not logged in anymore")

    items = page.locator(SELECTORS["item"])
    count = items.count()
    if count == 0:
        raise PageCheckFailed("no items found on page")

    first_text = items.first.locator(SELECTORS["item_text"]).inner_text()

    # Click a link on the page and verify where it leads.
    items.first.locator(SELECTORS["item_detail_link"]).click()
    page.wait_for_selector(SELECTORS["detail_page_marker"])
    detail_title = page.locator(SELECTORS["detail_page_marker"]).inner_text().strip()
    page.go_back()

    return f"{count} items; first: {first_text[:40]}...; clicked through to: {detail_title}"


def run_page(session, cfg, path):
    """Process one page with retries and crash recovery.
    Returns (status, attempts, detail)."""
    max_attempts = cfg["max_retries_per_page"] + 1
    last_error = ""

    for attempt in range(1, max_attempts + 1):
        try:
            page = session.ensure()
            return "success", attempt, process_page(page, cfg, path)

        except PageCheckFailed as e:
            return "failed", attempt, str(e)

        except SessionLost as e:
            last_error = str(e)
            log.warning("%s: %s, logging in again", path, e)
            session.close()  # next attempt starts a fresh browser and logs in

        except PlaywrightTimeout as e:
            last_error = f"timeout: {str(e).splitlines()[0]}"
            log.warning("%s: timeout (attempt %d/%d)", path, attempt, max_attempts)

        except PlaywrightError as e:
            # Browser crashed, tab closed, navigation broke, etc.
            last_error = f"browser error: {str(e).splitlines()[0]}"
            log.warning("%s: browser error (attempt %d/%d), restarting", path, attempt, max_attempts)
            session.close()

    return "failed", max_attempts, last_error


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def parse_args():
    parser = argparse.ArgumentParser(description="Playwright post-login automation demo")
    parser.add_argument("--fresh", action="store_true", help="ignore previous results")
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    parser.add_argument("--simulate-crash", action="store_true",
                        help="kill the browser once mid-run to show recovery")
    return parser.parse_args()


def main():
    args = parse_args()
    setup_logging()
    cfg = load_config()

    if args.fresh and RESULTS_FILE.exists():
        RESULTS_FILE.unlink()

    done = load_done_pages()
    pending = [p for p in cfg["pages"] if p not in done]
    log.info("%d pages total, %d already done, %d to process",
             len(cfg["pages"]), len(done), len(pending))

    summary = {"success": [], "failed": []}
    crashed_once = False

    with sync_playwright() as pw:
        session = BrowserSession(pw, cfg, headless=not args.headed)
        try:
            for index, path in enumerate(pending, start=1):
                status, attempts, detail = run_page(session, cfg, path)
                record_result(path, status, attempts, detail)
                summary[status].append(path)
                log.info("[%d/%d] %-7s %s  (%s)", index, len(pending), status.upper(), path, detail)

                if args.simulate_crash and not crashed_once and index == 2:
                    crashed_once = True
                    session.kill()

        except TooManyRestarts as e:
            log.error("Stopping: %s", e)
        except KeyboardInterrupt:
            log.warning("Stopped by user. Progress is saved; run again to resume.")
        finally:
            session.close()

    log.info("Done. %d success, %d failed. Results: %s",
             len(summary["success"]), len(summary["failed"]), RESULTS_FILE.name)
    for path in summary["failed"]:
        log.info("  failed: %s", path)


if __name__ == "__main__":
    main()
