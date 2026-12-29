"""A purchase account that is signed in in a profile of the laptop's normal Chrome or Edge. No browser is opened."""
import json
import re
from pathlib import Path

import pytest

import buyer_setup as bs
import core.browser as cb
from core import normal_browser as nb
from core.errors import BrowserStartError
from tests.test_agent import Resp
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


def add_chrome(tmp_path, env):
    """Chrome with one profile that has the extension."""
    exe = tmp_path / "pf" / "Google" / "Chrome" / "Application" / "chrome.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    (nb.user_data("chrome", env) / "Default" / "Extensions" / nb.EXTENSION_ID).mkdir(parents=True)


def needs(**accounts):
    """AMH_ETSY="Amazon US" -> what the app says about that store. "a/b": the accounts for Amazon and eBay."""
    return [{"store": store.replace("_", "-"), "vendor": vendor, "account": name}
            for store, names in accounts.items() for vendor, name in zip(("amazon", "ebay"), names.split("/"))]


class Shops(App):
    """The app's buy-setup page: gives every login it is sent the account named after its first store."""

    def __init__(self, rows, also_on="", status=200):
        super().__init__()
        self.rows, self.also_on, self.sent, self.post_status = rows, also_on, [], status

    def get(self, url, headers=None, **k):
        self.data = self.answer()
        return super().get(url, headers, **k)

    def answer(self):
        names = {(n["account"], n["vendor"]) for n in self.rows if n["account"]}
        return {"stores": list(dict.fromkeys(n["store"] for n in self.rows)), "needs": [dict(n) for n in self.rows],
                "accounts": [{"name": a, "vendor": v, "email": "", "also_on": self.also_on,
                              "stores": [n["store"] for n in self.rows if n["account"] == a]} for a, v in sorted(names)]}

    def post(self, url, headers=None, json=None, **k):
        assert url.endswith("/ingest/order-bot/buy-setup/") and headers == {"Authorization": "Bearer tok"}
        self.sent += json["logins"]
        if self.post_status != 200:
            return Resp({"error": "The stores have changed."}, status=self.post_status)
        for login in json["logins"]:
            name = login["stores"][0].replace("-ETSY", "") + {"amazon": " Amazon", "ebay": " eBay"}[login["vendor"]]
            for n in self.rows:
                if n["store"] in login["stores"] and n["vendor"] == login["vendor"]:
                    n["account"] = name
        self.also_on = ""
        return Resp(self.answer())


CHROME, EDGE, OWN, NOWHERE = ("chrome", "Default"), ("msedge", "Profile 2"), ("", ""), ("none", "")


def places(tmp_path, env, app, picked, separate=False):
    """picked: {"AMH": place, "AMH/ebay": place}; without a shop: every shop of that store."""
    rows = []
    for n in app.rows:
        browser, profile = picked.get(f"{n['store']}/{n['vendor']}") or picked[n["store"]]
        rows.append({"store": n["store"], "vendor": n["vendor"], "browser": browser, "profile": profile})
    path, said = tmp_path / "places.new.json", []
    path.write_text(json.dumps({"rows": rows, "separate": separate}), encoding="utf-8-sig")
    try:
        assert bs.use_places(path, tmp_path, app, env, said.append) == 0
    finally:
        assert not path.exists()
    return {name: (c["browser"], c.get("profile", "")) for name, c in cfg(tmp_path)["account_browsers"].items()}, said


def key(tmp_path, place, value):
    return bs.save_key(tmp_path, {"SPH_BROWSER": place[0], "SPH_PROFILE": place[1], "SPH_KEY": value})


def test_stores_that_shared_one_account_get_one_per_login(tmp_path):
    """All six stores have the account Amazon US in the app; AMH is signed in in Chrome, the other brands in Edge."""
    env = laptop(tmp_path)
    add_chrome(tmp_path, env)
    app = Shops(needs(**{s: "Amazon US" for s in ("AHJ_ETSY", "AMH", "AMH_ETSY", "AUL_ETSY", "SSL", "SSL_ETSY")}))
    picked = {"AMH": CHROME, "AMH-ETSY": CHROME, **{s: EDGE for s in ("AHJ-ETSY", "AUL-ETSY", "SSL", "SSL-ETSY")}}
    got, said = places(tmp_path, env, app, picked)
    assert got == {"AHJ Amazon": EDGE, "AMH Amazon": CHROME}
    assert app.sent == [{"vendor": "amazon", "stores": ["AHJ-ETSY", "AUL-ETSY", "SSL", "SSL-ETSY"]},
                        {"vendor": "amazon", "stores": ["AMH", "AMH-ETSY"]}]
    assert "  AMH, AMH-ETSY: Amazon in Chrome, profile Default (purchase account AMH Amazon)." in said
    assert cfg(tmp_path)["token"] == "tok"
    info = bs.info(tmp_path, app_now := App(app.answer()))
    assert {n["store"]: (n["browser"], n["profile"]) for n in info["needs"]} == picked
    assert all(n["asked"] and n["shop"] == "Amazon" for n in info["needs"]) and app_now.asked
    # The settings again with the same answers: the app is asked for nothing.
    app.sent.clear()
    assert places(tmp_path, env, app, picked)[0] == got and app.sent == []


def test_one_login_for_all_stores_keeps_the_account(tmp_path):
    env = laptop(tmp_path)
    for place in (EDGE, OWN):
        app = Shops(needs(AMH="Amazon US/eBay US", SSL="Amazon US/eBay US"))
        got, _ = places(tmp_path, env, app, {"AMH": place, "SSL": place})
        assert got == {"Amazon US": place, "eBay US": place} and app.sent == []


def test_every_profile_and_shop_is_a_login_of_its_own(tmp_path):
    env = laptop(tmp_path)
    app = Shops(needs(AMH="Amazon US/eBay US", SSL="Amazon US/", AHJ="Amazon US"))
    got, said = places(tmp_path, env, app, {"AMH": EDGE, "SSL": ("msedge", "Default"), "SSL/ebay": NOWHERE, "AHJ": OWN})
    assert got == {"AMH Amazon": EDGE, "eBay US": EDGE, "SSL Amazon": ("msedge", "Default"), "SSL eBay": NOWHERE,
                   "Amazon US": OWN}
    assert "  SSL: eBay not signed in yet, nothing is bought (purchase account SSL eBay)." in said
    assert "  AHJ: Amazon in the bot's own Chrome (purchase account Amazon US)." in said


def test_accounts_that_were_apart_and_have_one_login_become_one(tmp_path):
    app = Shops(needs(AMH="AMH Amazon", SSL="SSL Amazon"))
    got, _ = places(tmp_path, laptop(tmp_path), app, {"AMH": EDGE, "SSL": EDGE})
    assert got == {"AMH Amazon": EDGE} and app.sent == [{"vendor": "amazon", "stores": ["AMH", "SSL"]}]


def test_an_account_that_another_laptop_has_too(tmp_path):
    env = laptop(tmp_path)
    for place, separate, sent in ((EDGE, False, 1), (OWN, False, 0), (OWN, True, 1)):
        app = Shops(needs(AMH="Amazon US"), also_on="US")
        got, _ = places(tmp_path, env, app, {"AMH": place}, separate)
        assert len(app.sent) == sent and got == {"AMH Amazon" if sent else "Amazon US": place}


def test_nothing_is_kept_when_the_stores_cannot_be_saved(tmp_path):
    env = laptop(tmp_path)
    old = Shops(needs(AMH="Amazon US"))
    old.answer = lambda: {"stores": ["AMH"], "accounts": []}
    changed = Shops(needs(AMH="Amazon US"))
    changed.answer = lambda: Shops(needs(SSL="Amazon US")).answer()
    two = Shops(needs(AMH="Amazon US", SSL="Amazon US"))
    refused = Shops(needs(AMH="Amazon US", SSL="Amazon US"), status=400)
    stuck = Shops(needs(AMH="Amazon US", SSL="Amazon US"))
    stuck.post = lambda *a, **k: Resp(stuck.answer())       # the app gave both logins the same account
    gone = {"AMH": EDGE, "SSL": ("msedge", "Profile 9")}
    for app, picked, why in ((old, {"AMH": EDGE}, "update the Main server"), (changed, {"AMH": EDGE}, "have changed"),
                             (two, gone, "no longer on this laptop"), (refused, {"AMH": EDGE, "SSL": OWN}, "have changed"),
                             (stuck, {"AMH": EDGE, "SSL": ("msedge", "Default")}, "purchase account of their own")):
        with pytest.raises(SystemExit, match=why):
            places(tmp_path, env, app, picked)
    assert "account_browsers" not in cfg(tmp_path)


def test_the_key_is_kept_and_never_shown(tmp_path, capsys):
    env = laptop(tmp_path, **chosen(key=""))
    key(tmp_path, EDGE, f"PLAYWRIGHT_MCP_EXTENSION_TOKEN={KEY}")    # as the copy button gives it
    assert nb.choice("US Amazon", tmp_path)["key"] == KEY and cfg(tmp_path)["token"] == "tok"
    assert KEY not in capsys.readouterr().out + json.dumps(bs.info(tmp_path, App())) + json.dumps(bs.browsers(tmp_path, env))
    for place, value in ((EDGE, "hello"), (("firefox", "x"), KEY), (("msedge", ""), KEY)):
        with pytest.raises(SystemExit):
            key(tmp_path, place, value)
    assert cfg(tmp_path)["browser_keys"] == {"msedge/Profile 2": KEY}


def test_nothing_is_opened_for_an_account_that_is_signed_in_nowhere(tmp_path):
    laptop(tmp_path, account_browsers={"US Amazon": {"browser": "none"}, "US eBay": {"browser": ""}})
    pw = Playwright()
    with pytest.raises(BrowserStartError, match="US Amazon is not signed in on this laptop yet.*US order bot settings"):
        nb.connect(pw, nb.choice("US Amazon", tmp_path))
    assert not pw.asked and nb.choice("US eBay", tmp_path) is None
    opened = []

    def session(account):
        opened.append(account.name)
        raise BrowserStartError("x")
    bs.sign_in(tmp_path, App(), session, lambda text: None, 1)
    assert opened == ["US eBay"]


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
    add_chrome(tmp_path, env)
    places(tmp_path, env, Shops(needs(AMH="Amazon US", SSL="Amazon US")), {"AMH": CHROME, "SSL": EDGE})
    key(tmp_path, CHROME, "c" * 43)
    key(tmp_path, EDGE, "e" * 43)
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
    for command in ("'browsers'", "'save-key'"):
        assert f"Invoke-Step 'buyer_setup.py' {command}" in text
    assert "buyer_setup.py use-places $file" in text and f"browser = '{nb.NONE}'" in text
    assert f"$result -eq {bs.NOT_CONNECTED}" in text and "playwright>=1.66.1" in text
    assert "1.66" not in (Path(bs.__file__).parent / "requirements.txt").read_text(encoding="utf-8")  # AU stays as it is
