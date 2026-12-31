"""Amazon US: the tracking number, carrier and arrival day of a bought order, read from the purchase account's own pages.

Each "Track package" button on the order's page is one package. Its page shows, for a shipped package:

    Arriving Tuesday
    Shipped with UPS                   Shipping Address
    Tracking ID: 1Z999AA10123456784    Jane Doe
                                       12 Main St ...

A package that has not left yet has no Tracking ID there, and an order that has not shipped may have no Track package
button. Same steps as the AU Tracking Bot (its own repo), here in the browser this laptop buys with. Nothing is changed
on Amazon.
"""
import logging
import re

from .base import body_text, click_loc, settle
from .tracking_pages import (CANCELLED, ERROR, FOUND, NOT_SHIPPED, arrival, clean_number, clue, names_match, open_page,
                             own_page, row)

log = logging.getLogger("orderbot")

LOOKS = 3       # of 1.5 s, for what Amazon draws after the page opened
ORDER_PAGE = "/gp/your-account/order-details?orderID={number}"
ORDER_NUMBER_RE = re.compile(r"^\d{3}-\d{7}-\d{7}$")
TRACK_BUTTONS = ["a:has-text('Track package')", "span.a-button:has-text('Track package')",
                 "button:has-text('Track package')", "input[value='Track package']"]
# The ID may be on the next line; it always has a digit (so a following word like "Shipping" is not taken).
TRACKING_ID_RE = re.compile(r"Tracking\s*(?:ID|number)\s*[:#]?\s*((?=[A-Z\-]*\d)[A-Z0-9][A-Z0-9\-]{4,40})", re.I)
CARRIER_RES = (
    re.compile(r"Delivery\s+by\s+([^\n|]{2,60})", re.I),
    re.compile(r"Ship(?:ped|s)\s+with\s+([^\n|]{2,60})", re.I),
    re.compile(r"Carrier\s*[:\-]\s*([^\n|]{2,60})", re.I),
)
NAME_RE = re.compile(r"Shipping\s+address\s*\n+\s*([^\n]+)", re.I)
NOT_HERE_RE = re.compile(r"(unable to (?:load|find) (?:your|this) order|order (?:was )?not found|"
                         r"we can.t find (?:that|this) order)", re.I)
CANCELLED_RE = re.compile(r"\bcancell?ed\b", re.I)


def parse_tracking_page(text):
    """(tracking number, carrier, name of the customer) on a Track package page, '' for what it does not show."""
    text = text or ""
    found = TRACKING_ID_RE.search(text)
    number = clean_number(found.group(1)) if found else ""
    carrier = ""
    for rx in CARRIER_RES:
        c = rx.search(text)
        if c:
            carrier = re.split(r"\bTracking\b", " ".join(c.group(1).split()), flags=re.I)[0].strip(" .:")
            break
    name = NAME_RE.search(text)
    return number, carrier, " ".join(name.group(1).split()) if name else ""


class AmazonTracking:
    def __init__(self, vendor):
        self.vendor = vendor

    def open_order(self, page, number):
        open_page(self.vendor, page, self.vendor.base + ORDER_PAGE.format(number=number))

    def wait_for_buttons(self, page):
        """The Track package buttons, with a moment for a page that draws them late."""
        for look in range(LOOKS):
            buttons, count = self.track_buttons(page)
            if count or look + 1 == LOOKS:
                return buttons, count
            page.wait_for_timeout(1500)

    @staticmethod
    def package(page):
        """The text of the open package page, once it shows a number and the arrival day (or after a moment)."""
        for look in range(LOOKS):
            text = body_text(page)
            if (parse_tracking_page(text)[0] and arrival(text)) or look + 1 == LOOKS:
                return text
            page.wait_for_timeout(1500)

    @staticmethod
    def track_buttons(page):
        """(the visible Track package buttons, how many): one per package, top to bottom."""
        for sel in TRACK_BUTTONS:
            buttons = page.locator(f"{sel} >> visible=true")
            try:
                n = buttons.count()
            except Exception:
                n = 0
            if n:
                return buttons, n
        return None, 0

    def packages(self, page, number, buttons, count):
        """Open the page of each package, one after the other. Two buttons can lead to the same one."""
        links = [own_page(self.vendor.base, buttons.nth(i)) for i in range(count)]
        if all(links):
            for link in dict.fromkeys(links):
                open_page(self.vendor, page, link)
                yield
            return
        for i in range(count):
            if i:
                self.open_order(page, number)
                buttons, now = self.wait_for_buttons(page)
                if i >= now:
                    return
            click_loc(page, buttons.nth(i))
            settle(page, 3000)   # some layouts show the tracking in a panel on the same page
            self.vendor.guard(page)
            yield

    def read_order(self, page, number, customer=""):
        """Every package of one Amazon order, as result rows."""
        if not ORDER_NUMBER_RE.match(number or ""):
            return [row(ERROR, error=f"'{number}' is not an Amazon order number")]
        self.open_order(page, number)
        buttons, count = self.wait_for_buttons(page)
        log.info("    order %s: %d Track package button(s)", number, count)
        if not count:
            text = body_text(page)
            if NOT_HERE_RE.search(text):
                return [row(ERROR, error=f"order {number} is not in this Amazon account")]
            if CANCELLED_RE.search(text):
                return [row(CANCELLED, error=f"order {number} is cancelled on Amazon")]
            log.info("    order %s: not shipped yet, %s", number, arrival(text) or f"no arrival day ({clue(text)})")
            return [row(NOT_SHIPPED, error=f"order {number}: no Track package button yet", arrival=arrival(text))]
        order_says = arrival(body_text(page)) if count == 1 else ""      # with several packages: which one?
        rows, seen = [], set()
        for n, _ in enumerate(self.packages(page, number, buttons, count), 1):
            text = self.package(page)
            tracking, carrier, name = parse_tracking_page(text)
            says = arrival(text) or order_says
            if not tracking:
                log.info("    order %s: package %d has no tracking ID yet, %s", number, n, says or f"no arrival day ({clue(text)})")
                rows.append(row(NOT_SHIPPED, error=f"order {number}: package {n} has no tracking ID yet", arrival=says))
            elif tracking not in seen:
                seen.add(tracking)
                ok = names_match(name, customer)
                log.info("    order %s: package %d tracking %s, carrier %s, %s%s", number, n, tracking, carrier or "?",
                         says or f"no arrival day ({clue(text)})", "" if ok is not False else "  (NOT the customer's name)")
                rows.append(row(FOUND, tracking_number=tracking, carrier=carrier, ship_name=name, arrival=says,
                                name_ok="" if ok is None else "yes" if ok else "no"))
        return rows or [row(NOT_SHIPPED, error=f"order {number}: no tracking ID yet")]
