"""A purchase account that is signed in in the laptop's normal Chrome or Edge.

In the setup of a buying laptop a person picks the browser and the profile, and adds Microsoft's "Playwright Extension"
to that profile. The bot then works in a tab of that profile through the extension, the way Playwright offers for a
browser that is already signed in (connect_over_cdp "extension://chrome/Profile 1", Playwright 1.66 or newer). Chrome
shows a bar that it is being controlled. Nothing is copied: no cookie and no password leaves the profile.

The extension lets the bot in with the key it shows to the person. agent.json keeps the choice and the key:
    "account_browsers": {"AMH Amazon": {"browser": "msedge", "profile": "Profile 2", "profile_name": "AMH"}}
    "browser_keys": {"msedge/Profile 2": "..."}
An account without a choice, or with a blank "browser", uses the bot's own Chrome (browser.py). "none": the person said
that this account is not signed in anywhere yet, so nothing is opened or bought with it.

When the browser was not open, the bot opens it, notes its windows, and closes them when no order waits any more
(close_opened). A browser that a person had open stays open.
"""
import json
import os
import subprocess
import time
from pathlib import Path

from .browser import ROOT, short_error
from .errors import BrowserStartError

EXTENSION_ID = "mmlmfjhmonkocbjadbfplnigmagldckm"
STORE_PAGE = f"https://chromewebstore.google.com/detail/playwright-extension/{EXTENSION_ID}"
KEY_PAGE = f"chrome-extension://{EXTENSION_ID}/manage.html"
CLIENT_NAME = "SellerPilot order bot"
NONE = "none"
CONNECT_SECONDS = 90
START_SECONDS = 8       # the browser was closed: time to open before it is asked for a tab
NOTE = "ORDERBOT_BROWSER_FILE"  # the laptop's bot says here where to note the windows it has to close after its work
AGAIN = "Double-click 'US order bot settings' on the desktop and choose the profile again."

# Playwright's name of the browser: (what a person calls it, program, folder)
BROWSERS = {"chrome": ("Chrome", "chrome.exe", ("Google", "Chrome")),
            "msedge": ("Edge", "msedge.exe", ("Microsoft", "Edge"))}


def user_data(browser, env=os.environ):
    return Path(env.get("LOCALAPPDATA", ""), *BROWSERS[browser][2], "User Data")


def program(browser, env=os.environ):
    """The browser's .exe, or "" when it is not on this laptop. The same places Playwright looks in."""
    _, exe, folder = BROWSERS[browser]
    for start in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)"):
        path = Path(env.get(start) or "-", *folder, "Application", exe)
        if path.exists():
            return str(path)
    return ""


def has_extension(folder):
    """Whether the profile in this folder has the extension (the check Playwright does)."""
    folder = Path(folder)
    if (folder / "Extensions" / EXTENSION_ID).is_dir():
        return True
    for name in ("Preferences", "Secure Preferences"):
        try:
            if json.loads((folder / name).read_text(encoding="utf-8-sig"))["extensions"]["settings"][EXTENSION_ID]:
                return True
        except Exception:
            continue
    return False


def place(browser, profile):
    return f"{browser}/{profile}"


def choice(account_name, root=ROOT):
    """{"browser", "profile", "profile_name", "key"} of this purchase account, or None: the bot's own Chrome."""
    try:
        cfg = json.loads((Path(root) / "agent.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return None
    own = (cfg.get("account_browsers") or {}).get(account_name) if cfg.get("buy_laptop") else None
    if own and own.get("browser") == NONE:
        return {"browser": NONE, "account": account_name}
    if not own or own.get("browser") not in BROWSERS or not own.get("profile"):
        return None
    return {**own, "key": (cfg.get("browser_keys") or {}).get(place(own["browser"], own["profile"]), "")}


def is_open(browser, run=subprocess.run):
    """Whether the normal browser runs. The bot's own Chrome (its own folder) does not count."""
    script = (f"@(Get-CimInstance Win32_Process -Filter \"Name='{BROWSERS[browser][1]}'\" | Where-Object {{ "
              "$_.CommandLine -and $_.CommandLine -notlike '*--type=*' -and $_.CommandLine -notlike '*--user-data-dir*' "
              "}).Count")
    try:
        out = run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=30).stdout
        return int(out.strip() or 0) > 0
    except Exception:
        return False


def windows_of(browser):
    """The open windows of this browser, or None when Windows does not tell."""
    from .own_chrome import Desktop
    try:
        return Desktop().windows(BROWSERS[browser][1])
    except Exception:
        return None


def opened(path):
    """{browser: its windows} that the bot opened for its work and has not closed yet."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return {browser: list(windows) for browser, windows in data.items() if browser in BROWSERS}
    except Exception:
        return {}


def close_opened(path, say, desktop=None, sleep=time.sleep):
    """No order waits any more: close the browsers the bot opened, as the X of their windows does."""
    found = opened(path)
    if not found:
        return
    from .own_chrome import Desktop
    desktop = desktop or Desktop()
    for browser, windows in found.items():
        label, exe, _ = BROWSERS[browser]
        there = desktop.windows(exe)
        if desktop.shut([w for w in windows if w in there], sleep):
            say(f"{label} did not close, it may be asking something. Close it on the laptop.")
        else:
            say(f"{label} is closed.")
    Path(path).unlink(missing_ok=True)


def open_browser(own, popen=subprocess.Popen, env=os.environ):
    """Start the browser through Windows' "start", so it does not belong to the bot: stopping an order never closes it."""
    popen(["cmd", "/c", "start", "", program(own["browser"], env), f"--profile-directory={own['profile']}", "about:blank"],
          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def connect(pw, own, say=lambda text: print(text, flush=True), popen=None, sleep=time.sleep, running=is_open,
            env=os.environ, windows=None):
    """The browser with only the bot's tabs. They close when the bot lets go; the person's tabs stay as they are."""
    if own["browser"] == NONE:
        raise BrowserStartError(f"the purchase account {own['account']} is not signed in on this laptop yet. Double-click "
                                "'US order bot settings' on the desktop and choose where it is signed in.")
    browser, key = own["browser"], own.get("key") or ""
    label = BROWSERS[browser][0]
    where = f"the {label} profile {own.get('profile_name') or own['profile']}"
    folder = user_data(browser, env) / own["profile"]
    if not program(browser, env):
        raise BrowserStartError(f"{label} is not on this laptop. {AGAIN}")
    if not folder.is_dir():  # the browser would make a new, empty profile with this name
        raise BrowserStartError(f"{where} is not on this laptop. {AGAIN}")
    if not has_extension(folder):
        raise BrowserStartError(f"the Playwright Extension is not in {where}. {AGAIN}")
    if not key:
        raise BrowserStartError(f"the key of the Playwright Extension in {where} is not saved. {AGAIN}")
    say(f"      connecting to {where}")
    windows = windows or windows_of
    path, before = env.get(NOTE), windows(browser)
    known = opened(path) if path else {}
    # No window, or only windows the bot opened for the order before: nobody else uses this browser now.
    only_bot = before is not None and all(w in known.get(browser, []) for w in before)
    if path and not only_bot and before:
        say(f"      {label} was open already: the bot closes only what it opens itself")

    def note():
        if path and only_bot:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(json.dumps({**known, browser: windows(browser) or []}), encoding="utf-8")
    # A browser without a window can still run in the background; it is opened as one that is closed.
    if not (running(browser) if before is None else before):
        open_browser(own, popen or subprocess.Popen, env)
        sleep(START_SECONDS)
        note()
    try:
        return pw.chromium.connect_over_cdp(
            f"extension://{browser}/{own['profile'].replace(' ', '%20')}", timeout=CONNECT_SECONDS * 1000,
            no_defaults=True,  # the person's browser keeps its own settings
            headers={"x-playwright-extension-token": key, "x-playwright-extension-client-name": CLIENT_NAME,
                     "x-playwright-extension-tab-group-title": CLIENT_NAME,
                     "x-playwright-extension-close-tabs-on-disconnect": "true"})
    except Exception as e:
        why = f"{where} did not answer within {CONNECT_SECONDS} seconds" if type(e).__name__ == "TimeoutError" else \
            f"the bot could not connect to {where} ({type(e).__name__}: {short_error(e).replace(key, '(key)')})"
        raise BrowserStartError(f"{why}. If the page that opens there says 'Invalid token', the key of the extension has "
                                f"changed. {AGAIN}") from None
    finally:
        note()
