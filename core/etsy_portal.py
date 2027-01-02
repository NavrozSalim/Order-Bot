"""Fetch on a fetch laptop: the shop's new Etsy orders, with the owner's Chrome extension.

Etsy gives this shop no orders file, so the extension in ``etsy-extension`` reads the orders page
(https://www.etsy.com/your/orders/sold) and saves a CSV in Downloads. The bot opens that page in the laptop's normal
Chrome (``own_chrome.py``), presses Etsy's New tab and then the extension's button, both by their names, reads the line
next to the button until it is done, and takes the file. Etsy's other tabs are never read.

The web app sends the first day to fetch (since 2027-01-01 a day before every order) and the numbers of the orders it has
already (``wanted``). They go to the extension at the end of the page's address, and it opens only the other orders. Of
the orders that the web app has, the file gets only the Ship by day, which the shop can change on Etsy.

The extension is loaded once by hand in the Chrome profile that is signed in to Etsy; Chrome does not let a program do
that. The bot never types a password and never solves a captcha: it beeps, tells the web app and waits for the person, with
the Chrome window open. When the person is done it reads the orders from the start: the ones it opened under the check can
be missing.

Etsy draws its list in steps and can be slow, so a read can miss orders. The extension compares its count with the number on
the New tab and names what it left out. When orders are missing, the bot reads the list again for only those.
"""
import csv
import functools
import json
import math
import re
import shutil
import time
from pathlib import Path

from . import attention
from .browser import ROOT
from .own_chrome import FEW, OwnChrome
from .portal import PortalError
from .reverb_portal import _address, _wait_for, is_orders_file, laptop_config

ORDERS_URL = "https://www.etsy.com/your/orders/sold"
BUTTON = re.compile(r"^\s*SellerPilot: download open orders\s*$", re.I)       # etsy-extension/page-button.js
NEW_TAB = re.compile(r"^\s*New(?:\s*\(?\d[\d,]*\)?)?(?:\s+orders?)?\s*$", re.I)    # "New 12"
TAB_NAMES = re.compile(r"^\s*(?:all|new|completed)\b", re.I)
TAB_KINDS = ("tab", "link", "button", "radio")
OLD_EXTENSION = ("Chrome still has the older orders extension, which can miss orders. On the laptop open "
                 "chrome://extensions and click the reload arrow of OrderHarvest once.")
NO_NEW_TAB = ("The New tab was not found on Etsy's orders page, so the orders were read from the tab that Etsy opened. "
              "Check that they are all new before you buy them.")
LINE = re.compile(r"^\s*SellerPilot (ready|working|done|problem): (.*)$", re.I | re.S)
READY_SECONDS = 45
TAB_SECONDS = 15            # Etsy draws its tabs a moment after the page
LIST_SECONDS = 4            # the list changes after New is pressed: at least this long, and until it stays the same
LIST_MOST_SECONDS = 20
PAGE_ORDERS = 20            # Etsy shows 20 or more orders on one page of the list
ORDER_NUMBER = re.compile(r"#\s?(\d{9,11})\b")
READ_AGAIN = 2              # times at most in one Fetch, and only while that finds more
MISSING = re.compile(r"Etsy shows \d+ new|Page \d+ of the list|\(no (?!SKU)[^)]*\)")   # a listing can really have no SKU
ONLY_READ = re.compile(r"Etsy shows \d+ new orders?, but only (\d+) could be read")
START_SECONDS = 20          # the button answers at once; an older page may need a second press
READ_MINUTES = 30           # orders are opened one after the other, with pauses
ASK_TIMES = 3               # for a sign-in or a check, in one Fetch
KNOWN_ORDERS = 600          # order numbers in the page's address at most (Windows allows 32,000 characters)
SILENT_MINUTES = 4          # the line next to the button changes with every order
FILE_COLUMNS = frozenset({"order id", "ship by date", "street address", "zip code", "sku"})
SIGN_IN_PARTS = ("/signin", "/sign-in", "/join", "/login")
SIGNED_IN_PATH = re.compile(r"^/(your(/.*)?)?$", re.I)
EXTENSION_FOLDER = "etsy-extension"

PROBLEMS = {
    "signed out": "Sign-in needed: Etsy is signed out",
    "human check": "Etsy asks to check that you are human",
}
HUMAN_CHECK = re.compile(r"verify (?:that )?you(?:'|\u2019)?(?: a)?re (?:a )?human|are you (?:a )?human|verification required|"
                         r"slide (?:right )?to (?:secure|complete)|not a robot|unusual activity from your", re.I)


class PersonNeeded(PortalError):
    """Etsy shows a sign-in or a check instead of the orders."""

    def __init__(self, state):
        self.problem = PROBLEMS[state]
        super().__init__(f"{self.problem}. Nothing was fetched. Click Fetch again and finish it in the Chrome window that "
                         "opens on the laptop: the bot waits for you there.")


class NothingRead(PortalError):
    """There are orders on the page, and the extension could not read any."""


def extension_folder(root=ROOT):
    return Path(root) / EXTENSION_FOLDER


def etsy_chrome(root=ROOT, **options):
    """The normal Chrome of this laptop, in the profile that is signed in to the Etsy shop."""
    cfg = laptop_config(root)
    profile = str(cfg.get("etsy_chrome_profile") or "").strip()
    if not profile:
        raise PortalError("Etsy is not set up on this laptop yet. Run the setup file again and pick the Chrome profile "
                          "that is signed in to the Etsy shop.")
    return OwnChrome(profile, chrome_path=str(cfg.get("chrome_path") or ""), **options)


def page_state(view):
    """'loading', 'signed out', 'human check' or 'open' for what the page shows."""
    at = _address(view)
    host, path = (at.hostname or "").lower(), at.path.lower()
    if not host:
        return "loading"
    if host != "etsy.com" and not host.endswith(".etsy.com"):
        return "signed out"  # Google, Apple or Facebook, in the middle of a sign-in
    if any(p in path for p in SIGN_IN_PARTS):
        return "signed out"
    if not view.nodes:
        return "loading"
    if HUMAN_CHECK.search(view.text):
        return "human check"
    return "open"


def past_the_problem(view):
    return page_state(view) == "open" and bool(SIGNED_IN_PATH.match(_address(view).path or "/"))


def button_in(view):
    return view.find(BUTTON, "button")


def line_in(view):
    """(state, text) of the line next to the button; ('', '') when the page does not show it."""
    for node in view.nodes:
        found = LINE.match(node.name)
        if found:
            return found[1].lower(), " ".join(found[2].split())
    return "", ""


def no_button(view, root=ROOT):
    """What to tell the person when the page is open and the extension's button is not on it."""
    if len(view.nodes) < FEW:
        return ("Etsy is open on the laptop, but Chrome does not let the bot see what is on the page. Close all Chrome "
                "windows on the laptop once, then try again.")
    return ("The orders extension is not in this Chrome profile yet. In Chrome open chrome://extensions, switch on "
            f"Developer mode, click Load unpacked and choose the folder {extension_folder()}. Then try again.")


def orders_address(wanted=None):
    """The orders page, with what the web app wants from it for the extension (etsy-extension/fetch-options.js)."""
    since = str((wanted or {}).get("since") or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        return ORDERS_URL
    known = [k for k in dict.fromkeys(map(str, wanted.get("known") or ())) if re.fullmatch(r"\d{8,12}", k)]
    return "_".join([f"{ORDERS_URL}#sellerpilot", since, *known[:KNOWN_ORDERS]])


def new_tab_in(view):
    """Etsy's New tab. It shows how many orders it has, which tells it from a "New" label elsewhere on the page."""
    found = [n for kind in TAB_KINDS for n in view.nodes if n.kind == kind and NEW_TAB.match(n.name)]
    return next((n for n in found if re.search(r"\d", n.name)), found[0] if found else None)


def extension_is_new(view):
    """Chrome keeps the version of the extension that it loaded; the bot updates only the files."""
    version = json.loads((extension_folder() / "manifest.json").read_text(encoding="utf-8"))["version"]
    return f"(version {version})" in line_in(view)[1]


def wait_for_list(page, count):
    """Wait until Etsy has drawn the list: it stays the same and has the ``count`` orders of the tab, as far as one page
    goes. The extension looks at this too, so the bot goes on after a while."""
    seen, same = None, 0
    for second in range(1, LIST_MOST_SECONDS + 1):
        page.wait_for_timeout(1000)
        view = page.look()
        if page_state(view) in PROBLEMS:
            raise PersonNeeded(page_state(view))
        now = set(ORDER_NUMBER.findall(view.text))
        seen, same = now, same + 1 if now == seen else 0
        if second >= LIST_SECONDS and same >= 2 and len(now) >= min(count, PAGE_ORDERS):
            return


def open_new_orders(page, address, root=ROOT):
    """Open the orders page on Etsy's New tab. Returns (the extension's button, what to tell the person or '')."""
    button = open_orders_page(page, address, root)
    note = "" if extension_is_new(page.look()) else OLD_EXTENSION
    tab, view = _wait_for(page, new_tab_in, TAB_SECONDS, page_state)
    if page_state(view) in PROBLEMS:
        raise PersonNeeded(page_state(view))
    if tab is None:
        names = dict.fromkeys(f"{n.kind} '{n.name[:40]}'" for n in view.nodes if TAB_NAMES.match(n.name))
        print(f"[etsy] no New tab found; on the page: {', '.join(list(names)[:12]) or 'no tabs'}", flush=True)
        return button, " ".join(filter(None, [NO_NEW_TAB, note]))
    page.press(tab)
    print("[etsy] New orders opened", flush=True)
    wait_for_list(page, int(re.sub(r"\D", "", tab.name) or 0))
    button, view = _wait_for(page, button_in, READY_SECONDS, page_state)
    if page_state(view) in PROBLEMS:
        raise PersonNeeded(page_state(view))
    if button is None:
        raise PortalError(no_button(view, root))
    return button, note


def open_orders_page(page, address=ORDERS_URL, root=ROOT):
    """Open the orders page and return the extension's button."""
    for _ in range(2):
        page.open(address)
        button, view = _wait_for(page, button_in, READY_SECONDS, page_state)
        if page_state(view) in PROBLEMS:
            raise PersonNeeded(page_state(view))
        if button is not None:
            return button
    raise PortalError(no_button(view, root))


def person_done(page, needed):
    """Leave the window to the person until the sign-in or the check is done. False when nobody did it in time."""
    words = HUMAN_CHECK.search(page.look().text)
    if words:
        print(f"[etsy] the page says: {words[0]}", flush=True)
    clear = 0

    def still_there():
        nonlocal clear
        clear = clear + 1 if past_the_problem(page.look()) else 0
        return clear < 2    # a check that loads again after a wrong try is gone for a moment
    return attention.wait_for_human(page, needed.problem, still_there)


def drop_unfinished(page, before, dest_dir):
    """A read that a check interrupted can still have saved its file: customer addresses never stay in Downloads."""
    path = page.take_download(before, functools.partial(is_orders_file, columns=FILE_COLUMNS), dest_dir, 1)
    if path is not None:
        path.unlink(missing_ok=True)


def read_orders(page, wanted, dest_dir, root=ROOT):
    """Save the new orders. Returns (path, what the person has to know about them or ''). When orders are missing, the list
    is read again for only those; what the first read saved is never lost by that."""
    try:
        path, said, note = read_list(page, orders_address(wanted), dest_dir, root)
    except NothingRead as e:
        print(f"[etsy] {e} The list is read again", flush=True)
        path, said, note = read_list(page, orders_address(wanted), dest_dir, root)
    for _ in range(READ_AGAIN if (wanted or {}).get("since") else 0):  # only then the extension can be told what it has
        if not MISSING.search(said):
            break
        print("[etsy] orders are missing, so the list is read again for those", flush=True)
        again = Path(dest_dir) / "again"
        again.mkdir(exist_ok=True)
        try:
            known = [*order_numbers(path), *(wanted.get("known") or ())]
            more, now_said, _ = read_list(page, orders_address({**wanted, "known": known}), again, root, asks=0)
            added = add_orders(path, more)
        except Exception as e:  # also a closed window: the orders of the first look are there
            print(f"[etsy] the second look stopped ({' '.join(str(e).split())[:200] or type(e).__name__}). The orders of the "
                  "first one are kept", flush=True)
            break
        finally:
            shutil.rmtree(again, ignore_errors=True)  # customer addresses never stay
        print(f"[etsy] {added} more order(s) found", flush=True)
        if orders_read(now_said) >= orders_read(said):
            said = now_said
        if not added:
            break
    return path, " ".join(filter(None, [left_out(said), note]))


def orders_read(said):
    """How many orders the extension could read; all of them when it does not say that some are missing."""
    found = ONLY_READ.search(said)
    return int(found[1]) if found else math.inf


def read_rows(path):
    """(the header, the rows, which column has the order number) of an orders file."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        header, *rows = [row for row in csv.reader(fh) if row]
    return header, rows, [h.strip().lower() for h in header].index("order id")


def order_numbers(path):
    _, rows, at = read_rows(path)
    return list(dict.fromkeys(row[at] for row in rows))


def add_orders(path, more):
    """Put the orders of the second file that the first one lacks into the first one. Returns how many."""
    header, rows, at = read_rows(path)
    other, new, _ = read_rows(more)
    if other != header:
        return 0
    have = {row[at] for row in rows}
    new = [row for row in new if row[at] not in have]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows([header, *rows, *new])
    return len({row[at] for row in new})


def read_list(page, address, dest_dir, root=ROOT, asks=ASK_TIMES):
    """Read the list once. Returns (path, what the extension said, what else to tell the person). When Etsy asks for a
    person, also in the middle, the bot waits for them, ``asks`` times, and then reads from the start."""
    before, needed = page.files(), None
    for _ in range(asks + 1):
        if needed:
            if not person_done(page, needed):
                break
            print("[etsy] done on the laptop; the orders are read from the start", flush=True)
        try:
            button, note = open_new_orders(page, address, root)
            if needed:
                drop_unfinished(page, before, dest_dir)
            path, said = save_orders(page, button, dest_dir)
            return path, said, note
        except PersonNeeded as e:
            needed = e
    drop_unfinished(page, before, dest_dir)
    raise needed


def save_orders(page, button, dest_dir):
    """Press the button and wait for the file. Returns (path, what the extension said about it)."""
    if page.asks_where_to_save():
        raise PortalError("Chrome on the laptop asks where to save each file, so the bot cannot download. In Chrome: "
                          "Settings, Downloads, switch off 'Ask where to save each file before downloading'. "
                          "Then click Fetch again.")
    page.bring_to_front()  # Chrome slows a page down that is covered by another window
    wanted = functools.partial(is_orders_file, columns=FILE_COLUMNS)
    before = page.files()
    for mouse in (False, True):
        page.press(button, mouse)
        started, view = _wait_for(page, lambda v: line_in(v)[0] in ("working", "done", "problem") or None, START_SECONDS,
                                  page_state)
        if started or page_state(view) != "open":
            break
    else:
        raise PortalError("The orders extension on the Etsy page did not start. Click Fetch again.")
    said, silent = "", 0
    for _ in range(READ_MINUTES * 60 // 3):
        view = page.look()
        state, text = line_in(view)
        if page_state(view) in PROBLEMS:
            raise PersonNeeded(page_state(view))
        if state == "ready":
            raise PortalError("The Etsy page loaded again while the orders were read, so nothing was fetched. Leave the "
                              "bot's Chrome window alone during a Fetch, then click Fetch again.")
        if state == "problem":
            kind = NothingRead if "could be read" in text or "could not be read" in text else PortalError
            raise kind(f"The orders extension stopped: {text} Nothing was fetched.")
        if text and text != said:
            print(f"[etsy] {text}", flush=True)
            said, silent = text, 0
        silent += 1
        path = page.take_download(before, wanted, dest_dir, 3 if state != "done" else 30)
        if path is not None:
            state, text = line_in(page.look())  # the line is written a moment after the file
            return path, text if state == "done" else ""
        if state == "done":
            raise PortalError("The extension saved the Etsy orders, but no file came in Downloads. Click Fetch again.")
        if silent > SILENT_MINUTES * 60 // 3:
            raise PortalError(f"The orders extension stopped answering ({said or 'no message'}). Click Fetch again.")
    raise PortalError(f"The Etsy orders were not read within {READ_MINUTES} minutes. Click Fetch again.")


def left_out(note):
    """The part of the extension's last line that names orders which are not in the file."""
    found = re.search(r"(?:Left out|Placed before|Page|Etsy shows) \d.*", note)
    return found[0] if found else ""


def fetch_etsy_file(dest_dir, root=ROOT, chrome=etsy_chrome, wanted=None):
    """Open Etsy in the laptop's normal Chrome and take the new orders. ``wanted``: {"since": the first day, "known": the
    numbers of the orders the web app has}. Returns (the file's path, a note)."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    page = chrome(root)
    try:
        path, note = read_orders(page, wanted, dest_dir, root)
    except PortalError:
        raise
    except Exception as e:
        raise PortalError(f"The Etsy fetch stopped: {type(e).__name__}: {' '.join(str(e).split())[:250]}") from None
    finally:
        try:
            page.close()
        except Exception:
            pass
    print(f"[etsy] orders file saved in {int(time.monotonic() - started)} s", flush=True)
    return path, note
