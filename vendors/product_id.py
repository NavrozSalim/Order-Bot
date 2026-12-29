"""Is the product page that opened the product that was ordered? US only: Amazon's ASIN, eBay's item number.

The shop sometimes opens another product than the link asks for: another colour or size, the product that took the
old one's place, a similar listing. The ID the page itself shows is compared with the ID in the order's product link,
before stock and price are read and before anything is put in the cart:

* the same ID: the bot goes on;
* another ID: the link is opened one more time, and when it is still another product nothing is bought;
* no ID on the page: nothing is bought, because the bot cannot be sure.

The ID is read where the shop decides what is bought (the buy box) and, only when it is not there, from the page's
details. eBay has one item number for all colours and sizes of a listing, so a wrong choice there is not seen here.
"""
import logging
import re
from typing import NamedTuple

log = logging.getLogger("orderbot")

LOOKS, LOOK_MS = 6, 700   # the ID may be drawn a moment after the page opens


class IdCheck(NamedTuple):
    wrong: bool    # True: another product (or a link without an ID), stop here
    problem: str   # '' when the page is the ordered product


RIGHT = IdCheck(False, "")

# [where it was read, ASIN] of the product on an Amazon page, or null.
AMAZON_ID_JS = r"""() => {
  const ID = '(B[0-9A-Z]{9}|[0-9]{9}[0-9X])';
  const whole = v => ((v || '').trim().toUpperCase().match(new RegExp('^' + ID + '$')) || [])[1] || '';
  const inside = v => ((v || '').toUpperCase().match(new RegExp('\\b' + ID + '\\b')) || [])[1] || '';
  for (const sel of ["#addToCart input[name='ASIN']", '#addToCart input#ASIN', "#addToCart input[name$='[asin]']", 'input#ASIN'])
    for (const e of document.querySelectorAll(sel)) { const id = whole(e.value); if (id) return ['buy box', id]; }
  for (const e of document.querySelectorAll('th, span.a-text-bold, td.a-span3, span.a-color-secondary')) {
    if (!/^(ASIN|ISBN-10)$/i.test((e.textContent || '').replace(/[^a-z0-9-]/gi, ''))) continue;
    const id = inside(e.nextElementSibling && e.nextElementSibling.textContent) || inside(e.parentElement && e.parentElement.textContent);
    if (id) return ['product details', id];
  }
  for (const [sel, key] of [['#averageCustomerReviews[data-asin]', 'data-asin'], ['#cerberus-data-metrics[data-asin]', 'data-asin'],
      ['#title_feature_div[data-csa-c-asin]', 'data-csa-c-asin'], ['#centerCol [data-csa-c-asin]', 'data-csa-c-asin']])
    for (const e of document.querySelectorAll(sel)) { const id = whole(e.getAttribute(key)); if (id) return ['page data', id]; }
  for (const s of document.scripts) {
    const m = /["']?currentAsin["']?\s*:\s*["']([A-Z0-9]{10})["']/.exec(s.textContent || '');
    if (m && whole(m[1])) return ['page data', whole(m[1])];
  }
  return null;
}"""

# [where it was read, item number] of the listing on an eBay item page, or null.
EBAY_ID_JS = r"""() => {
  for (const a of document.querySelectorAll("a#binBtn_btn, a#binBtn_btn_1, [data-testid='x-bin-action'] a[href]")) {
    const m = /[?&;](?:item|itemid|iid)(?:=|%3D)(?:iid(?::|%3A))?([0-9]{9,15})(?![0-9])/i.exec(a.getAttribute('href') || '');
    if (m) return ['Buy It Now', m[1]];
  }
  const printed = t => (/eBay item number\s*:?\s*([0-9]{9,15})(?![0-9])/i.exec((t || '').replace(/\s+/g, ' ')) || [])[1] || '';
  for (const e of document.querySelectorAll("[class*='--itemId'], [data-testid*='item-id' i], #descItemNumber")) {
    const text = (e.textContent || '').replace(/\s+/g, ' ').trim();
    const id = printed(text) || (/^([0-9]{9,15})$/.exec(text) || [])[1];
    if (id) return ['item details', id];
  }
  const id = printed(document.body && document.body.innerText);
  if (id) return ['item details', id];
  for (const [sel, key] of [["meta[property='og:url']", 'content'], ["link[rel='canonical']", 'href']]) {
    const e = document.querySelector(sel);
    const m = /\/itm\/(?:[^\/?#]+\/)?([0-9]{9,15})(?![0-9])/.exec((e && e.getAttribute(key)) || '');
    if (m) return ['page data', m[1]];
  }
  return null;
}"""


def read_id(page, script):
    """(where, ID) the page shows; ('', '') when it shows none after a few looks."""
    for look in range(LOOKS):
        try:
            found = page.evaluate(script)
        except Exception:   # the page is still loading or moving on
            found = None
        if found and found[1]:
            return found[0], found[1]
        if look + 1 < LOOKS:
            page.wait_for_timeout(LOOK_MS)
    return "", ""


def check(vendor, page, url, vendor_sku=""):
    """Compare the open product page with the order's product link (``url``). See IdCheck."""
    shop, name = vendor.SHOP, vendor.ID_NAME
    want = vendor.link_id(url) or vendor.own_id(vendor_sku)
    if not want:
        return IdCheck(True, f"the product link has no {name}, so the bot cannot check that {shop} opens the right product")
    for turn in (1, 2):
        where, found = read_id(page, vendor.ID_JS)
        if not found:   # the page says nothing: the address of a product it sent the bot to still counts
            landed = vendor.link_id(page.url)
            if landed and landed != want:
                where, found = "address bar", landed
        if not found:
            log.info("      no %s found on the page; wanted %s; page %s", name, want, (page.url or "").split("?")[0][:120])
            return IdCheck(False, f"no {name} found on the page {shop} opened, so the bot cannot be sure it is {want}")
        if found == want:
            log.info("      %s %s is the ordered one (%s)", name, found, where)
            return RIGHT
        log.info("      %s opened %s %s (%s), the order needs %s", shop, name, found, where, want)
        if turn == 1:
            log.info("      opening the ordered product one more time")
            vendor.open_product_again(page, url, want)
    return IdCheck(True, f"{shop} opened {name} {found}, this order needs {want}")
