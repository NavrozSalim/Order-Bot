"""What the Amazon and eBay tracking readers share: result rows, names, and opening a page of the purchase account."""
import re
from urllib.parse import urljoin, urlsplit

from .base import ChallengeError, VendorError, goto, settle

FOUND, NOT_SHIPPED, CANCELLED, ERROR = "found", "not_shipped", "cancelled", "error"
OPEN_TRIES = 3

# When a package arrives: "Arriving Monday" (Amazon, also before it ships), "Arrives by Mon, Jan 4 8:00pm" (eBay), "Now
# expected January 5", "Estimated delivery" with the day on the next line, "Delivered December 30". A line counts only with
# a day, so "Delivery by Amazon" (the carrier) and the step "Delivered" of the progress bar do not.
_LABEL_RE = re.compile(r"\b(?:arriving|arrives|arrival|expected|est(?:imated)?\b\.?(?:\s+(?:delivery|arrival)(?:\s+date)?)?"
                       r"|delivery\s+(?:date|estimate|expected)|(?P<done>delivered))(?:\s+(?:on|by))?\b", re.I)
_DAY_RE = re.compile(r"\b(?:today|tonight|overnight|tomorrow|yesterday|(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?"
                     r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?)\b", re.I)
# What may follow the last day: the year, "- 8" (Jan 5 - 8), a time. Anything else on the line is left out.
_TAIL_RE = re.compile(r"(?:,?\s+20\d\d\b|\s*(?:[-\u2013\u2014,]|by|before|at|to|and)?\s*\d{1,2}(?::\d\d)?(?:\s*[ap]\.?m\b\.?|\b))*", re.I)
_NOT_THIS_RE = re.compile(r"\b(?:not|be|if|when|once|until|before|originally|previous(?:ly)?)\b|n[\u2019']t\b", re.I)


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


def arrival(text):
    """What a page says about the day a package arrives or was delivered, in the shop's own words: "Arriving tomorrow by
    10 PM", several with " | " between, '' for none. The app works out the date: this laptop's clock can be on another
    country's time."""
    lines = [" ".join(ln.split()) for ln in (text or "").splitlines()]
    lines = [ln for ln in lines if ln]
    found, bare = [], False
    for line, after in zip(lines, [*lines[1:], ""]):
        label = _LABEL_RE.search(line)
        if not label or label.start() > 60 or _NOT_THIS_RE.search(line[:label.start()]):
            continue
        done = bool(label["done"])
        if not done and re.search(r"\bwas\b", line[:label.start()], re.I):      # "Was expected January 3"
            continue
        said = line[label.start():]
        if not _DAY_RE.search(said):
            # The day is on the next line. Only for the first "Delivered": further down it is a line of the history, and
            # what follows there is the day of the step before.
            if said[label.end() - label.start():].strip(" :.") or not _DAY_RE.match(after) or (done and bare):
                bare = bare or done
                continue
            said = f"{said.rstrip(' :.')} {after}"
        bare = bare or done
        end = [*_DAY_RE.finditer(said)][-1].end()
        found.append(said[:end] + _TAIL_RE.match(said, end).group().rstrip(" ,-"))
    return " | ".join(dict.fromkeys(found[:6]))[:300]


def clue(text):
    """The lines of a page that speak of the delivery, for the bot's window when something was not found on it."""
    lines = [" ".join(ln.split())[:70] for ln in (text or "").splitlines()
             if re.search(r"track|carrier|package|ship|deliver|arriv|expect|estimat", ln, re.I)
             and not re.search(r"address|\bto\b|\bsigned\b", ln, re.I)]
    return " | ".join(dict.fromkeys(lines[:12])) or "nothing about a package"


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
