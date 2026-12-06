"""Start a normal Chrome for a bot profile and leave it open; the bot then uses that Chrome.

    python open_chrome.py "Profile 2" ebay
    python open_chrome.py "Profile 2" https://www.ebay.com.au/itm/176435109304

The Chrome is started like you would start it yourself (no automation switches); it only has a debugging port open,
the same number every time for the same profile. While that window is open the bot attaches to it for that profile's
orders instead of starting its own Chrome. Sign in to the shop in this window once (tick "Stay signed in"), then leave
the window open. Close it and the bot goes back to starting its own Chrome. Do not run this and open_profile.py for the
same profile at once.
"""
import subprocess
import sys
import time

from core.browser import Account, _chrome_exe, _port_up, keep_session_cookies, launch_args, profile_port
from open_profile import SITES


def main(argv=None, say=print, popen=subprocess.Popen, wait_s=20):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        raise SystemExit(__doc__)
    name = args[0]
    site = (args[1].strip() if len(args) > 1 else "").lower()
    url = site if site.startswith("http") else SITES.get(site, "")
    if site and not url:
        raise SystemExit(f"Unknown shop {site!r}: use {', '.join(SITES)} or a web address.")
    acct = Account(name=name, vendor="", region="", chrome_profile=name)
    port = profile_port(acct)
    if _port_up(port):
        say(f"A Chrome is already open for '{name}' (port {port}). The bot will use it. Nothing started.")
        return port
    folder = acct.profile_dir()
    folder.mkdir(parents=True, exist_ok=True)
    keep_session_cookies(acct)
    popen([_chrome_exe(acct), f"--user-data-dir={folder}", f"--remote-debugging-port={port}", *launch_args(acct)]
          + ([url] if url else []))
    for _ in range(wait_s * 2):
        if _port_up(port):
            say(f"Chrome for '{name}' is open (port {port}). Sign in to the shop in it if needed, then LEAVE IT OPEN: "
                "the bot uses this window for the orders on this profile.")
            return port
        time.sleep(0.5)
    say(f"Chrome started but port {port} did not answer. Close every Chrome window using '{name}' and run this again.")
    return 0


if __name__ == "__main__":
    main()
