"""Laptop agent: polls the web app for Auto Order Bot runs, runs the bot here, sends the results back.

Uses the same bearer-token ingest contract as the other laptop runners (token scope: order-bot).
It only calls run_us.py / run_au.py; the vendor checkout code is untouched.
Config: agent.json (see agent.example.json) or env ORDERBOT_SERVER / ORDERBOT_TOKEN.
"""
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

import requests

from core.softether import LaptopVpn
from core.vpn import DEFAULT_ACCOUNT, DEFAULT_IP, Vpn

ROOT = Path(__file__).resolve().parent
SCRIPTS = {"us": "run_us.py", "au": "run_au.py"}
STDOUT_LIMIT = 20000
# Job kinds this agent handles. "fetch_orders" downloads the marketplace orders file from the seller portal;
# "purchase" buys one order (its mapping carries Max Price, which this bot enforces).
KINDS = "run,fetch_orders,purchase,lookup_order,read_product"
BUYER_KINDS = KINDS + ",tracking"   # one-click US buying laptop: also reads the tracking of what it bought
# agent.json "fetch_only": this laptop downloads its own shop's orders, puts tracking numbers on them, and never buys
FETCH_KINDS = "fetch_orders,upload_tracking"
REPORT_IN_SECONDS = 30        # during a fetch: tell the app the laptop is on
UPDATE_CHECK_SECONDS = 60     # agent.json "auto_update": look for a newer bot between orders
EXIT_UPDATE = 75              # start.bat gets the new version and starts the bot again
EXIT_ALREADY_RUNNING = 76     # start.bat closes
ONE_BOT_PORT = 47613          # held while a fetch laptop's bot runs, so a second window does not start another
BUY_BOT_PORT = 47614          # the same for a one-click buying laptop (agent.json "buy_laptop")
BROWSER_FILE = "work/opened-browser.json"   # buying laptop: the browser windows the bot has to close after its work
BUSY_FILE = "work/busy.txt"    # one-click laptop: there while a job runs, so setup and sign-in do not come in between
LOG_DAYS = 14  # logs/agent-<date>.log: everything this window showed, kept two weeks
EXIT_MEANING = {
    0: "finished",
    1: "the bot stopped (crashed, was killed or was stopped from the web app)",
    2: "the order or mapping file was refused before Chrome opened",
    3: "Chrome did not start on the purchase account's profile",
    4: "the bot hit an unexpected error",
}
# Lines of the bot's output that tell the outcome or the problem; repeated in the summary after each run.
SUMMARY_MARKS = (" -> ", "FAILED at step", "STOPPED", "REJECTED", "Traceback", "Error:", "Laptop agent error")


def console_safe():
    """A Windows console cannot print every character (product titles, emoji): print '?' instead of crashing."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def summary_lines(text, limit=40):
    keep = [ln.rstrip() for ln in text.splitlines() if any(m in ln for m in SUMMARY_MARKS)]
    return keep[-limit:]


def load_config(path=ROOT / "agent.json"):
    cfg = {"server": "", "token": "", "poll_seconds": 5, "progress_seconds": 20, "python": sys.executable,
           # SoftEther VPN: connected when the agent starts; jobs run only from this public IP.
           "vpn_account": DEFAULT_ACCOUNT, "vpn_ip": DEFAULT_IP, "vpncmd": ""}
    if Path(path).exists():
        cfg.update(json.loads(Path(path).read_text(encoding="utf-8-sig")))
    cfg["server"] = (os.environ.get("ORDERBOT_SERVER") or cfg["server"]).rstrip("/")
    cfg["token"] = os.environ.get("ORDERBOT_TOKEN") or cfg["token"]
    if not cfg["server"] or not cfg["token"]:
        raise SystemExit("Set server and token in agent.json (copy agent.example.json).")
    cfg["regions"] = parse_regions(cfg.get("regions"))
    return cfg


def parse_regions(value):
    """agent.json "regions": ["us"] on the US laptop, ["au"] on the AU laptop (both: ["us", "au"]).

    The server then hands this laptop only orders of stores in those countries. Missing or empty: every
    country, as before (only safe when a single laptop runs the order bot).
    """
    if value in (None, "", []):
        return []
    items = value.replace(",", " ").split() if isinstance(value, str) else list(value)
    out = []
    for item in items:
        key = str(item).strip().lower()
        key = {"usa": "us", "aus": "au", "australia": "au"}.get(key, key)
        if key not in SCRIPTS:
            raise SystemExit(f'agent.json "regions" has {item!r}: use "us" and/or "au", e.g. "regions": ["us"].')
        if key not in out:
            out.append(key)
    return out


def _kill_tree(proc):
    """Stop the bot and the Chrome it started (Windows: the whole process tree)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, timeout=30)
        else:
            proc.terminate()
    except Exception:
        try:
            proc.terminate()
        except Exception:
            pass


def build_command(job, python, workdir):
    if job.get("kind") == "tracking":   # opens the orders that were bought and reads their tracking; buys nothing
        return [python, "run_tracking.py", "--orders", str(workdir / "orders.xlsx"), "--account", job["account"],
                "--accounts-file", str(workdir / "accounts.json"), "--output-dir", str(workdir / "output")]
    cmd = [python, SCRIPTS[job["region"]], "--marketplace", job["marketplace"],
           "--orders", str(workdir / "orders.xlsx"), "--mapping", str(workdir / "mapping.xlsx"),
           "--account", job["account"]]
    if job.get("store_name"):
        cmd += ["--store-name", job["store_name"]]   # picks the store's card (agent.json "store_cards")
    if job.get("kind") == "lookup_order":
        cmd.append("--lookup-orders")  # Recheck order ID: buys nothing
    elif job.get("kind") == "read_product":
        cmd.append("--read-products")  # the web app's scraper failed: read the page here, buys nothing
    elif job["place"]:
        cmd.append("--place")
    return cmd + ["--accounts-file", str(workdir / "accounts.json"), "--output-dir", str(workdir / "output")]


def laptop_profile(account_name):
    """The bot's own Chrome profile of a purchase account on a one-click buying laptop.

    Made from the account's name, which is the only thing that is different for every account: two Amazon accounts
    can both have the Chrome profile "Default" of two older laptops, and would share one sign-in here."""
    safe = re.sub(r"[^A-Za-z0-9 _-]+", "-", account_name).strip() or "account"
    return f"{safe[:60]}-{hashlib.sha256(account_name.encode()).hexdigest()[:6]}"


def own_profiles(path):
    """One-click buying laptop: every purchase account uses the profile that setup signed in to, not a folder, port
    or Chrome of the laptop the account was first added for."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    for vendors in data.values():
        for accounts in vendors.values():
            for a in accounts:
                a["chrome_profile"] = laptop_profile(a["name"])
                for key in ("user_data_dir", "chrome_path", "profile_directory", "debug_port"):
                    a.pop(key, None)
    Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")


def _default_fetcher(marketplace, dest_dir, root, wanted=None):
    """``wanted``: which orders the web app asks for (Etsy only)."""
    if marketplace == "reverb":  # the account's own fetch laptop, signed in to its shop
        from core.reverb_portal import fetch_reverb_file
        return fetch_reverb_file(dest_dir, root)
    if marketplace == "etsy":  # the same laptop, with the orders extension in the Etsy profile
        from core.etsy_portal import fetch_etsy_file
        return fetch_etsy_file(dest_dir, root, wanted=wanted)
    from core.portal import fetch_orders_file, load_portals, portal_config
    cfg = portal_config(load_portals(Path(root) / "portals.json"), marketplace)
    return fetch_orders_file(marketplace, cfg, dest_dir)


def _default_uploader(marketplace, orders_file, result_file, root, **watch):
    """Upload tracking, on the laptop that is signed in to the shop. Returns (how many are on it, why it stopped or '')."""
    from core.upload_tracking import read_orders
    if marketplace == "reverb":
        from core.reverb_tracking import Reverb as shop
    elif marketplace == "etsy":
        from core.etsy_tracking import Etsy as shop
    else:
        raise ValueError(f"This bot does not upload tracking to {marketplace}.")
    return shop().upload(read_orders(orders_file), result_file, root, **watch)


def vpn_for(cfg):
    """AU laptop and laptops set up by hand: core.vpn. One-click US laptops: the connection chosen in their setup."""
    if cfg.get("fetch_only") or cfg.get("buy_laptop"):
        return LaptopVpn.from_config(cfg, own_internet=bool(cfg.get("own_internet")))
    return Vpn.from_config(cfg)


def names(items):
    items = list(items)
    return " and ".join(filter(None, [", ".join(items[:-1]), *items[-1:]]))


class Agent:
    """``place``: the settings folder of a fetch laptop's account (see fetch_accounts), the bot's own folder otherwise."""

    def __init__(self, cfg, http=requests, sleep=time.sleep, popen=subprocess.Popen, root=ROOT,
                 fetcher=_default_fetcher, vpn=None, place=None, uploader=_default_uploader):
        self.cfg, self.http, self.sleep, self.popen, self.root = cfg, http, sleep, popen, Path(root)
        self.fetcher, self.uploader = fetcher, uploader
        self.place = Path(place) if place else self.root
        self.neighbours = []    # the other accounts of a fetch laptop
        self.vpn = vpn if vpn is not None else vpn_for(cfg)
        self.headers = {"Authorization": f"Bearer {cfg['token']}"}
        self.log_dir = self.root / "logs"
        self.update_checked = time.monotonic()  # start.bat has just looked for an update

    def say(self, msg="", stamp=True):
        """Print on the agent window with the time, and keep it in logs/agent-<date>.log."""
        now = datetime.now()
        lines = [f"{now:%H:%M:%S} {ln}" if ln.strip() and stamp else ln for ln in str(msg).split("\n")]
        text = "\n".join(lines)
        try:
            print(text, flush=True)
        except Exception:
            pass
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            with open(self.log_dir / f"agent-{now:%Y-%m-%d}.log", "a", encoding="utf-8") as fh:
                fh.write(text + "\n")
        except OSError:
            pass

    def prune_logs(self):
        cutoff = datetime.now() - timedelta(days=LOG_DAYS)
        for f in self.log_dir.glob("agent-*.log") if self.log_dir.exists() else []:
            try:
                if datetime.fromtimestamp(f.stat().st_mtime) < cutoff:
                    f.unlink()
            except OSError:
                pass

    def echo_output(self, path, pos, final=False):
        """Show the bot's new output lines on the agent window as they come. Returns the new read position."""
        try:
            with open(path, "rb") as fh:
                fh.seek(pos)
                data = fh.read()
        except OSError:
            return pos
        if not final:
            cut = data.rfind(b"\n")
            if cut < 0:
                return pos
            data = data[:cut + 1]
        text = data.decode("utf-8", errors="replace").rstrip()
        if text:
            # The bot's own lines already start with the date and time.
            self.say("\n".join("   | " + ln.rstrip() for ln in text.splitlines()), stamp=False)
        return pos + len(data)

    def tell_outcome(self, job, code, text):
        """After a run: a clear block with the exit code, what it means and the outcome / problem lines."""
        ok = code == 0
        head = (f"==== run {job['job_id']} {'FINISHED' if ok else 'STOPPED WITH A PROBLEM'} "
                f"(exit code {code}: {EXIT_MEANING.get(code, 'see the lines above')}) ====")
        lines = summary_lines(text)
        if not ok and not lines:
            lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()][-15:] or ["(the bot printed nothing)"]
        self.say("\n".join([head] + ["   " + ln for ln in lines] + ["=" * min(len(head), 100)]))

    def url(self, path):
        return self.cfg["server"] + path

    def next_job(self, kinds=None):
        params = {"kinds": kinds or (FETCH_KINDS if self.cfg.get("fetch_only") else
                                     BUYER_KINDS if self.cfg.get("buy_laptop") else KINDS)}
        if self.cfg.get("regions"):
            params["regions"] = ",".join(self.cfg["regions"])
        if self.cfg.get("fetch_only"):  # shown in the web app's Fetch laptops window
            params.update(self.laptop_info())
        elif self.cfg.get("buy_laptop"):  # shown in the web app's Buying laptops window
            params.update(self.buyer_info())
        r = self.http.get(self.url("/api/v1/ingest/order-bot/next-job/"), headers=self.headers,
                          params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        return data if data.get("job_id") else None

    def still_here(self):
        """This account's light in the web app stays on while the laptop works for another one. Takes no job."""
        try:
            self.next_job("none")
        except Exception:
            pass

    def laptop_info(self):
        from core.reverb_portal import saved_shop
        from laptop_update import current_version
        info = {"version": current_version(self.root), "shop": saved_shop(self.place),
                "profile": next(filter(None, map(self.cfg.get, ("chrome_profile_name", "chrome_profile",
                                                               "etsy_chrome_profile_name", "etsy_chrome_profile"))), "")}
        return {k: str(v) for k, v in info.items() if v}

    def buyer_info(self):
        """The bot version and the names of the stores that have a card here (never the digits)."""
        from laptop_update import current_version
        cards = self.cfg.get("store_cards") or {}
        return {"version": current_version(self.root), "cards": ",".join(n for n, c in cards.items() if c)}

    def update_due(self):
        """True when the web app has a newer bot (one-click laptops, looked up every minute, never during an order)."""
        if not self.cfg.get("auto_update") or time.monotonic() - self.update_checked < UPDATE_CHECK_SECONDS:
            return False
        self.update_checked = time.monotonic()
        from laptop_update import update_waiting
        return update_waiting(self.cfg, self.root, self.http)

    def download(self, path, dest):
        r = self.http.get(self.url(path), headers=self.headers, timeout=120)
        r.raise_for_status()
        Path(dest).write_bytes(r.content)

    @staticmethod
    def _files(out):
        """The result files read into memory: the file is open only for a moment, never during the upload,
        so the bot can always save its next result (Windows refuses to replace a file that is open)."""
        files = {}
        for kind, ext in (("done", "xlsx"), ("remaining", "xlsx"), ("log", "txt")):
            for p in out.glob(f"*-{kind}.{ext}"):
                try:
                    files[kind] = (p.name, p.read_bytes())
                except OSError:
                    pass
        return files

    def _post(self, path, data, out):
        r = self.http.post(self.url(path), headers=self.headers, data=data, files=self._files(out), timeout=120)
        r.raise_for_status()
        return r.json()

    def _cancelled(self, job):
        try:
            r = self.http.get(self.url(job["status_url"]), headers=self.headers, timeout=30)
            return r.status_code == 404 or r.json().get("status") == "cancelled"
        except Exception:
            return False

    def _complete(self, job, code, text, out):
        for _ in range(5):
            try:
                self._post(job["complete_url"], {"exit_code": code, "stdout": text[-STDOUT_LIMIT:]}, out)
                return
            except Exception:
                self.sleep(10)

    def watch(self, job, out):
        """During a job in the laptop's normal Chrome: what the person has to do there goes to the Orders page, and the app
        keeps hearing that this laptop is on. Returns what ends it."""
        from core import attention

        def tell(msg):  # "Action needed on the laptop" on the Orders page while the bot waits
            try:
                self._post(job["progress_url"], {"attention": msg}, out)
            except Exception:
                pass
        attention.set_notifier(tell)
        # A fetch can take minutes (Reverb's "please wait", a sign-in): keep telling the app this laptop is on.
        done = threading.Event()

        def report_in():
            while not done.wait(REPORT_IN_SECONDS):
                self._cancelled(job)  # the status check also marks the laptop as seen
                for seat in self.neighbours:
                    seat.still_here()
        threading.Thread(target=report_in, daemon=True).start()

        def stop():
            done.set()
            attention.set_notifier(None)
        return stop

    def take_own_ip(self):
        if isinstance(self.vpn, LaptopVpn):
            from fetch_accounts import take_ip
            why = take_ip(self.vpn, self.cfg.get("account") or "this account", lambda msg: self.say(f"  {msg}"))
            if why:
                raise RuntimeError(why)

    def run_upload(self, job):
        """Put the tracking numbers of this job on the marketplace. The outcome of each one goes to the app after every order."""
        work = self.root / "work" / job["job_id"]
        out = work / "output"
        out.mkdir(parents=True, exist_ok=True)
        code, text = 1, ""
        stop_watching = self.watch(job, out)

        def report():
            try:
                self._post(job["progress_url"], {}, out)
            except Exception:
                pass
        try:
            self.download(job["files"]["orders"], work / "orders.xlsx")
            self.take_own_ip()
            done, stopped = self.uploader(job["marketplace"], work / "orders.xlsx", out / f"{job['marketplace']}-done.xlsx",
                                          self.place, stop=lambda: self._cancelled(job), saved=report)
            code, text = (1 if stopped else 0), f"{done} tracking number(s) on {job['marketplace'].capitalize()}." + (
                f" Stopped: {stopped}" if stopped else "")
        except Exception as e:
            text = str(e) or type(e).__name__
            self.say(f"  upload failed: {type(e).__name__}: {text}")
        finally:
            stop_watching()
            (work / "orders.xlsx").unlink(missing_ok=True)      # customer names do not stay on the laptop
        self.say(f"  {'OK' if code == 0 else 'FAILED'}: {text}")
        self._complete(job, code, text, out)
        return code

    def run_fetch(self, job):
        """Download the orders file from the seller portal and upload it; the server imports and checks it."""
        work = self.root / "work" / job["job_id"]
        out = work / "output"
        out.mkdir(parents=True, exist_ok=True)
        code, text = 1, ""
        path = None
        stop_watching = self.watch(job, out)
        try:
            self.take_own_ip()
            wanted = {k: job[k] for k in ("since", "known") if job.get(k)}
            result = self.fetcher(job["marketplace"], work, self.place, **({"wanted": wanted} if wanted else {}))
            path, note = result if isinstance(result, tuple) else (result, "")
            path = Path(path)
            with open(path, "rb") as fh:
                r = self.http.post(self.url(job["upload_url"]), headers=self.headers, data={"note": note} if note else {},
                                   files={"file": (path.name, fh)}, timeout=180)
            try:
                body = r.json()
            except Exception:
                body = {}
            if r.status_code >= 400:
                text = f"Upload refused: {body.get('error') or body.get('detail') or r.status_code}"
            else:
                code, text = 0, body.get("message") or "Orders file uploaded."
                if " ".join(note.split())[:1000] not in text:  # the app's answer has the note in it already
                    text = f"{text} {note}"
        except Exception as e:
            text = str(e) or type(e).__name__
            self.say(f"  fetch failed: {type(e).__name__}: {text}")
        finally:
            stop_watching()
            # The orders file holds customer addresses: do not keep it on the laptop.
            if path is not None:
                Path(path).unlink(missing_ok=True)
        self.say(f"  {'OK' if code == 0 else 'FAILED'}: {text}")
        self._complete(job, code, text, out)
        return code

    def refuse_off_vpn(self, job):
        """Stop the job when the laptop is not on the VPN's public IP. Returns the exit code, or None to go on."""
        acct = self.vpn.account
        if isinstance(self.vpn, LaptopVpn):
            if self.cfg.get("fetch_only"):
                return None     # run_fetch takes the account's IP itself: Chrome has to be closed for it
            ok, msg = self.vpn.connect(lambda said: self.say(f"  {said}"))
            text = (f"STOPPED: {msg} Nothing was bought. Connect {acct} in SoftEther VPN Client on the buying laptop, then "
                    "try again. When its IP has changed for good, double-click 'US order bot settings' on the desktop and "
                    "choose the connection again.")
        else:
            ok, msg = self.vpn.check()
            text = (f"{msg} Nothing was bought or fetched. Connect {acct} in SoftEther VPN Client "
                    f"(or restart the order bot agent) and try again.")
        if ok:
            return None
        self.say(f"  {text}")
        out = self.root / "work" / job["job_id"] / "output"
        out.mkdir(parents=True, exist_ok=True)
        self._complete(job, 1, text, out)
        return 1

    def refuse_other_region(self, job):
        """A job for a country this laptop does not buy for (a server not yet updated ignores "regions"):
        stop it before anything opens. Returns the exit code, or None to go on."""
        regions = self.cfg.get("regions") or []
        region = str(job.get("region") or "").lower()
        if not regions or region in regions:
            return None
        text = (f"This laptop buys {', '.join(r.upper() for r in regions)} orders only (agent.json \"regions\"); "
                f"this is a {region.upper() or 'unknown country'} job. Nothing was bought or fetched. "
                f"Run it again so the {region.upper()} laptop takes it.")
        self.say(f"  {text}")
        out = self.root / "work" / job["job_id"] / "output"
        out.mkdir(parents=True, exist_ok=True)
        self._complete(job, 1, text, out)
        return 1

    def refuse_without_card(self, job):
        """One-click buying laptop: a store without its own card buys nothing (Amazon would pay with whichever card
        is selected there). Returns the exit code, or None to go on."""
        if not self.cfg.get("buy_laptop") or not (job.get("kind") == "purchase" or job.get("place")):
            return None
        from vendors.base import card_for_store
        store = job.get("store_name") or ""
        if card_for_store(store, self.root):
            return None
        text = (f"STOPPED: the buying laptop has no card for the store {store or '?'}. Nothing was bought. On that laptop, "
                "double-click 'US order bot settings' on the desktop and type the last 4 digits of the store's card.")
        self.say(f"  {text}")
        out = self.root / "work" / job["job_id"] / "output"
        out.mkdir(parents=True, exist_ok=True)
        self._complete(job, 1, text, out)
        return 1

    def run_job(self, job):
        refused = self.refuse_other_region(job)
        if refused is not None:
            return refused
        refused = self.refuse_off_vpn(job)
        if refused is not None:
            return refused
        if job.get("kind") == "fetch_orders":
            return self.run_fetch(job)
        if job.get("kind") == "upload_tracking":
            return self.run_upload(job)
        refused = self.refuse_without_card(job)
        if refused is not None:
            return refused
        work = self.root / "work" / job["job_id"]
        out = work / "output"
        out.mkdir(parents=True, exist_ok=True)
        stdout_path = work / "stdout.txt"
        attention_file = out / "attention.txt"
        attention_file.unlink(missing_ok=True)
        code = 1
        try:
            for kind, name in (("orders", "orders.xlsx"), ("mapping", "mapping.xlsx"), ("accounts", "accounts.json")):
                if kind != "mapping" or job.get("kind") != "tracking":
                    self.download(job["files"][kind], work / name)
            if self.cfg.get("buy_laptop"):
                own_profiles(work / "accounts.json")
            cmd = build_command(job, self.cfg["python"], work)
            with open(stdout_path, "w", encoding="utf-8") as so:
                # Unbuffered: each step reaches the file (and this window) as it happens.
                proc = self.popen(cmd, cwd=str(self.root), stdout=so, stderr=subprocess.STDOUT,
                                  env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
                                       "ORDERBOT_ATTENTION_FILE": str(attention_file),
                                       "ORDERBOT_BROWSER_FILE": str(self.root / BROWSER_FILE)})
                last = last_cancel = 0.0
                said = ""
                pos = 0
                while proc.poll() is None:
                    self.sleep(self.cfg.get("tick_seconds", 1))
                    pos = self.echo_output(stdout_path, pos)
                    # The bot is waiting for a person (sign-in / captcha): tell the web app at once.
                    try:
                        now_says = attention_file.read_text(encoding="utf-8").strip() if attention_file.exists() else ""
                    except OSError:
                        now_says = said
                    if now_says != said:
                        said = now_says
                        if said:
                            self.say(f"  ACTION NEEDED ON THIS LAPTOP: {said}")
                        try:
                            self._post(job["progress_url"], {"attention": said}, out)
                        except Exception:
                            pass
                    if time.monotonic() - last >= self.cfg["progress_seconds"]:
                        last = time.monotonic()
                        try:
                            self._post(job["progress_url"], {}, out)
                        except Exception:
                            pass
                    # Stop pressed on the Orders page: kill the bot within a few seconds.
                    if time.monotonic() - last_cancel >= self.cfg.get("cancel_seconds", 5):
                        last_cancel = time.monotonic()
                        if self._cancelled(job):
                            self.say(f"run {job['job_id']}: stopped from the web app (Stop on the Orders page)")
                            _kill_tree(proc)
                            break
                code = proc.wait()
            self.echo_output(stdout_path, pos, final=True)
        except Exception as e:
            self.say(f"Laptop agent error: {type(e).__name__}: {e}")
            with open(stdout_path, "a", encoding="utf-8") as fh:
                fh.write(f"Laptop agent error: {type(e).__name__}: {e}\n")
        finally:
            # Customer addresses and account emails do not stay on the laptop.
            (work / "orders.xlsx").unlink(missing_ok=True)
            (work / "accounts.json").unlink(missing_ok=True)
        text = stdout_path.read_text(encoding="utf-8", errors="replace")[-STDOUT_LIMIT:] if stdout_path.exists() else ""
        self.tell_outcome(job, code, text)
        self._complete(job, code, text, out)
        return code

    def start_line(self, job):
        kind = job.get("kind") or "run"
        if kind == "fetch_orders":
            return f"fetch {job['job_id']}: {job['marketplace']} orders file for {job.get('store_name', '')}"
        if kind == "upload_tracking":
            return f"upload {job['job_id']}: tracking numbers to {job['marketplace']} for {job.get('store_name', '')}"
        what = {"lookup_order": "RECHECK ORDER ID", "read_product": "READ PRODUCT PAGES", "tracking": "GET TRACKING"}.get(kind) \
            or ("PLACE ORDER" if job.get("place") else "dry run")
        from laptop_update import current_version
        version = current_version(self.root)[:7]   # one-click laptops: which version a failed order ran with
        return f"{kind} {job['job_id']}: {job['marketplace'] or job.get('store_name', '')} / {job['account']} ({what})" + (f", bot version {version}" if version else "")

    def run_one(self, job):
        """Run one job; an agent error is shown and sent to the web app instead of closing the agent."""
        self.say("")
        self.say(self.start_line(job))
        self.mark_busy(True)
        try:
            return self.run_job(job)
        except Exception as e:
            self.say(f"AGENT ERROR while running {job.get('job_id')}: {type(e).__name__}: {e}\n"
                     + traceback.format_exc().rstrip())
            out = self.root / "work" / str(job.get("job_id")) / "output"
            try:
                out.mkdir(parents=True, exist_ok=True)
                self._complete(job, 1, f"Laptop agent error: {type(e).__name__}: {e}", out)
            except Exception:
                pass
            return 1
        finally:
            self.mark_busy(False)

    def close_browsers(self):
        """Nothing waits any more: close the Chrome or Edge that the bot opened for its orders."""
        if not (self.root / BROWSER_FILE).exists():
            return
        from core.normal_browser import close_opened
        try:
            close_opened(self.root / BROWSER_FILE, self.say)
        except Exception as e:
            (self.root / BROWSER_FILE).unlink(missing_ok=True)
            self.say(f"the browser could not be closed ({type(e).__name__}: {e}). Close it on the laptop.")

    def mark_busy(self, busy):
        if not (self.cfg.get("buy_laptop") or self.cfg.get("fetch_only")):
            return
        path = self.root / BUSY_FILE
        try:
            if busy:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("working", encoding="utf-8")
            else:
                path.unlink(missing_ok=True)
        except OSError:
            pass

    def ask(self, seat, failing):
        """The next job of this account, or None. A problem is told once, not every few seconds."""
        who = f"{seat.cfg.get('account')}: " if self.neighbours else ""
        try:
            job = seat.next_job()
        except Exception as e:
            if seat not in failing:
                failing.append(seat)
                if getattr(getattr(e, "response", None), "status_code", 0) in (401, 403) and who:
                    self.say(f"{who}this laptop does not fetch these orders any more. The account was removed in the web "
                             "app, or a newer setup file was made for it.")
                else:
                    self.say(f"{who}cannot reach the server (will keep trying): {type(e).__name__}: {e}")
            return None
        if seat in failing:
            failing.remove(seat)
            self.say(f"{who}server reachable again")
        return job

    def loop(self, others=()):
        """``others``: the other accounts of a fetch laptop. The laptop does one job at a time, the accounts take turns."""
        seats = [self, *others]
        for seat in seats:
            seat.neighbours = [s for s in seats if s is not seat]
        self.prune_logs()
        self.mark_busy(False)  # left behind when the laptop was switched off during a job
        (self.root / BROWSER_FILE).unlink(missing_ok=True)  # the same; these windows are gone, their numbers can be others now
        if self.cfg.get("fetch_only"):  # connected right before a fetch: Chrome may be open now
            for seat in seats:
                if seat.vpn.account:
                    self.say(f"  {seat.cfg.get('account')} uses the SoftEther connection {seat.vpn.account} "
                             f"(IP {seat.vpn.ip}).")
        else:
            if self.vpn.enabled:
                self.say(f"Connecting SoftEther VPN {self.vpn.account} (expect public IP {self.vpn.ip})...")
            ok, msg = self.vpn.connect()
            self.say(("  " if ok else "  WARNING: ") + msg + ("" if ok else " Jobs will be stopped until it is connected."))
        self.say(f"Order bot laptop agent polling {self.cfg['server']} (Ctrl+C to stop). "
                 f"This window is also saved in {self.log_dir}")
        if self.cfg.get("fetch_only"):
            self.say(f"  Fetches the orders of {names(s.cfg.get('account') or 'this account' for s in seats)} when you "
                     "click Fetch in the web app, and puts tracking numbers on Reverb and Etsy when you click Upload. This "
                     "laptop never buys anything.")
        elif self.cfg.get("regions"):
            self.say(f"  Buys orders of {' and '.join(r.upper() for r in self.cfg['regions'])} stores only "
                     f"(agent.json \"regions\").")
        else:
            self.say('  Buys orders of every country. With an AU and a US laptop, set "regions" in agent.json '
                     '(["au"] or ["us"]) on each.')
        from fetch_accounts import on_hold
        failing, held = [], False
        while True:
            if self.update_due():   # before the next order is taken, so waiting orders get the newest bot too
                self.close_browsers()
                self.say("A newer version of the bot is ready: restarting with it.")
                return EXIT_UPDATE
            if self.cfg.get("fetch_only") and on_hold(self.root):
                if not held:
                    self.say("Someone signs in on this laptop now: the bot waits until that is done.")
                held = True
                for seat in seats:
                    seat.still_here()
                self.sleep(self.cfg["poll_seconds"])
                continue
            held = False
            for seat in seats:
                job = self.ask(seat, failing)
                if job:
                    seats = [s for s in seats if s is not seat] + [seat]
                    seat.run_one(job)
                    self.say("waiting for the next job...")
                    break
            else:
                self.close_browsers()
                self.sleep(self.cfg["poll_seconds"])


def hold_one_bot(port=ONE_BOT_PORT):
    """The open socket that marks 'the bot is running on this laptop', or None when another window has it."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", port))
        s.listen(1)
        return s
    except OSError:
        s.close()
        return None


def other_accounts(cfg, root=ROOT):
    """The accounts of a fetch laptop after the first one, each as an agent with its own token, profiles and IP."""
    from fetch_accounts import folders

    places = [folder for folder in folders(root).values() if folder != Path(root)]
    configs = [load_config(folder / "agent.json") for folder in places]
    everyone = [cfg, *configs]
    for c in everyone:
        c["own_internet"] = any(o.get("vpn_account") for o in everyone)
        c["other_tokens"] = [o["token"] for o in everyone if o is not c]
    return [Agent(c, root=root, place=place) for c, place in zip(configs, places)]


def main():
    console_safe()
    try:
        cfg = load_config()
        others = other_accounts(cfg) if cfg.get("fetch_only") else []
        agent = Agent(cfg)
    except SystemExit as e:
        print(f"AGENT DID NOT START: {e}")
        return 1
    port = ONE_BOT_PORT if agent.cfg.get("fetch_only") else BUY_BOT_PORT if agent.cfg.get("buy_laptop") else 0
    held = hold_one_bot(port) if port else True
    if held is None:
        print("The bot is already running on this laptop in another window. This one closes.")
        return EXIT_ALREADY_RUNNING
    try:
        return (agent.loop(others) if others else agent.loop()) or 0
    except KeyboardInterrupt:
        agent.say("Agent stopped (Ctrl+C).")
        return 0
    except BaseException as e:
        agent.say("\n".join(["=" * 70, f"AGENT CRASHED: {type(e).__name__}: {e}", traceback.format_exc().rstrip(),
                             "=" * 70]))
        return 1


if __name__ == "__main__":
    sys.exit(main())
