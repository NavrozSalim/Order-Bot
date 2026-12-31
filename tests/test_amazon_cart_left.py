"""Amazon counts an item in the cart, but the bot knows no Delete button on the page ("Amazon's cart still holds 1 item(s)
after emptying it"). US: the page's own controls are looked at. What _CART_JS reads is made up here."""
from types import SimpleNamespace

import pytest

from core.browser import Account
from vendors import amazon
from vendors.amazon_au import AmazonAU
from vendors.base import Vendor, VendorError

LINE = SimpleNamespace(buy_qty=1, ship_name="Ann Lee")
ROW = "B0DEMO0001 Demo Tuner"
EMPTY = {"remove": "", "empty": True, "items": [], "drawn": "#sc-active-cart"}
STUCK = {"remove": "", "empty": False, "items": [ROW], "drawn": "#sc-active-cart | button class=x"}


class Cart:
    """``looks``: what each look at the page reads. ``count``: Amazon's number at the top; a click takes one away."""

    def __init__(self, monkeypatch, count, looks, clicks_work=True):
        self.count, self.looks, self.clicks, self.opened, self.now = count, list(looks), 0, 0, 0.0
        self.url = "https://www.amazon.com/gp/cart/view.html"
        self.text = "Subtotal (1 item): $5.99"
        self.works = clicks_work
        monkeypatch.setattr(Vendor, "clear_cart", lambda v, page: None)      # finds no Delete button it knows
        monkeypatch.setattr(amazon, "_cart_count", lambda page: page.count)
        monkeypatch.setattr(amazon, "goto", lambda page, url: setattr(page, "opened", page.opened + 1))
        monkeypatch.setattr(amazon, "settle", lambda page, ms=0: None)
        monkeypatch.setattr(amazon, "click_loc", lambda page, loc: page.click())
        monkeypatch.setattr(amazon, "body_text", lambda page: page.text)
        monkeypatch.setattr(amazon, "page_buttons", lambda page: "buttons on the page: none")
        monkeypatch.setattr(amazon.time, "time", lambda: self.now)

    def click(self):
        self.clicks += 1
        self.count -= int(self.works)

    def evaluate(self, js):
        assert js is amazon._CART_JS
        got = self.looks.pop(0) if len(self.looks) > 1 else self.looks[0]
        if isinstance(got, Exception):
            raise got
        return got

    def wait_for_timeout(self, ms):
        self.now += ms / 1000

    def locator(self, sel):
        assert sel == "[data-sellerpilot-remove]"
        return SimpleNamespace(first="the marked control")


def bot(cls=amazon.Amazon):
    v = cls(Account("a", cls.name, cls.region, "Default"))
    v.challenge = v.guard = lambda page: None
    return v


def test_a_cart_that_is_drawn_late_or_another_way_is_emptied(monkeypatch):
    button = {**STUCK, "remove": "trash"}
    page = Cart(monkeypatch, 2, [RuntimeError("still loading"), STUCK, button])
    v = bot()
    v.clear_cart(page)
    assert page.count == 0 and page.clicks == 2 and page.opened == 2 and v._elsewhere == 0


def test_an_item_that_stays_stops_the_order_and_is_named(monkeypatch):
    page = Cart(monkeypatch, 1, [STUCK])
    with pytest.raises(VendorError, match=r"still holds 1 item\(s\).*nothing added or bought.*by hand\); in the cart: " + ROW):
        bot().clear_cart(page)
    assert page.clicks == 0 and page.now >= amazon.CART_WAIT_S


def test_a_button_that_does_nothing_ends(monkeypatch):
    page = Cart(monkeypatch, 1, [{**STUCK, "remove": "Delete"}], clicks_work=False)
    with pytest.raises(VendorError, match="still holds 1 item"):
        bot().clear_cart(page)
    assert page.clicks == amazon.CART_ITEMS_REMOVED


def test_items_in_another_cart_of_the_account_do_not_stop_the_order(monkeypatch):
    """Amazon Fresh has a cart of its own, counted at the top too. Amazon's cart must then say how many items it holds."""
    page = Cart(monkeypatch, 1, [EMPTY])
    v = bot()
    v.clear_cart(page)
    assert v._elsewhere == 1 and page.clicks == 0
    clicked = []
    monkeypatch.setattr(amazon, "in_checkout", lambda page: False)
    monkeypatch.setattr(amazon, "click_required", lambda page, sel, what: clicked.append(what))
    v.cart_to_checkout(page, LINE)
    assert clicked == ["Proceed to checkout"]
    for text, why in (("Your cart", "does not say how many items it holds"), ("Subtotal (2 items): $9", "shows 2 item")):
        page.text = text
        with pytest.raises(VendorError, match=why):
            v.cart_to_checkout(page, LINE)
    assert len(clicked) == 1
    page.count = 0      # the next order: nothing is counted any more
    v.clear_cart(page)
    assert v._elsewhere == 0


def test_the_au_bot_stops_as_before(monkeypatch):
    page = Cart(monkeypatch, 1, [EMPTY])
    page.evaluate = None    # the page is not looked at
    with pytest.raises(VendorError, match=r"still holds 1 item\(s\).*by hand\)$"):
        bot(AmazonAU).clear_cart(page)
