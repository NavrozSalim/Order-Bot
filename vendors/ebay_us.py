"""eBay US: the same checkout as eBay AU (vendors.ebay_au), on ebay.com.

1. Product page: stock, price and quantity as for every vendor, then **Buy It Now** (eBay's postage calculator
   is AU-only here; eBay refuses an address it does not ship to at checkout).
2. Checkout, "Ship to": **Change** -> **Add a new address** -> the customer's name, street, city, state, ZIP code;
   the phone box gets the customer's ZIP code (never their phone number); "Save as primary address" unticked.
   When eBay then offers "We recommend" / "You provided", **You provided** (the address as typed) is kept.
3. Review: quantity, the delivery option by the 7-day rule, Order total within Max Total (as eBay AU).
4. Only with --place, paid with the store's own card when agent.json "store_cards" names one for this store
   ({"WMS": "5460", ...}: one eBay account, a different saved card per store); otherwise the way agent.json
   "ebay_us_payment" says:
   * "6321" (the last 4 digits of a card saved on the eBay account): that card is ticked, then **Confirm and pay**.
     When eBay asks for the card's security code, the person at the laptop types it; the bot never types card
     details.
   * "paypal": PayPal with the American Express card, as eBay AU.
   Not set: nothing is paid and the line says so.
"""
import json
import logging
import re

from core.attention import wait_for_human
from core.browser import ROOT
from .base import ChallengeError, VendorError, click_loc, find_required, first_visible, settle
from .ebay_au import EbayAU, _where

log = logging.getLogger("orderbot")


def payment_setting():
    """agent.json "ebay_us_payment": "paypal", the last 4 digits of a saved card, or "" (not set)."""
    try:
        data = json.loads((ROOT / "agent.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return ""
    return str(data.get("ebay_us_payment", "") or "").strip().lower()


class EbayUS(EbayAU):
    name = "ebay"
    region = "us"
    SITE = "ebay.com"
    COUNTRY_WORD = "states"  # "United States" once per address
    KEEP_PROVIDED = True     # eBay's address check: "You provided" (the customer's address), never "We recommend"

    def set_delivery_postcode(self, page, line):
        """eBay's postage calculator the bot knows is the AU one; on eBay US the address is checked at checkout."""
        self.postage = None

    def submit_order(self, page):
        digits = self.store_card()      # the store's own card comes first
        if digits:
            log.info("      store %s pays with its card ending in %s (agent.json \"store_cards\")", self.store_name, digits)
        else:
            how = payment_setting()
            if how == "paypal":
                return super().submit_order(page)
            digits = re.sub(r"\D", "", how)
        if len(digits) != 4:
            raise VendorError(f'eBay US payment is not set for store {self.store_name or "?"}: add it to "store_cards" '
                              '(e.g. "store_cards": {"WMS": "5460"}) or set "ebay_us_payment": "<last 4 digits of the '
                              'saved card>" (or "paypal") in agent.json on the laptop; nothing paid')
        self._done_page = page
        self.choose_saved_card(page, digits)
        self.security_code(page)
        pay = find_required(page, self.place_selectors)
        if pay is None:
            raise VendorError("'Confirm and pay' not found after choosing the card; nothing paid; " + _where(page))
        log.info("      click Confirm and pay")
        click_loc(page, pay)  # ---- money moves from here on: never raise below this line
        try:
            settle(page, 3000)
            self._done_page = self.wait_for_success(page.context, page) or page
        except Exception as e:
            log.info("      after Confirm and pay: %s: %s", type(e).__name__, str(e)[:150])

    def security_code(self, page):
        """eBay may ask for the saved card's security code: the person at the laptop types it."""
        if first_visible(page, SECURITY_CODE, 1500) is None:
            return

        def empty():
            loc = first_visible(page, SECURITY_CODE, 500)
            try:
                return loc is not None and not (loc.input_value() or "").strip()
            except Exception:
                return False
        if empty() and not wait_for_human(page, f"eBay asks for the card's security code ({self.account.chrome_profile} "
                                                "profile): type it in the window, the bot does not", empty):
            raise ChallengeError("eBay asked for the card's security code; nobody typed it in time (nothing paid)")


SECURITY_CODE = ["input[name*='securityCode' i]", "input[id*='securityCode' i]", "input[name*='cvv' i]",
                 "input[id*='cvv' i]", "input[autocomplete='cc-csc']"]
