"""open_chrome.py: a normal Chrome with the profile's own debugging port; the bot attaches to it."""
import pytest

import open_chrome as oc
from core.browser import Account, BrowserSession, profile_port


def test_port_is_the_same_every_time_and_differs_by_profile():
    a = Account(name="x", vendor="", region="", chrome_profile="Profile 2")
    b = Account(name="y", vendor="", region="", chrome_profile="profile 2")
    c = Account(name="z", vendor="", region="", chrome_profile="Profile 4")
    assert profile_port(a) == profile_port(b) and 9400 <= profile_port(a) < 9900
    assert profile_port(a) != profile_port(c)


def test_starts_plain_chrome_with_the_port(monkeypatch):
    up, started, said = [], [], []
    monkeypatch.setattr(oc, "_port_up", lambda p: bool(started))
    monkeypatch.setattr(oc, "_chrome_exe", lambda a: "chrome.exe")
    monkeypatch.setattr(oc, "keep_session_cookies", lambda a: None)
    port = oc.main(["Profile 2", "ebay"], say=said.append, popen=lambda cmd: started.append(cmd))
    cmd = started[0]
    assert port == profile_port(Account(name="", vendor="", region="", chrome_profile="Profile 2"))
    assert f"--remote-debugging-port={port}" in cmd and cmd[-1] == "https://www.ebay.com.au/"
    assert not any("automation" in c for c in cmd) and any(c.startswith("--user-data-dir=") for c in cmd)
    assert "LEAVE IT OPEN" in said[-1]


def test_already_open_and_bad_shop(monkeypatch):
    monkeypatch.setattr(oc, "_port_up", lambda p: True)
    started = []
    oc.main(["Profile 2"], say=lambda m: None, popen=lambda c: started.append(c))
    assert started == []
    with pytest.raises(SystemExit, match="Unknown shop"):
        oc.main(["Profile 2", "ebey"], say=lambda m: None)


def test_bot_attaches_to_the_profile_port(monkeypatch, tmp_path):
    import core.browser as cb
    acct = Account(name="e", vendor="", region="", chrome_profile="Profile 2", debug_port=9233)
    want = profile_port(acct)
    monkeypatch.setattr(cb, "_port_up", lambda p: p == want)
    seen = []

    class Ctx: pass

    class Browser:
        contexts = [Ctx()]

    class Chromium:
        def connect_over_cdp(self, url):
            seen.append(url)
            return Browser()

    class PW:
        chromium = Chromium()
        def stop(self): pass

    class Mgr:
        def start(self): return PW()

    import playwright.sync_api as sa
    monkeypatch.setattr(sa, "sync_playwright", lambda: Mgr())
    with BrowserSession(acct) as s:
        assert s.context is Browser.contexts[0] and not s._owns
    assert seen == [f"http://127.0.0.1:{want}"]
    # port 0 never attaches
    acct0 = Account(name="e", vendor="", region="", chrome_profile="Profile 2", debug_port=0)
    monkeypatch.setattr(cb, "_chrome_exe", lambda a: (_ for _ in ()).throw(cb.BrowserStartError("no chrome")))
    with pytest.raises(cb.BrowserStartError):
        BrowserSession(acct0).__enter__()
