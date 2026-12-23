"""eBay US checkout shows its headings before its buttons: the bot waits for Change under Ship to (live 2026-12-23)."""
import pytest

from core.browser import Account
from vendors import base, ebay_au, ebay_us
from vendors.ebay_us import EbayUS

NEVER = 10 ** 6


class Page:
    """Checkout whose parts show up after so many seconds. ``dead_clicks``: that many clicks on Change do nothing."""
    url = "https://pay.ebay.com/rxo?action=create"

    def __init__(self, change=0, other_change=NEVER, list_after=1, dead_clicks=0):
        self.now, self.change, self.other, self.list_after, self.dead = 0.0, change, other_change, list_after, dead_clicks
        self.list_at, self.clicks, self.mark = NEVER, [], None

    def evaluate(self, js, arg=None):
        if js != ebay_us._MARK_IN_SEND_TO_JS:
            return []
        text, strict = arg
        if text == "Change":
            in_ship_to = self.now >= self.change and self.now < self.list_at
            self.mark = "Change" if in_ship_to else "other Change" if self.now >= self.other and not strict else None
        else:
            self.mark = text if self.now >= self.list_at else None
        return self.mark is not None

    def wait_for_timeout(self, ms):
        self.now += ms / 1000


@pytest.fixture
def bot(monkeypatch):
    def click(page, loc):
        page.clicks.append(page.mark)
        if page.mark == "Change":
            page.dead -= 1
            if page.dead < 0:
                page.list_at = page.now + page.list_after
    monkeypatch.setattr(ebay_au, "click_loc", click)
    monkeypatch.setattr(ebay_au.EbayAU, "wait_for_checkout", lambda self, page: True)   # the headings are there
    monkeypatch.setattr(ebay_us, "body_text", lambda page: "Checkout\n Ship to  Order total")
    monkeypatch.setattr(Page, "locator", lambda self, sel: type("L", (), {"first": sel})(), raising=False)
    v = EbayUS(Account("e", "ebay", "us", "eBay US"))
    v.guards = 0

    def guard(page):
        v.guards += 1
    v.guard = guard
    return v


def test_a_loaded_checkout_is_not_waited_for(bot):
    page = Page()
    assert bot.wait_for_checkout(page) and page.now == 0 and page.clicks == []


def test_change_that_shows_later_is_waited_for_and_captchas_are_looked_for(bot):
    page = Page(change=12)
    assert bot.wait_for_checkout(page) and page.now == 12 and bot.guards == 12 and page.clicks == []


def test_another_sections_change_that_loads_first_is_not_taken(bot):
    page = Page(change=3, other_change=0)
    assert bot.wait_for_checkout(page) and page.mark == "Change"


def test_a_change_the_bot_cannot_place_counts_after_a_few_seconds(bot):
    page = Page(change=NEVER, other_change=0)
    assert bot.wait_for_checkout(page) and page.now == ebay_us.CHANGE_ANYWHERE_S


def test_checkout_that_never_loads_says_what_it_shows_and_buys_nothing(bot):
    page = Page(change=NEVER)
    with pytest.raises(base.VendorError, match="no 'Change' under Ship to within 40 s; not ordered; page shows: Checkout Ship to Order total;"):
        bot.wait_for_checkout(page)
    assert page.clicks == []


def test_checkout_that_did_not_open_is_not_waited_for_again(bot, monkeypatch):
    monkeypatch.setattr(ebay_au.EbayAU, "wait_for_checkout", lambda self, page: False)
    page = Page(change=NEVER)
    assert bot.wait_for_checkout(page) is False and page.now == 0


def test_a_slow_address_list_is_waited_for_without_a_second_click(bot):
    page = Page(list_after=6)
    assert bot._click_in_send_to(page, "Change") and bot._click_in_send_to(page, "Add a new address")
    assert page.clicks == ["Change", "Add a new address"]


def test_change_that_did_nothing_is_clicked_once_more(bot):
    page = Page(dead_clicks=1)
    assert bot._click_in_send_to(page, "Change") and bot._click_in_send_to(page, "Add a new address")
    assert page.clicks == ["Change", "Change", "Add a new address"]


def test_an_address_list_that_never_opens_ends(bot):
    page = Page(dead_clicks=99)
    bot._click_in_send_to(page, "Change")
    assert bot._click_in_send_to(page, "Add a new address") is False and page.clicks == ["Change", "Change"]


def test_ebay_au_looks_once_as_before(bot):
    page = Page(change=5)
    assert ebay_au.EbayAU(Account("e", "ebay_au", "au", "eBay AU"))._click_in_send_to(page, "Change") is False
    assert page.now == 0
