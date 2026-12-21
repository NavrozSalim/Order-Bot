"""Whole checkout runs in a real Chrome: the vendor's web addresses are answered with local copies of their pages
(cart, checkout with saved addresses, delivery methods, payment, PayPal with a reload, success page), so
``fill_shipping`` and ``submit_order`` run exactly as on the laptop, end to end.
"""
import pytest

pw = pytest.importorskip("playwright.sync_api")

import vendors.amazon as amz
import vendors.base as base
import vendors.costway_au as cw
from vendors.amazon_au import AmazonAU
from core.browser import Account


@pytest.fixture(scope="module")
def browser():
    p = pw.sync_playwright().start()
    try:
        try:
            b = p.chromium.launch(channel="chrome", headless=True)
        except Exception:
            b = p.chromium.launch(headless=True)
    except Exception as e:
        p.stop()
        pytest.skip(f"no browser for Playwright: {e}")
    yield b
    b.close()
    p.stop()


def fast_settle(page, ms=800):
    try:
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_timeout(min(ms, 300))
    except Exception:
        pass


@pytest.fixture
def page(browser, monkeypatch):
    for mod in (base, cw, amz):
        monkeypatch.setattr(mod, "settle", fast_settle)
    monkeypatch.setattr(base, "PAUSE_MIN_MS", 1)
    monkeypatch.setattr(base, "PAUSE_MAX_MS", 2)
    monkeypatch.setattr(base, "FIND_WAIT_MS", 3000)
    ctx = browser.new_context()
    pg = ctx.new_page()
    pg.set_default_timeout(5000)
    yield pg
    ctx.close()


def serve(page, pages):
    """Answer requests whose address contains a key with that HTML (longest key wins)."""
    keys = sorted(pages, key=len, reverse=True)

    def handler(route):
        url = route.request.url
        for k in keys:
            if k in url:
                return route.fulfill(status=200, content_type="text/html", body=pages[k])
        return route.fulfill(status=404, content_type="text/html", body="<html><body>not found</body></html>")
    page.route("**/*", handler)


class Line:
    order_id, sku, ship_name, phone = "UVUDN2JG", "TFS-COW-1-New", "Emily Russo", "+61451132734"
    address1, address2, city, postcode, state_code, state_raw, country = (
        "5 Gresham Street", "", "Sydney", "2000", "NSW", "NSW", "AU")


# ---------------------------------------------------------------------------------------------- Costway
COSTWAY_CART = """<html><body><h1>Shopping Cart</h1>
<div class="cart item">3-Tier Utility Cart <a href="#" class="action action-delete">Remove item</a></div>
<button class="action primary checkout" onclick="location.href='/checkout/'">Proceed to Checkout</button>
<div class="sidebar-product-main"><div class="confirm-row"><button class="confirm-btn" title="Confirm"
  style="position:absolute;top:3000px">Confirm</button></div></div></body></html>"""

COSTWAY_CHECKOUT = """<html><body><h1>Checkout</h1>
<div id="shipping">
 <div class="shipping-address-items" id="cards">
  <div class="shipping-address-item selected-item">Navroz Home 1 Home Road Parramatta NSW 2150
    <button class="action-select-shipping-item">Ship Here</button> <button>Edit</button></div>
 </div>
 <button class="action action-show-popup" onclick="openNew()">New Address</button>
 <div class="modal-popup" id="newaddr" style="display:none;position:fixed;inset:10%;background:#fff" role="dialog">
   Shipping Address
   <input name="firstname"><input name="lastname"><input name="company"><input name="street[0]"><input name="street[1]">
   <input name="city"><select name="region_id"><option value="">Please select</option><option value="570">New South Wales</option>
   <option value="571">Victoria</option></select><input name="postcode"><input name="telephone">
   <button class="action primary action-save-address" onclick="saveNew()">Ship here</button>
   <button class="action-close" onclick="closeNew()">x</button>
 </div>
 <div id="checkout-shipping-method-load"></div>
 <div id="shipping-method-buttons-container"><button data-role="opc-continue-step" class="button action continue primary"
   onclick="next()">Next</button></div>
 <div class="message error" id="err" style="display:none">The shipping method is missing.</div>
</div>
<div id="payment" style="display:none">
 <div class="payment-method" id="ppbox"><input type="radio" name="payment[method]" id="paypal_express" value="paypal_express">
   <label for="paypal_express">PayPal</label></div>
 <div class="payment-method" id="ccbox"><input type="radio" name="payment[method]" id="cc" value="airwallex_card"
   onclick="pickCard()"><label for="cc">Credit Card - SECURE, SEAMLESS PAYMENTS</label>
   <div id="ccform" style="display:none">
    <input type="checkbox" id="billing-address-same-as-shipping-cc" name="billing-address-same-as-shipping" checked
      onchange="document.getElementById('billsel').style.display = this.checked ? 'none' : 'block'">
    <label for="billing-address-same-as-shipping-cc">My billing and shipping address are the same</label>
    <div id="billsel" style="display:none"><select name="billing_address_id"><option value="11" selected>Piyush Goplani, 46 Stringer Road
      </option><option value="">New Address</option></select><button class="action action-update" onclick="billed=1">Update</button></div>
    <iframe id="cardframe" style="width:400px;height:160px" srcdoc="<label>Card number</label><input id=n autocomplete=cc-number
      oninput=&quot;this.value=this.value.replace(/\\D/g,'').replace(/(\\d{4})(?=\\d)/g,'$1 ')&quot;>
      <input id=e autocomplete=cc-exp placeholder='MM / YY'><input id=c autocomplete=cc-csc placeholder=CVC>"></iframe>
    <button class="action primary checkout" onclick="placeOrder()">Place Order</button>
    <div class="message error" id="payerr" style="display:none"></div>
   </div></div>
</div>
<script>
function openNew(){ const m = document.getElementById('newaddr'); m.style.display='block'; m.classList.add('_show'); }
function closeNew(){ const m = document.getElementById('newaddr'); m.style.display='none'; m.classList.remove('_show'); }
function v(n){ return document.querySelector('[name="'+n+'"]').value; }
function saveNew(){
  const sel = document.querySelector('[name=region_id]');
  const text = v('firstname')+' '+v('lastname')+' '+v('street[0]')+' '+v('city')+' '+sel.options[sel.selectedIndex].text+' '+v('postcode');
  document.querySelectorAll('.shipping-address-item').forEach(c => c.classList.remove('selected-item'));
  const card = document.createElement('div'); card.className='shipping-address-item selected-item'; card.innerText = text;
  document.getElementById('cards').appendChild(card); closeNew();
  setTimeout(() => { document.getElementById('checkout-shipping-method-load').innerHTML =
    '<table class="table-checkout-shipping-method">'
    + '<tr><td><input type="radio" name="ko_unique_1" value="pickup" checked></td><td>$0.00</td><td>Local Collection (Warehouse Pickup)</td></tr>'
    + '<tr><td><input type="radio" name="ko_unique_1" value="standard"></td><td>$4.99</td><td>Standard Shipping</td></tr>'
    + '</table>'; }, 1200);
}
let billed = 0;
function pickCard(){ document.getElementById('ccform').style.display='block'; }
function placeOrder(){
  const d = document.getElementById('cardframe').contentDocument;
  const num = d.getElementById('n').value.replace(/\\s/g, ''), exp = d.getElementById('e').value, cvc = d.getElementById('c').value;
  const same = document.getElementById('billing-address-same-as-shipping-cc').checked;
  const ship = document.querySelector('#checkout-shipping-method-load input:checked').value;
  sessionStorage.setItem('order', JSON.stringify({num, exp, cvc, same, ship, billed}));
  if (num === '4000000000000002') { const e = document.getElementById('payerr'); e.innerText = 'Your card was declined.';
    e.style.display = 'block'; return; }
  location.href = 'https://au.costway.com/checkout/onepage/success/';
}
function next(){
  if (!document.querySelector('#checkout-shipping-method-load input:checked')) { document.getElementById('err').style.display='block'; return; }
  document.getElementById('shipping').style.display='none'; document.getElementById('payment').style.display='block';
  location.hash = 'payment';
}
</script></body></html>"""

COSTWAY_SUCCESS = "<html><body>Thank you for your purchase! Your order number is: 4000123456.</body></html>"


CARD_ENV = {"ORDERBOT_CARD_NUMBER": "4111 1111 1111 1111", "ORDERBOT_CARD_EXPIRY": "08/29", "ORDERBOT_CARD_CVC": "123"}


def costway_pages():
    return {"au.costway.com/checkout/cart": COSTWAY_CART, "au.costway.com/checkout/onepage/success": COSTWAY_SUCCESS,
            "au.costway.com/checkout/": COSTWAY_CHECKOUT}


ORDERS_HEAD = ("<html><body><h1>My Orders</h1><table id='my-orders-table'><tr><th>Order #</th><th>Date</th>"
               "<th>Ship To</th><th>Order Total</th><th>Status</th></tr>")


def order_row(number, name, date="4/12/2026"):
    return f"<tr><td>{number}</td><td>{date}</td><td>{name}</td><td>$625.08</td><td>Processing</td></tr>"


OLD_ROWS = order_row("AU000469713", "Mia Chen", "1/12/2026") + order_row("AU000469700", "Jo-anne Pickering", "30/11/2026")
ORDERS_BEFORE = ORDERS_HEAD + OLD_ROWS + "</table></body></html>"
ORDERS_AFTER = ORDERS_HEAD + order_row("AU000500777", "Emily Russo") + OLD_ROWS + "</table></body></html>"
ORDERS_AFTER_TWO = (ORDERS_HEAD + order_row("AU000500778", "Someone Else") + order_row("AU000500777", "Emily Russo")
                    + OLD_ROWS + "</table></body></html>")
WENT_WRONG_CHECKOUT = COSTWAY_CHECKOUT.replace(
    "location.href = 'https://au.costway.com/checkout/onepage/success/';",
    "const e = document.getElementById('payerr'); e.innerText = 'Something went wrong. Please try again later.'; "
    "e.style.display = 'block';")


def serve_costway(page, pages, lists=(ORDERS_BEFORE,)):
    """Like serve, for the whole browser context (My Orders opens in a new tab). My Orders answers from ``lists``
    in turn (the last one repeats): the list before paying first, then what it shows after the order is made."""
    keys = sorted(pages, key=len, reverse=True)
    calls = {"orders": 0}

    def handler(route):
        url = route.request.url
        if "/sales/order/history" in url:
            body = lists[min(calls["orders"], len(lists) - 1)]
            calls["orders"] += 1
            return route.fulfill(status=200, content_type="text/html", body=body)
        for k in keys:
            if k in url:
                return route.fulfill(status=200, content_type="text/html", body=pages[k])
        return route.fulfill(status=404, content_type="text/html", body="<html><body>not found</body></html>")
    page.context.route("**/*", handler)
    return calls


def card_env(monkeypatch, **over):
    for k, v in {**CARD_ENV, **over}.items():
        monkeypatch.setenv(k, v)


def test_costway_card_checkout_end_to_end(page, monkeypatch):
    card_env(monkeypatch)
    serve_costway(page, costway_pages())
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    v.fill_shipping(page, Line())  # dry run stops here: nothing typed into the card boxes
    assert "#payment" in page.url and page.is_checked("#cc") and not page.is_checked("#paypal_express")
    assert not page.is_checked("#billing-address-same-as-shipping-cc")
    assert page.frame_locator("#cardframe").locator("#n").input_value() == "" and not v.card_on_page
    card = page.inner_text(".shipping-address-item.selected-item")
    assert "5 Gresham Street" in card and "2000" in card and "New South Wales" in card
    v.submit_order(page)  # --place: type the card, Place Order
    assert v.read_order_number(page) == "4000123456"
    order = page.evaluate("JSON.parse(sessionStorage.getItem('order'))")
    assert order == {"num": "4111111111111111", "exp": "08/29", "cvc": "123", "same": False, "ship": "standard",
                     "billed": 1}


def test_costway_without_card_set_stops_before_paying(page, monkeypatch):
    for k in CARD_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("core.card.ENV_FILE", __import__("pathlib").Path("no-such.env"))
    serve(page, costway_pages())
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    with pytest.raises(base.VendorError, match="ORDERBOT_CARD_NUMBER"):
        v.fill_shipping(page, Line())


def test_costway_refused_card_is_not_recorded_and_boxes_are_emptied(page, monkeypatch):
    card_env(monkeypatch, ORDERBOT_CARD_NUMBER="4000000000000002")
    monkeypatch.setattr(cw, "PLACE_WAIT_SECONDS", 10)
    serve_costway(page, costway_pages())
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    v.fill_shipping(page, Line())
    with pytest.raises(base.VendorError, match="refused the card"):
        v.submit_order(page)
    assert page.frame_locator("#cardframe").locator("#n").input_value() == ""


def test_costway_without_standard_shipping_is_not_ordered(page, monkeypatch):
    card_env(monkeypatch)
    no_standard = COSTWAY_CHECKOUT.replace("Standard Shipping", "Express Shipping")
    serve(page, {**costway_pages(), "au.costway.com/checkout/": no_standard})
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    with pytest.raises(base.VendorError, match="Standard Shipping"):
        v.fill_shipping(page, Line())


def test_costway_cart_with_two_products_is_not_checked_out(page):
    serve(page, {"au.costway.com/checkout/cart": COSTWAY_CART.replace(
        "</h1>", '</h1><div class="cart item">Other <a href="#" class="action action-delete">Remove item</a></div>')})
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    with pytest.raises(base.VendorError, match="holds 2 products"):
        v.fill_shipping(page, Line())


def test_costway_clear_cart_removes_items(page):
    state = {"items": 2}

    def handler(route):
        url = route.request.url
        if "remove" in url:
            state["items"] = max(0, state["items"] - 1)
        rows = "".join('<div class="cart item">X <a href="/checkout/cart/?remove=1" class="action action-delete">'
                       'Remove item</a></div>' for _ in range(state["items"]))
        sidebar = COSTWAY_CART[COSTWAY_CART.index('<div class="sidebar-product-main">'):]  # hidden Confirm button
        body = "<html><body>" + (rows or "You have no items in your shopping cart.") + sidebar
        route.fulfill(status=200, content_type="text/html", body=body)
    page.route("**/*", handler)
    cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1")).clear_cart(page)
    assert state["items"] == 0


# ---------------------------------------------------------------------------------------------- Amazon AU
def a_btn(id_, text, onclick):
    return (f'<span class="a-button a-button-primary" id="{id_}"><span class="a-button-inner">'
            f'<input class="a-button-input" type="submit" aria-labelledby="{id_}-announce" onclick="{onclick};return false">'
            f'<span class="a-button-text" id="{id_}-announce">{text}</span></span></span>')


AMZ_CART = ("<html><body><h1>Shopping Cart</h1><input type='submit' name='proceedToRetailCheckout' value='Proceed to checkout' "
            "onclick=\"location.href='/checkout/entry/cart';return false\"></body></html>")
AMZ_CONTINUE = "<html><body>Before you continue" + a_btn("c", "Continue", "location.href='/checkout/p/address'") + "</body></html>"
AMZ_CHECKOUT = """<html><body><h1>Secure checkout</h1>
<div id="shipaddress">Delivering to Navroz, 1 Home Road, PARRAMATTA NSW 2150 <a id="addressChangeLinkId" href="#"
 onclick="document.getElementById('list').style.display='block';return false">Change</a></div>
<div id="list" style="display:none"><a id="add-new-address-popover-link" href="#"
 onclick="document.getElementById('pop-modal').style.display='block';document.getElementById('backdrop').style.display='block';return false">Add a new delivery address</a></div>
<input type="radio" name="sel" checked> Greg Hearne, UNIT 151 NEWPORT VILLAGE 1A LINCOLN ROAD, PORT MACQUARIE, NSW, 2444
""" + a_btn("deliverHere", "Deliver to this address",
            "location.href='/checkout/p/review?n=Greg%20Hearne&s=1A%20Lincoln%20Road&c=PORT%20MACQUARIE&p=2444'") + """
<div id="backdrop" style="display:none;position:fixed;inset:0;background:rgba(0,0,0,.4);z-index:5" onclick="closeForm()"></div>
<div style="height:3000px">page behind the window</div>
<div class="a-popover a-popover-modal" role="dialog" id="pop-modal"
     style="display:none;position:fixed;top:5%;left:20%;width:60%;height:80%;overflow-y:auto;background:#fff;z-index:10">
<header>Add an address <button class="a-button-close a-declarative" aria-label="Close" onclick="closeForm()">x</button></header>
<form id="form" onsubmit="return false">
<div class="a-alert-content" id="alert" style="display:none"></div>
<select id="address-ui-widgets-countryCode-dropdown-nativeId" onchange="redraw()"><option value="AU" selected>Australia</option>
 <option value="US">United States</option><option value="GB">United Kingdom</option><option value="DE">Deutschland</option></select>
<input id="address-ui-widgets-enterAddressFullName"><input id="address-ui-widgets-enterAddressPhoneNumber">
<input id="address-ui-widgets-enterAddressLine1"><input id="address-ui-widgets-enterAddressLine2">
<input id="address-ui-widgets-enterAddressPostalCode" oninput="loadSuburbs(this.value)">
<span class="a-dropdown-container"><select id="address-ui-widgets-enterAddressCity-dropdown-nativeId" style="display:none">
 <option value="">Select</option></select>
 <span tabindex="-1" aria-hidden="true" id="address-ui-widgets-enterAddressCity" class="a-button a-button-dropdown">
 <span class="a-button-inner"><span class="a-button-text a-dropdown-prompt" onclick="openList()">Select</span></span></span></span>
<div class="a-popover" id="pop" style="display:none"><ul id="sub"></ul></div>
<div style="height:1400px">Make this my default address. Delivery instructions (optional)</div>
<span id="useWrap" style="display:none">""" + a_btn("address-ui-widgets-form-submit-button", "Use this address", "useAddr()") + """</span>
</form></div>
<script>
function closeForm(){ document.getElementById('form').reset(); document.getElementById('pop-modal').style.display='none';
  document.getElementById('backdrop').style.display='none'; }
function loadSuburbs(v){ if (v.length < 4) return;
  setTimeout(() => { document.getElementById('useWrap').style.display='inline'; }, 1500);
  setTimeout(() => {
  document.getElementById('address-ui-widgets-enterAddressCity-dropdown-nativeId').innerHTML =
    '<option value="">Select</option><option value="CRAIGMORE">CRAIGMORE</option><option value="BLAKEVIEW">BLAKEVIEW</option>';
  document.getElementById('sub').innerHTML = '<li><a class="a-dropdown-link" onclick="pick(\\'CRAIGMORE\\')">CRAIGMORE</a></li>'
    + '<li><a class="a-dropdown-link" onclick="pick(\\'BLAKEVIEW\\')">BLAKEVIEW</a></li>'; }, 600); }
function openList(){ document.getElementById('pop').style.display='block'; }
function pick(v){ document.getElementById('address-ui-widgets-enterAddressCity-dropdown-nativeId').value = v;
  document.getElementById('pop').style.display='none'; document.querySelector('.a-dropdown-prompt').innerText = v; }
function g(i){ return document.getElementById('address-ui-widgets-'+i).value; }
function redraw(){  // like Amazon: choosing a country draws the form again, empty
  document.querySelectorAll('#form input').forEach(i => { i.value = ''; });
  document.getElementById('address-ui-widgets-enterAddressCity-dropdown-nativeId').value = ''; }
function useAddr(){
  const missing = [];
  if (!g('enterAddressFullName')) missing.push('Please enter a name.');
  if (!g('enterAddressPhoneNumber')) missing.push('Please enter a phone number so we can call if there are any issues with delivery.');
  if (missing.length) { const a = document.getElementById('alert'); a.innerText = missing.join(' '); a.style.display = 'block'; return; }
  const city = document.getElementById('address-ui-widgets-enterAddressCity-dropdown-nativeId').value;
  if (!city) { alert('pick a suburb'); return; }
  const q = new URLSearchParams({n: g('enterAddressFullName'), s: g('enterAddressLine1'), c: city, p: g('enterAddressPostalCode')});
  location.href = '/checkout/p/review?' + q.toString();
}
</script></body></html>"""
AMZ_REVIEW = """<html><body><h1>Review your order</h1><div id="addr"></div>""" + a_btn(
    "placeOrder", "Place your order", "location.href='/gp/buy/thankyou'") + """
<script>const q = new URLSearchParams(location.search);
document.getElementById('addr').innerText = 'Delivering to ' + q.get('n') + ', ' + q.get('s').toUpperCase() + ', ' + q.get('c') + ' SA ' + q.get('p');
</script></body></html>"""
AMZ_THANKS = "<html><body>Order placed, thanks! Order # 249-1234567-7654321</body></html>"


class AmzLine(Line):
    order_id, sku, ship_name, phone = "AEQMVZWG", "TFS-KAZ-1-New", "Ange N", "+61435724555"
    address1, city, postcode, state_code, state_raw = "65 Somerset Grove", "Craigmore", "5114", "SA", "SA"


def test_amazon_au_checkout_end_to_end(page):
    serve(page, {"/gp/cart/view.html": AMZ_CART, "/checkout/entry/cart": AMZ_CONTINUE, "/checkout/p/address": AMZ_CHECKOUT,
                 "/checkout/p/review": AMZ_REVIEW, "/gp/buy/thankyou": AMZ_THANKS})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    line = AmzLine()
    v.fill_shipping(page, line)  # dry-run stops on the review page, address confirmed
    assert "/checkout/p/review" in page.url
    assert "CRAIGMORE" in page.inner_text("#addr") and "65 SOMERSET GROVE" in page.inner_text("#addr")
    v.submit_order(page)
    assert v.read_order_number(page) == "249-1234567-7654321"


def test_amazon_review_with_wrong_address_is_not_ordered(page):
    wrong = AMZ_REVIEW.replace("q.get('s').toUpperCase()", "'1 HOME ROAD'")
    serve(page, {"/gp/cart/view.html": AMZ_CART, "/checkout/entry/cart": AMZ_CONTINUE, "/checkout/p/address": AMZ_CHECKOUT,
                 "/checkout/p/review": wrong})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    with pytest.raises(base.VendorError, match="address not confirmed"):
        v.fill_shipping(page, AmzLine())


LATE_SHADOW_REVIEW = """<html><body><h1>Secure checkout</h1>""" + a_btn("placeOrder", "Place your order", "") + """
<delivery-address id="d"></delivery-address>
<script>setTimeout(() => { const r = document.getElementById('d').attachShadow({mode: 'open'});
  r.innerHTML = '<div>Delivering to Ange N<br>65 Somerset Grove, CRAIGMORE, SA, 5114, Australia</div>'; }, 3000);</script>
</body></html>"""

IFRAME_REVIEW = """<html><body><h1>Secure checkout</h1>""" + a_btn("placeOrder", "Place your order", "") + """
<iframe srcdoc="<div>Delivering to Ange N, 65 Somerset Grv, Craigmore SA 5114</div>"></iframe></body></html>"""


@pytest.mark.parametrize("html", [LATE_SHADOW_REVIEW, IFRAME_REVIEW])
def test_address_found_when_late_in_shadow_dom_or_frame(page, html):
    page.set_content(html)
    AmazonAU(Account("a", "amazon_au", "au", "Default")).confirm_address_shown(page, AmzLine())


def test_review_without_customer_address_is_not_ordered(page, monkeypatch):
    monkeypatch.setattr(base, "ADDRESS_WAIT_SECONDS", 4)
    page.set_content(LATE_SHADOW_REVIEW.replace("65 Somerset Grove, CRAIGMORE, SA, 5114", "1 Home Road, PARRAMATTA NSW 2150"))
    with pytest.raises(base.VendorError, match="missing postcode, house number, street name"):
        AmazonAU(Account("a", "amazon_au", "au", "Default")).confirm_address_shown(page, AmzLine())


# Variant: "Use this address" closes the form and adds the new address to the list, NOT ticked;
# "Deliver to this address" delivers to whichever radio is ticked (Greg Hearne unless the bot ticks Ange N).
AMZ_CHECKOUT_LIST = AMZ_CHECKOUT.replace(
    '<input type="radio" name="sel" checked> Greg Hearne',
    '<div id="rows"><div class="address-row"><input type="radio" name="sel" checked '
    'data-q="n=Greg%20Hearne&s=1A%20Lincoln%20Road&c=PORT%20MACQUARIE&p=2444"> Greg Hearne').replace(
    'PORT MACQUARIE, NSW, 2444\n', 'PORT MACQUARIE, NSW, 2444</div></div>\n').replace(
    "location.href='/checkout/p/review?n=Greg%20Hearne&s=1A%20Lincoln%20Road&c=PORT%20MACQUARIE&p=2444'",
    "location.href='/checkout/p/review?'+document.querySelector('input[name=sel]:checked').dataset.q").replace(
    "location.href = '/checkout/p/review?' + q.toString();",
    "const row = document.createElement('div'); row.className = 'address-row';"
    "row.innerHTML = '<input type=radio name=sel data-q=\"' + q.toString() + '\"> ' + g('enterAddressFullName') + ' '"
    " + g('enterAddressLine1').toUpperCase() + ', ' + city + ', SA, ' + g('enterAddressPostalCode') + ', Australia';"
    "document.getElementById('rows').appendChild(row); document.getElementById('pop-modal').style.display='none';"
    "document.getElementById('backdrop').style.display='none';")


def test_amazon_address_list_after_use_this_address_ticks_customer(page):
    assert AMZ_CHECKOUT_LIST != AMZ_CHECKOUT and "appendChild(row)" in AMZ_CHECKOUT_LIST
    serve(page, {"/gp/cart/view.html": AMZ_CART, "/checkout/entry/cart": AMZ_CONTINUE, "/checkout/p/address": AMZ_CHECKOUT_LIST,
                 "/checkout/p/review": AMZ_REVIEW, "/gp/buy/thankyou": AMZ_THANKS})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v.fill_shipping(page, AmzLine())
    addr = page.inner_text("#addr")
    assert "65 SOMERSET GROVE" in addr and "5114" in addr and "Greg" not in addr


AMZ_PRODUCT = """<html><body><span id="productTitle"> SD Card Reader for iPhone Lightning Camera Memory Adapter(2Pack) MFI
Certified Photo Photography Viewer Adaptador Accessories for 11 12 13 14 Pro Max </span></body></html>"""
AMZ_THANKS_NO_NUMBER = "<html><body>Order placed, thanks! Confirmation will be sent to your email.</body></html>"
AMZ_HISTORY = """<html><body><h1>Your Orders</h1>
<div class="order-card js-order-card">ORDER PLACED 13 November 2026 TOTAL $12.99 DISPATCH TO Greg Hearne
  ORDER # 249-1111111-2222222 Kitchen Scale Digital 5kg</div>
<div class="order-card js-order-card">ORDER PLACED 13 November 2026 TOTAL $4.70 DISPATCH TO Ange N
  ORDER # 503-7159982-8255043 SD Card Reader for iPhone Lightning Camera Memory Adapter(2Pack) MFI Certified Photo Photography Viewer Adaptador Accessories for 11 12 1...</div>
<div class="order-card js-order-card">ORDER PLACED 1 November 2026 DISPATCH TO Ange N
  ORDER # 503-0000000-0000000 Phone case</div>
</body></html>"""


def test_amazon_order_number_from_returns_and_orders(page):
    serve(page, {"/dp/B0C2GWBYZ2": AMZ_PRODUCT, "/gp/cart/view.html": AMZ_CART, "/checkout/entry/cart": AMZ_CONTINUE,
                 "/checkout/p/address": AMZ_CHECKOUT, "/checkout/p/review": AMZ_REVIEW,
                 "/gp/buy/thankyou": AMZ_THANKS_NO_NUMBER, "/gp/css/order-history": AMZ_HISTORY})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v.open_product(page, "https://www.amazon.com.au/dp/B0C2GWBYZ2")
    v.fill_shipping(page, AmzLine())
    v.submit_order(page)
    assert v.read_order_number(page) == "503-7159982-8255043"


def test_amazon_order_not_in_history_stays_unread(page):
    serve(page, {"/dp/B0C2GWBYZ2": AMZ_PRODUCT, "/gp/buy/thankyou": AMZ_THANKS_NO_NUMBER,
                 "/gp/css/order-history": AMZ_HISTORY.replace("SD Card Reader", "Other thing")})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v.open_product(page, "https://www.amazon.com.au/dp/B0C2GWBYZ2")
    v._ship_name = "Ange N"
    page.goto("https://www.amazon.com.au/gp/buy/thankyou")
    page.wait_for_timeout = lambda ms: None  # skip the 5 s waits between tries
    assert v.read_order_number(page) is None


# Address book like the live account: two kept addresses (never edited) and an old customer's address.
def _row(i, name, street, city, state, pc, checked=False):
    q = f"n={name}&s={street}&c={city}&p={pc}".replace(" ", "%20")
    return (f'<div class="address-row" id="row{i}"><input type="radio" name="sel" data-q="{q}"{" checked" if checked else ""}> '
            f'<span class="t"><b>{name}</b><br>{street}, {city}, {state}, {pc}, Australia</span><br>'
            f'<a href="#" class="edit" onclick="editRow({i});return false">Edit address</a> | <a href="#">Add delivery instructions</a></div>')


AMZ_EDIT_BOOK = """<html><body><h1>Select a delivery address</h1><div id="rows">""" + \
    _row(1, "Nisha Sharma", "23 Bellflower Ave", "TALLAWONG", "NSW", "2762") + \
    _row(2, "Greg Hearne", "UNIT 151 1A LINCOLN ROAD", "PORT MACQUARIE", "NSW", "2444", checked=True) + \
    _row(3, "Piyush Goplani", "46 STRINGER ROAD", "NORTH KELLYVILLE", "NSW", "2155") + \
    """</div><a id="add-new-address-popover-link" href="#" onclick="openForm(0);return false">Add a new delivery address</a>
""" + a_btn("deliverHere", "Deliver to this address",
            "location.href='/checkout/p/review?'+document.querySelector('input[name=sel]:checked').dataset.q") + """
<div class="a-popover a-popover-modal" role="dialog" id="pop" style="display:none;position:fixed;top:5%;left:20%;width:60%;height:80%;overflow-y:auto;background:#fff">
<form onsubmit="return false">
<select id="address-ui-widgets-countryCode-dropdown-nativeId"><option value="AU" selected>Australia</option><option value="US">United States</option></select>
<input id="address-ui-widgets-enterAddressFullName"><input id="address-ui-widgets-enterAddressPhoneNumber">
<input id="address-ui-widgets-enterAddressLine1"><input id="address-ui-widgets-enterAddressLine2">
<input id="address-ui-widgets-enterAddressPostalCode"><input id="address-ui-widgets-enterAddressCity">
""" + a_btn("address-ui-widgets-form-submit-button", "Use this address", "save()") + """
</form></div>
<script>
let editing = 0;
const f = i => document.getElementById('address-ui-widgets-' + i);
function openForm(i) { editing = i; document.getElementById('pop').style.display = 'block'; }
function editRow(i) {  // like Amazon: the form opens filled with that address
  const t = document.querySelector('#row' + i + ' .t').innerText.split(String.fromCharCode(10));
  const parts = t[1].split(', ');
  f('enterAddressFullName').value = t[0]; f('enterAddressPhoneNumber').value = '0400000000';
  f('enterAddressLine1').value = parts[0]; f('enterAddressLine2').value = 'Old line two';
  f('enterAddressCity').value = parts[1]; f('enterAddressPostalCode').value = parts[3];
  openForm(i);
}
function save() {
  const v = k => f(k).value;
  const q = new URLSearchParams({n: v('enterAddressFullName'), s: v('enterAddressLine1'), c: v('enterAddressCity'), p: v('enterAddressPostalCode')});
  const html = '<input type="radio" name="sel" checked data-q="' + q + '"> <span class="t"><b>' + v('enterAddressFullName') + '</b><br>'
    + v('enterAddressLine1') + (v('enterAddressLine2') ? ' ' + v('enterAddressLine2') : '') + ', ' + v('enterAddressCity').toUpperCase()
    + ', SA, ' + v('enterAddressPostalCode') + ', Australia</span><br><a href="#" class="edit">Edit address</a>';
  document.querySelectorAll('input[name=sel]').forEach(r => { r.checked = false; });
  if (editing) { document.getElementById('row' + editing).innerHTML = html; }
  else { const d = document.createElement('div'); d.className = 'address-row'; d.innerHTML = html; document.getElementById('rows').appendChild(d); }
  document.getElementById('pop').style.display = 'none';
}
</script></body></html>"""


def _run_book(page, monkeypatch, keep, edit=False):
    monkeypatch.setattr(amz, "keep_addresses", lambda: keep)
    monkeypatch.setattr(amz, "edit_addresses", lambda: edit)
    serve(page, {"/gp/cart/view.html": AMZ_CART, "/checkout/entry/cart": AMZ_CONTINUE, "/checkout/p/address": AMZ_EDIT_BOOK,
                 "/checkout/p/review": AMZ_REVIEW})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    rows = {}

    orig = v.save_new_address

    def spy(p):
        orig(p)
        rows["after"] = p.evaluate("[...document.querySelectorAll('.address-row')].map(r => r.innerText)")
    v.save_new_address = spy
    v.fill_shipping(page, AmzLine())
    return v, rows["after"]


def test_amazon_edits_old_customer_address_not_kept_ones(page, monkeypatch):
    v, rows = _run_book(page, monkeypatch, ["Nisha Sharma", "Piyush Goplani"])
    assert v.edited_address == "Greg Hearne"
    assert len(rows) == 3                                         # nothing added
    assert "Nisha Sharma" in rows[0] and "23 Bellflower Ave" in rows[0]   # kept, untouched
    assert "Piyush Goplani" in rows[2] and "46 STRINGER ROAD" in rows[2]  # kept, untouched
    assert "Ange N" in rows[1] and "65 Somerset Grove" in rows[1] and "Greg" not in rows[1]
    assert "Old line two" not in rows[1]                           # old line 2 cleared
    assert "65 SOMERSET GROVE" in page.inner_text("#addr")


def test_amazon_adds_new_address_when_every_address_is_kept(page, monkeypatch):
    v, rows = _run_book(page, monkeypatch, ["Nisha Sharma", "Piyush Goplani", "Greg Hearne"])
    assert v.edited_address == "" and len(rows) == 4
    assert "Greg Hearne" in rows[1] and "Nisha Sharma" in rows[0] and "Piyush Goplani" in rows[2]
    assert "Ange N" in rows[3]


def test_amazon_without_keep_list_never_edits(page, monkeypatch):
    v, rows = _run_book(page, monkeypatch, [])
    assert v.edited_address == "" and len(rows) == 4 and "Greg Hearne" in rows[1]


def test_amazon_edit_addresses_setting_edits_the_top_address_without_a_keep_list(page, monkeypatch):
    v, rows = _run_book(page, monkeypatch, [], edit=True)
    assert v.edited_address == "Nisha Sharma"                    # the top (last used) address
    assert len(rows) == 3                                         # nothing added
    assert "Ange N" in rows[0] and "65 Somerset Grove" in rows[0] and "Nisha" not in rows[0]


# Back on the saved-address list after Amazon's error page: the list draws a few seconds late and the
# customer's address is folded under "Show more addresses".
LATE_ADDRESS_LIST = """<html><body><h1>Secure checkout</h1><div id="app" style="display:none">
<div id="rows"><div class="address-row"><input type="radio" name="sel" checked
 data-q="n=Greg%20Hearne&s=1A%20Lincoln%20Road&c=PORT%20MACQUARIE&p=2444"> Greg Hearne, 1A LINCOLN ROAD, PORT MACQUARIE, NSW, 2444</div></div>
<a href="#" onclick="showMore();return false">Show more addresses</a>
""" + a_btn("deliverHere", "Deliver to this address",
            "location.href='/checkout/p/review?'+document.querySelector('input[name=sel]:checked').dataset.q") + """
</div><script>
setTimeout(() => { document.getElementById('app').style.display = 'block'; }, 4000);
function showMore(){ const r = document.createElement('div'); r.className = 'address-row';
  r.innerHTML = '<input type=radio name=sel data-q="n=Ange%20N&s=65%20Somerset%20Grove&c=CRAIGMORE&p=5114"> '
    + 'Ange N, 65 SOMERSET GROVE, CRAIGMORE, SA, 5114, Australia';
  document.getElementById('rows').appendChild(r); }
</script></body></html>"""


def test_amazon_late_address_list_with_show_more(page):
    serve(page, {"/checkout/p/p-1/address": LATE_ADDRESS_LIST, "/checkout/p/review": AMZ_REVIEW})
    page.goto("https://www.amazon.com.au/checkout/p/p-1/address")
    AmazonAU(Account("a", "amazon_au", "au", "Default")).address_to_review(page, AmzLine())
    assert "/checkout/p/review" in page.url
    addr = page.inner_text("#addr")
    assert "65 SOMERSET GROVE" in addr and "Greg" not in addr


def test_amazon_address_list_slower_than_one_look(page, monkeypatch):
    """Seen on the laptop after Amazon's error page: the list drew after the first look gave up ("not
    recognised yet") and the run failed on the address page. The bot now looks again until the review page."""
    monkeypatch.setattr(amz, "ADDRESS_LIST_WAIT_MS", 2000)   # list shows after 4 s, longer than one look
    serve(page, {"/checkout/p/p-1/address": LATE_ADDRESS_LIST, "/checkout/p/review": AMZ_REVIEW})
    page.goto("https://www.amazon.com.au/checkout/p/p-1/address")
    AmazonAU(Account("a", "amazon_au", "au", "Default")).address_to_review(page, AmzLine())
    assert "/checkout/p/review" in page.url
    addr = page.inner_text("#addr")
    assert "65 SOMERSET GROVE" in addr and "Greg" not in addr


def test_amazon_checkout_page_that_never_draws_stops_in_time(page, monkeypatch):
    import time as _time

    monkeypatch.setattr(amz, "ADDRESS_LIST_WAIT_MS", 1000)
    monkeypatch.setattr(amz, "CHECKOUT_PAGE_WAIT_MS", 5000)
    serve(page, {"/checkout/p/p-1/address": "<html><body><h1>Secure checkout</h1>loading...</body></html>"})
    page.goto("https://www.amazon.com.au/checkout/p/p-1/address")
    start = _time.monotonic()
    AmazonAU(Account("a", "amazon_au", "au", "Default")).address_to_review(page, AmzLine())
    assert _time.monotonic() - start < 20
    assert "/checkout/p/p-1/address" in page.url   # nothing clicked, fill_shipping then reports the page


# Amazon's "Before you go" page between the cart and checkout: offers with "Add to cart", and Continue. A box
# that only *contains* the word Continue ("Continue shopping") holds an offer's Add to cart: it is never clicked.
AMZ_BYG = ("<html><body><h1>Before you go</h1><p>Customers also bought</p>"
           "<div class='a-carousel-container'><ol class='a-carousel'>"
           "<li data-asin='B0FRAMEO'><span class='offer'>Frameo 10.1 Inch WiFi Digital Picture Frame. Continue shopping "
           + a_btn("add1", "Add to cart", "location.href='/added-offer'") + "</span></li>"
           "<li data-asin='B0OTHER'>Other offer " + a_btn("add2", "Add to cart", "location.href='/added-offer'") + "</li>"
           "</ol>" + a_btn("next", "Next page", "") + "</div>"
           + a_btn("back", "Back to Cart", "location.href='/gp/cart/view.html'")
           + a_btn("byg-continue", "Continue", "location.href='/checkout/p/address'") + "</body></html>")
AMZ_CART_TO_BYG = AMZ_CART.replace("/checkout/entry/cart", "/checkout/byg/ref=ox_sc_byg_proceed_defaultCarousel")


def test_amazon_before_you_go_page_clicks_continue_not_add_to_cart(page):
    serve(page, {"/gp/cart/view.html": AMZ_CART_TO_BYG, "/checkout/byg/": AMZ_BYG, "/checkout/p/address": AMZ_CHECKOUT,
                 "/checkout/p/review": AMZ_REVIEW, "/added-offer": "<html><body>Added to cart</body></html>"})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v.fill_shipping(page, AmzLine())
    assert "/checkout/p/review" in page.url
    assert "CRAIGMORE" in page.inner_text("#addr")


def test_amazon_us_before_you_go_continue_to_checkout(page):
    byg = AMZ_BYG.replace(a_btn("byg-continue", "Continue", "location.href='/checkout/p/address'"),
                          a_btn("byg-continue", "Continue to checkout", "location.href='/checkout/p/address'"))
    assert "Continue to checkout" in byg
    serve(page, {"/gp/cart/view.html": AMZ_CART_TO_BYG, "/checkout/byg/": byg, "/checkout/p/address": AMZ_CHECKOUT,
                 "/checkout/p/review": AMZ_REVIEW, "/added-offer": "<html><body>Added to cart</body></html>"})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v.fill_shipping(page, AmzLine())
    assert "/checkout/p/review" in page.url


def test_amazon_old_loose_continue_rule_is_gone():
    assert "span:has-text('Continue') input" not in amz.INTERSTITIAL_CONTINUE
    assert all("has-text('Continue')" not in s for s in amz.INTERSTITIAL_CONTINUE)


def test_amazon_extra_item_on_the_review_page_is_not_ordered(page):
    extra = AMZ_REVIEW.replace("<h1>Review your order</h1>", "<h1>Review your order</h1><p>Items (2): $107.98</p>")

    class OneItem(AmzLine):
        buy_qty = 1

    serve(page, {"/gp/cart/view.html": AMZ_CART, "/checkout/entry/cart": AMZ_CONTINUE, "/checkout/p/address": AMZ_CHECKOUT,
                 "/checkout/p/review": extra})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    with pytest.raises(base.VendorError, match="shows 2 item"):
        v.fill_shipping(page, OneItem())


def test_amazon_cart_with_another_item_is_not_checked_out(page):
    cart = AMZ_CART.replace("<h1>Shopping Cart</h1>", "<h1>Shopping Cart</h1><p>Subtotal (2 items): $40.00</p>")

    class OneItem(AmzLine):
        buy_qty = 1

    serve(page, {"/gp/cart/view.html": cart})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    with pytest.raises(base.VendorError, match="cart shows 2 item"):
        v.fill_shipping(page, OneItem())


# "Deliver to" on the product page: the first click (made before Amazon has set the link up) opens nothing; the
# click after a reload, on the buy box's "Deliver to" link, opens the location window with the postcode box.
AMZ_PRODUCT_SLOW_GLOW = """<html><body>
<div id="nav-global-location-slot"><a id="nav-global-location-popover-link" href="#" onclick="tap();return false">
<span id="glow-ingress-line2">Parramatta 2150</span></a></div>
<div id="rightCol"><a id="contextualIngressPtLink" href="#" onclick="tap();return false">Deliver to Navroz - Parramatta 2150</a></div>
<div id="glow" style="display:none"><input id="GLUXPostalCodeWithCity_PostalCodeInput"></div>
<script>
function tap(){ const n = Number(sessionStorage.getItem('glowTaps') || 0) + 1; sessionStorage.setItem('glowTaps', n);
  if (n >= 2) document.getElementById('glow').style.display = 'block'; }
</script></body></html>"""


def test_amazon_deliver_to_window_that_opens_on_the_second_try(page, monkeypatch):
    monkeypatch.setattr(amz, "GLOW_BOX_WAIT_MS", 1500)
    serve(page, {"/dp/B0CGZVHXQM": AMZ_PRODUCT_SLOW_GLOW})
    page.goto("https://www.amazon.com.au/dp/B0CGZVHXQM")
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    box = v.open_glow(page)
    assert box is not None and box.get_attribute("id") == "GLUXPostalCodeWithCity_PostalCodeInput"
    assert page.evaluate("sessionStorage.getItem('glowTaps')") == "2"


def test_amazon_deliver_to_window_that_never_opens_stops_after_three_tries(page, monkeypatch):
    monkeypatch.setattr(amz, "GLOW_BOX_WAIT_MS", 500)
    never = AMZ_PRODUCT_SLOW_GLOW.replace("if (n >= 2)", "if (n >= 99)")
    serve(page, {"/dp/B0CGZVHXQM": never})
    page.goto("https://www.amazon.com.au/dp/B0CGZVHXQM")
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    with pytest.raises(base.VendorError, match="not found after 3 tries"):
        v.open_glow(page)
    assert page.evaluate("sessionStorage.getItem('glowTaps')") == "3"


# One checkout of two items that Amazon split into two orders: each item's order found by the ASIN in its link.
AMZ_THANKS_SPLIT = """<html><body>Order placed, thanks! Your items will arrive in 2 orders.
<div>Order # 503-5172413-7311817</div><div>Order # 503-0595304-9777401</div></body></html>"""
AMZ_HISTORY_SPLIT = """<html><body><h1>Your Orders</h1>
<div class="order-card js-order-card">ORDER PLACED 29 November 2026 DISPATCH TO Ange N ORDER # 503-0595304-9777401
  <a href="/gp/product/B0AAAAAAA2/ref=ppx_yo_dt_b_asin_title">Garden hose 30m</a></div>
<div class="order-card js-order-card">ORDER PLACED 29 November 2026 DISPATCH TO Ange N ORDER # 503-5172413-7311817
  <a href="/dp/B0AAAAAAA1?ref=ppx">Kitchen scale</a></div>
<div class="order-card js-order-card">ORDER PLACED 2 November 2026 DISPATCH TO Ange N ORDER # 503-9999999-9999999
  <a href="/dp/B0AAAAAAA1?ref=ppx">Kitchen scale</a></div>
</body></html>"""


def test_amazon_split_order_numbers_matched_to_items(page):
    from types import SimpleNamespace
    serve(page, {"/gp/buy/thankyou": AMZ_THANKS_SPLIT, "/gp/css/order-history": AMZ_HISTORY_SPLIT})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v._ship_name = "Ange N"
    page.goto("https://www.amazon.com.au/gp/buy/thankyou")
    page.wait_for_timeout = lambda ms: None
    got = v.read_order_numbers(page, [SimpleNamespace(url="https://www.amazon.com.au/dp/B0AAAAAAA1"),
                                      SimpleNamespace(url="https://www.amazon.com.au/dp/B0AAAAAAA2")])
    assert got == [("503-5172413-7311817", ""), ("503-0595304-9777401", "")]


# "Usually dispatched within 4 to 5 days" (no stock words) with Add to Cart and a quantity list: in stock.
AMZ_PRODUCT_DISPATCH = """<html><body><span id="productTitle">67 Christmas Ornament</span>
<div id="availability"><span>Usually dispatched within 4 to 5 days</span></div>
<select id="quantity" name="quantity">""" + "".join(f'<option value="{i}">{i}</option>' for i in range(1, 98)) + """</select>
<input id="add-to-cart-button" type="submit" value="Add to cart"></body></html>"""


def test_amazon_usually_dispatched_counts_as_in_stock(page):
    serve(page, {"/dp/B0G29WXGL9": AMZ_PRODUCT_DISPATCH})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v.open_product(page, "https://www.amazon.com.au/dp/B0G29WXGL9")
    assert v.read_stock(page) == 97


def test_amazon_unavailable_is_not_in_stock(page):
    serve(page, {"/dp/B0G29WXGL9": AMZ_PRODUCT_DISPATCH.replace(
        "Usually dispatched within 4 to 5 days", "Currently unavailable. We don't know when or if this item will be back in stock.")})
    v = AmazonAU(Account("a", "amazon_au", "au", "Default"))
    v.open_product(page, "https://www.amazon.com.au/dp/B0G29WXGL9")
    assert v.read_stock(page) == 0


def _stepper_cart(page, deletable=True):
    """A cart drawn with quantity steppers: only a trash button per item (aria-label "Delete <title>")."""
    state = {"items": 2}

    def handler(route):
        url = route.request.url
        if "/cart/delete" in url:
            if deletable:
                state["items"] = max(0, state["items"] - 1)
            return route.fulfill(status=200, content_type="text/html", body="<html><body>ok</body></html>")
        if "/gp/cart/view.html" in url:
            rows = "".join(f'<div class="sc-list-item">Item {i} <button aria-label="Delete Item {i}" '
                           f'onclick="fetch(\'/cart/delete\').then(() => location.reload())">trash</button></div>'
                           for i in range(state["items"]))
            body = (f'<html><body><span id="nav-cart-count">{state["items"]}</span>'
                    f'<div id="sc-active-cart">{rows}</div></body></html>')
            return route.fulfill(status=200, content_type="text/html", body=body)
        return route.fulfill(status=404, body="")
    page.route("**/*", handler)
    return state


def test_amazon_clear_cart_uses_the_trash_buttons(page):
    state = _stepper_cart(page)
    AmazonAU(Account("a", "amazon_au", "au", "Default")).clear_cart(page)
    assert state["items"] == 0


def test_amazon_cart_that_does_not_empty_stops_the_order(page):
    _stepper_cart(page, deletable=False)
    with pytest.raises(base.VendorError):
        AmazonAU(Account("a", "amazon_au", "au", "Default")).clear_cart(page)


def placed_with_error_page(page, monkeypatch, lists, **pages):
    card_env(monkeypatch)
    monkeypatch.setattr(cw, "PLACE_WAIT_SECONDS", 20)
    serve_costway(page, {**costway_pages(), "au.costway.com/checkout/": WENT_WRONG_CHECKOUT, **pages}, lists)
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    v.fill_shipping(page, Line())
    v.submit_order(page)
    return v


def test_costway_something_went_wrong_after_place_order_reads_the_new_order(page, monkeypatch):
    """Costway made the order but showed "Something went wrong": the number is the one new in My Orders."""
    v = placed_with_error_page(page, monkeypatch, (ORDERS_BEFORE, ORDERS_AFTER))
    assert "success" not in page.url and "/checkout" in page.url
    assert page.frame_locator("#cardframe").locator("#n").input_value() == ""  # card boxes emptied
    assert v.read_order_number(page) == "AU000500777"
    assert len(page.context.pages) == 1  # the My Orders tab was closed again


def test_costway_new_order_that_shows_up_late_is_waited_for(page, monkeypatch):
    v = placed_with_error_page(page, monkeypatch, (ORDERS_BEFORE, ORDERS_BEFORE, ORDERS_AFTER))
    assert v.find_new_order(page, looks=3, wait_s=0.2) == "AU000500777"


def test_costway_two_new_orders_picks_the_customers_one(page, monkeypatch):
    v = placed_with_error_page(page, monkeypatch, (ORDERS_BEFORE, ORDERS_AFTER_TWO))
    assert v.read_order_number(page) == "AU000500777"


def test_costway_no_new_order_stays_unread(page, monkeypatch):
    v = placed_with_error_page(page, monkeypatch, (ORDERS_BEFORE,))
    assert v.find_new_order(page, looks=2, wait_s=0.2) is None


def test_costway_my_orders_not_read_before_paying_stays_unread(page, monkeypatch):
    v = placed_with_error_page(page, monkeypatch, ("<html><body>Please try later</body></html>", ORDERS_AFTER))
    assert v._known_orders is None
    assert v.read_order_number(page) is None


def test_costway_recheck_order_id_reads_my_orders(page, monkeypatch):
    serve_costway(page, costway_pages(), (ORDERS_AFTER,))
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    assert v.find_order_number(page, Line()) == "AU000500777"
    assert v.lookup_opens_product is False


def test_costway_recheck_with_two_orders_for_the_customer_is_not_guessed(page):
    twice = ORDERS_HEAD + order_row("AU000500777", "Emily Russo") + order_row("AU000500700", "Emily Russo") + "</table></body></html>"
    serve_costway(page, costway_pages(), (twice,))
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    with pytest.raises(base.VendorError, match="2 Costway orders are for Emily Russo"):
        v.find_order_number(page, Line())


def test_costway_recheck_signed_out_asks_to_sign_in(page):
    serve_costway(page, {**costway_pages(), "/sales/order/history": ""}, ("<html><script>location.replace("
                  "'https://au.costway.com/customer/account/login/')</script></html>",))
    v = cw.CostwayAU(Account("c", "costway_au", "au", "Profile 1"))
    with pytest.raises(base.VendorError, match="could not be read"):
        v.find_order_number(page, Line())


# ---------------------------------------------------------------------------------------------- Amazon: store's card
# One Amazon account, a different saved card per store (agent.json "store_cards").
AMZ_PAY_REVIEW = """<html><body><h1>Review your order</h1>
<div id="ship"><h2>Delivering to Dana Hill</h2>3216 OAK STREET, KELLER, TX <a href="#">Change</a></div>
<div id="pay"><h2>Payment method</h2>Paying with <span id="card"></span>
 <a href="#" onclick="location.href='/checkout/p/payselect';return false">Change</a></div>
""" + a_btn("placeOrder", "Place your order", "location.href='/gp/buy/thankyou'") + """
<script>document.getElementById('card').innerText = 'Visa ending in ' +
  (new URLSearchParams(location.search).get('card') || '1111');</script></body></html>"""
AMZ_PAY_SELECT = """<html><body><h1>Select a payment method</h1>
<div class="row"><input type="radio" name="ppw-instrumentRowSelection" checked><span>Visa ending in 1111</span></div>
<div class="row"><input type="radio" name="ppw-instrumentRowSelection"><span>Mastercard ending in 5460</span></div>
<div class="row"><input type="radio" name="ppw-instrumentRowSelection"><span>Visa ending in 6321</span></div>
""" + a_btn("payContinue", "Use this payment method",
            "location.href='/checkout/p/review?card=' + document.querySelector("
            "'input[name=ppw-instrumentRowSelection]:checked').nextElementSibling.textContent.slice(-4)") + """
</body></html>"""


def store_card_page(page, monkeypatch, card, review="/checkout/p/review"):
    serve(page, {"/checkout/p/review": AMZ_PAY_REVIEW, "/checkout/p/payselect": AMZ_PAY_SELECT})
    monkeypatch.setattr(base, "card_for_store", lambda name: card if name == "WMS" else "")
    page.goto("https://www.amazon.com" + review)
    v = amz.Amazon(Account("a", "amazon", "us", "Default"))
    v.store_name = "WMS"
    return v


def test_amazon_review_with_another_card_is_changed_to_the_stores_card(page, monkeypatch):
    v = store_card_page(page, monkeypatch, "5460")
    v.pay_with_store_card(page, AmzLine())
    assert "card=5460" in page.url and "ending in 5460" in page.inner_text("#pay")


def test_amazon_review_that_already_shows_the_stores_card_is_left_alone(page, monkeypatch):
    v = store_card_page(page, monkeypatch, "6321", review="/checkout/p/review?card=6321")
    v.pay_with_store_card(page, AmzLine())
    assert page.url.endswith("card=6321")


def test_amazon_store_card_missing_from_the_account_is_not_ordered(page, monkeypatch):
    v = store_card_page(page, monkeypatch, "9999")
    with pytest.raises(base.VendorError, match="ending in 9999 is not on the payment page"):
        v.pay_with_store_card(page, AmzLine())


def test_amazon_store_without_a_card_keeps_amazons_selected_card(page, monkeypatch):
    v = store_card_page(page, monkeypatch, "5460")
    v.store_name = "Another store"
    v.pay_with_store_card(page, AmzLine())
    assert page.url.endswith("/checkout/p/review")


def test_amazon_payment_step_ticks_the_stores_card(page, monkeypatch):
    v = store_card_page(page, monkeypatch, "6321", review="/checkout/p/payselect")
    v.address_to_review(page, AmzLine())
    assert "card=6321" in page.url
