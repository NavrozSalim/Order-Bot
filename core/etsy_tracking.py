"""Upload tracking to Etsy: the order -> Complete order -> Shipping carrier, Tracking number -> Complete order
(https://help.etsy.com/hc/en-us/articles/115015774228-How-to-Add-Tracking-and-Complete-an-Order). In the list of orders,
Complete order is in the menu of the order's Update progress button. Ship date and the note stay as Etsy sets them. On the
real form (seen 2026-12-31) the number box is called '[object Object]' and the lists have no name, so both are found by the
words above them.

Since December 2026 Etsy opens one order at ``?order_id=<number>``, in a panel on top of the list, so the page shows other
orders too. A button counts as this order's only when the smallest part of the page around it that has an order number has
this number and no other. Etsy calls the button that opens the form and the one that saves it the same, so nothing with
that name is pressed again once something on the page changed. The steps and the rules are in ``upload_tracking.py``.
"""
import re
from collections import Counter
from urllib.parse import parse_qs

from . import etsy_portal
from .upload_tracking import FORM_SECONDS, PUSH, NotUploaded, Shop, shows

COMPLETE = re.compile(r"^\s*complete order(?:\s+#?\d+)?\s*$", re.I)
PROGRESS = re.compile(r"^\s*update progress\b", re.I)
ENTRY = ("menuitem", "button", "link", "radio", "other", "text")      # Complete order in the menu
NUMBER = re.compile(r"#\s?(\d{8,12})(?!\d)")
IN_LINK = re.compile(r"(?:[?&](?:order_id|receipt_id)=|/orders/(?:sold/)?(?:[a-z]+/)?)(\d{8,12})(?!\d)")
PANEL_SECONDS = 8       # the panel with Complete order opens a moment after the list


def orders_in(nodes):
    """The order numbers these parts of the page show."""
    found = set()
    for n in nodes:
        if n.kind not in ("edit", "document"):
            found.update(NUMBER.findall(n.name))
            if n.kind == "link":
                found.update(IN_LINK.findall(n.value))
    return found


def owners(page, node):
    """The order numbers in the smallest part of the page around this element that has any."""
    return orders_in(page.around(node, orders_in))


def controls(view):
    return Counter((n.kind, n.name) for n in view.nodes if n.kind in ("button", "combobox", "edit", "menuitem", "radio"))


def fields(view):
    return sum(n.kind in ("edit", "combobox") for n in view.nodes)


class Etsy(Shop):
    name = "Etsy"
    portal = etsy_portal
    order_number = re.compile(r"\d{8,12}")
    save = re.compile(r"^\s*complete (?:1 )?order\s*$", re.I)
    pause = (6000, 14000)
    ready_seconds = 30

    def chrome(self, root):
        return etsy_portal.etsy_chrome(root)

    def is_this_order(self, page, view, order):
        """The form was opened by this order's own button. When the address or the form names one order, it must be this one."""
        box = self.number_box(view)
        if order not in parse_qs(etsy_portal._address(view).query).get("order_id", [order]):
            return False
        named = owners(page, box) if box is not None else set()
        return box is not None and (order in named or len(named) != 1)

    def way_in(self, page, view, order, names=(COMPLETE, PROGRESS)):
        """This order's own Complete order button, else its Update progress button; None when the page has neither."""
        if self.number_box(view) is not None:
            return None         # a form is open that the bot did not open
        return next((n for name in names for n in view.nodes
                     if n.kind in PUSH and name.search(n.name) and owners(page, n) == {order}), None)

    def open_order(self, page, order, number):
        seconds = 0

        def ready(view):
            nonlocal seconds
            seconds += 1
            if order not in orders_in(view.nodes):
                return False
            names = (COMPLETE, PROGRESS) if seconds > PANEL_SECONDS else (COMPLETE,)
            return shows(view, number) or self.way_in(page, view, order, names) is not None
        view, last = self.arrive(page, f"{etsy_portal.ORDERS_URL}?order_id={order}", ready, times=1)
        if view is not None:
            return view
        done = self.saved_order(page, order, number)
        if shows(done, number):
            return done
        self.what_is_there(last)
        if order in orders_in(last.nodes) | orders_in(done.nodes):
            raise NotUploaded(f"The bot found order {order} on Etsy, but not its Complete order button. It may be completed "
                              "already with another number, cancelled, or not paid yet.")
        raise NotUploaded(f"Etsy did not show order {order}. The shop that is signed in on the laptop may be another one.")

    def saved_order(self, page, order, number):
        view, last = self.arrive(page, f"{etsy_portal.ORDERS_URL}/completed?order_id={order}",
                                 lambda v: order in orders_in(v.nodes) and shows(v, number), times=1)
        return view or last

    def open_form(self, page, view, order):
        for mouse in (False, True):
            way = self.way_in(page, view, order)
            if way is None:
                break
            before = controls(view)
            page.press(way, mouse)
            if PROGRESS.search(way.name):
                self.press_entry(page, order, view, mouse)
            shown = self.wait_form(page)
            if shown is not None:
                return shown
            view = self.look(page)
            if controls(view) != before:    # something opened: its Complete order button could save an empty form
                break
        self.what_is_there(view)
        raise NotUploaded("Etsy's Complete order form did not open, or is not the one the bot knows.")

    def press_entry(self, page, order, before, mouse):
        """Complete order in the menu that Update progress opened. ``before``: the page before that. A Complete order that was
        there already can be another order's."""
        def entries(view, kind):
            return [n for n in view.nodes if n.kind == kind and COMPLETE.search(n.name)]
        for _ in range(FORM_SECONDS):
            view = self.look(page)
            if fields(view) > fields(before):   # a form is open, and Complete order would save it
                return
            for kind in ENTRY:
                found = entries(view, kind)
                if len(found) != 1 or entries(before, kind):
                    found = [n for n in found if owners(page, n) == {order}]
                if len(found) == 1:
                    page.press(found[0], mouse)
                    return
            page.wait_for_timeout(1000)
