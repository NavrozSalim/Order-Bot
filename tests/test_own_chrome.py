"""The laptop's normal Chrome, with stand-in windows. No Chrome opens; the Windows part is tried on a window
placed outside the screen."""
import json
import re
import sys

import pytest

from core.own_chrome import CLOSED, Desktop, Node, OwnChrome, View
from core.portal import PortalError

URL = "https://reverb.com/my/selling/orders"


class Windows:
    """Stand-in desktop: {window: address}."""

    def __init__(self, shown=None, locked=False):
        self.shown, self.is_locked, self.closed = dict(shown or {}), locked, []
        self.asks = None    # a window that asks "Leave site?" and stays

    def locked(self):
        return self.is_locked

    def windows(self):
        return list(self.shown)

    def alive(self, hwnd):
        return hwnd in self.shown

    def view(self, hwnd):
        return View(url=self.shown[hwnd])

    def close(self, hwnd, only_ours):
        self.closed.append((hwnd, only_ours))
        self.shown.pop(hwnd)

    def shut(self, windows, sleep):
        self.closed += [(hwnd, "whole") for hwnd in windows if hwnd in self.shown]
        for hwnd in windows:
            if hwnd != self.asks:
                self.shown.pop(hwnd, None)
        return [hwnd for hwnd in windows if hwnd in self.shown]


@pytest.fixture
def user_data(tmp_path):
    (tmp_path / "User Data" / "Profile 4").mkdir(parents=True)
    return tmp_path / "User Data"


def chrome(user_data, desktop, address="reverb.com/my/selling/orders", extra=None):
    started = []

    def popen(cmd, **k):
        started.append(cmd)
        desktop.shown.update(extra or {})
        if address is not None:
            desktop.shown[100 + len(started)] = address
    c = OwnChrome("Profile 4", exe="chrome.exe", desktop=desktop, popen=popen, sleep=lambda s: None, folder=user_data)
    c.started = started
    return c


def test_opens_a_new_window_in_the_chosen_profile(user_data):
    desktop = Windows({1: "https://reverb.com/my/selling/orders", 2: "https://mail.example"})
    c = chrome(user_data, desktop)
    c.open(URL)
    assert c.started == [["chrome.exe", "--profile-directory=Profile 4", "--force-renderer-accessibility",
                          "--new-window", URL]]
    assert c.hwnd == 101  # never the person's own window, also when it shows the same page
    c.open(URL)
    assert c.hwnd == 102 and desktop.closed == [(101, True)]
    c.close()
    assert set(desktop.shown) == {1, 2}


def test_a_chrome_the_bot_started_is_closed_whole(user_data, capsys):
    """Also the old windows that Chrome brings back, one of them late. The bot's own goes first."""
    desktop = Windows()
    c = chrome(user_data, desktop, extra={7: "https://docs.example/notreverb.com"})
    c.sleep = lambda s: desktop.shown.update({8: "https://mail.example"}) if c.hwnd == 101 and 8 not in desktop.shown else None
    c.open(URL)
    assert c.hwnd == 101
    c.close()
    assert desktop.closed == [(101, "whole"), (7, "whole"), (8, "whole")] and not desktop.shown
    assert "[chrome] closed" in capsys.readouterr().out


def test_a_window_a_person_opens_meanwhile_stays(user_data):
    desktop = Windows()
    c = chrome(user_data, desktop)
    c.open(URL)
    desktop.shown[50] = "https://mail.example"
    c.open(URL)         # the page is opened again: the window before it goes, this Chrome is still the bot's
    c.close()
    assert list(desktop.shown) == [50] and desktop.closed == [(101, False), (102, "whole")]


def test_the_next_fetch_looks_again_whose_chrome_it_is(user_data):
    desktop = Windows()
    c = chrome(user_data, desktop)
    c.open(URL)
    c.close()
    desktop.shown[1] = "https://mail.example"   # now a person has Chrome open
    c.open(URL)
    c.close()
    assert list(desktop.shown) == [1] and desktop.closed == [(101, "whole"), (102, True)]


def test_a_window_that_asks_something_is_told(user_data, capsys):
    desktop = Windows()
    c = chrome(user_data, desktop)
    c.open(URL)
    desktop.asks = 101
    c.close()
    assert "did not close" in capsys.readouterr().out


def test_locked_screen_no_window_and_unreadable_page(user_data):
    c = chrome(user_data, Windows(locked=True))
    with pytest.raises(PortalError, match="screen is locked"):
        c.open(URL)
    assert c.started == []
    with pytest.raises(PortalError, match="did not open a window"):
        chrome(user_data, Windows(), address=None).open(URL)
    desktop = Windows()
    c = chrome(user_data, desktop, address="")
    with pytest.raises(PortalError, match="cannot read its page"):
        c.open(URL)
    c.close()
    assert not desktop.shown    # the bot started it: it does not stay behind, and the next try starts a new one


def test_window_closed_by_the_person(user_data):
    desktop = Windows()
    c = chrome(user_data, desktop)
    c.open(URL)
    desktop.shown.clear()
    for act in (c.look, lambda: c.wait_for_timeout(1)):
        with pytest.raises(PortalError, match=re.escape(CLOSED)):
            act()
    c.close()
    assert desktop.closed == []


def test_a_profile_that_is_not_there_never_becomes_a_new_one(user_data):
    with pytest.raises(PortalError, match="'Fetch' is not on this laptop"):
        OwnChrome("Fetch", exe="chrome.exe", desktop=Windows(), folder=user_data)


def test_only_the_new_wanted_file_leaves_downloads(user_data, tmp_path):
    downloads, dest = tmp_path / "Downloads", tmp_path / "work"
    downloads.mkdir()
    dest.mkdir()
    (user_data / "Profile 4" / "Preferences").write_text(json.dumps({"download": {
        "default_directory": str(downloads), "prompt_for_download": True}}))
    c = chrome(user_data, Windows())
    assert c.asks_where_to_save() is True
    (downloads / "orders.csv").write_text("old orders")
    before = c.files()
    arrives = iter([("bank.csv", "private"), ("orders (1).csv.crdownload", "half"), ("orders (1).csv", "new orders")])

    def sleep(seconds):
        for name, text in arrives:
            (downloads / name).write_text(text)
            break
    c.sleep = sleep
    path = c.take_download(before, lambda p: "orders" in p.read_text(), dest, 5)
    assert path == dest / "orders (1).csv" and path.read_text() == "new orders"
    assert sorted(p.name for p in downloads.iterdir()) == ["bank.csv", "orders (1).csv.crdownload", "orders.csv"]
    assert c.take_download(c.files(), lambda p: True, dest, 2) is None


def desktop_with(documents, bar="reverb.com/my/selling/orders", contents=None):
    """A Desktop whose window holds these documents ({address: number of things in it}) and this address bar."""
    d, woken = Desktop.__new__(Desktop), []
    docs = [Node("document", "page", address, element=address) for address in documents]

    class Uia:
        def ElementFromHandle(self, hwnd):
            return "window"

    def everything(element, kind_id=None, scope=4, inside=False):
        assert inside == (kind_id is None)  # the words inside buttons, on the page only
        if kind_id == 50030:
            return docs
        if kind_id == 50004:
            return [Node("edit", "Your email", "me@shop.example"), Node("edit", "Search", "x.y"),
                    Node("edit", "Address and search bar", bar)]
        return [Node("button", f"{element} {i}") for i in range(documents[element])]
    d.uia, d._all, d.com_error = Uia(), everything, OSError
    d.alive, d.title, d.wake = lambda h: True, lambda h: "Reverb", lambda h: woken.append(h) or 1
    d.woken = woken
    return d


def test_the_page_in_the_address_bar_is_read_not_chromes_own_pages():
    page = "https://www.reverb.com/my/selling/orders"
    d = desktop_with({"chrome://webui-toolbar.top-chrome/": 30, "https://gemini.google.com/glic": 40, page: 50})
    view = d.view(1)
    assert view.url == page and len(view.nodes) == 50 and view.nodes[0].name.startswith(page) and d.woken == []
    # A Chrome that gives no page its address: Chrome's own pages are still left out.
    view = desktop_with({"chrome://webui-toolbar.top-chrome/": 30, "": 20}).view(1)
    assert view.url == "reverb.com/my/selling/orders" and len(view.nodes) == 20


def test_a_page_of_which_chrome_gives_only_the_shell_is_asked_for_more():
    d = desktop_with({"https://reverb.com/my/selling/orders": 1})
    view = d.view(7)
    assert d.woken == [7] and view.note == "1 things read on the page, 1 documents in the window, asked 1 page windows for more"

    def fails(*a, **k):
        raise OSError("busy")
    d._all = fails
    view = d.view(7)
    assert view.nodes == () and "could not be read (busy)" in view.note and d.woken == [7, 7]


def test_a_word_is_pressed_through_the_button_around_it():
    class Element:
        def __init__(self, parent=None, *patterns):
            self.parent, self.patterns = parent, patterns

        def GetCurrentPattern(self, number):
            return number in self.patterns
    d = Desktop.__new__(Desktop)
    d.com_error = OSError
    d.uia = type("Uia", (), {"RawViewWalker": type("Walker", (), {
        "GetParentElement": staticmethod(lambda e: e.parent)})})
    menu = Element(Element(), 10005)
    word = Element(Element(menu))
    assert d._around(word) is menu
    alone = Element(Element())
    assert d._around(alone) is alone


def test_find_goes_by_kind_first():
    view = View(nodes=(Node("text", "Export"), Node("button", "Exported"), Node("button", " Export ")))
    assert view.find(re.compile(r"^\s*Export\s*$"), "button", "text") is view.nodes[2]
    assert view.find(re.compile("Import"), "button") is None


@pytest.fixture
def small_window(request):
    """A window outside the screen, not in the taskbar and never in front: a button and two radio buttons."""
    if sys.platform != "win32":
        pytest.skip("Windows only")
    pytest.importorskip("comtypes")
    import ctypes
    import threading
    from ctypes import wintypes as w

    user = ctypes.WinDLL("user32")
    user.CreateWindowExW.restype = w.HWND
    user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + \
                                    [w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
    user.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
    user.DefWindowProcW.restype = w.LPARAM
    user.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    made, ready = {"asked": []}, threading.Event()
    kind = ctypes.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WindowClass(ctypes.Structure):
        _fields_ = [("style", w.UINT), ("proc", kind), ("a", ctypes.c_int), ("b", ctypes.c_int), ("instance", w.HANDLE),
                    ("icon", w.HANDLE), ("cursor", w.HANDLE), ("brush", w.HANDLE), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]

    @kind
    def proc(hwnd, msg, wp, lp):
        if msg == 0x003D:
            made["asked"].append(ctypes.c_long(lp & 0xFFFFFFFF).value)
        return user.DefWindowProcW(hwnd, msg, wp, lp)

    def serve():  # a window is answered by the thread that made it
        shown, child = 0x10000000, 0x40000000
        top = user.CreateWindowExW(0x08000080, "#32770", "Stand-in", 0x80000000 | shown, -30000, -30000, 300, 200,
                                   None, None, None, None)
        for name, style in (("Export", 0), ("Orders", 9), ("Payments", 9)):
            made[name] = user.CreateWindowExW(0, "Button", name, child | shown | style, 5, 5, 90, 25, top, None, None, None)
        if getattr(request, "param", "") == "form":     # a text box and a closed list, as in a form
            made["Number"] = user.CreateWindowExW(0, "Edit", "old", child | shown, 5, 70, 90, 25, top, None, None, None)
            made["Carrier"] = user.CreateWindowExW(0, "ComboBox", None, child | shown | 3, 100, 70, 90, 200, top, None, None, None)
            user.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPCWSTR]
            for name in ("USPS", "UPS", "FedEx"):
                user.SendMessageW(made["Carrier"], 0x0143, 0, name)     # CB_ADDSTRING
            user.SendMessageW(made["Carrier"], 0x014E, 0, None)         # CB_SETCURSEL: the first one
        # A page window as Chrome has it: it notes what it is asked (WM_GETOBJECT, with the object's number).
        cls = WindowClass(proc=proc, name="Chrome_RenderWidgetHostHWND")
        user.RegisterClassW(ctypes.byref(cls))
        made["page"] = user.CreateWindowExW(0, cls.name, "Reverb page", child | shown, 5, 40, 90, 25, top, None, None, None)
        made.update(top=top, thread=ctypes.WinDLL("kernel32").GetCurrentThreadId())
        ready.set()
        msg = w.MSG()
        while user.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user.TranslateMessage(ctypes.byref(msg))
            user.DispatchMessageW(ctypes.byref(msg))
        user.DestroyWindow(w.HWND(top))
        user.UnregisterClassW(cls.name, None)
    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    assert ready.wait(5)
    yield made
    user.PostThreadMessageW(made["thread"], 0x0012, 0, 0)  # WM_QUIT
    thread.join(5)
    assert not thread.is_alive()


def test_windows_part_reads_and_presses(small_window):
    desktop, top = Desktop(), small_window["top"]

    def read():
        return [n for n in desktop._all(desktop.uia.ElementFromHandle(top)) if n.kind in ("button", "radio")]
    nodes = read()
    assert [(n.kind, n.name, n.on) for n in nodes] == [
        ("button", "Export", False), ("radio", "Orders", False), ("radio", "Payments", False)]
    desktop.press(nodes[1], top)
    assert [n.on for n in read()] == [False, True, False]
    raw = desktop._all(desktop.uia.ElementFromHandle(top), inside=True)
    assert {n.name for n in nodes} <= {n.name for n in raw}
    assert desktop._around(nodes[0].element)
    view = desktop.view(top)
    assert (view.url, view.title, view.nodes) == ("", "Stand-in", ())  # no web page in it
    assert desktop.alive(top) and top not in desktop.windows()  # not a Chrome window: never touched
    assert desktop._program(top).startswith("python") and desktop.locked() in (True, False)


@pytest.mark.parametrize("arrives, under, clicked", [(True, "top", True), (False, "top", False), (True, "other", False)])
def test_mouse_clicks_only_on_the_bots_own_window(small_window, arrives, under, clicked):
    """A stand-in mouse: it stops at the edge for a button outside the screen, or another window lies on top."""
    desktop, top = Desktop(), small_window["top"]
    node = next(n for n in desktop._all(desktop.uia.ElementFromHandle(top)) if n.name == "Export")
    at, events = [10, 20], []

    def move(x, y):
        at[:] = (x, y) if arrives or (x, y) == (10, 20) else (0, 0)

    def where(p):
        p._obj.x, p._obj.y = at
    desktop.user.SetCursorPos, desktop.user.GetCursorPos = move, where
    desktop.user.mouse_event = lambda *a: events.append(a[0])
    desktop.user.GetAncestor = lambda hwnd, kind: top if under == "top" else 999
    desktop.front = lambda hwnd: None
    if clicked:
        desktop.press(node, top, mouse=True)
    else:
        with pytest.raises(PortalError, match="covered by another window"):
            desktop.press(node, top, mouse=True)
    assert events == ([2, 4] if clicked else []) and at == [10, 20]  # the mouse goes back where it was


def test_the_smallest_part_around_a_button(small_window):
    desktop, top = Desktop(), small_window["top"]
    export = next(n for n in desktop._all(desktop.uia.ElementFromHandle(top)) if n.name == "Export")
    part = desktop.around(export, lambda nodes: any(n.name == "Payments" for n in nodes))
    assert {"Export", "Orders", "Payments"} <= {n.name for n in part}
    asked = []
    assert desktop.around(export, lambda nodes: asked.append(len(nodes)), levels=2) == () and len(asked) <= 2


@pytest.mark.parametrize("small_window", ["form"], indirect=True)
def test_a_form_is_filled_and_read_back(small_window):
    desktop, top = Desktop(), small_window["top"]

    def read(kind):
        return next(n for n in desktop._all(desktop.uia.ElementFromHandle(top), inside=True) if n.kind == kind)
    assert (read("edit").value, read("combobox").value) == ("old", "USPS")
    desktop.fill(read("edit"), "1Z999AA10123456784", top)
    assert read("edit").value == "1Z999AA10123456784"
    desktop.press(read("combobox"), top)
    option = next(n for n in desktop._all(desktop.uia.ElementFromHandle(top), inside=True) if n.name == "UPS")
    assert option.kind == "other"
    desktop.pick(option, top)
    assert read("combobox").value == "UPS"


@pytest.mark.parametrize("small_window", ["form"], indirect=True)
@pytest.mark.parametrize("in_front", [True, False])
def test_keys_go_only_to_the_bots_own_window(small_window, in_front):
    desktop, top, keys = Desktop(), small_window["top"], []
    box = next(n for n in desktop._all(desktop.uia.ElementFromHandle(top)) if n.kind == "edit")
    desktop.front = lambda hwnd: None
    desktop.user.GetForegroundWindow = lambda: top if in_front else 999
    desktop.user.keybd_event = lambda key, scan, up, extra: keys.append((key, up))
    desktop.type_keys(box, "1a", top)
    if not in_front:
        assert keys == []
        return
    assert keys[:4] == [(0x11, 0), (0x41, 0), (0x41, 2), (0x11, 2)]    # Ctrl+A: what is in the box is typed over
    assert [k for k, up in keys[4:] if not up and k != 0x10] == [0x31, 0x41]
    assert sorted(k for k, up in keys if up) == sorted(k for k, up in keys if not up)   # no key stays down


def test_window_is_closed_by_its_own_x(small_window):
    desktop, sent = Desktop(), []
    desktop.user.PostMessageW = lambda *a: sent.append(a)
    desktop.close(small_window["top"], only_ours=False)
    assert sent == []  # its tabs cannot be read: left open rather than closing someone's tabs
    desktop.close(small_window["top"], only_ours=True)
    assert sent == [(small_window["top"], 0x0010, 0, 0)]


def test_windows_are_shut_and_waited_for(small_window):
    desktop, sent, slept = Desktop(), [], []
    top = small_window["top"]
    desktop.user.PostMessageW = lambda *a: sent.append(a)
    assert desktop.shut([top, 0], slept.append) == [top]        # 0: a window that is gone already
    assert sent == [(top, 0x0010, 0, 0)] and len(slept) == 15   # it did not go: waited, then told
    desktop.alive = lambda hwnd: len(slept) < 17
    assert desktop.shut([top], slept.append) == [] and len(slept) == 17


def test_chrome_is_asked_the_way_a_screen_reader_asks(small_window):
    """Chrome's rule: answer its object 1, then read a name (which needs the page's object, -4). Both, or no contents."""
    desktop = Desktop()
    del small_window["asked"][:]
    names, real = [], desktop.IAccessible.accName

    class Noted(desktop.IAccessible):
        _iid_ = desktop.IAccessible._iid_

        def accName(self, child):
            names.append(real.__get__(self)(child))
            return names[-1]
    desktop.IAccessible = Noted
    assert desktop.wake(small_window["top"]) == 1
    assert names == ["Reverb page"]
    asked = small_window["asked"]
    assert 1 in asked and -4 in asked[asked.index(1):]
    assert desktop.wake(small_window["Export"]) == 0  # no page in it: nothing is asked
