"""A purchase account that is signed in in a profile of the laptop's normal Chrome or Edge. No browser is opened."""
import json
import re
from pathlib import Path

import pytest

import buyer_setup as bs
import core.browser as cb
from core import normal_browser as nb
from core.errors import BrowserStartError
from tests.test_buying_laptop import App, cfg

KEY = "k3y_" + "A-b" * 13


def laptop(tmp_path, extension=True, **more):
    """Edge with the profiles Default and "Profile 2" (AMH), and a buying laptop's agent.json."""
    env = {"LOCALAPPDATA": str(tmp_path / "local"), "PROGRAMFILES": str(tmp_path / "pf")}
    exe = tmp_path / "pf" / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    src = nb.user_data("msedge", env)
    for folder in ("Default", "Profile 2"):
        (src / folder).mkdir(parents=True)
    (src / "Local State").write_text(json.dumps({"profile": {"info_cache": {
        "Default": {"name": "Personal"}, "Profile 2": {"name": "AMH", "user_name": "buy@example.com"}}}}), encoding="utf-8")
    if extension:
        (src / "Profile 2" / "Extensions" / nb.EXTENSION_ID).mkdir(parents=True)
    (tmp_path / "agent.json").write_text(json.dumps({"server": "https://app.example", "token": "tok", "buy_laptop": True,
                                                     **more}), encoding="utf-8")
    return env


def chosen(key=KEY, **more):
    return {"account_browsers": {"US Amazon": {"browser": "msedge", "profile": "Profile 2", "profile_name": "AMH"}},
            "browser_keys": {"msedge/Profile 2": key} if key else {}, **more}


class Playwright:
    """Notes how it was asked to connect."""

    def __init__(self, fails=None):
        self.asked, self.fails, self.chromium, self.context, self.stopped = [], fails, self, object(), 0

    def connect_over_cdp(self, url, **k):
        self.asked.append((url, k))
        if self.fails:
            raise self.fails
        return type("Browser", (), {"contexts": [self.context]})()

    def start(self):
        return self

    def stop(self):
        self.stopped += 1


def connect(tmp_path, env, pw=None, open_now=True):
    pw, started, said = pw or Playwright(), [], []
    own = nb.choice("US Amazon", tmp_path)
    nb.connect(pw, own, said.append, lambda cmd, **k: started.append(cmd), lambda s: None, lambda b: open_now, env)
    return pw, started, said


# ---------------------------------------------------------------- the choice

def test_only_a_chosen_account_of_a_buying_laptop_uses_a_normal_browser(tmp_path):
    assert nb.choice("US Amazon", tmp_path) is None     # no agent.json
    laptop(tmp_path, **chosen())
    assert nb.choice("US Amazon", tmp_path) == {"browser": "msedge", "profile": "Profile 2", "profile_name": "AMH",
                                                "key": KEY}
    assert nb.choice("US eBay", tmp_path) is None
    for other in ({"account_browsers": {"US Amazon": {"browser": ""}}}, chosen(buy_laptop=False),
                  {"account_browsers": {"US Amazon": {"browser": "firefox", "profile": "x"}}}):
        (tmp_path / "agent.json").write_text(json.dumps({"buy_laptop": True, **other}), encoding="utf-8")
        assert nb.choice("US Amazon", tmp_path) is None


def test_the_browsers_of_the_laptop(tmp_path):
    env = laptop(tmp_path, **chosen())
    rows = bs.browsers(tmp_path, env)["rows"]
    assert [(r["browser"], r["label"]) for r in rows] == [("msedge", "Edge")]    # no Chrome here
    assert rows[0]["profiles"] == [
        {"folder": "Default", "name": "Personal", "email": "", "extension": False, "key": False},
        {"folder": "Profile 2", "name": "AMH", "email": "buy@example.com", "extension": True, "key": True}]
    assert KEY not in json.dumps(rows)


def test_an_extension_is_also_seen_in_the_settings_but_not_after_it_was_removed(tmp_path):
    assert not nb.has_extension(tmp_path)
    for record, there in (({}, False), ({"state": 1}, True)):
        (tmp_path / "Secure Preferences").write_text(
            json.dumps({"extensions": {"settings": {nb.EXTENSION_ID: record}}}), encoding="utf-8")
        assert nb.has_extension(tmp_path) is there


def use(tmp_path, env, account="US Amazon", browser="msedge", profile="Profile 2", key=""):
    return bs.use_browser(tmp_path, {**env, "SPH_BUY_ACCOUNT": account, "SPH_BROWSER": browser, "SPH_PROFILE": profile,
                                     "SPH_KEY": key})


def test_the_choice_and_the_key_are_kept(tmp_path, capsys):
    env = laptop(tmp_path)
    use(tmp_path, env, key=f"PLAYWRIGHT_MCP_EXTENSION_TOKEN={KEY}")     # as the copy button gives it
    use(tmp_path, env, account="US eBay")                               # the same profile: no second key
    assert nb.choice("US Amazon", tmp_path)["key"] == nb.choice("US eBay", tmp_path)["key"] == KEY
    assert cfg(tmp_path)["token"] == "tok" and KEY not in capsys.readouterr().out
    use(tmp_path, env, browser="", profile="")
    assert nb.choice("US Amazon", tmp_path) is None and nb.choice("US eBay", tmp_path)
    accounts = {a["name"]: a for a in bs.info(tmp_path, App())["accounts"]}
    assert (accounts["US Amazon"]["asked"], accounts["US Amazon"]["browser"]) == (True, "")
    assert (accounts["US eBay"]["browser"], accounts["US eBay"]["profile"]) == ("msedge", "Profile 2")
    assert KEY not in json.dumps(accounts)


def test_a_wrong_key_or_profile_changes_nothing(tmp_path):
    env = laptop(tmp_path)
    for wrong in ({"key": "hello"}, {"profile": "Profile 9"}, {"browser": "chrome"}, {"account": ""}):
        with pytest.raises(SystemExit):
            use(tmp_path, env, **wrong)
    assert "account_browsers" not in cfg(tmp_path)


# ---------------------------------------------------------------- the connection

def test_the_bot_connects_to_that_profile_with_its_key(tmp_path):
    env = laptop(tmp_path, **chosen())
    pw, started, said = connect(tmp_path, env)
    url, how = pw.asked[0]
    assert url == "extension://msedge/Profile%202" and not started
    assert how["headers"]["x-playwright-extension-token"] == KEY
    assert how["headers"]["x-playwright-extension-close-tabs-on-disconnect"] == "true" and how["no_defaults"] is True
    assert said == ["      connecting to the Edge profile AMH"]


def test_two_groups_of_stores_on_one_laptop_each_use_their_own_browser(tmp_path):
    env = laptop(tmp_path)
    chrome = tmp_path / "pf" / "Google" / "Chrome" / "Application" / "chrome.exe"
    chrome.parent.mkdir(parents=True)
    chrome.write_text("x")
    (nb.user_data("chrome", env) / "Default" / "Extensions" / nb.EXTENSION_ID).mkdir(parents=True)
    use(tmp_path, env, account="AMH Amazon", browser="chrome", profile="Default", key="c" * 43)
    use(tmp_path, env, account="SSL Amazon", key="e" * 43)
    pw = Playwright()
    for account in ("AMH Amazon", "SSL Amazon", "AMH Amazon"):
        nb.connect(pw, nb.choice(account, tmp_path), lambda text: None, running=lambda b: True, env=env)
    assert [(url, how["headers"]["x-playwright-extension-token"][0]) for url, how in pw.asked] == [
        ("extension://chrome/Default", "c"), ("extension://msedge/Profile%202", "e"), ("extension://chrome/Default", "c")]


def test_a_closed_browser_is_started_outside_the_bot(tmp_path):
    env = laptop(tmp_path, **chosen())
    _, started, _ = connect(tmp_path, env, open_now=False)
    assert started == [["cmd", "/c", "start", "", nb.program("msedge", env), "--profile-directory=Profile 2", "about:blank"]]


def test_what_is_missing_is_told_and_nothing_is_opened(tmp_path):
    env = laptop(tmp_path, **chosen())
    folder = nb.user_data("msedge", env) / "Profile 2"

    def why(e=env):
        pw = Playwright()
        with pytest.raises(BrowserStartError) as err:
            connect(tmp_path, e, pw, open_now=False)
        assert not pw.asked and "US order bot settings" in str(err.value)
        return str(err.value)

    assert "Edge is not on this laptop" in why({**env, "PROGRAMFILES": ""})
    (folder / "Extensions" / nb.EXTENSION_ID).rmdir()
    assert "Extension is not in the Edge profile AMH" in why()
    (folder / "Extensions").rmdir()
    folder.rmdir()
    assert "the Edge profile AMH is not on this laptop" in why()
    folder.mkdir()
    (folder / "Extensions" / nb.EXTENSION_ID).mkdir(parents=True)
    (tmp_path / "agent.json").write_text(json.dumps({"buy_laptop": True, **chosen(key="")}), encoding="utf-8")
    assert "key of the Playwright Extension" in why()


def test_a_refused_connection_is_told_without_the_key(tmp_path):
    env = laptop(tmp_path, **chosen())
    with pytest.raises(BrowserStartError) as err:
        connect(tmp_path, env, Playwright(RuntimeError(f"did not connect with {KEY} within 90s\nCall log:\n - x")))
    text = str(err.value)
    assert "did not connect with (key) within 90s" in text and KEY not in text and "Call log" not in text
    with pytest.raises(BrowserStartError, match="^the Edge profile AMH did not answer within 90 seconds. .*'Invalid token'"):
        connect(tmp_path, env, Playwright(type("TimeoutError", (Exception,), {})("long text")))


def test_a_session_in_a_normal_profile_keeps_no_cookies(tmp_path, monkeypatch):
    import playwright.sync_api as api
    pw = Playwright()
    monkeypatch.setattr(api, "sync_playwright", lambda: pw)
    monkeypatch.setattr(nb, "choice", lambda name: {"browser": "msedge", "profile": "Profile 2"} if name == "US Amazon" else None)
    monkeypatch.setattr(nb, "connect", lambda p, own: p.connect_over_cdp("x"))
    for name in ("save_session_cookies", "restore_session_cookies", "keep_session_cookies"):
        monkeypatch.setattr(cb, name, lambda *a: pytest.fail("the cookies of a person's profile were touched"))
    account = cb.Account(name="US Amazon", vendor="amazon", region="us", chrome_profile="x", debug_port=0,
                         user_data_dir=str(tmp_path / "bot"))
    with cb.BrowserSession(account) as s:
        assert s.context is pw.context and s.own_profile and s.window == "Edge"
        assert s.save_cookies() == 0 and cb.save_cookies_now(s.context) == 0
    assert pw.stopped == 1 and not (tmp_path / "bot").exists()


def test_running_is_only_the_normal_browser():
    asked = []

    def run(cmd, **k):
        asked.append(cmd[-1])
        return type("Done", (), {"stdout": "1\n"})()
    assert nb.is_open("msedge", run)
    assert "msedge.exe" in asked[0] and "--user-data-dir" in asked[0] and "--type=" in asked[0]
    assert not nb.is_open("chrome", lambda *a, **k: 1 / 0)


# ---------------------------------------------------------------- sign-in

def test_only_the_asked_account_is_opened_and_a_refusal_has_its_own_answer(tmp_path):
    laptop(tmp_path, **chosen())
    opened, said = [], []

    def refused(account):
        opened.append(account.name)
        raise BrowserStartError("the key has changed")
    assert bs.sign_in(tmp_path, App(), refused, said.append, 1, only="US eBay") == bs.NOT_CONNECTED
    assert opened == ["US eBay"] and "the key has changed" in said[-1]


def test_a_closed_shop_tab_in_a_persons_profile_ends_the_wait(tmp_path):
    said = []

    class Page:
        url = "about:blank"

        def goto(self, *a, **k):
            pass

        def is_closed(self):
            return True

        def inner_text(self, sel):
            return ""

        def wait_for_timeout(self, ms):
            pass

    class Session:
        window, own_profile = "Edge", True
        context = type("C", (), {"pages": [Page()]})()

        def new_page(self):
            return Page()
    assert bs.sign_in_shop(Session(), "amazon", said.append, 1) is False
    assert said == ["  Edge was closed before Amazon was signed in."]


def test_no_name_is_lost_before_a_question_mark():
    # PowerShell takes "$who?" as a variable called "who?", which is empty: it has to be "${who}?".
    for script in (Path(bs.__file__).parent / "setup").glob("*.ps1"):
        assert not re.search(r"\$(?!\?)[A-Za-z_:]+\?", script.read_text(encoding="utf-8")), script.name


def test_setup_window_and_python_agree():
    text = (Path(bs.__file__).parent / "setup" / "buyer.ps1").read_text(encoding="utf-8")
    for name in ("SPH_BUY_ACCOUNT", "SPH_BROWSER", "SPH_PROFILE", "SPH_KEY"):
        assert f"$env:{name}" in text
    for command in ("'browsers'", "'use-browser'"):
        assert f"Invoke-Step 'buyer_setup.py' {command}" in text
    assert f"$result -eq {bs.NOT_CONNECTED}" in text and "playwright>=1.66.1" in text
    assert "1.66" not in (Path(bs.__file__).parent / "requirements.txt").read_text(encoding="utf-8")  # AU stays as it is
