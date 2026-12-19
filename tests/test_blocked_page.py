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


def test_ebay_us_handles_the_blocked_page_like_ebay_au():
    from vendors.ebay import Ebay
    assert (Ebay.RELOADS, Ebay.RELOAD_PAUSE_MS) == (10, 500)
    page = Page(blocked_loads=4)
    page.url = "https://www.ebay.com/itm/370591359366"
    Ebay(Acct()).reload_if_blocked(page)
    assert page.reloads == 4 and page.waited.count(500) == 4


class AbortingPage(Page):
    """Reloads and goto refuse to load (net::ERR_ABORTED) for the first `aborts` tries, then load normally."""

    def __init__(self, blocked_loads, aborts):
        super().__init__(blocked_loads)
        self.aborts = aborts

    def reload(self, **k):
        self.reloads += 1
        if self.aborts > 0:
            raise RuntimeError("Page.reload: net::ERR_ABORTED at https://www.ebay.com.au/itm/1")
        self.n += 1

    def goto(self, url, **k):
        if self.aborts > 0:
            self.aborts -= 1
            raise RuntimeError(f"Page.goto: net::ERR_ABORTED at {url}")
        self.n += 1


def test_a_reload_that_does_not_load_counts_as_blocked_and_the_reloads_go_on():
    page = AbortingPage(blocked_loads=2, aborts=2)
    EbayAU(Acct()).reload_if_blocked(page, page.url)
    assert page.reloads == 4 and not EbayAU(Acct()).page_blocked(page)   # 2 refused, then 2 real reloads


def test_loads_refused_until_the_end_restart_chrome_instead_of_failing_the_line():
    from vendors.base import PageBlockedError
    page, v = AbortingPage(blocked_loads=99, aborts=99), EbayAU(Acct())
    v.block_restarts_left = 1
    with pytest.raises(PageBlockedError):
        v.reload_if_blocked(page, page.url)
    assert page.reloads == EbayAU.RELOADS


def test_other_load_errors_still_stop_the_line():
    class Broken(Page):
        def reload(self, **k):
            raise RuntimeError("Page.reload: Timeout 30000ms exceeded")

        def goto(self, url, **k):
            raise RuntimeError("Page.goto: Timeout 30000ms exceeded")

    with pytest.raises(VendorError, match="did not load"):
        EbayAU(Acct()).reload_if_blocked(Broken(blocked_loads=99), "https://www.ebay.com.au/itm/1")


class CaptchaPage(Page):
    """eBay's "Pardon our interruption" page with a captcha frame, until the person solves it after `solve_after`
    waits; the frame has no captcha words in the page text."""

    def __init__(self, solve_after):
        super().__init__(blocked_loads=99)
        self.solve_after = solve_after

    def _blocked(self):
        return len(self.waited) < self.solve_after

    def evaluate(self, js, *a):
        return self._blocked() if "iframe" in js else 0

    def locator(self, sel):
        class L:
            def count(self_inner):
                return 0
        return L()

    def bring_to_front(self):
        pass


def test_captcha_on_the_blocked_page_is_left_to_the_person_not_reloaded(monkeypatch):
    monkeypatch.setattr(attention, "wait_minutes", lambda: 2)
    page, v = CaptchaPage(solve_after=3), EbayAU(Acct())
    v.reload_if_blocked(page, page.url)
    assert page.reloads == 0                     # never reloaded away
    assert not v.page_blocked(page) and v.human_waited   # solved by the person; open_product opens the item again


def test_captcha_frame_counts_as_a_captcha():
    from vendors.ebay import Ebay
    assert Ebay.challenge(CaptchaPage(solve_after=1)) == "captcha"
    assert Ebay.challenge(Page(blocked_loads=0)) is None
