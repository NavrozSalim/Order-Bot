"""eBay US: the tracking number and carrier of a bought order, read from the purchase account's own pages.

1. My eBay > Purchases, search the order number the bot saved when it bought (25-12345-67890).
2. The order's **Track package** button; no such button: not shipped yet. An order with several packages has one each.
3. The page it opens shows the carrier and the number, for example "Package history  USPS: 9400111899223344556677".

Same steps as the AU Tracking Bot (its own repo), here in the browser this laptop buys with. Nothing is changed on eBay.
"""
import logging
import re

from .base import ChallengeError, body_text, click_loc, first_visible, pause, settle
from .tracking_pages import ERROR, FOUND, NOT_SHIPPED, clean_number, open_page, own_page, row

log = logging.getLogger("orderbot")

PURCHASES_PAGE = "/mye/myebay/purchase"
ORDER_NUMBER_RE = re.compile(r"^\d{2}-\d{5}-\d{5}$")
SEARCH_BOX = ["input[placeholder*='Search your orders' i]", "input[aria-label*='Search your orders' i]",
              "input[placeholder*='orders' i]"]
SEARCH_BUTTON = ["button:text-is('Search')", "button[type=submit]:has-text('Search')"]
RESULT_LOOKS = 7        # of 2 s: the list of orders is drawn a moment after the search
PACKAGE_LOOKS = 8       # of 1.5 s: so is the page of a package

_NUMBER = r"((?=[A-Z0-9]*\d)[A-Z0-9]{8,40})"
_NAME = r"([A-Za-z][A-Za-z .&'()-]{1,40}?)"
HISTORY_RE = re.compile(rf"Package history\s*\n*\s*{_NAME}\s*:\s*{_NUMBER}\b")       # "USPS: 9400111899223344556677"
LINE_RE = re.compile(rf"(?m)^\s*{_NAME}\s*:\s*{_NUMBER}\s*$")
NOT_A_CARRIER = re.compile(r"\b(?:item|order|number|id|seller|phone|total|ref|reference|track|tracking)\b", re.I)
LABEL_RE = re.compile(rf"Tracking\s*(?:number|no\.?|ID|#)\s*[:#]?\s*{_NUMBER}\b", re.I)
CARRIER_RE = re.compile(r"\b(USPS|UPS|FedEx|DHL|OnTrac|LaserShip|UniUni|Amazon|Yun ?Express|4PX|SpeedPAK|Asendia)\b", re.I)

# Mark the order's own "Track package" buttons: the largest box around the order number that holds no other order
# number (the order's header line and its items), then the visible buttons whose text is exactly "Track package".
_TRACK_JS = r"""(number) => {
  const re = /\b\d{2}-\d{5}-\d{5}\b/g;
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  document.querySelectorAll('[data-orderbot-track]').forEach(e => e.removeAttribute('data-orderbot-track'));
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    if (!(node.nodeValue || '').includes(number) || !node.parentElement || !vis(node.parentElement)) continue;
    let el = node.parentElement, best = el;
    for (let k = 0; k < 12 && el; k++) {
      const nums = new Set((el.innerText || '').match(re) || []);
      if (nums.size > 1) break;
      best = el;
      el = el.parentElement;
    }
    const tracks = [...best.querySelectorAll('a, button, [role=button]')]
      .filter(b => vis(b) && /^track package$/i.test((b.innerText || '').trim()));
    tracks.forEach((b, i) => b.setAttribute('data-orderbot-track', String(i)));
    return tracks.length;
  }
  return -1;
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


def clue(text):
    """The lines of a page that speak of the delivery, for the bot's window when no number was found on it."""
    lines = [" ".join(ln.split())[:70] for ln in (text or "").splitlines() if re.search(r"track|carrier|package|ship", ln, re.I)]
    return " | ".join(dict.fromkeys(lines[:12])) or "nothing about a package"


class EbayTracking:
    def __init__(self, vendor):
        self.vendor = vendor
        self.base = f"https://www.{vendor.SITE}"

    def search(self, page, number):
        """Search the order number in Purchases. How many Track package buttons the order has, -1 when it is not there."""
        box = first_visible(page, SEARCH_BOX, 1500)     # still open from the order before
        if box is None:
            open_page(self.vendor, page, self.base + PURCHASES_PAGE)
            box = first_visible(page, SEARCH_BOX, 8000)
        if box is None:
            raise ChallengeError("eBay's Purchases page has no 'Search your orders' box (signed out, or eBay changed the "
                                 "page); no more orders were opened")
        click_loc(page, box)
        box.fill("")
        box.press_sequentially(number, delay=70)
        pause(page, 400, 900)
        button = first_visible(page, SEARCH_BUTTON, 1500)
        if button is not None:
            click_loc(page, button)
        else:
            box.press("Enter")
        settle(page, 1500)
        before = -1
        for _ in range(RESULT_LOOKS):
            self.vendor.guard(page)
            count = page.evaluate(_TRACK_JS, number)
            if count > 0 or count == before == 0:   # without buttons: seen twice, they may be drawn after the number
                return count
            before = count
            page.wait_for_timeout(2000)
        return before

    @staticmethod
    def button(page, i):
        return page.locator(f"[data-orderbot-track='{i}']").first

    def package_text(self, page):
        """The text of the open package page, once it shows a number (or after a while)."""
        text = ""
        for look in range(PACKAGE_LOOKS):
            text = body_text(page)
            if parse_package(text)[1]:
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
            if i and self.search(page, number) <= i:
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

    def read_order(self, page, number, customer=""):
        """Every package of one eBay order, as result rows. eBay's page does not show the customer's name."""
        if not ORDER_NUMBER_RE.match(number or ""):
            return [row(ERROR, error=f"'{number}' is not an eBay order number")]
        count = self.search(page, number)
        if count < 0:
            return [row(ERROR, error=f"order {number} is not in this eBay account's purchases")]
        log.info("    order %s: %d Track package button(s)", number, count)
        if not count:
            return [row(NOT_SHIPPED, error=f"order {number}: no Track package button yet")]
        rows, seen = [], set()
        for n, text in enumerate(self.packages(page, number, count), 1):
            carrier, tracking = parse_package(text)
            if not tracking:
                log.info("    order %s: package %d shows no tracking number (%s)", number, n, clue(text))
                rows.append(row(NOT_SHIPPED, error=f"order {number}: package {n} shows no tracking number"))
            elif tracking not in seen:
                seen.add(tracking)
                log.info("    order %s: package %d tracking %s, carrier %s", number, n, tracking, carrier or "?")
                rows.append(row(FOUND, tracking_number=tracking, carrier=carrier))
        return rows or [row(NOT_SHIPPED, error=f"order {number}: no tracking number yet")]
