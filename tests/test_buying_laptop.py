"""One-click buying laptop: settings, cards, sign-in of the purchase accounts, and the bot's extra rules there."""
import json
import re
from pathlib import Path

import pytest

import agent as agent_module
import buyer_setup as bs
from agent import BUSY_FILE, laptop_profile, own_profiles
from core.errors import BrowserStartError
from tests.test_agent import JOB, Http, Resp, make

ENV = {"SPH_SERVER": "https://app.example/", "SPH_TOKEN": "tok"}
APP = {"stores": ["WMS", "WMS-ETSY", "ZAK"], "accounts": [
    {"name": "US Amazon", "vendor": "amazon", "email": "buy@example.com", "stores": ["WMS", "ZAK"]},
    {"name": "US eBay", "vendor": "ebay", "email": "", "stores": ["WMS"]}]}
SETUP = Path(bs.__file__).parent / "setup"


class App:
    def __init__(self, data=APP, status=200):
        self.data, self.status, self.asked = data, status, []

    def get(self, url, headers=None, **k):
        self.asked.append((url, headers))
        return Resp(self.data, status=self.status)


def cfg(root):
    return json.loads((root / "agent.json").read_text(encoding="utf-8"))


def save(root, cards, keep=""):
    path = root / "settings.new.json"
    path.write_text(json.dumps({"cards": [{"name": n, "card": c} for n, c in cards.items()], "keep_addresses": keep}),
                    encoding="utf-8")
    try:
        return bs.save(path, root)
    finally:
        assert not path.exists()


# ---------------------------------------------------------------- settings

def test_settings_of_a_buying_laptop(tmp_path):
    bs.configure(tmp_path, ENV)
    assert cfg(tmp_path) == {"server": "https://app.example", "token": "tok", "buy_laptop": True, "auto_update": True,
                             "regions": ["us"], "vpn_account": "", "poll_seconds": 5, "human_wait_minutes": 15}
    save(tmp_path, {"WMS": "5460"})
    bs.configure(tmp_path, {})  # the settings icon: no setup file, everything is kept
    assert cfg(tmp_path)["token"] == "tok" and cfg(tmp_path)["store_cards"] == {"WMS": "5460"}
    bs.configure(tmp_path, {**ENV, "SPH_TOKEN": "new"})
    assert cfg(tmp_path)["token"] == "new" and cfg(tmp_path)["store_cards"] == {"WMS": "5460"}


def test_settings_need_the_setup_file_the_first_time(tmp_path):
    with pytest.raises(SystemExit, match="Buying laptops"):
        bs.configure(tmp_path, {})


def test_stores_and_accounts_come_from_the_app(tmp_path):
    bs.configure(tmp_path, ENV)
    save(tmp_path, {"wms": "5460"}, "Own Name,  Other Name ,")
    app = App()
    info = bs.info(tmp_path, app)
    assert app.asked == [("https://app.example/api/v1/ingest/order-bot/buy-setup/", {"Authorization": "Bearer tok"})]
    assert info["stores"] == [{"name": "WMS", "card": "5460"}, {"name": "WMS-ETSY", "card": ""}, {"name": "ZAK", "card": ""}]
    assert [(a["shop"], a["name"]) for a in info["accounts"]] == [("Amazon", "US Amazon"), ("eBay", "US eBay")]
    assert info["keep_addresses"] == "Own Name, Other Name"
    with pytest.raises(SystemExit, match="no longer valid"):
        bs.info(tmp_path, App(status=403))


def test_the_setup_file_of_another_laptop_is_noticed(tmp_path):
    class Named(App):
        names = {"tok": "US", "new": "AMH"}

        def get(self, url, headers=None, **k):
            name = self.names.get(headers["Authorization"].split()[1])
            return Resp({**APP, "name": name}) if name else Resp(status=403)
    assert bs.who(tmp_path, Named(), {**ENV, "SPH_TOKEN": "new"}) == {"now": "", "new": "AMH"}     # a new laptop
    bs.configure(tmp_path, ENV)
    assert bs.who(tmp_path, Named(), {**ENV, "SPH_TOKEN": "new"}) == {"now": "US", "new": "AMH"}
    assert bs.who(tmp_path, Named(), {}) == {"now": "US", "new": ""}                               # the settings icon
    bs.configure(tmp_path, {**ENV, "SPH_TOKEN": "replaced"})
    assert bs.who(tmp_path, Named(), {**ENV, "SPH_TOKEN": "new"})["now"] == ""
    assert bs.info(tmp_path, App())["name"] == "US" and bs.info(tmp_path, App({**APP, "name": "AMH"}))["name"] == "AMH"


def test_cards_are_four_digits_and_an_empty_one_is_left_out(tmp_path):
    bs.configure(tmp_path, ENV)
    save(tmp_path, {"WMS": "5460", "ZAK": "", "INHA": "4002"})
    assert cfg(tmp_path)["store_cards"] == {"WMS": "5460", "INHA": "4002"}
    for bad in ("54", "54601", "54a0", "4111111111111111"):
        with pytest.raises(SystemExit, match="last 4 digits"):
            save(tmp_path, {"WMS": bad})
    assert cfg(tmp_path)["store_cards"] == {"WMS": "5460", "INHA": "4002"}


# ---------------------------------------------------------------- sign-in

class Tab:
    def __init__(self, chrome):
        self.chrome, self.url = chrome, "about:blank"

    def goto(self, url, **k):
        self.url = url

    def inner_text(self, sel="body"):
        return self.chrome.text(self)

    def locator(self, sel):
        class None_:
            def count(self):
                return 0
        return None_()

    def wait_for_timeout(self, ms):
        self.chrome.waited += 1


class Chrome:
    """The bot's Chrome: what each shop shows after so many looks. ``closes``: the person closes it then."""
    shows, closes, made = {}, 10 ** 6, []

    def __init__(self, account):
        self.account, self.waited, self.saved, self.closed = account, 0, 0, False
        self.tabs = [Tab(self)]
        self.context = self
        Chrome.made.append(self)

    @property
    def pages(self):
        return [] if self.waited >= Chrome.closes else self.tabs

    def text(self, tab):
        steps = Chrome.shows.get("amazon" if "amazon" in tab.url else "ebay", [""])
        return steps[min(self.waited, len(steps) - 1)]

    def new_page(self):
        self.tabs.append(Tab(self))
        return self.tabs[-1]

    def save_cookies(self):
        self.saved += 1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True


OUT, IN = "Hello, sign in\nAccount", "Hello, Navroz\nAccount"
EOUT, EIN = "Hi! Sign in or register", "Hi Navroz! Daily Deals"


def sign_in(root, shows, closes=10 ** 6, minutes=1, session_cls=Chrome):
    Chrome.shows, Chrome.closes, Chrome.made = shows, closes, []
    bs.configure(root, ENV)
    said = []
    return bs.sign_in(root, App(), session_cls, said.append, minutes), "\n".join(said)


def test_every_purchase_account_is_opened_in_its_own_profile(tmp_path):
    code, said = sign_in(tmp_path, {"amazon": [OUT, OUT, IN], "ebay": [EIN]})
    assert code == 0
    assert [c.account.chrome_profile for c in Chrome.made] == [laptop_profile("US Amazon"), laptop_profile("US eBay")]
    assert all(c.saved == 1 and c.closed and c.account.debug_port == 0 for c in Chrome.made)
    assert [c.tabs[1].url for c in Chrome.made] == ["https://www.amazon.com/", "https://www.ebay.com/"]
    assert "1 of 2: Amazon, purchase account US Amazon, buy@example.com (WMS, ZAK)" in said
    assert said.count("Sign in to Amazon") == 1 and "Signed in to Amazon as Navroz." in said
    assert "Sign in to eBay" not in said and "Signed in to eBay as Navroz." in said


def test_not_signed_in_is_told_and_the_next_account_still_opens(tmp_path):
    code, said = sign_in(tmp_path, {"amazon": [OUT], "ebay": [EIN]})
    assert code == bs.NOT_SIGNED_IN and "Amazon was not signed in within 1 minutes" in said and "Signed in to eBay" in said
    code, said = sign_in(tmp_path, {"amazon": [OUT], "ebay": [EOUT]}, closes=3)
    assert code == bs.NOT_SIGNED_IN and "Chrome was closed before Amazon was signed in" in said
    assert "Chrome was closed before eBay" in said


def test_a_blocked_or_unclear_page_is_never_silent(tmp_path):
    code, said = sign_in(tmp_path, {"amazon": ["Click the button below to continue shopping"], "ebay": ["Pardon our interruption", EIN]})
    assert code == bs.NOT_SIGNED_IN
    assert said.count("Look at the Chrome window: Amazon") == 1 and "eBay shows its error page" in said


def test_chrome_that_does_not_start_is_told(tmp_path):
    def broken(account):
        raise BrowserStartError("could not start Chrome")
    code, said = sign_in(tmp_path, {}, session_cls=broken)
    assert code == bs.NOT_SIGNED_IN and said.count("could not start Chrome") == 2


def test_no_purchase_account_yet(tmp_path):
    bs.configure(tmp_path, ENV)
    said = []
    assert bs.sign_in(tmp_path, App({"stores": ["WMS"], "accounts": []}), None, said.append) == bs.NOT_SIGNED_IN
    assert "no purchase account" in said[0]


# ---------------------------------------------------------------- the bot on this laptop

BUY = {**JOB, "region": "us", "marketplace": "reverb", "kind": "purchase", "place": True, "store_name": "WMS"}


class Files(Http):
    accounts = {"us": {"amazon": [{"name": "US Amazon", "chrome_profile": "", "user_data_dir": "C:\\Other\\PC",
                                   "chrome_path": "C:\\x.exe", "debug_port": 9230, "email": "e"}]}}

    def get(self, url, **k):
        return Resp(content=json.dumps(self.accounts).encode()) if url.endswith("/a") else super().get(url, **k)


def buyer(tmp_path, http, **extra):
    bs.configure(tmp_path, ENV)
    save(tmp_path, {"WMS": "5460"})
    agent, procs = make(tmp_path, http)
    agent.root = tmp_path
    agent.cfg.update({"buy_laptop": True, "regions": ["us"], "store_cards": {"WMS": "5460"}, **extra})
    return agent, procs


def test_a_store_without_a_card_buys_nothing(tmp_path):
    http = Files()
    agent, procs = buyer(tmp_path, http)
    for job in ({**BUY, "store_name": "ZAK"}, {**BUY, "store_name": ""}, {**BUY, "kind": "run", "store_name": "ZAK"}):
        assert agent.run_job(job) == 1
    assert procs == [] and len(http.posts) == 3
    said = http.posts[0][1]["stdout"]
    assert said.startswith("STOPPED: the buying laptop has no card for the store ZAK. Nothing was bought.")
    assert agent.run_job(BUY) == 0 and len(procs) == 1
    assert agent.run_job({**BUY, "store_name": "ZAK", "kind": "read_product", "place": False}) == 0  # buys nothing


def test_other_laptops_keep_their_rule(tmp_path):
    http = Files()
    agent, procs = buyer(tmp_path, http, buy_laptop=False)
    assert agent.run_job({**BUY, "store_name": "ZAK"}) == 0 and len(procs) == 1
    agent.run_one(BUY)
    assert not (tmp_path / BUSY_FILE).exists()


def test_accounts_use_the_profiles_of_this_laptop(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps({"us": {"amazon": [
        {"name": "US Amazon", "chrome_profile": "Default", "user_data_dir": "C:\\Other\\PC", "chrome_path": "C:\\x.exe",
         "debug_port": 9230, "email": "e"},
        {"name": "US Amazon 2", "chrome_profile": "Default", "user_data_dir": "D:\\Third", "email": ""}]}}))
    own_profiles(path)
    first, second = json.loads(path.read_text())["us"]["amazon"]
    assert first == {"name": "US Amazon", "chrome_profile": laptop_profile("US Amazon"), "email": "e"}
    assert first["chrome_profile"] != second["chrome_profile"]  # never one sign-in for two accounts


def test_every_account_name_gets_its_own_folder():
    names = ["Amazon US", "amazon us", "Amazon/US", "Amazon-US", "..", "\u00fc", "A" * 100, "A" * 99]
    folders = [laptop_profile(n) for n in names]
    assert len({f.lower() for f in folders}) == len(names)
    assert all(re.fullmatch(r"[A-Za-z0-9 _-]{1,70}", f) for f in folders)


def test_the_window_shows_which_version_an_order_ran_with(tmp_path):
    from laptop_update import VERSION_FILE
    agent, _ = buyer(tmp_path, Files())
    assert "version" not in agent.start_line(BUY)     # a laptop updated with git pull has no version file
    (tmp_path / VERSION_FILE).write_text("6cb5bc6f00d1234\n")
    assert agent.start_line(BUY).endswith("(PLACE ORDER), bot version 6cb5bc6")


def test_busy_only_while_a_job_runs(tmp_path):
    agent, _ = buyer(tmp_path, Files())
    seen = []
    agent.run_job = lambda job: seen.append((tmp_path / BUSY_FILE).exists()) or 0
    assert agent.run_one(BUY) == 0 and seen == [True] and not (tmp_path / BUSY_FILE).exists()

    def crash(job):
        raise RuntimeError("x")
    agent.run_job = crash
    assert agent.run_one(BUY) == 1 and not (tmp_path / BUSY_FILE).exists()


def test_the_app_hears_which_stores_have_a_card_never_the_digits(tmp_path):
    class Poll(Files):
        def get(self, url, params=None, **k):
            self.params = params
            return Resp({"job_id": None})
    http = Poll()
    agent, _ = buyer(tmp_path, http, store_cards={"WMS": "5460", "ZAK": "6321"})
    agent.next_job()
    assert http.params["cards"] == "WMS,ZAK" and http.params["regions"] == "us" and "purchase" in http.params["kinds"]
    assert "5460" not in str(http.params) and "6321" not in str(http.params)


def test_one_bot_per_laptop(tmp_path, monkeypatch):
    held = []
    monkeypatch.setattr(agent_module, "load_config", lambda: {"token": "t", "server": "s", "vpn_account": "", **extra})
    monkeypatch.setattr(agent_module, "hold_one_bot", lambda port: held.append(port))
    for extra in ({"buy_laptop": True}, {"fetch_only": True}):
        assert agent_module.main() == agent_module.EXIT_ALREADY_RUNNING
    assert held == [agent_module.BUY_BOT_PORT, agent_module.ONE_BOT_PORT] and held[0] != held[1]


# ---------------------------------------------------------------- the setup scripts

def test_setup_script_and_bot_agree():
    text = (SETUP / "buyer.ps1").read_text(encoding="ascii")
    for command in ("configure", "info", "save $file", "sign-in"):
        assert f"buyer_setup.py {command}" in text
    assert "$python -u buyer_setup.py sign-in" in text       # its messages show at once
    assert BUSY_FILE.replace("/", "\\") in text              # setup waits for the order in work
    assert text.index("    Wait-Order\n") < text.index("    Stop-OldBot\n")
    assert "'US order bot settings'" in text                 # the name the bot tells the person to double-click
    for name in ("setup.ps1", "buyer.ps1"):
        assert ". (Join-Path $PSScriptRoot 'common.ps1')" in (SETUP / name).read_text(encoding="ascii")
    steps = [int(n) for n in re.findall(r"Write-Step (\d)", text)]
    assert steps == list(range(1, 9)) and "$steps = 8" in text
