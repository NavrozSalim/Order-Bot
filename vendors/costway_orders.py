"""Costway AU "My Orders": find the order number of an order the bot placed (or is asked to look up).

The thank-you page is where the number is normally read. When Costway shows "Something went wrong" after Place
Order although the order was made, the number is looked up in the account's My Orders list instead:

* before paying, the numbers already in the list are remembered;
* after paying, the one order that is not in that list is the new one;
* Recheck order ID (nothing remembered): the order whose row names the customer (and the product).

Anything unclear (no snapshot, several new orders, several orders for the customer) gives no number, so the line
stays UNREAD for the person to type, never a wrong number.
"""
import re

ORDER_LIST_URLS = ["https://au.costway.com/sales/order/history", "https://au.costway.com/customer/account/"]
# Costway order numbers look like AU000469713 (see au.costway.com/shipments?orderNumber=AU000469713).
ORDER_NUMBER_PATTERN = r"\b[A-Z]{2}\d{7,12}\b"
SIGN_IN_URL_RE = re.compile(r"/customer/account/(login|create)", re.I)
WENT_WRONG_RE = re.compile(r"something went wrong|an error occurred while|unexpected error occurred", re.I)

# Every order number on the page with the text of its own row / card: the largest box around the number that
# holds no other order number (so it works for a table as well as for cards).
ORDER_ROWS_JS = r"""(src) => {
  const re = new RegExp(src, 'g');
  const out = new Map();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const found = (node.nodeValue || '').match(re);
    if (!found) continue;
    for (const num of found) {
      if (out.has(num)) continue;
      let el = node.parentElement, best = el;
      for (let k = 0; k < 8 && el; k++) {
        const t = (el.innerText || '').trim();
        const nums = new Set(t.match(re) || []);
        if (nums.size > 1 || t.length > 1500) break;
        best = el;
        el = el.parentElement;
      }
      out.set(num, ((best && best.innerText) || '').replace(/\s+/g, ' ').trim());
    }
  }
  return [...out.entries()].map(([number, text]) => ({number, text}));
}"""


def words(text):
    return [w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 1]


def row_has_name(text, name):
    """Every word of the customer's name is in the row (any order; middle names and case do not matter)."""
    need = set(words(name))
    return bool(need) and need <= set(words(text))


def row_has_product(text, title):
    """The first few significant words of the product title are in the row."""
    need = [w for w in words(title) if len(w) > 2][:3]
    have = set(words(text))
    return bool(need) and all(w in have for w in need)


def pick_new_order(rows, known, ship_name):
    """(order number or None, note): the order that was not in the list before the order was placed."""
    if not known:
        return None, "the My Orders list was not read before paying, so the new order cannot be told apart"
    fresh = [r for r in rows or [] if r["number"] not in known]
    if len(fresh) == 1:
        return fresh[0]["number"], ""
    if not fresh:
        return None, "no new order in My Orders yet"
    named = [r for r in fresh if row_has_name(r["text"], ship_name)]
    if len(named) == 1:
        return named[0]["number"], ""
    return None, f"{len(fresh)} new orders appeared in My Orders; cannot tell which is this one"


def pick_order_for_customer(rows, ship_name, title=""):
    """(order number or None, note) for Recheck order ID: the one order of this customer (and product)."""
    named = [r for r in rows or [] if row_has_name(r["text"], ship_name)]
    if len(named) > 1 and title:
        with_product = [r for r in named if row_has_product(r["text"], title)]
        if with_product:
            named = with_product
    if len(named) == 1:
        return named[0]["number"], ""
    if not named:
        return None, f"no order for {ship_name or 'this customer'} in Costway My Orders"
    return None, (f"{len(named)} Costway orders are for {ship_name}: " + ", ".join(r["number"] for r in named[:5])
                  + "; type the right number by hand")
