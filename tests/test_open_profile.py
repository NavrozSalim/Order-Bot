"""open_profile.py: the bot's own Chrome, the sign-in kept while the window is open, and what it says about it."""
import pytest

import open_profile as op


class Loc:
    def __init__(self, n):
        self.n = n

    def count(self):
        return self.n


class Page:
    def __init__(self, text="", url="https://www.ebay.com.au/", links=()):
        self.text, self.url, self.links, self.gotos, self.waits = text, url, list(links), [], 0

    def inner_text(self, sel="body"):
        return self.text

    def locator(self, sel):
        return Loc(sum(1 for l in self.links if l in sel))

    def goto(self, url, **k):
        self.gotos.append(url)
        self.url = url

    def wait_for_timeout(self, ms):
        self.waits += 1


def test_ebay_signed_in_signed_out_blocked():
    assert op.sign_in_state(Page("G'day Afraz! ebayplus eBay Deals My eBay"), "ebay") == ("signed in", "Afraz")
    assert op.sign_in_state(Page("Hi Afraz! Daily Deals"), "ebay") == ("signed in", "Afraz")
    assert op.sign_in_state(Page("Hi! Sign in or register Daily Deals"), "ebay") == ("signed out", "")
    assert op.sign_in_state(Page("Daily Deals", links=["signin.ebay"]), "ebay") == ("signed out", "")
    assert op.sign_in_state(Page("Pardon Our Interruption ... Sign in"), "ebay") == ("blocked", "")
    assert op.sign_in_state(Page("Sign in", url="https://signin.ebay.com.au/signin/"), "ebay") == ("signed out", "")


def test_amazon_and_costway():
    assert op.sign_in_state(Page("Hello, Afraz\nAccount & Lists", "https://www.amazon.com.au/"), "amazon") == \
        ("signed in", "Afraz")
    assert op.sign_in_state(Page("Hello, sign in\nAccount & Lists", "https://www.amazon.com.au/"), "amazon") == \
        ("signed out", "")
    assert op.sign_in_state(Page("My Account", "https://au.costway.com/", ["logout"]), "costway") == ("signed in", "")
    assert op.sign_in_state(Page("Sign In", "https://au.costway.com/", ["login"]), "costway") == ("signed out", "")
    assert op.sign_in_state(Page("Welcome", "https://www.costco.com.au/"), "costco") == ("unknown", "")


class Context:
    """Chrome with one tab that the person closes after `open_for` waits; signs in after `signs_in_after`."""

    def __init__(self, page, open_for, signs_in_after=None):
        self.page, self.open_for, self.signs_in_after = page, open_for, signs_in_after

    @property
    def pages(self):
        if self.page.waits >= self.open_for:
            return []
        if self.signs_in_after is not None and self.page.waits >= self.signs_in_after:
            self.page.text = "G'day Afraz! My eBay"
        return [self.page]


class Session:
    made = []

    def __init__(self, account):
        self.account, self.saves = account, 0
        self.page = Page("Hi! Sign in or register", "about:blank")
        self.context = Context(self.page, open_for=4, signs_in_after=2)
        Session.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def new_page(self):
        return self.page

    def save_cookies(self):
        self.saves += 1
        return 40 + self.saves


def test_keeps_the_sign_in_until_the_window_is_closed_and_says_when_signed_in():
    said = []
    Session.made = []
    saved = op.main(["Profile 2", "ebay"], session_cls=Session, say=said.append)
    s = Session.made[0]
    assert s.account.profile_dir().name == "Profile 2" and s.account.debug_port == 0
    assert s.page.gotos == ["https://www.ebay.com.au/"]
    assert s.saves == 3 and saved == 43  # saved every few seconds while the window was open
    states = [m for m in said if m.startswith("  now:")]
    assert states == ["  now: NOT signed in to ebay: sign in now in the Chrome window (tick 'Stay signed in').",
                      "  now: signed in to ebay as Afraz. You can close the window."]
    assert said[-1].startswith("Chrome closed. Sign-in saved for the bot (43 cookies)")


def test_web_address_and_unknown_shop():
    Session.made = []
    op.main(["Profile 2", "https://www.ebay.com.au/itm/115806720072"], session_cls=Session, say=lambda m: None)
    assert Session.made[0].page.gotos == ["https://www.ebay.com.au/itm/115806720072"]
    with pytest.raises(SystemExit, match="Unknown shop"):
        op.main(["Profile 2", "ebey"], session_cls=Session, say=lambda m: None)
    with pytest.raises(SystemExit):
        op.main([], session_cls=Session, say=lambda m: None)
