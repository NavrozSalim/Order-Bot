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
        self.works, self.own = clicks_work, [{"counts": []}]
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
        if js is not amazon._CART_JS:
            assert js is amazon._OWN_CART_JS
        looks = self.looks if js is amazon._CART_JS else self.own
        got = looks.pop(0) if len(looks) > 1 else looks[0]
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


@pytest.mark.parametrize("seen", [
    {**EMPTY, "others": ["Amazon Fresh"]},
    {**EMPTY, "empty": False, "bare": True, "others": ["Amazon Fresh"]}])   # nothing in it, but not said in words
def test_an_item_in_the_fresh_cart_does_not_stop_the_order(monkeypatch, caplog, seen):
    """AMH, 2026-12-31: Amazon's normal cart was empty and one item was in the account's Amazon Fresh cart."""
    caplog.set_level("INFO")
    page = Cart(monkeypatch, 1, [seen])
    v = bot()
    v.clear_cart(page)
    assert v._elsewhere == 1 and page.clicks == 0 and page.count == 1
    assert "in the Amazon Fresh cart of this account, which is left alone" in caplog.text
    clicked = []
    monkeypatch.setattr(amazon, "in_checkout", lambda page: False)
    monkeypatch.setattr(amazon, "click_required", lambda page, sel, what: clicked.append(sel))
    page.count, page.own = 2, [RuntimeError("still loading"), {"counts": []}, {"counts": [1]}]
    v.cart_to_checkout(page, LINE)
    assert clicked == [amazon.OWN_CHECKOUT]      # never a button of the Fresh cart
    page.count, page.own = 0, [{"counts": []}]   # the next order: nothing is counted any more, checkout as always
    v.clear_cart(page)
    v.cart_to_checkout(page, LINE)
    assert v._elsewhere == 0 and clicked[1:] == [amazon.PROCEED_TO_CHECKOUT]


@pytest.mark.parametrize("counts,top,why", [
    ([2], 3, "normal cart shows 2 item"),        # something else is in the normal cart too
    ([1, 2], 2, "normal cart shows 1 and 2 item"),
    ([], 2, "shows no number of item"),          # the order's product went into the Fresh cart
    ([1], 1, "top of the page counts 1"),
    ([1], 3, "top of the page counts 3")])
def test_with_a_fresh_cart_the_normal_cart_must_hold_exactly_the_order(monkeypatch, counts, top, why):
    page = Cart(monkeypatch, top, [EMPTY])
    page.own = [{"counts": counts, "text": "Demo"}]
    v = bot()
    v._elsewhere = 1
    monkeypatch.setattr(amazon, "in_checkout", lambda page: False)
    monkeypatch.setattr(amazon, "click_required", lambda *a: pytest.fail("clicked"))
    with pytest.raises(VendorError, match=why + ".*not ordered"):
        v.cart_to_checkout(page, LINE)
    assert page.now >= amazon.CART_WAIT_S        # a cart that is drawn late is waited for


def test_a_check_over_the_cart_is_answered_before_the_cart_is_counted(monkeypatch):
    page = Cart(monkeypatch, 2, [EMPTY])
    page.own = [{"counts": []}, {"counts": [1]}]
    v = bot()
    v._elsewhere, v.human_waited, clicked, asked = 1, False, [], []
    monkeypatch.setattr(amazon, "in_checkout", lambda page: False)
    monkeypatch.setattr(amazon, "click_required", lambda page, sel, what: clicked.append(sel))
    v.challenge = lambda page: "captcha" if not v.answered else None
    v.answered = False

    def guard(page):    # nothing is seen when the cart opens; the check comes while the cart is counted
        if page.opened == 1 and len(page.own) == 1 and not v.answered:
            asked.append(len(clicked))
            v.answered = v.human_waited = True
    v.guard = guard
    v.cart_to_checkout(page, LINE)
    assert asked == [0] and page.opened == 2 and clicked == [amazon.OWN_CHECKOUT]


def test_a_stuck_item_next_to_a_fresh_cart_names_both(monkeypatch):
    page = Cart(monkeypatch, 2, [{**STUCK, "others": ["Amazon Fresh"]}])
    with pytest.raises(VendorError, match=f"in the cart: {ROW}; this account also has an Amazon Fresh cart: empty that one too"):
        bot().clear_cart(page)


def test_the_au_bot_stops_as_before(monkeypatch):
    page = Cart(monkeypatch, 1, [EMPTY])
    page.evaluate = None    # the page is not looked at
    with pytest.raises(VendorError, match=r"still holds 1 item\(s\).*by hand\)$"):
        bot(AmazonAU).clear_cart(page)
