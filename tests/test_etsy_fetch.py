"""Etsy fetch on a fetch laptop: the extension's button and the line next to it, with a stand-in page (no Chrome)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import laptop_setup
from agent import Agent
from core import attention
from core import etsy_portal as ep
from core.own_chrome import CLOSED, Node, View
from core.portal import PortalError

HEADER = "Order ID,Order Date,Ship By Date,Status,Buyer Name,Street Address,City,State,ZIP Code,Country,SKU\n"
EXTENSION = Path(ep.__file__).parents[1] / "etsy-extension"
DONE = "SellerPilot done: 3 open orders saved."
SHIPPED_DONE = "SellerPilot done: 2 recent orders saved."
SHIPPED_READY = "SellerPilot ready: orders of the last 2 days in any status"
ROW = "{},27/12/2026,,{},Test Buyer,12 Main St,Springfield,IL,62704,United States,A1\n"


class Page:
    """Etsy's orders page. ``states``: what each opening shows. ``lines``: the extension's line after the press, one
    per look; the file comes when the line says done. ``shipped``: the same for the Completed tab, which opens after the
    open orders (its state, the button's name, its lines and the orders in its file). ``checks``: Etsy's human check after
    the press, one list per press: is it there, look by look. ``left``: the read under the check saves its file too."""

    def __init__(self, states=("open",), lines=("SellerPilot working: looking for orders", DONE), extension=True,
                 download="etsy-orders-2026-12-23.csv", only_mouse=False, asks=False, header=HEADER, rows="", shipped=None, checks=(), left=False):
        self.states, self.loads, self.lines, self.extension = list(states), 0, list(lines), extension
        self.download, self.only_mouse, self.asks, self.header, self.rows = download, only_mouse, asks, header, rows
        self.running, self.presses, self.closed, self.waited, self.front = False, [], False, 0, 0
        self.checks, self.check, self.left, self.all_lines = list(checks), iter(()), left, list(lines)
        self.button, self.completed = "SellerPilot: download open orders", False
        self.shipped = {"state": "open", "button": "SellerPilot: download shipped orders", "lines": [SHIPPED_DONE],
                        "rows": "", "ready": SHIPPED_READY, **(shipped or {})}

    state = property(lambda self: self.shipped["state"] if self.completed else
                     self.states[min(max(self.loads, 1), len(self.states)) - 1])

    def open(self, url):
        self.check, self.lines = iter(()), list(self.shipped["lines"] if self.completed else self.all_lines)
        if url == ep.SHIPPED_URL:
            assert self.presses  # never before the open orders are saved
            self.completed, self.running, self.presses = True, False, []
            self.button, self.lines, self.rows = (self.shipped[k] for k in ("button", "lines", "rows"))
            self.download = "etsy-shipped-orders-2026-12-23.csv"
            return
        assert url == ep.ORDERS_URL and not self.completed
        self.loads, self.running = self.loads + 1, False

    def look(self):
        if self.state == "loading":
            return View(title="Etsy")
        if self.state == "signed out":
            return View("https://www.etsy.com/signin?from_page=x", "Sign in", (Node("button", "Sign in"),))
        if self.state == "google":
            return View("https://accounts.google.com/v3/signin", "Sign in", (Node("text", "Choose an account"),))
        if self.state == "human check" or next(self.check, False):
            return View(ep.ORDERS_URL, "etsy.com", (Node("text", "Verification Required"),))
        nodes = [Node("document", "Orders", ep.ORDERS_URL)] + [Node("text", "Ship to"), Node("button", "More")] * 6
        if self.extension:
            line = self.shipped["ready"] if self.completed else "SellerPilot ready: open orders only"
            if self.running:
                line = self.lines[0]
                if len(self.lines) > 1:
                    self.lines.pop(0)
            nodes += [Node("button", self.button), Node("text", line)]
        return View("etsy.com/your/orders/sold", "Orders", tuple(nodes))

    def press(self, node, mouse=False):
        assert node.name == self.button
        self.presses.append(mouse)
        self.running = self.running or mouse or not self.only_mouse
        if self.checks:
            self.check = iter(self.checks.pop(0))

    def asks_where_to_save(self):
        return self.asks

    def files(self):
        return {}

    def take_download(self, before, wanted, dest_dir, seconds):
        if self.left and seconds == 1:
            self.left = dest_dir / "half.csv"
            self.left.write_text("half")
            return self.left
        if self.download is None or not self.running or "done" not in self.lines[0]:
            return None
        path = dest_dir / self.download
        path.write_text(self.header + self.rows, encoding="utf-8-sig")
        return path if wanted(path) else None

    def wait_for_timeout(self, ms):
        self.waited += ms

    def bring_to_front(self):
        self.front += 1

    def close(self):
        self.closed = True


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    (tmp_path / "agent.json").write_text(json.dumps({"account": "WMS", "chrome_profile": "Default",
                                                     "etsy_chrome_profile": "Profile 2"}))
    monkeypatch.setattr(attention, "wait_minutes", lambda: 1)
    monkeypatch.setattr(attention, "_beep", lambda: None)
    return tmp_path


def fetch(laptop, page):
    try:
        return ep.fetch_etsy_file(laptop / "work", laptop, chrome=lambda root: page)
    finally:
        assert page.closed  # the bot's window never stays behind


def test_presses_the_button_and_takes_the_file(laptop):
    page = Page()
    path, note = fetch(laptop, page)
    assert path.name == "etsy-orders-2026-12-23.csv" and note == ""
    assert (page.loads, page.presses, page.front) == (1, [False], 2)  # the open orders, then the Completed tab


def test_left_out_orders_are_told(laptop):
    _, note = fetch(laptop, Page(lines=[DONE + " Left out 1: 3456789012 (no ZIP code)."]))
    assert note == "Left out 1: 3456789012 (no ZIP code)."


def test_shipped_and_canceled_orders_of_the_last_days_go_in_the_same_file(laptop):
    page = Page(rows=ROW.format("1001", "Open") + ROW.format("1002", "Open"), shipped={
        "rows": ROW.format("1002", "Completed") + ROW.format("1003", "Shipped") + ROW.format("1003", "Shipped")
        + ROW.format("1004", "Canceled") + ROW.format("1005", "Open") + ROW.format("1006", ""),
        "lines": [SHIPPED_DONE + " Left out 1: 3456789016 (no name)."]})
    path, note = fetch(laptop, page)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == HEADER.strip()
    # 1002 was shipped while the open orders were read: it is in the file once.
    assert [(row.split(",")[0], row.split(",")[3]) for row in lines[1:]] == [
        ("1001", "Open"), ("1002", "Open"), ("1003", "Shipped"), ("1003", "Shipped"), ("1004", "Canceled")]
    assert note == "Completed tab: Left out 1: 3456789016 (no name)."
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # the second file does not stay behind


def test_the_extension_before_1_3_0_is_told(laptop):
    path, note = fetch(laptop, Page(shipped={"ready": "SellerPilot ready: shipped orders of the last 2 days",
                                             "rows": ROW.format("1003", "Shipped")}))
    assert "1003," in path.read_text(encoding="utf-8-sig")
    assert note.startswith("Canceled Etsy orders were not read") and "reload arrow of OrderHarvest" in note


FOREVER = [True] * 1000


def test_a_check_while_the_orders_are_read_is_left_to_the_person_and_then_read_from_the_start(laptop):
    """AHJ on 2026-12-31: the check came right after the press, and the bot closed the window at once."""
    told = []
    attention.set_notifier(told.append)
    # Gone for one look, as when Etsy loads the check again after a wrong try, is not done yet.
    page = Page(rows=ROW.format("1001", "Open"), left=True, checks=[[True, True, True, False, True, True, False, False]])
    try:
        path, note = fetch(laptop, page)
    finally:
        attention.set_notifier(None)
    assert "1001," in path.read_text(encoding="utf-8-sig") and note == ""
    assert (page.loads, page.presses) == (2, [False])       # opened and pressed again; then the Completed tab
    assert "check that you are human" in told[0] and "carries on by itself" in told[0] and told[1:] == [""]
    assert not page.left.exists()       # what the read under the check saved: customer addresses never stay


def test_a_check_that_nobody_finishes_or_that_never_ends_fetches_nothing(laptop):
    page = Page(checks=[FOREVER], left=True)
    with pytest.raises(PortalError, match="check that you are human. Nothing was fetched. Click Fetch again and finish it"):
        fetch(laptop, page)
    assert page.loads == 1 and page.waited >= 60_000 and not page.left.exists()
    page = Page(checks=[[True] * 3] * 9)    # finished every time, and it comes again
    with pytest.raises(PortalError, match="check that you are human"):
        fetch(laptop, page)
    assert page.loads == 1 + ep.ASK_TIMES


def test_a_check_on_the_completed_tab_gets_a_short_wait(laptop, monkeypatch):
    monkeypatch.setattr(attention, "wait_minutes", lambda: 15)
    page = Page(rows=ROW.format("1001", "Open"), checks=[[], [True, True, True, False, False]],
                shipped={"rows": ROW.format("1003", "Shipped")})
    path, note = fetch(laptop, page)
    assert "1003," in path.read_text(encoding="utf-8-sig") and note == ""
    page = Page(rows=ROW.format("1001", "Open"), checks=[[], FOREVER])
    path, note = fetch(laptop, page)
    assert "1001," in path.read_text(encoding="utf-8-sig") and "check that you are human" in note
    assert page.waited <= ep.SHIPPED_WAIT_MINUTES * 60_000 + 10_000


@pytest.mark.parametrize("shipped, says", [
    ({"state": "signed out"}, "Etsy is signed out"),
    ({"state": "human check"}, "check that you are human"),
    ({"button": "SellerPilot: download open orders"}, "reload arrow of OrderHarvest"),  # the extension before 1.2.0
    ({"button": "Something else"}, "the Completed tab did not open"),
    ({"lines": ["SellerPilot problem: Chrome did not save the file."]}, "were not read this time."),
    ({"lines": ["SellerPilot working: reading order 2 of 9 on page 1"]}, "were not read this time."),
])
def test_open_orders_are_sent_when_the_shipped_ones_cannot_be_read(laptop, shipped, says):
    told = []
    attention.set_notifier(told.append)
    try:
        path, note = fetch(laptop, Page(rows=ROW.format("1001", "Open"), shipped=shipped))
    finally:
        attention.set_notifier(None)
    assert "1001,27/12/2026" in path.read_text(encoding="utf-8-sig")
    assert note.startswith("Etsy orders of the last 2 days that are shipped or canceled were not read this time")
    assert says in note
    assert any(told) == ("state" in shipped)    # a person is called for a sign-in or a check only
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_a_button_that_only_takes_the_mouse(laptop):
    page = Page(only_mouse=True)
    assert fetch(laptop, page) and page.presses == [False, True] and page.completed
    never = Page(lines=["SellerPilot ready: open orders only"])
    with pytest.raises(PortalError, match="did not start"):
        fetch(laptop, never)


@pytest.mark.parametrize("lines, says", [
    (["SellerPilot problem: open the New orders tab first."], "open the New orders tab first"),
    (["SellerPilot working: page 1 read", "SellerPilot ready: open orders only"], "loaded again"),
    (["SellerPilot working: reading order 2 of 9 on page 1"], "stopped answering .reading order 2 of 9"),
])
def test_nothing_is_fetched_when_the_extension_stops(laptop, lines, says):
    with pytest.raises(PortalError, match=says):
        fetch(laptop, Page(lines=lines))


def test_no_file_or_another_file(laptop):
    with pytest.raises(PortalError, match="no file came"):
        fetch(laptop, Page(download=None))
    with pytest.raises(PortalError, match="no file came"):
        fetch(laptop, Page(header="Order ID,SKU,Buyer Name,Order Source\n"))


def test_sign_in_and_human_check_are_left_to_the_person(laptop):
    told = []
    attention.set_notifier(told.append)
    try:
        for state, says in (("signed out", "Etsy is signed out"), ("google", "Etsy is signed out"),
                            ("human check", "check that you are human")):
            page = Page(states=[state])
            with pytest.raises(PortalError, match=says):
                fetch(laptop, page)
            assert page.presses == [] and any(says in t for t in told)
    finally:
        attention.set_notifier(None)


def test_missing_extension_says_what_to_do(laptop):
    page = Page(extension=False)
    with pytest.raises(PortalError, match="Load unpacked"):
        fetch(laptop, page)
    assert page.loads == 2 and page.presses == []


def test_chrome_that_asks_where_to_save_is_said_before_the_press(laptop):
    page = Page(asks=True)
    with pytest.raises(PortalError, match="asks where to save"):
        fetch(laptop, page)
    assert page.presses == []


def test_etsy_not_set_up_on_this_laptop(tmp_path):
    (tmp_path / "agent.json").write_text(json.dumps({"account": "WMS", "chrome_profile": "Default"}))
    with pytest.raises(PortalError, match="Run the setup file again"):
        ep.etsy_chrome(tmp_path)


def test_the_note_goes_to_the_app_with_the_file(tmp_path):
    sent = []

    class Http:
        def post(self, url, headers=None, data=None, files=None, timeout=None):
            sent.append((url, data))
            body = {"message": "Etsy orders file: 2 order(s)."}
            return type("R", (), {"status_code": 200, "json": lambda s: body, "raise_for_status": lambda s: None})()

        def get(self, url, headers=None, params=None, timeout=None):
            return type("R", (), {"status_code": 200, "json": lambda s: {"status": "running"}})()

    def fetcher(marketplace, dest_dir, root):
        path = Path(dest_dir) / "etsy-orders.csv"
        path.write_text(HEADER)
        return path, "Left out 1: 3456789012 (no SKU)."

    agent = Agent({"server": "https://app.example", "token": "t", "fetch_only": True}, root=tmp_path, http=Http(),
                  fetcher=fetcher)
    job = {"job_id": "j1", "marketplace": "etsy", "upload_url": "/up", "complete_url": "/done", "progress_url": "/p",
           "status_url": "/s"}
    assert agent.run_fetch(job) == 0
    assert ("https://app.example/up", {"note": "Left out 1: 3456789012 (no SKU)."}) in sent
    assert not (tmp_path / "work" / "j1" / "etsy-orders.csv").exists()  # customer addresses never stay


# ---------------------------------------------------------------- setup

def test_etsy_has_its_own_profile(tmp_path):
    src = tmp_path / "User Data"
    for name in ("Default", "Profile 2"):
        (src / name).mkdir(parents=True)
    (src / "Local State").write_text(json.dumps({"profile": {"info_cache": {
        "Default": {"name": "Your Chrome"}, "Profile 2": {"name": "etsy"}}}}))
    env = {"SPH_SERVER": "https://app.example", "SPH_TOKEN": "tok", "SPH_ACCOUNT": "WMS"}
    laptop_setup.configure(tmp_path, env)
    laptop_setup.use_profile("Default", tmp_path, src)
    laptop_setup.use_etsy_profile("Profile 2", tmp_path, src)
    cfg = laptop_setup.configure(tmp_path, env)  # the setup file run again keeps both
    assert (cfg["chrome_profile"], cfg["etsy_chrome_profile"], cfg["etsy_chrome_profile_name"]) == (
        "Default", "Profile 2", "etsy")
    with pytest.raises(SystemExit):
        laptop_setup.use_etsy_profile("Profile 9", tmp_path, src)
    laptop_setup.use_etsy_profile("", tmp_path, src)
    assert "etsy_chrome_profile" not in laptop_setup.read_config(tmp_path)
    laptop_setup.use_etsy_profile("Profile 2", tmp_path, src)
    assert "etsy_chrome_profile" not in laptop_setup.configure(tmp_path, {**env, "SPH_ACCOUNT": "ZAK"})


@pytest.mark.parametrize("page, code, says", [
    (Page(), 0, "the orders extension is there"),
    (Page(extension=False), laptop_setup.NO_EXTENSION, "Load unpacked"),
    (Page(states=["signed out"]), 1, "not signed in within 1 minutes"),
    (Page(states=["signed out", "open"]), 1, "Etsy is signed out"),
])
def test_setup_check(laptop, page, code, says):
    said = []
    assert laptop_setup.etsy_check(laptop, lambda root: page, said.append, minutes=1) == code
    assert page.closed and any(says in s for s in said)


def test_setup_script_uses_the_same_codes():
    text = (EXTENSION.parent / "setup" / "setup.ps1").read_text(encoding="ascii")
    assert "$python -u laptop_setup.py etsy-check" in text and f"$result -eq {laptop_setup.NO_EXTENSION}" in text
    assert re.search(r"Join-Path \$app 'etsy-extension'", text)


# ---------------------------------------------------------------- the extension

def test_extension_and_bot_use_the_same_words():
    js = (EXTENSION / "page-button.js").read_text(encoding="utf-8")
    assert ep.BUTTON.match(re.search(r"const BUTTON = '(.+)';", js)[1])
    assert ep.SHIPPED_BUTTON.match(re.search(r"const SHIPPED_BUTTON = '(.+)';", js)[1])
    assert "const SHIPPED_DAYS = 2;" in js  # the web app takes the same days (FETCH_SHIPPED_DAYS)
    assert f"days {ep.ANY_STATUS}`" in js
    assert "if (row.status === 'Open') row.status = 'Completed'" in js  # nothing from the Completed tab can be bought
    name = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))["name"]
    assert name.startswith("OrderHarvest") and "OrderHarvest" in ep.RELOAD
    states = set(re.findall(r"say\('(\w+)'", js))
    assert states == {"ready", "working", "done", "problem"}
    assert all(ep.LINE.match(f"SellerPilot {s}: x") for s in states)
    assert "Left out" in js
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    for name in manifest["content_scripts"][0]["js"] + [manifest["background"]["service_worker"]]:
        assert (EXTENSION / name).is_file()
    assert all(url.startswith("https://www.etsy.com/your/orders") for url in (ep.ORDERS_URL, ep.SHIPPED_URL))
    assert "saveAs: false" in (EXTENSION / "background.js").read_text(encoding="utf-8")


NODE = r"""
const fs = require('fs');
const [file, content] = ['orders-file.js', 'content.js'].map((n) => fs.readFileSync(process.argv[1] + '/' + n, 'utf8'));
const at = (n) => content.indexOf('  function ' + n + '(');
const cut = (a, b) => content.slice(at(a), at(b));
const rx = (content.match(/^\s*const [A-Z_]+ = \/.*\/[a-z]*;$/gm) || []).join('\n');
const parse = new Function(rx + '\n' + cut('isEmailLike', 'isAvatarOrNonItemMedia') +
  cut('sanitizeBuyerName', 'resolveRelativeDate') + cut('isAddressHeading', 'getAddressBlockLines') +
  ';return parseAddressLines')();
const { completeOrders } = new Function(file + ';return { completeOrders }')();
const row = (id, over) => ({ orderId: id, buyerName: 'Test Buyer', shipAddressLine1: '12 Main St', shipCity: 'Springfield',
  shipState: 'IL', shipZip: '62704', shipCountry: '', sku: 'A1', itemTitle: 'Stand', quantity: 1, itemPrice: 5, ...over });
const addr = (lines) => { const a = parse(['Test Buyer', ...lines], 'Test Buyer'); return [a.line1, a.city, a.state, a.zip, a.country]; };
console.log(JSON.stringify({
  addresses: [
    addr(['12 Main St', 'Springfield, IL 62704', 'United States']), addr(['12 Main St', 'Springfield, IL 62704']),
    addr(['12 Main St', 'Apt 4', 'Springfield, IL 62704', 'United States']), addr(['12 Main St', 'Apt 4', 'Springfield, IL 62704']),
    addr(['12 Main St', 'Apt 4', 'Springfield, IL 62704-1234']),
    addr(['12 Main St', 'Springfield, IL 62704', 'United States', 'Keyboard stand']),
    addr(['12 Main St', 'Springfield, IL 62704', 'Keyboard stand'])],
  orders: completeOrders([row('1'), row('2'), row('2', { sku: '' }), row('3', { shipZip: '' }), row('4', { shipState: '' }),
    row('5', { shipCountry: 'Canada', shipState: 'ON', shipZip: 'K1A 0B1' }), row('6', { itemPrice: 0 }), row('7', { shipCity: '' }),
    row('8', { buyerName: 'Unknown Buyer' })]),
}));
"""


DATES = r"""
const fs = require('fs');
const [file, content] = ['orders-file.js', 'content.js'].map((n) => fs.readFileSync(process.argv[1] + '/' + n, 'utf8'));
const cut = content.slice(content.indexOf('  function resolveRelativeDate('), content.indexOf('  function normalizeDateRange('));
const press = content.match(/const NEVER_PRESS = (.*);/)[1];
const RealDate = Date;
const on = (today) => {
  class Day extends RealDate { constructor(...a) { a.length ? super(...a) : super(today + 'T12:00:00'); } }
  const iso = new Function('Date', cut + ';return parseOrderDateToIso')(Day);
  const csv = new Function('Date', file + ';return formatCsvDate')(Day);
  return ['Dec 31', '31 Dec', 'Jan 3', 'Dec 31, 2025'].map((d) => [iso(d), csv(d, 'YYYY-MM-DD')]);
};
console.log(JSON.stringify({ january: on('2027-01-02'), december: on('2026-12-28'),
  never: ['Refund', 'Mark as complete', 'Complete order', 'Buy shipping label', 'Update', 'Cancel', 'Message buyer'].map((t) => eval(press).test(t)),
  may: ['View order', 'Order details', '#3456789012'].map((t) => eval(press).test(t)) }));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node to run the extension's own code")
def test_dates_without_a_year_and_buttons_that_are_never_pressed():
    out = subprocess.run(["node", "-e", DATES, str(EXTENSION)], capture_output=True, text=True, check=True).stdout
    got = json.loads(out)
    assert got["january"] == [["2026-12-31"] * 2, ["2026-12-31"] * 2, ["2027-01-03"] * 2, ["2025-12-31"] * 2]
    assert got["december"] == [["2026-12-31"] * 2, ["2026-12-31"] * 2, ["2027-01-03"] * 2, ["2025-12-31"] * 2]
    assert all(got["never"]) and not any(got["may"])


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node to run the extension's own code")
def test_addresses_and_incomplete_orders():
    out = subprocess.run(["node", "-e", NODE, str(EXTENSION)], capture_output=True, text=True, check=True).stdout
    got = json.loads(out)
    house, flat = ["12 Main St", "Springfield", "IL", "62704"], ["12 Main St, Apt 4", "Springfield", "IL", "62704"]
    assert got["addresses"] == [house + ["United States"], house + [""], flat + ["United States"], flat + [""],
                                flat[:3] + ["62704-1234", ""],
                                house + ["United States"], house + [""]]  # an item's title below is left out
    assert [r["orderId"] for r in got["orders"]["rows"]] == ["1", "5"] and got["orders"]["orders"] == 2
    assert got["orders"]["leftOut"] == ["2 (no SKU)", "3 (no ZIP code)", "4 (no state)", "6 (no price)", "7 (no city)",
                                        "8 (no name)"]


# A page as Etsy lays it out: menu, tabs, search box and the list are in one box, with ``orders`` in the list.
ONE_ORDER = r"""
const fs = require('fs');
const content = fs.readFileSync(process.argv[1] + '/content.js', 'utf8');
const part = (n) => { const a = content.indexOf('  function ' + n + '('); return content.slice(a, content.indexOf('\n  }\n', a) + 4); };
const one = (el, sel) => {
  const m = /^([a-z][a-z0-9]*)?((?:\.[\w-]+)?)((?:\[[^\]]+\])*)$/i.exec(sel.trim());
  if (!m) throw new Error('selector ' + sel);
  if (m[1] && el.tagName !== m[1].toUpperCase()) return false;
  if (m[2] && !(el.at.class || '').split(' ').includes(m[2].slice(1))) return false;
  return (m[3].match(/\[[^\]]+\]/g) || []).every((a) => {
    const [, name, op, value, i] = /^\[([\w-]+)(?:(\*?=)"([^"]*)"( i)?)?\]$/.exec(a);
    let has = el.at[name];
    if (has === undefined) return false;
    if (i) has = has.toLowerCase();
    return !op || (op === '=' ? has === value : has.includes(value));
  });
};
class El {
  constructor(tag, at, kids) {
    Object.assign(this, { tagName: tag.toUpperCase(), at, kids, parentElement: null });
    for (const k of kids) if (k instanceof El) k.parentElement = this;
  }
  get textContent() { return this.kids.map((k) => (k instanceof El ? k.textContent : k)).join(' '); }
  get value() { return this.at.value; }
  getAttribute(n) { return this.at[n] ?? null; }
  matches(s) { return s.split(',').some((x) => one(this, x)); }
  closest(s) { for (let e = this; e; e = e.parentElement) if (e.matches(s)) return e; return null; }
  all() { return this.kids.flatMap((k) => (k instanceof El ? [k, ...k.all()] : [])); }
  querySelectorAll(s) { return this.all().filter((e) => e.matches(s)); }
  querySelector(s) { return this.querySelectorAll(s)[0] || null; }
}
const h = (tag, at, ...kids) => new El(tag, at, kids);
global.NodeFilter = { SHOW_TEXT: 4 };
const page = (ids, tabs) => {
  const row = (id) => h('div', { class: 'row' }, h('button', {}, 'Kay'), h('a', { href: '/your/orders/sold?ref=x&order_id=' + id }, '#' + id),
    h('div', {}, 'Silver Balloons'), h('div', {}, 'SKU A1'), h('div', {}, 'Ordered Dec 27, 2026'));
  const body = h('body', {}, h('div', { class: 'app' },
    h('div', {}, h('button', {}, 'Search'), h('a', { href: '/your/orders/sold?ref=menu' }, 'Orders 1')),
    h('div', {}, tabs, h('div', {}, h('div', { class: 'group' }, h('div', {}, 'Ordered Dec 27, 2026 1', h('button', {}, 'Select all')), ...ids.map(row))))));
  const texts = (e) => e.kids.flatMap((k) => (k instanceof El ? texts(k) : [{ nodeValue: k, parentElement: e }]));
  return { body, querySelectorAll: (s) => body.querySelectorAll(s),
    createTreeWalker: () => { const list = texts(body); return { nextNode: () => list.shift() || null }; } };
};
const { cards, trigger } = new Function('const decodeEntities = (s) => s;' + ['cleanText', 'isUiActionText'].map(part).join('\n') +
  content.slice(content.indexOf('  const AROUND_ORDERS'), content.indexOf('  function hasPageAroundOrders(')) +
  ['hasPageAroundOrders', 'findAllOrderCards', 'findClickableTriggerForCard'].map(part).join('\n') +
  ';return { cards: findAllOrderCards, trigger: findClickableTriggerForCard }')();
const links = h('ul', {}, h('a', { href: '/your/orders/sold/all' }, 'All'), h('a', { href: '/your/orders/sold/new' }, 'New 1'),
  h('a', { href: '/your/orders/sold/completed' }, 'Completed'));
const buttons = h('ul', {}, h('button', {}, 'All'), h('button', {}, 'New 1'), h('button', {}, 'Completed'));
const search = h('div', {}, h('input', { type: 'text', placeholder: 'Search' }));
const see = (ids, tabs) => cards(page(ids, tabs)).map(({ orderId, card }) => {
  const press = trigger(card, orderId);
  return [orderId, /Silver Balloons/.test(card.textContent), /Completed|Search|Orders 1/.test(card.textContent), press.textContent];
});
console.log(JSON.stringify({ links: see(['4200000001'], links), buttons: see(['4200000001'], buttons), search: see(['4200000001'], search),
  two: see(['4200000001', '4200000002'], links), none: see([], links) }));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node to run the extension's own code")
def test_the_only_order_on_the_page_is_not_the_whole_page():
    """2026-12-28: with one order Etsy's menu counted as part of it. "Search" was pressed and the order was not saved."""
    out = json.loads(subprocess.run(["node", "-e", ONE_ORDER, str(EXTENSION)], capture_output=True, text=True, check=True).stdout)
    one = [["4200000001", True, False, "#4200000001"]]  # has its product, nothing of the menu; its own link is pressed
    assert out == {"links": one, "buttons": one, "search": one, "none": [],
                   "two": one + [["4200000002", True, False, "#4200000002"]]}
    js = (EXTENSION / "page-button.js").read_text(encoding="utf-8")
    assert "Etsy shows ${shown} new order" in js


@pytest.mark.parametrize("line, note", [
    (" Etsy shows 3 new orders, but only 2 could be read.", "Etsy shows 3 new orders, but only 2 could be read."),
    (" Left out 1: 42 (no SKU). Etsy shows 3 new orders, but only 2 could be read.",
     "Left out 1: 42 (no SKU). Etsy shows 3 new orders, but only 2 could be read."),
])
def test_a_new_order_that_was_not_read_is_told(laptop, line, note):
    assert fetch(laptop, Page(lines=[DONE + line]))[1] == note
