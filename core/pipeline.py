"""Orchestration: preflight (no browser) -> per-line processing -> done/remaining workbooks."""
import argparse
import logging
import re
import sys
import time
import traceback
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from . import results as R
from .browser import ROOT, BrowserSession, find_account, load_accounts
from .errors import BrowserStartError, DuplicateOrderError, PreflightError
from .mapping import REGIONS, load_mapping, sku_key
from .order_files import load_orders
from vendors.product_id import RIGHT

log = logging.getLogger("orderbot")


def parse_args(region_key, argv=None):
    ap = argparse.ArgumentParser(prog=f"run_{region_key}.py", description=f"{region_key.upper()} order bot (dry-run unless --place)")
    ap.add_argument("--marketplace", required=True, help="; ".join(REGIONS[region_key].marketplaces))
    ap.add_argument("--orders", required=True)
    ap.add_argument("--mapping", required=True)
    ap.add_argument("--account", required=True, help="purchase-account name from accounts.json (selects the vendor)")
    ap.add_argument("--place", action="store_true", help="really place the order (default: stop before the final click)")
    ap.add_argument("--lookup-orders", action="store_true",
                    help="buy nothing: find each line's order number in the vendor's order list (Recheck order ID)")
    ap.add_argument("--read-products", action="store_true",
                    help="buy nothing: open each product page and report its price and stock (the web app's "
                         "scraper could not read it)")
    ap.add_argument("--store-name", default="",
                    help="the web app store this run buys for: picks its card from agent.json \"store_cards\"")
    ap.add_argument("--accounts-file", default=str(ROOT / "accounts.json"))
    ap.add_argument("--output-dir", default=str(ROOT / "output"))
    return ap.parse_args(argv)


def _setup_logging(path):
    log.setLevel(logging.INFO)
    for h in list(log.handlers):
        log.removeHandler(h)
        h.close()
    fmt = logging.Formatter("%(asctime)s %(message)s")
    for h in (logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        log.addHandler(h)


def _slug(s):
    return re.sub(r"[^A-Za-z0-9_-]+", "_", s)[:60]


class _LazySession:
    """Chrome is only touched when the first line actually needs a browser."""

    def __init__(self, factory, account):
        self.factory, self.account, self.session = factory, account, None

    def get(self):
        if self.session is None:
            s = self.factory(self.account)
            self.session = s.__enter__()
        return self.session

    def close(self):
        if self.session is not None:
            self.session.__exit__(None, None, None)

    def restart(self):
        """Close Chrome and open it again on the same profile (the next get() starts it)."""
        try:
            self.close()
        except Exception:
            pass
        self.session = None


def _save_cookies(session):
    """Write the account's sign-in cookies to disk after each line so a crash later does not lose them."""
    try:
        session.save_cookies()
    except Exception:
        pass


class _Steps:
    """Says each step of a line on the agent's console and in the run log; remembers the step a failure was in."""

    def __init__(self, clock=time.monotonic):
        self.now = ""
        self.clock = clock
        self.start = self.last = clock()

    def __call__(self, what, detail=""):
        """Log the step with the seconds the previous step took and the line's time so far."""
        t = self.clock()
        took = f" (prev {t - self.last:.1f}s, total {t - self.start:.0f}s)" if self.now else ""
        self.now, self.last = what, t
        log.info("    %s%s%s", what, f": {detail}" if detail != "" else "", took)


def _shot(session, vendor, page, name):
    """A screenshot for the result file, never of a page the purchase card was typed into (Costway)."""
    if getattr(vendor, "card_on_page", False):
        log.info("      no screenshot: the card was typed on this page")
        return ""
    return session.screenshot(page, name)


def _where(e):
    """'vendors/amazon.py:512 in fill_shipping': the bot's own code line the error came from."""
    for fr in reversed(traceback.extract_tb(e.__traceback__)):
        f = fr.filename.replace("\\", "/")
        for part in ("/vendors/", "/core/"):
            if part in f:
                return f"{part[1:]}{f.split(part)[-1]}:{fr.lineno} in {fr.name}"
    return ""


def _failed(at, e):
    where = _where(e)
    log.info("    FAILED at step '%s': %s: %s%s", at.now or "start", type(e).__name__, str(e)[:500],
             f"  [{where}]" if where else "")


def _result(line, status, entry=None, stock="", number="", error="", shot="", delivery=None):
    res = R.LineResult(line.order_id, line.sku, line.buy_qty, entry.vendor if entry else "",
                       entry.url if entry else "", stock, status, number, error, shot)
    d = delivery or {}
    if d.get("date"):
        res.delivery_date = d["date"].isoformat()
        res.delivery_days = d.get("days", "")
    res.delivery_fee = "" if d.get("fee") is None else float(d["fee"])
    res.delivery_text = (d.get("text") or "")[:200]
    res.checkout_total = "" if d.get("checkout_total") is None else float(d["checkout_total"])
    res.paid_with = d.get("paid_with") or ""
    return res


def _profit_problem(entry, delivery):
    """Why the checkout total (items + delivery) breaks the mapping's Max Total, or ''."""
    if entry.max_total is None:
        return ""
    total = delivery.get("checkout_total")
    if total is None:
        return f"checkout Order Total not readable; not bought (Max Total {entry.max_total})"
    if total > entry.max_total:
        fee = delivery.get("fee")
        fee_txt = "FREE" if fee == 0 else (f"{fee}" if fee is not None else "not shown")
        return (f"checkout total {total} (delivery {fee_txt}) is above Max Total {entry.max_total}: "
                f"the order would make a loss; not bought")
    return ""


def process_lines(lines, mapping, account, vendor, store, place, lazy, lookup=False, read=False):
    """Each line on its own; with a vendor that buys a whole order in one cart (``multi_item_cart``), the lines
    of one marketplace order (same order id) are checked out together: one cart, one Place your order."""
    groups = (_groups(lines) if (getattr(vendor, "multi_item_cart", False) and not lookup and not read)
              else [[l] for l in lines])
    n = 0
    for group in groups:
        if len(group) > 1:
            log.info("---- lines %d-%d of %d: order %s, %d items in one cart", n + 1, n + len(group), len(lines),
                     group[0].order_id, len(group))
            began = time.monotonic()
            for res in _process_cart(group, mapping, account, vendor, store, place, lazy):
                store.record(res)
                log.info("order %s sku %s -> %s%s", res.order_id, res.sku, str(res.status).upper(),
                         f" ({res.error})" if res.error else "")
            store.flush(lines)
            log.info("order %s: cart took %.0fs", group[0].order_id, time.monotonic() - began)
            n += len(group)
            continue
        line = group[0]
        n += 1
        log.info("---- line %d of %d: order %s sku %s qty %s", n, len(lines), line.order_id, line.sku,
                 getattr(line, "buy_qty", ""))
        began = time.monotonic()
        res = (_lookup_with_restarts(line, mapping, vendor, lazy) if lookup
               else _read_with_restarts(line, mapping, vendor, lazy) if read
               else _process(line, mapping, account, vendor, store, place, lazy))
        store.record(res)
        store.flush(lines)
        log.info("order %s sku %s -> %s%s  [line took %.0fs]", line.order_id, line.sku, str(res.status).upper(),
                 f" ({res.error})" if res.error else "", time.monotonic() - began)


def _groups(lines):
    """Lines grouped by marketplace order id, in the order the orders first appear."""
    out = {}
    for l in lines:
        out.setdefault(str(l.order_id).strip(), []).append(l)
    return list(out.values())


def _lookup(line, mapping, vendor, lazy):
    """Recheck order ID: open the product (for its title), then find the order in the vendor's order list."""
    entry = mapping.get(sku_key(line.sku))
    if entry is None:
        return _result(line, R.UNMAPPED)
    at = _Steps()
    at("start Chrome")
    session = lazy.get()
    page = session.new_page()
    try:
        if getattr(vendor, "lookup_opens_product", True):
            at("open product", entry.url)
            vendor.open_product(page, entry.url)
        at("find the order in the vendor's order list")
        number = vendor.find_order_number(page, line)
        if number:
            return _result(line, R.ORDER_FOUND, entry, number=number)
        return _result(line, R.ORDER_NOT_FOUND, entry,
                       error="no matching order (product title and customer name) in the vendor's order list")
    except NotImplementedError:
        return _result(line, R.ORDER_NOT_FOUND, entry, error=f"Recheck order ID is not available for {entry.vendor}")
    except Exception as e:
        _failed(at, e)
        return _result(line, R.ORDER_NOT_FOUND, entry, error=f"{type(e).__name__}: {e}"[:300])
    finally:
        _save_cookies(session)
        try:
            page.close()
        except Exception:
            pass


def _postcode_step(at, vendor, page, line):
    """Stock, price and delivery on the product page for the customer's postcode, where the vendor sets it."""
    if getattr(vendor, "sets_postcode", True):
        at("set delivery postcode", getattr(line, "postcode", ""))
    else:
        at("read delivery message")
    vendor.set_delivery_postcode(page, line)


def _product_step(at, vendor, page, entry):
    """The page that opened must be the ordered product (Amazon US: its ASIN, eBay US: its item number)."""
    if not vendor.checks_product_id:
        return RIGHT
    at(f"check the {vendor.ID_NAME} on the page")
    return vendor.check_product(page, entry.url, entry.vendor_sku)


def _read_product(line, mapping, vendor, lazy):
    """Open the product in the purchase account's Chrome and report the price and stock it shows.

    Same page steps as a purchase up to "read price" (the product's ID, customer's postcode where it is set, variant,
    stock, price); nothing is added to the cart. The web app decides the order from this when its own scraper was
    refused, so the price of another product is never reported."""
    entry = mapping.get(sku_key(line.sku))
    if entry is None:
        return _result(line, R.UNMAPPED)
    at = _Steps()
    at("start Chrome")
    session = lazy.get()
    page = session.new_page()
    try:
        at("open product", entry.url)
        vendor.open_product(page, entry.url)
        problem = _product_step(at, vendor, page, entry).problem
        if problem:
            return _result(line, R.FAILED, entry, error=f"{problem}; its price was not used")
        _postcode_step(at, vendor, page, line)
        at("select variant", entry.vendor_sku or "-")
        vendor.select_variant(page, entry.vendor_sku)
        at("read stock")
        stock = vendor.read_stock(page)
        at("read price")
        price = vendor.read_price(page)
        log.info("      stock: %s, price: %s", stock, price)
        res = _result(line, R.PRODUCT_READ, entry, "" if stock is None else stock)
        res.vendor_price = "" if price is None else float(price)
        if price is None:
            res.error = "price not readable on the product page"
        elif stock is None:
            res.error = "page shows no stock number"
        return res
    except Exception as e:
        _failed(at, e)
        return _result(line, R.FAILED, entry, error=f"{type(e).__name__}: {e}"[:300])
    finally:
        _save_cookies(session)
        try:
            page.close()
        except Exception:
            pass


def _read_with_restarts(line, mapping, vendor, lazy):
    """A product read with the same Chrome restarts as a purchase when the shop's blocked page will not go away."""
    res = None
    for n in range(BROWSER_RESTARTS + 1):
        vendor.block_restarts_left = BROWSER_RESTARTS - n
        res = _read_product(line, mapping, vendor, lazy)
        if not (res.status == R.FAILED and (res.error or "").startswith("PageBlockedError")) or n == BROWSER_RESTARTS:
            break
        log.info("      the shop blocked the page: closing Chrome and opening it again (%d of %d)", n + 1, BROWSER_RESTARTS)
        lazy.restart()
        time.sleep(RESTART_PAUSE_SECONDS * (n + 1))
    vendor.block_restarts_left = 0
    return res


def _precheck(line, mapping, account, vendor, store):
    """Checks that need no browser: (result, None) when the line is not bought, else (None, mapping entry)."""
    if not line.buyable:
        return _result(line, R.SKIPPED_STATUS, error=f"status {line.status_raw!r} / qty {line.buy_qty}"), None
    if store.already_purchased(line.order_id, line.sku):
        return _result(line, R.SKIPPED_PURCHASED), None
    entry = mapping.get(sku_key(line.sku))
    if entry is None:
        return _result(line, R.UNMAPPED), None
    if entry.vendor != account.vendor:
        return _result(line, R.WRONG_VENDOR, entry, error=f"line belongs to vendor {entry.vendor}"), None
    try:
        vendor.precheck(line)
    except Exception as e:
        return _result(line, R.FAILED, entry, error=str(e)), None
    return None, entry


def _check_and_add(at, line, entry, vendor, session, page, shot_base):
    """Product page: the product's ID, customer's postcode where it is set, variant, stock, price, SKU, quantity,
    then Add to cart.

    Returns (stock, result): result is None when the item was added, else why it was not."""
    at("open product", entry.url)
    vendor.open_product(page, entry.url)
    product = _product_step(at, vendor, page, entry)
    if product.wrong:
        return "", _result(line, R.FAILED, entry, error=f"{product.problem}; not bought",
                           shot=session.screenshot(page, f"{shot_base}_wrong_product.png"))
    _postcode_step(at, vendor, page, line)
    at("select variant", entry.vendor_sku or "-")
    vendor.select_variant(page, entry.vendor_sku)
    at("read stock")
    stock = vendor.read_stock(page)
    log.info("      stock: %s", stock)
    # A page without the ID is never bought from; when it says out of stock, that is the reason given.
    if product.problem and (stock is None or stock >= line.buy_qty):
        return "", _result(line, R.FAILED, entry, error=f"{product.problem}; not bought",
                           shot=session.screenshot(page, f"{shot_base}_product_not_sure.png"))
    if stock is None:
        return "", _result(line, R.STOCK_UNKNOWN, entry, "", error="page shows no stock number",
                           shot=session.screenshot(page, f"{shot_base}_stock_unknown.png"))
    if stock < line.buy_qty:
        return stock, _result(line, R.OUT_OF_STOCK, entry, stock, error=f"need {line.buy_qty}")
    if entry.max_price is not None:
        # Auto Purchasing price guard: never pay more than the price the web app checked.
        at("read price")
        price = vendor.read_price(page)
        log.info("      price: %s (Max Price %s)", price, entry.max_price)
        if price is None:
            return stock, _result(line, R.FAILED, entry, stock,
                                  error=f"price not readable on the page; not bought (Max Price {entry.max_price})",
                                  shot=session.screenshot(page, f"{shot_base}_price_unknown.png"))
        if price > entry.max_price:
            return stock, _result(line, R.PRICE_CHANGED, entry, stock,
                                  error=f"vendor price {price} is above the checked price {entry.max_price}")
    at("check vendor SKU on the page")
    vendor.check_sku(page, entry.vendor_sku)
    at("set quantity", line.buy_qty)
    vendor.set_quantity(page, line.buy_qty)
    at("add to cart")
    vendor.add_to_cart(page)
    return stock, None


def _accept_late(vendor, entries):
    """Force process: a delivery later than the limit is fine for this order (set or cleared for every order)."""
    vendor.late_ok = bool(entries) and all(e.late_ok for e in entries)
    if vendor.late_ok:
        log.info("      Force process: a late delivery is accepted, the earliest one is taken if none is in time")


def _process_once(line, mapping, account, vendor, store, place, lazy):
    res, entry = _precheck(line, mapping, account, vendor, store)
    if res is not None:
        return res

    at = _Steps()
    at("start Chrome", account.name)
    session = lazy.get()  # BrowserStartError aborts the whole run
    page = session.new_page()
    stock, shot_base = "", store.screens / f"{_slug(line.order_id)}_{_slug(line.sku)}"
    try:
        # Cart emptied first, so the product page is opened only once (it was opened again after the cart).
        at("clear cart")
        vendor.clear_cart(page)
        stock, problem = _check_and_add(at, line, entry, vendor, session, page, shot_base)
        if problem is not None:
            return problem
        at("checkout: shipping address")
        vendor.paid_with = ""
        vendor.fill_shipping(page, line)
        # Checkout: delivery option by the day rules, packaging, then the Order Total against Max Total.
        at("checkout: delivery option")
        _accept_late(vendor, [entry])
        delivery = vendor.choose_delivery(page, line) or {}
        if delivery:
            log.info("      delivery: %s", delivery.get("reason") or delivery.get("text") or delivery.get("date"))
        if delivery.get("too_late"):
            return _result(line, R.DELIVERY_TOO_LATE, entry, stock, error=f"not bought: {delivery['reason']}",
                           shot=session.screenshot(page, f"{shot_base}_delivery_late.png"), delivery=delivery)
        if vendor.reads_checkout_total:
            at("checkout: read Order Total")
            delivery["checkout_total"] = vendor.read_checkout_total(page)
            log.info("      order total: %s (Max Total %s)", delivery["checkout_total"], entry.max_total)
            problem = _profit_problem(entry, delivery)
            if problem:
                status = R.FAILED if delivery["checkout_total"] is None else R.LOSS_AFTER_DELIVERY
                return _result(line, status, entry, stock, error=problem,
                               shot=session.screenshot(page, f"{shot_base}_loss.png"), delivery=delivery)
        if not place:
            log.info("    dry run: stopped before Place your order")
            return _result(line, R.READY, entry, stock, delivery=delivery)
        at("place order")
        vendor.submit_order(page)
        delivery["paid_with"] = getattr(vendor, "paid_with", "")
        at("read order number")
        try:
            number = vendor.read_order_number(page)
        except Exception:
            number = None
        if number:
            return _result(line, R.PURCHASED, entry, stock, number=number, delivery=delivery)
        # The click went through: record it so a rerun cannot buy the line twice.
        return _result(line, R.PURCHASED, entry, stock, number="UNREAD",
                       error="order placed but number not read; check the vendor account",
                       shot=_shot(session, vendor, page, f"{shot_base}_unread.png"), delivery=delivery)
    except Exception as e:
        _failed(at, e)
        return _result(line, R.FAILED, entry, stock, error=f"{type(e).__name__}: {e}"[:300],
                       shot=_shot(session, vendor, page, f"{shot_base}_failed.png"))
    finally:
        _save_cookies(session)
        try:
            page.close()
        except Exception:
            pass


def _held(line, entry, stock, why):
    """An item of a cart that was not bought because another item of the same order could not be."""
    return _result(line, R.FAILED, entry, stock, error=f"not bought: {why}; nothing of this order was bought")


def _cart_max_total(entries):
    """Max Total of the whole cart: the lines' Max Totals added up (no guard when a line has none)."""
    totals = [e.max_total for e in entries]
    if not totals or any(t is None for t in totals):
        return None
    return sum(totals)


def _share_delivery(delivery, entries):
    """The cart's delivery for each line: the same date and option; the fee on the first line (0 on the others)
    and the Order Total shared by the lines' Max Totals (equal shares without them), so the web app's per-line
    sums give the whole order's fee and total."""
    out = []
    total = delivery.get("checkout_total")
    weights = [e.max_total for e in entries]
    if any(w is None for w in weights) or not sum(weights):
        weights = [1] * len(entries)
    left = total
    for i, _e in enumerate(entries):
        d = dict(delivery)
        if i and d.get("fee") is not None:
            d["fee"] = 0
        if total is not None:
            if i == len(entries) - 1:
                d["checkout_total"] = left
            else:
                part = (total * weights[i] / sum(weights)).quantize(Decimal("0.01"))
                d["checkout_total"] = part
                left -= part
        out.append(d)
    return out


BROWSER_RESTARTS = 2          # how often Chrome is closed and opened again when the shop blocks the product page
RESTART_PAUSE_SECONDS = 15


def _process(line, mapping, account, vendor, store, place, lazy):
    """One line. When the shop's blocked page will not go away, Chrome is closed and opened again, up to twice.

    Only PageBlockedError restarts: it is raised while the product page is opened, before anything is in the cart
    or paid, so starting the line again cannot buy twice."""
    res = None
    for n in range(BROWSER_RESTARTS + 1):
        vendor.block_restarts_left = BROWSER_RESTARTS - n
        res = _process_once(line, mapping, account, vendor, store, place, lazy)
        if not (res.status == R.FAILED and (res.error or "").startswith("PageBlockedError")) or n == BROWSER_RESTARTS:
            break
        log.info("      the shop blocked the page: closing Chrome and opening it again (%d of %d)", n + 1, BROWSER_RESTARTS)
        lazy.restart()
        time.sleep(RESTART_PAUSE_SECONDS * (n + 1))
    vendor.block_restarts_left = 0
    return res


def _lookup_with_restarts(line, mapping, vendor, lazy):
    """Recheck order ID with the same Chrome restarts as a purchase when the shop's blocked page will not go away."""
    res = None
    for n in range(BROWSER_RESTARTS + 1):
        vendor.block_restarts_left = BROWSER_RESTARTS - n
        res = _lookup(line, mapping, vendor, lazy)
        if not (res.status == R.ORDER_NOT_FOUND and (res.error or "").startswith("PageBlockedError"))                 or n == BROWSER_RESTARTS:
            break
        log.info("      the shop blocked the page: closing Chrome and opening it again (%d of %d)", n + 1, BROWSER_RESTARTS)
        lazy.restart()
        time.sleep(RESTART_PAUSE_SECONDS * (n + 1))
    vendor.block_restarts_left = 0
    return res


def _process_cart(lines, mapping, account, vendor, store, place, lazy):
    """All items of one marketplace order in one cart, one checkout and one Place your order.

    Nothing is bought when any item cannot be: each item is checked (stock, price, SKU) and added; the first item
    that fails stops the order, the cart is emptied and the other items are reported as not bought. Lines already
    bought or not to be bought (status) stay out of the cart. The order numbers Amazon gives (one, or several when
    it splits the order) are matched to the items by the vendor (``read_order_numbers``)."""
    results, cart, blocked = {}, [], []
    for line in lines:
        res, entry = _precheck(line, mapping, account, vendor, store)
        if res is None:
            cart.append((line, entry))
        else:
            results[line.key] = res
            if res.status in (R.UNMAPPED, R.WRONG_VENDOR, R.FAILED):
                blocked.append(res)
    if blocked:
        why = "; ".join(f"item {r.sku}: {r.status}" + (f" ({r.error})" if r.error else "") for r in blocked)
        for line, entry in cart:
            results[line.key] = _held(line, entry, "", why)
        return [results[l.key] for l in lines]
    if len(cart) == 1:
        line = cart[0][0]
        results[line.key] = _process(line, mapping, account, vendor, store, place, lazy)
        return [results[l.key] for l in lines]
    if not cart:
        return [results[l.key] for l in lines]

    entries = [e for _, e in cart]
    first = cart[0][0]
    order = replace(first, buy_qty=sum(l.buy_qty for l, _ in cart), cart_items=len(cart))
    at = _Steps()
    at("start Chrome", account.name)
    session = lazy.get()  # BrowserStartError aborts the whole run
    page = session.new_page()
    shot_base = store.screens / f"{_slug(first.order_id)}_cart"
    stocks = {}
    added = False

    def all_lines(status, error="", shot="", delivery=None, numbers=None):
        shared = _share_delivery(delivery, entries) if delivery else [None] * len(cart)
        for i, (line, entry) in enumerate(cart):
            number, note = (numbers[i] if numbers else ("", ""))
            results[line.key] = _result(line, status, entry, stocks.get(line.key, ""), number=number,
                                        error=note or error, shot=shot if i == 0 else "", delivery=shared[i])

    try:
        at("clear cart")
        vendor.clear_cart(page)
        for i, (line, entry) in enumerate(cart, 1):
            log.info("    item %d of %d: sku %s qty %s", i, len(cart), line.sku, line.buy_qty)
            stock, problem = _check_and_add(at, line, entry, vendor, session, page,
                                            store.screens / f"{_slug(line.order_id)}_{_slug(line.sku)}")
            stocks[line.key] = stock
            added = True
            if problem is not None:
                results[line.key] = problem
                why = f"item {line.sku}: {problem.status}" + (f" ({problem.error})" if problem.error else "")
                for other, oentry in cart:
                    if other.key != line.key:
                        results[other.key] = _held(other, oentry, stocks.get(other.key, ""), why)
                return [results[l.key] for l in lines]
        at("checkout: shipping address", f"{len(cart)} items, {order.buy_qty} in all")
        vendor.paid_with = ""
        vendor.fill_shipping(page, order)
        at("checkout: delivery option")
        _accept_late(vendor, entries)
        delivery = vendor.choose_delivery(page, order) or {}
        if delivery:
            log.info("      delivery: %s", delivery.get("reason") or delivery.get("text") or delivery.get("date"))
        if delivery.get("too_late"):
            all_lines(R.DELIVERY_TOO_LATE, f"not bought: {delivery['reason']}",
                      session.screenshot(page, f"{shot_base}_delivery_late.png"), delivery)
            return [results[l.key] for l in lines]
        if vendor.reads_checkout_total:
            at("checkout: read Order Total")
            delivery["checkout_total"] = vendor.read_checkout_total(page)
            max_total = _cart_max_total(entries)
            log.info("      order total: %s (Max Total of the order %s)", delivery["checkout_total"], max_total)
            problem = _profit_problem(SimpleNamespace(max_total=max_total), delivery)
            if problem:
                status = R.FAILED if delivery["checkout_total"] is None else R.LOSS_AFTER_DELIVERY
                all_lines(status, problem, session.screenshot(page, f"{shot_base}_loss.png"), delivery)
                return [results[l.key] for l in lines]
        if not place:
            log.info("    dry run: stopped before Place your order")
            all_lines(R.READY, delivery=delivery)
            return [results[l.key] for l in lines]
        at("place order")
        vendor.submit_order(page)
        delivery["paid_with"] = getattr(vendor, "paid_with", "")
        at("read order numbers")
        try:
            numbers = vendor.read_order_numbers(page, entries)
        except Exception as e:
            log.info("      order numbers not read: %s: %s", type(e).__name__, e)
            numbers = [(None, "")] * len(cart)
        unread = [i for i, (n, _) in enumerate(numbers) if not n]
        numbers = [(n, note) if n else ("UNREAD", "order placed but number not read; check the vendor account")
                   for n, note in numbers]
        all_lines(R.PURCHASED, delivery=delivery, numbers=numbers,
                  shot=_shot(session, vendor, page, f"{shot_base}_unread.png") if unread else "")
        log.info("      order numbers: %s", ", ".join(f"{l.sku}={n}" for (l, _), (n, _) in zip(cart, numbers)))
        return [results[l.key] for l in lines]
    except Exception as e:
        _failed(at, e)
        all_lines(R.FAILED, f"{type(e).__name__}: {e}"[:300], _shot(session, vendor, page, f"{shot_base}_failed.png"))
        return [results[l.key] for l in lines]
    finally:
        if added and any(results.get(l.key) is None or results[l.key].status not in (R.PURCHASED, R.READY)
                         for l, _ in cart):
            try:  # not bought: leave nothing in the purchase account's cart
                vendor.clear_cart(page)
            except Exception as e:
                log.info("      cart not emptied after the stop: %s: %s", type(e).__name__, e)
        _save_cookies(session)
        try:
            page.close()
        except Exception:
            pass


def main(region_key, argv=None, *, session_factory=None, vendor_factory=None):
    args = parse_args(region_key, argv)
    region = REGIONS[region_key]
    marketplace = args.marketplace.lower()
    out_dir = Path(args.output_dir)
    try:
        # Everything below runs before any browser is opened.
        lines = load_orders(args.orders, marketplace, region.marketplaces)
        mapping = load_mapping(args.mapping, region)
        account = find_account(load_accounts(args.accounts_file), args.account, region)
        store = R.ResultStore(out_dir, marketplace)
    except DuplicateOrderError as e:
        print(f"REJECTED: {e}")
        for o, s in e.keys:
            print(f"  duplicate: order {o}, sku {s}")
        return 2
    except (PreflightError, ValueError) as e:
        print(f"REJECTED: {e}")
        return 2
    if vendor_factory is None:
        from vendors import make_vendor as vendor_factory
    _setup_logging(store.log_path)
    log.info("%s run: %d lines, account %s (%s), %s", marketplace, len(lines), account.name, account.vendor,
             "LOOKUP ORDER NUMBERS" if args.lookup_orders else "READ PRODUCT PAGES" if args.read_products
             else "PLACE" if args.place else "dry-run")
    lazy = _LazySession(session_factory or BrowserSession, account)
    store.flush(lines)
    code = 0
    try:
        vendor = vendor_factory(account)
        if args.store_name:
            from vendors.base import card_for_store
            vendor.store_name = args.store_name
            card = card_for_store(args.store_name)
            log.info("store %s%s", args.store_name, f", pays with its card ending in {card}" if card else "")
        process_lines(lines, mapping, account, vendor, store,
                      args.place and not args.lookup_orders and not args.read_products,
                      lazy, lookup=args.lookup_orders, read=args.read_products)
        store.flush(lines)  # once more at the end, in case the last save found the file busy
    except BrowserStartError as e:
        log.info("STOPPED: Chrome did not start: %s", e)
        code = 3
    except Exception as e:  # anything else: say it in the log (sent to the web app) before the run ends
        where = _where(e)
        log.info("STOPPED: unexpected error %s: %s%s", type(e).__name__, e, f"  [{where}]" if where else "")
        log.info("%s", traceback.format_exc().rstrip())
        code = 4
    finally:
        try:
            lazy.close()
        except Exception as e:
            log.info("closing Chrome failed: %s: %s", type(e).__name__, e)
    log.info("run finished, exit code %d", code)
    return code
