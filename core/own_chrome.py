"""The laptop's normal Chrome, worked through Windows instead of a Chrome of the bot's own.

The bot opens a new window of the normal Chrome in the chosen profile, so the accounts signed in there are signed in
for the bot too. Nothing is copied. When the work is done the bot closes its window; a Chrome that it started itself
is closed whole, with the old windows that came back at the start. A window that a person had open stays. It reads the
page and presses its buttons by their names through Windows UI Automation, the interface screen readers use, so the
size of the screen and where the window is do not matter. The mouse is used only for a button that cannot be pressed
that way, and only when the bot's own window is the one under it.

Why not a copy of the profile: since Chrome 136 a separate Chrome folder cannot read the sign-ins of the normal one
(https://developer.chrome.com/blog/remote-debugging-port), so a copy opens signed out.

``Desktop`` is the Windows part. ``OwnChrome`` is one page in one window that the bot opened.
"""
import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlsplit

from .browser import Account, _chrome_exe
from .portal import PortalError

OPEN_SECONDS = 60       # Chrome starts, opens its window and the page answers
COME_BACK_SECONDS = 2   # Chrome started: the windows of the last time come back (its "Continue where you left off")
CLOSE_SECONDS = 15      # a window is gone after its X was clicked; a page that asks "Leave site?" keeps it open
CLOSED = "The Chrome window the bot opened was closed. Click Fetch again."

# UI Automation numbers (UIAutomationClient.h)
KINDS = {50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link", 50011: "menuitem",
         50013: "radio", 50019: "tab", 50020: "text", 50030: "document", 50031: "button"}
P_TYPE, P_NAME, P_VALUE, P_SELECTED, P_TOGGLE, P_OLD_VALUE, P_OLD_STATE = 30003, 30005, 30045, 30079, 30086, 30093, 30096
P_HINT = 30013
FEW = 10                # a page with fewer things than this was not read: Chrome gave only its outer shell
ELEMENT, DESCENDANTS, SUBTREE = 1, 4, 7


@dataclass(frozen=True)
class Node:
    kind: str
    name: str = ""
    value: str = ""         # a link's or a document's address, a text box's text
    on: bool = False        # a radio button or a checkbox that is ticked
    element: object = field(default=None, compare=False, repr=False)
    hint: str = ""          # the grey words in an empty text box


@dataclass(frozen=True)
class View:
    """What a page showed at one moment."""
    url: str = ""
    title: str = ""
    nodes: tuple = ()
    note: str = ""          # how it was read, for the bot's window when something is not found

    @property
    def text(self):
        return "\n".join(n.name for n in self.nodes if n.name)

    def find(self, name, *kinds):
        """The first element of these kinds with this name; an earlier kind goes before a later one."""
        return next((n for kind in kinds for n in self.nodes if n.kind == kind and name.search(n.name)), None)


class Desktop:
    """Windows and their contents."""

    def __init__(self):
        if sys.platform != "win32":
            raise PortalError("This fetch works on Windows only.")
        try:
            import comtypes.client

            self.com_error = comtypes.COMError
            comtypes.client.GetModule("UIAutomationCore.dll")
            comtypes.client.GetModule("oleacc.dll")
            from comtypes.gen import UIAutomationClient as api
            from comtypes.gen.Accessibility import IAccessible

            self.api, self.IAccessible = api, IAccessible
            self.uia = comtypes.client.CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
        except Exception as e:
            raise PortalError(f"The bot cannot work with Chrome on this laptop ({type(e).__name__}). Run the setup "
                              "file again.") from None
        from ctypes import wintypes as w

        self.user, kernel, self.oleacc = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("oleacc")
        self.kernel = kernel
        for fn, res, args in (
                (self.user.OpenInputDesktop, w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]),
                (self.user.CloseDesktop, w.BOOL, [w.HANDLE]),
                (self.user.IsWindow, w.BOOL, [w.HWND]), (self.user.IsWindowVisible, w.BOOL, [w.HWND]),
                (self.user.IsIconic, w.BOOL, [w.HWND]), (self.user.ShowWindow, w.BOOL, [w.HWND, ctypes.c_int]),
                (self.user.SetForegroundWindow, w.BOOL, [w.HWND]), (self.user.GetForegroundWindow, w.HWND, []),
                (self.user.VkKeyScanW, ctypes.c_short, [ctypes.c_wchar]),
                (self.user.GetClassNameW, ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
                (self.user.GetWindowTextW, ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]),
                (self.user.GetWindowThreadProcessId, w.DWORD, [w.HWND, ctypes.POINTER(w.DWORD)]),
                (self.user.PostMessageW, w.BOOL, [w.HWND, w.UINT, w.WPARAM, w.LPARAM]),
                (self.user.SendMessageTimeoutW, w.LPARAM, [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT,
                                                           ctypes.POINTER(ctypes.c_size_t)]),
                (self.oleacc.AccessibleObjectFromWindow, ctypes.c_long, [w.HWND, w.DWORD, ctypes.c_void_p,
                                                                         ctypes.c_void_p]),
                (self.user.GetCursorPos, w.BOOL, [ctypes.POINTER(w.POINT)]),
                (self.user.WindowFromPoint, w.HWND, [w.POINT]), (self.user.GetAncestor, w.HWND, [w.HWND, w.UINT]),
                (kernel.OpenProcess, w.HANDLE, [w.DWORD, w.BOOL, w.DWORD]), (kernel.CloseHandle, w.BOOL, [w.HANDLE]),
                (kernel.QueryFullProcessImageNameW, w.BOOL, [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)])):
            fn.restype, fn.argtypes = res, args
        self.w = w
        self.user.SetProcessDPIAware()  # the same screen positions as UI Automation, for the mouse

    # ---- windows ----------------------------------------------------------------------------------------

    def locked(self):
        """True on the lock screen: Windows gives a program no access to the desktop in use then."""
        desk = self.user.OpenInputDesktop(0, False, 0x0100)
        if desk:
            self.user.CloseDesktop(desk)
        return not desk

    def _program(self, hwnd):
        pid, size, name = self.w.DWORD(), self.w.DWORD(1024), ctypes.create_unicode_buffer(1024)
        self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        handle = self.kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            ok = self.kernel.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(size))
        finally:
            self.kernel.CloseHandle(handle)
        return Path(name.value).name.lower() if ok else ""

    def windows(self, program="chrome.exe", window_class="Chrome_WidgetWin_1"):
        """The open windows of normal Chrome. Other programs built on Chrome have the same window class."""
        found = []

        @ctypes.WINFUNCTYPE(self.w.BOOL, self.w.HWND, self.w.LPARAM)
        def each(hwnd, _):
            name = ctypes.create_unicode_buffer(256)
            if self.user.IsWindowVisible(hwnd) and self.user.GetClassNameW(hwnd, name, 256) \
                    and name.value.startswith(window_class) and self._program(hwnd) == program:
                found.append(hwnd)
            return True
        self.user.EnumWindows(each, 0)
        return found

    def alive(self, hwnd):
        return bool(self.user.IsWindow(hwnd))

    def title(self, hwnd):
        text = ctypes.create_unicode_buffer(512)
        self.user.GetWindowTextW(hwnd, text, 512)
        return text.value

    def front(self, hwnd):
        if self.user.IsIconic(hwnd):
            self.user.ShowWindow(hwnd, 9)
        self.user.SetForegroundWindow(hwnd)

    # ---- contents ---------------------------------------------------------------------------------------

    def _all(self, element, kind_id=None, scope=DESCENDANTS, inside=False):
        """The elements below ``element`` as Nodes, read in one call (thousands one by one would take minutes).
        ``inside``: also the words inside buttons and links. Chrome leaves them out of the normal view, because the
        button's own name should say the same; a site can give the button another name than the word on it."""
        cache = self.uia.CreateCacheRequest()
        if inside:
            cache.TreeFilter = self.uia.RawViewCondition
        for prop in (P_TYPE, P_NAME, P_VALUE, P_SELECTED, P_TOGGLE, P_OLD_VALUE, P_OLD_STATE, P_HINT):
            cache.AddProperty(prop)
        want = self.uia.CreateTrueCondition() if kind_id is None else self.uia.CreatePropertyCondition(P_TYPE, kind_id)
        found = element.FindAllBuildCache(scope, want, cache)
        out = []
        for i in range(found.Length if found else 0):
            e = found.GetElement(i)
            get = e.GetCachedPropertyValue
            out.append(Node(kind=KINDS.get(get(P_TYPE), "other"), name=str(get(P_NAME) or "").strip(),
                            value=str(get(P_VALUE) or get(P_OLD_VALUE) or "").strip(),
                            on=get(P_SELECTED) is True or get(P_TOGGLE) == 1 or bool((get(P_OLD_STATE) or 0) & 0x10),
                            element=e, hint=str(get(P_HINT) or "").strip()))
        return out

    def wake(self, hwnd):
        """Ask Chrome for the contents of its pages, as a screen reader does.

        A Chrome that is already open gives other programs only the outer shell of a page. It builds the contents when
        a program answers its "is a screen reader there?" (object 1) and also reads a name (Chromium's
        legacy_render_widget_host_win.cc and AXPlatform::OnScreenReaderHoneyPotQueried). They come a moment later.
        """
        pages = []

        @ctypes.WINFUNCTYPE(self.w.BOOL, self.w.HWND, self.w.LPARAM)
        def each(child, _):
            name = ctypes.create_unicode_buffer(256)
            if self.user.GetClassNameW(child, name, 256) and name.value == "Chrome_RenderWidgetHostHWND":
                pages.append(child)
            return True
        self.user.EnumChildWindows(self.w.HWND(hwnd), each, 0)
        for page in pages:
            self.user.SendMessageTimeoutW(page, 0x003D, 0, 1, 2, 1000, ctypes.byref(ctypes.c_size_t()))  # WM_GETOBJECT
            found = ctypes.POINTER(self.IAccessible)()
            try:
                if self.oleacc.AccessibleObjectFromWindow(page, 0xFFFFFFFC, ctypes.byref(self.IAccessible._iid_),
                                                          ctypes.byref(found)) == 0 and found:
                    found.accName(0)
            except (self.com_error, ValueError):
                pass
        return len(pages)

    def view(self, hwnd):
        """The page shown in this window. Few or no nodes while Chrome is still building it."""
        try:
            root = self.uia.ElementFromHandle(hwnd)
            documents = self._all(root, 50030)
            pages = [d for d in documents if d.value.lower().startswith(("http://", "https://"))]
            bar = "" if len(pages) == 1 else self._address_bar(root)
            if len(pages) > 1:  # a side panel or a frame has its own page: the one in the address bar counts
                site = (urlsplit(bar if "://" in bar else f"https://{bar}").hostname or "").removeprefix("www.")
                pages.sort(key=lambda d: (urlsplit(d.value).hostname or "").removeprefix("www.") != site)
            if pages:
                url, pages = pages[0].value, pages[:1]
            else:  # a Chrome that does not give the page's address; its own chrome:// pages are never the page
                url, pages = bar, [d for d in documents if not re.match(r"[a-z-]+:", d.value, re.I)]
            nodes = tuple(n for d in pages for n in self._all(d.element, scope=SUBTREE, inside=True))
            note = f"{len(nodes)} things read on the page, {len(documents)} documents in the window"
        except (self.com_error, ValueError) as e:  # the page changed while it was read
            url, nodes, note = "", (), f"the page could not be read ({' '.join(str(e).split())[:120]})"
        if len(nodes) < FEW and self.alive(hwnd):
            note += f", asked {self.wake(hwnd)} page windows for more"
        return View(url=url, title=self.title(hwnd) if self.alive(hwnd) else "", nodes=nodes, note=note)

    def _address_bar(self, root):
        boxes = [e for e in self._all(root, 50004) if re.match(r"^[^\s@]+\.[^\s@]+$", e.value)]
        boxes.sort(key=lambda e: "address" not in e.name.lower())
        return boxes[0].value if boxes else ""

    def _around(self, element):
        """The button around a word on the page; the word itself when there is none."""
        around = element
        for _ in range(5):
            try:
                # Chrome gives a button that opens a menu "expand" (10005) instead of "invoke" (10000).
                if not around or around.GetCurrentPattern(10000) or around.GetCurrentPattern(10005):
                    break
                around = self.uia.RawViewWalker.GetParentElement(around)
            except (self.com_error, ValueError):
                return element
        else:
            return element
        return around or element

    def press(self, node, hwnd, mouse=False):
        api = self.api
        if node.kind in ("text", "other"):
            node = replace(node, element=self._around(node.element))
        if not mouse:
            tick = ((10010, api.IUIAutomationSelectionItemPattern, "Select"),
                    (10015, api.IUIAutomationTogglePattern, "Toggle"))
            push = ((10000, api.IUIAutomationInvokePattern, "Invoke"),
                    (10005, api.IUIAutomationExpandCollapsePattern, "Expand"))
            for number, interface, action in (*(tick if node.kind in ("radio", "checkbox") else push),
                                              (10018, api.IUIAutomationLegacyIAccessiblePattern, "DoDefaultAction")):
                try:
                    pattern = node.element.GetCurrentPattern(number)
                    if pattern:
                        getattr(pattern.QueryInterface(interface), action)()
                        return
                except self.com_error:
                    continue
        self._click(node.element, hwnd)

    def fill(self, node, text, hwnd):
        """Put this text in a text box, as a screen reader's user does."""
        try:
            pattern = node.element.GetCurrentPattern(10002)
            if pattern:
                pattern.QueryInterface(self.api.IUIAutomationValuePattern).SetValue(text)
        except self.com_error:
            pass    # the caller reads the box again

    def pick(self, node, hwnd):
        """Choose this entry of an open list."""
        for number, interface, action in ((10010, self.api.IUIAutomationSelectionItemPattern, "Select"),
                                          (10018, self.api.IUIAutomationLegacyIAccessiblePattern, "DoDefaultAction")):
            try:
                pattern = node.element.GetCurrentPattern(number)
                if pattern:
                    getattr(pattern.QueryInterface(interface), action)()
                    return
            except self.com_error:
                continue

    def type_keys(self, node, text, hwnd):
        """Type letters and digits on the keyboard, in a text box or on a list (which then jumps to that entry). Nothing is
        typed when another window is in front."""
        self.front(hwnd)
        try:
            node.element.SetFocus()
        except self.com_error:
            return
        time.sleep(0.5)
        in_front = lambda: self.user.GetForegroundWindow() == hwnd
        if node.kind == "edit" and in_front():      # what is in the box is typed over
            for key, up in ((0x11, 0), (0x41, 0), (0x41, 2), (0x11, 2)):    # Ctrl+A
                self.user.keybd_event(key, 0, up, 0)
        for c in text:
            code = self.user.VkKeyScanW(c)
            if code == -1 or not in_front():
                return
            keys = ([0x10] if code & 0x100 else []) + [code & 0xFF]
            for key in keys:
                self.user.keybd_event(key, 0, 0, 0)
            for key in reversed(keys):
                self.user.keybd_event(key, 0, 2, 0)
            time.sleep(0.05)

    def around(self, node, found, levels=60):
        """The smallest part of the page around this element for which ``found(nodes)`` is true, as Nodes; () when there is
        none, or when the page changed meanwhile."""
        element = node.element
        for _ in range(levels):
            try:
                element = self.uia.RawViewWalker.GetParentElement(element)
                nodes = tuple(self._all(element, scope=SUBTREE, inside=True)) if element else ()
            except (self.com_error, ValueError):
                return ()
            if not nodes or found(nodes):
                return nodes
            if nodes[0].kind == "document":     # the whole page
                return ()
        return ()

    def _click(self, element, hwnd):
        self.front(hwnd)
        try:
            scroll = element.GetCurrentPattern(10017)
            if scroll:
                scroll.QueryInterface(self.api.IUIAutomationScrollItemPattern).ScrollIntoView()
            time.sleep(0.5)
            box = element.CurrentBoundingRectangle
        except self.com_error:
            raise PortalError("A button on the page went away before the bot could press it. Click Fetch again.") from None
        if box.right <= box.left or box.bottom <= box.top:
            raise PortalError("A button on the page could not be pressed. Click Fetch again.")
        x, y, before, now = (box.left + box.right) // 2, (box.top + box.bottom) // 2, self.w.POINT(), self.w.POINT()
        self.user.GetCursorPos(ctypes.byref(before))
        self.user.SetCursorPos(x, y)
        # Outside the screen Windows puts the mouse at the edge instead, which is some other program.
        self.user.GetCursorPos(ctypes.byref(now))
        under = self.user.GetAncestor(self.user.WindowFromPoint(now), 2)
        ours = (now.x, now.y) == (x, y) and under == hwnd
        if ours:
            self.user.mouse_event(0x0002, 0, 0, 0, 0)
            self.user.mouse_event(0x0004, 0, 0, 0, 0)
            time.sleep(0.2)
        self.user.SetCursorPos(before.x, before.y)
        if not ours:
            raise PortalError("A button could not be pressed: the bot's Chrome window is covered by another window or "
                              "partly outside the screen. Click Fetch again and leave its window in front.")

    def close(self, hwnd, only_ours):
        """Close the page. A window with other tabs in it (Chrome opened them again at its start) stays open."""
        try:
            root = self.uia.ElementFromHandle(hwnd)
            tabs = self._all(root, 50019)
            for d in self._all(root, 50030):  # tabs drawn inside the web page are not Chrome's
                inside = self._all(d.element, 50019)
                tabs = [t for t in tabs if not any(self.uia.CompareElements(t.element, i.element) for i in inside)]
            if len(tabs) > 1:
                shown = next((t for t in tabs if t.on), None)
                button = self._all(shown.element, 50000) if shown else []
                if button:
                    self.press(button[-1], hwnd)
                return
            if not tabs and not only_ours:
                return
        except (self.com_error, ValueError):
            if not only_ours:
                return
        self.user.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE, as the X of the window

    def shut(self, windows, sleep=time.sleep):
        """Close these windows with everything in them, as their X does, so Chrome saves its sign-ins as always. Returns the
        ones that stay open."""
        left = [w for w in windows if self.alive(w)]
        for hwnd in left:
            self.user.PostMessageW(hwnd, 0x0010, 0, 0)
        for _ in range(CLOSE_SECONDS):
            left = [w for w in left if self.alive(w)]
            if not left:
                break
            sleep(1)
        return left


def chrome_folder():
    return Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"


def _windows_downloads():
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            return Path(os.path.expandvars(winreg.QueryValueEx(key, "{374DE290-123F-4565-9164-39C4925E467B}")[0]))
    except Exception:
        return Path.home() / "Downloads"


class OwnChrome:
    """One page in a window of the laptop's normal Chrome."""

    def __init__(self, profile, chrome_path="", exe=None, desktop=None, popen=subprocess.Popen, sleep=time.sleep,
                 folder=None):
        self.profile, self.sleep, self.popen = profile, sleep, popen
        self.folder = Path(folder) if folder else chrome_folder()
        if not (self.folder / profile).is_dir():  # Chrome would make a new, empty profile with this name
            raise PortalError(f"The Chrome profile '{profile}' is not on this laptop. Run the setup file again and pick "
                              "the profile that is signed in to the shop.")
        self.exe = exe or _chrome_exe(Account(name="Chrome", vendor="portal", region="", chrome_profile=profile,
                                              chrome_path=chrome_path))
        self.desktop = desktop or Desktop()
        self.hwnd, self.only_ours = None, True
        self.bot_started, self.came = None, []      # whether the bot started this Chrome, and the windows that came with it
        versions = [p.name for p in Path(self.exe).parent.glob("*.*.*.*") if re.match(r"\d+(\.\d+){3}$", p.name)]
        self.version = max(versions, key=lambda v: [int(n) for n in v.split(".")], default="?")

    def open(self, url):
        """Show this address in a new window; the window opened before it is closed."""
        if self.desktop.locked():
            raise PortalError("The laptop's screen is locked. Unlock it, then click Fetch again.")
        earlier, before = self.hwnd, set(self.desktop.windows())
        if self.bot_started is None:
            self.bot_started = not before
            print(f"[chrome] version {self.version}, profile {self.profile}, "
                  f"{'was already open' if before else 'started by the bot'}", flush=True)
        # The accessibility switch only counts when this starts Chrome; a Chrome that is open is asked (Desktop.wake).
        self.popen([self.exe, f"--profile-directory={self.profile}", "--force-renderer-accessibility", "--new-window",
                    url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
        site, seen = urlsplit(url).hostname, False
        for _ in range(OPEN_SECONDS):
            self.sleep(1)
            for hwnd in self.desktop.windows():
                if hwnd in before:
                    continue
                seen = True
                self._came(hwnd)
                shown = self.desktop.view(hwnd).url
                host = urlsplit(shown if "://" in shown else f"https://{shown}").hostname or ""
                if host == site or host.endswith("." + site):
                    if earlier is not None:
                        self.desktop.close(earlier, self.only_ours)
                    self.hwnd, self.only_ours = hwnd, bool(before)
                    if self.bot_started and earlier is None:
                        self.sleep(COME_BACK_SECONDS)
                        for late in self.desktop.windows():
                            self._came(late)
                    return
        if seen:
            raise PortalError("Chrome opened, but the bot cannot read its page. Close all Chrome windows on the laptop "
                              "once, then click Fetch again.")
        raise PortalError("Chrome did not open a window on the laptop. Open Chrome there once, then click Fetch again.")

    def _came(self, hwnd):
        if self.bot_started and hwnd not in self.came:
            self.came.append(hwnd)

    def look(self):
        if self.hwnd is None or not self.desktop.alive(self.hwnd):
            raise PortalError(CLOSED)
        return self.desktop.view(self.hwnd)

    def press(self, node, mouse=False):
        self.desktop.press(node, self.hwnd, mouse)

    def around(self, node, found):
        return self.desktop.around(node, found)

    def fill(self, node, text):
        self.desktop.fill(node, text, self.hwnd)

    def pick(self, node):
        self.desktop.pick(node, self.hwnd)

    def type_keys(self, node, text):
        self.desktop.type_keys(node, text, self.hwnd)

    def bring_to_front(self):
        self.desktop.front(self.hwnd)

    def wait_for_timeout(self, ms):
        self.sleep(ms / 1000)
        if not self.desktop.alive(self.hwnd):
            raise PortalError(CLOSED)

    def close(self):
        """The work is done. A Chrome that the bot started is closed whole; else only the bot's own page."""
        if self.bot_started and self.came:
            # The bot's window first: Chrome brings back the window that was closed last, which is then a person's.
            left = self.desktop.shut(sorted(self.came, key=lambda w: w != self.hwnd), self.sleep)
            print("[chrome] a Chrome window did not close, it may be asking something. Close it on the laptop."
                  if left else "[chrome] closed", flush=True)
        elif self.hwnd is not None and self.desktop.alive(self.hwnd):
            self.desktop.close(self.hwnd, self.only_ours)
            print("[chrome] the bot's page is closed. Chrome was open before this work, so its other windows stay.", flush=True)
        self.hwnd, self.bot_started, self.came = None, None, []

    # ---- downloads --------------------------------------------------------------------------------------

    def _download_settings(self):
        try:
            data = json.loads((self.folder / self.profile / "Preferences").read_text(encoding="utf-8"))
            return data.get("download") or {}
        except Exception:
            return {}

    def asks_where_to_save(self):
        return bool(self._download_settings().get("prompt_for_download"))

    def downloads(self):
        return Path(self._download_settings().get("default_directory") or _windows_downloads())

    def files(self, endings=(".csv", ".xlsx")):
        """{path: (time, size)} of the finished downloads. Chrome gives a file its name when it is complete."""
        out = {}
        try:
            for p in self.downloads().iterdir():
                if p.suffix.lower() in endings and p.is_file():
                    s = p.stat()
                    out[p] = (s.st_mtime_ns, s.st_size)
        except OSError:
            pass
        return out

    def take_download(self, before, wanted, dest_dir, seconds):
        """Wait for a new file that ``wanted(path)`` accepts and move it to ``dest_dir``. None when none came."""
        for _ in range(seconds):
            self.sleep(1)
            for path, state in self.files().items():
                if before.get(path) == state or not state[1]:
                    continue
                try:
                    if wanted(path):
                        target = Path(dest_dir) / path.name
                        shutil.move(str(path), str(target))
                        return target
                except OSError:  # still being written or scanned
                    continue
        return None
