"""The accounts of a one-click fetch laptop (WMS, ZAK, ...). One laptop can fetch for several of them, one at a time.

Every account has its own settings: agent.json (its token, Chrome profiles and IP) and shop.json (the Reverb shop it was
set up for). Those of the first account are in the bot's own folder, where they were when a laptop had only one; every
other account has the folder accounts/<name>.
"""
import json
import re
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from core import attention

ROOT = Path(__file__).resolve().parent
FOLDER = "accounts"
HOLD_FILE = "work/hold.txt"     # there while a person signs in on the laptop: the bot takes no job then
HOLD_SECONDS = 45
CHROME_CLOSES_SECONDS = 5       # Chrome is still busy for a moment after its last window is gone


def _settings(folder):
    try:
        data = json.loads((Path(folder) / "agent.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def folders(root=ROOT):
    """{account: its settings folder}, the first account first."""
    root = Path(root)
    found = [root, *sorted(p.parent for p in (root / FOLDER).glob("*/agent.json"))]
    out = {}
    for folder in found:
        name = _settings(folder).get("account")
        if name:
            out.setdefault(name, folder)
    return out


def folder_for(account, root=ROOT):
    """Where this account's settings are, or where they go when it is new on this laptop."""
    here = folders(root)
    if account in here:
        return here[account]
    return Path(root) / FOLDER / re.sub(r"[^A-Za-z0-9_-]+", "-", account) if here else Path(root)


def settings(root=ROOT):
    """{account: its agent.json}"""
    return {name: _settings(folder) for name, folder in folders(root).items()}


# ---------------------------------------------------------------- one IP at a time

def chrome_windows():
    from core.own_chrome import Desktop

    return Desktop().windows()


def take_ip(vpn, account, say=print, windows=chrome_windows, sleep=time.sleep, minutes=None):
    """Before Chrome opens a shop of this account: its own IP, and no other one. An open Chrome can show the shop of the
    account before it, so a person closes it first: the bot never changes the IP under it. Returns why it did not work,
    or ''."""
    if vpn.check()[0]:
        return ""
    minutes = attention.wait_minutes() if minutes is None else minutes
    waited, asked = 0, False
    while windows():
        if not asked:
            asked = True
            attention.notify(f"Close all Chrome windows on the laptop. The bot then connects the IP of {account} and goes "
                             "on by itself.")
            attention._beep()
        if waited >= minutes * 60:
            attention.notify("")
            return (f"Chrome was still open on the laptop, so the bot did not change to the IP of {account}. Nothing was "
                    "fetched. Close all Chrome windows there, then try again.")
        sleep(2)
        waited += 2
    if asked:
        attention.notify("")
    sleep(CHROME_CLOSES_SECONDS)
    ok, msg = vpn.connect(say)
    return "" if ok else msg


@contextmanager
def holding(root=ROOT):
    """The bot takes no job inside this block: a job of another account would change the IP under the open shop."""
    path, done = Path(root) / HOLD_FILE, threading.Event()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()

    def beat():
        while not done.wait(HOLD_SECONDS / 4):
            path.touch()
    thread = threading.Thread(target=beat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()
        path.unlink(missing_ok=True)


def on_hold(root=ROOT):
    try:
        return time.time() - (Path(root) / HOLD_FILE).stat().st_mtime < HOLD_SECONDS
    except OSError:
        return False
