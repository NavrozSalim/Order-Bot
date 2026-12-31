"""Get tracking on a one-click US buying laptop: read the tracking number, carrier and arrival day of orders this laptop bought.

    python run_tracking.py --orders orders.xlsx --accounts-file accounts.json --account "AMH Amazon" --output-dir out

It works in the browser the orders were bought in, so nobody signs in again. It only opens orders and their tracking
pages: nothing is bought or changed. The web app hands out one small job at a time, after every order that waits to be
bought.

Exit codes as for a purchase: 0 finished, 1 stopped (the shop wants a person), 2 file or account refused, 3 the browser
did not start, 4 unexpected error. Result: tracking-done.xlsx (one row per package), saved after every order.
"""
import argparse
import logging
import os
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import openpyxl

from . import attention
from .browser import BrowserSession, find_account, load_accounts
from .errors import BrowserStartError, PreflightError
from .mapping import REGIONS
from .pipeline import _setup_logging, _where

log = logging.getLogger("orderbot")

# ``arrival``: the shop's own words ("Arriving tomorrow"); ``read_at`` (UTC) says which day "tomorrow" is.
COLUMNS = ["order_ref", "invoice", "vendor_order_number", "status", "tracking_number", "carrier", "ship_name", "name_ok",
           "error", "arrival", "read_at"]
SAVE_TRIES, SAVE_WAIT_S = 40, 0.5
# Orders wait to be bought while this runs, often with nobody at the laptop: a sign-in or captcha gets less time here.
HUMAN_MINUTES = 3


def readers():
    from vendors.tracking_amazon import AmazonTracking
    from vendors.tracking_ebay import EbayTracking

    return {"amazon": AmazonTracking, "ebay": EbayTracking}


def read_orders(path):
    """The web app's orders file: [{order_ref, invoice, vendor, vendor_order_number, customer_name}]."""
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:
        raise PreflightError(f"the orders file could not be opened: {type(e).__name__}: {e}") from None
    try:
        rows = list(wb.worksheets[0].iter_rows(values_only=True))
    finally:
        wb.close()
    header = [str(c or "").strip() for c in (rows[0] if rows else ())]
    missing = [c for c in ("order_ref", "vendor_order_number") if c not in header]
    if missing:
        raise PreflightError(f"the orders file has no column {', '.join(missing)}")
    found = [{h: "" if v is None else str(v).strip() for h, v in zip(header, row)} for row in rows[1:]]
    return [order for order in found if order["order_ref"]]


def split_numbers(raw):
    return [n.strip() for n in str(raw or "").replace(";", ",").split(",") if n.strip()]


class ResultFile:
    """Saved after every order, so the web app gets what was read even when the run stops."""

    def __init__(self, path, sleep=time.sleep):
        self.path, self.rows, self.sleep = Path(path), [], sleep

    def add(self, order, number, found):
        self.rows.append({**found, "order_ref": order["order_ref"], "invoice": order.get("invoice", ""),
                          "vendor_order_number": number, "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})

    def save(self):
        wb = openpyxl.Workbook()
        wb.active.append(COLUMNS)
        for r in self.rows:
            wb.active.append([str(r.get(c) or "") for c in COLUMNS])
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp.xlsx")
        wb.save(tmp)
        for _ in range(SAVE_TRIES):     # the agent can be reading the file for a moment (Windows refuses to replace it)
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                self.sleep(SAVE_WAIT_S)
        log.warning("%s was busy and is not saved; it is saved again after the next order", self.path.name)


def read_all(orders, reader, page, results):
    """Every order, one after the other. Returns why it stopped early ('' = it did not)."""
    from vendors.base import ChallengeError, pause

    stopped = ""
    for i, order in enumerate(orders, 1):
        numbers = split_numbers(order["vendor_order_number"])
        if not stopped:
            log.info("---- order %d of %d: %s (vendor order %s)", i, len(orders), order.get("invoice") or "?",
                     ", ".join(numbers) or "none")
        if not numbers:
            results.add(order, "", {"status": "error", "error": "no vendor order number"})
        for number in numbers:
            found = [{"status": "error", "error": stopped}]
            if not stopped:
                try:
                    found = reader.read_order(page, number, order.get("customer_name", ""))
                    pause(page, 1500, 4000)
                except ChallengeError as e:
                    stopped = str(e)
                    log.info("STOPPED: %s", stopped)
                    found = [{"status": "error", "error": stopped}]
                except Exception as e:
                    if page.is_closed():
                        stopped = "the browser window was closed"
                        log.info("STOPPED: %s", stopped)
                    log.info("    FAILED reading order %s: %s: %s  [%s]", number, type(e).__name__, str(e)[:300], _where(e))
                    found = [{"status": "error", "error": f"order {number}: {type(e).__name__}: {str(e)[:200]}"}]
                for r in found:
                    log.info("order %s %s -> %s %s", order.get("invoice") or "?", number, r["status"].upper(),
                             " ".join(filter(None, (r.get("tracking_number"), r.get("carrier"), r.get("arrival"))))
                             or r.get("error", ""))
            for r in found:
                results.add(order, number, r)
        results.save()
    return stopped


def main(argv=None, *, session_factory=BrowserSession, vendor_factory=None):
    ap = argparse.ArgumentParser(prog="run_tracking.py", description="Read the tracking of orders that were bought (US)")
    for name in ("--orders", "--accounts-file", "--account", "--output-dir"):
        ap.add_argument(name, required=True)
    args = ap.parse_args(argv)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    _setup_logging(out / "tracking-log.txt")
    try:
        orders = read_orders(args.orders)
        account = find_account(load_accounts(args.accounts_file), args.account, REGIONS["us"])
        reader_class = readers().get(account.vendor)
        if reader_class is None:
            raise PreflightError(f"the bot does not read tracking of {account.vendor} orders")
    except (PreflightError, ValueError) as e:
        log.info("REJECTED: %s", e)
        return 2
    if vendor_factory is None:
        from vendors import make_vendor as vendor_factory
    log.info("GET TRACKING: %d order(s) of %s (%s); nothing is bought", len(orders), account.name, account.vendor)
    attention.limit_wait(HUMAN_MINUTES)
    results, stopped, code = ResultFile(out / "tracking-done.xlsx"), "", 0
    try:
        with session_factory(account) as session:
            page = session.new_page()
            try:
                stopped = read_all(orders, reader_class(vendor_factory(account)), page, results)
            finally:
                try:
                    page.close()
                except Exception:
                    pass
        code = 1 if stopped else 0
    except BrowserStartError as e:
        log.info("STOPPED: Chrome did not start: %s", e)
        code = 3
    except Exception as e:
        log.info("STOPPED: unexpected error %s: %s  [%s]", type(e).__name__, e, _where(e))
        log.info("%s", traceback.format_exc().rstrip())
        code = 4
    results.save()
    found = sum(r["status"] == "found" for r in results.rows)
    log.info("%d tracking number(s) read for %d order(s)%s", found, len(orders), f"; stopped: {stopped}" if stopped else "")
    return code
