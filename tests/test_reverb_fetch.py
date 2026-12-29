"""Reverb fetch on a fetch laptop: Export -> Orders -> Download Export, with a stand-in page (no Chrome)."""
import csv
import json

import pytest

from agent import Agent
from core import attention
from core import reverb_portal as rp
from core.own_chrome import CLOSED, Node, View
from core.portal import PortalError

HEADER = "Order ID,SKU,Buyer Name,Order Source,Order Status\n"
TO_SHIP = ("101,A,Pat,reverb,paid", '102,B,"Lee, Sam",reverb,paid')
ALL_ORDERS = ("103,C,Kim,reverb,shipped", "102,B,changed,reverb,shipped", "104,D,Max,reverb,payment_pending",
              "101,A,Pat,reverb,paid", "105,E,Ann,reverb,Cancelled", "105,F,Ann,reverb,Cancelled")


class Page:
    """Reverb's orders page in a stand-in Chrome window. ``states``: what each opening of the page shows."""

    def __init__(self, states=("open",), shop="wms-music", orders_ticked=True, download="orders.csv", no_export=False,
                 only_mouse=False, asks=False, closes_after=None, export=(Node("button", " Export "),), filtered=True,
                 to_ship=TO_SHIP, no_export_to_ship=False, all_states=None):
        """``filtered``: the file has only what the page shows. ``all_states``: what the page with all orders shows."""
        self.states, self.loads, self.shop, self.download = list(states), 0, shop, download
        self.box_open, self.clicks, self.no_export = False, [], no_export
        self.only_mouse, self.asks, self.closes_after = only_mouse, asks, closes_after
        self.radio = {"Orders": orders_ticked, "Payments & Refunds": not orders_ticked}
        self.closed, self.waited, self.front, self.export = False, 0, 0, tuple(export)
        self.filtered, self.to_ship, self.urls, self.files_at = filtered, to_ship, [], []
        self.no_export_to_ship, self.all_states = no_export_to_ship, all_states

    state = property(lambda self: self.states[min(max(self.loads, 1), len(self.states)) - 1])
    all_orders = property(lambda self: self.urls[-1:] == [rp.ORDERS_URL])

    def open(self, url):
        assert url in (rp.TO_SHIP_URL, rp.ORDERS_URL)
        if self.all_states and url == rp.ORDERS_URL and not self.all_orders:
            self.states, self.loads = self.all_states, 0
        self.urls.append(url)
        self.box_open = False
        self.loads += 1

    def look(self):
        if self.state == "loading":
            return View(title="Reverb")
        if self.state == "signed out":
            return View("https://reverb.com/signin?x=1", "Sign in", (Node("button", "Log In"),))
        if self.state == "google":
            return View("https://accounts.google.com/v3/signin", "Sign in", (Node("text", "Choose an account"),))
        if self.state == "code":
            return View("https://reverb.com/users/verify", "Reverb", (Node("text", "Enter the code"),))
        if self.state == "home":
            return View("https://reverb.com/", "Reverb", (Node("text", "Shop used gear"),))
        text = {"please wait": "Are you human? Please wait. Return to the site in a couple minutes.",
                "human check": "Are you human?"}.get(self.state)
        if text:
            return View(rp.ORDERS_URL, "Reverb", (Node("text", text),))
        nodes = [Node("document", "My orders", rp.ORDERS_URL), Node("text", "342 Orders")]
        if self.state == "shell":  # Chrome gives only the outer shell of the page
            return View(rp.ORDERS_URL, "My orders", tuple(nodes[:1]), "1 things read on the page")
        nodes += [Node("button", "Message Buyer"), Node("text", "Quantity: 1")] * 5
        if self.shop:
            nodes += [Node("link", "My shop", f"https://reverb.com/shop/{self.shop}")] * 2
        if not (self.no_export or self.no_export_to_ship and not self.all_orders):
            nodes += self.export
        if self.box_open:
            nodes += [Node("radio", name, on=on) for name, on in self.radio.items()]
            nodes.append(Node("button", "Download Export"))
        nodes.append(Node("link", "A buyer", "https://reverb.com/shop/some-buyer"))
        return View("reverb.com/my/selling/orders", "My orders", tuple(nodes))  # as the address bar gives it

    def press(self, node, mouse=False):
        self.clicks.append(node.name.strip())
        if node.kind == "radio":
            self.radio = {t: t == node.name for t in self.radio}
        elif any(node is n for n in self.export) and (mouse or not self.only_mouse):
            self.box_open = not self.box_open

    def asks_where_to_save(self):
        return self.asks

    def files(self):
        return {"before": self.clicks.copy()}

    def take_download(self, before, wanted, dest_dir, seconds):
        assert before == {"before": self.clicks[:-1]}  # looked at before the last click
        if self.download is None:
            return None
        path = dest_dir / self.download
        rows = ALL_ORDERS if self.all_orders or not self.filtered else self.to_ship
        path.write_text(HEADER + "\n".join(rows) + "\n")
        self.files_at.append(path)
        assert wanted(path)
        return path

    def wait_for_timeout(self, ms):
        self.waited += ms
        if self.closes_after is not None and self.waited > self.closes_after:
            raise PortalError(CLOSED)

    def bring_to_front(self):
        self.front += 1

    def close(self):
        self.closed = True


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    (tmp_path / "agent.json").write_text(json.dumps({"account": "WMS", "chrome_profile": "Profile 4"}))
    monkeypatch.setattr(attention, "wait_minutes", lambda: 1)
    monkeypatch.setattr(attention, "_beep", lambda: None)
    return tmp_path


def fetch_all(laptop, page):
    try:
        return rp.fetch_reverb_file(laptop / "work", laptop, chrome=lambda root: page)
    finally:
        assert page.closed  # the bot's window never stays behind
        assert not (laptop / "work" / "all").exists()


def fetch(laptop, page):
    """The first export alone: the stand-in shop's file has all its orders."""
    page.filtered = False
    path, note = fetch_all(laptop, page)
    assert note == ""
    return path


def orders(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return [(row["Order ID"], row["SKU"], row["Buyer Name"], row["Order Status"]) for row in csv.DictReader(fh)]


def test_export_orders_download(laptop):
    page = Page()
    path = fetch(laptop, page)
    assert path == laptop / "work" / "orders.csv" and path.exists()
    assert page.clicks == ["Export", "Download Export"] and page.loads == 1
    assert rp.saved_shop(laptop) == "wms-music"  # the first fetch remembers the shop, not the buyer's below


def test_the_orders_to_ship_come_first(laptop):
    assert rp.TO_SHIP_URL == "https://reverb.com/my/selling/orders?status=awaiting_shipment"
    page = Page()
    fetch(laptop, page)
    assert page.urls == [rp.TO_SHIP_URL]  # its file had the shipped orders too: nothing to add, one export


def test_the_other_orders_are_added_when_the_file_has_only_those_to_ship(laptop):
    page = Page()
    path, note = fetch_all(laptop, page)
    assert page.urls == [rp.TO_SHIP_URL, rp.ORDERS_URL] and note == ""
    assert page.clicks == ["Export", "Download Export"] * 2
    assert orders(path) == [  # an order that is in both stays as the page with the orders to ship had it
        ("101", "A", "Pat", "paid"), ("102", "B", "Lee, Sam", "paid"), ("103", "C", "Kim", "shipped"),
        ("104", "D", "Max", "payment_pending"), ("105", "E", "Ann", "Cancelled"), ("105", "F", "Ann", "Cancelled")]
    assert [p.name for p in (laptop / "work").iterdir()] == ["orders.csv"]


@pytest.mark.parametrize("empty", [dict(to_ship=()), dict(no_export_to_ship=True)])
def test_a_shop_with_nothing_to_ship_gets_its_other_orders(laptop, empty):
    page = Page(**empty)
    path, note = fetch_all(laptop, page)
    assert page.urls == [rp.TO_SHIP_URL, rp.ORDERS_URL] and note == ""
    assert {o[0] for o in orders(path)} == {"101", "102", "103", "104", "105"}


@pytest.mark.parametrize("states, why", [(["human check"], "are you human"), (["please wait"], "please wait"),
                                         (["signed out"], "signed out"), (["loading"], "did not open")])
def test_the_orders_to_ship_are_sent_when_the_others_cannot_be_read(laptop, states, why):
    page = Page(all_states=states)
    path, note = fetch_all(laptop, page)
    assert [o[0] for o in orders(path)] == ["101", "102"]
    assert "shipped or not paid were not read this time" in note and why in note
    assert page.front == 0 and page.waited < 60000  # nobody is asked and nothing is waited for


def test_a_second_file_that_does_not_come_or_does_not_fit(laptop, monkeypatch):
    class NoSecondFile(Page):
        def take_download(self, before, *rest):
            return None if self.all_orders else super().take_download(before, *rest)
    path, note = fetch_all(laptop, NoSecondFile())
    assert len(orders(path)) == 2 and "could not be exported" in note

    class OtherColumns(Page):
        def take_download(self, *a):
            path = super().take_download(*a)
            if self.all_orders:
                path.write_text("More," + path.read_text())
            return path
    path, note = fetch_all(laptop, OtherColumns())
    assert len(orders(path)) == 2 and "could not be exported" in note


def test_without_the_shops_name_the_other_orders_are_needed(laptop):
    page = Page(shop="", all_states=["human check"])
    with pytest.raises(PortalError, match="does not show which shop.*Nothing was fetched"):
        fetch_all(laptop, page)
    assert list((laptop / "work").iterdir()) == []  # customer addresses do not stay on the laptop
    assert len(orders(fetch_all(laptop, Page(shop=""))[0])) == 6


def test_wrong_shop_is_seen_on_the_first_page(laptop):
    rp.save_shop("wms-music", laptop)
    page = Page(shop="zak-audio")
    with pytest.raises(PortalError, match="Wrong shop"):
        fetch_all(laptop, page)
    assert page.urls == [rp.TO_SHIP_URL] and page.files_at == []


@pytest.mark.parametrize("export", [
    [Node("button", "Export orders")],
    [Node("button", "Open menu"), Node("text", "Export")],               # another name, the word is inside the button
    [Node("button", "Download icon Export"), Node("text", "Export")],
    [Node("button", "Download Export")],                                 # named with its icon, as the button in the box
    [Node("combobox", "Choose an export")],
    [Node("other", "Export")],
])
def test_export_is_found_however_reverb_names_it(laptop, export):
    page = Page(export=export)
    assert fetch(laptop, page).exists()
    assert len(page.clicks) == 2 and page.clicks[-1] == "Download Export"
    assert "export" in page.clicks[0].lower()


def test_other_words_are_not_the_export_button():
    view = View(nodes=(Node("button", "Exported files"), Node("text", "How to export orders"), Node("link", "Export help")))
    assert rp.export_button(view) is None


def test_payments_and_refunds_ticked_is_changed_to_orders(laptop):
    page = Page(orders_ticked=False)
    fetch(laptop, page)
    assert page.radio == {"Orders": True, "Payments & Refunds": False}


def test_a_button_that_only_takes_the_mouse(laptop):
    page = Page(only_mouse=True)
    fetch(laptop, page)
    assert page.clicks == ["Export"] * 3 + ["Download Export"]


def test_other_shop_stops_before_the_export(laptop):
    rp.save_shop("wms-music", laptop)
    page = Page(shop="zak-audio")
    with pytest.raises(PortalError, match="Wrong shop.*zak-audio.*wms-music"):
        fetch(laptop, page)
    assert page.clicks == []


def test_page_without_shop_name_goes_on(laptop):
    rp.save_shop("wms-music", laptop)
    assert fetch(laptop, Page(shop="")).exists()
    assert rp.saved_shop(laptop) == "wms-music"


class SignsIn(Page):
    """The person signs in: through Google, then a code, then Reverb's home page."""

    def wait_for_timeout(self, ms):
        super().wait_for_timeout(ms)
        steps = ["signed out", "google", "code", "home"]
        if self.loads == 1 and self.states[0] in steps:
            self.states = [steps[min(self.waited // 10000, 3)], "open"]


def test_sign_in_page_waits_for_the_person_and_tells_the_app(laptop):
    said, page = [], SignsIn(states=["signed out"])
    attention.set_notifier(said.append)
    try:
        assert fetch(laptop, page).exists()
    finally:
        attention.set_notifier(None)
    assert "Sign-in needed" in said[0] and said[-1] == "" and len(said) == 2
    assert page.loads == 2 and page.waited >= 30000 and page.front == 1  # not opened again in the middle of it


def test_nobody_signs_in_or_closes_the_window(laptop):
    with pytest.raises(PortalError, match="signed out.*Reverb sign-in"):
        fetch(laptop, Page(states=["signed out"]))
    with pytest.raises(PortalError, match="signed out"):
        fetch(laptop, Page(states=["signed out"], closes_after=9000))


def test_please_wait_page_is_given_its_minutes(laptop):
    page = Page(states=["please wait", "open"])
    assert fetch(laptop, page).exists()
    assert page.waited >= rp.PLEASE_WAIT_SECONDS * 1000 and page.loads == 2


def test_human_check_is_left_to_the_person(laptop):
    page = Page(states=["human check"])
    with pytest.raises(PortalError, match="are you human"):
        fetch(laptop, page)
    assert page.clicks == []


def test_a_slow_page_is_opened_once_more(laptop):
    assert fetch(laptop, Page(states=["loading", "open"])).exists()
    for state in ("loading", "shell"):
        with pytest.raises(PortalError, match="does not let the bot see.*Close all Chrome windows"):
            fetch(laptop, Page(states=[state]))
    assert fetch(laptop, Page(states=["shell", "open"])).exists()


def test_no_export_button_and_no_download(laptop, capsys):
    with pytest.raises(PortalError, match="Export button was not found.*reverb.com/my/selling/orders"):
        fetch(laptop, Page(no_export=True, shop=""))
    out = capsys.readouterr().out
    assert "13 things read on the page. Buttons: Message Buyer\n" in out and "With the word Export: nothing" in out
    assert "A buyer" not in out
    with pytest.raises(PortalError, match="No Reverb orders file came"):
        fetch(laptop, Page(download=None))


def test_chrome_that_asks_where_to_save_is_said_before_any_click(laptop):
    page = Page(asks=True)
    with pytest.raises(PortalError, match="Ask where to save"):
        fetch(laptop, page)
    assert page.clicks == []


def test_only_reverbs_own_file_is_taken(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    book.active.append(["Order ID", "SKU", "Buyer Name", "Order Source"])
    book.save(tmp_path / "good.xlsx")
    for name, text in {"good.csv": "\ufeff" + HEADER, "other.csv": "Date,Amount\n", "empty.csv": "", "bad.xlsx": "x"}.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    assert sorted(p.name for p in tmp_path.iterdir() if rp.is_orders_file(p)) == ["good.csv", "good.xlsx"]


def test_no_profile_chosen(tmp_path):
    with pytest.raises(PortalError, match="No Chrome profile"):
        rp.reverb_chrome(tmp_path)


# ---------------------------------------------------------------- the agent on a fetch laptop

class Http:
    def __init__(self, job=None):
        self.params, self.job = [], job

    def get(self, url, params=None, **k):
        if url.endswith("/package/version/"):
            data = {"version": "b" * 40}
        else:
            self.params.append(params)
            data = self.job or {"job_id": None}

        class R:
            status_code = 200
            raise_for_status = staticmethod(lambda: None)
            json = staticmethod(lambda: data)
        return R()


def fetch_agent(tmp_path, http, **cfg):
    base = {"server": "https://s", "token": "t", "poll_seconds": 0, "regions": ["us"], "fetch_only": True,
            "account": "WMS", "chrome_profile": "Profile 4", "chrome_profile_name": "WMS Reverb"}
    return Agent({**base, **cfg}, http=http, sleep=lambda s: None, root=tmp_path)


def test_fetch_laptop_asks_only_for_fetches_and_says_who_it_is(tmp_path):
    (tmp_path / "version.txt").write_text("a" * 40)
    rp.save_shop("wms-music", tmp_path)
    http = Http()
    fetch_agent(tmp_path, http).next_job()
    assert http.params == [{"kinds": "fetch_orders", "regions": "us", "version": "a" * 40, "shop": "wms-music",
                            "profile": "WMS Reverb"}]


def test_other_laptops_ask_as_before(tmp_path):
    http = Http()
    fetch_agent(tmp_path, http, fetch_only=False).next_job()
    assert http.params == [{"kinds": "run,fetch_orders,purchase,lookup_order,read_product", "regions": "us"}]


def test_restarts_for_a_new_version_only_when_it_updates_itself(tmp_path):
    (tmp_path / "version.txt").write_text("a" * 40)
    agent = fetch_agent(tmp_path, Http(), auto_update=True)
    assert agent.update_due() is False  # start.bat has just looked
    agent.update_checked -= 3600
    assert agent.loop() == 75
    other = fetch_agent(tmp_path, Http(), auto_update=False)
    other.update_checked -= 3600
    assert other.update_due() is False


class NewBot(Http):
    """The app has bot version bbb..., and an order is waiting."""
    asked_for_jobs = 0

    def get(self, url, **k):
        if "next-job" in url:
            self.asked_for_jobs += 1
        data = {"version": "b" * 40} if url.endswith("/version/") else {"job_id": "1"}
        return type("R", (), {"status_code": 200, "raise_for_status": lambda s: None, "json": lambda s: data})()


def test_a_waiting_order_gets_the_new_bot_and_it_is_looked_for_every_minute(tmp_path):
    (tmp_path / "version.txt").write_text("a" * 40)
    http = NewBot()
    agent = fetch_agent(tmp_path, http, auto_update=True)
    agent.update_checked -= 30
    assert agent.update_due() is False
    agent.update_checked -= 31
    assert agent.loop() == 75 and http.asked_for_jobs == 0


def test_an_update_that_does_not_install_restarts_the_bot_only_every_half_hour(tmp_path):
    import os
    import time

    from laptop_update import TRIED_FILE, update_waiting
    (tmp_path / "version.txt").write_text("a" * 40)
    look = lambda http: update_waiting({"server": "https://s", "token": "t"}, tmp_path, http)  # noqa: E731
    assert look(NewBot()) is True
    assert look(NewBot()) is False      # restarted, still the old version: not again every minute
    newer = NewBot()
    newer.get = lambda url, **k: type("R", (), {"status_code": 200, "raise_for_status": lambda s: None,
                                                "json": lambda s: {"version": "c" * 40}})()
    assert look(newer) is True          # another push is taken at once
    os.utime(tmp_path / TRIED_FILE, (time.time() - 1801,) * 2)
    assert look(newer) is True
    (tmp_path / "version.txt").write_text("c" * 40)
    assert look(newer) is False


def test_a_long_fetch_keeps_telling_the_app_the_laptop_is_on(tmp_path, monkeypatch):
    import threading

    import agent as agent_module

    monkeypatch.setattr(agent_module, "REPORT_IN_SECONDS", 0.01)
    seen = threading.Event()

    class Busy(Http):
        def get(self, url, **k):
            if url.endswith("/status/"):
                seen.set()
            return super().get(url, **k)

        def post(self, url, **k):
            return self.get("done")

    def slow_fetch(marketplace, work, root):
        assert seen.wait(5)  # the app hears from the laptop while the fetch is still going
        path = work / "orders.csv"
        path.write_text("x")
        return path
    a = fetch_agent(tmp_path, Busy())
    a.fetcher = slow_fetch
    job = {"job_id": "1", "marketplace": "reverb", **{f"{k}_url": f"/{k}/" for k in ("status", "progress", "upload", "complete")}}
    assert a.run_fetch(job) == 0
    assert threading.active_count() < 10
