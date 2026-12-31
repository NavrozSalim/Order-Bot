"""Fetch on a fetch laptop: the shop's open Etsy orders, with the owner's Chrome extension.

Etsy gives this shop no orders file, so the extension in ``etsy-extension`` reads the orders page
(https://www.etsy.com/your/orders/sold) and saves a CSV in Downloads. The bot opens that page in the laptop's normal
Chrome (``own_chrome.py``), presses the extension's button by its name, reads the line next to it until it is done,
and takes the file.

The extension is loaded once by hand in the Chrome profile that is signed in to Etsy; Chrome does not let a program do
that. The bot never types a password and never solves a captcha: it beeps, tells the web app and waits for the person, with
the Chrome window open. When the person is done it reads the orders from the start: the ones it opened under the check can
be missing.

After the open orders the bot opens the Completed tab, where the same button saves the shipped and canceled orders of the
last 2 days. The web app adds those it does not have yet and never buys them by itself. This second step is extra: whatever
goes wrong there, the open orders are still sent, and a person gets only a few minutes there.
"""
import csv
import functools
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
SHIPPED_URL = "https://www.etsy.com/your/orders/sold/completed"
BUTTON = re.compile(r"^\s*SellerPilot: download open orders\s*$", re.I)       # etsy-extension/page-button.js
SHIPPED_BUTTON = re.compile(r"^\s*SellerPilot: download shipped orders\s*$", re.I)
ANY_STATUS = "in any status"  # what the extension says there since 1.3.0; before, it left the canceled orders out
RELOAD = "On the laptop open chrome://extensions and click the reload arrow of OrderHarvest once"
LINE = re.compile(r"^\s*SellerPilot (ready|working|done|problem): (.*)$", re.I | re.S)
READY_SECONDS = 45
START_SECONDS = 20          # the button answers at once; an older page may need a second press
READ_MINUTES = 30           # orders are opened one after the other, with pauses
ASK_TIMES = 3               # for a sign-in or a check, in one Fetch and tab
SHIPPED_WAIT_MINUTES = 3    # for a person on the Completed tab: the open orders wait for it to be sent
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


class TabNotOpen(PortalError):
    """The Completed tab cannot be read; the text says why."""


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


def open_orders_page(page, root=ROOT):
    """Open the orders page and return the extension's button."""
    for _ in range(2):
        page.open(ORDERS_URL)
        button, view = _wait_for(page, button_in, READY_SECONDS, page_state)
        if page_state(view) in PROBLEMS:
            raise PersonNeeded(page_state(view))
        if button is not None:
            return button
    raise PortalError(no_button(view, root))


def person_done(page, needed, minutes=None):
    """Leave the window to the person until the sign-in or the check is done. False when nobody did it in time."""
    words = HUMAN_CHECK.search(page.look().text)
    if words:
        print(f"[etsy] the page says: {words[0]}", flush=True)
    clear = 0

    def still_there():
        nonlocal clear
        clear = clear + 1 if past_the_problem(page.look()) else 0
        return clear < 2    # a check that loads again after a wrong try is gone for a moment
    return attention.wait_for_human(page, needed.problem, still_there, minutes)


def drop_unfinished(page, before, dest_dir):
    """A read that a check interrupted can still have saved its file: customer addresses never stay in Downloads."""
    path = page.take_download(before, functools.partial(is_orders_file, columns=FILE_COLUMNS), dest_dir, 1)
    if path is not None:
        path.unlink(missing_ok=True)


def read_orders(page, open_tab, dest_dir, minutes=None):
    """Open a tab (``open_tab()`` gives its button) and save its orders. Returns what ``save_orders`` returns. When Etsy
    asks for a person, also in the middle, the bot waits for them and then reads from the start."""
    before, needed = page.files(), None
    for _ in range(ASK_TIMES + 1):
        if needed:
            if not person_done(page, needed, minutes):
                break
            print("[etsy] done on the laptop; the orders are read from the start", flush=True)
        try:
            button = open_tab()
            if needed:
                drop_unfinished(page, before, dest_dir)
            return save_orders(page, button, dest_dir)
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
            raise PortalError(f"The orders extension stopped: {text} Nothing was fetched.")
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
    found = re.search(r"(?:Left out|Etsy shows) \d.*", note)
    return found[0] if found else ""


def add_rows(path, more):
    """Put the orders of ``more`` that are not in ``path`` yet at the end of ``path``. Returns how many orders. They come
    from the Completed tab: one that is called open there was not read well and must not be bought, so it is left out."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        columns, rows = reader.fieldnames, list(reader)
    with open(more, encoding="utf-8-sig", newline="") as fh:
        known = {row["Order ID"] for row in rows}
        new = [row for row in csv.DictReader(fh)
               if row["Order ID"] not in known and (row.get("Status") or "").strip().lower() not in ("", "open")]
    if new:
        both = Path(more).with_name("both.csv")
        with open(both, "w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, columns, restval="", extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows + new)
        both.replace(path)  # only a complete file takes the place of the open orders
    return len({row["Order ID"] for row in new})


def add_shipped_orders(page, path, dest_dir):
    """Add the shipped and canceled orders of the last days to the file. Returns a note for the web app. Never raises, and
    waits only a short time for a person: the open orders are in the file already."""
    not_read = "Etsy orders of the last 2 days that are shipped or canceled were not read this time"
    shipped_dir = Path(dest_dir) / "shipped"
    older = False

    def open_tab():
        nonlocal older
        page.open(SHIPPED_URL)
        button, view = _wait_for(page, lambda v: v.find(SHIPPED_BUTTON, "button"), READY_SECONDS, page_state)
        if page_state(view) in PROBLEMS:
            raise PersonNeeded(page_state(view))
        if button is None:
            if button_in(view) is not None:  # Chrome keeps the extension it loaded until it is reloaded by hand
                raise TabNotOpen(f"Chrome still has the older orders extension. {RELOAD}")
            raise TabNotOpen("the Completed tab did not open")
        older = ANY_STATUS not in line_in(view)[1]
        return button

    try:
        shipped_dir.mkdir(exist_ok=True)
        more, note = read_orders(page, open_tab, shipped_dir, min(attention.wait_minutes(), SHIPPED_WAIT_MINUTES))
        print(f"[etsy] {add_rows(path, more)} orders of the last days added from the Completed tab", flush=True)
        return " ".join(filter(None, [
            f"Completed tab: {left_out(note)}" if left_out(note) else "",
            f"Canceled Etsy orders were not read: Chrome still has the older orders extension. {RELOAD}." if older else ""]))
    except PersonNeeded as e:
        return f"{not_read}: {e.problem}."
    except TabNotOpen as e:
        return f"{not_read}: {e}."
    except Exception as e:
        print(f"[etsy] Completed tab not read: {type(e).__name__}: {e}", flush=True)
        return f"{not_read}."
    finally:
        shutil.rmtree(shipped_dir, ignore_errors=True)  # customer addresses never stay


def fetch_etsy_file(dest_dir, root=ROOT, chrome=etsy_chrome):
    """Open Etsy in the laptop's normal Chrome and take the open orders, and the shipped and canceled ones of the last
    days. Returns (the file's path, a note)."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    page = chrome(root)
    try:
        path, note = read_orders(page, lambda: open_orders_page(page, root), dest_dir)
        shipped_note = add_shipped_orders(page, path, dest_dir)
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
    return path, " ".join(filter(None, [left_out(note), shipped_note]))
