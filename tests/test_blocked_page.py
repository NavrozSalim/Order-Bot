import pytest

from core import attention
from vendors.base import VendorError
from vendors.ebay_au import EbayAU


class Acct:
    chrome_profile, email = "eBay AU", ""


class Page:
    """Shows the blocked page for the first `blocked_loads` loads, then the product."""

    def __init__(self, blocked_loads):
        self.n, self.blocked_loads, self.url, self.reloads, self.waited = 0, blocked_loads, "https://www.ebay.com.au/itm/1", 0, []

    def _blocked(self):
        return self.n < self.blocked_loads

    def goto(self, url, **k):
        self.n += 1

    def reload(self, **k):
        self.n += 1
        self.reloads += 1

    def title(self):
        return "Pardon Our Interruption" if self._blocked() else "Item"

    def inner_text(self, sel="body"):
        return "Pardon Our Interruption ... access denied" if self._blocked() else "11 available"

    def wait_for_load_state(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        self.waited.append(ms)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(attention, "notify", lambda t: None)
    monkeypatch.setattr(attention, "_beep", lambda: None)


class SlowReloads(EbayAU):
    """The way other shops are reloaded: 3 times, a longer pause each time."""
    RELOADS, RELOAD_PAUSE_MS = 3, 0


def test_ebay_reloads_quickly_up_to_ten_times_and_stops_when_the_page_shows():
    assert (EbayAU.RELOADS, EbayAU.RELOAD_PAUSE_MS) == (10, 500)
    page = Page(blocked_loads=5)
    EbayAU(Acct()).reload_if_blocked(page)
    assert page.reloads == 5 and not EbayAU(Acct()).page_blocked(page)
    assert page.waited.count(500) == 5 and max(page.waited) == 500   # half a second before each reload, no long waits


def test_blocked_page_is_reloaded_until_it_opens():
    page, v = Page(blocked_loads=3), SlowReloads(Acct())
    page.goto(page.url)  # first load blocked; reload 1 blocked; reload 2 opens
    v.reload_if_blocked(page)
    assert page.reloads == 2 and not v.page_blocked(page)
    pauses = [w for w in page.waited if w >= 6000]  # the pause before each reload (the rest is page settling)
    assert len(pauses) == 2 and 6000 <= pauses[0] <= 10000 and 12000 <= pauses[1] <= 20000  # longer each time


def test_open_page_is_not_reloaded():
    page = Page(blocked_loads=0)
    EbayAU(Acct()).reload_if_blocked(page)
    assert page.reloads == 0


def test_still_blocked_after_reloads_fails_the_line_without_waiting_when_wait_is_zero(monkeypatch):
    monkeypatch.setattr(attention, "wait_minutes", lambda: 0)
    page = Page(blocked_loads=99)
    with pytest.raises(VendorError, match="blocked the page"):
        EbayAU(Acct()).reload_if_blocked(page)
    assert page.reloads == EbayAU.RELOADS


def test_still_blocked_with_restarts_left_asks_for_a_new_chrome():
    from vendors.base import PageBlockedError
    v = EbayAU(Acct())
    v.block_restarts_left = 2
    with pytest.raises(PageBlockedError):
        v.reload_if_blocked(Page(blocked_loads=99))


def test_window_closed_while_blocked_asks_for_a_new_chrome():
    from vendors.base import PageBlockedError

    class Closed(Page):
        def reload(self, **k):
            raise RuntimeError("Target page, context or browser has been closed")

        def goto(self, url, **k):
            raise RuntimeError("Page.goto: Target page, context or browser has been closed")

    with pytest.raises(PageBlockedError, match="window closed"):
        EbayAU(Acct()).reload_if_blocked(Closed(blocked_loads=99), "https://www.ebay.com.au/itm/1")
