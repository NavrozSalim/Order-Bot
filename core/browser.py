"""Purchase accounts and the Chrome session.

The bot never logs in, never types a card number and has no stealth or proxy code. Each account (and each
seller portal) has its own Chrome profile folder that the operator signed in to once. The session starts
Chrome on that folder; when a Chrome is already open on the account's debug port it attaches to it instead.
"""
import json
import zlib
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .errors import AccountError, BrowserStartError

ROOT = Path(__file__).resolve().parent.parent
BASE_PORT = 9222


@dataclass
class Account:
    name: str
    vendor: str
    region: str
    chrome_profile: str
    email: str = ""
    user_data_dir: str = ""
    debug_port: int = BASE_PORT
    chrome_path: str = ""
    profile_directory: str = ""   # optional sub-profile inside user_data_dir, e.g. "Profile 4"

    def profile_dir(self):
        return Path(self.user_data_dir) if self.user_data_dir else ROOT / "chrome-profiles" / self.chrome_profile


def load_accounts(path):
    path = Path(path)
    if not path.exists():
        raise AccountError(f"{path.name} not found. Copy accounts.example.json to accounts.json and fill it in.")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    accounts, seen, i = [], set(), 0
    for region, vendors in data.items():
        for vendor, items in vendors.items():
            for it in items:
                name = it.get("name", "").strip()
                if not name or name in seen:
                    raise AccountError(f"account name missing or duplicated: {name!r}")
                seen.add(name)
                accounts.append(Account(
                    name=name, vendor=vendor, region=region, chrome_profile=it.get("chrome_profile", ""),
                    email=it.get("email", ""), user_data_dir=it.get("user_data_dir", ""),
                    debug_port=int(it.get("debug_port", BASE_PORT + i)), chrome_path=it.get("chrome_path", ""),
                    profile_directory=it.get("profile_directory", "")))
                i += 1
    return accounts


def find_account(accounts, name, region):
    for a in accounts:
        if a.name == name:
            if a.region != region.key:
                raise AccountError(f"account {name!r} belongs to the {a.region.upper()} bot")
            if a.vendor not in region.vendors:
                raise AccountError(f"account {name!r} has vendor {a.vendor!r}, not allowed in this region")
            if not a.chrome_profile and not a.user_data_dir:
                raise AccountError(f"account {name!r} has no chrome_profile")
            return a
    raise AccountError(f"no account named {name!r} in accounts.json")


def _chrome_exe(account):
    cands = [account.chrome_path, os.environ.get("CHROME_PATH", ""), shutil.which("chrome") or "",
             r"C:\Program Files\Google\Chrome\Application\chrome.exe",
             r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
             # Installed for one Windows user only (no administrator).
             os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe")]
    for c in cands:
        if c and Path(c).exists():
            return c
    raise BrowserStartError("Chrome not found; set chrome_path on the account or CHROME_PATH")


def profile_port(account):
    """The debugging port `open_chrome.py` uses for this profile: the same number every time, from the folder name.
    The bot attaches to a Chrome open on it (so it can use a Chrome you started yourself)."""
    return 9400 + zlib.crc32(account.profile_dir().name.lower().encode()) % 500


def _port_up(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1.5).read()
        return True
    except Exception:
        return False


def short_error(e, limit=220):
    """One clean line for an exception: Playwright's multi-line "Call log:" is cut off, whitespace is collapsed."""
    text = " ".join(str(e).split())
    text = text.split(" Call log:")[0].strip()
    return text[:limit]


def chrome_on_profile(folder):
    """How many Chrome processes are running on this profile folder (0 when none, or when it cannot be told).

    Only counts; nothing is closed. Used to tell the operator whether another Chrome is holding the profile.
    """
    if sys.platform != "win32":
        return 0
    wanted = str(folder).replace("'", "''")
    script = ("(Get-CimInstance Win32_Process -Filter \"Name='chrome.exe'\" | "
              f"Where-Object {{ $_.CommandLine -like '*{wanted}*' }} | Measure-Object).Count")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                             timeout=20).stdout.strip()
        return int(out or 0)
    except Exception:
        return 0


LAUNCH_TRIES = 2
LAUNCH_RETRY_WAIT = 6  # seconds: a Chrome from the run before may still be shutting down


def keep_session_cookies(account):
    """Make the bot's profile "Continue where you left off" so Chrome keeps session cookies.

    Some shops (Costway) sign in with a cookie that has no expiry date; Chrome drops it when the window
    closes unless the profile restores the last session. Only touches the bot's own profile folders.
    """
    prefs = account.profile_dir() / (account.profile_directory or "Default") / "Preferences"
    try:
        data = json.loads(prefs.read_text(encoding="utf-8-sig")) if prefs.exists() else {}
    except Exception:
        return  # unreadable Preferences: leave Chrome's file alone
    session = data.setdefault("session", {})
    autofill = data.setdefault("autofill", {})
    if session.get("restore_on_startup") == 1 and autofill.get("profile_enabled") is False:
        return
    session["restore_on_startup"] = 1
    autofill["profile_enabled"] = False  # no "Save address?" bubble over a shop's address form
    prefs.parent.mkdir(parents=True, exist_ok=True)
    prefs.write_text(json.dumps(data), encoding="utf-8")


SESSION_FILE = "orderbot-session-cookies.json"
SESSION_DAYS = 14
_COOKIE_KEYS = ("name", "value", "domain", "path", "httpOnly", "secure", "sameSite")


def save_session_cookies(context, folder):
    """Keep the shop sign-ins that Chrome would forget on closing.

    Many shops (eBay without "stay signed in", Costway, ...) log in with a cookie that has no expiry date. Chrome
    drops those when it closes, so the account looked signed out on the next run. They are written to a file in the
    bot's own profile folder and put back (with an expiry) the next time Chrome starts. The file holds live sign-in
    cookies: keep chrome-profiles/ private (it is git-ignored) and delete the file to sign the bot out.
    Returns how many cookies were saved.
    All cookies are kept (also dated ones: Chrome may not write those to disk when its window is closed suddenly).
    New cookies are merged into the file, so a signed-out run never wipes an earlier sign-in.
    """
    try:
        live = context.cookies()
    except Exception:
        return 0
    try:
        path = Path(folder) / SESSION_FILE
        try:
            old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        except Exception:
            old = []
        now = time.time()
        merged = {}
        for c in old + [{k: c[k] for k in _COOKIE_KEYS + ("expires",) if k in c} for c in live]:
            exp = c.get("expires", -1)
            if exp not in (-1, None) and exp < now:
                continue
            merged[(c.get("name"), c.get("domain"), c.get("path"))] = c
        keep = list(merged.values())
        path.write_text(json.dumps(keep), encoding="utf-8")
        return len(keep)
    except Exception:
        return 0


def restore_session_cookies(context, folder):
    """Put the cookies saved by save_session_cookies back. Session cookies get SESSION_DAYS. Returns how many."""
    path = Path(folder) / SESSION_FILE
    try:
        cookies = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        if not cookies:
            return 0
        now = time.time()
        default = int(now) + SESSION_DAYS * 86400
        out = []
        for c in cookies:
            exp = c.get("expires", -1)
            if exp in (-1, None):
                exp = default
            elif exp < now:
                continue
            out.append({**c, "expires": exp})
        n = 0
        for c in out:  # one at a time: one bad cookie must not drop the rest
            try:
                context.add_cookies([c])
                n += 1
            except Exception:
                pass
        return n
    except Exception:
        return 0


_FOLDERS = {}


def save_cookies_now(context):
    """Save the sign-ins of a Chrome the bot started (used right after a person signs in). Returns how many."""
    folder = _FOLDERS.get(id(context))
    return save_session_cookies(context, folder) if folder else 0


def launch_args(account):
    """Chrome flags for a session the bot starts itself."""
    # Always name the profile: a copied "Local State" may point Chrome at another (empty) profile.
    return ["--no-first-run", "--no-default-browser-check",
            f"--profile-directory={account.profile_directory or 'Default'}"]


class BrowserSession:
    """Context manager around one Chrome profile.

    * A purchase account that is signed in in the laptop's normal Chrome or Edge is used there (normal_browser.py).
    * A Chrome already open on the account's debug port is attached to and left open afterwards.
    * Otherwise the bot starts Chrome on the profile folder itself (Playwright persistent profile) and closes
      it at the end. This avoids attaching over the DevTools port, which newer Chrome versions reject for
      some Playwright versions ("Browser context management is not supported").
    """

    def __init__(self, account):
        self.account = account
        self._pw = None
        self._owns = False
        self.context = None
        self.window = "Chrome"  # what a person sees it is: Chrome or Edge
        self.own_profile = False    # True: a tab in a person's own profile

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        from . import normal_browser
        a = self.account
        self._pw = sync_playwright().start()
        try:
            own = normal_browser.choice(a.name)
            if own:
                self.context = normal_browser.connect(self._pw, own).contexts[0]
                self.window = normal_browser.BROWSERS[own["browser"]][0]
                self.own_profile = True
                return self
            port = 0 if not a.debug_port else next((p for p in (a.debug_port, profile_port(a)) if _port_up(p)), 0)
            if port:
                try:
                    browser = self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                except Exception as e:
                    raise BrowserStartError(
                        f"a Chrome is open on port {port} but could not be attached ({type(e).__name__}). "
                        f"Close that Chrome window and run again; the bot then starts Chrome itself.") from None
                self.context = browser.contexts[0]
                return self
            pdir = a.profile_dir()
            pdir.mkdir(parents=True, exist_ok=True)
            keep_session_cookies(a)
            last = None
            for attempt in range(1, LAUNCH_TRIES + 1):
                try:
                    self.context = self._pw.chromium.launch_persistent_context(
                        str(pdir), executable_path=_chrome_exe(a), headless=False, no_viewport=True,
                        accept_downloads=True, args=launch_args(a), ignore_default_args=["--enable-automation"])
                    break
                except BrowserStartError:
                    raise
                except Exception as e:
                    last = e
                    if attempt < LAUNCH_TRIES:
                        print(f"      Chrome did not start ({short_error(e, 120)}); trying once more in "
                              f"{LAUNCH_RETRY_WAIT} s", flush=True)
                        time.sleep(LAUNCH_RETRY_WAIT)
            if self.context is None:
                open_now = chrome_on_profile(pdir)
                why = (f"{open_now} Chrome process(es) are already open on this profile. Close that Chrome window "
                       "(also one hidden in the taskbar or tray), then run again."
                       if open_now else
                       "No other Chrome is using the profile; check that Chrome is installed and the profile folder "
                       "is not locked or read-only.")
                raise BrowserStartError(
                    f"could not start Chrome on profile {pdir} ({type(last).__name__}: {short_error(last)}). "
                    f"{why}") from None
            self._owns = True
            _FOLDERS[id(self.context)] = pdir
            n = restore_session_cookies(self.context, pdir)
            print(f"      signed-in cookies put back: {n}", flush=True)
            return self
        except BaseException:
            self._pw.stop()
            self._pw = None
            raise

    def save_cookies(self):
        """Save the sign-ins now (also called after every line, in case the laptop or Chrome dies later)."""
        if self._owns and self.context is not None:
            return save_session_cookies(self.context, self.account.profile_dir())
        return 0

    def __exit__(self, *exc):
        try:
            if self._owns and self.context is not None:
                self.save_cookies()
                _FOLDERS.pop(id(self.context), None)
                try:
                    self.context.close()
                except Exception:
                    pass  # the person already closed the Chrome window
        finally:
            if self._pw:
                self._pw.stop()

    def new_page(self):
        page = self.context.new_page()
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(60000)  # some shops take longer than 15 s to load
        return page

    def screenshot(self, page, path):
        try:
            page.screenshot(path=str(path), full_page=True)
            return str(path)
        except Exception:
            return ""
