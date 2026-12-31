"""One-click US laptops: the SoftEther connection (IP) of a laptop or account, and several accounts on a fetch laptop."""
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

import agent as agent_module
import fetch_accounts as fa
import laptop_ip
import laptop_setup
import laptop_update
from agent import Agent
from core import attention
from core.softether import LaptopVpn
from core.vpn import DEFAULT_ACCOUNT, Vpn
from tests.test_agent import JOB, Resp, make
from tests.test_buying_laptop import Files

OWN = "1.1.1.1"
IPS = {"VPN-AMH": "5.5.5.5", "VPN-SSL": "6.6.6.6"}


class SoftEther:
    """The VPN Client of a laptop: vpncmd and what the IP pages see. ``slow``: so many looks until an IP changes."""

    def __init__(self, on=(), broken=(), slow=1, ips=IPS):
        self.on, self.broken, self.slow, self.ips = list(on), broken, slow, dict(ips)
        self.did, self.seen, self.left, self.slept = [], self.ip_now(), 0, 0

    def ip_now(self):
        return self.ips[self.on[-1]] if self.on else OWN

    def run(self, cmd, **k):
        args = cmd[cmd.index("/CMD") + 1:]
        if args[0] == "AccountList":
            rows = [f'{n},{"Connected" if n in self.on else "Offline"},vpn{i}.example:443 (Direct TCP/IP Connection),HUB,VPN'
                    for i, n in enumerate(self.ips)]
            text = "\r\n".join(["VPN Client>AccountList", "", "Name,Status,Server,Hub,Adapter", *rows])
            return SimpleNamespace(stdout=text.encode(), stderr=b"")
        self.did += [args] if args[0] != "AccountStatusGet" else []
        if args[0] == "AccountConnect" and args[1] not in self.broken:
            self.on.append(args[1])
            self.left = self.slow
        if args[0] == "AccountDisconnect" and args[1] in self.on:
            self.on.remove(args[1])
            self.left = self.slow
        done = "Connection Completed (Session Established)" if args[-1] in self.on else "Offline"
        return SimpleNamespace(stdout=done, stderr="")

    def get(self, url, **k):
        if self.left:
            self.left -= 1
        else:
            self.seen = self.ip_now()
        return SimpleNamespace(text=self.seen)

    def vpn(self, account="", ip="", tool="C:/vpncmd.exe", **kw):
        return LaptopVpn(account, ip, run=self.run, http=self, sleep=self.sleep, wait_seconds=9,
                         finder=lambda configured: tool, **kw)

    def sleep(self, seconds):
        self.slept += seconds


# ---------------------------------------------------------------- choosing it in the setup

def test_connections_are_listed():
    assert SoftEther(["VPN-SSL"]).vpn().connections() == [
        {"name": "VPN-AMH", "server": "vpn0.example", "on": False},
        {"name": "VPN-SSL", "server": "vpn1.example", "on": True}]
    assert SoftEther().vpn(tool="").connections() == []


@pytest.mark.parametrize("on", [[], ["VPN-SSL"], ["VPN-AMH"], ["VPN-SSL", "VPN-AMH"]])
@pytest.mark.parametrize("slow", [0, 1, 3])
def test_the_chosen_connection_is_the_only_one_and_its_ip_is_found(on, slow):
    se = SoftEther(on, slow=slow)
    assert se.vpn("VPN-AMH").choose() == {"ok": True, "ip": "5.5.5.5", "why": ""}
    assert se.on == ["VPN-AMH"]


@pytest.mark.parametrize("on, slow", [([], 0), (["VPN-SSL"], 2)])
def test_the_laptops_own_internet_can_be_chosen(on, slow):
    se = SoftEther(on, slow=slow)
    assert se.vpn().choose() == {"ok": True, "ip": OWN, "why": ""} and se.on == []


def test_a_choice_that_does_not_work_is_told():
    se = SoftEther(broken=["VPN-AMH"])
    said = se.vpn("VPN-AMH").choose()
    assert not said["ok"] and "does not connect" in said["why"] and se.did[-1] == ["AccountDisconnect", "VPN-AMH"]
    assert "not on this laptop" in SoftEther().vpn("Gone").choose()["why"]
    assert "was not found" in SoftEther().vpn("VPN-AMH", tool="").choose()["why"]
    same = SoftEther(ips={"VPN-AMH": OWN})
    assert same.vpn("VPN-AMH").choose() == {"ok": True, "ip": OWN, "why": "The IP did not change."}


# ---------------------------------------------------------------- before a job

def test_the_right_ip_changes_nothing():
    se = SoftEther(["VPN-AMH"])
    assert se.vpn("VPN-AMH", "5.5.5.5").connect()[0] and se.did == []


@pytest.mark.parametrize("on", [[], ["VPN-SSL"], ["VPN-AMH", "VPN-SSL"]])
def test_the_account_gets_its_own_ip_back(on):
    se = SoftEther(on, slow=2)
    assert se.vpn("VPN-AMH", "5.5.5.5").connect()[0]
    assert se.on == ["VPN-AMH"]


def test_another_ip_than_the_one_of_the_setup_is_refused():
    se = SoftEther(ips={"VPN-AMH": "9.9.9.9"})
    ok, msg = se.vpn("VPN-AMH", "5.5.5.5").connect()
    assert not ok and "9.9.9.9, not 5.5.5.5" in msg


def test_a_laptop_without_a_connection_is_left_alone_unless_another_account_has_one():
    se = SoftEther(["VPN-SSL"])
    assert se.vpn().connect()[0] and se.did == [] and se.on == ["VPN-SSL"]
    ok, msg = se.vpn(own_internet=True).check()
    assert not ok and "VPN-SSL is still on" in msg
    assert se.vpn(own_internet=True).connect()[0] and se.on == []


def buying(tmp_path, se, **cfg):
    http = Files()
    agent, procs = make(tmp_path, http)
    agent.cfg.update(buy_laptop=True, vpn_account="VPN-AMH", vpn_ip="5.5.5.5", **cfg)
    agent.vpn = se.vpn("VPN-AMH", "5.5.5.5")
    return agent, procs, http


def test_the_buying_laptop_connects_its_ip_before_an_order(tmp_path):
    agent, procs, http = buying(tmp_path, SoftEther())
    assert agent.run_job(JOB) == 0 and len(procs) == 1


def test_the_buying_laptop_buys_nothing_on_another_ip(tmp_path):
    agent, procs, http = buying(tmp_path, SoftEther(broken=["VPN-AMH"]))
    assert agent.run_job(JOB) == 1 and procs == []
    said = http.posts[-1][1]["stdout"]
    assert said.startswith("STOPPED: ") and "Nothing was bought" in said and "US order bot settings" in said


def test_only_one_click_laptops_use_this():
    assert type(agent_module.vpn_for({"vpn_account": DEFAULT_ACCOUNT})) is Vpn
    for kind in ("buy_laptop", "fetch_only"):
        vpn = agent_module.vpn_for({kind: True, "vpn_account": "", "vpn_ip": ""})
        assert type(vpn) is LaptopVpn and not vpn.enabled


# ---------------------------------------------------------------- the steps of the setup

def env(account, **kw):
    return {"SPH_SERVER": "https://app.example", "SPH_TOKEN": f"tok-{account}", "SPH_ACCOUNT": account, **kw}


def add(root, account, vpn="", ip="", **more):
    laptop_setup.configure(root, env(account))
    laptop_ip.save(root, env(account, SPH_VPN=vpn, SPH_IP=ip))
    folder = fa.folder_for(account, root)
    laptop_setup.write_config({**laptop_setup.read_config(folder), **more}, folder)
    return folder


def test_every_account_keeps_its_own_settings(tmp_path):
    first = add(tmp_path, "AMH", "VPN-AMH", "5.5.5.5", chrome_profile="Default")
    second = add(tmp_path, "SSL", "VPN-SSL", "6.6.6.6", chrome_profile="Profile 2")
    third = add(tmp_path, "AHJ", etsy_chrome_profile="Profile 3")
    assert first == tmp_path and second == tmp_path / "accounts" / "SSL" and third == tmp_path / "accounts" / "AHJ"
    assert fa.folders(tmp_path) == {"AMH": first, "AHJ": third, "SSL": second}
    cfg = fa.settings(tmp_path)
    assert [cfg[a]["token"] for a in ("AMH", "SSL", "AHJ")] == ["tok-AMH", "tok-SSL", "tok-AHJ"]
    assert [cfg[a].get("chrome_profile") for a in ("AMH", "SSL", "AHJ")] == ["Default", "Profile 2", None]
    assert [cfg[a]["vpn_ip"] for a in ("AMH", "SSL", "AHJ")] == ["5.5.5.5", "6.6.6.6", ""]
    laptop_setup.configure(tmp_path, env("SSL", SPH_TOKEN="newer"))     # its setup file again
    again = fa.settings(tmp_path)["SSL"]
    assert again == {**cfg["SSL"], "token": "newer"} and fa.settings(tmp_path)["AMH"] == cfg["AMH"]


def test_the_ip_window_shows_who_uses_a_connection(tmp_path):
    add(tmp_path, "AMH", "VPN-AMH", "5.5.5.5")
    laptop_setup.configure(tmp_path, env("SSL"))
    vpn = SoftEther(["VPN-AMH"]).vpn
    shown = laptop_ip.connections(tmp_path, env("SSL"), vpn)
    assert not shown["known"] and [(r["name"], r["used"], r["chosen"]) for r in shown["rows"]] == [
        ("VPN-AMH", "AMH", False), ("VPN-SSL", "", False)]
    shown = laptop_ip.connections(tmp_path, env("AMH"), vpn)
    assert shown["known"] and [(r["used"], r["chosen"]) for r in shown["rows"]] == [("", True), ("", False)]


@pytest.mark.parametrize("cfg, known", [({"store_cards": {"WMS": "1234"}}, False), ({"chrome_profile": "Default"}, True)])
def test_the_ip_question_is_left_out_only_when_it_was_answered(tmp_path, cfg, known):
    """The cards are typed one step before the IP, so they do not say that the laptop was set up earlier."""
    laptop_setup.write_config({"server": "s", "token": "t", "vpn_account": "", **cfg}, tmp_path)
    assert laptop_ip.connections(tmp_path, {}, SoftEther().vpn)["known"] is known
    laptop_ip.save(tmp_path, {"SPH_VPN": "", "SPH_IP": OWN})
    assert (laptop_setup.read_config(tmp_path)["vpn_account"], laptop_setup.read_config(tmp_path)["vpn_ip"]) == ("", "")
    assert laptop_ip.connections(tmp_path, {}, SoftEther().vpn)["known"]


# ---------------------------------------------------------------- Chrome is closed before the IP changes

class Told:
    def __init__(self):
        self.all = []

    def __call__(self, text):
        self.all.append(text)


@pytest.fixture
def told(monkeypatch):
    said = Told()
    monkeypatch.setattr(attention, "_beep", lambda: None)
    attention.set_notifier(said)
    yield said
    attention.set_notifier(None)


def test_an_open_chrome_is_closed_by_a_person_first(told):
    se, looks = SoftEther(["VPN-AMH"]), [[1], [1], []]
    state = []

    def windows():
        state.append(list(se.on))
        return looks.pop(0)
    assert fa.take_ip(se.vpn("VPN-SSL", "6.6.6.6"), "SSL", windows=windows, sleep=se.sleep, minutes=1) == ""
    assert state == [["VPN-AMH"]] * 3 and se.on == ["VPN-SSL"]      # nothing changed while a window was open
    assert "Close all Chrome windows" in told.all[0] and "SSL" in told.all[0] and told.all[-1] == ""


def test_a_chrome_that_stays_open_stops_the_fetch(told):
    se = SoftEther(["VPN-AMH"])
    why = fa.take_ip(se.vpn("VPN-SSL", "6.6.6.6"), "SSL", windows=lambda: [1], sleep=se.sleep, minutes=1)
    assert "Nothing was fetched" in why and se.on == ["VPN-AMH"] and se.did == [] and told.all[-1] == ""


def test_the_right_ip_never_asks_to_close_chrome(told):
    se = SoftEther(["VPN-SSL"])

    def never():
        raise AssertionError("looked at Chrome")
    assert fa.take_ip(se.vpn("VPN-SSL", "6.6.6.6"), "SSL", windows=never) == ""
    assert fa.take_ip(se.vpn(), "WMS", windows=never) == "" and told.all == []


# ---------------------------------------------------------------- one bot, several accounts

class App:
    """The web app: the waiting fetches per token, and what was asked."""

    def __init__(self, jobs=None, gone=()):
        self.jobs, self.gone, self.asked, self.posts = jobs or {}, gone, [], []

    def get(self, url, headers=None, params=None, **k):
        token = headers["Authorization"].split()[1]
        if token in self.gone:
            raise requests.HTTPError("403", response=SimpleNamespace(status_code=403))
        if url.endswith("/next-job/"):
            self.asked.append((token, params["kinds"]))
            waiting = self.jobs.get(token) or []
            if params["kinds"].startswith("fetch_orders") and waiting:
                return Resp(waiting.pop(0))
            return Resp({"job_id": None})
        return Resp({"status": "running"})

    def post(self, url, headers=None, data=None, files=None, **k):
        self.posts.append((headers["Authorization"].split()[1], url, data))
        return Resp({"message": "ok"})


class Stop(Exception):
    pass


def fetch(job_id, store, marketplace="reverb"):
    return {"job_id": job_id, "kind": "fetch_orders", "region": "us", "marketplace": marketplace, "store_name": store,
            "upload_url": f"/{job_id}/up", "status_url": f"/{job_id}/s", "progress_url": f"/{job_id}/p",
            "complete_url": f"/{job_id}/c"}


def laptop(tmp_path, app, se, monkeypatch, rounds=4):
    """The bot of a laptop with AMH, SSL (own connections) and AHJ (no connection). Stops after some empty rounds."""
    monkeypatch.setattr(fa, "chrome_windows", list)
    monkeypatch.setattr(fa.time, "sleep", se.sleep)
    monkeypatch.setattr(fa.take_ip, "__defaults__", (print, list, se.sleep, None))
    cfg = agent_module.load_config(tmp_path / "agent.json")
    others = agent_module.other_accounts(cfg, tmp_path)
    left, opened = [rounds], []

    def sleep(seconds):
        left[0] -= 1
        if left[0] < 0:
            raise Stop

    def fetcher(marketplace, dest, place):
        opened.append((marketplace, laptop_setup.read_config(place)["account"], list(se.on)))
        path = Path(dest) / "orders.csv"
        path.write_text("x")
        return path
    first = Agent(cfg, http=app, root=tmp_path)
    for seat in (first, *others):
        seat.http, seat.sleep, seat.fetcher = app, sleep, fetcher
        seat.vpn = se.vpn(seat.cfg["vpn_account"], seat.cfg["vpn_ip"], own_internet=seat.cfg["own_internet"])
    return first, others, opened


@pytest.fixture
def three(tmp_path):
    add(tmp_path, "AMH", "VPN-AMH", "5.5.5.5", chrome_profile="Default", chrome_profile_name="Amh")
    add(tmp_path, "SSL", "VPN-SSL", "6.6.6.6", chrome_profile="Profile 2")
    add(tmp_path, "AHJ", etsy_chrome_profile="Profile 3", etsy_chrome_profile_name="Ahj shop")
    return tmp_path


def test_each_fetch_opens_the_shop_of_its_account_on_its_own_ip(three, monkeypatch, capsys):
    app = App({"tok-AMH": [fetch("1", "AMH"), fetch("2", "AMH-ETSY", "etsy")], "tok-SSL": [fetch("3", "SSL")],
               "tok-AHJ": [fetch("4", "AHJ-ETSY", "etsy")]})
    first, others, opened = laptop(three, app, SoftEther(), monkeypatch)
    with pytest.raises(Stop):
        first.loop(others)
    # The accounts take turns, and nobody's shop is opened on the IP of another one.
    assert opened == [("reverb", "AMH", ["VPN-AMH"]), ("etsy", "AHJ", []), ("reverb", "SSL", ["VPN-SSL"]),
                      ("etsy", "AMH", ["VPN-AMH"])]
    done = [(token, url) for token, url, data in app.posts if url.endswith("/c")]
    assert done == [("tok-AMH", "https://app.example/1/c"), ("tok-AHJ", "https://app.example/4/c"),
                    ("tok-SSL", "https://app.example/3/c"), ("tok-AMH", "https://app.example/2/c")]
    said = capsys.readouterr().out
    assert "Fetches the orders of AMH, AHJ and SSL when you click Fetch" in said
    assert "SSL uses the SoftEther connection VPN-SSL (IP 6.6.6.6)." in said


def test_a_wrong_ip_fetches_nothing_and_the_next_account_goes_on(three, monkeypatch):
    app = App({"tok-AMH": [fetch("1", "AMH")], "tok-SSL": [fetch("3", "SSL")]})
    first, others, opened = laptop(three, app, SoftEther(broken=["VPN-AMH"]), monkeypatch)
    with pytest.raises(Stop):
        first.loop(others)
    assert opened == [("reverb", "SSL", ["VPN-SSL"])]
    failed = next(data for token, url, data in app.posts if url.endswith("/1/c"))
    assert failed["exit_code"] == 1 and "VPN-AMH does not connect" in failed["stdout"]


def test_the_others_stay_online_during_a_fetch(three, monkeypatch):
    monkeypatch.setattr(agent_module, "REPORT_IN_SECONDS", 0.01)
    app = App()
    first, others, _ = laptop(three, app, SoftEther(), monkeypatch)
    for seat in (first, *others):
        seat.neighbours = [s for s in (first, *others) if s is not seat]

    def slow(marketplace, dest, place):
        end = time.time() + 5
        while time.time() < end and len({t for t, kinds in app.asked if kinds == "none"}) < 2:
            time.sleep(0.01)
        raise RuntimeError("x")
    monkeypatch.setattr(time, "sleep", __import__("threading").Event().wait)
    first.fetcher = slow
    first.run_fetch(fetch("1", "AMH"))
    assert {t for t, kinds in app.asked if kinds == "none"} == {"tok-SSL", "tok-AHJ"}
    assert all(kinds == "none" for _, kinds in app.asked)       # they take no job meanwhile


def test_an_account_removed_in_the_app_is_told_once_and_the_others_go_on(three, monkeypatch, capsys):
    app = App({"tok-SSL": [fetch("3", "SSL")]}, gone=["tok-AMH"])
    first, others, opened = laptop(three, app, SoftEther(), monkeypatch)
    with pytest.raises(Stop):
        first.loop(others)
    assert [o[1] for o in opened] == ["SSL"]
    assert capsys.readouterr().out.count("AMH: this laptop does not fetch these orders any more") == 1


def test_the_app_hears_the_profile_of_an_etsy_only_account(three, monkeypatch):
    first, others, _ = laptop(three, App(), SoftEther(), monkeypatch)
    assert [seat.laptop_info()["profile"] for seat in (first, *others)] == ["Amh", "Ahj shop", "Profile 2"]


def test_no_fetch_starts_while_a_person_signs_in(three, monkeypatch, capsys):
    app = App({"tok-AMH": [fetch("1", "AMH")]})
    first, others, opened = laptop(three, app, SoftEther(), monkeypatch)
    with fa.holding(three):
        assert fa.on_hold(three)
        with pytest.raises(Stop):
            first.loop(others)
    assert opened == [] and {kinds for _, kinds in app.asked} == {"none"} and not fa.on_hold(three)
    assert capsys.readouterr().out.count("Someone signs in on this laptop now") == 1


def test_signing_in_uses_the_ip_of_the_account_and_waits_for_a_running_fetch(three, monkeypatch):
    looks, order, said = [True, True, False], [], []

    def take_ip(vpn, account, say):
        order.append((account, vpn.account, vpn.own_internet, fa.on_hold(three)))
        return ""

    def step(folder):
        order.append(folder.name)
        return 7
    run = lambda account, ip=take_ip, busy=lambda root: False: laptop_setup.on_its_own_ip(  # noqa: E731
        step, fa.folder_for(account, three), three, said.append, lambda s: None, ip, busy)
    assert run("SSL", busy=lambda root: looks.pop(0)) == 7 and run("AHJ") == 7
    assert order == [("SSL", "VPN-SSL", False, True), "SSL", ("AHJ", "", True, True), "AHJ"]
    assert [s for s in said if "fetching orders right now" in s] == ["  The bot is fetching orders right now. This goes on when it is done."]
    assert run("SSL", ip=lambda *a: "No IP.") == 1 and said[-1] == "  No IP." and order[-1] == "AHJ"
    assert not fa.on_hold(three)


def test_a_file_left_by_a_stopped_bot_is_not_a_running_fetch(three, monkeypatch):
    busy = three / agent_module.BUSY_FILE
    busy.parent.mkdir(exist_ok=True)
    busy.write_text("working")
    monkeypatch.setattr(agent_module, "hold_one_bot", lambda port: None)
    assert laptop_setup.bot_is_fetching(three)
    monkeypatch.setattr(agent_module, "hold_one_bot", lambda port: SimpleNamespace(close=lambda: None))
    assert not laptop_setup.bot_is_fetching(three)
    laptop_setup.configure(three, env("SSL"))       # setup has stopped the bot: nothing is left behind
    assert not busy.exists()


def test_the_bot_updates_itself_with_any_account_that_is_left(three):
    asked = []

    class Server:
        def get(self, url, headers, timeout):
            asked.append(headers["Authorization"])
            return Resp({"version": "b" * 40}, status=200 if "SSL" in asked[-1] else 403)
    assert laptop_update.newest_version(laptop_update.config(three), Server()) == "b" * 40
    assert asked == ["Bearer tok-AMH", "Bearer tok-AHJ", "Bearer tok-SSL"]
    cfg = agent_module.load_config(three / "agent.json")
    agent_module.other_accounts(cfg, three)
    assert cfg["other_tokens"] == ["tok-AHJ", "tok-SSL"]


def test_an_update_never_touches_the_accounts(three):
    from tests.test_one_click_laptop import package

    files = laptop_update.read_package(package(**{"accounts/SSL/agent.json": "{}"}))
    assert not [name for name in files if name.startswith("accounts/")]


# ---------------------------------------------------------------- the setup scripts

def test_setup_scripts_and_steps_agree():
    setup = Path(laptop_ip.__file__).parent / "setup"
    common, text = ((setup / name).read_text(encoding="ascii") for name in ("common.ps1", "setup.ps1"))
    for command in ("connections", "connect", "save"):
        assert f"'laptop_ip.py' '{command}'" in common
    for command in ("configure", "no-reverb", "use $folder", "use-etsy $folder", "no-etsy", "sign-in", "etsy-check", "setting $name"):
        assert f"laptop_setup.py {command}" in text
    main = text[text.index("\ntry {"):]
    assert main.index("Test-OtherAccount") < main.index("Stop-OldBot") < main.index("Set-Connection $account") < main.index("Set-Reverb")
    assert "$steps = 9" in text and all(f"Write-Step {n} " in text for n in range(1, 10))
    # The IP is right before anybody signs in to a purchase account.
    buyer = (setup / "buyer.ps1").read_text(encoding="ascii")
    assert buyer.index("    Test-SameLaptop\n") < buyer.index("buyer_setup.py configure")
    main = buyer[buyer.index("\ntry {"):]
    assert main.index("Set-Cards $info") < main.index("    Set-Connection ") < main.index("Set-SignIn $info")
    look = buyer[buyer.index("function Set-SignIn"):]
    assert look.index("Test-SharedAccounts $info") < look.index("Set-Extensions $info") < look.index("buyer_setup.py sign-in")
    assert json.dumps(sorted(set(fa.HOLD_FILE.split("/")))) == '["hold.txt", "work"]'
