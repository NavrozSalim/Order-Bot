"""The US bot buys, and reads prices, only on the page of the ordered product: same ASIN / eBay item number as the link."""
import pytest

from core import pipeline
from core.browser import Account
from core.mapping import MapEntry
from vendors import amazon, amazon_au, ebay_au, ebay_us, product_id
from vendors.product_id import RIGHT
from tests.helpers import H, PRODUCT_HTML, FakePage, FakeSession, reverb_row, write_accounts, write_mapping, write_xlsx
from tests.test_pipeline import FakeVendor, sheet

WANT, OTHER = "B0TEST0001", "B0TEST0002"
AMZ = f"https://www.amazon.com/dp/{WANT}"
ITEM, OTHER_ITEM = "123456789012", "210987654321"
EBAY = f"https://www.ebay.com/itm/{ITEM}?var=5"


class Page(FakePage):
    """``shows``: what the page's own ID is at each look (the last one stays); an Exception is raised."""

    def __init__(self, shows, url=AMZ):
        super().__init__(PRODUCT_HTML)
        self.shows, self.url, self.waits = list(shows), url, 0

    def evaluate(self, script, *args):
        now = self.shows.pop(0) if len(self.shows) > 1 else self.shows[0]
        if isinstance(now, Exception):
            raise now
        return ["buy box", now] if now else None

    def wait_for_timeout(self, ms):
        self.waits += 1


def shop(cls, opened, lands=None):
    """The real vendor class; opening a product is only noted."""
    v = cls(Account("a", cls.name, cls.region, "Default"))

    def open_product(page, url):
        opened.append(url)
        page.url = lands or url
        v._title = f"title {len(opened)}"
    v.open_product = open_product
    v.cart_titles = {}
    return v


@pytest.mark.parametrize("cls, url, want", [
    (amazon.Amazon, AMZ, WANT),
    (amazon.Amazon, f"https://www.amazon.com/Some-Thing/dp/{WANT.lower()}/ref=x?th=1", WANT),
    (amazon.Amazon, "https://www.amazon.com/s?k=lamp", ""),
    (ebay_us.EbayUS, EBAY, ITEM),
    (ebay_us.EbayUS, f"https://www.ebay.com/itm/Some-Thing/{ITEM}", ITEM),
    (ebay_us.EbayUS, "https://www.ebay.com/p/27032254618", ""),
])
def test_id_in_the_product_link(cls, url, want):
    assert cls.link_id(url) == want


@pytest.mark.parametrize("cls, url, own", [(amazon.Amazon, AMZ, WANT), (ebay_us.EbayUS, EBAY, ITEM)])
def test_the_ordered_product_is_opened_once(cls, url, own):
    opened = []
    assert shop(cls, opened).check_product(Page([own], url), url) == RIGHT
    assert opened == []


def test_an_id_drawn_late_is_waited_for():
    opened, page = [], Page([RuntimeError("Execution context was destroyed"), None, WANT])
    assert shop(amazon.Amazon, opened).check_product(page, AMZ) == RIGHT
    assert page.waits == 2 and opened == []


def test_amazon_other_colour_is_opened_again_as_exactly_the_ordered_one():
    opened = []
    v = shop(amazon.Amazon, opened)
    v.cart_titles[AMZ] = "title of the other colour"
    assert v.check_product(Page([OTHER, WANT]), AMZ) == RIGHT
    assert opened == [f"https://www.amazon.com/dp/{WANT}?th=1&psc=1"]
    assert v.cart_titles[AMZ] == "title 1"      # the order is later looked up with the ordered product's title


def test_still_another_product_after_the_second_open_is_wrong():
    for cls, url, other, says in [
            (amazon.Amazon, AMZ, OTHER, f"Amazon opened ASIN {OTHER}, this order needs {WANT}"),
            (ebay_us.EbayUS, EBAY, OTHER_ITEM, f"eBay opened item number {OTHER_ITEM}, this order needs {ITEM}")]:
        opened = []
        assert shop(cls, opened).check_product(Page([other], url), url) == (True, says)
        assert len(opened) == 1
    assert opened == [EBAY]


def test_another_products_address_counts_when_the_page_shows_no_id():
    there = f"https://www.ebay.com/itm/{OTHER_ITEM}"
    got = shop(ebay_us.EbayUS, [], lands=there).check_product(Page([None], there), EBAY)
    assert got.wrong and OTHER_ITEM in got.problem


def test_a_page_without_an_id_is_not_sure_even_with_the_right_address():
    opened = []
    got = shop(amazon.Amazon, opened).check_product(Page([None]), AMZ)
    assert not got.wrong and got.problem == f"no ASIN found on the page Amazon opened, so the bot cannot be sure it is {WANT}"
    assert opened == []


def test_a_link_without_an_id_uses_the_vendor_sku_or_stops():
    link = "https://www.amazon.com/s?k=lamp"
    v = shop(amazon.Amazon, [])
    assert v.check_product(Page([WANT]), link, WANT.lower()) == RIGHT
    got = v.check_product(Page([WANT]), link, "LAMP-1")
    assert got.wrong and "product link has no ASIN" in got.problem


def test_australia_is_not_checked():
    for cls in (amazon_au.AmazonAU, ebay_au.EbayAU):
        assert not cls.checks_product_id
        assert shop(cls, []).check_product(None, "https://www.amazon.com.au/dp/B0TEST0001") == RIGHT


# ---- the whole run ----------------------------------------------------------------------------------------------
class USVendor(FakeVendor):
    name, region = "amazon", "us"
    multi_item_cart = True
    checks_product_id = True
    SHOP, ID_NAME, ID_JS = "Amazon", "ASIN", "js"
    price_selectors = ["#price"]
    link_id = staticmethod(amazon.asin_of)


class IdPage(FakePage):
    shows = {}   # ordered ASIN in the address -> the ASIN the page shows

    def evaluate(self, script, *args):
        if script != USVendor.ID_JS:
            raise AttributeError("only the ID script is answered")
        return next((["buy box", got] for link, got in self.shows.items() if link in self.url), None)


class Session(FakeSession):
    def new_page(self):
        self.pages.append(IdPage(self.html))
        return self.pages[-1]


def run(tmp_path, monkeypatch, shows, extra=(), html=None, links=None):
    html = html or PRODUCT_HTML.replace("<body>", '<body><span id="price">$18.99</span>')
    links = links or {"S-1": WANT}
    orders = write_xlsx(tmp_path / "o.xlsx", H["reverb"], [reverb_row("R1", s) for s in links])
    maps = write_mapping(tmp_path / "m.xlsx", [(s, "amazon", f"https://www.amazon.com/dp/{a}", "") for s, a in links.items()])
    monkeypatch.setattr(USVendor, "submits", 0, raising=False)
    monkeypatch.setattr(IdPage, "shows", shows)
    monkeypatch.setattr(product_id, "LOOKS", 2)
    sess = Session(html)
    pipeline.main("us", ["--marketplace", "reverb", "--orders", str(orders), "--mapping", str(maps), "--account", "us-acct",
                         "--accounts-file", str(write_accounts(tmp_path / "acc.json")), "--output-dir", str(tmp_path / "out"), *extra],
                  session_factory=lambda a: sess, vendor_factory=lambda a: USVendor(a))
    out = tmp_path / "out"
    rows = [r for f in ("reverb-done.xlsx", "reverb-remaining.xlsx") if (out / f).exists() for r in sheet(out / f)]
    return {r["sku"]: r for r in rows}, sess, [c for p in sess.pages for c in p.clicks], USVendor.submits


def test_the_right_product_is_bought(tmp_path, monkeypatch):
    got, _, clicks, submits = run(tmp_path, monkeypatch, {WANT: WANT}, ["--place"])
    assert got["S-1"]["status"] == "purchased" and clicks == ["add"] and submits == 1


def test_another_product_is_not_put_in_the_cart(tmp_path, monkeypatch):
    got, _, clicks, submits = run(tmp_path, monkeypatch, {WANT: OTHER}, ["--place"])
    assert got["S-1"]["status"] == "failed" and clicks == [] and submits == 0
    assert got["S-1"]["error"] == f"Amazon opened ASIN {OTHER}, this order needs {WANT}; not bought"


def test_a_page_without_the_id_is_not_bought_from(tmp_path, monkeypatch):
    got, _, clicks, submits = run(tmp_path, monkeypatch, {}, ["--place"])
    assert got["S-1"]["status"] == "failed" and "cannot be sure" in got["S-1"]["error"] and clicks == [] and submits == 0


def test_an_out_of_stock_page_without_the_id_still_says_out_of_stock(tmp_path, monkeypatch):
    html = PRODUCT_HTML.replace("7 available", "Out of stock")
    got, _, clicks, _ = run(tmp_path, monkeypatch, {}, ["--place"], html=html)
    assert got["S-1"]["status"] == "out_of_stock" and clicks == []


def test_one_wrong_item_stops_the_whole_order(tmp_path, monkeypatch):
    second = "B0TEST0009"
    got, _, _, submits = run(tmp_path, monkeypatch, {WANT: WANT, second: OTHER}, ["--place"], links={"S-1": WANT, "S-2": second})
    assert submits == 0 and {r["status"] for r in got.values()} == {"failed"}
    assert "nothing of this order was bought" in got["S-1"]["error"] and OTHER in got["S-2"]["error"]


def test_the_price_of_another_product_is_not_reported(tmp_path, monkeypatch):
    for shows, sure in (({WANT: WANT}, True), ({WANT: OTHER}, False), ({}, False)):
        path = tmp_path / str(len(shows) + sure)
        path.mkdir()
        got, _, clicks, _ = run(path, monkeypatch, shows, ["--read-products"])
        row = got["S-1"]
        assert clicks == [] and (row["status"] == "product_read") is sure
        assert (row["vendor_price"] == 18.99) if sure else (not row["vendor_price"] and "price was not used" in row["error"])


def test_step_passes_the_link_and_the_vendor_sku():
    seen = []

    class V:
        checks_product_id, ID_NAME = True, "ASIN"

        def check_product(self, page, url, vendor_sku):
            seen.append((page, url, vendor_sku))
            return RIGHT
    assert pipeline._product_step(lambda *a: None, V(), "page", MapEntry("S", "amazon", AMZ, "X1")) == RIGHT
    assert seen == [("page", AMZ, "X1")]
