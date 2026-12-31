"""Upload tracking to Etsy on a fetch laptop, with a stand-in orders page (no Chrome): the list with several orders and, on
top of it, the panel of the order in the address, as Etsy does it since December 2026. The form is the real one (seen
2026-12-31): its lists have no name and the number box is called '[object Object]'."""
import re
from dataclasses import replace

import openpyxl
import pytest

from agent import _default_uploader
from core import attention
from core import etsy_tracking as et
from core.own_chrome import CLOSED, Node, View
from core.portal import PortalError

ORDER, OTHER, NUMBER = "4200000001", "4200000002", "9400111899223344556677"
CARRIERS = ("Select a carrier", "USPS", "UPS", "FedEx", "DHL Express", "Other")


class Box:
    """A part of the page: what it is itself, and what is in it."""

    def __init__(self, *parts, kind="other", name="", value=""):
        self.parts, self.kind, self.name, self.value, self.up = parts, kind, name, value, None
        for p in parts:
            p.up = self

    def nodes(self):
        return [Node(self.kind, self.name, self.value, element=self), *(n for p in self.parts for n in p.nodes())]


def button(name, kind="button"):
    return Box(Box(kind="text", name=name), kind=kind, name=name)


def text(words):
    return Box(kind="text", name=words)


class Page:
    """``way``: how an order gets to its form: 'panel' (Complete order in the opened order), 'menu' (Update progress in the
    list) or 'icon' (a Complete order button on every order of the list). ``saves``: what Complete order in the form does."""

    def __init__(self, way="panel", saves="yes", listed=(OTHER, ORDER, "4200000003"), states=("open",), shown="", done=False,
                 fills=True, picks=True, types=True, form_in="end", box="[object Object]", hint="", names=False, carriers=CARRIERS,
                 lists="select", label="Tracking number", first="FedEx", guesses="", dead_clicks=0, only_mouse=False,
                 panel_after=0, check_in_form=0, closes_on_save=False, form_order=None):
        self.__dict__.update({k: v for k, v in locals().items() if k != "self"})
        self.states = list(states)
        self.form = self.list_open = self.menu = self.gone = self.closed = False
        self.carrier, self.number, self.said = first, "", ""
        self.urls, self.clicks, self.waited, self.saved, self.looks, self.carrier_box = [], [], 0, [], 0, None

    # ---- the page
    def open(self, url):
        self.urls.append(url)
        self.form = self.list_open = self.menu = False
        self.said, self.looks, self.carrier, self.number = "", 0, self.first, ""
        self.address = re.search(r"/sold(/completed)?\?order_id=(\d+)$", url)

    @property
    def state(self):
        return self.states[min(max(len(self.urls), 1), len(self.states)) - 1]

    def row(self, order):
        ways = {"menu": ["Update progress"], "icon": ["Complete order"]}.get(self.way, [])
        if self.way == "stuck menu":    # this order's menu does not open, and another order has a Complete order button
            ways = ["Update progress"] if order == ORDER else ["Complete order"] if order == OTHER else []
        link = f"https://www.etsy.com/your/orders/sold?order_id={order}"
        return Box(Box(Box(text("Ann Lee"), button("Message Ann Lee")),
                       Box(Box(text(f"#{order}"), kind="link", name=f"#{order}", value=link), text("$26.74"))),
                   Box(*[button(w) for w in ways], button("Get shipping label")))

    def root(self):
        self.looks += 1
        completed, order = bool(self.address[1]), self.address[2]
        here = self.done == completed
        parts = [Box(Box(kind="combobox", name="Search orders by name or tracking number"),
                     Box(kind="edit", name="Search by name, order or tracking number", value=order)),
                 Box(*[self.row(o) for o in self.listed if o != ORDER or not completed and not self.done])]
        if here and order == ORDER and self.way != "none" and self.looks > self.panel_after:
            panel = [Box(text(f"Receipt #{order}"), button("Order history")), Box(text("Private note"))]
            if self.shown:
                panel.append(Box(text("Shipped with USPS"), Box(text(self.shown), kind="link", name="Track package",
                                                                 value=f"https://usps.example/?n={self.shown}")))
            elif self.way == "panel" and not completed:
                panel.append(Box(button("Complete order")))
            parts.append(Box(*panel, *([self.form_box()] if self.form and self.form_in == "panel" else [])))
        if self.menu:
            parts.append(Box(button("In production", "menuitem"), button("Complete order", "menuitem")))
        if self.form and self.form_in == "end":
            parts.append(self.form_box())
        return Box(*parts, kind="document", name="Orders", value=self.urls[-1])

    def form_box(self):
        options = [Box(kind="other", name=c) for c in self.carriers] if self.list_open else []
        if self.lists == "select":
            ship = Box(kind="combobox", name="Ship date" * self.names, value="Thu Dec 31")
            carrier = Box(*options, kind="combobox", name="Shipping carrier" * self.names, value=self.carrier)
        else:       # a button that opens a list at the end of the page, named by the star of its label
            ship = Box(text("Thu Dec 31"), kind="button")
            carrier = Box(text(self.carrier), kind="button", name="*")
        after = Box(*options, kind="other") if options and self.lists != "select" else None
        self.carrier_box = carrier
        return Box(Box(kind="other", name="Complete 1 order"), text("Make sure the carrier receives any orders you plan to ship"),
                   Box(kind="link", name="Get shipping labels"), Box(text("Ship date"), ship),
                   Box(text("Note to buyer"), button("Saved notes"), button("Add note")), text("Order"),
                   text("Add shipment details so buyers can track their order. Tracking is required."),
                   Box(Box(text("Jane Roe"), text("1 item, $10.00")),
                       Box(Box(text("Shipping carrier"), text("*")), carrier),
                       Box(Box(Box(text(self.label)), text("*")),
                           Box(kind="edit", name=self.box, value=self.number)),
                       button("This order doesn\u2019t have tracking")),
                   *([text(self.said)] if self.said else []),
                   Box(button("Cancel"), Box(kind="checkbox", name="Email me a copy of this notification"),
                       button("Preview buyer notification"), button("Complete order")), *([after] if after else []))

    @property
    def shown_address(self):    # Etsy writes its own address for the opened order
        if self.address[1]:
            return self.urls[-1]
        order = self.form and self.form_order or self.address[2]
        return f"https://www.etsy.com/your/orders/sold/new?order_id={order}&search_query={order}"

    def look(self):
        if self.gone:
            raise PortalError(CLOSED)
        if self.state == "signed out":
            return View("https://www.etsy.com/signin?x=1", "Sign in", (Node("button", "Sign in"),))
        if self.state == "human check" or (self.form and self.check_in_form):
            self.check_in_form -= self.form
            self.form = False
            return View(self.urls[-1], "etsy.com", (Node("text", "Verification required. Slide right to complete the puzzle"),))
        nodes = [replace(n, hint=self.hint) if n.kind == "edit" and n.name == self.box else n for n in self.root().nodes()]
        return View(self.shown_address, "Orders", tuple(nodes))

    def around(self, node, found):
        part = node.element
        while part.up is not None:
            part = part.up
            if found(part.nodes()):
                return tuple(part.nodes())
        return ()

    # ---- the hands
    def press(self, node, mouse=False):
        owner = et.orders_in(self.around(node, et.orders_in))
        self.clicks.append((node.name, *sorted(owner)) if node.name in ("Update progress",) else node.name)
        if node.kind == "combobox" or node.element is self.carrier_box:
            assert node.element is self.carrier_box, "another list than the carrier's"
            self.list_open = not self.list_open
        elif node.name == "Update progress":
            assert owner == {ORDER}
            self.menu = self.way == "menu" and (mouse or not self.only_mouse)
        elif node.name == "Complete order" and not self.form:
            assert self.menu or owner == {ORDER}, "the button of another order"
            self.form, self.menu = mouse or not self.only_mouse, False
        elif node.name == "Complete order" and self.dead_clicks:
            self.dead_clicks -= 1
        elif node.name == "Complete order":
            self.saved.append((self.carrier, self.number))
            self.gone = self.closes_on_save
            if self.saves == "yes":
                self.form, self.done, self.shown = False, True, self.number
            elif self.saves == "no":
                self.form = False
            else:
                self.said = self.saves
        else:
            raise AssertionError(f"pressed {node.name}")

    def pick(self, node):
        assert self.list_open and node.name in self.carriers
        if self.picks:
            self.carrier, self.list_open = node.name, False

    def fill(self, node, words):
        assert node.name == self.box
        if self.fills:
            self.number, self.carrier, self.guesses = words, self.guesses or self.carrier, ""

    def type_keys(self, node, words):
        if not self.types:
            return
        if node.kind == "edit":
            assert node.name == self.box
            self.number = words
        else:
            self.carrier = next((c for c in self.carriers if c == words.strip()), self.carrier)

    def wait_for_timeout(self, ms):
        self.waited += ms

    def bring_to_front(self):
        pass

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(attention, "wait_minutes", lambda: 1)
    monkeypatch.setattr(attention, "_beep", lambda: None)


def order(ref="r1", invoice=ORDER, number=NUMBER, courier="USPS"):
    return {"order_ref": ref, "invoice": invoice, "tracking_number": number, "courier": courier}


def upload(tmp_path, page, *orders, **k):
    result = et.Etsy().upload(list(orders) or [order()], tmp_path / "etsy-done.xlsx", tmp_path, chrome=lambda root: page, **k)
    assert page.closed
    rows = list(openpyxl.load_workbook(tmp_path / "etsy-done.xlsx").active.iter_rows(values_only=True))
    return [r[3:] for r in rows[1:]], result


def test_the_number_is_put_on_its_own_order_and_checked(tmp_path):
    page = Page()
    [(status, note)], result = upload(tmp_path, page)
    assert (status, note, result) == ("verified", f"Etsy shows {NUMBER}, USPS", (1, ""))
    assert page.urls == [f"https://www.etsy.com/your/orders/sold?order_id={ORDER}",
                         f"https://www.etsy.com/your/orders/sold/completed?order_id={ORDER}"]
    assert page.clicks == ["Complete order", "", "Complete order"] and page.saved == [("USPS", NUMBER)]


def test_the_carrier_that_etsy_shows_already_is_left_alone(tmp_path):
    page = Page()
    [(status, _)], _ = upload(tmp_path, page, order(courier="FedEx"))
    assert status == "verified" and page.clicks == ["Complete order"] * 2 and page.saved == [("FedEx", NUMBER)]


@pytest.mark.parametrize("options", [
    {"way": "menu"}, {"way": "icon"}, {"way": "menu", "form_in": "panel"}, {"form_in": "panel"}, {"panel_after": 5},
    {"picks": False}, {"fills": False}, {"only_mouse": True}, {"way": "menu", "only_mouse": True},
    {"names": True, "box": "Tracking number"}, {"box": "Tracking information", "label": ""}, {"listed": (ORDER,)},
    {"check_in_form": 1}, {"lists": "button"}, {"label": "", "hint": "Enter tracking number"}, {"first": "Select a carrier"},
    {"guesses": "UPS"}])
def test_other_ways_to_the_same_result(tmp_path, options):
    page = Page(**options)
    [(status, note)], _ = upload(tmp_path, page)
    assert status == "verified", note
    assert page.saved == [("USPS", NUMBER)]      # saved once
    assert all(c[1:] == (ORDER,) for c in page.clicks if isinstance(c, tuple))


def test_the_opened_order_goes_before_the_menu_in_the_list(tmp_path):
    page = Page(way="menu", panel_after=0)
    upload(tmp_path, page)
    assert page.looks and page.waited >= et.PANEL_SECONDS * 1000 and page.clicks[0] == ("Update progress", ORDER)


@pytest.mark.parametrize("done", [False, True])
def test_a_number_that_is_there_already_is_not_added_again(tmp_path, done):
    page = Page(shown=NUMBER, done=done)
    [(status, _)], result = upload(tmp_path, page)
    assert status == "already" and page.clicks == [] and result == (1, "")


@pytest.mark.parametrize("options,row,why", [
    ({"shown": "1Z999AA10123456784", "done": True}, {}, "found order 4200000001 on Etsy, but not its Complete order"),
    ({"way": "none", "listed": (OTHER, "4200000003")}, {}, "did not show order 4200000001"),
    ({"way": "none", "listed": (OTHER, ORDER)}, {}, "not its Complete order button"),
    ({}, {"courier": "OnTrac"}, "'OnTrac' could not be chosen.*it shows 'FedEx'"),
    ({"lists": "button"}, {"courier": "OnTrac"}, "'OnTrac' could not be chosen.*it shows 'FedEx'"),
    ({"form_order": OTHER}, {}, "can be another order's"),
    ({"picks": False, "types": False}, {}, "'USPS' could not be chosen"),
    ({"fills": False, "types": False}, {}, "number could not be typed"),
    ({"way": "stuck menu"}, {}, "form did not open, or is not the one"),
    ({"box": "Parcel code", "label": "Parcel"}, {}, "form did not open, or is not the one"),
    ({"way": "menu", "box": "Parcel code", "label": "Parcel"}, {}, "form did not open, or is not the one"),
    ({}, {"invoice": "42"}, "is not an order number of Etsy"), ({}, {"number": "123"}, "too short")])
def test_nothing_is_saved_when_something_is_not_right(tmp_path, options, row, why):
    page = Page(**options)
    [(status, note)], result = upload(tmp_path, page, order(**row))
    assert status == "failed" and note.endswith("Nothing was uploaded.") and page.saved == []
    assert re.search(why, note), note
    assert result == (0, "")


def test_a_form_that_names_another_order_is_not_saved(tmp_path):
    page, real = Page(), Page.form_box
    page.form_box = lambda: Box(text(f"Order #{OTHER}"), real(page))
    [(status, note)], _ = upload(tmp_path, page)
    assert status == "failed" and "did not show the right order" in note and page.saved == []


@pytest.mark.parametrize("options,why", [
    ({"saves": "This tracking number is already in use for this order."}, "already in use"), ({"saves": "no"}, "number yet"),
    ({"closes_on_save": True}, "closed")])
def test_after_the_click_it_is_never_called_not_uploaded(tmp_path, options, why):
    page = Page(**options)
    [(status, note)], _ = upload(tmp_path, page)
    assert status == "not_verified" and len(page.saved) == 1
    assert why in note and "Look at the order on Etsy before you try again" in note


def test_a_click_that_did_nothing_is_made_once_more_with_the_mouse(tmp_path):
    page = Page(dead_clicks=1)
    [(status, _)], _ = upload(tmp_path, page)
    assert status == "verified" and page.saved == [("USPS", NUMBER)]
    page = Page(dead_clicks=9)
    [(status, note)], _ = upload(tmp_path, page)
    assert status == "not_verified" and page.dead_clicks == 7 and "the click did nothing" in note


def test_a_sign_in_page_stops_it_and_a_human_check_is_waited_for(tmp_path, capsys):
    page = Page(states=["signed out"])
    rows, (done, stopped) = upload(tmp_path, page, order("r1"), order("r2", OTHER))
    assert [r[0] for r in rows] == ["failed", "failed"] and done == 0 and "not tried" in rows[1][1]
    assert "Etsy is signed out" in stopped and "click Upload again" in stopped and "Fetch" not in stopped
    page = Page(states=["human check", "open"])
    real, looks = page.look, []

    def look():     # the person answers it
        looks.append(1)
        if len(looks) > 2:
            page.states = ["open"]
        return real()
    page.look = look
    [(status, _)], _ = upload(tmp_path, page)
    assert status == "verified"


def test_no_buyer_in_the_bots_window(tmp_path, capsys):
    upload(tmp_path, Page(box="Parcel code", label="Parcel"))
    said = capsys.readouterr().out
    assert "edit 'Parcel code'" in said
    upload(tmp_path, Page(), order(courier="OnTrac"))
    said += capsys.readouterr().out
    assert "in the form: text 'Shipping carrier', text '*', combobox '' = 'FedEx'" in said and "DHL Express" in said
    assert "Ann Lee" not in said and "Jane Roe" not in said


def test_the_agent_uses_the_etsy_profile_of_the_laptop(tmp_path):
    book = openpyxl.Workbook()
    book.active.append(["order_ref", "invoice", "tracking_number", "courier"])
    book.active.append(["r1", int(ORDER), NUMBER, "USPS"])
    book.save(tmp_path / "orders.xlsx")
    (tmp_path / "agent.json").write_text('{"account": "AMH", "chrome_profile": "Profile 4"}')
    done, stopped = _default_uploader("etsy", tmp_path / "orders.xlsx", tmp_path / "etsy-done.xlsx", tmp_path)
    assert done == 0 and "Etsy is not set up on this laptop yet" in stopped
