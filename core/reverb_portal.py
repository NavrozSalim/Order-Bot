"""Fetch on a fetch laptop: download the shop's orders file from Reverb, as a person does it.

Orders page (https://reverb.com/my/selling/orders) -> Export -> Orders -> Download Export.

The laptop's own Chrome profile must be signed in to the shop. This code never types a password and never solves a
captcha: on a sign-in page or a "are you human" page it beeps, tells the web app, and waits for the person at the
laptop. On Reverb's "please wait, return in a couple minutes" page it waits those minutes first.
"""
import json
import re
import time
from pathlib import Path

from .attention import notify, wait_for_human
from .browser import ROOT, Account, BrowserSession
from .portal import PortalError

ORDERS_URL = "https://reverb.com/my/selling/orders"
SIGN_IN_PARTS = ("/signin", "/sign_in", "/sign-in", "/login", "/signup")
READY_SECONDS = 45          # the orders page builds itself after loading
DOWNLOAD_SECONDS = 180      # Reverb prepares the file after the click
PLEASE_WAIT_SECONDS = 180   # what Reverb asks for ("a couple minutes")
PLEASE_WAIT_TRIES = 2
SHOP_FILE = "shop.json"

EXPORT = re.compile(r"^\s*Export\s*$", re.I)
ORDERS = re.compile(r"^\s*Orders\s*$", re.I)
DOWNLOAD = re.compile(r"^\s*Download Export\s*$", re.I)

# The shop's own link in the page header or menu: /shop/<name>. Only an answer when there is exactly one.
_SHOP_JS = """() => {
  const names = new Set();
  for (const a of document.querySelectorAll("header a[href*='/shop/'], nav a[href*='/shop/']")) {
    const m = new URL(a.href, location.href).pathname.match(/^\\/shop\\/([^\\/]+)\\/?$/);
    if (m) names.add(m[1].toLowerCase());
  }
  return names.size === 1 ? [...names][0] : '';
}"""


def laptop_config(root=ROOT):
    try:
        data = json.loads((Path(root) / "agent.json").read_text(encoding="utf-8-sig"))
    except Exception:
        data = {}
    return data if isinstance(data, dict) else {}


def reverb_account(root=ROOT):
    cfg = laptop_config(root)
    profile = str(cfg.get("chrome_profile") or "").strip()
    if not profile:
        raise PortalError("No Chrome profile is chosen on this laptop. Run the setup file again and pick the profile.")
    # debug_port 0: always the bot's own Chrome, never another Chrome that happens to be open.
    return Account(name="Reverb", vendor="portal", region="", chrome_profile=profile, debug_port=0,
                   chrome_path=str(cfg.get("chrome_path") or ""))


def _text(page):
    try:
        return page.inner_text("body", timeout=5000) or ""
    except Exception:
        return ""


def page_state(page):
    """'signed out', 'please wait', 'human check' or 'open' for the page shown now."""
    url = (page.url or "").lower().split("?")[0]
    if any(p in url for p in SIGN_IN_PARTS):
        return "signed out"
    text = _text(page)
    if re.search(r"return to the site in a couple (?:of )?minutes", text, re.I):
        return "please wait"
    try:
        title = page.title() or ""
    except Exception:
        title = ""
    if re.search(r"are you human|i['’]m not a robot|verify you are human", text, re.I) \
            or re.search(r"just a moment|are you human", title, re.I):
        return "human check"
    return "open"


PROBLEMS = {
    "signed out": "Sign-in needed: Reverb is signed out",
    "human check": "Reverb asks 'are you human'",
    "please wait": "Reverb keeps saying 'please wait'",
}


def _first_visible(locators):
    for loc in locators:
        try:
            for i in range(min(loc.count(), 5)):
                if loc.nth(i).is_visible():
                    return loc.nth(i)
        except Exception:
            continue
    return None


def export_button(page):
    return _first_visible([page.get_by_role("button", name=EXPORT), page.get_by_role("link", name=EXPORT),
                           page.locator("button, summary, a, [role=button]").filter(has_text=EXPORT)])


def download_button(page):
    return _first_visible([page.get_by_role("button", name=DOWNLOAD), page.get_by_role("link", name=DOWNLOAD),
                           page.locator("button, a, [role=button]").filter(has_text=DOWNLOAD),
                           page.locator("input[type=submit][value='Download Export' i]")])


def _wait_for(page, find, seconds):
    """The element, or None after ``seconds``. Stops early when Reverb shows a sign-in or human check page."""
    for _ in range(max(1, int(seconds))):
        found = find(page)
        if found is not None or page_state(page) != "open":
            return found
        page.wait_for_timeout(1000)
    return None


def open_orders_page(page):
    """Open the orders page and return its Export button. Waits for the person when Reverb asks for one."""
    waited = asked = reloads = 0
    page.goto(ORDERS_URL, wait_until="domcontentloaded")
    while True:
        button = _wait_for(page, export_button, READY_SECONDS)
        state = page_state(page)
        if state == "open":
            if button is not None:
                return button
            if reloads:
                raise PortalError("The Export button was not found on the Reverb orders page. "
                                  f"The page shown was {page.url.split('?')[0]}.")
            reloads += 1
        elif state == "please wait" and waited < PLEASE_WAIT_TRIES:
            waited += 1
            notify(f"Reverb says 'please wait'. The bot tries again by itself in {PLEASE_WAIT_SECONDS // 60} minutes")
            page.wait_for_timeout(PLEASE_WAIT_SECONDS * 1000)
            notify("")
        else:
            asked += 1
            problem = PROBLEMS[state]
            if asked > 3 or not wait_for_human(page, problem, lambda: page_state(page) != "open"):
                raise PortalError(f"{problem}. Nothing was fetched. Open 'Reverb sign-in' on the laptop's desktop, "
                                  "finish it there, close that window, then click Fetch again.")
        page.goto(ORDERS_URL, wait_until="domcontentloaded")


def choose_orders(page):
    """Tick 'Orders' in the Export box (it is ticked already unless someone changed it)."""
    radio = page.get_by_role("radio", name=ORDERS)
    try:
        if radio.count() == 0 or radio.first.is_checked():
            return
        radio.first.check(timeout=5000)
    except Exception:
        try:  # a drawn radio: its label takes the click
            page.locator("label").filter(has_text=ORDERS).first.click(timeout=5000)
        except Exception:
            pass
    if not radio.first.is_checked():
        raise PortalError("'Orders' could not be ticked in Reverb's Export box. Nothing was fetched.")


def download_export(page, export, dest_dir):
    """Export -> Orders -> Download Export. The download may start on this page or on a new tab."""
    downloads = []

    def watch(p):
        p.on("download", downloads.append)

    watch(page)
    page.context.on("page", watch)
    export.click()
    button = _wait_for(page, download_button, 8)
    if button is None and page_state(page) == "open":
        again = export_button(page)
        if again is not None:
            again.click()
        button = _wait_for(page, download_button, 8)
    if button is None:
        raise PortalError("'Download Export' did not show after clicking Export on Reverb. Nothing was fetched.")
    choose_orders(page)
    button.click()
    for _ in range(DOWNLOAD_SECONDS):
        if downloads:
            break
        page.wait_for_timeout(1000)
    if not downloads:
        raise PortalError(f"Reverb did not start the download within {DOWNLOAD_SECONDS // 60} minutes. Click Fetch again.")
    download = downloads[0]
    problem = download.failure()
    if problem:
        raise PortalError(f"Reverb's download stopped: {problem}. Click Fetch again.")
    name = Path(download.suggested_filename or "reverb-orders.csv").name
    if not name.lower().endswith((".csv", ".xlsx")):
        name += ".csv"
    target = Path(dest_dir) / name
    download.save_as(str(target))
    return target


def read_shop(page):
    """The signed-in shop's name in Reverb's address (reverb.com/shop/<name>), or '' when the page does not show it."""
    try:
        return str(page.evaluate(_SHOP_JS) or "").strip()[:80]
    except Exception:
        return ""


def saved_shop(root=ROOT):
    try:
        return str(json.loads((Path(root) / SHOP_FILE).read_text(encoding="utf-8")).get("reverb") or "")
    except Exception:
        return ""


def save_shop(shop, root=ROOT):
    (Path(root) / SHOP_FILE).write_text(json.dumps({"reverb": shop}), encoding="utf-8")


def check_shop(page, root=ROOT):
    """Stop when another shop is signed in than the one this laptop was set up with. The web app also checks the
    file's order numbers against the owner's other stores, for a page that does not show the shop."""
    shop, known = read_shop(page), saved_shop(root)
    if not shop:
        print("[reverb] the page does not show the shop's name; the app checks the order numbers instead", flush=True)
    elif not known:
        save_shop(shop, root)
        print(f"[reverb] this laptop fetches the shop {shop}", flush=True)
    elif shop != known:
        raise PortalError(f"Wrong shop: Chrome is signed in to '{shop}' on Reverb, this laptop is set up for "
                          f"'{known}'. Nothing was fetched. Sign in to the right shop, or run the setup file again.")


def fetch_reverb_file(dest_dir, root=ROOT, session_factory=BrowserSession):
    """Open Reverb in the laptop's profile and download the orders file. Returns the saved file's path."""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with session_factory(reverb_account(root)) as session:
        page = session.new_page()
        try:
            export = open_orders_page(page)
            check_shop(page, root)
            path = download_export(page, export, dest_dir)
        except PortalError:
            raise
        except Exception as e:
            raise PortalError(f"The Reverb fetch stopped: {type(e).__name__}: {' '.join(str(e).split())[:250]}") from None
        finally:
            try:
                page.close()
            except Exception:
                pass
    print(f"[reverb] orders file downloaded in {int(time.monotonic() - started)} s", flush=True)
    return path
