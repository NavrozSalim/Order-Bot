"""Get tracking on a US buying laptop: made-up Amazon and eBay pages, no real browser."""
import json
from types import SimpleNamespace

import openpyxl
import pytest

import agent as agent_module
from agent import BUYER_KINDS, KINDS, build_command
from core import attention, tracking
from core.errors import BrowserStartError
from tests.test_agent import JOB, Http, make
from vendors.base import ChallengeError
from vendors.tracking_amazon import AmazonTracking, parse_tracking_page
from vendors.tracking_ebay import EbayTracking, parse_package
from vendors.tracking_pages import names_match, own_page

A1, A2 = "111-1111111-1111111", "111-2222222-2222222"
E1 = "25-12345-67890"
UPS = "Arriving tomorrow\nShipped with UPS\nTracking ID: 1Z999AA10123456784\nSee all updates\nShipping Address\nJane Doe\n12 Main St"
TBA = "Delivered\nDelivery By Amazon\nTracking ID: TBA316654872000\nShipping Address\nJane Ann Doe\n12 Main St"
NOT_YET = "Ordered\nPreparing for shipment\nTracking ID\nShipping Address\nJane Doe"


class Button:
    """A Track package button. ``to``: the page it opens; ``href``: '' for a button without an address."""

    def __init__(self, page, to, href=None):
        self.page, self.to, self.href = page, to, to if href is None else href

    def evaluate(self, js, *a):
        return self.href if "getAttribute('href')" in js else None

    def click(self, **k):
        self.page.show(self.to)

    def scroll_into_view_if_needed(self, **k):
        pass

    hover = scroll_into_view_if_needed


class Buttons:
    def __init__(self, items):
        self.items = items

    def count(self):
        return len(self.items)

    def nth(self, i):
        return self.items[i]


class Page:
    """``pages``: {address: text or (text, [Button arguments])}"""

    def __init__(self, pages):
        self.pages, self.url, self.opened, self.closed = pages, "about:blank", [], False

    def show(self, url):
        self.url = url
        self.opened.append(url)

    def goto(self, url, **k):
        self.show(url)

    def _now(self):
        now = self.pages.get(self.url, "")
        return now if isinstance(now, tuple) else (now, [])

    def inner_text(self, sel="body"):
        return self._now()[0]

    def locator(self, sel):
        return Buttons([Button(self, *b) for b in self._now()[1]] if sel.startswith("a:has-text('Track package')") else [])

    def evaluate(self, js, *a):
        return 0

    def title(self):
        return ""

    def is_closed(self):
        return self.closed

    def close(self):
        self.closed = True

    def wait_for_timeout(self, ms):
        pass

    def wait_for_load_state(self, *a, **k):
        pass


class Shop:
    """The vendor class, as far as the readers use it. ``people``: what guard does, one after the other."""
    base, SITE = "https://www.amazon.com", "ebay.com"

    def __init__(self, *people):
        self.human_waited, self.people = False, list(people)

    def reload_if_blocked(self, page, url=None):
        pass

    def guard(self, page):
        does = self.people.pop(0) if self.people else None
        if does == "signs in":
            self.human_waited = True
        elif does:
            raise ChallengeError(does)


def order_url(number):
    return f"https://www.amazon.com/gp/your-account/order-details?orderID={number}"


SHIP = "https://www.amazon.com/progress-tracker/package/"


# ------------------------------------------------------------------ reading a page

def test_amazon_package_page():
    assert parse_tracking_page(UPS) == ("1Z999AA10123456784", "UPS", "Jane Doe")
    assert parse_tracking_page(TBA) == ("TBA316654872000", "Amazon", "Jane Ann Doe")
    assert parse_tracking_page(NOT_YET)[0] == ""
    assert parse_tracking_page("Shipped with USPS\nTracking ID\n9400111899223344556677\n")[:2] == ("9400111899223344556677", "USPS")


@pytest.mark.parametrize("text, found", [
    ("Package history\nUSPS: 9400111899223344556677\nDelivered", ("USPS", "9400111899223344556677")),
    ("Order number: 25-12345-67890\nItem number: 123456789012\nUPS: 1Z999AA10123456784", ("UPS", "1Z999AA10123456784")),
    ("Tracking details\nFedEx\nTracking number\n123456789012\nIn transit", ("FedEx", "123456789012")),
    ("Tracking number: 9400111899223344556677", ("", "9400111899223344556677")),
    ("Item number: 123456789012\nThe seller has not added tracking", ("", "")),
    ("", ("", "")),
])
def test_ebay_package_page(text, found):
    assert parse_package(text) == found


def test_names():
    assert names_match("Jane Ann Doe", "jane DOE") is True
    assert names_match("Jane Doe", "John Smith") is False
    assert names_match("", "John Smith") is None


def test_only_the_shops_own_pages_are_opened_by_address():
    def button(href):
        return SimpleNamespace(evaluate=lambda js: href)
    base = "https://www.ebay.com"
    assert own_page(base, button("/trk/1")) == "https://www.ebay.com/trk/1"
    assert own_page(base, button("https://order.ebay.com/trk?x=1")) == "https://order.ebay.com/trk?x=1"
    for other in ("https://carrier.example/1", "https://notebay.com/1", "https://ebay.com.example/1", "#", "javascript:void(0)", ""):
        assert own_page(base, button(other)) == ""


# ------------------------------------------------------------------ Amazon

def test_amazon_reads_every_package():
    page = Page({order_url(A1): ("Order", [("/progress-tracker/package/1",), ("/progress-tracker/package/1",),
                                           ("/progress-tracker/package/2",), ("/progress-tracker/package/3",)]),
                 SHIP + "1": UPS, SHIP + "2": TBA, SHIP + "3": NOT_YET})
    rows = AmazonTracking(Shop()).read_order(page, A1, "Jane Doe")
    assert [(r["status"], r.get("tracking_number"), r.get("carrier"), r.get("name_ok")) for r in rows] == [
        ("found", "1Z999AA10123456784", "UPS", "yes"), ("found", "TBA316654872000", "Amazon", "yes"),
        ("not_shipped", None, None, None)]
    assert page.opened == [order_url(A1), SHIP + "1", SHIP + "2", SHIP + "3"]       # each package once


def test_amazon_button_without_an_address_is_clicked():
    page = Page({order_url(A1): ("Order", [(SHIP + "1", ""), (SHIP + "2", "")]), SHIP + "1": UPS, SHIP + "2": TBA})
    rows = AmazonTracking(Shop()).read_order(page, A1, "John Smith")
    assert [(r["tracking_number"], r["name_ok"]) for r in rows] == [("1Z999AA10123456784", "no"), ("TBA316654872000", "no")]
    assert page.opened == [order_url(A1), SHIP + "1", order_url(A1), SHIP + "2"]


@pytest.mark.parametrize("text, status, words", [
    ("Preparing for shipment", "not_shipped", "no Track package button"),
    ("This order has been canceled.", "cancelled", "cancelled on Amazon"),
    ("We're unable to load your order", "error", "not in this Amazon account"),
])
def test_amazon_order_without_a_package(text, status, words):
    row, = AmazonTracking(Shop()).read_order(Page({order_url(A1): text}), A1)
    assert row["status"] == status and words in row["error"]


def test_amazon_number_of_another_shop_opens_nothing():
    page = Page({})
    assert AmazonTracking(Shop()).read_order(page, E1)[0]["status"] == "error" and page.opened == []


def test_after_a_sign_in_the_order_is_opened_again():
    page = Page({order_url(A1): "Preparing for shipment"})
    AmazonTracking(Shop("signs in")).read_order(page, A1)
    assert page.opened == [order_url(A1)] * 2
    with pytest.raises(ChallengeError, match="kept asking"):
        AmazonTracking(Shop(*["signs in"] * 5)).read_order(page, A1)


# ------------------------------------------------------------------ eBay

PURCHASES = "https://www.ebay.com/mye/myebay/purchase"
TRACK = "https://order.ebay.com/trk/"


class Box:
    def __init__(self, page):
        self.page = page

    def fill(self, text):
        self.page.typed = text

    def press_sequentially(self, text, **k):
        self.page.typed += text

    def press(self, key):
        assert key == "Enter"
        self.page.searched.append(self.page.typed)


class EbayPage(Page):
    """``orders``: {order number: [Button arguments]}; a button with ``tab=True`` opens another tab."""

    def __init__(self, orders, pages):
        super().__init__(pages)
        self.orders, self.searched, self.typed, self.context = orders, [], "", SimpleNamespace(pages=[self])

    def evaluate(self, js, number=None):
        if number is None:
            return 0
        return len(self.orders[number]) if self.searched and number in self.orders and self.searched[-1] == number else -1

    def locator(self, sel):
        i = int(sel.split("'")[1])
        return SimpleNamespace(first=Button(self, *self.orders[self.searched[-1]][i]))


@pytest.fixture
def ebay(monkeypatch):
    from vendors import tracking_ebay as t
    monkeypatch.setattr(t, "first_visible", lambda page, sel, timeout=0: Box(page) if sel is t.SEARCH_BOX and page.url == PURCHASES else None)
    monkeypatch.setattr(t, "click_loc", lambda page, loc: loc.click() if isinstance(loc, Button) else None)


def test_ebay_searches_the_order_and_reads_its_packages(ebay):
    page = EbayPage({E1: [(TRACK + "1",), (TRACK + "2",)], "25-00000-00001": []},
                    {TRACK + "1": "Package history\nUSPS: 9400111899223344556677", TRACK + "2": "Label created"})
    reader = EbayTracking(Shop())
    assert reader.read_order(page, "25-00000-00001")[0]["status"] == "not_shipped"
    rows = reader.read_order(page, E1)
    assert [(r["status"], r.get("tracking_number"), r.get("carrier")) for r in rows] == [
        ("found", "9400111899223344556677", "USPS"), ("not_shipped", None, None)]
    assert page.opened == [PURCHASES, TRACK + "1", TRACK + "2"]     # the list stays open for the next order
    assert "not in this eBay account" in reader.read_order(page, "25-99999-99999")[0]["error"]
    assert reader.read_order(page, A1)[0]["status"] == "error"


@pytest.mark.parametrize("looks, count, asked", [([-1, 0, 2], 2, 3), ([0, 0, 2], 0, 2), ([-1] * 9, -1, 7), ([1], 1, 1)])
def test_ebay_buttons_can_come_after_the_order(ebay, looks, count, asked):
    page, seen = EbayPage({}, {}), []
    page.evaluate = lambda js, number=None: seen.append(number) or looks[len(seen) - 1]
    assert EbayTracking(Shop()).search(page, E1) == count and len(seen) == asked


def test_ebay_tab_of_a_package_is_closed_again(ebay):
    page = EbayPage({E1: [(TRACK + "1", "")]}, {})
    tab = Page({TRACK + "1": "UPS: 1Z999AA10123456784"})
    page.show = lambda url, show=page.show: (tab.show(url), page.context.pages.append(tab)) if url.startswith(TRACK) else show(url)
    row, = EbayTracking(Shop()).read_order(page, E1)
    assert row["tracking_number"] == "1Z999AA10123456784" and tab.closed and not page.closed


def test_ebay_without_the_search_box_stops(monkeypatch):
    monkeypatch.setattr("vendors.tracking_ebay.first_visible", lambda *a, **k: None)
    with pytest.raises(ChallengeError, match="Search your orders"):
        EbayTracking(Shop()).read_order(EbayPage({}, {}), E1)


# ------------------------------------------------------------------ the run

@pytest.fixture(autouse=True)
def no_wait_limit():
    yield
    attention.limit_wait(None)


def files(tmp_path, orders, vendor="amazon"):
    wb = openpyxl.Workbook()
    wb.active.append(["order_ref", "invoice", "vendor", "vendor_order_number", "customer_name", "purchased_at"])
    for ref, number in orders:
        wb.active.append([ref, f"I-{ref}", vendor, number, "Jane Doe", "2026-12-20"])
    wb.save(tmp_path / "orders.xlsx")
    accounts = {"us": {"amazon": [], "ebay": []}, "au": {"amazon_au": [{"name": "AU", "chrome_profile": "P"}]}}
    accounts["us"].setdefault(vendor, []).append({"name": "AMH Amazon", "chrome_profile": "P1"})
    (tmp_path / "accounts.json").write_text(json.dumps(accounts))


def run(tmp_path, page, shop=None, account="AMH Amazon", start=None):
    class Session:
        def __init__(self, account):
            self.account = account

        def __enter__(self):
            if start:
                raise start
            return self

        def __exit__(self, *exc):
            pass

        def new_page(self):
            return page
    code = tracking.main(["--orders", str(tmp_path / "orders.xlsx"), "--accounts-file", str(tmp_path / "accounts.json"),
                          "--account", account, "--output-dir", str(tmp_path / "out")],
                         session_factory=Session, vendor_factory=lambda a: shop or Shop())
    done = tmp_path / "out" / "tracking-done.xlsx"
    if not done.exists():
        return code, []
    head, *rows = openpyxl.load_workbook(done).active.iter_rows(values_only=True)
    return code, [{k: v or "" for k, v in zip(head, r)} for r in rows]


def test_run_reads_all_orders(tmp_path):
    files(tmp_path, [("a", f"{A1}, {A2}"), ("b", "")])
    page = Page({order_url(A1): ("Order", [("/progress-tracker/package/1",)]), SHIP + "1": UPS, order_url(A2): "Preparing"})
    code, rows = run(tmp_path, page)
    assert code == 0 and page.closed
    assert [(r["order_ref"], r["vendor_order_number"], r["status"], r["tracking_number"]) for r in rows] == [
        ("a", A1, "found", "1Z999AA10123456784"), ("a", A2, "not_shipped", ""), ("b", "", "error", "")]
    log = (tmp_path / "out" / "tracking-log.txt").read_text(encoding="utf-8")
    assert "1 tracking number(s) read for 2 order(s)" in log and "Jane" not in log       # no customer names in the log


def test_run_stops_when_nobody_signs_in(tmp_path):
    files(tmp_path, [("a", A1), ("b", A2)])
    page = Page({order_url(A1): "Preparing"})
    code, rows = run(tmp_path, page, Shop(None, "login wall; nobody signed in"))
    assert code == 1 and page.opened == [order_url(A1), order_url(A2)]
    assert [(r["status"], r["error"]) for r in rows][1] == ("error", "login wall; nobody signed in")
    code, rows = run(tmp_path, Page({}), Shop("login wall; nobody signed in"))
    assert code == 1 and [r["error"] for r in rows] == ["login wall; nobody signed in"] * 2      # b is not opened at all


def test_one_order_that_fails_does_not_stop_the_others(tmp_path):
    files(tmp_path, [("a", A1), ("b", A2)])

    class Slow(Page):
        def goto(self, url, **k):
            if A1 in url:
                raise RuntimeError("net::ERR_FAILED")
            super().goto(url)
    code, rows = run(tmp_path, Slow({order_url(A2): "Preparing"}))
    assert code == 0 and [r["status"] for r in rows] == ["error", "not_shipped"] and "ERR_FAILED" in rows[0]["error"]


def test_run_refuses_what_it_cannot_read(tmp_path):
    files(tmp_path, [("a", A1)])
    assert run(tmp_path, Page({}), account="nobody")[0] == 2
    assert run(tmp_path, Page({}), account="AU")[0] == 2
    assert run(tmp_path, Page({}), start=BrowserStartError("no key"))[0] == 3
    wb = openpyxl.Workbook()
    wb.active.append(["something"])
    wb.save(tmp_path / "orders.xlsx")
    assert run(tmp_path, Page({}))[0] == 2


def test_a_person_gets_less_time_during_tracking(monkeypatch, tmp_path):
    monkeypatch.setattr(attention, "ROOT", tmp_path)
    (tmp_path / "agent.json").write_text('{"human_wait_minutes": 15}')
    assert attention.wait_minutes() == 15
    attention.limit_wait(3)
    assert attention.wait_minutes() == 3
    (tmp_path / "agent.json").write_text('{"human_wait_minutes": 0}')
    assert attention.wait_minutes() == 0


# ------------------------------------------------------------------ the agent

def test_only_a_us_buying_laptop_asks_for_tracking(tmp_path):
    class Asked(Http):
        def get(self, url, params=None, **k):
            self.params = params
            return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"job_id": None})
    for cfg, kinds in (({}, KINDS), ({"buy_laptop": True}, BUYER_KINDS), ({"fetch_only": True}, "fetch_orders")):
        http = Asked()
        agent, _ = make(tmp_path, http)
        agent.cfg.update(cfg)
        agent.next_job()
        assert http.params["kinds"] == kinds
    assert "tracking" not in KINDS and BUYER_KINDS.endswith(",tracking")


def test_agent_runs_a_tracking_job(tmp_path, monkeypatch):
    asked = []

    class Files(Http):
        def get(self, url, **k):
            asked.append(url)
            return super().get(url, **k)
    job = {**JOB, "kind": "tracking", "region": "us", "marketplace": "", "store_name": "AMH", "account": "AMH Amazon"}
    cmd = build_command(job, "py", tmp_path)
    assert cmd[:2] == ["py", "run_tracking.py"] and "--place" not in cmd and "--mapping" not in cmd
    monkeypatch.setattr(agent_module, "own_profiles", lambda path: None)
    agent, procs = make(tmp_path, Files())
    agent.cfg.update(buy_laptop=True, regions=["us"])     # no card is set: tracking needs none
    monkeypatch.setattr(agent, "refuse_off_vpn", lambda job: None)
    assert agent.run_job(job) == 0 and len(procs) == 1
    assert "https://s/o" in asked and "https://s/a" in asked and "https://s/m" not in asked      # there is no mapping
    assert agent.start_line(job).startswith("tracking j1: AMH / AMH Amazon (GET TRACKING)")
