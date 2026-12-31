"""Upload tracking to Reverb on a fetch laptop, with a stand-in order page (no Chrome). The form is the one in Reverb's help:
Shipping Provider (USPS at first), Tracking Number, "Send tracking information to buyer", Add Tracking."""
import json
import re

import openpyxl
import pytest

from agent import Agent, _default_uploader
from core import attention
from core import upload_tracking as ut
from core.reverb_portal import ORDERS_URL
from core.reverb_tracking import Reverb
from core.own_chrome import CLOSED, Node, View
from core.portal import PortalError

ORDER, NUMBER = "10000001", "1Z999AA10123456784"
CARRIERS = ("USPS", "UPS", "FedEx", "DHL Express")


class Page:
    """Reverb's page of one order. ``saves``: what Add Tracking does ('yes', 'late', 'no', or the words of a refusal)."""

    def __init__(self, order=ORDER, states=("open",), saves="yes", shown="", openers=1, picks=True, fills=True, types=True,
                 label="Shipping Provider", words=(), carriers=CARRIERS, only_mouse=False, closes_on_save=False, form_page="",
                 more_buttons=0, dead_clicks=0):
        self.form_page, self.more_buttons, self.dead_clicks = form_page, more_buttons, dead_clicks
        self.order, self.states, self.saves, self.shown = order, list(states), saves, shown
        self.openers, self.picks, self.fills, self.types = openers, picks, fills, types
        self.label, self.words, self.carriers = label, words, carriers
        self.only_mouse, self.closes_on_save = only_mouse, closes_on_save
        self.form = self.list_open = self.gone = self.closed = False
        self.provider, self.number, self.said, self.late = "USPS", "", "", 0
        self.urls, self.clicks, self.waited, self.looks_after_save = [], [], 0, 0

    state = property(lambda self: self.states[min(max(len(self.urls), 1), len(self.states)) - 1])

    def open(self, url):
        self.urls.append(url)
        self.form, self.list_open, self.said = False, False, ""
        if self.late and len(self.urls) >= self.late:
            self.shown = self.number_saved

    def look(self):
        if self.gone:
            raise PortalError(CLOSED)
        if self.state == "signed out":
            return View("https://reverb.com/signin?x=1", "Sign in", (Node("button", "Log In"),))
        if self.state == "human check":
            return View(self.urls[-1], "Reverb", (Node("text", "Are you human?"),))
        if self.state == "orders":      # an order of another shop: Reverb shows the list instead
            return View(ORDERS_URL, "My orders", (Node("text", "My Orders"), Node("button", "Add Tracking Info")))
        url = f"https://reverb.com{self.form_page}" if self.form and self.form_page else self.urls[-1]
        if self.form and self.form_page:    # a page of its own, without the order's number
            nodes = [Node("document", "Ship", url), Node("combobox", "Search Reverb.com"), Node("text", "Protect Your Gear"),
                     Node("button", "Get a Reverb Shipping Label"), Node("link", "Learn More"),
                     *[Node("link", "Add Tracking")] * self.more_buttons, *self.form_nodes(), Node("text", "To Address"),
                     Node("text", "Ann Lee"), Node("edit", "Your Email"), Node("button", "Subscribe")]
            return View(url, "Ship", tuple(nodes))
        nodes = [Node("document", "Order", url), Node("combobox", "Search Reverb.com"),
                 Node("text", f"Order #{self.order}"), Node("text", "Signature required")]
        nodes += [Node("text", w) for w in self.words]
        if self.shown:
            nodes += [Node("text", "Tracking"), Node("link", "Track package", f"https://ups.example/?n={self.shown}")]
        else:
            for _ in range(self.openers):
                nodes += [Node("button", "Add Tracking Info"), Node("text", "Add Tracking Info")]
        if self.form:
            nodes += self.form_nodes()
        if self.said:
            nodes.append(Node("text", self.said))
        return View(url.removeprefix("https://"), "Order", tuple(nodes))

    def form_nodes(self):
        return [Node("text", "Add Tracking Information"), Node("text", "Shipping Provider"),
                Node("combobox", self.label, self.provider), *([Node("other", c) for c in self.carriers] if self.list_open else []),
                Node("text", "Tracking Number"), Node("edit", "Tracking Number", self.number), Node("text", self.number),
                Node("checkbox", "Send tracking information to buyer", on=True), Node("button", "Add Tracking"),
                Node("text", "Add Tracking")]

    def around(self, node, found):
        nodes = self.look().nodes
        at = nodes.index(node)
        return next((nodes[max(0, at - k):at + k + 1] for k in range(len(nodes)) if found(nodes[max(0, at - k):at + k + 1])), ())

    def press(self, node, mouse=False):
        self.clicks.append(node.name)
        if node.name == "Add Tracking Info":
            self.form = mouse or not self.only_mouse
        elif node.kind == "combobox":
            self.list_open = not self.list_open
        elif node.name == "Add Tracking" and self.dead_clicks:
            self.dead_clicks -= 1
        elif node.name == "Add Tracking":
            assert node.kind == "button"
            self.gone = self.closes_on_save
            self.number_saved = self.number
            if self.saves in ("yes", "late"):
                self.form = False
                self.late = len(self.urls) + (2 if self.saves == "late" else 1)
            elif self.saves == "no":
                self.form = False
            else:
                self.said = self.saves

    def pick(self, node):
        assert self.list_open and node.name in self.carriers
        if self.picks:
            self.provider, self.list_open = node.name, False

    def fill(self, node, text):
        assert node.kind == "edit"
        if self.fills:
            self.number = text

    def type_keys(self, node, text):
        if self.types and node.kind == "edit":
            self.number = text
        elif self.types:
            assert text.endswith("\t")
            self.provider = next((c for c in self.carriers if c == text.strip()), self.provider)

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


def order(ref="r1", invoice=ORDER, number=NUMBER, courier="UPS"):
    return {"order_ref": ref, "invoice": invoice, "tracking_number": number, "courier": courier}


def upload(tmp_path, page, *orders, **k):
    """[(status, note)] of the result file, as the web app reads it."""
    result = Reverb().upload(list(orders) or [order()], tmp_path / "reverb-done.xlsx", tmp_path,
                                       chrome=lambda root: page, **k)
    assert page.closed
    rows = list(openpyxl.load_workbook(tmp_path / "reverb-done.xlsx").active.iter_rows(values_only=True))
    assert list(rows[0]) == ["order_ref", "invoice", "tracking_number", "upload_status", "upload_note"]
    return [r[3:] for r in rows[1:]], result


def test_the_number_is_put_on_its_own_order_and_checked(tmp_path):
    page = Page()
    [(status, note)], result = upload(tmp_path, page)
    assert (status, note, result) == ("verified", f"Reverb shows {NUMBER}, UPS", (1, ""))
    assert set(page.urls) == {f"https://reverb.com/my/selling/orders/{ORDER}"} and len(page.urls) == 2
    assert page.clicks == ["Add Tracking Info", "Shipping Provider", "Add Tracking"]
    assert (page.provider, page.number_saved) == ("UPS", NUMBER)


@pytest.mark.parametrize("page", [
    Page(picks=False),                                  # the list does not take the choice: typed on the keyboard
    Page(fills=False), Page(only_mouse=True), Page(saves="late"),
    Page(label=""),                                     # the list has no name: the one above the number box
    Page(words=["If this is not valid, contact us"]),   # was there before: not Reverb's answer
    Page(form_page=f"/my/selling/orders/{ORDER}/shipments/new"), Page(form_page="/my/selling/shipments/new"),
    Page(form_page="/my/selling/shipments/new", more_buttons=1)])   # the one below the number box is the form's
def test_other_ways_to_the_same_result(tmp_path, page):
    [(status, _)], _ = upload(tmp_path, page)
    assert status == "verified" and page.clicks.count("Add Tracking") == 1
    assert (page.provider, page.number_saved) == ("UPS", NUMBER)


def test_a_number_that_is_there_already_is_not_added_again(tmp_path):
    page = Page(shown=NUMBER)
    [(status, _)], result = upload(tmp_path, page)
    assert status == "already" and page.clicks == [] and result == (1, "")


@pytest.mark.parametrize("page,row,why", [
    (Page(shown="999999999999"), order(), "no Add Tracking Info button"),
    (Page(states=["orders"]), order(), "did not open the page of order"),
    (Page(openers=2), order(), "shows 2 Add Tracking Info buttons"),
    (Page(), order(courier="OnTrac"), "'OnTrac' could not be chosen.*it shows 'USPS'"),
    (Page(picks=False, types=False), order(), "'UPS' could not be chosen"),
    (Page(fills=False, types=False), order(), "number could not be typed"),
    (Page(form_page="/my/selling/orders/99999999/shipments/new"), order(), "can be another order's"),
    (Page(), order(invoice="abc/../1"), "is not an order number of Reverb"),
    (Page(), order(number="123"), "too short")])
def test_nothing_is_saved_when_something_is_not_right(tmp_path, page, row, why):
    [(status, note)], result = upload(tmp_path, page, row)
    assert status == "failed" and note.endswith("Nothing was uploaded.") and "Add Tracking" not in page.clicks
    assert re.search(why, note), note
    assert result == (0, "")


@pytest.mark.parametrize("page,why", [
    (Page(saves="Tracking number is invalid"), "Tracking number is invalid"), (Page(saves="no"), "number yet"),
    (Page(closes_on_save=True), "closed")])
def test_after_the_click_it_is_never_called_not_uploaded(tmp_path, page, why):
    [(status, note)], _ = upload(tmp_path, page)
    assert status == "not_verified" and page.clicks.count("Add Tracking") == 1
    assert why in note and "Look at the order on Reverb before you try again" in note


def test_a_click_that_did_nothing_is_made_once_more_with_the_mouse(tmp_path):
    page = Page(form_page="/my/selling/shipments/new", dead_clicks=1)
    [(status, _)], _ = upload(tmp_path, page)
    assert status == "verified" and page.clicks.count("Add Tracking") == 2 and page.number_saved == NUMBER
    page = Page(dead_clicks=9)
    [(status, note)], _ = upload(tmp_path, page)
    assert status == "not_verified" and page.dead_clicks == 7 and "the click did nothing" in note


def test_one_bad_order_does_not_stop_the_others_but_a_sign_in_page_does(tmp_path):
    page = Page()
    saved = []
    rows, result = upload(tmp_path, page, order("r1", courier="OnTrac"), order("r2"), saved=lambda: saved.append(1))
    assert [r[0] for r in rows] == ["failed", "verified"] and result == (1, "") and len(saved) == 2
    page = Page(states=["signed out"])
    rows, (done, stopped) = upload(tmp_path, page, order("r1"), order("r2"))
    assert [r[0] for r in rows] == ["failed", "failed"] and done == 0 and page.clicks == []
    assert "signed out" in stopped and "click Upload again" in stopped and "not tried" in rows[1][1]


def test_a_human_check_is_left_to_the_person_and_then_it_goes_on(tmp_path):
    page = Page(states=["human check", "open"])
    real, page.solved = page.look, 0

    def look():     # the person answers it: Reverb opens the page behind it
        page.solved += 1
        if page.solved == 3:
            page.states = ["open"]
        return real()
    page.look = look
    [(status, _)], _ = upload(tmp_path, page)
    assert status == "verified"


def test_stopped_from_the_web_app(tmp_path):
    asked = []
    page = Page()
    result = Reverb().upload([order("r1"), order("r2")], tmp_path / "x.xlsx", tmp_path, chrome=lambda root: page,
                                       stop=lambda: asked.append(1) or len(asked) > 1)
    assert result == (1, "stopped from the web app") and page.clicks.count("Add Tracking") == 1


# ---------------------------------------------------------------- the agent

class Http:
    def __init__(self, book):
        self.book, self.posts, self.params = book, [], None

    def get(self, url, params=None, **k):
        self.params = params or self.params

        class R:
            status_code, content = 200, self.book
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: {"status": "running"})
        return R()

    def post(self, url, data=None, files=None, **k):
        self.posts.append((url, data, sorted(files or {})))

        class R:
            status_code = 200
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: {})
        return R()


JOB = {"job_id": "u1", "kind": "upload_tracking", "region": "us", "marketplace": "reverb", "account": "", "place": False,
       "store_name": "WMS", "files": {"orders": "/f/orders/"}, "status_url": "/s/", "progress_url": "/p/", "complete_url": "/c/"}


def agent(tmp_path, uploader, **cfg):
    book = openpyxl.Workbook()
    book.active.append(["order_ref", "invoice", "customer_name", "tracking_number", "courier"])
    book.active.append(["r1", int(ORDER), "Ann Lee", NUMBER, "UPS"])
    book.save(tmp_path / "in.xlsx")
    http = Http((tmp_path / "in.xlsx").read_bytes())
    base = {"server": "https://s", "token": "t", "poll_seconds": 0, "regions": ["us"], "fetch_only": True, "account": "WMS",
            "chrome_profile": "Profile 4"}
    return Agent({**base, **cfg}, http=http, sleep=lambda s: None, root=tmp_path, uploader=uploader), http


def test_the_agent_uploads_reports_and_keeps_no_customer(tmp_path):
    page = Page()

    def uploader(marketplace, orders, result, root, **watch):
        assert marketplace == "reverb" and root == tmp_path
        return Reverb().upload(ut.read_orders(orders), result, root, chrome=lambda r: page, **watch)
    a, http = agent(tmp_path, uploader)
    assert a.run_one(dict(JOB)) == 0
    assert page.number_saved == NUMBER
    url, data, files = http.posts[-1]
    assert url.endswith("/c/") and data["exit_code"] == 0 and files == ["done"]
    assert data["stdout"] == "1 tracking number(s) on Reverb."
    assert [u for u, _, f in http.posts[:-1] if f == ["done"]] == ["https://s/p/"]     # after the order, before the end
    assert not (tmp_path / "work" / "u1" / "orders.xlsx").exists()
    a.next_job()
    assert http.params["kinds"] == "fetch_orders,upload_tracking"


def test_the_agent_says_why_it_could_not(tmp_path):
    a, http = agent(tmp_path, None)     # with the real uploader: this laptop has no Chrome profile for Reverb
    a.uploader = _default_uploader
    a.place = tmp_path
    (tmp_path / "agent.json").write_text(json.dumps({"account": "WMS"}))
    assert a.run_one(dict(JOB)) == 1
    assert "No Chrome profile is chosen" in http.posts[-1][1]["stdout"]
    assert a.run_one({**JOB, "marketplace": "kogan"}) == 1
    assert "does not upload tracking to kogan" in http.posts[-1][1]["stdout"]
