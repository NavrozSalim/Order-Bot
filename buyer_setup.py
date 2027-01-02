"""One-click buying laptop: the steps behind the windows of setup/buyer.ps1.

    python buyer_setup.py who              which buying laptop this one is now and which one the setup file makes, as JSON
    python buyer_setup.py configure        write agent.json (server and token from the setup file)
    python buyer_setup.py info             the stores, their cards on this laptop and the purchase accounts, as JSON
    python buyer_setup.py save <file>      keep the cards and the protected address names from the settings window
    python buyer_setup.py browsers         Chrome and Edge on this laptop with their profiles, as JSON
    python buyer_setup.py use-places <file>  where the purchase accounts of each store are signed in. The app gives the
                                           stores of one login a purchase account of their own when they need one
    python buyer_setup.py save-key         the key SPH_KEY of the extension in the profile SPH_BROWSER, SPH_PROFILE
    python buyer_setup.py sign-in          open every purchase account (or only SPH_BUY_ACCOUNT) until it is signed in

Which stores and purchase accounts there are comes from the web app. The laptop keeps only the last 4 digits of each
store's card. The bot never types a password: a person signs in.
"""
import json
import os
import re
import sys
from pathlib import Path

import requests

from agent import BROWSER_FILE, laptop_profile
from core import normal_browser
from core.browser import ROOT, Account, BrowserSession
from core.errors import BrowserStartError
from laptop_setup import chrome_profiles, read_config, write_config
from open_profile import sign_in_state

SHOPS = {"amazon": ("Amazon", "https://www.amazon.com/", "amazon."), "ebay": ("eBay", "https://www.ebay.com/", "ebay.")}
SIGN_IN_MINUTES = 30
LOOK_EVERY_MS = 3000
NOT_SIGNED_IN = 3   # exit code of "sign-in": at least one account is not signed in yet
NOT_CONNECTED = 4   # the same, because the browser did not open or did not let the bot in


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
    chosen = cfg.get("account_browsers") or {}

    def place(account):
        """asked: a person has said where this account is signed in ("browser" is blank for the bot's own Chrome)."""
        return {"asked": account in chosen, "browser": chosen.get(account, {}).get("browser", ""),
                "profile": chosen.get(account, {}).get("profile", "")}
    return {
        "name": data.get("name") or "US",
        "stores": [{"name": s, "card": cards.get(_key(s), "")} for s in data.get("stores") or []],
        "accounts": [{**a, "shop": SHOPS[a["vendor"]][0], **place(a["name"])}
                     for a in data.get("accounts") or [] if a["vendor"] in SHOPS],
        # Every store with every shop it buys from: one line of the window that asks where it is signed in.
        "needs": [{**n, "shop": SHOPS[n["vendor"]][0], **place(n["account"])}
                  for n in data.get("needs") or [] if n["vendor"] in SHOPS],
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


# ---------------------------------------------------------------- where an account is signed in

def browsers(root=ROOT, env=os.environ):
    """{"rows": [{browser, label, exe, store_page, key_page, profiles: [{folder, name, email, extension, key}]}]}.
    ``key``: whether the key of the profile's extension is saved. The key itself is never shown."""
    keys = read_config(root).get("browser_keys") or {}
    rows = []
    for browser, (label, _, _) in normal_browser.BROWSERS.items():
        exe, src = normal_browser.program(browser, env), normal_browser.user_data(browser, env)
        if exe:
            rows.append({"browser": browser, "label": label, "exe": exe, "store_page": normal_browser.STORE_PAGE,
                         "key_page": normal_browser.KEY_PAGE,
                         "profiles": [{**p, "extension": normal_browser.has_extension(src / p["folder"]),
                                       "key": bool(keys.get(normal_browser.place(browser, p["folder"])))}
                                      for p in chrome_profiles(src)]})
    return {"rows": rows}


def _without_etsy(store):
    return re.sub(r"-ETSY$", "", store, flags=re.IGNORECASE)


def logins(rows, needs, also_on, separate=False):
    """What the settings window says, as the logins of this laptop: [{vendor, stores, browser, profile, new}].

    A profile can only be signed in to one account of a shop, so the stores with the same profile have one login. In the
    bot's own Chrome each purchase account of the app has its own profile, so there the app says which stores belong
    together. ``new``: the app has to give these stores an account of their own first, because they have none, several, or
    one that other stores with another login have too. ``separate``: also when only another laptop has it."""
    account = {(_key(n["store"]), n["vendor"]): n["account"] for n in needs}
    groups = {}
    for r in rows:
        now = account[_key(r["store"]), r["vendor"]]
        where = (r["browser"], r["profile"]) if r["browser"] in normal_browser.BROWSERS else \
            (r["browser"], now if now and not r["browser"] else _without_etsy(r["store"]))
        groups.setdefault((r["vendor"], *where), []).append((r, now))
    out = []
    for (vendor, *_), members in groups.items():
        first, names = members[0][0], {now for _, now in members}
        name = next(iter(names))
        shared = any(name in {now for _, now in other} for key, other in groups.items()
                     if other is not members and key[0] == vendor)
        own_chrome = not first["browser"]
        out.append({"vendor": vendor, "stores": [r["store"] for r, _ in members], "browser": first["browser"],
                    "profile": first["profile"],
                    "new": len(names) > 1 or not name or (shared and not own_chrome)
                    or (bool(also_on.get((vendor, name))) and (separate or not own_chrome))})
    return out


def use_places(path, root=ROOT, http=requests, env=os.environ, say=print):
    """Keep where each store's purchase accounts are signed in: {"rows": [{store, vendor, browser, profile}], "separate"}.
    browser: chrome, msedge, blank (the bot's own Chrome) or "none" (nowhere yet)."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    finally:
        path.unlink(missing_ok=True)
    cfg = read_config(root)
    app = from_app(cfg, http)
    if "needs" not in app:
        raise SystemExit("The app has to be updated first: update the Main server, then start this again.")
    rows = [{**r, "browser": r.get("browser") or "", "profile": r.get("profile") or ""} for r in data["rows"]]
    if {(_key(r["store"]), r["vendor"]) for r in rows} != {(_key(n["store"]), n["vendor"]) for n in app["needs"]}:
        raise SystemExit("The stores of this laptop have changed in the app. Start this again.")
    names = {(b["browser"], p["folder"]): (b["label"], p["name"]) for b in browsers(root, env)["rows"] for p in b["profiles"]}
    if any(r["browser"] in normal_browser.BROWSERS and (r["browser"], r["profile"]) not in names for r in rows):
        raise SystemExit("A profile is no longer on this laptop. Start this again.")
    also_on = {(a["vendor"], a["name"]): a.get("also_on") for a in app["accounts"]}
    found = logins(rows, app["needs"], also_on, bool(data.get("separate")))
    if any(g["new"] for g in found):
        r = http.post(cfg["server"].rstrip("/") + "/api/v1/ingest/order-bot/buy-setup/", timeout=60,
                      headers={"Authorization": f"Bearer {cfg['token']}"},
                      json={"logins": [{"vendor": g["vendor"], "stores": g["stores"]} for g in found if g["new"]]})
        if r.status_code == 400:
            raise SystemExit(r.json().get("error") or "The app did not take the stores.")
        r.raise_for_status()
        app = r.json()
    account = {(_key(n["store"]), n["vendor"]): n["account"] for n in app["needs"]}
    chosen = {}
    for g in found:
        name = account[_key(g["stores"][0]), g["vendor"]]
        if not name or name in chosen:      # one account in two places: orders would be bought with the wrong login
            raise SystemExit(f"The app gave {', '.join(g['stores'])} no purchase account of their own. Choose one in Store "
                             "Settings, Auto Purchasing, then start this again.")
        shop, stores = SHOPS[g["vendor"]][0], ", ".join(g["stores"])
        if g["browser"] in normal_browser.BROWSERS:
            label, profile = names[g["browser"], g["profile"]]
            chosen[name] = {"browser": g["browser"], "profile": g["profile"], "profile_name": profile}
            say(f"  {stores}: {shop} in {label}, profile {profile} (purchase account {name}).")
        else:
            chosen[name] = {"browser": g["browser"]}
            say(f"  {stores}: {shop} " + ("in the bot's own Chrome" if not g["browser"] else "not signed in yet, nothing is bought")
                + f" (purchase account {name}).")
    cfg["account_browsers"] = chosen
    write_config(cfg, root)
    return 0


def save_key(root=ROOT, env=os.environ):
    """The key of the extension in SPH_BROWSER, SPH_PROFILE: SPH_KEY."""
    browser, profile, key = (str(env.get(k) or "").strip() for k in ("SPH_BROWSER", "SPH_PROFILE", "SPH_KEY"))
    key = key.split("=", 1)[-1].strip()  # copied as PLAYWRIGHT_MCP_EXTENSION_TOKEN=...
    if browser not in normal_browser.BROWSERS or not profile or not re.fullmatch(r"[A-Za-z0-9_-]{20,200}", key):
        raise SystemExit("This is not the key of the extension.")
    cfg = read_config(root)
    cfg["browser_keys"] = {**(cfg.get("browser_keys") or {}), normal_browser.place(browser, profile): key}
    write_config(cfg, root)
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
    window = getattr(session, "window", "Chrome")   # Chrome or Edge
    page = session.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
    except Exception as e:
        say(f"  {label} did not load ({type(e).__name__}). Open it yourself in the {window} window.")
    told = {
        "signed out": f"  Sign in to {label} in the {window} window. Tick 'Keep me signed in' if it asks.",
        "blocked": f"  {label} shows its error page. Wait a minute, then reload the page in the {window} window.",
        "unknown": f"  Look at the {window} window: {label} may ask you something there.",
    }
    said, same = "", 0
    for _ in range(int(minutes * 60000 // LOOK_EVERY_MS)):
        state, name = _state(session, shop)
        if state == "unknown" and getattr(session, "own_profile", False) and page.is_closed():
            state = "closed"    # in a person's profile the bot sees only its own tabs, and this was the shop's
        if state == "signed in":
            session.save_cookies()
            say(f"  Signed in to {label}{f' as {name}' if name else ''}.")
            return True
        if state == "closed":
            say(f"  {window} was closed before {label} was signed in.")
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


def sign_in(root=ROOT, http=requests, session_cls=BrowserSession, say=print, minutes=SIGN_IN_MINUTES, only=""):
    """Every purchase account of the web app (or only this one), each where a person said it is signed in, else in its
    own bot Chrome profile. The bot's Chrome, or its tab in a person's profile, closes by itself."""
    accounts = [a for a in info(root, http)["accounts"]
                if (a["name"] == only if only else a["browser"] != normal_browser.NONE)]
    if not accounts:
        say("  The app has no purchase account for US stores yet. Add one in Store Settings, Auto Purchasing.")
        return NOT_SIGNED_IN
    ready, refused = 0, False
    note = Path(root) / BROWSER_FILE
    os.environ[normal_browser.NOTE] = str(note)     # a browser that was closed before is closed again at the end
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
            refused = True
            say(f"  {e}")
    os.environ.pop(normal_browser.NOTE, None)
    if refused:     # the page that opened there says why: it stays open for the person
        note.unlink(missing_ok=True)
    else:
        normal_browser.close_opened(note, lambda text: say(f"  {text}"))
    return 0 if ready == len(accounts) else NOT_CONNECTED if refused else NOT_SIGNED_IN


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")    # a profile name can have a sign this window cannot show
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
    if args == ["browsers"]:
        print("RESULT " + json.dumps(browsers()))
        return 0
    if len(args) == 2 and args[0] == "use-places":
        return use_places(args[1])
    if args == ["save-key"]:
        return save_key()
    if args == ["sign-in"]:
        return sign_in(only=str(os.environ.get("SPH_BUY_ACCOUNT") or "").strip())
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
