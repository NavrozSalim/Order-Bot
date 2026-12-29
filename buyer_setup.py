"""One-click buying laptop: the steps behind the windows of setup/buyer.ps1.

    python buyer_setup.py who              which buying laptop this one is now and which one the setup file makes, as JSON
    python buyer_setup.py configure        write agent.json (server and token from the setup file)
    python buyer_setup.py info             the stores, their cards on this laptop and the purchase accounts, as JSON
    python buyer_setup.py save <file>      keep the cards and the protected address names from the settings window
    python buyer_setup.py sign-in          open every purchase account in the bot's Chrome until it is signed in

Which stores and purchase accounts there are comes from the web app, so nothing has to be chosen here. The laptop
keeps only the last 4 digits of each store's card. The bot never types a password: a person signs in.
"""
import json
import os
import sys
from pathlib import Path

import requests

from agent import laptop_profile
from core.browser import ROOT, Account, BrowserSession
from core.errors import BrowserStartError
from laptop_setup import read_config, write_config
from open_profile import sign_in_state

SHOPS = {"amazon": ("Amazon", "https://www.amazon.com/", "amazon."), "ebay": ("eBay", "https://www.ebay.com/", "ebay.")}
SIGN_IN_MINUTES = 30
LOOK_EVERY_MS = 3000
NOT_SIGNED_IN = 3   # exit code of "sign-in": at least one account is not signed in yet


def configure(root=ROOT, env=os.environ):
    """The setup file gives server and token; the settings icon on the desktop runs this again without them."""
    cfg = read_config(root)
    server, token = (str(env.get(k) or "").strip() for k in ("SPH_SERVER", "SPH_TOKEN"))
    if server and token:
        cfg.update(server=server.rstrip("/"), token=token)
    if not cfg.get("server") or not cfg.get("token"):
        raise SystemExit("Start setup with the file you downloaded from the app (Orders, Buying laptops).")
    cfg.update(buy_laptop=True, auto_update=True, regions=["us"])
    cfg.setdefault("vpn_account", "")   # laptop_ip.py
    cfg.setdefault("poll_seconds", 5)
    cfg.setdefault("human_wait_minutes", 15)
    write_config(cfg, root)
    return cfg


def from_app(cfg, http=requests):
    """{"name": "AMH", "stores": ["AMH", ...], "accounts": [{"name", "vendor", "email", "stores"}]}"""
    r = http.get(cfg["server"].rstrip("/") + "/api/v1/ingest/order-bot/buy-setup/",
                 headers={"Authorization": f"Bearer {cfg['token']}"}, timeout=30)
    if r.status_code in (401, 403):
        raise SystemExit("This setup file is no longer valid. Download a new one in the app: Orders, Buying laptops.")
    r.raise_for_status()
    return r.json()


def who(root=ROOT, http=requests, env=os.environ):
    """{"now", "new"}: another laptop's setup file on this one would make it buy for other stores. Blank: not known, or
    no longer a buying laptop."""
    def name(server, token):
        try:
            return str(from_app({"server": server, "token": token}, http).get("name") or "") if server and token else ""
        except (SystemExit, requests.RequestException):
            return ""
    cfg = read_config(root)
    return {"now": name(cfg.get("server"), cfg.get("token")),
            "new": name(*(str(env.get(k) or "").strip() for k in ("SPH_SERVER", "SPH_TOKEN")))}


def _key(name):
    return " ".join(str(name or "").split()).lower()


def info(root=ROOT, http=requests):
    cfg = read_config(root)
    data = from_app(cfg, http)
    cards = {_key(k): str(v) for k, v in (cfg.get("store_cards") or {}).items()}
    return {
        "name": data.get("name") or "US",
        "stores": [{"name": s, "card": cards.get(_key(s), "")} for s in data.get("stores") or []],
        "accounts": [{**a, "shop": SHOPS[a["vendor"]][0]} for a in data.get("accounts") or [] if a["vendor"] in SHOPS],
        "keep_addresses": ", ".join(cfg.get("keep_addresses") or []),
    }


def save(path, root=ROOT):
    """The settings window's answers: {"cards": [{"name", "card"}], "keep_addresses": "Name One, Name Two"}."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    finally:
        path.unlink(missing_ok=True)
    cards = {}
    for row in data.get("cards") or []:
        name, card = str(row.get("name") or "").strip(), str(row.get("card") or "").strip()
        if not name or not card:
            continue
        if not (len(card) == 4 and card.isascii() and card.isdigit()):
            raise SystemExit(f"The card of {name} must be the last 4 digits.")
        cards[name] = card
    cfg = read_config(root)
    cfg["store_cards"] = cards
    cfg["keep_addresses"] = [n.strip() for n in str(data.get("keep_addresses") or "").split(",") if n.strip()]
    write_config(cfg, root)
    for name, card in cards.items():
        print(f"  {name} pays with the card ending in {card}.")
    return 0


# ---------------------------------------------------------------- sign-in

def _state(session, shop):
    """The shop's sign-in state in any tab. ('closed', '') when the person closed Chrome."""
    try:
        pages = list(session.context.pages)
    except Exception:
        pages = []
    if not pages:
        return "closed", ""
    states = [sign_in_state(p, shop) for p in pages if SHOPS[shop][2] in (getattr(p, "url", "") or "").lower()]
    for wanted in ("signed in", "blocked", "signed out"):
        found = next((s for s in states if s[0] == wanted), None)
        if found:
            return found
    return "unknown", ""


def sign_in_shop(session, shop, say=print, minutes=SIGN_IN_MINUTES):
    """Open the shop and wait until a person has signed in. True when it is signed in."""
    label, url, _ = SHOPS[shop]
    page = session.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        say(f"  {label} did not load ({type(e).__name__}). Open it yourself in the Chrome window.")
    told = {
        "signed out": f"  Sign in to {label} in the Chrome window. Tick 'Keep me signed in' if it asks.",
        "blocked": f"  {label} shows its error page. Wait a minute, then reload the page in the Chrome window.",
        "unknown": f"  Look at the Chrome window: {label} may ask you something there.",
    }
    said, same = "", 0
    for _ in range(int(minutes * 60000 // LOOK_EVERY_MS)):
        state, name = _state(session, shop)
        if state == "signed in":
            session.save_cookies()
            say(f"  Signed in to {label}{f' as {name}' if name else ''}.")
            return True
        if state == "closed":
            say(f"  Chrome was closed before {label} was signed in.")
            return False
        same = same + 1 if state == said else 0
        if state != said:
            said = state
            if state != "unknown":  # a page that is still loading is unknown too: say it only when it stays
                say(told[state])
        elif state == "unknown" and same == 5:
            say(told[state])
        try:
            session.context.pages[-1].wait_for_timeout(LOOK_EVERY_MS)
        except Exception:
            continue  # that tab was closed: look again
    say(f"  {label} was not signed in within {minutes} minutes.")
    return False


def sign_in(root=ROOT, http=requests, session_cls=BrowserSession, say=print, minutes=SIGN_IN_MINUTES):
    """Every purchase account of the web app, each in its own bot Chrome profile. Chrome closes by itself."""
    accounts = info(root, http)["accounts"]
    if not accounts:
        say("  The app has no purchase account for US stores yet. Add one in Store Settings, Auto Purchasing.")
        return NOT_SIGNED_IN
    ready = 0
    for i, a in enumerate(accounts, 1):
        email = f", {a['email']}" if a.get("email") else ""
        say(f"  {i} of {len(accounts)}: {a['shop']}, purchase account {a['name']}{email} ({', '.join(a['stores'])})")
        # debug_port 0: never attach to some other Chrome that happens to be open with a debugging port.
        acct = Account(name=a["name"], vendor=a["vendor"], region="us", chrome_profile=laptop_profile(a["name"]),
                       debug_port=0)
        try:
            with session_cls(acct) as session:
                ready += sign_in_shop(session, a["vendor"], say, minutes)
        except BrowserStartError as e:
            say(f"  {e}")
    return 0 if ready == len(accounts) else NOT_SIGNED_IN


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["configure"]:
        configure()
        return 0
    if args == ["who"]:
        print("RESULT " + json.dumps(who()))
        return 0
    if args == ["info"]:
        print(json.dumps(info()))
        return 0
    if len(args) == 2 and args[0] == "save":
        return save(args[1])
    if args == ["sign-in"]:
        return sign_in()
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
