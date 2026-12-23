"""One-click fetch laptop: the steps behind the windows of setup/setup.ps1.

    python laptop_setup.py configure           write agent.json (server, token and account from the setup file)
    python laptop_setup.py profiles            the Chrome profiles on this laptop, as JSON
    python laptop_setup.py use "Profile 4"     let the bot work with a copy of this profile ("NEW": an empty one)
    python laptop_setup.py sign-in             open Reverb in the bot's Chrome and wait until it is signed in

Exit code 3 of "use": Chrome must be closed first. Your own Chrome profiles are only read, never changed.
"""
import json
import os
import sys
from pathlib import Path

import copy_profiles
from core import reverb_portal as reverb
from core.browser import ROOT, BrowserSession

CHROME_OPEN = 3
NEW_PROFILE = "NEW"
NEW_FOLDER = "Fetch"
SIGN_IN_MINUTES = 30


def read_config(root=ROOT):
    return reverb.laptop_config(root)


def write_config(cfg, root=ROOT):
    path = Path(root) / "agent.json"
    part = path.with_name("agent.json.new")
    part.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    part.replace(path)


def forget_shop(root=ROOT):
    (Path(root) / reverb.SHOP_FILE).unlink(missing_ok=True)


def configure(root=ROOT, env=os.environ):
    server, token, account = (str(env.get(k) or "").strip() for k in ("SPH_SERVER", "SPH_TOKEN", "SPH_ACCOUNT"))
    if not server or not token or not account:
        raise SystemExit("Start setup with the file you downloaded from the app (Orders, Fetch laptops).")
    cfg = read_config(root)
    if cfg.get("account") != account:  # another account on this laptop: its own profile and shop
        for key in ("chrome_profile", "chrome_profile_name"):
            cfg.pop(key, None)
        forget_shop(root)
    cfg.update(server=server.rstrip("/"), token=token, account=account, fetch_only=True, auto_update=True,
               regions=["us"], vpn_account="")
    cfg.setdefault("poll_seconds", 5)
    cfg.setdefault("human_wait_minutes", 15)
    write_config(cfg, root)
    return cfg


def chrome_profiles(src=None):
    """[{folder, name, email}] of the normal Chrome on this laptop."""
    src = Path(src or copy_profiles.chrome_user_data())
    try:
        info = json.loads((src / "Local State").read_text(encoding="utf-8-sig"))["profile"]["info_cache"]
    except Exception:
        info = {}
    names = copy_profiles.profile_names(src) if src.is_dir() else []
    return [{"folder": n, "name": str(info.get(n, {}).get("name") or n),
             "email": str(info.get(n, {}).get("user_name") or "")} for n in names]


def use_profile(folder, root=ROOT, src=None, chrome_running=copy_profiles.chrome_running):
    """Copy the chosen profile for the bot (once; a copy that exists is kept with its sign-in). Returns the exit code."""
    root = Path(root)
    name = "New profile"
    if folder == NEW_PROFILE:
        folder = NEW_FOLDER
        (root / "chrome-profiles" / folder).mkdir(parents=True, exist_ok=True)
    else:
        found = next((p for p in chrome_profiles(src) if p["folder"] == folder), None)
        if found is None:
            raise SystemExit(f"Chrome profile {folder!r} was not found on this laptop.")
        name = found["name"]
        target = root / "chrome-profiles" / folder
        if not (target / "Default").is_dir():
            if chrome_running():
                return CHROME_OPEN
            # Into a side folder first: a copy that was cut off must not look like a finished one.
            side = root / "chrome-profiles" / "_copying"
            copy_profiles.copy_profile(folder, src, side)
            (side / folder).replace(target)
    cfg = read_config(root)
    if cfg.get("chrome_profile") != folder:
        forget_shop(root)
    cfg.update(chrome_profile=folder, chrome_profile_name=name)
    write_config(cfg, root)
    print(f"The bot uses the Chrome profile {name} ({folder}).")
    return 0


def sign_in(root=ROOT, session_factory=BrowserSession, say=print, minutes=SIGN_IN_MINUTES):
    """Open Reverb's orders page in the bot's Chrome and wait until the person is signed in. 0 when it is."""
    account = reverb.laptop_config(root).get("account") or "this account"
    say(f"Reverb opens now in the bot's Chrome. If it asks, sign in to the {account} shop and tick 'Remember me'.")
    said = ""
    with session_factory(reverb.reverb_account(root)) as session:
        page = session.new_page()
        page.goto(reverb.ORDERS_URL, wait_until="domcontentloaded")
        for second in range(0, int(minutes * 60), 2):
            try:
                page.wait_for_timeout(2000)
                state = reverb.page_state(page)
                if state != "open":
                    if state != said:
                        say(f"  {reverb.PROBLEMS[state]}. Finish it in the Chrome window; setup goes on by itself.")
                        said = state
                    continue
                if reverb.export_button(page) is not None:
                    shop, known = reverb.read_shop(page), reverb.saved_shop(root)
                    if shop and known and shop != known:
                        say(f"  This is the shop '{shop}', but this laptop was set up for '{known}'. Sign out of Reverb "
                            "and sign in to the right shop, or run the setup file again and pick another profile.")
                        return 1
                    if shop:
                        reverb.save_shop(shop, root)
                    session.save_cookies()
                    say(f"  Signed in to Reverb{f' as the shop {shop}' if shop else ''}. This Chrome window closes now.")
                    return 0
                if second and second % 20 == 0:  # signed in, but Reverb went to another page
                    page.goto(reverb.ORDERS_URL, wait_until="domcontentloaded")
            except Exception as e:
                if "closed" in str(e).lower():
                    say("  The Chrome window was closed before Reverb was signed in.")
                    return 1
    say(f"  Reverb was not signed in within {minutes} minutes.")
    return 1


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["configure"]:
        configure()
        return 0
    if args == ["profiles"]:
        print(json.dumps(chrome_profiles()))
        return 0
    if len(args) == 2 and args[0] == "use":
        return use_profile(args[1])
    if args == ["sign-in"]:
        return sign_in()
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
