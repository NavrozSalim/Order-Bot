"""What the Amazon and eBay tracking readers share: result rows, names, and opening a page of the purchase account."""
import re
from urllib.parse import urljoin, urlsplit

from .base import ChallengeError, VendorError, goto, settle

FOUND, NOT_SHIPPED, CANCELLED, ERROR = "found", "not_shipped", "cancelled", "error"
OPEN_TRIES = 3


def row(status, **values):
    """One line of the result file: a package, or why there is none."""
    return {"status": status, **values}


def clean_number(raw):
    return re.sub(r"\s+", "", raw or "").strip("-").upper()


def _words(name):
    return {t for t in re.findall(r"[a-z]+", (name or "").lower()) if len(t) > 1}


def names_match(a, b):
    """True / False, or None when one of the names is unknown. Same words in any order (middle names allowed)."""
    a, b = _words(a), _words(b)
    if not a or not b:
        return None
    return a <= b or b <= a


def open_page(vendor, page, url, ready=None):
    """Open a page of the purchase account. ``ready``: says that the page shows what it should. A sign-in or a check of the shop is left to the person at the laptop; the
    shop often goes to another page after that, so the page is opened again."""
    for _ in range(OPEN_TRIES):
        goto(page, url)
        settle(page, 1500)
        if ready is not None and ready():
            return
        vendor.human_waited = False
        try:
            vendor.reload_if_blocked(page, url)
        except ChallengeError:
            raise
        except VendorError as e:    # still blocked: the next order would meet the same page
            raise ChallengeError(str(e)) from None
        vendor.guard(page)
        if not vendor.human_waited:
            return
    raise ChallengeError("the shop kept asking for a sign-in or a check; no more orders were opened")


def own_page(base, button):
    """The address a Track package button leads to when it is a page of the shop itself, else ''."""
    try:
        link = button.evaluate("e => (e.closest('a') || e.querySelector('a') || e).getAttribute('href') || ''")
    except Exception:
        return ""
    if not link or link.startswith(("#", "javascript:")):
        return ""
    link = urljoin(base, link)
    host, shop = (urlsplit(link).hostname or ""), urlsplit(base).hostname.removeprefix("www.")
    return link if host == shop or host.endswith("." + shop) else ""
