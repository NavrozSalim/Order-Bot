"""All items of one marketplace order in one cart, one checkout and one Place your order (Amazon, Costway).

Nothing is bought when any item of the order cannot be. Amazon may split the purchase into several orders:
each item gets the order number that holds it."""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest

from core import pipeline
from core import results as R
from vendors import amazon as amz
from vendors.amazon_au import AmazonAU
from vendors.base import Vendor
from vendors.costway_au import CostwayAU
from tests.helpers import H, FakeSession, PRODUCT_HTML, kogan_row, write_accounts, write_xlsx
from tests.test_pipeline import sheet

URL = {"K-1": "https://www.amazon.com.au/dp/B0AAAAAAA1", "K-2": "https://www.amazon.com.au/dp/B0AAAAAAA2",
       "K-3": "https://www.amazon.com.au/dp/B0AAAAAAA3"}


class CartVendor(Vendor):
    name, region = "amazon_au", "au"
    stock_selectors, qty_selectors, add_selectors = ["#stock"], ["#qty"], ["#add"]
    multi_item_cart = True
    reads_checkout_total = True

    def __init__(self, account):
        super().__init__(account)
        self.calls, self.url = [], ""
        CartVendor.last = self

    def clear_cart(self, page):
        self.calls.append("clear")

    def open_product(self, page, url):
        self.url = url
        self.calls.append(("open", url))

    def read_stock(self, page):
        return CartVendor.stock.get(self.url, 7)

    def add_to_cart(self, page):
        self.calls.append(("add", self.url))

    def fill_shipping(self, page, line):
        self.calls.append(("ship", line.buy_qty, line.cart_items, line.ship_name))

    def choose_delivery(self, page, line):
        return dict(CartVendor.delivery)

    def read_checkout_total(self, page):
        return CartVendor.total

    def submit_order(self, page):
        self.calls.append("submit")

    def read_order_number(self, page):
        return "503-1111111-1111111"

    def read_order_numbers(self, page, entries):
        if CartVendor.numbers is None:
            return super().read_order_numbers(page, entries)
        return [(CartVendor.numbers.get(e.url), "") for e in entries]


IN_8 = {"date": date(2026, 12, 3), "days": 4, "fee": Decimal("5.00"), "text": "Thursday 3 Dec $5.00"}


@pytest.fixture(autouse=True)
def reset():
    CartVendor.stock, CartVendor.numbers = {}, None
    CartVendor.delivery, CartVendor.total = IN_8, Decimal("50.00")


def run(tmp_path, rows, max_totals=None, place=True, vendor=CartVendor):
    orders = write_xlsx(tmp_path / "o.xlsx", H["kogan"], rows)
    cols = ["SKU", "Vendor", "Vendor URL", "Vendor SKU", "Max Price", "Max Total"]
    skus = list(dict.fromkeys(r["ProductCode"] for r in rows))
    maps = [dict(zip(cols, [s, "amazon_au", URL.get(s, URL["K-1"]), "", None, (max_totals or {}).get(s)]))
            for s in skus if s != "NOPE"]
    mp = write_xlsx(tmp_path / "m.xlsx", cols, maps)
    acc = write_accounts(tmp_path / "acc.json")
    pipeline.main("au", ["--marketplace", "kogan", "--orders", str(orders), "--mapping", str(mp), "--account", "acct",
                         "--accounts-file", str(acc), "--output-dir", str(tmp_path / "out")] + (["--place"] if place else []),
                  session_factory=lambda a: FakeSession(PRODUCT_HTML), vendor_factory=lambda a: vendor(a))
    out = tmp_path / "out"
    rows = {r["sku"]: r for r in sheet(out / "kogan-done.xlsx") + sheet(out / "kogan-remaining.xlsx")}
    return rows


def test_two_items_of_one_order_are_one_checkout_with_one_number(tmp_path):
    got = run(tmp_path, [kogan_row("K1", "K-1", Quantity=2), kogan_row("K1", "K-2")])
    calls = CartVendor.last.calls
    assert calls.count("clear") == 1 and calls.count("submit") == 1
    assert [c for c in calls if c[0] == "add"] == [("add", URL["K-1"]), ("add", URL["K-2"])]
    assert ("ship", 3, 2, "Test Buyer") in calls       # 3 pieces, 2 products, the customer's name
    assert {s: (r["status"], r["vendor_order_number"]) for s, r in got.items()} == {
        "K-1": (R.PURCHASED, "503-1111111-1111111"), "K-2": (R.PURCHASED, "503-1111111-1111111")}


def test_amazon_split_gives_each_item_its_own_number(tmp_path):
    CartVendor.numbers = {URL["K-1"]: "503-5172413-7311817", URL["K-2"]: "503-0595304-9777401"}
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2")])
    assert CartVendor.last.calls.count("submit") == 1
    assert got["K-1"]["vendor_order_number"] == "503-5172413-7311817"
    assert got["K-2"]["vendor_order_number"] == "503-0595304-9777401"


def test_one_item_out_of_stock_buys_nothing_and_empties_the_cart(tmp_path):
    CartVendor.stock = {URL["K-2"]: 0}
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2"), kogan_row("K1", "K-3")])
    calls = CartVendor.last.calls
    assert "submit" not in calls and not any(c[0] == "ship" for c in calls if isinstance(c, tuple))
    assert calls[-1] == "clear"                         # what was added is taken out again
    assert ("open", URL["K-3"]) not in calls            # stops at the first item that fails
    assert got["K-2"]["status"] == R.OUT_OF_STOCK
    for s in ("K-1", "K-3"):
        assert got[s]["status"] == R.FAILED and "nothing of this order was bought" in got[s]["error"]
        assert "K-2" in got[s]["error"] and "out_of_stock" in got[s]["error"]


def test_unmapped_item_holds_the_whole_order_before_any_browser(tmp_path):
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "NOPE")])
    assert got["NOPE"]["status"] == R.UNMAPPED
    assert got["K-1"]["status"] == R.FAILED and "nothing of this order was bought" in got["K-1"]["error"]
    assert CartVendor.last.calls == []                   # no browser step at all


def test_different_orders_are_separate_checkouts(tmp_path):
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K2", "K-2")])
    assert CartVendor.last.calls.count("submit") == 2 and CartVendor.last.calls.count("clear") == 2
    assert all(r["status"] == R.PURCHASED for r in got.values())


def test_order_total_is_checked_against_the_orders_max_totals_added_up(tmp_path):
    CartVendor.total = Decimal("61.00")                 # above 30 + 30
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2")], {"K-1": "30.00", "K-2": "30.00"})
    assert "submit" not in CartVendor.last.calls
    assert all(r["status"] == R.LOSS_AFTER_DELIVERY for r in got.values())
    assert "above Max Total 60.00" in got["K-1"]["error"]


def test_delivery_fee_once_and_total_shared_over_the_lines(tmp_path):
    CartVendor.total = Decimal("50.00")
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2")], {"K-1": "45.00", "K-2": "15.00"})
    assert [got[s]["delivery_fee"] for s in ("K-1", "K-2")] == [5, 0]
    assert got["K-1"]["checkout_total"] == 37.5 and got["K-2"]["checkout_total"] == 12.5
    assert got["K-1"]["delivery_date"] == got["K-2"]["delivery_date"] == "2026-12-03"


def test_too_late_delivery_buys_none(tmp_path):
    CartVendor.delivery = {"too_late": True, "reason": "shipment 2 of 2: earliest delivery is 18 days away"}
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2")])
    assert "submit" not in CartVendor.last.calls
    assert all(r["status"] == R.DELIVERY_TOO_LATE and "shipment 2 of 2" in r["error"] for r in got.values())


def test_dry_run_stops_before_place_order(tmp_path):
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2")], place=False)
    assert "submit" not in CartVendor.last.calls
    assert all(r["status"] == R.READY for r in got.values())


def test_number_not_read_is_recorded_as_unread(tmp_path):
    CartVendor.numbers = {URL["K-1"]: "503-5172413-7311817"}
    got = run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2")])
    assert got["K-2"]["status"] == R.PURCHASED and got["K-2"]["vendor_order_number"] == "UNREAD"


def test_vendor_without_one_cart_still_buys_item_by_item(tmp_path):
    class OneByOne(CartVendor):
        multi_item_cart = False
    run(tmp_path, [kogan_row("K1", "K-1"), kogan_row("K1", "K-2")], vendor=OneByOne)
    assert CartVendor.last.calls.count("submit") == 2


def test_amazon_and_costway_buy_an_order_in_one_cart():
    assert AmazonAU.multi_item_cart and CostwayAU.multi_item_cart


# ---- Amazon: order numbers -------------------------------------------------------------------------------
class ThanksPage:
    """Confirmation page text, then "Returns & orders" answered by the matching rule of _FIND_ORDER_JS."""

    def __init__(self, body, cards):
        self.body, self.cards, self.url, self.calls = body, cards, "", []

    def inner_text(self, sel="body", **k):
        return self.body

    def goto(self, url, **k):
        self.url = url

    def wait_for_load_state(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        pass

    def locator(self, sel):
        return SimpleNamespace(count=lambda: 0)

    def evaluate(self, js, arg=None):
        if js is amz._FIND_ORDER_JS:
            title, name, asin, allowed = arg
            self.calls.append(asin)
            for number, card_asin, card_name in self.cards:
                if allowed and number not in allowed:
                    continue
                if card_asin == asin and (not name or name == card_name):
                    return number
            return None
        return 0


ENTRIES = [SimpleNamespace(url=URL["K-1"]), SimpleNamespace(url=URL["K-2"])]


def _amazon():
    v = AmazonAU(SimpleNamespace(email="", chrome_profile="P3", vendor="amazon_au"))
    v._ship_name = "Ange N"
    return v


def test_amazon_one_number_on_the_confirmation_page_is_every_items():
    page = ThanksPage("Order placed, thanks! Order number 503-1234567-7654321", [])
    assert _amazon().read_order_numbers(page, ENTRIES) == [("503-1234567-7654321", "")] * 2
    assert page.calls == []                              # no need to open Returns & orders


def test_amazon_split_order_matched_by_asin_in_returns_and_orders(monkeypatch):
    monkeypatch.setattr(amz, "settle", lambda page, ms=800: None)
    monkeypatch.setattr(amz, "goto", lambda page, url: page.goto(url))
    page = ThanksPage("Order placed. 503-5172413-7311817 503-0595304-9777401",
                      [("503-0595304-9777401", "B0AAAAAAA2", "Ange N"), ("503-5172413-7311817", "B0AAAAAAA1", "Ange N"),
                       ("503-9999999-9999999", "B0AAAAAAA1", "Ange N")])   # an older order of the same product
    got = _amazon().read_order_numbers(page, ENTRIES)
    assert got == [("503-5172413-7311817", ""), ("503-0595304-9777401", "")]
    assert page.url.endswith(amz.ORDER_HISTORY_PATH)


def test_amazon_split_order_not_matched_keeps_all_numbers_with_a_note(monkeypatch):
    monkeypatch.setattr(amz, "settle", lambda page, ms=800: None)
    monkeypatch.setattr(amz, "goto", lambda page, url: page.goto(url))
    page = ThanksPage("503-5172413-7311817 and 503-0595304-9777401", [("503-5172413-7311817", "B0AAAAAAA1", "Ange N")])
    got = _amazon().read_order_numbers(page, ENTRIES)
    assert got[0] == ("503-5172413-7311817", "")
    assert got[1][0] == "503-5172413-7311817, 503-0595304-9777401" and "split this purchase into 2" in got[1][1]


@pytest.mark.parametrize("url, asin", [
    ("https://www.amazon.com.au/dp/B08QF7YH9G", "B08QF7YH9G"),
    ("https://www.amazon.com.au/Some-Title/dp/b08qf7yh9g/ref=sr_1_1?x=1", "B08QF7YH9G"),
    ("https://www.amazon.com/gp/product/B0C9ZQC2FT?th=1", "B0C9ZQC2FT"),
    ("https://www.amazon.com.au/s?k=phone", ""),
])
def test_asin_of(url, asin):
    assert amz.asin_of(url) == asin


# ---- Amazon: one delivery choice per shipment ------------------------------------------------------------
class ShipmentsPage:
    def __init__(self, rows):
        self.rows = [dict(r) for r in rows]
        self.url = ""

    def evaluate(self, js, arg=None):
        if js is amz._DELIVERY_ROWS_JS:
            return [{**r, "shown": True} for r in self.rows]
        if js is amz._CLICK_RADIO_JS:
            name = self.rows[arg]["name"]
            for r in self.rows:
                if r["name"] == name:
                    r["checked"] = r["index"] == arg
            return True
        if js is amz._PACKAGING_JS:
            return {"kind": "", "ok": None}
        return None

    def locator(self, sel):
        raise RuntimeError("use the script")

    def wait_for_load_state(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        pass


def _row(i, name, text, checked=False):
    return {"index": i, "name": name, "text": text, "checked": checked}


TODAY = date(2026, 11, 29)


def test_amazon_picks_delivery_in_each_shipment():
    page = ShipmentsPage([_row(0, "s1", "Friday 4 Dec FREE", True), _row(1, "s1", "Tuesday 1 Dec $9.99"),
                          _row(2, "s2", "Monday 14 Dec FREE", True), _row(3, "s2", "Wednesday 2 Dec FREE")])
    got = _amazon().choose_delivery(page, None, today=TODAY)
    assert page.rows[0]["checked"] and page.rows[3]["checked"] and not page.rows[2]["checked"]
    assert got["date"] == date(2026, 12, 4) and got["fee"] == 0
    assert "Friday 4 Dec" in got["text"] and "Wednesday 2 Dec" in got["text"]


def test_amazon_shipment_too_late_buys_none():
    page = ShipmentsPage([_row(0, "s1", "Friday 4 Dec FREE", True), _row(1, "s2", "Friday 18 Dec FREE", True)])
    got = _amazon().choose_delivery(page, None, today=TODAY)
    assert got["too_late"] and got["reason"].startswith("shipment 2 of 2")


# ---- Amazon: "Deliver to this address" gone after the address is ticked ---------------------------------
def test_amazon_deliver_here_gone_after_ticking_is_not_an_error(monkeypatch):
    class Gone:
        def click(self, timeout=None):
            raise TimeoutError("waiting for locator")

    seen = []

    def fake_first_visible(page, selectors, timeout=2500):
        if selectors is amz.DELIVER_HERE:
            seen.append(1)
            return Gone() if len(seen) == 1 else None   # there when looked for, gone at the click
        return None

    monkeypatch.setattr(amz, "first_visible", fake_first_visible)
    monkeypatch.setattr(amz.Amazon, "select_customer_address", staticmethod(lambda page, line: True))
    _amazon().deliver_to_customer(SimpleNamespace(url=""), SimpleNamespace())
    assert len(seen) == 2


def test_a_late_delivery_is_accepted_only_when_every_item_of_the_order_was_forced():
    from types import SimpleNamespace
    yes, no = SimpleNamespace(late_ok=True), SimpleNamespace(late_ok=False)
    vendor = SimpleNamespace()
    for entries, want in (([yes, yes], True), ([yes, no], False), ([yes], True), ([no], False)):
        pipeline._accept_late(vendor, entries)   # one vendor object buys several orders: set anew for each
        assert vendor.late_ok is want
