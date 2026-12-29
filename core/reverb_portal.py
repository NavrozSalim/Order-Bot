"""Fetch on a fetch laptop: download the shop's orders file from Reverb, as a person does it.

Orders that wait for shipment (https://reverb.com/my/selling/orders?status=awaiting_shipment) -> Export -> Orders ->
Download Export. The web app also takes the orders of the last days that are shipped or not paid. When the file has only
the waiting orders, the bot exports the page with all orders too and adds the others from it. This second step is extra:
when it does not work, the waiting orders are still sent.

It works in the laptop's normal Chrome (``own_chrome.py``), in the profile that is signed in to the shop. This code
never types a password and never solves a captcha: on a sign-in page or a "are you human" page it beeps, tells the web
app, and waits for the person at the laptop. On Reverb's "please wait, return in a couple minutes" page it waits those
minutes first.
"""
import csv
import json
import re
import shutil
import time
from pathlib import Path
from urllib.parse import urlsplit

from .attention import notify, wait_for_human
from .browser import ROOT
from .own_chrome import FEW, OwnChrome
from .portal import PortalError

ORDERS_URL = "https://reverb.com/my/selling/orders"
TO_SHIP_URL = f"{ORDERS_URL}?status=awaiting_shipment"
SIGN_IN_PARTS = ("/signin", "/sign_in", "/sign-in", "/login", "/signup")
READY_SECONDS = 45          # the orders page builds itself after loading
DOWNLOAD_SECONDS = 180      # Reverb prepares the file after the click
PLEASE_WAIT_SECONDS = 180   # what Reverb asks for ("a couple minutes")
PLEASE_WAIT_TRIES = 2
SHOP_FILE = "shop.json"

EXPORT = re.compile(r"^\s*Export\s*$", re.I)
EXPORT_WORD = re.compile(r"\bExport\b", re.I)  # a longer name: "Export orders", or with the name of its little icon
ORDERS = re.compile(r"^\s*Orders\b", re.I)
DOWNLOAD = re.compile(r"^\s*Download Export\s*$", re.I)
BUTTONS = ("button", "link", "menuitem", "text", "other")
# Where Reverb goes after a sign-in: its home page or the seller's pages. Not a page in the middle of signing in.
SIGNED_IN_PATH = re.compile(r"^(/[a-z]{2}(-[a-z]{2})?)?(/my(/.*)?)?/?$", re.I)
SHOP_PATH = re.compile(r"^(?:/[a-z]{2}(?:-[a-z]{2})?)?/shop/([^/]+)/?$", re.I)
DONE_STATUSES = ("shipped", "picked up", "received", "cancel")  # an order with one of these does not wait for shipment
FILE_COLUMNS = {"order id", "sku", "buyer name", "order source"}  # what the web app knows a Reverb orders file by


def laptop_config(root=ROOT):
    try:
        data = json.loads((Path(root) / "agent.json").read_text(encoding="utf-8-sig"))
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}


def reverb_chrome(root=ROOT, **options):
    """The normal Chrome of this laptop, in the profile chosen in the setup."""
    cfg = laptop_config(root)
    profile = str(cfg.get("chrome_profile") or "").strip()
    if not profile:
        raise PortalError("No Chrome profile is chosen for the Reverb shop of this account. Run its setup file again and "
                          "pick the profile.")
    return OwnChrome(profile, chrome_path=str(cfg.get("chrome_path") or ""), **options)


def _address(view):
    """The page's address in parts. The address bar leaves out https://."""
    return urlsplit(view.url if "://" in view.url or not view.url else f"https://{view.url}")


def page_state(view):
    """'loading', 'signed out', 'please wait', 'human check' or 'open' for what the page shows."""
    at = _address(view)
    host, path = (at.hostname or "").lower(), at.path.lower()
    if not host:
        return "loading"
    if host != "reverb.com" and not host.endswith(".reverb.com"):
        return "signed out"  # Google, Apple or Facebook, in the middle of a sign-in
    if any(p in path for p in SIGN_IN_PARTS):
        return "signed out"
    if not view.nodes:
        return "loading"
    text = view.text
    if re.search(r"return to the site in a couple (?:of )?minutes", text, re.I):
        return "please wait"
    if re.search(r"are you human|i['\u2019]m not a robot|verify you are human", text, re.I) \
            or re.search(r"just a moment|are you human", view.title, re.I):
        return "human check"
    return "open"


PROBLEMS = {
    "signed out": "Sign-in needed: Reverb is signed out",
    "human check": "Reverb asks 'are you human'",
    "please wait": "Reverb keeps saying 'please wait'",
}


def past_the_problem(view):
    """True when the person is done: Reverb is open, and not on a page in the middle of signing in."""
    return page_state(view) == "open" and bool(SIGNED_IN_PATH.match(_address(view).path or "/"))


def export_button(view):
    """The button with the word Export on it: by its name, else by the word itself (Reverb can name the button
    differently), else by a name with the word in it. 'Download Export' last: that is the button inside the box, but
    also what Export is called when the name of its download icon counts."""
    longer = [n for n in view.nodes if n.kind in ("button", "menuitem", "combobox") and EXPORT_WORD.search(n.name)]
    return view.find(EXPORT, *BUTTONS) or next((n for n in longer if not DOWNLOAD.search(n.name)), None) \
        or next(iter(longer), None)


def download_button(view, export=None):
    found = [n for kind in BUTTONS for n in view.nodes if n.kind == kind and DOWNLOAD.search(n.name)]
    if export is not None and DOWNLOAD.search(export.name):  # the first one is the Export button itself
        found = found[1:]
    return found[0] if found else None


def _wait_for(page, find, seconds, state_of=None):
    """(the element or None after ``seconds``, the page then). Stops early on a sign-in or human check page."""
    for _ in range(max(1, int(seconds))):
        view = page.look()
        found = find(view)
        if found is not None or (state_of or page_state)(view) not in ("open", "loading"):
            return found, view
        page.wait_for_timeout(1000)
    return None, view


def show_buttons(view):
    """What the bot read, on its window, to see what Reverb changed. No links or other words: they name buyers."""
    names = list(dict.fromkeys(n.name[:40] for n in view.nodes if n.kind in ("button", "radio", "menuitem") and n.name))
    print(f"[reverb] {view.note or f'{len(view.nodes)} things read on the page'}. Buttons: "
          f"{', '.join(names[:40]) or 'none'}", flush=True)
    export = list(dict.fromkeys(f"{n.kind} '{n.name[:60]}'" for n in view.nodes if EXPORT_WORD.search(n.name)))
    print(f"[reverb] With the word Export: {', '.join(export[:12]) or 'nothing'}", flush=True)


def no_export(view):
    """What to tell the person when the page is open and the bot does not find its Export button."""
    if len(view.nodes) < FEW:
        return ("Reverb is open on the laptop, but Chrome does not let the bot see what is on the page. Close all Chrome "
                "windows on the laptop once, then try again.")
    return ("The Export button was not found on the Reverb orders page. "
            f"The page shown was {view.url.split('?')[0] or 'empty'}.")


def open_orders_page(page, url=TO_SHIP_URL):
    """Open the orders that wait for shipment and return (the Export button, the page, its address). Waits for the person
    when Reverb asks for one. A page without Export, as a shop with nothing to ship can have: the page with all orders."""
    waited = asked = reloads = 0
    page.open(url)
    while True:
        button, view = _wait_for(page, export_button, READY_SECONDS)
        state = page_state(view)
        if button is not None and state == "open":
            return button, view, url
        if state in ("open", "loading"):
            if url != ORDERS_URL and len(view.nodes) >= FEW:
                print("[reverb] no Export button on the page with the orders to ship; the bot opens all orders", flush=True)
                url = ORDERS_URL
            elif reloads:
                show_buttons(view)
                raise PortalError(no_export(view))
            else:
                reloads += 1
        elif state == "please wait" and waited < PLEASE_WAIT_TRIES:
            waited += 1
            notify(f"Reverb says 'please wait'. The bot tries again by itself in {PLEASE_WAIT_SECONDS // 60} minutes")
            page.wait_for_timeout(PLEASE_WAIT_SECONDS * 1000)
            notify("")
        else:
            asked += 1
            problem = PROBLEMS[state]
            if asked > 3 or not wait_for_human(page, problem, lambda: not past_the_problem(page.look())):
                raise PortalError(f"{problem}. Nothing was fetched. Finish it in Chrome on the laptop (the desktop icon "
                                  "'Reverb sign-in' opens the right page), then click Fetch again.")
        page.open(url)


def choose_orders(page, view):
    """Tick 'Orders' in the Export box (it is ticked already unless someone changed it)."""
    for mouse in (False, True):
        radio = view.find(ORDERS, "radio")
        if radio is None or radio.on:
            return view
        page.press(radio, mouse)
        page.wait_for_timeout(1000)
        view = page.look()
    radio = view.find(ORDERS, "radio")
    if radio is not None and not radio.on:
        raise PortalError("'Orders' could not be ticked in Reverb's Export box. Nothing was fetched.")
    return view


def is_orders_file(path, columns=frozenset(FILE_COLUMNS)):
    """True for Reverb's orders file, so that nothing else in the Downloads folder is ever taken."""
    if path.suffix.lower() == ".csv":
        with open(path, encoding="utf-8-sig", errors="replace", newline="") as fh:
            header = next(csv.reader(fh), [])
    else:
        import openpyxl

        try:
            book = openpyxl.load_workbook(path, read_only=True)
        except OSError:
            raise
        except Exception:
            return False
        try:
            header = next(book.worksheets[0].iter_rows(max_row=1, values_only=True), ())
        finally:
            book.close()
    return columns <= {str(c or "").strip().lower() for c in header}


def download_export(page, export, dest_dir):
    """Export -> Orders -> Download Export. Chrome saves the file in Downloads; it is moved to ``dest_dir``."""
    if page.asks_where_to_save():
        raise PortalError("Chrome on the laptop asks where to save each file, so the bot cannot download. In Chrome: "
                          "Settings, Downloads, switch off 'Ask where to save each file before downloading'. "
                          "Then click Fetch again.")
    button = None
    for mouse in (False, False, True):
        page.press(export, mouse)
        button, view = _wait_for(page, lambda v, pressed=export: download_button(v, pressed), 8)
        if button is not None or page_state(view) not in ("open", "loading"):
            break
        export = export_button(view) or export
    if button is None:
        show_buttons(view)
        raise PortalError("'Download Export' did not show after clicking Export on Reverb. Nothing was fetched.")
    button = download_button(choose_orders(page, view), export) or button
    before = page.files()
    page.press(button)
    path = page.take_download(before, is_orders_file, dest_dir, DOWNLOAD_SECONDS)
    if path is None:
        raise PortalError(f"No Reverb orders file came in Downloads within {DOWNLOAD_SECONDS // 60} minutes. "
                          "Click Fetch again.")
    return path


def read_shop(view):
    """The signed-in shop's name in Reverb's address (reverb.com/shop/<name>), or '' when the page does not show it.
    Only the header and the menu, which come before the Export button, and only when they name exactly one shop."""
    export, names = export_button(view), set()
    for node in view.nodes:
        if export is not None and node is export:
            break
        found = SHOP_PATH.match(urlsplit(node.value).path) if node.kind == "link" else None
        if found:
            names.add(found[1].lower())
    return names.pop()[:80] if len(names) == 1 else ""


def saved_shop(root=ROOT):
    try:
        return str(json.loads((Path(root) / SHOP_FILE).read_text(encoding="utf-8")).get("reverb") or "")
    except Exception:
        return ""


def save_shop(shop, root=ROOT):
    (Path(root) / SHOP_FILE).write_text(json.dumps({"reverb": shop}), encoding="utf-8")


def check_shop(view, root=ROOT):
    """Stop when another shop is signed in than the one this laptop was set up with. The web app also checks the
    file's order numbers against the owner's other stores, for a page that does not show the shop. Returns whether the
    page showed the shop."""
    shop, known = read_shop(view), saved_shop(root)
    if not shop:
        print("[reverb] the page does not show the shop's name; the app checks the order numbers instead", flush=True)
    elif not known:
        save_shop(shop, root)
        print(f"[reverb] this laptop fetches the shop {shop}", flush=True)
    elif shop != known:
        raise PortalError(f"Wrong shop: Chrome is signed in to '{shop}' on Reverb, this laptop is set up for "
                          f"'{known}'. Nothing was fetched. Sign in to the right shop, or run the setup file again.")
    return bool(shop)


def read_orders(path):
    """(the header, the rows) of Reverb's orders file."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = [row for row in csv.reader(fh) if any(row)]
    return rows[0], rows[1:]


def column(header, name):
    return [h.strip().lower() for h in header].index(name)


def only_to_ship(path):
    """True when no order in the file is shipped or canceled: Reverb gave only what the page showed. False when the file
    has the shop's other orders too, then there is nothing left to add."""
    header, rows = read_orders(path)
    at = column(header, "order status")
    return not any(" ".join(row[at].lower().replace("_", " ").split()).startswith(DONE_STATUSES)
                   for row in rows if len(row) > at)


def add_rows(path, more):
    """Put the orders of ``more`` that are not in ``path`` yet at its end. Returns how many orders."""
    (header, rows), (other, others) = read_orders(path), read_orders(more)
    if header != other:
        raise ValueError("the two files have different columns")
    at = column(header, "order id")
    known = {row[at] for row in rows}
    new = [row for row in others if row[at] not in known]
    if new:
        both = Path(more).with_name("both.csv")
        with open(both, "w", encoding="utf-8-sig", newline="") as fh:
            csv.writer(fh).writerows([header, *rows, *new])
        both.replace(path)  # only a complete file takes the place of the first one
    return len({row[at] for row in new})


def add_other_orders(page, path, dest_dir, shop_seen):
    """Add the shop's other orders to the file with the waiting ones. Returns a note for the web app. It never waits for a
    person, and what goes wrong is only a note: the waiting orders are in the file already. Except when the page did not
    show the shop: then only the numbers of its older orders tell the web app whose orders these are."""
    more_dir, why = Path(dest_dir) / "all", ""
    try:
        if not only_to_ship(path):
            return ""
        page.open(ORDERS_URL)
        export, view = _wait_for(page, export_button, READY_SECONDS)
        state = page_state(view)
        if state in PROBLEMS:
            why = PROBLEMS[state]
        elif export is None:
            why = "the page with all orders did not open"
        else:
            more_dir.mkdir(exist_ok=True)
            added = add_rows(path, download_export(page, export, more_dir))
            print(f"[reverb] {added} other orders added from the page with all orders", flush=True)
            return ""
    except Exception as e:
        print(f"[reverb] page with all orders not read: {type(e).__name__}: {e}", flush=True)
        why = "the page with all orders could not be exported"
    finally:
        shutil.rmtree(more_dir, ignore_errors=True)  # customer addresses never stay
    if not shop_seen:
        Path(path).unlink(missing_ok=True)
        raise PortalError(f"Reverb does not show which shop is signed in, and {why}, so the app cannot check whose orders "
                          "these are. Nothing was fetched. Click Fetch again.")
    return f"Reverb orders of the last 2 days that are shipped or not paid were not read this time: {why}."


def fetch_reverb_file(dest_dir, root=ROOT, chrome=reverb_chrome):
    """Open Reverb in the laptop's normal Chrome and download the orders file: the orders that wait for shipment, and the
    others. Returns (the file's path, a note)."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    page = chrome(root)
    try:
        export, view, url = open_orders_page(page)
        shop_seen = check_shop(view, root)
        path = download_export(page, export, dest_dir)
        note = add_other_orders(page, path, dest_dir, shop_seen) if url == TO_SHIP_URL else ""
    except PortalError:
        raise
    except Exception as e:
        raise PortalError(f"The Reverb fetch stopped: {type(e).__name__}: {' '.join(str(e).split())[:250]}") from None
    finally:
        try:
            page.close()
        except Exception:
            pass
    print(f"[reverb] orders file downloaded in {int(time.monotonic() - started)} s", flush=True)
    return path, note
