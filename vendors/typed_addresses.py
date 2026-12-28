"""US shops: the addresses the bot typed itself into a purchase account's address book, newest first.

For the next order the bot types the new customer over one of these, so the account does not get a new address for every
customer. The account's own address, or the billing address of its card, is never in this list. The list is on the
laptop in work/bot-addresses.json (git-ignored, kept by updates). When it has nothing for an account, the bot adds one
new address and uses that one from then on. eBay US also knows the older ones: their phone is their ZIP code
(ebay_us.py, edit_typed_address).
"""
import json
import logging
import os
from types import SimpleNamespace

import core.browser

from .base import _norm, address_keys

log = logging.getLogger("orderbot")

MOST = 10   # per purchase account


def _file():
    return core.browser.ROOT / "work" / "bot-addresses.json"


def _read():
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _account(account):
    return f"{account.vendor}|{account.chrome_profile or account.name}".lower()


def typed(account, keep=()):
    """[{"name", "address1", "postcode"}] typed for this account, newest first, without the names in ``keep``."""
    kept = [f" {_norm(k)} " for k in keep if _norm(k)]
    rows = _read().get(_account(account))
    return [r for r in (rows if isinstance(rows, list) else []) if isinstance(r, dict) and len(words(r)) >= 3
            and not any(k in f" {_norm(r['name'])} " for k in kept)]


def words(row):
    """What the address's row in the shop's list must all show: the name, postcode, house number and street name."""
    line = SimpleNamespace(address1=str(row.get("address1") or ""), postcode=str(row.get("postcode") or "").split("-")[0])
    name = _norm(str(row.get("name") or ""))
    return [name, *(k for _, k in address_keys(line))] if name else []


def remember(account, line, instead_of=None):
    """The customer's address is saved in the account now (in place of the row ``instead_of``)."""
    new = {"name": line.ship_name, "address1": line.address1, "postcode": line.postcode}
    data = _read()
    rows = data.get(_account(account))
    data[_account(account)] = [new] + [r for r in (rows if isinstance(rows, list) else []) if r not in (new, instead_of)][:MOST - 1]
    path = _file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".new")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)
    except OSError as e:
        log.warning("      the typed address could not be noted (%s): the next order adds a new one", e)


def left_over(before, after, wanted):
    """Names of the fields that still show the earlier customer's value instead of this customer's."""
    left = [what for what, old in before.items()
            if _norm(old) and _norm(after.get(what)) == _norm(old) != _norm(wanted.get(what))]
    # Two customers in one city, and the shop writes "Saint Louis" where the order says "St Louis".
    if "city" in left and set(_norm(before["city"]).split()) & set(_norm(wanted.get("city")).split()):
        left.remove("city")
    return left
