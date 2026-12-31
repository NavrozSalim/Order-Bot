"""Upload tracking to Reverb: the order's own page -> Add Tracking Info -> Shipping Provider, Tracking Number -> Add Tracking
(https://help.reverb.com/hc/en-us/articles/41988420768667-How-to-enter-tracking-information-on-an-order).
The form can be on a page with an address of its own. "Send tracking information to buyer" stays as Reverb sets it: ticked.
The steps and the rules are in ``upload_tracking.py``.
"""
import re

from . import reverb_portal
from .upload_tracking import PUSH, NotUploaded, Shop, shows

ADD_INFO = re.compile(r"^\s*Add Tracking Info\s*$", re.I)
AN_ORDER = re.compile(r"/orders?/(\d{4,})(?![^/?#])", re.I)


def is_order_page(view, order):
    return reverb_portal._address(view).path.rstrip("/").rsplit("/", 1)[-1] == order


def opener(view):
    return [n for n in view.nodes if n.kind in PUSH and ADD_INFO.search(n.name)]


class Reverb(Shop):
    name = "Reverb"
    portal = reverb_portal
    sign_in_tip = " (the desktop icon 'Reverb sign-in' opens the right page)"
    save = re.compile(r"^\s*Add Tracking\s*$", re.I)

    def chrome(self, root):
        return reverb_portal.reverb_chrome(root)

    def is_this_order(self, page, view, order):
        """The form was opened by the only Add Tracking Info button of this order's page. The address can say another order."""
        named = AN_ORDER.findall(reverb_portal._address(view).path)
        return not named or order in named

    def open_order(self, page, order, number):
        view, last = self.arrive(page, f"{reverb_portal.ORDERS_URL}/{order}",
                                 lambda v: is_order_page(v, order) and (opener(v) or shows(v, number)))
        if view is not None:
            return view
        self.what_is_there(last)
        if not is_order_page(last, order):
            raise NotUploaded(f"Reverb did not open the page of order {order}. The shop that is signed in on the laptop may be "
                              "another one.")
        raise NotUploaded("Reverb has no Add Tracking Info button on this order. It may be shipped already, cancelled, or have "
                          "another tracking number.")

    def saved_order(self, page, order, number):
        view, last = self.arrive(page, f"{reverb_portal.ORDERS_URL}/{order}",
                                 lambda v: is_order_page(v, order) and shows(v, number), times=1)
        return view or last

    def open_form(self, page, view, order):
        buttons = opener(view)
        if len(buttons) != 1:       # more than one order on the page: never guess which one it is
            self.what_is_there(view)
            raise NotUploaded(f"The page shows {len(buttons)} Add Tracking Info buttons, so the bot does not know which one is "
                              "this order's.")
        for mouse in (False, True):
            page.press(buttons[0], mouse)
            shown = self.wait_form(page)
            if shown is not None:
                return shown
            buttons = opener(self.look(page))
            if len(buttons) != 1:       # another page opened
                break
        self.what_is_there(self.look(page))
        raise NotUploaded("Reverb's tracking form did not open, or is not the one the bot knows.")
