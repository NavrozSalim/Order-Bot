"""One-click fetch laptop: the steps behind the windows of setup/setup.ps1.

    python laptop_setup.py configure           write agent.json (server, token and account from the setup file)
    python laptop_setup.py profiles            the Chrome profiles on this laptop, as JSON
    python laptop_setup.py use "Profile 4"     the bot works in this profile of the normal Chrome
    python laptop_setup.py sign-in             open Reverb in that profile and wait until it is signed in
"""
import json
import os
import sys
from pathlib import Path

import copy_profiles
from core import reverb_portal as reverb
from core.browser import ROOT

SIGN_IN_MINUTES = 30
NO_EXPORT = 2       # exit code of "sign-in": Reverb is open, but the bot does not find its Export button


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


def use_profile(folder, root=ROOT, src=None):
    """The bot works in this profile of the normal Chrome. Nothing in Chrome is copied or changed."""
    found = next((p for p in chrome_profiles(src) if p["folder"] == folder), None)
    if found is None:
        raise SystemExit(f"Chrome profile {folder!r} was not found on this laptop. Open Chrome once, then run the "
                         "setup file again.")
    cfg = read_config(root)
    if cfg.get("chrome_profile") != folder:
        forget_shop(root)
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
                    say(f"  Reverb is open ({view.url.split('?')[0] or 'no address'}), but the bot does not find its "
                        "Export button.")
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
