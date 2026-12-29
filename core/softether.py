"""The internet address (IP) of a one-click US laptop: exactly one SoftEther connection, chosen in the setup.

A connection stays as the person made it in SoftEther VPN Client (server, user, password). The bot only turns the
connections on and off with its command-line tool, and looks at the IP the shops will see before it opens one.

agent.json keys: ``vpn_account`` (the connection, "" = the laptop's own internet) and ``vpn_ip`` (its IP, checked before
every job). The AU laptop uses ``core.vpn`` directly and is not changed by this.
"""
import csv
import io
import re

from .vpn import Vpn, find_vpncmd, public_ip

LOOK_SECONDS = 3
CHANGE_SECONDS = 60     # the internet goes through a connection a few seconds after it says connected


class LaptopVpn(Vpn):
    """``own_internet``: another account on this laptop has a connection, so an account without one first needs every
    connection off. Without it, a laptop that has no connection chosen is left alone completely."""

    def __init__(self, account="", ip="", vpncmd="", *, finder=find_vpncmd, own_internet=False, **kw):
        super().__init__(account, ip, vpncmd, finder=finder, **kw)
        self.vpncmd = self.vpncmd or finder(vpncmd)
        self.own_internet = own_internet and not self.account

    @property
    def enabled(self):
        return bool(self.account) or self.own_internet

    def connections(self):
        """[{name, server, on}] of the SoftEther VPN Client on this laptop. Read only."""
        if not self.vpncmd:
            return []
        try:
            out = self.run([self.vpncmd, "localhost", "/CLIENT", "/CSV", "/CMD", "AccountList"], capture_output=True,
                           timeout=30).stdout
        except Exception:
            return []
        text = out if isinstance(out, str) else (out or b"").decode("utf-8", "replace")
        # A line for the client, an empty line, the headings, then: name, status, server, hub, network adapter.
        rows = [row for row in csv.reader(io.StringIO(text)) if len(row) >= 5][1:]
        return [{"name": row[0], "server": re.sub(r"(:\d+)?\s*\(.*$", "", row[2]).strip(),
                 "on": row[1].strip().lower() != "offline"} for row in rows if row[0]]

    def check(self):
        """(ok, message): ok when the shops would see this account's IP now. Changes nothing."""
        if not self.own_internet:
            return super().check()
        on = [c["name"] for c in self.connections() if c["on"]]
        if on:
            return False, f"The SoftEther connection {on[0]} is still on, and this account uses the laptop's own internet."
        return True, "The laptop uses its own internet."

    def _wait_ip(self, good):
        """The IP as soon as ``good(ip)``, else the last one seen."""
        ip = ""
        for _ in range(CHANGE_SECONDS // LOOK_SECONDS):
            ip = public_ip(self.http)
            if ip and good(ip):
                break
            self.sleep(LOOK_SECONDS)
        return ip

    def _only_this_one(self, say, found):
        """Turn off every other connection, then this one on. Returns (why that did not work or '', the IP before this
        connection was turned on)."""
        others = [c["name"] for c in found if c["on"] and c["name"] != self.account]
        before = public_ip(self.http)
        for name in others:
            say(f"Turning off the connection {name}.")
            self._vpncmd("AccountDisconnect", name)
        if not self.account or any(c["on"] and c["name"] == self.account for c in found):
            return "", before
        if others:  # the laptop's own IP comes back first: it must not be taken for the one of the new connection
            theirs = before
            before = self._wait_ip(lambda ip: ip != theirs)
        say(f"Connecting {self.account}...")
        self._vpncmd("AccountConnect", self.account)
        waited = 0
        while not self.session_established():
            if waited >= self.wait_seconds:
                self._vpncmd("AccountDisconnect", self.account)
                return (f"The SoftEther connection {self.account} does not connect. Connect it once by hand in SoftEther "
                        "VPN Client to see why."), before
            self.sleep(LOOK_SECONDS)
            waited += LOOK_SECONDS
        return "", before

    def _missing(self, found):
        if not self.vpncmd:
            return "SoftEther VPN Client was not found on this laptop."
        if self.account and self.account not in [c["name"] for c in found]:
            return (f"The SoftEther connection {self.account} is not on this laptop. Run the setup file again and choose "
                    "another one.")
        return ""

    def connect(self, say=lambda text: None):
        """(ok, message): this connection on, every other one off, and the IP is the one from the setup."""
        ok, msg = self.check()
        if ok or not self.enabled:
            return ok, msg
        found = self.connections()
        why = self._missing(found)
        if not why:
            why, before = self._only_this_one(say, found)
        if why:
            return False, why
        if not self._wait_ip(lambda ip: ip == self.ip if self.account else ip != before):
            return False, "This laptop has no internet now."
        return self.check()

    def choose(self, say=lambda text: None):
        """The setup: turn this connection on and find out its IP. {ok, ip, why}; ``why`` can also be a warning."""
        found = self.connections()
        why = self._missing(found) if self.account else ""
        if why:
            return {"ok": False, "ip": "", "why": why}
        on = [c["name"] for c in found if c["on"]]
        changes = self.account not in on if self.account else bool(on)
        why, before = self._only_this_one(say, found)
        if why:
            return {"ok": False, "ip": "", "why": why}
        ip = self._wait_ip(lambda seen: not changes or seen != before)
        if not ip:
            return {"ok": False, "ip": "", "why": "There is no internet with this choice. Choose another one."}
        return {"ok": True, "ip": ip, "why": "The IP did not change." if changes and ip == before else ""}
