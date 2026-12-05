from vendors import base
from vendors.base import Vendor


class Acct:
    chrome_profile, email = "P", ""


class V(Vendor):
    name = "shop"

    def __init__(self, works):
        self.account, self.works, self.state = Acct(), works, "sign-in"

    def dismiss_popups(self, page):
        pass

    def blocked(self, page):
        return self.state

    def auto_sign_in(self, page):
        if self.works:
            self.state = None
        return self.works


def test_saved_login_signs_in_without_asking_a_person(monkeypatch):
    asked = []
    monkeypatch.setattr(base, "wait_for_human", lambda *a, **k: asked.append(1) or False)
    v = V(works=True)
    v.guard(object())
    assert asked == [] and v.human_waited


def test_person_is_asked_when_the_saved_login_fails(monkeypatch):
    asked = []
    monkeypatch.setattr(base, "wait_for_human", lambda *a, **k: asked.append(1) or False)
    v = V(works=False)
    try:
        v.guard(object())
    except base.ChallengeError:
        pass
    assert asked == [1]
