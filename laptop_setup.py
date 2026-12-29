"""One-click fetch laptop: the steps behind the windows of setup/setup.ps1. Every step is about one account of the
laptop: SPH_ACCOUNT, or its first one.

    python laptop_setup.py configure           write agent.json (server, token and account from the setup file)
    python laptop_setup.py setting <name>      one setting of the account
    python laptop_setup.py profiles            the Chrome profiles on this laptop, as JSON
    python laptop_setup.py use "Profile 4"     the bot works in this profile of the normal Chrome
    python laptop_setup.py no-reverb           the account has no Reverb shop
    python laptop_setup.py sign-in             open Reverb in that profile and wait until it is signed in
    python laptop_setup.py use-etsy "Default"  the profile that is signed in to the account's Etsy shop
    python laptop_setup.py no-etsy             this laptop does not fetch Etsy orders
    python laptop_setup.py etsy-check          open Etsy's orders page and look for the orders extension

"sign-in" and "etsy-check" first connect the account's IP (laptop_ip.py), and the bot takes no job meanwhile.
"""
import json
import os
import sys
import time
from pathlib import Path

import copy_profiles
import fetch_accounts
from core import etsy_portal as etsy
from core import reverb_portal as reverb
from core.browser import ROOT

SIGN_IN_MINUTES = 30
NO_EXPORT = 2       # exit code of "sign-in": Reverb is open, but the bot does not find its Export button
NO_EXTENSION = 3    # exit code of "etsy-check": Etsy is open and signed in, but the extension's button is not there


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
    folder = fetch_accounts.folder_for(account, root)   # another account on this laptop keeps its own settings
    folder.mkdir(parents=True, exist_ok=True)
    cfg = read_config(folder)
    cfg.update(server=server.rstrip("/"), token=token, account=account, fetch_only=True, auto_update=True, regions=["us"])
    cfg.setdefault("vpn_account", "")
    cfg.setdefault("poll_seconds", 5)
    cfg.setdefault("human_wait_minutes", 15)
    write_config(cfg, folder)
    for left in ("work/busy.txt", fetch_accounts.HOLD_FILE):     # setup has stopped the bot
        (Path(root) / left).unlink(missing_ok=True)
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


def _profile(folder, src=None):
    found = next((p for p in chrome_profiles(src) if p["folder"] == folder), None)
    if found is None:
        raise SystemExit(f"Chrome profile {folder!r} was not found on this laptop. Open Chrome once, then run the "
                         "setup file again.")
    return found


def use_etsy_profile(folder, root=ROOT, src=None):
    """The profile that is signed in to the Etsy shop: often another one than Reverb's. Blank: no Etsy here."""
    cfg = read_config(root)
    if folder:
        cfg.update(etsy_chrome_profile=folder, etsy_chrome_profile_name=_profile(folder, src)["name"])
        print(f"Etsy: the bot uses the Chrome profile {cfg['etsy_chrome_profile_name']} ({folder}).")
    else:
        cfg.pop("etsy_chrome_profile", None)
        cfg.pop("etsy_chrome_profile_name", None)
    write_config(cfg, root)
    return 0


def etsy_check(root=ROOT, chrome=etsy.etsy_chrome, say=print, minutes=SIGN_IN_MINUTES):
    """Open Etsy's orders page in the chosen profile. 0: signed in and the extension's button is there.
    NO_EXTENSION: signed in, the button is missing. Waits while the person signs in or does Etsy's check."""
    cfg = read_config(root)
    account = cfg.get("account") or "this account"
    say(f"Etsy opens now in Chrome, profile {cfg.get('etsy_chrome_profile_name') or '?'}. "
        f"If it asks, sign in to the {account} Etsy shop.")
    page = None
    try:
        page = chrome(root)
        page.open(etsy.ORDERS_URL)
        said, idle = "", 0
        for _ in range(0, int(minutes * 60), 2):
            page.wait_for_timeout(2000)
            view = page.look()
            state = etsy.page_state(view)
            if state in etsy.PROBLEMS:
                idle = 0
                if state != said:
                    say(f"  {etsy.PROBLEMS[state]}. Finish it in the Chrome window; setup goes on by itself.")
                    said = state
            elif state == "open" and etsy.button_in(view) is not None:
                say("  Signed in to Etsy, and the orders extension is there. This Etsy window closes now.")
                return 0
            elif state == "loading" or etsy.past_the_problem(view):
                idle += 1
                if idle == 25:
                    say(f"  {etsy.no_button(view, root)}")
                    return NO_EXTENSION
                if idle == 12:
                    page.open(etsy.ORDERS_URL)
        say(f"  Etsy was not signed in within {minutes} minutes.")
    except etsy.PortalError as e:
        say(f"  {e}")
    finally:
        if page is not None:
            page.close()
    return 1


def use_profile(folder, root=ROOT, src=None):
    """The bot works in this profile of the normal Chrome. Nothing in Chrome is copied or changed. Blank: no Reverb here."""
    cfg = read_config(root)
    if cfg.get("chrome_profile") != folder:
        forget_shop(root)
    if not folder:
        cfg.pop("chrome_profile", None)
        cfg.pop("chrome_profile_name", None)
        write_config(cfg, root)
        return 0
    found = _profile(folder, src)
    cfg.update(chrome_profile=folder, chrome_profile_name=found["name"])
    write_config(cfg, root)
    print(f"The bot uses the Chrome profile {found['name']} ({folder}).")
    return 0


def sign_in(root=ROOT, chrome=reverb.reverb_chrome, say=print, minutes=SIGN_IN_MINUTES):
    """Open Reverb's orders page in the normal Chrome and wait until the person is signed in. 0 when it is,
    NO_EXPORT when the page is open but the bot cannot work with it."""
    cfg = reverb.laptop_config(root)
    account = cfg.get("account") or "this account"
    say(f"Reverb opens now in Chrome, profile {cfg.get('chrome_profile_name') or cfg.get('chrome_profile') or '?'}. "
        f"If it asks, sign in to the {account} shop and tick 'Remember me'.")
    page = None
    try:
        page = chrome(root)
        page.open(reverb.ORDERS_URL)
        said, idle = "", 0
        for _ in range(0, int(minutes * 60), 2):
            page.wait_for_timeout(2000)
            view = page.look()
            state = reverb.page_state(view)
            if state in reverb.PROBLEMS:
                idle = 0
                if state != said:
                    say(f"  {reverb.PROBLEMS[state]}. Finish it in the Chrome window; setup goes on by itself.")
                    said = state
            elif state == "open" and reverb.export_button(view) is not None:
                shop, known = reverb.read_shop(view), reverb.saved_shop(root)
                if shop and known and shop != known:
                    say(f"  This is the shop '{shop}', but this laptop was set up for '{known}'. Sign out of Reverb "
                        "and sign in to the right shop, or run the setup file again and pick another profile.")
                    return 1
                if shop:
                    reverb.save_shop(shop, root)
                say(f"  Signed in to Reverb{f' as the shop {shop}' if shop else ''}. This Reverb window closes now.")
                return 0
            elif state == "loading" or reverb.past_the_problem(view):  # still building, or Reverb went to another page
                idle += 1
                if idle == 45:
                    reverb.show_buttons(view)
                    say(f"  {reverb.no_export(view)}")
                    return NO_EXPORT
                if idle % 15 == 0:
                    say("  The bot does not see the Export button yet. It opens the page again.")
                    page.open(reverb.ORDERS_URL)
        say(f"  Reverb was not signed in within {minutes} minutes.")
    except reverb.PortalError as e:
        say(f"  {e}")
    finally:
        if page is not None:
            page.close()
    return 1


def bot_is_fetching(root=ROOT):
    from agent import BUSY_FILE, ONE_BOT_PORT, hold_one_bot

    if not (Path(root) / BUSY_FILE).exists():
        return False
    held = hold_one_bot(ONE_BOT_PORT)   # free: the bot does not run, so the file was left behind
    if held is not None:
        held.close()
    return held is None


def on_its_own_ip(step, folder, root=ROOT, say=print, sleep=time.sleep, take_ip=fetch_accounts.take_ip,
                  fetching=bot_is_fetching):
    """Open a shop of this account the way a fetch does: with its own IP, and never next to a running fetch."""
    from agent import vpn_for

    cfg, everyone = read_config(folder), fetch_accounts.settings(root)
    cfg["own_internet"] = any(c.get("vpn_account") for c in everyone.values())
    with fetch_accounts.holding(root):
        sleep(3)    # a fetch that was being handed out right now shows itself
        told = False
        while fetching(root):
            if not told:
                say("  The bot is fetching orders right now. This goes on when it is done.")
            told = True
            sleep(2)
        try:
            why = take_ip(vpn_for(cfg), cfg.get("account") or "this account", lambda text: say(f"  {text}"))
        except reverb.PortalError as e:
            why = str(e)
        if why:
            say(f"  {why}")
            return 1
        return step(folder)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["configure"]:
        configure()
        print(f"  This laptop fetches the orders of {' and '.join(fetch_accounts.folders())}.")
        return 0
    if args == ["profiles"]:
        print(json.dumps(chrome_profiles()))
        return 0
    account = str(os.environ.get("SPH_ACCOUNT") or "").strip()
    folder = fetch_accounts.folder_for(account) if account else ROOT
    if len(args) == 2 and args[0] == "setting":
        print(read_config(folder).get(args[1]) or "")
        return 0
    if len(args) == 2 and args[0] == "use":
        return use_profile(args[1], folder)
    if args == ["no-reverb"]:
        return use_profile("", folder)
    if args == ["sign-in"]:
        return on_its_own_ip(sign_in, folder)
    if len(args) == 2 and args[0] == "use-etsy":
        return use_etsy_profile(args[1], folder)
    if args == ["no-etsy"]:
        return use_etsy_profile("", folder)
    if args == ["etsy-check"]:
        return on_its_own_ip(etsy_check, folder)
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
