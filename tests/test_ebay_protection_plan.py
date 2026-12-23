"""eBay US puts a protection plan window between Buy It Now and checkout: "No, thanks", then Proceed, never a plan."""
from core.browser import Account
from vendors import ebay_au, ebay_us
from vendors.ebay_us import EbayUS

ITEM, PAY = "https://www.ebay.com/itm/372151965363", "https://pay.ebay.com/rxo?action=create"


class Loc:
    def __init__(self, page, sel):
        self.page, self.sel = page, sel

    @property
    def first(self):
        return self

    def count(self):
        if self.sel == "[data-orderbot-click]":
            return int(bool(self.page.mark))
        return int(self.sel == EbayUS.add_selectors[0] and "/itm/" in self.page.url)

    def wait_for(self, **k):
        assert self.count()

    def click(self, **k):
        self.page.click(self.page.mark if self.sel == "[data-orderbot-click]" else "Buy It Now")

    def hover(self, **k):
        pass

    scroll_into_view_if_needed = hover


class Page:
    """The offer opens ``after`` seconds after Buy It Now; ``chosen``: what eBay has ticked; ``stuck``: Proceed does nothing."""

    def __init__(self, clock, after=2, chosen="No, thanks", stuck=False):
        self.clock, self.after, self.chosen, self.stuck = clock, after, chosen, stuck
        self.url, self.clicks, self.mark, self.opens_at, self.pay_at = ITEM, [], None, clock[0] + after, None

    def click(self, what):
        self.clicks.append(what)
        if what == "No, thanks":
            self.chosen = what
        elif what == "Proceed" and not self.stuck:
            self.bought_plan = self.chosen != "No, thanks"
            self.opens_at, self.pay_at = None, self.clock[0] + 10   # checkout takes its time

    def evaluate(self, js, *a):
        if js == ebay_us._MARK_IN_SEND_TO_JS:
            return self.url == PAY   # the open checkout has its Change button
        if js != ebay_us._MARK_OFFER_JS:
            return 0
        shown = self.opens_at is not None and self.clock[0] >= self.opens_at
        self.mark = ("Proceed" if self.chosen == "No, thanks" else "No, thanks") if shown else None
        return self.mark

    def wait_for_timeout(self, ms):
        self.clock[0] += ms / 1000
        if self.pay_at is not None and self.clock[0] >= self.pay_at:
            self.url = PAY

    def inner_text(self, sel="body"):
        return "Confirm and pay" if self.url == PAY else "Buy It Now"

    def locator(self, sel):
        return Loc(self, sel)

    def wait_for_load_state(self, *a, **k):
        pass


def wait(monkeypatch, cls=EbayUS, **kw):
    clock = [1000.0]
    monkeypatch.setattr(ebay_au.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ebay_au, "wait_visible", lambda page, sels, ms: page if page.url == PAY else None)
    page = Page(clock, **kw)
    v = cls(Account("e", "ebay", "us", "eBay US"))
    v.guard = lambda page: None
    return v.wait_for_checkout(page), page


def test_no_thanks_is_already_chosen_so_only_proceed_is_clicked(monkeypatch):
    ok, page = wait(monkeypatch)
    assert ok and page.clicks == ["Proceed"] and page.bought_plan is False


def test_a_chosen_plan_is_changed_to_no_thanks_first(monkeypatch):
    ok, page = wait(monkeypatch, chosen="3-year protection plan")
    assert ok and page.clicks == ["No, thanks", "Proceed"] and page.bought_plan is False


def test_slow_checkout_after_the_offer_does_not_click_buy_it_now_again(monkeypatch):
    ok, page = wait(monkeypatch, after=8)   # offer after 8 s, checkout 10 s later (18 s in all): the wait starts again
    assert ok and page.clicks == ["Proceed"]


def test_an_offer_that_will_not_close_ends(monkeypatch):
    ok, page = wait(monkeypatch, stuck=True)
    assert not ok and page.clicks.count("Proceed") == ebay_us.OFFER_CLICKS


def test_ebay_au_does_not_answer_offers(monkeypatch):
    ok, page = wait(monkeypatch, cls=ebay_au.EbayAU, stuck=True)
    assert not ok and "Proceed" not in page.clicks


# ---------------------------------------------------------------- eBay may draw the window in a frame of its own

class Frame:
    """A frame of the item page. ``shown``: False = loaded but not visible."""

    def __init__(self, page, shown=True, broken=False):
        self.page, self.shown, self.broken, self.url = page, shown, broken, "https://www.ebay.com/vas/offer?x=1"

    def frame_element(self):
        return self

    def is_visible(self):
        return self.shown

    def evaluate(self, js, *a):
        if self.broken:
            raise RuntimeError("Frame was detached")
        if js == ebay_us._OFFER_CLUE_JS:
            return "Proceed [button.btn < div.foot]"
        return Page.evaluate(self.page, js)

    def locator(self, sel):
        return Loc(self.page, sel)


def framed(monkeypatch, *frames, **kw):
    """The page itself shows no window (evaluate gives nothing there); the frames do."""
    monkeypatch.setattr(Page, "frames", property(lambda self: [Main(self), *(Frame(self, **f) for f in frames)]), raising=False)
    return wait(monkeypatch, **kw)


class Main(Frame):
    def evaluate(self, js, *a):
        return ""


def test_offer_in_a_frame_is_answered(monkeypatch):
    ok, page = framed(monkeypatch, {"broken": True}, {}, chosen="2-year protection plan")
    assert ok and page.clicks == ["No, thanks", "Proceed"] and page.bought_plan is False


def test_a_hidden_frame_is_left_alone(monkeypatch):
    ok, page = framed(monkeypatch, {"shown": False})
    assert not ok and "Proceed" not in page.clicks


def test_the_error_says_where_proceed_is(monkeypatch):
    _, page = framed(monkeypatch, {}, stuck=True)
    clue = EbayUS(Account("e", "ebay", "us", "eBay US")).checkout_clue(page)
    assert clue == "; offer window: Proceed [button.btn < div.foot] on https://www.ebay.com/vas/offer"
