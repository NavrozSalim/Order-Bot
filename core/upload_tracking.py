"""Upload tracking on a fetch laptop: put a tracking number on the shop's own order page, as a person does it.

The shop marks the order as shipped and emails the buyer, so this cannot be taken back. The button that saves is therefore
pressed once, and only when the form is the one of this order and shows exactly this carrier and this number. Then the order
is opened again to see that the shop shows the number.

It works in the laptop's normal Chrome (``own_chrome.py``), only for the numbers the user clicked Upload for in the web app.
Like the fetch it never types a password and never solves a captcha: it waits for the person at the laptop.

``Shop`` is what the two shops have in common; ``reverb_tracking.py`` and ``etsy_tracking.py`` know their pages.
"""
import random
import re
import time
from dataclasses import replace
from pathlib import Path
from urllib.parse import urlsplit

import openpyxl

from .attention import notify, wait_for_human
from .browser import ROOT
from .portal import PortalError

FORM_SECONDS = 15       # the form opens after the click
SAVED_SECONDS = 45      # the shop saves the number and closes the form
ASK_TIMES = 3           # for a sign-in or a check, for one order
LABEL_NEAR = 20         # how far above a box its label is, in things on the page
NO_EFFECT = "the click did nothing: the form stayed as it was"
COLUMNS = ["order_ref", "invoice", "tracking_number", "upload_status", "upload_note"]
PUSH = ("button", "link")
SEARCH = re.compile(r"search", re.I)
NAMES_A_BUYER = re.compile(r"\b(message|contact|profile)\b", re.I)
COMPLAINT = re.compile(r"\b(invalid|not valid|required|can['\u2019]t be|cannot be|try again|went wrong|unable to|must be|"
                       r"already in use|please (?:enter|select|choose|add))\b", re.I)


class NotUploaded(PortalError):
    """This number was not put on the shop; the next order can still be tried."""


class PersonNeeded(PortalError):
    """The shop shows a sign-in or a check instead of the order."""

    def __init__(self, state):
        self.state = state
        super().__init__(state)


def norm(text):
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def shows(view, number):
    """True when the page shows this tracking number (as words or as the link to the carrier), not only in a text box."""
    want = norm(number)
    return len(want) >= 6 and any(want in norm(n.name) or (n.kind == "link" and want in norm(n.value))
                                  for n in view.nodes if n.kind not in ("edit", "document"))


class Shop:
    """One shop's order page and form. The words are the names a screen reader says."""
    name = ""
    portal = None           # core.reverb_portal / core.etsy_portal: page_state, past_the_problem, PROBLEMS
    order_number = re.compile(r"\d{4,}")
    carrier = re.compile(r"shipping (?:provider|carrier)|carrier", re.I)
    number = re.compile(r"tracking\s*(?:number|#|info)", re.I)
    # The words above the list and the box, for a form that gives them no name (Etsy calls its box '[object Object]').
    carrier_label = re.compile(r"^\s*(?:shipping\s+)?(?:provider|carrier)\W*$", re.I)
    number_label = re.compile(r"^\s*tracking\s*(?:number|#|info(?:rmation)?)\W*$", re.I)
    save = None             # the button that saves the form
    pause = (3000, 7000)    # between two orders
    ready_seconds = 45
    sign_in_tip = ""        # how to open the right page by hand

    def say(self, text):
        print(f"[{self.name.lower()}] {text}", flush=True)

    def chrome(self, root):
        raise NotImplementedError

    def open_order(self, page, order, number):
        """Open the order. Returns the page once it shows the number or the way to the form; NotUploaded when neither."""
        raise NotImplementedError

    def open_form(self, page, view, order):
        """Open the form of this order and return the page with it. Nothing is saved by this."""
        raise NotImplementedError

    def saved_order(self, page, order, number):
        """The order opened again after the click."""
        return self.open_order(page, order, number)

    def is_this_order(self, page, view, order):
        """The last look before the click."""
        raise NotImplementedError

    def box_at(self, nodes):
        """Where the box for the number is: by its name, by the grey words in it, else by the words above it. None without one."""
        boxes = [i for i, n in enumerate(nodes) if n.kind == "edit" and not SEARCH.search(f"{n.name} {n.hint}")]

        def under_label(i):
            for n in reversed(nodes[max(0, i - LABEL_NEAR):i]):
                if n.kind in ("edit", "combobox"):
                    return False
                if self.number_label.search(n.name):
                    return True
            return False
        for ours in (lambda i: self.number.search(nodes[i].name), lambda i: self.number.search(nodes[i].hint), under_label):
            found = next((i for i in boxes if ours(i)), None)
            if found is not None:
                return found
        return None

    def number_box(self, view):
        at = self.box_at(view.nodes)
        return None if at is None else view.nodes[at]

    def carrier_at(self, nodes):
        """Where the carrier list is: by its name, else the first one under the words "Shipping carrier", else the last one
        above the number box. It can also be a button that opens a list. The page's search box can be a list too."""
        end = self.box_at(nodes) or 0
        lists = [i for i, n in enumerate(nodes) if n.kind == "combobox" and not SEARCH.search(n.name)]
        named = next((i for i in lists if self.carrier.search(nodes[i].name)), None)
        if named is not None:
            return named
        label = next((i for i in reversed(range(end)) if nodes[i].kind not in ("combobox", "edit")
                      and self.carrier_label.search(nodes[i].name)), None)
        if label is not None:
            under = [i for i in lists if label < i < end] or [
                i for i in range(label + 1, end) if nodes[i].kind == "button" and self.words_on(nodes, i, end)]
            return under[0] if under else None
        return next((i for i in reversed(lists) if i < end), None)

    def words_on(self, nodes, at, end):
        """The words on a button that has another name ('*'): the first ones after it, when they are not the next label."""
        words = next((n.name for n in nodes[at + 1:end] if n.kind in ("text", "other") and n.name.strip(" *")), "")
        return "" if self.number_label.search(words) else words

    def parts(self, nodes):
        """(the carrier list, the number box, the buttons below it that save); None for a part that is not there."""
        box, at = self.box_at(nodes), self.carrier_at(nodes)
        if box is None:
            return None, None, []
        provider = None if at is None else nodes[at]
        if provider is not None and provider.kind == "button":
            provider = replace(provider, value=self.words_on(nodes, at, box))
        return provider, nodes[box], [n for n in nodes[box + 1:] if n.kind in PUSH and self.save.search(n.name)]

    def form(self, page, view):
        """The parts of the open form: of the smallest part of the page around the number box that has them all, because the
        page behind the form can have a button with the same name."""
        box = self.number_box(view)
        around = page.around(box, lambda nodes: all(self.parts(nodes))) if box is not None else ()
        return self.parts(around or view.nodes)

    # ---- the page ---------------------------------------------------------------------------------------

    def look(self, page):
        view = page.look()
        if self.portal.page_state(view) not in ("open", "loading"):
            raise PersonNeeded(self.portal.page_state(view))
        return view

    def what_is_there(self, view):
        """The page's buttons and lists, for the bot's window. No other words: they name the buyer."""
        names = list(dict.fromkeys(f"{n.kind} '{n.name[:40]}'" for n in view.nodes if n.name and not NAMES_A_BUYER.search(n.name)
                                   and n.kind in ("button", "combobox", "edit", "menuitem", "radio", "checkbox")))
        self.say(f"{view.note or f'{len(view.nodes)} things read on the page'}: {', '.join(names[:40]) or 'none'}")
        # What is under the words of the form, also without a name. The buyer is above or below that.
        at = [[i for i, n in enumerate(view.nodes) if label.search(n.name)]
              for label in (self.carrier_label, self.number_label)]
        if all(at):
            start = max((i for i in at[0] if i < at[1][-1]), default=at[1][-1])
            near = [f"{n.kind} '{n.name[:30]}'" + (f" = '{n.value[:30]}'" if n.kind == "combobox" else "")
                    for n in view.nodes[start:at[1][-1] + 6]]
            self.say(f"at {urlsplit(view.url).path}, in the form: {', '.join(near[:40])}")

    def not_done(self, state):
        return PortalError(f"{self.portal.PROBLEMS.get(state, state)}. Finish it in Chrome on the laptop{self.sign_in_tip}, then "
                           "click Upload again.")

    def person(self, page, state):
        """Leave a sign-in or a check to the person at the laptop."""
        clear = 0

        def still_there():
            nonlocal clear
            clear = clear + 1 if self.portal.past_the_problem(page.look()) else 0
            return clear < 2    # a check that loads again after a wrong try is gone for a moment
        if not wait_for_human(page, self.portal.PROBLEMS[state], still_there):
            raise self.not_done(state)

    def arrive(self, page, address, ready, times=2):
        """Open this address and wait for ``ready``. Returns (the page or None when it never was, the last page seen)."""
        waited = asked = opened = 0
        while True:
            page.open(address)
            for _ in range(self.ready_seconds):
                view = page.look()
                state = self.portal.page_state(view)
                if state not in ("open", "loading") or (state == "open" and ready(view)):
                    break
                page.wait_for_timeout(1000)
            else:
                opened += 1
                if opened >= times:
                    return None, view
                continue
            if state == "open":
                return view, view
            if state == "please wait" and waited < self.portal.PLEASE_WAIT_TRIES:
                waited += 1
                seconds = self.portal.PLEASE_WAIT_SECONDS
                notify(f"{self.name} says 'please wait'. The bot tries again by itself in {seconds // 60} minutes")
                page.wait_for_timeout(seconds * 1000)
                notify("")
                continue
            asked += 1
            if asked > ASK_TIMES:
                raise self.not_done(state)
            self.person(page, state)

    # ---- the form ---------------------------------------------------------------------------------------

    def wait_form(self, page):
        for _ in range(FORM_SECONDS):
            view = self.look(page)
            if all(self.form(page, view)):
                return view
            page.wait_for_timeout(1000)
        return None

    def choose_carrier(self, page, view, wanted):
        """Pick the carrier in the shop's list and read it back."""
        def chosen(v):
            box = self.form(page, v)[0]
            return box is not None and norm(box.value) == norm(wanted)

        listed = []
        for way in ("pick", "pick", "type"):
            if chosen(view):
                return view
            provider = self.form(page, view)[0]
            if provider is None:        # the page changed while it was read
                pass
            elif way == "pick":
                before = {n.name for n in view.nodes}
                page.press(provider)
                page.wait_for_timeout(1000)
                view = self.look(page)
                nodes, start = view.nodes, (self.carrier_at(view.nodes) or 0) + 1
                option = next((n for kind in ("other", "menuitem", "radio", "button", "text") for n in nodes[start:]
                               if n.kind == kind and norm(n.name) == norm(wanted)), None)
                box = self.box_at(nodes) or 0
                # For the bot's window: what is between the list and the number box, and what came with the click.
                listed += [n.name[:30] for i, n in enumerate(nodes) if n.name
                           and n.kind in ("other", "menuitem", "radio", "text") and (start <= i < box or n.name not in before)]
                if option is not None:
                    page.pick(option)
            else:
                page.type_keys(provider, f"{wanted}\t")     # Tab closes the list; Enter could send the form
            page.wait_for_timeout(1000)
            view = self.look(page)
        if chosen(view):
            return view
        now = self.form(page, view)[0]
        self.what_is_there(view)
        self.say(f"in the carrier list: {', '.join(list(dict.fromkeys(listed))[:40]) or 'nothing read'}")
        raise NotUploaded(f"The carrier '{wanted}' could not be chosen in {self.name}'s list of carriers (it shows "
                          f"'{now.value if now else '?'}'). If {self.name} calls it something else, set the name in Upload "
                          "tracking, Couriers. The bot's window on the laptop shows the names in the list.")

    def fill_number(self, page, view, number):
        for way in (page.fill, page.type_keys):
            box = self.number_box(view)
            if box is None:
                break
            way(box, number)
            page.wait_for_timeout(700)
            view = self.look(page)
            box = self.number_box(view)
            if box is not None and norm(box.value) == norm(number):
                return view
        raise NotUploaded(f"The tracking number could not be typed in {self.name}'s form.")

    def wait_saved(self, page, before, number):
        """After the click: '' when the form closed, else what the shop says in it. ``before``: the words that were there
        already. The page is not left while the shop can still be saving."""
        last = ""
        for _ in range(SAVED_SECONDS):
            page.wait_for_timeout(1000)
            view = page.look()
            if self.portal.page_state(view) == "open" and self.number_box(view) is None:
                page.wait_for_timeout(2000)
                return ""
            said = next((n.name for n in view.nodes if n.kind in ("text", "other") and COMPLAINT.search(n.name)
                         and len(n.name) < 200 and n.name not in before), "")
            if said and said == last:
                return said
            last = said
        box = self.number_box(view)
        return NO_EFFECT if box is not None and norm(box.value) == norm(number) else "the form stayed open"

    # ---- one order --------------------------------------------------------------------------------------

    def not_right(self, page, view, order, carrier, number):
        """What is not right in the form, in words; '' when it can be saved. And the button that saves it."""
        picked, box, save = self.form(page, view)
        wrong = []
        if not self.is_this_order(page, view, order):
            wrong.append(f"the page can be another order's ({urlsplit(view.url).path})")
        if picked is None or norm(picked.value) != norm(carrier):
            wrong.append(f"the carrier is '{picked.value if picked else '?'}'")
        if box is None or norm(box.value) != norm(number):
            wrong.append(f"the number is '{box.value if box else '?'}'")
        if len(save) != 1:
            wrong.append(f"{len(save)} buttons to save it")
        return ", ".join(wrong), save

    def filled_form(self, page, order, carrier, number):
        """Open the order and fill in its form. Returns (the page with it, the button that saves it), or None when the shop
        shows the number already."""
        for asked in range(ASK_TIMES + 1):
            try:
                view = self.open_order(page, order, number)
                if shows(view, number):
                    return None
                view = self.open_form(page, view, order)
                view = self.choose_carrier(page, view, carrier)
                view = self.fill_number(page, view, number)
                view = self.choose_carrier(page, view, carrier)     # a shop can guess another one from the number
                for _ in range(5):      # everything once more, right before the only click that counts
                    wrong, save = self.not_right(page, view, order, carrier, number)
                    if not wrong:
                        return view, save[0]
                    page.wait_for_timeout(1000)
                    view = self.look(page)
                self.what_is_there(view)
                raise NotUploaded(f"{self.name}'s form did not show the right order, carrier and number just before saving: "
                                  f"{wrong}.")
            except PersonNeeded as e:       # in the middle of it; nothing is saved yet, so it starts from the order again
                if asked == ASK_TIMES:
                    raise self.not_done(e.state) from None
                if e.state != "please wait":    # open_order waits for that one itself
                    self.person(page, e.state)

    def upload_one(self, page, order, carrier, number):
        """Put one number on one order. Returns (upload_status, note)."""
        if not self.order_number.fullmatch(order):
            raise NotUploaded(f"'{order}' is not an order number of {self.name}.")
        if len(norm(number)) < 6 or not carrier:
            raise NotUploaded("The number is too short or the carrier is missing.")
        ready = self.filled_form(page, order, carrier, number)
        if ready is None:
            return "already", f"{self.name} already shows {number}"
        said, shown = "", ("verified", f"{self.name} shows {number}, {carrier}")
        try:                                # from here on it can be on the shop, whatever goes wrong
            for mouse in (False, True):
                view, save = ready
                self.say(f"clicking {save.name}{' with the mouse' if mouse else ''}")
                page.press(save, mouse)
                said = self.wait_saved(page, {n.name for n in view.nodes}, number)
                for wait in (0, 8000):
                    page.wait_for_timeout(wait)
                    if shows(self.saved_order(page, order, number), number):
                        return shown
                # Once more only when the first click did nothing at all and the order, opened again, has no number.
                if mouse or said != NO_EFFECT:
                    break
                ready = self.filled_form(page, order, carrier, number)
                if ready is None:
                    return shown
        except PortalError as e:
            said = said or str(e)
        return "not_verified", (f"{save.name} was clicked, but {self.name} does not show the number"
                                f"{f' ({said[:150]})' if said else ' yet'}. Look at the order on {self.name} before you try again.")

    def upload(self, orders, result_file, root=ROOT, chrome=None, stop=lambda: False, saved=lambda: None):
        """``orders``: rows of the web app's file (order_ref, invoice, courier, tracking_number). The outcome of every number
        is in ``result_file`` after each order. Returns (how many are on the shop, why it stopped early or '')."""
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
                    self.say(f"{i} of {len(orders)}: order {invoice}, {order.get('courier')} {number}")
                    try:
                        page = page or (chrome or self.chrome)(root)
                        status, note = self.upload_one(page, invoice, order.get("courier", "").strip(), number)
                    except NotUploaded as e:
                        status, note = "failed", f"{e} Nothing was uploaded."
                    except PortalError as e:        # signed out, window closed: the next order would not work either
                        stopped = re.sub(r"click Fetch again", "click Upload again", str(e), flags=re.I)
                        status, note = "failed", stopped
                    except Exception as e:
                        stopped = f"{type(e).__name__}: {' '.join(str(e).split())[:200]}"
                        status, note = "not_verified", f"The bot stopped here: {stopped}. Look at the order on {self.name} first."
                self.say(f"order {invoice} -> {status.upper()}: {note}")
                rows.append({"order_ref": order["order_ref"], "invoice": invoice, "tracking_number": number,
                             "upload_status": status, "upload_note": note})
                save_result(Path(result_file), rows)
                saved()
                if page is not None and not stopped and i < len(orders):
                    page.wait_for_timeout(int(random.uniform(*self.pause)))
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass
        done = sum(r["upload_status"] in ("verified", "already") for r in rows)
        self.say(f"{done} of {len(rows)} number(s) on {self.name} in {int(time.monotonic() - started)} s")
        return done, stopped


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


def save_result(path, rows):
    wb = openpyxl.Workbook()
    wb.active.append(COLUMNS)
    for r in rows:
        wb.active.append([str(r.get(c) or "") for c in COLUMNS])
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
