"""Amazon US sends the bot to a check page (/checkpoint/continue) on the way to checkout: the bot waits for the person
at the laptop, then opens the cart again. It never answers the check itself and never reloads it."""
from types import SimpleNamespace

import pytest

from core import attention
from core.browser import Account
from vendors import amazon
from vendors.base import ChallengeError, Vendor, VendorError

CART = "https://www.amazon.com/gp/cart/view.html"
CHECK = "https://www.amazon.com/checkpoint/continue"
CHECKOUT = "https://www.amazon.com/checkout/p/p-1/address"
PROCEED = amazon.PROCEED_TO_CHECKOUT[0]
LINE = SimpleNamespace(buy_qty=1, ship_name="Ann Lee")
TEXT = {CART: "Shopping Cart Subtotal (1 item): $14.99 Proceed to checkout", CHECK: "Deliver to Chester 29706 Gift Cards Prime",
        CHECKOUT: "Add a new delivery address", "https://www.amazon.com/": "Deals for you"}


class Loc:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel

    @property
    def first(self):
        return self

    def count(self):
        return int(self.page.url == CART and self.sel == PROCEED)

    def wait_for(self, **k):
        assert self.count()

    def click(self, **k):
        self.page.clicks += 1
        self.page.arrive(self.page.after_click)

    def hover(self, **k):
        pass

    scroll_into_view_if_needed = hover


class Site:
    """``carts``: where each opening of the cart ends up. ``answered_after``: waits until the person is done (None:
    nobody comes); Amazon then shows ``then``."""

    def __init__(self, carts, after_click=CHECKOUT, answered_after=3, then="https://www.amazon.com/", late=False):
        self.carts, self.after_click, self.answered_after, self.then = list(carts), after_click, answered_after, then
        self.late = late   # the check page comes a moment after the cart has opened
        self.url, self.clicks, self.opened, self.reloads, self.waited, self.pending = "about:blank", 0, 0, 0, 0, None

    def arrive(self, url):
        self.url, self.waited = url, 0

    def goto(self, url, **k):
        assert url == CART
        self.opened += 1
        to = self.carts.pop(0) if self.carts else CART
        self.arrive(CART if self.late and to == CHECK else to)
        self.pending = to if self.late and to == CHECK else None

    def reload(self, **k):
        self.reloads += 1

    def wait_for_timeout(self, ms):
        if ms == attention.POLL_SECONDS * 1000 and self.url == CHECK:
            self.waited += 1
            if self.answered_after is not None and self.waited >= self.answered_after:
                self.arrive(self.then)

    def inner_text(self, sel="body"):
        text = TEXT[self.url]
        if self.pending:   # the first look still sees the cart, then the page is gone
            self.url, self.pending = self.pending, None
        return text

    def locator(self, sel):
        return Loc(self, sel)

    def evaluate(self, *a):
        return 0

    def wait_for_load_state(self, *a, **k):
        pass

    def bring_to_front(self):
        pass


@pytest.fixture
def said(monkeypatch):
    msgs = []
    monkeypatch.setattr(attention, "wait_minutes", lambda: 2)
    attention.set_notifier(msgs.append)
    yield msgs
    attention.set_notifier(None)


def go(site):
    v = amazon.Amazon(Account("a", "amazon", "us", "Default"))
    v.cart_to_checkout(site, LINE)


def test_check_page_instead_of_the_cart(said):
    """Order 27103868: the bot looked for Proceed to checkout on the check page and gave up after 8 seconds."""
    for late in (False, True):
        said.clear()
        site = Site([CHECK], late=late)
        go(site)
        assert site.url == CHECKOUT and site.clicks == 1
        assert site.opened == 2             # after the check the cart is opened again
        assert "Check page" in said[0] and "AMAZON" in said[0] and said[-1] == ""
        assert site.reloads == 0


def test_check_page_after_proceed_to_checkout(said):
    site = Site([], after_click=CHECK, then=CHECKOUT)
    go(site)                                 # Amazon goes on to the checkout by itself: the cart is left alone
    assert site.url == CHECKOUT and site.clicks == 1 and site.opened == 1


def test_no_check_page_changes_nothing(said):
    site = Site([])
    go(site)
    assert site.url == CHECKOUT and site.opened == 1 and site.clicks == 1 and said == []


def test_nobody_at_the_laptop_stops_the_order(said):
    site = Site([CHECK], answered_after=None)
    with pytest.raises(ChallengeError, match="nobody solved it on the laptop in time"):
        go(site)
    assert site.waited >= 2 * 60 // attention.POLL_SECONDS and site.clicks == 0 and site.reloads == 0


def test_check_page_again_and_again_ends(said):
    site = Site([CHECK] * 99)
    with pytest.raises(VendorError, match="check page 4 times on the way to checkout; not ordered"):
        go(site)
    assert site.opened == 4 and site.clicks == 0


def test_a_cart_without_the_button_still_fails_as_before(said, monkeypatch):
    monkeypatch.setattr(amazon, "PROCEED_TO_CHECKOUT", ["#not-there"])
    with pytest.raises(VendorError, match="could not find: Proceed to checkout"):
        go(Site([]))
    assert said == []


def test_which_addresses_are_check_pages():
    page = lambda url: SimpleNamespace(url=url, inner_text=lambda sel: "Amazon", evaluate=lambda *a: False)
    for url in (CHECK, "https://amazon.com/checkpoint/x?y=1", "https://www.amazon.com/errors/validateCaptcha?amzn=1"):
        assert Vendor.challenge(page(url)) == "check", url
    for url in (CART, CHECKOUT, "https://www.amazon.com/dp/B0CB51R1YZ?ref=checkpoint/", "https://www.amazon.com.au/checkpoint/continue",
                "https://www.ebay.com/checkpoint/", ""):
        assert Vendor.challenge(page(url)) is None, url


def test_a_check_page_is_not_an_empty_cart(monkeypatch):
    done = []
    monkeypatch.setattr(Vendor, "clear_cart", lambda self, page: done.append("clear"))
    monkeypatch.setattr(amazon, "_cart_count", lambda page: 0)
    v = amazon.Amazon(Account("a", "amazon", "us", "Default"))
    v.guard = lambda page: done.append("person")
    v.clear_cart(SimpleNamespace(url=CHECK, inner_text=lambda sel: "", evaluate=lambda *a: False))
    assert done == ["clear", "person", "clear"]
