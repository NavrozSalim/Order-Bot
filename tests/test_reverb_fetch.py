"""Reverb fetch on a fetch laptop: Export -> Orders -> Download Export, with a stand-in page (no Chrome)."""
import json

import pytest

from agent import Agent
from core import attention
from core import reverb_portal as rp
from core.portal import PortalError


class Loc:
    """A few elements of the stand-in page."""

    def __init__(self, page, items):
        self.page, self.items = page, items

    def filter(self, has_text):
        return Loc(self.page, [i for i in self.items if has_text.search(i["text"])])

    def count(self):
        return len(self.items)

    def nth(self, i):
        return Loc(self.page, [self.items[i]])

    @property
    def first(self):
        return self.nth(0)

    def is_visible(self):
        return self.items[0].get("visible", True)

    def is_checked(self):
        return self.page.radio[self.items[0]["text"]]  # live, as on a real page

    def check(self, **k):
        self.page.tick(self.items[0]["text"])

    def click(self, **k):
        self.page.clicked(self.items[0]["text"])


class Download:
    def __init__(self, name="orders.csv", problem=None):
        self.suggested_filename, self.problem = name, problem

    def failure(self):
        return self.problem

    def save_as(self, path):
        with open(path, "w") as fh:
            fh.write("Order ID,SKU\n")


class Page:
    """Reverb's orders page. ``states``: what each loading of the page shows."""

    def __init__(self, states=("open",), shop="wms-music", orders_ticked=True, download=None, new_tab=False,
                 no_export=False):
        self.states, self.loads, self.shop = list(states), 0, shop
        self.box_open, self.clicks, self.new_tab, self.no_export = False, [], new_tab, no_export
        self.radio = {"Orders": orders_ticked, "Payments & Refunds": not orders_ticked}
        self.download = download or Download()
        self.handlers, self.context, self.closed, self.waited = {}, self, False, 0

    state = property(lambda self: self.states[min(max(self.loads, 1), len(self.states)) - 1])
    url = property(lambda self: "https://reverb.com/signin?x=1" if self.state == "signed out" else rp.ORDERS_URL)

    def goto(self, url, **k):
        self.loads += 1

    def on(self, event, fn):
        self.handlers[event] = fn

    def title(self):
        return ""

    def inner_text(self, sel, **k):
        return {"please wait": "Are you human? Please wait. Return to the site in a couple minutes.",
                "human check": "Are you human?"}.get(self.state, "342 Orders")

    def wait_for_timeout(self, ms):
        self.waited += ms

    def evaluate(self, js):
        return self.shop

    def _buttons(self):
        out = []
        if self.state == "open" and not self.no_export:
            out.append({"text": " Export ", "kind": "button"})
            if self.box_open:
                out.append({"text": "Download Export", "kind": "button"})
        return out

    def get_by_role(self, role, name):
        if role == "radio":
            items = [{"text": t} for t in self.radio] if self.box_open else []
        else:
            items = [b for b in self._buttons() if b["kind"] == role]
        return Loc(self, [i for i in items if name.search(i["text"])])

    def locator(self, sel):
        return Loc(self, [] if sel.startswith("input") or sel == "label" else self._buttons())

    def tick(self, text):
        self.radio = {t: t == text for t in self.radio}

    def clicked(self, text):
        self.clicks.append(text.strip())
        if text.strip() == "Export":
            self.box_open = not self.box_open
        elif self.new_tab:
            tab = Page()
            self.handlers["page"](tab)
            tab.handlers["download"](self.download)
        elif self.download != "none":
            self.handlers["download"](self.download)

    def bring_to_front(self):
        pass

    def close(self):
        self.closed = True


class Session:
    def __init__(self, page):
        self.page = page

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def new_page(self):
        return self.page

    def save_cookies(self):
        return 1


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    (tmp_path / "agent.json").write_text(json.dumps({"account": "WMS", "chrome_profile": "Profile 4"}))
    monkeypatch.setattr(attention, "wait_minutes", lambda: 1)
    monkeypatch.setattr(attention, "_beep", lambda: None)
    return tmp_path


def fetch(laptop, page):
    return rp.fetch_reverb_file(laptop / "work", laptop, session_factory=lambda account: Session(page))


def test_export_orders_download(laptop):
    page = Page()
    path = fetch(laptop, page)
    assert path == laptop / "work" / "orders.csv" and path.exists()
    assert page.clicks == ["Export", "Download Export"] and page.closed
    assert rp.saved_shop(laptop) == "wms-music"  # the first fetch remembers the shop


def test_payments_and_refunds_ticked_is_changed_to_orders(laptop):
    page = Page(orders_ticked=False)
    fetch(laptop, page)
    assert page.radio == {"Orders": True, "Payments & Refunds": False}


def test_download_on_a_new_tab_and_a_name_without_ending(laptop):
    assert fetch(laptop, Page(new_tab=True, download=Download("export"))).name == "export.csv"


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


def test_sign_in_page_waits_for_the_person_and_tells_the_app(laptop):
    said = []
    attention.set_notifier(said.append)

    class SignsIn(Page):
        def wait_for_timeout(self, ms):
            super().wait_for_timeout(ms)
            if self.waited > 20000 and self.states[0] == "signed out":
                self.states = ["open"]
    try:
        assert fetch(laptop, SignsIn(states=["signed out"])).exists()
    finally:
        attention.set_notifier(None)
    assert "Sign-in needed" in said[0] and said[-1] == ""


def test_nobody_signs_in(laptop):
    with pytest.raises(PortalError, match="signed out.*Reverb sign-in"):
        fetch(laptop, Page(states=["signed out"]))


def test_please_wait_page_is_given_its_minutes(laptop):
    page = Page(states=["please wait", "open"])
    assert fetch(laptop, page).exists()
    assert page.waited >= rp.PLEASE_WAIT_SECONDS * 1000 and page.loads == 2


def test_human_check_is_left_to_the_person(laptop):
    page = Page(states=["human check"])
    with pytest.raises(PortalError, match="are you human"):
        fetch(laptop, page)
    assert page.clicks == []


def test_no_export_button_and_no_download(laptop):
    with pytest.raises(PortalError, match="Export button was not found"):
        fetch(laptop, Page(no_export=True))
    with pytest.raises(PortalError, match="did not start the download"):
        fetch(laptop, Page(download="none"))
    with pytest.raises(PortalError, match="download stopped"):
        fetch(laptop, Page(download=Download(problem="canceled")))


def test_no_profile_chosen(tmp_path):
    with pytest.raises(PortalError, match="No Chrome profile"):
        rp.reverb_account(tmp_path)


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
