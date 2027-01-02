"""Amazon US. Selectors are best-effort; tune with a supervised dry-run."""
import logging
import re
import time
from datetime import date
from decimal import Decimal

from core import delivery as dl
from core.address import split_name, state_code
from core.price import parse_price
from core.stock import IN_STOCK_NO_NUMBER, parse_stock
from .base import (goto, click_loc, scroll_to, type_into, Vendor, VendorError, body_text, choose_state, click_optional,
                   click_required, fill_field, card_shown, listed_cards, shown_card,
                   address_choices, find_required, first_visible, page_buttons, settle, wait_visible)
from . import product_id, typed_addresses

log = logging.getLogger("orderbot")


class Amazon(Vendor):
    name = "amazon"
    region = "us"
    base = "https://www.amazon.com"
    # Amazon US: the customer's ZIP is not typed in "Deliver to". That opened every product page twice and changed
    # the account's location for every order. Checkout has the customer's address and stops an order Amazon cannot
    # deliver, delivers too late or charges too much for.
    sets_postcode = False
    # The page must show the ASIN of the order's product link (product_id.py).
    checks_product_id = True
    SHOP, ID_NAME, ID_JS = "Amazon", "ASIN", product_id.AMAZON_ID_JS
    # The next customer is typed over an address the bot typed for an earlier one (typed_addresses.py).
    reuses_typed = True
    _no_address_list = False
    _elsewhere = 0   # items Amazon counts at the top of the page that are not in its cart (clear_cart)
    stock_selectors = ["#availability", "#availabilityInsideBuyBox_feature_div", "#outOfStock"]
    price_selectors = ["#corePrice_feature_div .a-offscreen", "#corePriceDisplay_desktop_feature_div .a-offscreen",
                       "#apex_desktop .a-price .a-offscreen", "#price_inside_buybox", "#priceblock_ourprice"]
    qty_selectors = ["select#quantity", "#quantity"]
    add_selectors = ["#add-to-cart-button", "input[name='submit.add-to-cart']"]
    # "Delete" under each item; carts drawn with a quantity stepper may only show its trash button.
    cart_remove = ["input[value='Delete']", "input[name^='submit.delete-active']", "span[data-action='delete-active'] input",
                   "span[data-action='delete'] input", "input[data-action='delete']",
                   "#sc-active-cart button[aria-label^='Delete ' i]", "#sc-active-cart button[aria-label^='Remove ' i]"]
    order_re = re.compile(r"\b\d{3}-\d{7}-\d{7}\b")
    place_selectors = ["input[name='placeYourOrder1']", "#placeOrder input", "#placeOrder", "#submitOrderButtonId input",
                       "#bottomSubmitOrderButtonId input", "span.a-button:has-text('Place your order') input.a-button-input",
                       "input[aria-labelledby*='placeOrder' i]", "button:text-is('Place your order')"]
    # All items of one marketplace order in one cart and one checkout. Amazon may still split it into several
    # orders (items from different sellers or warehouses): read_order_numbers matches each item to its order.
    multi_item_cart = True

    @property
    def cart_url(self):
        return self.base + "/gp/cart/view.html"

    def read_stock(self, page):
        """"In stock" / "Only 3 left" as usual. Amazon also sells items shown only as "Usually dispatched within
        4 to 5 days" (no stock words): those count as in stock when Add to Cart is there, up to the largest
        quantity Amazon lets you pick."""
        n = super().read_stock(page)
        if n is not None:
            return n
        text = _availability_text(page)
        if parse_stock(text) == 0 or first_visible(page, self.add_selectors, 1500) is None:
            return None
        most = _max_quantity(page)
        if DISPATCH_RE.search(text):
            log.info("      availability %r: in stock (quantity list up to %s)", text[:60], most or "-")
            return most or IN_STOCK_NO_NUMBER
        if not text.strip() and most:
            log.info("      no availability text; Add to Cart and a quantity list up to %d", most)
            return most
        return None

    def clear_cart(self, page):
        """Empty the cart, then check Amazon's own cart count (top of the page) is 0. A cart Amazon draws
        differently (no Delete button the bot knows) is not taken for empty: the order stops instead."""
        super().clear_cart(page)
        if self.challenge(page):   # a check page came instead of the cart: not an empty cart
            self.guard(page)
            super().clear_cart(page)
        self._elsewhere = 0
        count, holds = _cart_count(page), ""
        if count and self.region == "us":
            count, holds = self.remove_what_is_left(page, count)
        if count:
            raise VendorError(f"Amazon's cart still holds {count} item(s) after emptying it; nothing added or bought "
                              f"(empty the purchase account's cart by hand){holds}")

    def remove_what_is_left(self, page, count):
        """Amazon counts items, but the cart page has no Delete button the bot knows: it is drawn late, or another way for
        this account. The page's own controls are looked at (_CART_JS). Returns (items left, what the cart shows)."""
        cart = {}
        for _ in range(CART_ITEMS_REMOVED):
            cart = _wait_for_cart(page)
            if not cart.get("remove"):
                break
            log.info("      cart: %d item(s) left, click %r", count, cart["remove"])
            click_loc(page, page.locator("[data-sellerpilot-remove]").first)
            settle(page, 1500)
            goto(page, self.cart_url)
            settle(page)
            self.guard(page)
            count = _cart_count(page)
            if not count:
                return 0, ""
        others = " and ".join(cart.get("others") or [])
        if cart.get("empty") or cart.get("bare"):
            # Amazon Fresh, Whole Foods and the like have a cart of their own, which is counted at the top too. It has its
            # own checkout and is left alone. check_own_cart only lets the order go on when Amazon's normal cart shows
            # exactly this order's items.
            log.info("      Amazon's normal cart is empty. The %d item(s) it counts are in the %s cart of this account, "
                     "which is left alone. The order goes on", count, others or "other")
            self._elsewhere = count
            return 0, ""
        log.info("      cart page: %s; normal cart: %r; %s", cart.get("drawn") or "not read", cart.get("text") or "",
                 page_buttons(page))
        return count, (f"; in the cart: {', '.join(cart['items'])}" if cart.get("items") else "") + (
            f"; this account also has an {others} cart: empty that one too" if others else "")

    def fill_shipping(self, page, line):
        self.cart_to_checkout(page, line)
        self._ship_name = line.ship_name
        self._edit_tried = False
        self.edited_address = ""
        self.typed_over = None
        self._no_address_list = False
        log.info("      address form")
        self.open_new_address_form(page)
        before = self.earlier_customer(page) if self.reuses_typed and self.edited_address else {}
        # Country first and only when it differs: choosing a country redraws the form and clears it.
        self.set_country(page, line)
        fill_field(page, _inp("enterAddressFullName"), line.ship_name, "full name")
        # Amazon US: the customer's ZIP code goes in the phone box, never their phone number. Amazon AU: the
        # customer's phone; a blank one (Etsy files have none) is left blank, and when Amazon insists on one,
        # "Use this address" reports Amazon's own message and the order stops there.
        phone = self.phone_for_form(line)
        fill_field(page, _inp("enterAddressPhoneNumber"), phone, "phone", required=bool(phone))
        fill_field(page, _inp("enterAddressLine1"), line.address1, "address 1")
        self.pick_suggestion(page, [line.address1[:10]])  # street autocomplete: keep what was typed if none
        log.info("      address 2 / postcode")
        if line.address2:
            fill_field(page, _inp("enterAddressLine2"), line.address2, "address 2", required=False)
        else:
            old = first_visible(page, _inp("enterAddressLine2"), 1000)
            if old is not None and _value(page, _inp("enterAddressLine2")):
                old.fill("")  # an edited old address may have a line 2 the customer does not
        # Amazon AU: postcode first, then the suburb is picked from the suburbs of that postcode.
        loc = first_visible(page, _inp("enterAddressPostalCode"), 5000)
        if loc is not None:
            type_into(page, loc, line.postcode)
            settle(page, 1200)  # Amazon loads the suburbs for the postcode (set_suburb waits for the list)
        log.info("      suburb")
        self.set_suburb(page, line)
        log.info("      state")
        state = _value(page, STATE_FIELDS)
        if self.reuses_typed and state and state_code(state, line.country) != line.state_code:
            choose_state(page, STATE_FIELDS, line)   # Amazon US keeps the earlier customer's state in the form
        elif not state:  # Amazon AU sets the state from postcode + suburb
            try:
                choose_state(page, STATE_FIELDS, line)
            except VendorError:
                pass  # the review page is checked later
        if loc is None:
            fill_field(page, _inp("enterAddressPostalCode"), line.postcode, "postcode")
        self.refill_cleared(page, line)
        self.check_nothing_left(page, line, before)
        log.info("      save address (Use this address)")
        self.save_new_address(page)
        if re.search(r"did you mean|suggested address|verify your address", body_text(page), re.I):
            # Amazon suggests a corrected address: keep exactly what the customer entered.
            if not click_optional(page, KEEP_ENTERED_ADDRESS, 4000):
                raise VendorError("Amazon suggested a different address; not confirmed; " + page_buttons(page))
            settle(page, 2000)
        if self.reuses_typed:
            typed_addresses.remember(self.account, line, self.typed_over)
        log.info("      address list / payment")
        self.address_to_review(page, line)
        self.recover_checkout_error(page, line)
        log.info("      review page")
        if find_required(page, self.place_selectors) is None:
            raise VendorError("review page with 'Place your order' not reached; " + page_buttons(page))
        log.info("      check the customer's address on the review page")
        self.confirm_address_shown(page, line)
        self.check_item_count(page, line, "review page")
        self.pay_with_store_card(page, line)

    def cart_to_checkout(self, page, line):
        """Open the cart and click Proceed to checkout. Amazon can send the visitor to a check page (captcha, "Continue
        shopping") before or after that click: a person answers it (guard waits), then the cart is opened again unless
        Amazon went on to the checkout itself. Nothing is ordered up to here, so starting over is safe."""
        for _ in range(CHECKS_PER_CHECKOUT):
            goto(page, self.cart_url)
            settle(page)
            self.human_waited = False
            self.guard(page)
            if self.human_waited and not in_checkout(page):
                continue   # the page after the check is not always the cart
            if not in_checkout(page):
                if not self._elsewhere:
                    self.check_item_count(page, line, "cart")
                try:
                    if self._elsewhere:
                        self.check_own_cart(page, line)
                    click_required(page, OWN_CHECKOUT if self._elsewhere else PROCEED_TO_CHECKOUT, "Proceed to checkout")
                except VendorError:
                    if not self.challenge(page):
                        raise
                self.human_waited = False
                self.guard(page)
                if self.human_waited and not in_checkout(page):
                    continue
            return
        raise VendorError(f"Amazon showed a check page {CHECKS_PER_CHECKOUT} times on the way to checkout; not ordered")

    def check_own_cart(self, page, line):
        """The account has items in another cart too (Amazon Fresh). Amazon's normal cart must hold exactly this order's
        quantity, and the number at the top of the page must have grown by it. Anything else is not ordered."""
        want, end = int(getattr(line, "buy_qty", 0) or 0), time.time() + CART_WAIT_S
        while True:
            try:
                own = page.evaluate(_OWN_CART_JS) or {}
            except Exception:
                own = {}   # the page is still loading
            counted = _cart_count(page)
            if want > 0 and own.get("counts") == [want] and counted == self._elsewhere + want:
                log.info("      Amazon's normal cart shows %d item(s), order quantity %d", want, want)
                return
            if self.challenge(page):
                raise VendorError("a check page came instead of the cart")   # cart_to_checkout lets a person answer it
            if time.time() >= end:
                break
            page.wait_for_timeout(500)
        log.info("      normal cart: %r", own.get("text") or "")
        shows = " and ".join(str(n) for n in own.get("counts") or []) or "no number of"
        raise VendorError(f"Amazon's normal cart shows {shows} item(s) and the top of the page counts {counted}, but this "
                          f"order is for {want} and {self._elsewhere} item(s) are in another cart of the account, for "
                          "example Amazon Fresh; not ordered (empty both carts by hand)")

    @staticmethod
    def check_item_count(page, line, where):
        """Only this order's product, in its quantity: when Amazon shows a number of items ("Subtotal (1 item)",
        "Items (2)") it must be the quantity bought. Nothing extra (an offer added on "Before you go") is paid for.
        When Amazon shows no count, nothing is checked here (Max Total still guards the price)."""
        want = int(getattr(line, "buy_qty", 0) or 0)
        if want <= 0:
            return
        m = ITEM_COUNT_RE.search(body_text(page))
        if not m:
            return
        got = int(m.group(1) or m.group(2))
        log.info("      %s shows %d item(s), order quantity %d", where, got, want)
        if got != want:
            raise VendorError(f"the {where} shows {got} item(s) but this order is for {want}; not ordered "
                              "(check the purchase account's cart)")

    def pay_with_store_card(self, page, line):
        """One Amazon account, a different saved card per store (agent.json "store_cards"): the review page must pay
        with this store's card. When it shows another card, the payment method is changed to the store's card
        (Change -> tick the card -> Use this payment method) and the review page is read again. Nothing is ordered
        unless the review page shows the store's card. A store with no card set pays with Amazon's selected card."""
        digits = self.store_card()
        if not digits:
            if self.store_name:
                log.info("      store %s has no card in agent.json \"store_cards\": Amazon's selected card pays",
                         self.store_name)
            if self.region == "us":     # only noted, for the web app's Excel export
                self.paid_with = shown_card(_payment_text(page))
            return
        if card_shown(_payment_text(page), digits):
            log.info("      review page pays with the card ending in %s (store %s)", digits, self.store_name)
            self.paid_with = f"Card-{digits}"
            return
        log.info("      review page shows %r, not the card ending in %s (store %s): change the payment method",
                 _payment_text(page)[:120], digits, self.store_name)
        if not self.open_payment_change(page):
            raise VendorError(f"store {self.store_name} pays with the card ending in {digits}, the review page shows "
                              f"{_payment_text(page)[:150]!r} and its payment 'Change' was not found; not ordered; "
                              + page_buttons(page))
        self.wait_for_payment_list(page)
        self.choose_saved_card(page, digits)
        if click_optional(page, PAYMENT_CONTINUE, 6000):
            settle(page, 2000)
        self.address_to_review(page, line)
        if find_required(page, self.place_selectors) is None:
            raise VendorError("review page with 'Place your order' not reached after changing the card; not ordered; "
                              + page_buttons(page))
        if not self.review_pays_with(page, digits):
            raise VendorError(f"store {self.store_name} pays with the card ending in {digits} but the review page shows "
                              f"{_payment_text(page)[:150]!r}; not ordered")
        log.info("      review page now pays with the card ending in %s (store %s)", digits, self.store_name)

    def payment_list_open(self, page):
        """The list to choose a payment method from is showing (its own page, or a panel in the review page)."""
        return bool(listed_cards(page)) or first_visible(page, PAYMENT_CONTINUE, 300) is not None

    def wait_for_payment_list(self, page):
        """After a click on the payment "Change": wait until Amazon has drawn the list. A click made before Amazon had
        set the link up opens nothing, so it is clicked again when nothing opened."""
        for attempt in range(1, PAYMENT_OPEN_TRIES + 1):
            for _ in range(PAYMENT_OPEN_LOOKS):
                settle(page, 1000)
                if self.payment_list_open(page):
                    return
            self.guard(page)
            if attempt == PAYMENT_OPEN_TRIES:
                return   # choose_saved_card looks once more and says what the page shows
            log.info("      the list of cards did not open (try %d of %d)", attempt, PAYMENT_OPEN_TRIES)
            if not self.open_payment_change(page):
                return   # the review page is gone: the payment page is loading

    def review_pays_with(self, page, digits):
        """True once the review page says it pays with this card. Amazon draws the new card a moment after "Use this
        payment method". While the list is still open nothing counts: it names cards that are not the chosen one."""
        for _ in range(REVIEW_CARD_LOOKS):
            if not self.payment_list_open(page) and card_shown(_payment_text(page), digits):
                return True
            page.wait_for_timeout(1500)
        return False

    def open_payment_change(self, page):
        """Click the review page's payment "Change" (not the address one). True when clicked."""
        loc = first_visible(page, PAYMENT_CHANGE, 1500)
        if loc is None:
            try:
                if page.evaluate(_MARK_PAY_CHANGE_JS):
                    loc = page.locator("[data-orderbot-click]").first
            except Exception:
                loc = None
        if loc is None:
            return False
        log.info("      click Change (payment method)")
        click_loc(page, loc)
        return True

    def checkout_step(self, page, wait_ms=None):
        """Which checkout page is showing once it has loaded: "address" (list of saved addresses), "payment",
        "review" (Place your order) or "" when none appeared within ``wait_ms``."""
        wait_ms = ADDRESS_LIST_WAIT_MS if wait_ms is None else wait_ms
        waited = 0
        while True:
            if first_visible(page, self.place_selectors, 300) is not None:
                return "review"
            if first_visible(page, DELIVER_HERE, 300) is not None:
                return "address"
            if first_visible(page, PAYMENT_CONTINUE, 300) is not None:
                return "payment"
            if waited >= wait_ms:
                return ""
            page.wait_for_timeout(1000)
            waited += 1000

    def address_to_review(self, page, line):
        """From the list of saved addresses to the review page: the customer's address, then payment.

        The page is read again and again (up to CHECKOUT_PAGE_WAIT_MS) until "Place your order" shows: after
        Amazon's error page the address list can take longer than one look (ADDRESS_LIST_WAIT_MS) to draw, and
        a single look left the run stuck on the address page.
        """
        end = time.monotonic() + CHECKOUT_PAGE_WAIT_MS / 1000
        rounds = 0
        while not on_checkout_error(page):   # the error page is handled by recover_checkout_error
            left_ms = max(0, int((end - time.monotonic()) * 1000))
            step = self.checkout_step(page, min(ADDRESS_LIST_WAIT_MS, left_ms))
            log.info("      checkout page: %s", step or "not recognised yet")
            if step == "review" or rounds >= CHECKOUT_PAGE_ROUNDS or time.monotonic() >= end:
                break
            rounds += 1
            if step == "address":
                self.deliver_to_customer(page, line)
            elif self.before_you_go(page):
                pass
            elif step == "payment":
                if self.store_card():
                    self.choose_saved_card(page, self.store_card())
                click_optional(page, PAYMENT_CONTINUE, 4000)
            elif not click_optional(page, _btn("Continue"), 2000):
                page.wait_for_timeout(2000)   # still drawing: look again
            self.guard(page)
        self.guard(page)

    def deliver_to_customer(self, page, line):
        """On the list of saved addresses: tick the customer's one, then "Deliver to this address"."""
        picked, more = False, False
        for i in range(8):  # the new address can take a moment to show in the list
            picked = self.select_customer_address(page, line)
            if picked:
                break
            if i >= 2 and not more:  # older addresses are folded away
                more = click_optional(page, SHOW_MORE_ADDRESSES, 1500)
                continue
            page.wait_for_timeout(1500)
        if not picked:
            raise VendorError("the customer's address is not in Amazon's address list; not ordered; "
                              "list shows: " + _address_list(page))
        log.info("      click Deliver to this address")
        loc = first_visible(page, DELIVER_HERE, 4000)
        if loc is None:
            return  # Amazon moved on when the address was ticked
        try:
            loc.click(timeout=5000)
        except Exception as e:
            if first_visible(page, DELIVER_HERE, 1000) is None:
                log.info("      Deliver to this address is gone: the page moved on")
                return
            log.info("      Deliver to this address not clicked (%s); clicking it from the page",
                     str(e).splitlines()[0][:100])
            try:
                loc.evaluate("el => el.click()", timeout=3000)
            except Exception:
                pass  # address_to_review looks at the page again
        settle(page)

    def recover_checkout_error(self, page, line):
        """Amazon's own "Something went wrong" checkout page (/gp/buy/.../error.html, no buttons) comes and goes.

        Nothing is ordered at that point. Wait, go back through the cart's Proceed to checkout (the customer's
        address is saved by now) and try again, up to CHECKOUT_ERROR_RETRIES times.
        """
        tries = 0
        while on_checkout_error(page):
            if tries >= CHECKOUT_ERROR_RETRIES:
                raise VendorError(f"Amazon showed its checkout error page {tries + 1} times ({page.url}); nothing "
                                  "bought; press Process again later")
            tries += 1
            log.warning("Amazon checkout error page (%s); trying again (%d of %d)", page.url, tries,
                        CHECKOUT_ERROR_RETRIES)
            page.wait_for_timeout(CHECKOUT_ERROR_WAIT_MS)
            self.cart_to_checkout(page, line)
            self.address_to_review(page, line)

    def before_you_go(self, page):
        """Amazon's "Before you go" page (/checkout/byg/): a carousel of offers, each with "Add to cart", and a
        Continue button ("Continue to checkout" on Amazon US). Clicks only the button whose own text is exactly one
        of those, outside the carousel, never an offer. Returns True when it was this page (and Continue was clicked)."""
        if not BEFORE_YOU_GO_RE.search(page.url or ""):
            return False
        log.info("      Before you go page (offers): click Continue")
        try:
            found = page.evaluate(_BYG_CONTINUE_JS)
        except Exception:
            found = False
        loc = page.locator("[data-orderbot-continue]").first if found else None
        if loc is None:
            raise VendorError("Amazon's 'Before you go' page has no Continue button outside the offers; "
                              "not ordered; " + page_buttons(page))
        before = page.url
        click_loc(page, loc)
        settle(page, 1000)
        if page.url == before:
            page.wait_for_timeout(1500)
        return True

    def edit_typed_address(self, page):
        """Amazon US, on the list of saved addresses: click "Edit" on an address the bot typed for an earlier customer.
        False when there is none in the list, or the page does not show the list."""
        rows = typed_addresses.typed(self.account, keep_addresses())
        more = False
        for _ in range(TYPED_LOOKS if rows else 0):
            try:
                found = page.evaluate(_EDIT_TYPED_JS, [typed_addresses.words(r) for r in rows])
            except Exception:
                return False
            if isinstance(found, int) and 0 <= found < len(rows):
                self._edit_tried = True
                self.typed_over = rows[found]
                self.edited_address = rows[found]["name"]
                log.info("      type over the address of an earlier customer (no new address is added)")
                return True
            if found == "no list" and (first_visible(page, CHANGE_ADDRESS_LINKS, 300) is not None
                                       or first_visible(page, ADD_ADDRESS_LINKS, 300) is None):
                self._no_address_list = True   # another page of the checkout: its Change opens the list
                return False
            if found == "not listed":
                if more or not click_optional(page, SHOW_MORE_ADDRESSES, 1500):  # older addresses are folded away
                    log.info("      no address the bot typed before is in the list")
                    return False
                more = True
                continue
            page.wait_for_timeout(1000)   # the list is still being drawn
        return False

    def earlier_customer(self, page):
        """The earlier customer's details in the edit form. {} when it stays empty: Edit did not open it and "Add a new
        delivery address" did, so an address is added after all."""
        for _ in range(TYPED_LOOKS):
            values = self.old_values(page)
            if values.get("full name"):
                return values
            page.wait_for_timeout(1000)
        log.info("      the address could not be edited: a new one is added")
        self.typed_over, self.edited_address = None, ""
        return {}

    @staticmethod
    def old_values(page):
        """What the open address form shows."""
        fields = {"full name": _inp("enterAddressFullName"), "address 1": _inp("enterAddressLine1"),
                  "address 2": _inp("enterAddressLine2"), "city": _inp("enterAddressCity"), "state": STATE_FIELDS,
                  "postcode": _inp("enterAddressPostalCode")}
        return {what: v for what, v in ((what, _value(page, sel)) for what, sel in fields.items()) if v}

    def check_nothing_left(self, page, line, before):
        """An address typed over an earlier customer's must have nothing of that customer left in it."""
        if not before:
            return
        after = self.old_values(page)
        for values in (before, after):   # "Arizona" and "AZ" are the same state
            values["state"] = state_code(values.get("state"), line.country)
        left = typed_addresses.left_over(before, after, {
            "full name": line.ship_name, "address 1": line.address1, "address 2": line.address2, "city": line.city,
            "state": line.state_code, "postcode": line.postcode})
        if left:
            raise VendorError("the address form still shows the earlier customer's " + ", ".join(left)
                              + "; not saved, not ordered; " + _form_fields(page))

    def edit_old_address(self, page):
        """On the list of saved addresses: click "Edit address" on an old customer's address so the new
        customer's address is typed over it (the account does not fill up with addresses).

        Amazon lists the address used last at the top, so that is the one edited. Never an address whose row shows
        a name from ``keep_addresses`` (agent.json). Switched on by a keep list or by agent.json
        "edit_addresses": true; with neither, nothing is edited and a new address is added as before. Done once
        per order. Amazon US first looks for an address the bot typed itself, which needs no setting.
        """
        if getattr(self, "_edit_tried", False):
            return False
        if self.reuses_typed and self.edit_typed_address(page):
            return True
        keep = keep_addresses()
        if not keep and not edit_addresses():
            return False
        try:
            name = page.evaluate(_EDIT_ADDRESS_JS, keep)
        except Exception:
            name = None
        if name:
            self._edit_tried = True
            self.edited_address = name
            return True
        return False

    def open_new_address_form(self, page):
        """Get from "Proceed to checkout" to the new-address form.

        Amazon may first show a page with "Continue" (or a Prime offer: "No thanks"), and a checkout with a
        saved address needs "Change" before "Add a new delivery address". Up to 4 rounds.
        The review page later checks that the customer's address is the one shown.
        """
        for _ in range(4):
            if first_visible(page, [ADDRESS_NAME_FIELD], 2000) is not None:
                return
            if self.before_you_go(page):
                continue
            if self.edit_old_address(page):  # reuse an old customer's address instead of adding one
                settle(page, 800)
                continue
            if self._no_address_list and click_optional(page, CHANGE_ADDRESS_LINKS, 1500):
                self._no_address_list = False
                settle(page, 800)
                continue
            if click_optional(page, ADD_ADDRESS_LINKS, 2500):
                settle(page, 800)
                continue
            if click_optional(page, CHANGE_ADDRESS_LINKS, 1500):
                settle(page, 800)
                continue
            if click_optional(page, INTERSTITIAL_CONTINUE, 2500):
                settle(page, 2000)
                self.guard(page)
                continue
            break
        if first_visible(page, [ADDRESS_NAME_FIELD], 5000) is None:
            raise VendorError("new delivery address form not reached; " + _where(page))

    @staticmethod
    def set_country(page, line):
        loc = first_visible(page, COUNTRY_FIELDS, 1500)
        if loc is None:
            return
        try:
            if (loc.input_value() or "").upper() == (line.country or "").upper():
                return
            loc.select_option(value=line.country, timeout=2500)
        except Exception:
            raise VendorError("could not set country") from None
        settle(page, 2500)  # the form is drawn again for the country

    def refill_cleared(self, page, line):
        """Right before "Use this address": type again any field that is empty (a redraw can clear it)."""
        for name, value, what in (("enterAddressFullName", line.ship_name, "full name"),
                                  ("enterAddressPhoneNumber", self.phone_for_form(line), "phone"),
                                  ("enterAddressLine1", line.address1, "address 1"),
                                  ("enterAddressPostalCode", line.postcode, "postcode")):
            if value and not _value(page, _inp(name)):
                fill_field(page, _inp(name), value, what)

    def save_new_address(self, page):
        """Click "Use this address" at the bottom of the "Add an address" window until the window closes.

        The button is scrolled into view inside the window first. Up to 3 tries; Amazon's messages in the
        window (missing field, invalid postcode) are reported when it stays open.
        """
        for _ in range(3):
            btn = find_required(page, USE_ADDRESS)
            if btn is None:
                raise VendorError("could not find: Use this address; " + page_buttons(page))
            scroll_to(btn)
            click_loc(page, btn)
            for _ in range(30):
                if first_visible(page, [ADDRESS_NAME_FIELD], 300) is None:
                    settle(page, 600)  # the next step waits for the address list / payment page itself
                    return
                page.wait_for_timeout(500)
        problems = _form_alerts(page)
        raise VendorError("'Use this address' did not save the address"
                          + (f"; Amazon says: {problems}" if problems else "") + "; " + _form_fields(page))

    @staticmethod
    def select_customer_address(page, line):
        """Tick the radio of the saved address that has the customer's postcode, house number and street."""
        ok = False
        for keys in address_choices(line):
            try:
                ok = page.evaluate(_SELECT_ADDRESS_JS, [k for _, k in keys])
            except Exception:
                return False
            if ok:
                break
        if ok:
            settle(page, 600)
        return bool(ok)

    def set_suburb(self, page, line):
        """Suburb: a box to type in, or (Amazon AU) a dropdown of the postcode's suburbs."""
        city = (line.city or "").strip()
        for _ in range(3):
            box = first_visible(page, _inp("enterAddressCity"), 2000)
            if box is not None:
                type_into(page, box, city)
                self.pick_suggestion(page, [city])
                return
            prompt = first_visible(page, SUBURB_DROPDOWN, 3000)
            if prompt is not None:
                try:
                    click_loc(page, prompt)
                    settle(page, 300)
                    opt = wait_visible(page, _suburb_options(city), 4000)
                    if opt is not None:
                        click_loc(page, opt)
                        settle(page, 500)
                        return
                    click_loc(page, prompt)  # close the list again (not Escape: it closes the address form)
                except Exception:
                    pass
            try:
                if page.evaluate(_SET_SUBURB_JS, [_P + "enterAddressCity", city]):
                    settle(page, 1000)
                    return
            except Exception:
                pass
            settle(page, 2500)  # suburbs may still be loading for the postcode
        raise VendorError(f"suburb {city!r} could not be chosen; " + _form_fields(page))

    @staticmethod
    def pick_suggestion(page, must_contain):
        """Click the open autocomplete suggestion that contains every text in ``must_contain``."""
        sels = []
        for box in ("[role=listbox] [role=option]", ".a-popover:visible li", "[class*='suggest' i] li",
                    "[class*='autocomplete' i] li", "[id*='suggestion' i] li"):
            sel = box
            for t in must_contain:
                t = (t or "").replace("'", "")
                if t:
                    sel += f":has-text('{t}')"
            sels.append(sel)
        opt = wait_visible(page, sels, 2500)  # all list kinds checked together: 2.5 s at most, not 2.5 s each
        if opt is None:
            return False
        try:
            click_loc(page, opt)
        except Exception:
            return False
        settle(page, 400)
        return True

    def submit_order(self, page):
        click_required(page, self.place_selectors, "Place your order")
        settle(page, 2500)

    def set_delivery_postcode(self, page, line):
        """Amazon AU: set "Deliver to" (top of the page) to the customer's postcode, so stock, price and
        "cannot be delivered" are for the customer, not for the purchase account's own address.
        Amazon US: nothing is clicked or typed; only what the page already says is read."""
        if not self.sets_postcode:
            said = _buybox_text(page)
            if any(p in said for p in NO_DELIVERY_TEXT):
                raise VendorError("Amazon does not deliver this item to the place chosen on the purchase account "
                                  f"({_glow_text(page)[:60] or 'not shown'}), so it cannot be put in the cart; not bought")
            return
        want = re.sub(r"\D", "", line.postcode or "")
        if not want:
            raise VendorError("the order has no postcode; Amazon 'Deliver to' was not set")
        if not _shows_postcode(_glow_text(page), want):
            box = self.open_glow(page)
            au_box = first_visible(page, GLOW_AU_POSTCODE, 500) is not None
            type_into(page, box, want)
            if au_box:
                # Amazon AU: the postcode loads its suburbs; Apply is refused until one is picked.
                self.set_glow_suburb(page, line, want)
                click_required(page, GLOW_AU_APPLY, "Apply postcode and suburb")
            else:
                click_required(page, GLOW_APPLY, "Apply postcode")
            settle(page, 2000)
            click_optional(page, GLOW_DONE, 4000)
            settle(page, 1500)
            page.reload()
            settle(page)
            self.guard(page)
            if not _shows_postcode(_glow_text(page), want):
                raise VendorError(f"Amazon 'Deliver to' did not change to {want} (page shows "
                                  f"{_glow_text(page)[:60]!r}); not bought")
        said = _buybox_text(page)
        if any(p in said for p in NO_DELIVERY_TEXT):
            raise VendorError(f"Amazon does not deliver this item to {want}: {said[:160]}")

    def open_glow(self, page):
        """Open "Deliver to" and return its postcode box. A click made before Amazon has set the link up opens
        nothing, so: up to GLOW_TRIES tries, the page reloaded between them, and from the second try the
        "Deliver to" link in the buy box first (it opens the same window)."""
        for attempt in range(1, GLOW_TRIES + 1):
            log.info("      Deliver to: try %d of %d", attempt, GLOW_TRIES)
            if attempt > 1:
                page.reload()
                settle(page)
                self.guard(page)
            opener = first_visible(page, GLOW_OPEN if attempt == 1 else GLOW_OPEN_BUYBOX + GLOW_OPEN, 10000)
            if opener is None:
                continue
            click_loc(page, opener)
            settle(page, 800)
            box = first_visible(page, GLOW_AU_POSTCODE + GLOW_POSTCODE, GLOW_BOX_WAIT_MS)
            if box is not None:
                return box
        raise VendorError(f"Amazon 'Deliver to' postcode box not found after {GLOW_TRIES} tries; " + _where(page))

    def set_glow_suburb(self, page, line, postcode):
        """Pick the customer's suburb in the "Deliver to" suburb list once Amazon has loaded it for the postcode."""
        options = []
        for _ in range(20):  # the list fills a moment after the postcode is typed
            try:
                options = page.evaluate(_GLOW_SUBURBS_JS, GLOW_AU_SUBURBS) or []
            except Exception:
                options = []
            if options:
                break
            page.wait_for_timeout(500)
        if not options:
            raise VendorError(f"Amazon listed no suburbs for postcode {postcode}; " + _where(page))
        choice = pick_suburb(options, line.city)
        if not page.evaluate(_PICK_GLOW_SUBURB_JS, [GLOW_AU_SUBURBS, choice]):
            raise VendorError(f"could not pick suburb {choice!r} for postcode {postcode} in Amazon 'Deliver to'")
        self.glow_suburb = choice
        settle(page, 500)

    # ---- checkout: delivery option, packaging, Order Total ----------------------------------------------
    reads_checkout_total = True

    def choose_delivery(self, page, line, today=None):
        """Pick the delivery option by the day rules (core.delivery) and keep "Reduce packaging" selected.

        A cart Amazon sends in several shipments shows one group of delivery options per shipment (radio buttons
        with their own name): each group gets its own pick, and the order is not bought when any shipment has no
        option within the day limits. The result is the latest date, the fees added up and the options' texts."""
        today = today or date.today()
        groups = _delivery_groups(page, today)
        if not groups:
            # One fixed option (no radio buttons): read its "Arriving by <date>" heading.
            heading = _arriving_text(page)
            when = dl.arrival_date(heading, today)
            if when is None:
                raise VendorError("no delivery date found at checkout; not bought (the day limits could not be "
                                  "checked); " + _where(page))
            groups = {"": [dl.Option(-1, heading, when, dl.option_fee(heading), True)]}
        picked = []
        for n, (name, options) in enumerate(groups.items(), 1):
            choice = dl.choose(options, today, late_ok=self.late_ok)
            if choice.option is None:
                reason = choice.reason if len(groups) == 1 else f"shipment {n} of {len(groups)}: {choice.reason}"
                return {"too_late": True, "reason": reason, "text": options[0].text}
            opt = choice.option
            if not opt.checked:
                _click_radio(page, opt.index)
                settle(page, 2000)
                again = _delivery_groups(page, today).get(name, [])
                now = next((o for o in again if o.text == opt.text), None)
                if now is None or not now.checked:
                    raise VendorError(f"could not select the delivery option {opt.text[:80]!r}")
            picked.append(opt)
        self.choose_packaging(page)
        last = max(picked, key=lambda o: o.date)
        fee = sum((o.fee if o.fee is not None else Decimal("0")) for o in picked)
        text = " + ".join(o.text for o in picked) if len(picked) > 1 else last.text
        return {"date": last.date, "days": last.days(today), "fee": fee, "text": text}

    def choose_packaging(self, page):
        """When Amazon asks how to pack: "Reduce packaging, dispatch in manufacturer's container"."""
        try:
            got = page.evaluate(_PACKAGING_JS) or {}
        except Exception:
            got = {}
        kind = got.get("kind") or ""
        if kind == "text":  # a custom list: click the option itself
            loc = page.get_by_text(PACKAGING_RE).first
            try:
                loc.click(timeout=4000)
            except Exception as e:
                raise VendorError(f"could not select 'Reduce packaging, dispatch in manufacturer's container': {e}")
            settle(page, 800)
        elif kind and not got.get("ok"):
            raise VendorError("could not select 'Reduce packaging, dispatch in manufacturer's container'")
        self.packaging = kind

    def read_checkout_total(self, page):
        m = ORDER_TOTAL_RE.search(body_text(page))
        return parse_price(m.group(1)) if m else None

    def open_product(self, page, url):
        super().open_product(page, url)
        try:  # kept to find the order in "Returns & orders" after it is placed
            self._title = (page.locator("#productTitle").first.inner_text(timeout=3000) or "").strip()
        except Exception:
            self._title = getattr(self, "_title", "")
        self._asin = asin_of(url)
        if not hasattr(self, "cart_titles"):
            self.cart_titles = {}
        self.cart_titles[url] = self._title

    @staticmethod
    def link_id(url):
        return asin_of(url)

    @staticmethod
    def own_id(text):
        text = (text or "").strip().upper()
        return text if re.fullmatch(r"B[0-9A-Z]{9}", text) else ""

    def open_product_again(self, page, url, wanted_id):
        """With th and psc in the link Amazon opens exactly this ASIN's colour and size, not the listing's first one."""
        self.open_product(page, f"{self.base}/dp/{wanted_id}?th=1&psc=1")
        self.cart_titles[url] = self._title   # the title of the ordered product, for "Returns & orders"

    def read_order_number(self, page):
        """The order number on the confirmation page, else from "Returns & orders": the newest order whose
        product title and "Dispatch to" name match this purchase."""
        m = self.order_re.search(body_text(page))
        if m:
            return m.group(0)
        return self.find_order_in_history(page)

    def find_order_number(self, page, line):
        self._ship_name = line.ship_name
        return self.find_order_in_history(page)

    def find_order_in_history(self, page, tries=3):
        title, asin = getattr(self, "_title", ""), getattr(self, "_asin", "")
        if not title and not asin:
            return None
        return self.match_orders_in_history(page, [(title, asin)], [], tries)[0]

    def read_order_numbers(self, page, entries):
        """After one checkout of several items: (order number, note) for each item.

        One number on the confirmation page: every item has it. Several (Amazon split the cart into orders) or
        none: each item's order is found in "Returns & orders" by its ASIN or title and the customer's name,
        among the numbers of this purchase. An item that cannot be matched gets all of this purchase's numbers
        with a note, so nothing is lost; with no number at all it is (None, "")."""
        found = list(dict.fromkeys(self.order_re.findall(body_text(page))))
        log.info("      confirmation page order numbers: %s", ", ".join(found) or "none")
        if len(found) == 1:
            return [(found[0], "")] * len(entries)
        if len(found) > 1:
            log.info("      Amazon split the purchase into %d orders", len(found))
        titles = getattr(self, "cart_titles", {})
        items = [(titles.get(e.url, ""), asin_of(e.url)) for e in entries]
        out = []
        for number in self.match_orders_in_history(page, items, found):
            if number:
                out.append((number, ""))
            elif found:
                out.append((", ".join(found), f"Amazon split this purchase into {len(found)} orders; which one holds "
                                              "this item was not found in Returns & orders"))
            else:
                out.append((None, ""))
        return out

    def match_orders_in_history(self, page, items, allowed, tries=3):
        """Order number for each (title, asin) item from "Returns & orders" (None when not found). ``allowed``:
        only these order numbers count (the ones just placed); empty = any of the newest orders."""
        name = getattr(self, "_ship_name", "")
        out = [None] * len(items)
        for attempt in range(tries):  # a new order can take a few seconds to show in the list
            goto(page, self.base + ORDER_HISTORY_PATH)
            settle(page, 2000)
            for i, (title, asin) in enumerate(items):
                if out[i] or not (title or asin):
                    continue
                try:
                    number = page.evaluate(_FIND_ORDER_JS, [title, name, asin, list(allowed)])
                except Exception:
                    number = None
                if number and self.order_re.fullmatch(number):
                    out[i] = number
            if all(out) or attempt + 1 == tries:
                break
            page.wait_for_timeout(3000)
        return out


# How long the address / payment / review step may take to draw after "Proceed to checkout".
ADDRESS_LIST_WAIT_MS = 15000
# Address list -> review page: keep reading the checkout page this long / this many steps.
CHECKOUT_PAGE_WAIT_MS = 60000
CHECKOUT_PAGE_ROUNDS = 6
PROCEED_TO_CHECKOUT = ["input[name='proceedToRetailCheckout']", "#sc-buy-box-ptc-button input",
                       "a:has-text('Proceed to checkout')"]
# The same with items in another cart of the account: only the button of Amazon's normal cart (marked by _OWN_CART_JS).
OWN_CHECKOUT = ["input[name='proceedToRetailCheckout']", "[data-sellerpilot-checkout]"]
# Amazon's "Something went wrong" page during checkout, e.g. /gp/buy/payselect/handlers/error.html.
CHECKOUT_ERROR_RE = re.compile(r"/gp/buy/[^?#]*error", re.I)
CHECKOUT_ERROR_RETRIES = 2
CHECKOUT_ERROR_WAIT_MS = 5000


CHECKS_PER_CHECKOUT = 4   # check pages a person may answer on the way from the cart to checkout


def in_checkout(page):
    return bool(re.search(r"^https?://[^/]+/(?:checkout|gp/buy)/", page.url or "", re.I))


def on_checkout_error(page):
    return bool(CHECKOUT_ERROR_RE.search(page.url or ""))


# ---- checkout delivery options ----------------------------------------------------------------------------
# Each radio button with the text of its own row (the largest box around it holding no other radio button).
_DELIVERY_ROWS_JS = r"""() => [...document.querySelectorAll('input[type=radio]')].map((r, index) => {
  let el = r, text = '';
  for (let k = 0; k < 8 && el.parentElement; k++) {
    const up = el.parentElement;
    if (up.querySelectorAll('input[type=radio]').length > 1) break;
    el = up;
    text = (el.innerText || '').trim();
  }
  if (!text) text = ((r.closest('label') || {}).innerText || '').trim();
  const shown = !!(r.offsetParent || el.offsetParent);
  return {index, name: r.name || '', text: text.slice(0, 300), checked: r.checked, shown};
}).filter(x => x.shown && x.text)"""
_CLICK_RADIO_JS = r"""(i) => { const r = document.querySelectorAll('input[type=radio]')[i]; if (!r) return false;
  r.click(); return r.checked; }"""
# "Arriving by 3 Dec 2026" above the item when there is only one delivery option.
_ARRIVING_RE = re.compile(r"\b(?:arriving|arrives|get it)\b[^\n]{0,60}", re.I)
PACKAGING_RE = re.compile(r"reduce packaging,?\s+dispatch in manufacturer", re.I)
_PACKAGING_JS = r"""() => {
  const want = /reduce packaging.*manufacturer/i;
  for (const s of document.querySelectorAll('select')) {
    const o = [...s.options].find(o => want.test(o.text));
    if (o) {
      if (s.value !== o.value) { s.value = o.value; s.dispatchEvent(new Event('change', {bubbles: true})); }
      const cur = s.options[s.selectedIndex];
      return {kind: 'select', ok: !!cur && want.test(cur.text)};
    }
  }
  for (const r of document.querySelectorAll('input[type=radio]')) {
    const t = ((r.closest('label') || r.parentElement || {}).innerText) || '';
    if (want.test(t)) { if (!r.checked) r.click(); return {kind: 'radio', ok: r.checked}; }
  }
  const leaf = [...document.querySelectorAll('[role=option], li, a, span, div')]
    .find(e => e.children.length === 0 && want.test(e.textContent || '') && e.offsetParent);
  return leaf ? {kind: 'text', ok: null} : {kind: '', ok: null};
}"""
ORDER_TOTAL_RE = re.compile(r"order\s+total[^$\d]{0,40}\$\s*([\d,]+\.\d{2})", re.I)


def _delivery_rows(page):
    try:
        return page.evaluate(_DELIVERY_ROWS_JS) or []
    except Exception:
        return []


# "Usually dispatched within 4 to 5 days" / "Usually ships within 6 to 10 days": sold, no stock words.
DISPATCH_RE = re.compile(r"\b(?:usually\s+)?(?:dispatched|dispatches|ships|shipped)\s+within\b", re.I)


def _availability_text(page):
    for sel in ("#availability", "#availabilityInsideBuyBox_feature_div"):
        try:
            if page.locator(sel).count():
                return " ".join((page.locator(sel).first.inner_text(timeout=2000) or "").split())
        except Exception:
            continue
    return ""


_MAX_QTY_JS = r"""() => { const s = document.querySelector('select#quantity, select[name=quantity]');
  if (!s) return 0; return Math.max(0, ...[...s.options].map(o => parseInt(o.value, 10) || 0)); }"""


def _max_quantity(page):
    """The largest quantity in Amazon's quantity list (0 when there is none)."""
    try:
        return int(page.evaluate(_MAX_QTY_JS) or 0)
    except Exception:
        return 0


def _cart_count(page):
    """Amazon's cart count at the top of the page (0 when not shown)."""
    try:
        if not page.locator("#nav-cart-count").count():
            return 0
        text = page.locator("#nav-cart-count").first.inner_text(timeout=2000)
    except Exception:
        return 0
    m = re.search(r"\d+", text or "")
    return int(m.group(0)) if m else 0


CART_ITEMS_REMOVED = 25   # at most, in remove_what_is_left
CART_WAIT_S = 8

# The other carts of the account on the same page. Each has a box like id="sc-localmarket-cart-QW1hem9uIEZyZXNo" (the name
# in base64: "Amazon Fresh") with its own "Subtotal (1 item)". ownText: the text of the page without those boxes.
_OTHER_CARTS_JS = r"""
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const said = e => (e.getAttribute('aria-label') || e.value || e.title || e.innerText || '').trim().replace(/\s+/g, ' ');
  const markets = [...document.querySelectorAll('[id^="sc-localmarket-cart"]')];
  const boxes = [...markets, ...document.querySelectorAll('#sc-collapsed-carts-container, [id^="clearCartModal"]')].filter(b =>
    !b.querySelector('#sc-retail-cart-container, #sc-active-cart'));
  const other = e => boxes.some(b => b.contains(e));
  const others = [...new Set(markets.filter(vis).map(b => {
    try { const n = atob(b.id.replace(/^sc-localmarket-cart-?/, '')); return /^[\w &'.-]{3,40}$/.test(n) ? n : 'second'; }
    catch { return 'second'; } }))];
  const ownText = () => {
    const was = boxes.map(b => b.getAttribute('style'));
    boxes.forEach(b => b.style.setProperty('display', 'none', 'important'));
    try { return document.body.innerText; }
    finally { boxes.forEach((b, i) => was[i] === null ? b.removeAttribute('style') : b.setAttribute('style', was[i])); }
  };
  const retail = () => ((document.querySelector('#sc-retail-cart-container, #sc-active-cart') || {}).innerText || '')
    .trim().replace(/\s+/g, ' ').slice(0, 300);
"""

# How many items Amazon's normal cart says it holds, and its Proceed to checkout button (marked).
_OWN_CART_JS = "() => {" + _OTHER_CARTS_JS + r"""
  const label = e => said(e) || (e.getAttribute('aria-labelledby') || '').split(' ')
    .map(i => (document.getElementById(i) || {}).innerText || '').join(' ').trim();
  document.querySelectorAll('[data-sellerpilot-checkout]').forEach(e => e.removeAttribute('data-sellerpilot-checkout'));
  const go = [...document.querySelectorAll('#sc-buy-box-ptc-button input, input, button, a')]
    .find(e => !other(e) && vis(e) && /^proceed to (?:amazon |retail )?checkout/i.test(label(e)));
  if (go) go.setAttribute('data-sellerpilot-checkout', '1');
  return { counts: [...new Set([...ownText().matchAll(/subtotal\s*\((\d+)\s+items?\)/gi)].map(m => +m[1]).filter(n => n))],
    text: retail() };
}"""

# The cart as the page draws it. The first control that removes an item of the cart is marked with
# data-sellerpilot-remove; items under "Saved for later" and in another cart of the account are not touched.
_CART_JS = "() => {" + _OTHER_CARTS_JS + r"""
  const saved = e => other(e) || !!e.closest('[id*="saved" i], [data-name*="saved" i], [data-itemtype="saved"]');
  const sketch = e => e.tagName.toLowerCase() + ['name', 'type', 'aria-label', 'data-action', 'class']
    .map(a => e.getAttribute(a) ? ` ${a}=${e.getAttribute(a).slice(0, 60)}` : '').join('');
  const parts = [...document.querySelectorAll('#sc-active-cart, #activeCartViewForm, [data-name="Active Items"], ' +
    '[data-itemtype="active"], [id*="active-cart" i]')].filter(e => !saved(e));
  document.querySelectorAll('[data-sellerpilot-remove]').forEach(e => e.removeAttribute('data-sellerpilot-remove'));
  const places = parts.length ? parts : [...document.querySelectorAll('[data-asin]')];   // a page built another way
  const inParts = sel => [...new Set(places.flatMap(p => [...p.querySelectorAll(sel)]))]
    .filter(e => !saved(e) && vis(e));
  const extra = /^\w+ (?:this )?(?:gift (?:options?|message|wrap(?:ping)?|receipt)|coupon|promo(?:tion)?)(?: code)?$/i;   // not the item
  const removes = e => !e.disabled && !extra.test(said(e)) && (
    /^(delete|remove|eliminar|borrar|quitar)\b/i.test(said(e)) || /^submit\.delete/.test(e.name || '') ||
    /^delete/.test(e.dataset.action || '') || (parts.length > 0 && !!e.querySelector('[class*="trash" i]')));
  const control = inParts('button, input, a, [role=button], span[data-action^="delete"]').find(removes);
  if (control) control.setAttribute('data-sellerpilot-remove', '1');
  const rows = parts.length ? [...new Set([...parts, ...inParts('[data-asin]')])].filter(e => e.dataset.asin && vis(e)) : [];
  const items = [...new Set(rows.map(e => {
    const t = e.querySelector('.sc-product-title, .a-truncate-full, a[href*="/dp/"], a[href*="/gp/product/"]');
    return e.dataset.asin + ' ' + ((t && t.textContent) || '').trim().replace(/\s+/g, ' ').slice(0, 50); }))];
  const text = ownText(), none = !control && !rows.length && !/subtotal\s*\(\s*[1-9]/i.test(text);
  return {
    remove: control ? (said(control) || control.name || control.dataset.action || 'trash').slice(0, 80) : '',
    empty: none && /your [\w. ]{0,30}(?:cart|basket) is empty/i.test(text),
    // Not said to be empty, but nothing in it and nothing to check out, next to another cart that is shown.
    bare: none && others.length > 0 && !!document.querySelector('#sc-retail-cart-container, #sc-active-cart') &&
      ![...document.querySelectorAll('[name="proceedToRetailCheckout"]')].some(e => !other(e) && vis(e)),
    others, text: retail(),
    items: items.slice(0, 5),
    // For the bot's window: how the page is built, without texts or hidden values.
    drawn: [...new Set([...document.querySelectorAll('[id*="cart" i]')].filter(vis).map(e => '#' + e.id))].slice(0, 12)
      .concat(inParts('button, input, select, [role=button], [data-action]').slice(0, 12).map(sketch)).join(' | ').slice(0, 1500),
  };
}"""


def _wait_for_cart(page):
    """What _CART_JS reads, once the cart is drawn: a control to remove an item, or "your cart is empty"."""
    cart, end = {}, time.time() + CART_WAIT_S
    while True:
        try:
            cart = page.evaluate(_CART_JS) or {}
        except Exception:
            pass   # the page is still loading
        if cart.get("remove") or cart.get("empty") or time.time() >= end:
            return cart
        page.wait_for_timeout(500)


def _delivery_groups(page, today):
    """{radio name: [Option]}: the delivery options with a date, one group per shipment, in page order."""
    groups = {}
    for r in _delivery_rows(page):
        opts = dl.parse_options([r], today)
        if opts:
            groups.setdefault(str(r.get("name") or ""), []).extend(opts)
    return groups


ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d|o/ASIN)/([A-Z0-9]{10})(?:[/?#]|$)", re.I)


def asin_of(url):
    """The product's ASIN from an Amazon product link ('' when the link has none)."""
    m = ASIN_RE.search(url or "")
    return m.group(1).upper() if m else ""


def _click_radio(page, index):
    try:
        page.locator("input[type=radio]").nth(index).check(timeout=3000)
        return
    except Exception:
        pass
    try:
        if page.evaluate(_CLICK_RADIO_JS, index):
            return
    except Exception:
        pass
    raise VendorError("could not click the delivery option")


def _arriving_text(page):
    m = _ARRIVING_RE.search(body_text(page))
    return m.group(0) if m else ""


# "Deliver to" location box at the top of every Amazon page (the "glow" popover).
GLOW_OPEN = ["#nav-global-location-popover-link", "#glow-ingress-block", "#nav-global-location-slot a"]
# The "Deliver to ..." link in the buy box: opens the same location window.
GLOW_OPEN_BUYBOX = ["#contextualIngressPtLink", "#contextualIngressPt a", "#contextualIngressPt"]
GLOW_TRIES = 3
GLOW_BOX_WAIT_MS = 8000
GLOW_TEXT = ["#glow-ingress-line2", "#nav-global-location-slot"]
GLOW_POSTCODE = ["#GLUXZipUpdateInput", "input[aria-label*='postcode' i]", "input[aria-label*='zip' i]"]
# Amazon AU: postcode box, then a suburb list for that postcode, then Apply (checked on amazon.com.au).
GLOW_AU_POSTCODE = ["#GLUXPostalCodeWithCity_PostalCodeInput"]
GLOW_AU_SUBURBS = "#GLUXPostalCodeWithCity_DropdownList"
GLOW_AU_APPLY = ["#GLUXPostalCodeWithCityApplyButton input.a-button-input", "#GLUXPostalCodeWithCityApplyButton input",
                 "input[aria-labelledby='GLUXPostalCodeWithCity_ApplyButtonLabel']", "#GLUXPostalCodeWithCityApplyButton"]
_GLOW_SUBURBS_JS = r"""(sel) => [...(document.querySelector(sel)?.options || [])]
  .map(o => (o.value || '').trim()).filter(v => v && !/^select\b/i.test(v))"""
# The suburb list is a native <select> behind Amazon's dropdown; its change event is what Apply reads.
_PICK_GLOW_SUBURB_JS = r"""([sel, value]) => {
  const s = document.querySelector(sel);
  if (!s) return false;
  s.value = value;
  s.dispatchEvent(new Event('change', {bubbles: true}));
  return s.value === value;
}"""
GLOW_APPLY = ["#GLUXZipUpdate input.a-button-input", "#GLUXZipUpdate input", "#GLUXZipUpdate",
              "input[aria-labelledby='GLUXZipUpdate-announce']"]
GLOW_DONE = ["#GLUXConfirmClose", "input[aria-labelledby='GLUXConfirmClose-announce']",
             "button[name='glowDoneButton']", ".a-popover-footer button:has-text('Done')",
             ".a-popover-footer span:has-text('Continue') input"]
BUYBOX = ["#availability", "#deliveryBlockMessage", "#mir-layout-DELIVERY_BLOCK", "#exports_desktop_undeliverable_buybox",
          "#outOfStock"]
NO_DELIVERY_TEXT = ("cannot be shipped to your selected delivery location", "cannot be delivered to your selected",
                    "does not ship to", "doesn't ship to", "not deliverable to", "cannot be dispatched to")


def _glow_text(page):
    for sel in GLOW_TEXT:
        try:
            loc = page.locator(sel)
            if loc.count():
                return " ".join((loc.first.inner_text(timeout=2000) or "").split())
        except Exception:
            continue
    return ""


def _suburb_key(text):
    return " ".join(re.sub(r"[^A-Z0-9 ]", " ", (text or "").upper()).split())


def pick_suburb(options, city):
    """The customer's suburb from Amazon's list for the postcode (Amazon writes them in capitals).

    Exact name first, then a name that starts with / contains the other. When none matches (a spelling
    Amazon does not use), the first suburb of the same postcode: delivery and price follow the postcode,
    and checkout still uses the customer's own address.
    """
    want = _suburb_key(city)
    keyed = [(_suburb_key(o), o) for o in options]
    if want:
        for test in (lambda k: k == want, lambda k: k.startswith(want) or want.startswith(k),
                     lambda k: want in k or k in want):
            for k, o in keyed:
                if k and test(k):
                    return o
    return options[0]


def _shows_postcode(text, postcode):
    return bool(re.search(rf"(?<!\d){re.escape(postcode)}(?!\d)", text or ""))


def _buybox_text(page):
    parts = []
    for sel in BUYBOX:
        try:
            loc = page.locator(sel)
            if loc.count():
                parts.append(loc.first.inner_text(timeout=1500) or "")
        except Exception:
            continue
    return " ".join(" ".join(parts).split()).lower().replace("’", "'")


ADDRESS_NAME_FIELD = "#address-ui-widgets-enterAddressFullName"
ADD_ADDRESS_LINKS = ["#add-new-address-popover-link", "#add-new-address-desktop-sasp-tango-link",
                     "a:has-text('Add a new delivery address')", "a:has-text('Add a new address')",
                     "span:has-text('Add a new delivery address')"]
CHANGE_ADDRESS_LINKS = ["#addressChangeLinkId", "#change-delivery-link", "a[aria-label*='Change delivery address' i]",
                        "#shipaddress a:has-text('Change')", "#deliver-to-address-text ~ a:has-text('Change')"]
# Pages between the cart and the address step: a "Continue" page and Prime offers.
# Exact text only: "span containing Continue" could be an offer's box with its own "Add to cart" button.
INTERSTITIAL_CONTINUE = ["input[value='Continue']",
                         "span.a-button:has(span.a-button-text:text-is('Continue')) input.a-button-input",
                         "button:text-is('Continue')", "a.a-button-text:text-is('Continue')",
                         "[role=button]:text-is('Continue')", "span.a-button-text:text-is('Continue')",
                         "a:text-is('Continue')", "#prime-interstitial-nothanks-button", "a:text-is('No thanks')",
                         "a:text-is('No, thanks')"]
# Amazon's "Before you go" page between the cart and checkout: offers to add, and Continue.
BEFORE_YOU_GO_RE = re.compile(r"/checkout/byg/", re.I)
# "Subtotal (1 item)", "Subtotal (2 items)", "Items (2):".
ITEM_COUNT_RE = re.compile(r"Subtotal\s*\((\d+)\s+items?\)|\bItems\s*\((\d+)\)", re.I)
# Mark the real Continue of "Before you go": a button / link / input whose own label is exactly "Continue" or
# "Continue to checkout" (Amazon US), visible, and not inside the offers carousel or an offer's box.
_BYG_CONTINUE_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const offer = e => !!e.closest('.a-carousel-container, .a-carousel, [class*=carousel i], [id*=carousel i], '
    + '[data-asin]:not([data-asin=""])');
  const label = e => {
    if (e.matches('input.a-button-input')) { const b = e.closest('span.a-button'); return b ? b.innerText : ''; }
    return e.innerText || e.value || e.getAttribute('aria-label') || '';
  };
  document.querySelectorAll('[data-orderbot-continue]').forEach(e => e.removeAttribute('data-orderbot-continue'));
  for (const e of document.querySelectorAll('input.a-button-input, input[type=submit], button, a, [role=button]')) {
    if (offer(e) || !/^continue( to checkout)?$/i.test(label(e).trim().replace(/\s+/g, ' '))) continue;
    const box = e.matches('input.a-button-input') ? (e.closest('span.a-button') || e) : e;
    if (!vis(box)) continue;
    e.setAttribute('data-orderbot-continue', '1');
    return true;
  }
  return false;
}"""


_WHERE_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const btns = [...document.querySelectorAll('button, a, input[type=submit]')].filter(vis)
    .map(b => (b.innerText || b.value || '').trim().replace(/\s+/g, ' ')).filter(t => t && t.length < 40);
  return [...new Set(btns)].slice(0, 15);
}"""


def _where(page):
    try:
        btns = page.evaluate(_WHERE_JS) or []
    except Exception:
        btns = []
    url = (getattr(page, "url", "") or "").split("?")[0]
    return (f"page {url}" + ("; buttons: " + ", ".join(btns) if btns else ""))[:500]


_P = "address-ui-widgets-"


def _inp(name):
    """Only the typing box of an Amazon address field (the same id can sit on a hidden label <span>)."""
    i = _P + name
    return [f"input#{i}", f"input[name='{i}']", f"textarea#{i}", f"#{i} input", f"input[id^='{i}']"]


STATE_FIELDS = [f"select#{_P}enterAddressStateOrRegion-dropdown-nativeId", f"select[name='{_P}enterAddressStateOrRegion']",
                f"select#{_P}enterAddressStateOrRegion", f"input#{_P}enterAddressStateOrRegion",
                f"input[name='{_P}enterAddressStateOrRegion']"]


SUBURB_DROPDOWN = [f"span#{_P}enterAddressCity .a-dropdown-prompt", f"#{_P}enterAddressCity .a-button-text",
                   f"[id^='{_P}enterAddressCity'] .a-dropdown-prompt", f"span#{_P}enterAddressCity",
                   f"[id^='{_P}enterAddressCity'][role=button]", f"[id^='{_P}enterAddressCity'] [role=button]"]


def _suburb_options(city):
    c = city.replace("'", "")
    exact = f"text-matches('^{re.escape(c).replace(chr(92), '')}$', 'i')"  # Playwright trims spaces
    return [f".a-popover:visible a.a-dropdown-link:{exact}", f".a-popover:visible li:{exact}",
            f"[role=listbox] [role=option]:{exact}", f".a-popover:visible a.a-dropdown-link:has-text('{c}')",
            f"[role=listbox] [role=option]:has-text('{c}')"]


# Last resort: Amazon's dropdowns keep a hidden native <select>; choose the suburb there and tell the page.
_SET_SUBURB_JS = r"""([prefix, city]) => {
  const want = city.trim().toLowerCase();
  for (const sel of document.querySelectorAll(`select[id^="${prefix}"], select[name^="${prefix}"]`)) {
    const opt = [...sel.options].find(o => o.text.trim().toLowerCase() === want)
             || [...sel.options].find(o => o.text.trim().toLowerCase().startsWith(want));
    if (!opt) continue;
    sel.value = opt.value;
    sel.dispatchEvent(new Event('change', {bubbles: true}));
    return true;
  }
  return false;
}"""

_FORM_FIELDS_JS = r"""() => [...document.querySelectorAll('[id^="address-ui-widgets-"]')]
  .filter(e => /^(INPUT|SELECT|TEXTAREA|SPAN|DIV|BUTTON)$/.test(e.tagName))
  .map(e => e.tagName.toLowerCase() + '#' + e.id.replace('address-ui-widgets-', '')
            + (e.tagName === 'SELECT' ? '[' + e.options.length + ' options]' : ''))
  .slice(0, 30)"""


def _form_fields(page):
    try:
        return "address form fields: " + ", ".join(page.evaluate(_FORM_FIELDS_JS) or [])
    except Exception:
        return _where(page)


def _btn(text):
    """An Amazon button by its text: the clickable <input> sits on top of the text <span>."""
    t = text.replace("'", "")
    return [f"span.a-button:has(span.a-button-text:text-is('{t}')) input.a-button-input",
            f"span.a-button:has-text('{t}') input.a-button-input", f"input[type=submit][value='{t}']",
            f"button:text-is('{t}')", f"a.a-button-text:text-is('{t}')", f"[role=button]:text-is('{t}')",
            f"span.a-button-text:text-is('{t}')"]


# Found by their text only: the same button ids (checkout-primary-continue-button-id) are reused on the
# new-address form and the payment page.
DELIVER_HERE = _btn("Deliver to this address") + ["a:has-text('Deliver to this address')"]
PAYMENT_CONTINUE = ["input[name*='SetPaymentPlanSelectContinueEvent']"] + _btn("Use this payment method")
SHOW_MORE_ADDRESSES = _btn("Show more addresses") + ["a:has-text('Show more addresses')"]
# The review page's payment "Change" (the address has its own Change): by id / label first, else _MARK_PAY_CHANGE_JS.
PAYMENT_CHANGE = ["#payChangeButtonId", "a[aria-label*='payment method' i]", "button[aria-label*='payment method' i]",
                  "[data-testid*='payment' i] a:text-is('Change')", "[id*='payment' i] a:text-is('Change')"]

PAYMENT_OPEN_TRIES, PAYMENT_OPEN_LOOKS = 3, 10   # clicks on "Change"; looks of about 1.5 s after each
REVIEW_CARD_LOOKS = 20                           # of 1.5 s: the review page draws the new card

# The "Change" whose own section (the parents up to one holding a second Change) talks about paying.
_MARK_PAY_CHANGE_JS = r"""() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const isChange = e => /^change$/i.test(((e.innerText || e.value || '') + '').trim());
  const ctrls = 'a, button, [role=button], input[type=submit], input[type=button]';
  document.querySelectorAll('[data-orderbot-click]').forEach(e => e.removeAttribute('data-orderbot-click'));
  for (const c of [...document.querySelectorAll(ctrls)].filter(e => vis(e) && isChange(e))) {
    let e = c;
    for (let i = 0; i < 8 && e.parentElement; i++) {
      e = e.parentElement;
      if ([...e.querySelectorAll(ctrls)].filter(isChange).length > 1) break;
      if (/paying with|payment method|pay with|payment information/i.test(e.innerText || '')) {
        c.setAttribute('data-orderbot-click', '1');
        return true;
      }
    }
  }
  return false;
}"""


def _payment_text(page):
    """The review page's payment lines ("Paying with Visa 5460", "Payment method ... ending in 5460"), else the page."""
    text = body_text(page)
    parts = re.findall(r"(?:paying with|payment method|pay with)[\s\S]{0,160}", text, re.I)
    return re.sub(r"\s+", " ", " | ".join(parts) if parts else text).strip()


USE_ADDRESS = ["#address-ui-widgets-form-submit-button input.a-button-input",
               "input[aria-labelledby*='address-ui-widgets-form-submit-button']",
               "#checkout-primary-continue-button-id input", "input[data-testid='bottom-continue-button']"] + _btn("Use this address")
KEEP_ENTERED_ADDRESS = (["#address-ui-widgets-original-address-block_id input", "input[name='address-ui-widgets-saveOriginalOrSuggestedAddress']"]
                        + _btn("Use this address") + _btn("Save address") + _btn("Use address as entered"))


# Saved-address list: the radio whose row shows every key (postcode, house number, street name).
_SELECT_ADDRESS_JS = r"""(keys) => {
  const norm = t => ' ' + (t || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim() + ' ';
  const has = el => keys.every(k => norm(el.innerText).includes(' ' + k + ' '));
  for (const r of document.querySelectorAll('input[type=radio]')) {
    // Climb from the radio to its own row: stop before an element that holds another radio (the whole list).
    let row = r;
    for (let i = 0; i < 6 && row.parentElement && row.parentElement.querySelectorAll('input[type=radio]').length === 1; i++) {
      row = row.parentElement;
      if (has(row)) break;
    }
    if (row !== r && has(row)) {
      if (!r.checked) r.click();
      return r.checked;
    }
  }
  return false;
}"""


_ALERTS_JS = r"""() => [...document.querySelectorAll('.a-alert-content, .a-form-error, [role=alert]')]
  .filter(e => e.offsetParent).map(e => e.innerText.trim()).filter(Boolean).slice(0, 4)"""

_LIST_JS = r"""() => [...document.querySelectorAll('input[type=radio]')].slice(0, 6).map(r => {
  let row = r;
  for (let i = 0; i < 6 && row.parentElement && row.parentElement.querySelectorAll('input[type=radio]').length === 1; i++)
    row = row.parentElement;
  return (r.checked ? '[x] ' : '[ ] ') + row.innerText.trim().replace(/\s+/g, ' ').slice(0, 90);
})"""


def _form_alerts(page):
    try:
        return " / ".join(page.evaluate(_ALERTS_JS) or [])[:300]
    except Exception:
        return ""


def _address_list(page):
    try:
        rows = page.evaluate(_LIST_JS) or []
    except Exception:
        rows = []
    return (" | ".join(rows) or "no addresses found")[:600]


COUNTRY_FIELDS = [f"select#{_P}countryCode-dropdown-nativeId", f"select[name='{_P}countryCode']", f"select#{_P}countryCode"]


def _value(page, selectors):
    """Current value of the first visible field (or hidden select) among ``selectors``; '' when none."""
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count():
                return (loc.input_value(timeout=1500) or "").strip()
        except Exception:
            continue
    return ""


ORDER_HISTORY_PATH = "/gp/css/order-history"

# "Returns & orders": order cards newest first. A card matches when it links to the product (its ASIN) or shows
# the start of the product title (Amazon cuts long titles), and shows the "Dispatch to" name; with ``allowed``
# numbers only those cards count. Its "ORDER # 503-7159982-8255043" is returned.
_FIND_ORDER_JS = r"""([title, name, asin, allowed]) => {
  const norm = t => (t || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();
  const want = norm(title).split(' ').slice(0, 8).join(' ');
  const who = norm(name);
  const only = new Set(allowed || []);
  const hasAsin = c => !!asin && [...c.querySelectorAll('a[href]')].some(a => (a.getAttribute('href') || '').includes(asin));
  const re = /\b\d{3}-\d{7}-\d{7}\b/;
  const cards = [...document.querySelectorAll('.order-card, .js-order-card, .a-box-group, [class*=order-card i]')]
    .filter(c => re.test(c.innerText || ''));
  const seen = new Set();
  for (const c of cards) {
    const text = c.innerText || '';
    const num = text.match(re)[0];
    if (seen.has(num)) continue;
    seen.add(num);
    if (only.size && !only.has(num)) continue;
    const t = norm(text);
    if ((hasAsin(c) || (want && t.includes(want))) && (!who || t.includes(who))) return num;
    if (seen.size >= 10) break;  // only the newest orders
  }
  return null;
}"""
# The edit form of a saved address can name its button differently.
USE_ADDRESS = USE_ADDRESS + _btn("Save changes") + _btn("Update address")


def keep_addresses():
    """Names of saved addresses the bot must never edit: agent.json "keep_addresses" and keep_addresses.txt
    (one name per line) in the bot folder."""
    import json

    from core.browser import ROOT

    names = []
    try:
        data = json.loads((ROOT / "agent.json").read_text(encoding="utf-8-sig"))
        names += [str(n) for n in (data.get("keep_addresses") or [])]
    except Exception:
        pass
    try:
        names += (ROOT / "keep_addresses.txt").read_text(encoding="utf-8-sig").splitlines()
    except Exception:
        pass
    return [n.strip() for n in names if n and n.strip()]


def edit_addresses():
    """agent.json "edit_addresses": true = edit the last-used saved address for each order instead of adding a new
    one, even with no keep_addresses list."""
    import json

    from core.browser import ROOT

    try:
        data = json.loads((ROOT / "agent.json").read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    value = data.get("edit_addresses", False)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


# Saved-address list: click "Edit address" on the first address whose row shows none of the kept names.
_EDIT_ADDRESS_JS = r"""(keep) => {
  const norm = t => ' ' + (t || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim() + ' ';
  const kept = keep.map(k => norm(k)).filter(k => k.trim());
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  for (const r of document.querySelectorAll('input[type=radio]')) {
    let row = r;
    for (let i = 0; i < 6 && row.parentElement && row.parentElement.querySelectorAll('input[type=radio]').length === 1; i++)
      row = row.parentElement;
    if (row === r || !vis(row)) continue;
    const text = norm(row.innerText);
    if (kept.some(k => text.includes(k))) continue;          // a kept address: never touched
    const link = [...row.querySelectorAll('a, button, [role=button]')]
      .find(a => vis(a) && /edit address/i.test(a.innerText || a.getAttribute('aria-label') || ''));
    if (!link) continue;
    link.click();
    return (row.innerText || '').trim().split('\n').map(s => s.trim()).find(Boolean) || 'address';
  }
  return null;
}"""


TYPED_LOOKS = 6   # of about 1 s: the list of saved addresses is drawn after the page
# Amazon US, the list of saved addresses: click "Edit" in the row of the first of ``rows`` (each: words the row must all
# show). Returns its number, "not listed" or "no list".
_EDIT_TYPED_JS = r"""(rows) => {
  const norm = t => ' ' + (t || '').toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim() + ' ';
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const list = [];
  for (const r of document.querySelectorAll('input[type=radio]')) {
    let row = r;
    for (let i = 0; i < 6 && row.parentElement && row.parentElement.querySelectorAll('input[type=radio]').length === 1; i++)
      row = row.parentElement;
    if (row === r || !vis(row)) continue;
    const name = a => norm((a.innerText || '') + ' ' + (a.getAttribute('aria-label') || ''));
    const edit = [...row.querySelectorAll('a, button, [role=button]')].filter(vis)
      .find(a => / EDIT ADDRESS /.test(name(a)) || /^ EDIT( EDIT)? $/.test(name(a)));
    if (edit) list.push([norm(row.innerText), edit]);
  }
  if (!list.length) return 'no list';
  for (let i = 0; i < rows.length; i++) {
    const hit = list.find(([text]) => rows[i].length && rows[i].every(w => text.includes(' ' + w + ' ')));
    if (hit) { hit[1].click(); return i; }
  }
  return 'not listed';
}"""
