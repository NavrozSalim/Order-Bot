"""One-click US laptops: which IP an account uses. The steps behind the IP window of setup/common.ps1.

    python laptop_ip.py connections    the SoftEther connections of this laptop
    python laptop_ip.py connect        turn on only SPH_VPN (blank: the laptop's own internet) and find out its IP
    python laptop_ip.py save           the bot connects SPH_VPN and checks the IP SPH_IP before every job

The last line is "RESULT <json>"; the lines before it are for the person. On a fetch laptop with several accounts the
account comes from SPH_ACCOUNT. Windows PowerShell loses a blank argument, so the choice comes in variables.
"""
import json
import os
import sys

import fetch_accounts
from core.browser import ROOT
from core.softether import LaptopVpn
from laptop_setup import read_config, write_config


def account_folder(root=ROOT, env=os.environ):
    account = str(env.get("SPH_ACCOUNT") or "").strip()
    return fetch_accounts.folder_for(account, root) if account else root


def connections(root=ROOT, env=os.environ, vpn=LaptopVpn):
    """{known, rows: [{name, server, on, used, chosen}]}. ``known``: this laptop or account was set up before, so without
    a chosen connection it uses the laptop's own internet. ``used``: the other accounts here with that connection."""
    folder = account_folder(root, env)
    mine = read_config(folder)
    used = {}
    for name, cfg in fetch_accounts.settings(root).items():
        if cfg.get("vpn_account") and name != mine.get("account"):
            used.setdefault(cfg["vpn_account"], []).append(name)
    known = any(mine.get(key) for key in ("ip_chosen", "store_cards", "chrome_profile", "etsy_chrome_profile"))
    return {"known": known, "rows": [
        {**c, "used": " and ".join(used.get(c["name"], [])), "chosen": c["name"] == mine.get("vpn_account")}
        for c in vpn().connections()]}


def save(root=ROOT, env=os.environ):
    name, ip = (str(env.get(key) or "").strip() for key in ("SPH_VPN", "SPH_IP"))
    folder = account_folder(root, env)
    cfg = read_config(folder)
    cfg.update(vpn_account=name, vpn_ip=ip if name else "", ip_chosen=True)
    write_config(cfg, folder)
    return 0


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["connections"]:
        print("RESULT " + json.dumps(connections()))
        return 0
    if args == ["connect"]:
        vpn = LaptopVpn(str(os.environ.get("SPH_VPN") or "").strip())
        print("RESULT " + json.dumps(vpn.choose(lambda text: print(text, flush=True))))
        return 0
    if args == ["save"]:
        return save()
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
