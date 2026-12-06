from core import attention
from vendors.ebay_au import EbayAU

URL = "https://www.ebay.com.au/itm/1"


class Acct:
    chrome_profile, email = "eBay AU", ""


class Loc:
    def __init__(self, n):
        self.n = n

    def count(self):
        return self.n


class Page:
    """An eBay product page whose header shows 'Sign in' until the person signs in (after `polls` waits)."""

    def __init__(self, signed_in_after):
        self.url, self.polls, self.signed_in_after, self.gotos, self.signed_in = URL, 0, signed_in_after, [], False

    def goto(self, url, **k):
        self.gotos.append(url)
        self.url = url

    def bring_to_front(self):
        pass

    def title(self):
        return "Item"

    def inner_text(self, sel="body"):
        return "Item page"

    def locator(self, sel):
        if "signin" in sel and not self.signed_in:
            return Loc(1)
        return Loc(0)

    def wait_for_load_state(self, *a, **k):
        pass

    def wait_for_timeout(self, ms):
        if ms == attention.POLL_SECONDS * 1000:
            self.polls += 1
            if self.polls >= self.signed_in_after:
                self.signed_in = True
                self.url = "https://www.ebay.com.au/"  # the person ended up on the home page


def quiet(monkeypatch):
    monkeypatch.setattr(attention, "notify", lambda t: None)
    monkeypatch.setattr(attention, "_beep", lambda: None)


def test_sign_in_link_in_header_means_signed_out():
    page = Page(signed_in_after=99)
    assert EbayAU(Acct()).blocked(page) == "sign-in"
    page.signed_in = True
    assert EbayAU(Acct()).blocked(page) is None


def test_waits_for_person_then_reopens_the_product(monkeypatch):
    quiet(monkeypatch)
    monkeypatch.setattr(attention, "wait_minutes", lambda: 2)
    page = Page(signed_in_after=3)
    EbayAU(Acct()).open_product(page, URL)
    assert page.signed_in and page.polls == 3
    assert page.gotos == [URL, URL] and page.url == URL  # opened, waited, opened again


def test_nobody_signs_in_fails_the_line(monkeypatch):
    import pytest
    from vendors.base import ChallengeError
    quiet(monkeypatch)
    monkeypatch.setattr(attention, "wait_minutes", lambda: 0)
    with pytest.raises(ChallengeError, match="login wall"):
        EbayAU(Acct()).open_product(Page(signed_in_after=99), URL)


class BlockedPage(Page):
    """eBay's blocked page: its header has a "Sign in" link, but it is not the account being signed out."""

    def __init__(self):
        super().__init__(signed_in_after=999)

    def title(self):
        return "Pardon Our Interruption"

    def inner_text(self, sel="body"):
        return "Pardon Our Interruption... As you were browsing something about your browser made us think you were a bot."


def test_blocked_page_is_not_reported_as_a_sign_in(monkeypatch):
    quiet(monkeypatch)
    v = EbayAU(Acct())
    page = BlockedPage()
    assert v.blocked(page) == "blocked"
    told = []
    monkeypatch.setattr("vendors.base.wait_for_human", lambda p, problem, still, minutes=None: told.append(problem) or False)
    import pytest
    from vendors.base import ChallengeError
    with pytest.raises(ChallengeError, match="blocked the page .*not a sign-in problem"):
        v.guard(page)
    assert "blocked the page" in told[0] and "Sign-in needed" not in told[0]
