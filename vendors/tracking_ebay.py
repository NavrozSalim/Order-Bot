"""eBay US: the tracking number, carrier and arrival day of a bought order, read from the purchase account's own pages.

1. My eBay > Purchases lists the newest orders; another one is searched there by the order number the bot saved when it
   bought (25-12345-67890).
2. The order's **Track package** button; no such button: not shipped yet. An order with several packages has one each.
3. The page it opens shows the carrier and the number, for example "Package history  USPS: 9400111899223344556677", and
   the day it arrives ("Arrives by Mon, Jan 4 8:00pm"). When it does not show that day, the order in the list may, and
   else the page behind the order's "View order details".

Same steps as the AU Tracking Bot (its own repo), here in the browser this laptop buys with. Nothing is changed on eBay.
"""
import logging
import re

from .base import ChallengeError, body_text, click_loc, page_buttons, pause, settle
from .tracking_pages import ERROR, FOUND, NOT_SHIPPED, arrival, clean_number, clue, open_page, own_page, row

log = logging.getLogger("orderbot")

PURCHASES_PAGE = "/mye/myebay/purchase"
ORDER_NUMBER_RE = re.compile(r"^\d{2}-\d{5}-\d{5}$")
OPEN_LOOKS = 12         # of 1.5 s: the Purchases page draws its orders and its search box a while after it opened
RESULT_LOOKS = 6        # of 2 s: so does the result of a search
PACKAGE_LOOKS = 8       # of 1.5 s: and the page of a package
ARRIVAL_LOOKS = 2       # of them, once it shows the number, for the day it arrives

_NUMBER = r"((?=[A-Z0-9]*\d)[A-Z0-9]{8,40})"
_NAME = r"([A-Za-z][A-Za-z .&'()-]{1,40}?)"
HISTORY_RE = re.compile(rf"Package history\s*\n*\s*{_NAME}\s*:\s*{_NUMBER}\b")       # "USPS: 9400111899223344556677"
LINE_RE = re.compile(rf"(?m)^\s*{_NAME}\s*:\s*{_NUMBER}\s*$")
NOT_A_CARRIER = re.compile(r"\b(?:item|order|number|id|seller|phone|total|ref|reference|track|tracking)\b", re.I)
LABEL_RE = re.compile(rf"Tracking\s*(?:number|no\.?|ID|#)\s*[:#]?\s*{_NUMBER}\b", re.I)
CARRIER_RE = re.compile(r"\b(USPS|UPS|FedEx|DHL|OnTrac|LaserShip|UniUni|Amazon|Yun ?Express|4PX|SpeedPAK|Asendia)\b", re.I)

_VIS = """const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };"""

# The order on the page: the largest box around its number that holds no other order number (the order's header line and
# its items), with its visible "Track package" buttons and its "View order details" marked. null: the page does not show
# this order.
_ORDER_JS = r"""(number) => {
  const re = /\b\d{2}-\d{5}-\d{5}\b/g;
  """ + _VIS + r"""
  for (const name of ['data-orderbot-track', 'data-orderbot-details'])
    document.querySelectorAll('[' + name + ']').forEach(e => e.removeAttribute(name));
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    if (!(node.nodeValue || '').includes(number) || !node.parentElement || !vis(node.parentElement)) continue;
    let el = node.parentElement, best = el;
    for (let k = 0; k < 12 && el && el !== document.body; k++) {
      const nums = new Set((el.innerText || '').match(re) || []);
      if (nums.size > 1) break;
      best = el;
      el = el.parentElement;
    }
    const words = b => (b.innerText || '').replace(/\s+/g, ' ').trim();
    const buttons = [...best.querySelectorAll('a, button, [role=button]')].filter(b => vis(b) && words(b));
    const tracks = buttons.filter(b => /^track (package|parcel|shipment|order)/i.test(words(b)));
    tracks.forEach((b, i) => b.setAttribute('data-orderbot-track', String(i)));
    const details = buttons.find(b => /^(view |see )?order details/i.test(words(b)));
    if (details) details.setAttribute('data-orderbot-details', '1');
    return {tracks: tracks.length, buttons: [...new Set(buttons.map(words))].filter(t => t.length < 40).slice(0, 10),
            details: !!details, text: (best.innerText || '').slice(0, 5000)};
  }
  return null;
}"""

# Mark the box that searches the orders and its button. eBay's own product search at the top of the page, which has a
# "Search" button too, never counts. 'button' / 'enter' (no button next to it) / '' (no such box yet).
_SEARCH_JS = r"""() => {
  """ + _VIS + r"""
  for (const name of ['data-orderbot-box', 'data-orderbot-go'])
    document.querySelectorAll('[' + name + ']').forEach(e => e.removeAttribute(name));
  const shop = document.querySelector('#gh-ac');
  const top = shop && shop.closest('header, #gh, [role=banner]');
  const own = e => e !== shop && !(top && top.contains(e)) && !/^gh-/.test(e.id) && !/search for anything/i.test(e.placeholder || '');
  const words = e => [e.placeholder, e.value, e.getAttribute('aria-label'), e.labels && e.labels[0] && e.labels[0].innerText,
                      e.tagName === 'BUTTON' ? e.innerText : ''].filter(Boolean).join(' ').trim();
  const boxes = [...document.querySelectorAll('input')].filter(e => /^(text|search)$/.test(e.type) && vis(e) && own(e)
    && (e.type === 'search' || /search/i.test(words(e))));
  const box = boxes.find(e => /order|purchase/i.test(words(e))) || boxes[0];
  if (!box) return '';
  box.setAttribute('data-orderbot-box', '1');
  for (let e = box.parentElement, i = 0; e && e !== document.body && i < 5 && !(shop && e.contains(shop)); e = e.parentElement, i++) {
    const go = [...e.querySelectorAll('button, input[type=submit]')].find(b => vis(b) && /^search/i.test(words(b)));
    if (go) { go.setAttribute('data-orderbot-go', '1'); return 'button'; }
  }
  return 'enter';
}"""


def parse_package(text):
    """(carrier, tracking number) on the page of a package, '' for what it does not show."""
    text = text or ""
    found = HISTORY_RE.search(text) or next((m for m in LINE_RE.finditer(text) if not NOT_A_CARRIER.search(m.group(1))), None)
    if found:
        return " ".join(found.group(1).split()), clean_number(found.group(2))
    label = LABEL_RE.search(text)
    if not label:
        return "", ""
    near = text[max(0, label.start() - 200):label.end() + 200]
    carrier = CARRIER_RE.search(near)
    return carrier.group(1) if carrier else "", clean_number(label.group(1))


class EbayTracking:
    def __init__(self, vendor):
        self.vendor = vendor
        self.base = f"https://www.{vendor.SITE}"

    @staticmethod
    def order(page, number):
        """{tracks, buttons} of the order when the page shows it, else None."""
        try:
            return page.evaluate(_ORDER_JS, number)
        except Exception:
            return None     # the page is just changing

    @staticmethod
    def search_box(page):
        try:
            return page.evaluate(_SEARCH_JS) or ""
        except Exception:
            return ""

    def wait_for(self, page, number, looks, step_ms, or_box=False):
        """Look for the order until the page shows it. Without Track package buttons it is looked at twice, as they may be
        drawn after the number. ``or_box``: the box to search the orders is enough."""
        before = None
        for look in range(looks):
            found = self.order(page, number)
            if found and (found["tracks"] or before):
                return found
            if not found and or_box and self.search_box(page):
                return None
            if not found:
                self.vendor.guard(page)     # a sign-in or a check instead of the orders
            before = found
            if look + 1 < looks:
                page.wait_for_timeout(step_ms)
        return before

    def open_purchases(self, page, number):
        """Open Purchases. The order when it is one of the newest, which the page lists by itself, else None."""
        for _ in range(2):
            open_page(self.vendor, page, self.base + PURCHASES_PAGE, ready=lambda: self.search_box(page) or self.order(page, number))
            found = self.wait_for(page, number, OPEN_LOOKS, 1500, or_box=True)
            if found or self.search_box(page):
                return found
        log.info("    eBay's Purchases page shows: %s", page_buttons(page))
        raise ChallengeError("eBay's Purchases page did not show the orders of this account or a box to search them; no more "
                             "orders were opened; " + page_buttons(page)[:200])

    def find_order(self, page, number):
        """The order in this account's purchases ({tracks, buttons}), or None."""
        found = self.order(page, number)
        if not found and not self.search_box(page):
            found = self.open_purchases(page, number)
        if found:
            return self.wait_for(page, number, 2, 2000) or found
        for how in ("button", "enter"):     # the button next to the box; when that finds nothing, the Enter key
            if not self.search_box(page):
                found = self.open_purchases(page, number)
                if found:
                    return found
            box = page.locator("[data-orderbot-box]").first
            click_loc(page, box)
            box.fill("")
            box.press_sequentially(number, delay=70)
            pause(page, 400, 900)
            by_button = how == "button" and self.search_box(page) == "button"
            log.info("    order %s: search it in Purchases (%s)", number, "Search button" if by_button else "Enter key")
            if by_button:
                click_loc(page, page.locator("[data-orderbot-go]").first)
            else:
                box.press("Enter")
            settle(page, 1500)
            found = self.wait_for(page, number, RESULT_LOOKS, 2000)
            if found or (how == "button" and not by_button):
                return found
        return None

    @staticmethod
    def button(page, i):
        return page.locator(f"[data-orderbot-track='{i}']").first

    def package_text(self, page):
        """The text of the open package page, once it shows a number and the arrival day (or after a while)."""
        text, numbered = "", 0
        for look in range(PACKAGE_LOOKS):
            text = body_text(page)
            numbered += bool(parse_package(text)[1])
            if numbered and (arrival(text) or numbered > ARRIVAL_LOOKS):
                break
            if look + 1 < PACKAGE_LOOKS:
                page.wait_for_timeout(1500)
        return text

    def packages(self, page, number, count):
        """The text of the page of each package, one after the other."""
        links = [own_page(self.base, self.button(page, i)) for i in range(count)]
        if all(links):      # opened in the bot's own tab: a new tab could be left behind
            for link in dict.fromkeys(links):
                open_page(self.vendor, page, link)
                yield self.package_text(page)
            return
        for i in range(count):
            if i and (self.find_order(page, number) or {"tracks": 0})["tracks"] <= i:
                return
            tabs = list(page.context.pages)
            click_loc(page, self.button(page, i))
            settle(page, 2000)
            new = next((t for t in page.context.pages if t not in tabs), None)
            try:
                self.vendor.guard(new or page)
                yield self.package_text(new or page)
            finally:
                if new is not None:
                    try:
                        new.close()
                    except Exception:
                        pass

    def details_say(self, page, link):
        """The arrival day on the order's own page. The tracking number is read by then: whatever goes wrong here, it stays."""
        if not link:
            return ""
        try:
            open_page(self.vendor, page, link)
            for look in range(ARRIVAL_LOOKS + 1):
                says = arrival(body_text(page))
                if says or look == ARRIVAL_LOOKS:
                    return says
                page.wait_for_timeout(1500)
        except Exception as e:
            log.info("    the order's own page was not read: %s", str(e)[:150])
        return ""

    def read_order(self, page, number, customer=""):
        """Every package of one eBay order, as result rows. eBay's page does not show the customer's name."""
        if not ORDER_NUMBER_RE.match(number or ""):
            return [row(ERROR, error=f"'{number}' is not an eBay order number")]
        found = self.find_order(page, number)
        if not found:
            log.info("    order %s not found; %s", number, page_buttons(page))
            return [row(ERROR, error=f"order {number} is not in this eBay account's purchases")]
        count, shown = found["tracks"], ", ".join(found["buttons"]) or "nothing"
        log.info("    order %s: %d Track package button(s); the order shows: %s", number, count, shown)
        order_says, link = "", ""
        if count < 2:       # with several packages: which one would it be?
            order_says = arrival(found.get("text"))
            link = own_page(self.base, page.locator("[data-orderbot-details]").first) if found.get("details") else ""
        if not count:
            says = order_says or self.details_say(page, link)
            log.info("    order %s: not shipped yet, %s", number, says or f"no arrival day ({clue(body_text(page) if link else found.get('text'))})")
            return [row(NOT_SHIPPED, error=f"order {number}: no Track package button yet (it shows: {shown})", arrival=says)]
        rows, seen = [], set()
        for n, text in enumerate(self.packages(page, number, count), 1):
            carrier, tracking = parse_package(text)
            if not tracking:
                log.info("    order %s: package %d shows no tracking number (%s)", number, n, clue(text))
                rows.append(row(ERROR, error=f"order {number}: the page of package {n} shows no tracking number the bot can read"))
            elif tracking not in seen:
                seen.add(tracking)
                says = arrival(text) or order_says or self.details_say(page, link)
                log.info("    order %s: package %d tracking %s, carrier %s, %s", number, n, tracking, carrier or "?",
                         says or f"no arrival day ({clue(text)})")
                rows.append(row(FOUND, tracking_number=tracking, carrier=carrier, arrival=says))
        if seen:    # one package read, another not: the app keeps looking for the other one
            rows = [{**r, "status": NOT_SHIPPED} if r["status"] == ERROR else r for r in rows]
        return rows or [row(NOT_SHIPPED, error=f"order {number}: no tracking number yet")]
