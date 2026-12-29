"""One-click laptops only: get the newest bot from the web app. Runs before the bot starts (start.bat).

    python laptop_update.py

The laptop needs no Git: the app hands out the bot's files (see "One-click fetch laptops" in README.md). The new
files are checked before they replace the old ones; when anything is wrong the laptop keeps the version it has.
agent.json, the Chrome profiles, logs and other files of this laptop are never touched.
"""
import io
import json
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
VERSION_FILE = "version.txt"
TRIED_FILE = "update_tried.txt"   # the version the running bot last restarted for
RETRY_SECONDS = 1800              # that version did not get installed: restart for it again after half an hour
# Files that belong to the laptop, never to the package.
KEEP = {"agent.json", "portals.json", "accounts.json", "shop.json", ".env"}
KEEP_FOLDERS = ("accounts/", "chrome-profiles/", "logs/", "work/", "output/")


def config(root=ROOT):
    cfg = json.loads((Path(root) / "agent.json").read_text(encoding="utf-8-sig"))
    # A fetch laptop with several accounts gets the bot with any of their tokens: one of them can be removed in the app.
    from fetch_accounts import settings
    cfg["other_tokens"] = [c["token"] for c in settings(root).values() if c.get("token") not in (None, "", cfg["token"])]
    return cfg


def current_version(root=ROOT):
    try:
        return (Path(root) / VERSION_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _get(cfg, path, http, timeout):
    for token in (cfg["token"], *cfg.get("other_tokens", ())):
        r = http.get(cfg["server"].rstrip("/") + path, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
        if r.status_code not in (401, 403):
            break
    r.raise_for_status()
    return r


def newest_version(cfg, http=requests):
    return str(_get(cfg, "/api/v1/ingest/order-bot/package/version/", http, 30).json().get("version") or "")


def update_waiting(cfg, root=ROOT, http=requests):
    """True when the running bot should restart for another version. Any problem: False. The version is noted, so an
    update that cannot be installed (GitHub down, a broken package) does not restart the bot every minute."""
    try:
        newest = newest_version(cfg, http)
        if not newest or newest == current_version(root):
            return False
        tried = Path(root) / TRIED_FILE
        if tried.exists() and tried.read_text(encoding="utf-8").strip() == newest \
                and 0 <= time.time() - tried.stat().st_mtime < RETRY_SECONDS:
            return False
        tried.write_text(newest, encoding="utf-8")
    except Exception:
        return False
    return True


def read_package(data):
    """{file name: bytes} of the package, checked: safe names, the bot's main file, and every .py file readable."""
    files = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            name = info.filename
            if info.is_dir():
                continue
            if name.startswith("/") or "\\" in name or ":" in name or ".." in name.split("/"):
                raise ValueError(f"unsafe file name in the package: {name!r}")
            if name in KEEP or name.startswith(KEEP_FOLDERS):
                continue
            files[name] = z.read(info)
    if "agent.py" not in files or VERSION_FILE not in files:
        raise ValueError("the package is not the order bot")
    for name, content in files.items():
        if name.endswith(".py"):
            compile(content, name, "exec")
    return files


def install(files, root=ROOT, run=subprocess.run):
    """Write the new files. New libraries first, so a failed install leaves the old bot as it was."""
    root = Path(root)
    wanted = files.get("requirements.txt", b"")
    have = (root / "requirements.txt").read_bytes() if (root / "requirements.txt").exists() else b""
    if wanted.split() != have.split():
        new = root / "requirements.new.txt"
        new.write_bytes(wanted)
        try:
            run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(new)], check=True)
        finally:
            new.unlink(missing_ok=True)
    for name in sorted(files, key=lambda n: n == VERSION_FILE):  # the version last: a cut-off update runs again
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".new")
        part.write_bytes(files[name])
        part.replace(target)


def main(root=ROOT, http=requests, run=subprocess.run, say=print):
    try:
        cfg = config(root)
        newest = newest_version(cfg, http)
        if not newest or newest == current_version(root):
            say(f"The bot is up to date ({current_version(root)[:7] or 'no version'}).")
            return 0
        say("Getting the newest bot version...")
        files = read_package(_get(cfg, "/api/v1/ingest/order-bot/package/", http, 120).content)
        install(files, root, run)
        say(f"Updated to version {files[VERSION_FILE].decode().strip()[:7]}.")
    except Exception as e:
        say(f"No update this time ({type(e).__name__}: {str(e)[:150]}). The bot starts with the version it has.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
