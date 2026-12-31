"""Upload tracking on a fetch laptop: put a tracking number on its Reverb order, as a person does it.

The order's own page -> Add Tracking Info -> Shipping Provider, Tracking Number -> Add Tracking
(https://help.reverb.com/hc/en-us/articles/41988420768667-How-to-enter-tracking-information-on-an-order).
"Send tracking information to buyer" stays as Reverb sets it: ticked. Reverb emails the buyer, so this cannot be taken
back. Add Tracking is therefore clicked once, and only when the page is the page of this order and the form shows exactly
this carrier and this number. Then the order is opened again to see that Reverb shows the number.

It works in the laptop's normal Chrome (``own_chrome.py``), only for the numbers the user clicked Upload for in the web app.
Like the fetch it never types a password and never solves a captcha: it waits for the person at the laptop.
"""
import random
import re
import time
from pathlib import Path

import openpyxl

from .attention import notify, wait_for_human
from .browser import ROOT
from .portal import PortalError
from .reverb_portal import (ORDERS_URL, PLEASE_WAIT_SECONDS, PLEASE_WAIT_TRIES, PROBLEMS, READY_SECONDS, _address,
                            page_state, past_the_problem, reverb_chrome)

FORM_SECONDS = 15       # the form opens after the click
SAVED_SECONDS = 45      # Reverb saves the number and closes the form
COLUMNS = ["order_ref", "invoice", "tracking_number", "upload_status", "upload_note"]
ADD_INFO = re.compile(r"^\s*Add Tracking Info\s*$", re.I)
ADD = re.compile(r"^\s*Add Tracking\s*$", re.I)
PROVIDER = re.compile(r"shipping provider|carrier", re.I)
NUMBER = re.compile(r"tracking\s*(?:number|#)", re.I)
PUSH = ("button", "link")
COMPLAINT = re.compile(r"\b(invalid|not valid|required|can['\u2019]t be|cannot be|try again|went wrong|unable to|must be)\b", re.I)


class NotUploaded(PortalError):
    """This number was not put on Reverb; the next order can still be tried."""


def norm(text):
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def shows(view, number):
    """True when the page shows this tracking number (as words or as the link to the carrier), not only in a text box."""
    want = norm(number)
    return len(want) >= 6 and any(want in norm(n.name) or (n.kind == "link" and want in norm(n.value))
                                  for n in view.nodes if n.kind not in ("edit", "document"))


def is_order_page(view, order):
    return _address(view).path.rstrip("/").rsplit("/", 1)[-1] == order


def opener(view):
    return [n for n in view.nodes if n.kind in PUSH and ADD_INFO.search(n.name)]


def form(view):
    """(the carrier list, the number box, the Add Tracking buttons) of the open form; None for a part that is not there."""
    box = view.find(NUMBER, "edit")
    above = view.nodes[:next((i for i, n in enumerate(view.nodes) if n is box), 0)]
    # The list with that name, else the one right above the number box. The page's search box can be a list too.
    lists = [n for n in above if n.kind == "combobox" and not re.search(r"search", n.name, re.I)]
    provider = view.find(PROVIDER, "combobox") or (lists[-1] if lists else None)
    return provider, box, [n for n in view.nodes if n.kind in PUSH and ADD.search(n.name)]


def what_is_there(view):
    """The page's buttons and lists, for the bot's window. No other words: they name the buyer."""
    names = list(dict.fromkeys(f"{n.kind} '{n.name[:40]}'" for n in view.nodes
                               if n.kind in ("button", "combobox", "edit", "radio", "checkbox") and n.name))
    print(f"[reverb] {view.note or f'{len(view.nodes)} things read on the page'}: {', '.join(names[:40]) or 'none'}", flush=True)


def open_order(page, order, number):
    """Open the order's own page. Returns what it shows once it has Add Tracking Info or already shows the number."""
    url = f"{ORDERS_URL}/{order}"
    waited = asked = reloads = 0
    page.open(url)
    while True:
        for _ in range(READY_SECONDS):
            view = page.look()
            state = page_state(view)
            if state not in ("open", "loading") or (
                    state == "open" and is_order_page(view, order) and (opener(view) or shows(view, number))):
                break
            page.wait_for_timeout(1000)
        else:
            if reloads:
                what_is_there(view)
                if not is_order_page(view, order):
                    raise NotUploaded(f"Reverb did not open the page of order {order}. The shop that is signed in on the "
                                      "laptop may be another one.")
                raise NotUploaded("Reverb has no Add Tracking Info button on this order. It may be shipped already, "
                                  "cancelled, or have another tracking number.")
            reloads += 1
            page.open(url)
            continue
        if state == "open":
            return view
        if state == "please wait" and waited < PLEASE_WAIT_TRIES:
            waited += 1
            notify(f"Reverb says 'please wait'. The bot tries again by itself in {PLEASE_WAIT_SECONDS // 60} minutes")
            page.wait_for_timeout(PLEASE_WAIT_SECONDS * 1000)
            notify("")
        else:
            asked += 1
            problem = PROBLEMS[state]
            if asked > 3 or not wait_for_human(page, problem, lambda: not past_the_problem(page.look())):
                raise PortalError(f"{problem}. Finish it in Chrome on the laptop (the desktop icon 'Reverb sign-in' opens the "
                                  "right page), then click Upload again.")
        page.open(url)


def wait_form(page):
    for _ in range(FORM_SECONDS):
        view = page.look()
        provider, box, add = form(view)
        if provider is not None and box is not None and add:
            return view
        page.wait_for_timeout(1000)
    return None


def open_form(page, view):
    buttons = opener(view)
    if len(buttons) != 1:       # more than one order on the page: never guess which one it is
        what_is_there(view)
        raise NotUploaded(f"The page shows {len(buttons)} Add Tracking Info buttons, so the bot does not know which one is "
                          "this order's.")
    for mouse in (False, True):
        page.press(buttons[0], mouse)
        shown = wait_form(page)
        if shown is not None:
            return shown
        buttons = opener(page.look()) or buttons
    what_is_there(page.look())
    raise NotUploaded("Reverb's tracking form did not open, or is not the one the bot knows.")


def choose_provider(page, view, wanted):
    """Pick the carrier in Reverb's list and read it back."""
    def chosen(v):
        box = form(v)[0]
        return box is not None and norm(box.value) == norm(wanted)

    options = []
    for way in ("pick", "pick", "type"):
        if chosen(view):
            return view
        provider = form(view)[0]
        if way == "pick":
            page.press(provider)
            page.wait_for_timeout(1000)
            view = page.look()
            start = next((i for i, n in enumerate(view.nodes) if n.kind == "combobox" and n.name == provider.name), 0)
            options = [n for n in view.nodes[start + 1:] if n.kind in ("other", "menuitem", "text") and n.name]
            option = next((n for n in options if norm(n.name) == norm(wanted)), None)
            if option is not None:
                page.pick(option)
        else:
            page.type_keys(provider, f"{wanted}\t")     # Tab closes the list; Enter could send the form
        page.wait_for_timeout(1000)
        view = page.look()
    if chosen(view):
        return view
    now = form(view)[0]
    what_is_there(view)
    print(f"[reverb] in the carrier list: {', '.join(dict.fromkeys(n.name[:30] for n in options[:40])) or 'nothing read'}",
          flush=True)
    raise NotUploaded(f"The carrier '{wanted}' could not be chosen in Reverb's Shipping Provider list (it shows "
                      f"'{now.value if now else '?'}'). If Reverb calls it something else, set the name in Upload tracking, "
                      "Couriers.")


def fill_number(page, view, number):
    for way in (page.fill, page.type_keys):
        way(form(view)[1], number)
        page.wait_for_timeout(700)
        view = page.look()
        box = form(view)[1]
        if box is not None and norm(box.value) == norm(number):
            return view
    raise NotUploaded("The tracking number could not be typed in Reverb's form.")


def wait_saved(page, before):
    """After Add Tracking: '' when the form closed, else what Reverb says in it. ``before``: the words that were there
    already. The page is not left while Reverb can still be saving."""
    last = ""
    for _ in range(SAVED_SECONDS):
        page.wait_for_timeout(1000)
        view = page.look()
        _, box, add = form(view)
        if page_state(view) == "open" and not (box is not None and add):
            page.wait_for_timeout(2000)
            return ""
        said = next((n.name for n in view.nodes if n.kind in ("text", "other") and COMPLAINT.search(n.name)
                     and len(n.name) < 200 and n.name not in before), "")
        if said and said == last:
            return said
        last = said
    return "the form stayed open"


def upload_one(page, order, provider, number):
    """Put one number on one order. Returns (upload_status, note)."""
    if not re.fullmatch(r"\d{4,}", order):
        raise NotUploaded(f"'{order}' is not a Reverb order number.")
    if len(norm(number)) < 6 or not provider:
        raise NotUploaded("The number is too short or the carrier is missing.")
    view = open_order(page, order, number)
    if shows(view, number):
        return "already", f"Reverb already shows {number}"
    view = open_form(page, view)
    view = choose_provider(page, view, provider)
    view = fill_number(page, view, number)
    carrier, box, add = form(view)      # everything once more, right before the only click that counts
    if not (is_order_page(view, order) and carrier is not None and norm(carrier.value) == norm(provider)
            and box is not None and norm(box.value) == norm(number) and len(add) == 1):
        what_is_there(view)
        raise NotUploaded("Reverb's form did not show the right order, carrier and number just before saving.")
    page.press(add[0])
    said = ""
    try:                                # from here on it can be on Reverb, whatever goes wrong
        said = wait_saved(page, {n.name for n in view.nodes})
        for wait in (0, 8000):
            page.wait_for_timeout(wait)
            if shows(open_order(page, order, number), number):
                return "verified", f"Reverb shows {number}, {provider}"
    except PortalError as e:
        said = said or str(e)
    return "not_verified", (f"Add Tracking was clicked, but Reverb does not show the number{f' ({said[:150]})' if said else ' yet'}. "
                            "Look at the order on Reverb before you try again.")


def read_orders(path):
    """The web app's file: [{order_ref, invoice, tracking_number, courier, ...}]."""
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(book.worksheets[0].iter_rows(values_only=True))
    finally:
        book.close()
    header = [str(c or "").strip() for c in (rows[0] if rows else ())]
    missing = [c for c in ("order_ref", "invoice", "tracking_number", "courier") if c not in header]
    if missing:
        raise PortalError(f"The upload file has no column {', '.join(missing)}. Nothing was uploaded.")
    found = [{h: "" if v is None else str(v).strip() for h, v in zip(header, row)} for row in rows[1:]]
    return [order for order in found if order["order_ref"]]


def save(path, rows):
    wb = openpyxl.Workbook()
    wb.active.append(COLUMNS)
    for r in rows:
        wb.active.append([str(r.get(c) or "") for c in COLUMNS])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def upload_reverb_tracking(orders, result_file, root=ROOT, chrome=reverb_chrome, stop=lambda: False, saved=lambda: None):
    """``orders``: rows of the web app's file (order_ref, invoice, courier, tracking_number). The outcome of every number is in
    ``result_file`` after each order. Returns (how many are on Reverb, why it stopped early or '')."""
    rows, stopped, page = [], "", None
    started = time.monotonic()
    try:
        for i, order in enumerate(orders, 1):
            invoice, number = order.get("invoice", "").strip(), order.get("tracking_number", "").strip()
            if not stopped and stop():
                stopped = "stopped from the web app"
            if stopped:
                status, note = "failed", f"not tried: {stopped}"
            else:
                print(f"[reverb] {i} of {len(orders)}: order {invoice}, {order.get('courier')} {number}", flush=True)
                try:
                    page = page or chrome(root)
                    status, note = upload_one(page, invoice, order.get("courier", "").strip(), number)
                except NotUploaded as e:
                    status, note = "failed", f"{e} Nothing was uploaded."
                except PortalError as e:        # signed out, window closed: the next order would not work either
                    stopped = re.sub(r"click Fetch again", "click Upload again", str(e), flags=re.I)
                    status, note = "failed", stopped
                except Exception as e:
                    stopped = f"{type(e).__name__}: {' '.join(str(e).split())[:200]}"
                    status, note = "not_verified", f"The bot stopped here: {stopped}. Look at the order on Reverb first."
            print(f"[reverb] order {invoice} -> {status.upper()}: {note}", flush=True)
            rows.append({"order_ref": order["order_ref"], "invoice": invoice, "tracking_number": number,
                         "upload_status": status, "upload_note": note})
            save(Path(result_file), rows)
            saved()
            if page is not None and not stopped and i < len(orders):
                page.wait_for_timeout(int(random.uniform(3000, 7000)))
    finally:
        if page is not None:
            try:
                page.close()
            except Exception:
                pass
    done = sum(r["upload_status"] in ("verified", "already") for r in rows)
    print(f"[reverb] {done} of {len(rows)} number(s) on Reverb in {int(time.monotonic() - started)} s", flush=True)
    return done, stopped
