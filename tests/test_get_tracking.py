"""Get tracking on a US buying laptop: made-up Amazon and eBay pages, no real browser."""
import json
from types import SimpleNamespace

import openpyxl
import pytest

import agent as agent_module
from agent import BUYER_KINDS, FETCH_KINDS, KINDS, build_command
from core import attention, tracking
from core.errors import BrowserStartError
from tests.test_agent import JOB, Http, make
from vendors import tracking_ebay as ebay_js
from vendors.base import ChallengeError
from vendors.tracking_amazon import AmazonTracking, parse_tracking_page
from vendors.tracking_ebay import EbayTracking, parse_package
from vendors.tracking_pages import arrival, names_match, own_page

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


@pytest.mark.parametrize("text, says", [
    (UPS, "Arriving tomorrow"),
    # the owner's pictures: an Amazon order that has not shipped, and an eBay order
    ("Arriving Monday\nSee all orders\nOrdered\nOrdered\nShipped\nOut for delivery\nDelivered\nCancel order\n"
     "Update delivery instructions\nBuy again", "Arriving Monday"),
    ("SHIPPED TO YOU\nArrives by Mon, Jan 4 8:00pm\nElectric Silent Violin Fiddle 4/4 Size & Free Case", "Arrives by Mon, Jan 4 8:00pm"),
    ("Arriving tomorrow by 10 PM\nUpdate delivery instructions", "Arriving tomorrow by 10 PM"),
    ("Arriving today 2 PM - 6 PM\nOut for delivery", "Arriving today 2 PM - 6 PM"),
    ("Arriving January 5 - January 8", "Arriving January 5 - January 8"),
    ("Arriving Jan 5 - 8", "Arriving Jan 5 - 8"),
    ("Now expected by Tuesday\nWas expected January 3\nOriginally expected Jan 2", "expected by Tuesday"),
    ("Estimated delivery\nTue, Jan 5 - Fri, Jan 8\nPackage history\nUPS: 1Z999AA10123456784", "Estimated delivery Tue, Jan 5 - Fri, Jan 8"),
    ("Estimated between Tue, Jan 5 and Fri, Jan 8 to 10001", "Estimated between Tue, Jan 5 and Fri, Jan 8"),
    ("Your package was delivered on Wed, Dec 30, 2026 at 2:15 PM, signed by J. DOE", "delivered on Wed, Dec 30, 2026 at 2:15 PM"),
    ("Delivered\nTue, Dec 30\nDelivered\nMonday, December 29", "Delivered Tue, Dec 30"),
    ("Delivered\nYour package was left near the front door\n2:12 PM\nDelivered\nMonday, December 29", ""),    # the day before
    (TBA, ""),
    ("Delivery by Amazon\nTuesday, December 29\nPackage arrived at a carrier facility\nFREE delivery Tue, Jan 6", ""),
    ("We will text you when it is delivered Tuesday\nIt could not be delivered Dec 30", ""),
    ("", ""),
])
def test_arrival_day_in_the_shops_own_words(text, says):
    assert arrival(text) == says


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
    assert [r.get("arrival") for r in rows] == ["Arriving tomorrow", "", ""]


def test_the_order_tells_the_day_when_the_page_of_its_only_package_does_not(ebay):
    page = Page({order_url(A1): ("Arriving Tuesday", [("/progress-tracker/package/1",)]), SHIP + "1": TBA})
    assert AmazonTracking(Shop()).read_order(page, A1)[0]["arrival"] == "Arriving Tuesday"
    page = EbayPage({E1: [(TRACK + "1",)]}, {TRACK + "1": USPS}, newest=[E1])
    page.text = "Order total $20\nEstimated delivery Tue, Jan 5"
    assert EbayTracking(Shop()).read_order(page, E1)[0]["arrival"] == "Estimated delivery Tue, Jan 5"
    page = EbayPage({E1: [(TRACK + "1",), (TRACK + "2",)]}, {TRACK + "1": USPS, TRACK + "2": "UPS: 1Z999AA10123456784\nDelivered Dec 30"},
                    newest=[E1])
    page.text = "Estimated delivery Tue, Jan 5"
    assert [r["arrival"] for r in EbayTracking(Shop()).read_order(page, E1)] == ["", "Delivered Dec 30"]    # which package?


def test_an_order_that_has_not_shipped_has_an_arrival_day_too(ebay):
    page = Page({order_url(A1): ("Order", [("/progress-tracker/package/1",)]), SHIP + "1": "Arriving Monday\nOrdered\nShipped\nDelivered",
                 order_url(A2): "Arriving Tuesday\nPreparing for shipment"})
    for number, says in ((A1, "Arriving Monday"), (A2, "Arriving Tuesday")):
        row, = AmazonTracking(Shop()).read_order(page, number)
        assert (row["status"], row["arrival"]) == ("not_shipped", says)


DETAILS = "https://order.ebay.com/ord/show?orderId=1"


def test_ebay_order_details_are_opened_only_for_a_missing_arrival_day(ebay):
    def read(package, tracks=1, listed="", details="SHIPPED TO YOU\nArrives by Mon, Jan 4 8:00pm", **kw):
        page = EbayPage({E1: [(TRACK + "1",)] * tracks}, {TRACK + "1": package, DETAILS: details}, newest=[E1])
        page.text, page.details = listed, DETAILS
        row, = EbayTracking(Shop(**kw)).read_order(page, E1)
        return row["status"], row["arrival"], page.opened[1:]
    by = "Arrives by Mon, Jan 4 8:00pm"
    assert read(USPS) == ("found", by, [TRACK + "1", DETAILS])
    assert read(USPS + "\nDelivered Dec 30") == ("found", "Delivered Dec 30", [TRACK + "1"])
    assert read(USPS, listed=by) == ("found", by, [TRACK + "1"])
    assert read("", tracks=0) == ("not_shipped", by, [DETAILS])
    assert read("", tracks=0, listed=by) == ("not_shipped", by, [])
    assert read(USPS, details="Order details") == ("found", "", [TRACK + "1", DETAILS])


def test_ebay_number_stays_when_the_order_details_ask_for_a_person(ebay):
    page = EbayPage({E1: [(TRACK + "1",)]}, {TRACK + "1": USPS}, newest=[E1])
    page.details, shop = DETAILS, Shop()

    def guard(p):
        if p.url == DETAILS:
            raise ChallengeError("a check of the shop")
    shop.guard = guard
    row, = EbayTracking(shop).read_order(page, E1)
    assert (row["status"], row["tracking_number"], row["arrival"]) == ("found", "9400111899223344556677", "")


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


def test_amazon_page_that_is_drawn_late_is_waited_for():
    page = Page({order_url(A1): "Order", SHIP + "1": "Arriving tomorrow"})
    waits = []

    def wait(ms):
        waits.append(ms)
        if page.url == order_url(A1):
            page.pages[order_url(A1)] = ("Order", [("/progress-tracker/package/1",)])
        elif ms == 1500 and waits.count(1500) > 3:
            page.pages[SHIP + "1"] = UPS
    page.wait_for_timeout = wait
    assert AmazonTracking(Shop()).read_order(page, A1)[0]["status"] == "found"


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
    """``orders``: {order number: [Button arguments]}. ``newest``: the orders the page lists before any search. ``draws``:
    how many looks it takes until the page is drawn. ``button``: False: the box has no Search button of its own."""

    def __init__(self, orders, pages, newest=(), draws=0, button=True, box=True):
        super().__init__(pages)
        self.orders, self.searched, self.typed, self.context = orders, [], "", SimpleNamespace(pages=[self])
        self.newest, self.draws, self.has_button, self.box = newest, draws, button, box
        self.enter_works = self.button_works = True
        self.text = self.details = ""      # of the order in the list: its words, and the address of its order details
        self.late = {}      # {order number: looks until its buttons are drawn}

    def evaluate(self, js, number=None):
        if js is ebay_js._SEARCH_JS:
            return "" if self.url != PURCHASES or self.draws or not self.box else "button" if self.has_button else "enter"
        if js is not ebay_js._ORDER_JS:
            return []
        if self.draws:
            self.draws -= 1
            return None
        shown = self.searched[-1:] or list(self.newest)
        if self.url != PURCHASES or number not in shown or number not in self.orders:
            return None
        if self.late.get(number):
            self.late[number] -= 1
            return {"tracks": 0, "buttons": []}
        n = len(self.orders[number])
        return {"tracks": n, "buttons": ["Track package"] * bool(n) + ["Leave feedback"], "text": self.text, "details": bool(self.details)}

    def locator(self, sel):
        if sel == "[data-orderbot-box]":
            return SimpleNamespace(first=Box(self))
        if sel == "[data-orderbot-go]":
            return SimpleNamespace(first="go")
        if sel == "[data-orderbot-details]":
            return SimpleNamespace(first=Button(self, self.details))
        i = int(sel.split("'")[1])
        return SimpleNamespace(first=Button(self, *self.orders[(self.searched or self.newest)[-1]][i]))


class Box:
    def __init__(self, page):
        self.page = page

    def fill(self, text):
        self.page.typed = text

    def press_sequentially(self, text, **k):
        self.page.typed += text

    def press(self, key):
        assert key == "Enter"
        if self.page.enter_works:
            self.page.searched.append(self.page.typed)


@pytest.fixture
def ebay(monkeypatch):
    def click(page, loc):
        if loc == "go" and page.button_works:
            page.searched.append(page.typed)
        elif isinstance(loc, Button):
            loc.click()
    monkeypatch.setattr(ebay_js, "click_loc", click)


USPS = "Package history\nUSPS: 9400111899223344556677"


def test_ebay_searches_the_order_and_reads_its_packages(ebay):
    page = EbayPage({E1: [(TRACK + "1",), (TRACK + "2",)], "25-00000-00001": []}, {TRACK + "1": USPS, TRACK + "2": "Label created"})
    reader = EbayTracking(Shop())
    row, = reader.read_order(page, "25-00000-00001")
    assert row["status"] == "not_shipped" and "it shows: Leave feedback" in row["error"]
    rows = reader.read_order(page, E1)
    assert [(r["status"], r.get("tracking_number"), r.get("carrier")) for r in rows] == [
        ("found", "9400111899223344556677", "USPS"), ("not_shipped", None, None)]
    assert page.opened == [PURCHASES, TRACK + "1", TRACK + "2"]     # the list stays open for the next order
    assert "not in this eBay account" in reader.read_order(page, "25-99999-99999")[0]["error"]
    assert reader.read_order(page, A1)[0]["status"] == "error"


def test_ebay_page_that_is_drawn_late_is_waited_for(ebay):
    """The first real try: the box was not on the page yet, and the bot took that for a signed-out account."""
    page = EbayPage({E1: [(TRACK + "1",)]}, {TRACK + "1": USPS}, draws=9)
    assert EbayTracking(Shop()).read_order(page, E1)[0]["tracking_number"] == "9400111899223344556677"
    assert page.opened == [PURCHASES, TRACK + "1"] and page.searched == [E1]


def test_ebay_package_page_without_a_number_is_not_called_unshipped(ebay):
    page = EbayPage({E1: [(TRACK + "1",)]}, {TRACK + "1": "Label created"}, newest=[E1])
    row, = EbayTracking(Shop()).read_order(page, E1)
    assert row["status"] == "error" and "shows no tracking number" in row["error"]


def test_ebay_newest_orders_need_no_search(ebay):
    for box in (True, False):       # also when eBay changes the box
        page = EbayPage({E1: [(TRACK + "1",)]}, {TRACK + "1": USPS}, newest=[E1], box=box)
        assert EbayTracking(Shop()).read_order(page, E1)[0]["status"] == "found"
        assert page.searched == []


@pytest.mark.parametrize("button, button_works, searched", [(True, True, 1), (True, False, 1), (False, True, 1)])
def test_ebay_search_button_or_enter(ebay, button, button_works, searched):
    page = EbayPage({E1: []}, {}, button=button)
    page.button_works = button_works
    assert EbayTracking(Shop()).find_order(page, E1)["tracks"] == 0
    assert page.searched == [E1] * searched


def test_ebay_buttons_can_come_after_the_order(ebay):
    page = EbayPage({E1: [(TRACK + "1",)]}, {TRACK + "1": USPS}, newest=[E1])
    page.late = {E1: 1}
    assert EbayTracking(Shop()).read_order(page, E1)[0]["status"] == "found"


def test_ebay_tab_of_a_package_is_closed_again(ebay):
    page = EbayPage({E1: [(TRACK + "1", "")]}, {})
    tab = Page({TRACK + "1": "UPS: 1Z999AA10123456784"})
    page.show = lambda url, show=page.show: (tab.show(url), page.context.pages.append(tab)) if url.startswith(TRACK) else show(url)
    row, = EbayTracking(Shop()).read_order(page, E1)
    assert row["tracking_number"] == "1Z999AA10123456784" and tab.closed and not page.closed


def test_ebay_without_orders_and_box_stops_and_says_what_it_sees(ebay):
    page = EbayPage({}, {}, box=False)
    with pytest.raises(ChallengeError, match=r"did not show the orders .*mye/myebay/purchase"):
        EbayTracking(Shop()).read_order(page, E1)
    assert page.opened == [PURCHASES] * 2
    page = EbayPage({}, {}, box=False)
    with pytest.raises(ChallengeError, match="nobody signed in"):
        EbayTracking(Shop("nobody signed in")).read_order(page, E1)


def test_ebay_clue_has_no_address():
    text = "Tracking details\nShipping address\nShip to Jane Doe\nPackage delivered"
    assert ebay_js.clue(text) == "Tracking details | Package delivered"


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
    assert [r["arrival"] for r in rows] == ["Arriving tomorrow", "", ""] and rows[0]["read_at"].endswith("+00:00")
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
    for cfg, kinds in (({}, KINDS), ({"buy_laptop": True}, BUYER_KINDS), ({"fetch_only": True}, FETCH_KINDS)):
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
