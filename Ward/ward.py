#!/usr/bin/env python3
"""
Ward — no new windows
=====================

While Ward is armed, the windows that are open stay open, and any NEW window that appears is closed the
instant it shows up and written to ward.log. Disarm, open what you need, arm again: whatever is open at the
moment you arm becomes the allowed set.

Run:      double-click Ward.bat   (or: pythonw ward.py)
Needs:    Python 3.9+ (Tkinter is built in). No other dependencies.

Hotkeys (work from anywhere):
    Ctrl+Alt+W          arm / disarm
    Ctrl+Alt+Shift+W    show / hide this panel

Never blocked: Ward itself, Storm, Dusk, Mono, Task Manager, and the Windows shell (Start, Alt+Tab, menus, tooltips,
notifications). Edit "allow" in ward.json to add more programs.
Launching Ward again while it runs just brings the panel back.

Truly (Ian's assistant) can use Ward too, and her own windows are never blocked: see truly_link.py and the README.
Started with --truly-background, Ward shows no panel and starts disarmed, then does what Truly asks.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

APP = "Ward"
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "ward.json"
LOG_PATH = APP_DIR / "ward.log"
ICON_PATH = APP_DIR / "ward.png"
if not ICON_PATH.exists() and hasattr(sys, "_MEIPASS"):   # the exe carries its own copy of the icon
    ICON_PATH = Path(sys._MEIPASS) / "ward.png"
PORT = 47642            # localhost-only single-instance port (Dusk uses 47641)
TRULY_PORT = 47652      # Truly's requests (127.0.0.1 only); Storm 47650, Dusk 47651, Mono 47653

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # truly_link.py sits at the repo root
import truly_link as tl  # noqa: E402
BACKGROUND = tl.background_mode()

GRACE_S = 0.8           # how long a window gets to obey WM_CLOSE before Ward gets firmer
TICK_MS = 250           # escalation check
SWEEP_EVERY = 4         # full window sweep every N ticks (1 s) catches anything the event hook missed
LOG_MAX_BYTES = 1_000_000
RECENT = 9              # lines of history shown on the panel

DEFAULTS = {
    "armed": True,              # arm as soon as Ward starts
    "panel": True,
    "pos": None,
    # Programs whose windows are always allowed (lower-case exe names).
    "allow": ["taskmgr.exe", "lockapp.exe", "logonui.exe", "consent.exe", "credentialuibroker.exe"],
    # Any process that owns a window with one of these exact titles is trusted (Storm, Dusk, …).
    "trust_titles": ["Storm Hive", "Storm Desktop", "Dusk", "Ward", "Mono", "Truly"],
    # Dialogs (Save As, Open, prompts) of windows that were already open are allowed.
    "allow_dialogs": True,
    # A window that ignores the close request:  "auto" = end its program if that program has no other
    # windows (a freshly launched app), otherwise hide just that window;  "hide";  "none" = leave it.
    "stubborn": "auto",
}

# palette — Dusk's quiet dark, with a cold accent
BG, LINE, FG, MUTE, ACCENT = "#111214", "#26282d", "#e8e6e1", "#8b8f98", "#7fb0d9"
WARN = "#e0a96d"

if sys.platform != "win32":
    sys.exit("Ward is a Windows program.")

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except (AttributeError, OSError):
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
dwmapi = ctypes.windll.dwmapi

# ───────────────────────────── Win32 plumbing ─────────────────────────────

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CHILD, WS_CAPTION = 0x40000000, 0x00C00000
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x00000080, 0x00040000, 0x08000000
GA_ROOT, GW_OWNER = 2, 4
WM_CLOSE, WM_HOTKEY, WM_QUIT, WM_TIMER = 0x0010, 0x0312, 0x0012, 0x0113
SW_HIDE = 0
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
VK_W = 0x57
EVENT_OBJECT_SHOW, EVENT_OBJECT_UNCLOAKED = 0x8002, 0x8018
WINEVENT_OUTOFCONTEXT, WINEVENT_SKIPOWNPROCESS = 0x0, 0x2
DWMWA_CLOAKED = 14
PROCESS_TERMINATE, PROCESS_QUERY_LIMITED_INFORMATION = 0x0001, 0x1000
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                  wintypes.LONG, wintypes.DWORD, wintypes.DWORD)

H = wintypes.HWND
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindow.argtypes = [H]
user32.IsWindowVisible.argtypes = [H]
user32.GetAncestor.argtypes = [H, wintypes.UINT]
user32.GetAncestor.restype = H
user32.GetWindow.argtypes = [H, wintypes.UINT]
user32.GetWindow.restype = H
user32.GetParent.argtypes = [H]
user32.GetParent.restype = H
user32.GetWindowLongW.argtypes = [H, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindowThreadProcessId.argtypes = [H, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [H, ctypes.POINTER(wintypes.RECT)]
user32.PostMessageW.argtypes = [H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.ShowWindowAsync.argtypes = [H, ctypes.c_int]
user32.SetWindowPos.argtypes = [H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.SetTimer.argtypes = [H, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
user32.SetTimer.restype = ctypes.c_size_t
user32.RegisterHotKey.argtypes = [H, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [H, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), H, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
dwmapi.DwmGetWindowAttribute.argtypes = [H, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

# The Windows shell and input plumbing. Never touched.
SYSTEM_CLASSES = {
    "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "#32768", "#32769", "#32771",
    "tooltips_class32", "SysShadow", "Ghost", "IME", "MSCTFIME UI", "ForegroundStaging",
    "MultitaskingViewFrame", "XamlExplorerHostIslandWindow", "TaskListThumbnailWnd", "TaskSwitcherWnd",
    "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland", "Windows.UI.Core.CoreWindow",
    "Windows.Internal.Shell.TabProxyWindow", "DropDown", "ComboLBox", "Auto-Suggest Dropdown",
    "SysDragImage", "VirtualDesktopGestureSwitcher", "EdgeUiInputTopWndClass", "NativeHWNDHost",
}
SYSTEM_EXES = {
    "dwm.exe", "csrss.exe", "winlogon.exe", "searchhost.exe", "searchapp.exe", "searchui.exe",
    "startmenuexperiencehost.exe", "shellexperiencehost.exe", "textinputhost.exe", "ctfmon.exe",
    "lockapp.exe", "logonui.exe", "shellhost.exe",
}
TRUSTED_EXES = {"truly.exe"}       # Ian's assistant: never blocked, whatever ward.json says
NEVER_KILL = SYSTEM_EXES | TRUSTED_EXES | {
    "explorer.exe", "svchost.exe", "applicationframehost.exe", "conhost.exe", "openconsole.exe",
    "sihost.exe", "runtimebroker.exe", "taskmgr.exe", "pythonw.exe", "python.exe",
}


def enum_windows() -> list[int]:
    out: list[int] = []

    def cb(hwnd, _lp):
        out.append(hwnd)
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def window_pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_text(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def process_name(pid: int) -> str:
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return "?"
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value).lower()
        return "?"
    finally:
        kernel32.CloseHandle(h)


def is_cloaked(hwnd) -> bool:
    v = wintypes.DWORD()
    try:
        return dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), 4) == 0 and v.value != 0
    except OSError:
        return False


def size_of(hwnd) -> tuple[int, int]:
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.right - r.left, r.bottom - r.top


def kill(pid: int) -> bool:
    h = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if not h:
        return False
    try:
        return bool(kernel32.TerminateProcess(h, 1))
    finally:
        kernel32.CloseHandle(h)


# ───────────────────────────── settings & log ─────────────────────────────

def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULTS))
    try:
        s.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    s["allow"] = [str(x).lower() for x in s.get("allow", [])]
    if s.get("stubborn") not in ("auto", "hide", "none"):
        s["stubborn"] = "auto"
    return s


def save_settings(s: dict) -> None:
    try:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)
    except OSError:
        pass


_log_lock = threading.Lock()


def write_log(line: str) -> None:
    with _log_lock:
        try:
            if LOG_PATH.exists() and LOG_PATH.stat().st_size > LOG_MAX_BYTES:
                os.replace(LOG_PATH, LOG_PATH.with_suffix(".log.1"))
            with LOG_PATH.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


# ───────────────────────────── single instance ─────────────────────────────

def claim_instance(poke: bool = True) -> socket.socket | None:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.bind(("127.0.0.1", PORT))
        return s
    except OSError:
        s.close()
        if poke:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as c:
                c.sendto(b"show", ("127.0.0.1", PORT))
        return None


# ───────────────────────────── the guard ─────────────────────────────

class Guard(threading.Thread):
    """
    Watches for windows appearing (a WinEvent hook on SHOW/UNCLOAK, plus a sweep once a second as a safety net)
    and closes any real app window that wasn't open when Ward was armed. Runs on its own thread with its own
    message loop so closing is immediate even while the panel is busy.
    """

    def __init__(self, cfg: dict, events: "queue.Queue[tuple]"):
        super().__init__(daemon=True)
        self.cfg, self.events = cfg, events
        self.lock = threading.RLock()
        self.armed = False
        self.allowed: set[int] = set()          # hwnds that may exist
        self.handled: dict[int, dict] = {}      # hwnds Ward has closed, waiting to die
        self.trusted: set[int] = {os.getpid()}  # pids whose windows are always fine
        self.blocked_count = 0
        self.tid = 0
        self._exe_cache: dict[int, str] = {}
        self._ticks = 0
        self._proc = WINEVENTPROC(self._on_event)   # keep a reference or ctypes frees it
        self.ready = threading.Event()
        self.failed = False

    # -- control (called from the Tk thread) --------------------------------------------------
    def arm(self):
        with self.lock:
            self.allowed = set(enum_windows())       # everything open now, visible or not, is allowed
            self.handled.clear()
            self._exe_cache.clear()
            self.armed = True

    def disarm(self):
        with self.lock:
            self.armed = False
            self.handled.clear()

    def trust_pid(self, pid: int):
        with self.lock:
            self.trusted.add(pid)

    def stop(self):
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)

    # -- thread -------------------------------------------------------------------------------
    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        flags = WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS
        hooks = [user32.SetWinEventHook(EVENT_OBJECT_SHOW, EVENT_OBJECT_SHOW, None, self._proc, 0, 0, flags),
                 user32.SetWinEventHook(EVENT_OBJECT_UNCLOAKED, EVENT_OBJECT_UNCLOAKED, None, self._proc, 0, 0, flags)]
        self.failed = not hooks[0]
        user32.SetTimer(None, 0, TICK_MS, None)
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_TIMER and not msg.hWnd:
                self._safe(self._tick)
        for h in hooks:
            if h:
                user32.UnhookWinEvent(h)

    def _safe(self, fn, *a):
        try:
            fn(*a)
        except Exception as e:          # never let one odd window take the guard down
            write_log(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  error    {type(e).__name__}: {e}")

    def _on_event(self, _hook, _event, hwnd, id_object, id_child, _thread, _time):
        if id_object == 0 and id_child == 0 and hwnd and self.armed:
            self._safe(self._consider, hwnd)

    def _tick(self):
        if not self.armed:
            return
        now = time.monotonic()
        with self.lock:
            for hwnd, info in list(self.handled.items()):
                if not user32.IsWindow(hwnd):
                    del self.handled[hwnd]
                elif user32.IsWindowVisible(hwnd) and now >= info["deadline"]:
                    self._escalate(hwnd, info)
        self._ticks += 1
        if self._ticks % SWEEP_EVERY == 0:
            with self.lock:
                self.allowed = {h for h in self.allowed if user32.IsWindow(h)}   # a dead hwnd can be reused
                self._exe_cache.clear()
            for hwnd in enum_windows():
                if self.armed:
                    self._consider(hwnd)

    # -- the decision ---------------------------------------------------------------------------
    def _exe(self, pid: int) -> str:
        e = self._exe_cache.get(pid)
        if e is None:
            e = self._exe_cache[pid] = process_name(pid)
        return e

    def _pid_has_trusted_title(self, pid: int) -> bool:
        titles = set(self.cfg.get("trust_titles", []))
        return any(window_pid(h) == pid and window_text(h) in titles for h in enum_windows())

    def _consider(self, hwnd: int):
        with self.lock:
            if hwnd in self.allowed:
                return
            if hwnd in self.handled:
                if user32.IsWindowVisible(hwnd):           # shown again: close again, quietly
                    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                return
            verdict, pid = self._judge(hwnd)
            if verdict == "allow":
                self.allowed.add(hwnd)
            elif verdict == "close":
                self._close(hwnd, pid)

    def _judge(self, hwnd: int) -> tuple[str, int]:
        """'close', 'allow' (remember as fine) or 'ignore' (not an app window — look again if it changes)."""
        if not user32.IsWindowVisible(hwnd):
            return "ignore", 0
        style = user32.GetWindowLongW(hwnd, GWL_STYLE) & 0xFFFFFFFF
        if style & WS_CHILD or user32.GetAncestor(hwnd, GA_ROOT) != hwnd:
            return "ignore", 0
        pid = window_pid(hwnd)
        if pid in self.trusted:
            return "allow", pid
        if class_name(hwnd) in SYSTEM_CLASSES:
            return "ignore", pid
        exe = self._exe(pid)
        if exe in SYSTEM_EXES or exe in TRUSTED_EXES or exe in self.cfg["allow"]:
            return "allow", pid
        title = window_text(hwnd)
        if is_cloaked(hwnd):
            return "ignore", pid                            # pre-built but not on screen yet
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & 0xFFFFFFFF
        app = bool(ex & WS_EX_APPWINDOW)
        if not app and ex & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
            return "ignore", pid                            # palettes, overlays, toasts
        w, h = size_of(hwnd)
        if w < 40 or h < 30:
            return "ignore", pid
        looks_like_window = app or (style & WS_CAPTION) == WS_CAPTION or bool(title)
        owner = user32.GetWindow(hwnd, GW_OWNER)
        if owner:
            if owner in self.handled:
                return "close", pid                         # a "really close?" from a window Ward closed
            if self.cfg.get("allow_dialogs", True) and (owner in self.allowed or
                                                        user32.GetAncestor(owner, GA_ROOT) in self.allowed):
                return "allow", pid                         # Save As / Open / prompts of an open app
        if not looks_like_window:
            return "ignore", pid                            # drop-downs, popup menus, helper windows
        # About to close it. Last check (the slow one): does this program belong to Storm, Dusk, …?
        if title in self.cfg.get("trust_titles", []) or self._pid_has_trusted_title(pid):
            self.trusted.add(pid)
            return "allow", pid
        return "close", pid

    # -- acting ---------------------------------------------------------------------------------
    def _record(self, action: str, info: dict):
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {action:<8} {info['exe']:<24} {info['title'] or '(untitled)'}"
        write_log(line)
        self.events.put(("log", action, info["exe"], info["title"], time.strftime("%H:%M:%S")))

    def _close(self, hwnd: int, pid: int):
        user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)          # post, never send: a hung app can't freeze Ward
        info = {"pid": pid, "exe": self._exe(pid), "title": window_text(hwnd), "cls": class_name(hwnd),
                "deadline": time.monotonic() + GRACE_S, "stage": 0}
        self.handled[hwnd] = info
        self.blocked_count += 1
        self._record("closed", info)

    def _pid_has_allowed_window(self, pid: int) -> bool:
        return any(user32.IsWindow(h) and window_pid(h) == pid for h in self.allowed)

    def _escalate(self, hwnd: int, info: dict):
        mode = self.cfg.get("stubborn", "auto")
        info["deadline"] = time.monotonic() + GRACE_S
        if mode == "none" or info["stage"] >= 2:
            return
        if info["stage"] == 0 and mode == "auto" and info["exe"] not in NEVER_KILL \
                and info["pid"] not in self.trusted and not self._pid_has_allowed_window(info["pid"]):
            info["stage"] = 1
            if kill(info["pid"]):
                self._record("ended", info)
                return
        info["stage"] = 2
        user32.ShowWindowAsync(hwnd, SW_HIDE)
        self._record("hidden", info)


# ───────────────────────────── global hotkeys ─────────────────────────────

class Hotkeys(threading.Thread):
    KEYS = {
        "arm": (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_W),
        "panel": (MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_W),
    }

    def __init__(self, q: "queue.Queue[tuple]"):
        super().__init__(daemon=True)
        self.q, self.tid, self.failed = q, 0, []
        self.ready = threading.Event()

    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        names = list(self.KEYS)
        for i, name in enumerate(names, 1):
            mod, vk = self.KEYS[name]
            if not user32.RegisterHotKey(None, i, mod, vk):
                self.failed.append(name)
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and 1 <= msg.wParam <= len(names):
                self.q.put((names[msg.wParam - 1],))
        for i in range(1, len(names) + 1):
            user32.UnregisterHotKey(None, i)

    def stop(self):
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)


# ───────────────────────────── app ─────────────────────────────

class Ward:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.s = load_settings()
        if not CONFIG_PATH.exists():
            save_settings(self.s)               # write the defaults so they're there to edit
        self.root = tk.Tk()
        self.root.title(APP)
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self.quit)
        try:
            self._icon = tk.PhotoImage(file=str(ICON_PATH))
            self.root.iconphoto(True, self._icon)
        except tk.TclError:
            pass

        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.guard = Guard(self.s, self.q)
        self.guard.start()
        self.guard.ready.wait(2)
        self.hk = Hotkeys(self.q)
        self.hk.start()
        self.hk.ready.wait(2)

        self.recent: list[tuple] = []
        self._build_panel()
        notes = []
        if self.guard.failed:
            notes.append("Window watching couldn't start; only the 1-second sweep is active.")
        if self.hk.failed:
            notes.append("Hotkey in use by another app: " + ", ".join(self.hk.failed))
        if notes:
            self.hint.config(text="\n".join(notes), fg=WARN)

        threading.Thread(target=self._listen, daemon=True).start()
        write_log(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  started")
        self.armed = False
        if self.s.get("armed", True) and not BACKGROUND:     # started by Truly: stay disarmed until she asks
            self.arm()
        self._refresh()
        if not self.s["panel"] or BACKGROUND:
            self.root.withdraw()
        self.truly = self._truly_link()
        self.root.after(100, self._poll)

    # -- panel ----------------------------------------------------------------------------------
    def _build_panel(self):
        r = self.root
        f = tk.Frame(r, bg=BG, padx=20, pady=16)
        f.pack(fill="both", expand=True)
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="W A R D", bg=BG, fg=MUTE, font=("Segoe UI", 9)).pack(side="left")
        self.dot = tk.Label(top, text="●", bg=BG, fg=ACCENT, font=("Segoe UI", 9))
        self.dot.pack(side="right")

        self.big = tk.Label(f, text="", bg=BG, fg=FG, font=("Segoe UI Light", 30))
        self.big.pack(anchor="w", pady=(6, 0))
        self.sub = tk.Label(f, text="", bg=BG, fg=MUTE, font=("Segoe UI", 9))
        self.sub.pack(anchor="w")

        tk.Frame(f, bg=LINE, height=1).pack(fill="x", pady=(12, 8))
        self.list = tk.Text(f, width=46, height=RECENT, bg=BG, fg=FG, bd=0, highlightthickness=0,
                            font=("Consolas", 9), wrap="none", cursor="arrow")
        self.list.tag_configure("t", foreground=MUTE)
        self.list.tag_configure("x", foreground=ACCENT)
        self.list.tag_configure("w", foreground=WARN)
        self.list.tag_configure("m", foreground=MUTE)
        self.list.pack(fill="x")
        self.list.bind("<Key>", lambda e: "break")
        tk.Frame(f, bg=LINE, height=1).pack(fill="x", pady=(8, 12))

        row = tk.Frame(f, bg=BG)
        row.pack(fill="x")
        self.btn = self._button(row, "", self.toggle)
        self.btn.pack(side="left")
        self._button(row, "Log", self.open_log).pack(side="left", padx=(8, 0))
        self._button(row, "Hide", self.hide_panel).pack(side="left", padx=(8, 0))
        self._button(row, "Quit", self.quit).pack(side="right")

        self.hint = tk.Label(f, bg=BG, fg=MUTE, font=("Segoe UI", 8), justify="left",
                             text="Ctrl+Alt+W  arm / disarm      Ctrl+Alt+Shift+W  show / hide panel\n"
                                  "Arming allows exactly what's open right now.")
        self.hint.pack(anchor="w", pady=(14, 0))

        r.update_idletasks()
        pos = self.s.get("pos")
        if pos and self._on_screen(*pos):
            r.geometry(f"+{pos[0]}+{pos[1]}")
        else:
            sw = r.winfo_screenwidth()
            r.geometry(f"+{sw - r.winfo_reqwidth() - 48}+{48}")
        r.bind("<Configure>", lambda e: self._remember_pos() if e.widget is r else None)
        r.bind("<Escape>", lambda e: self.hide_panel())

    def _button(self, master, text, cmd):
        b = tk.Label(master, text=text, bg=BG, fg=FG, font=("Segoe UI", 9), padx=12, pady=5,
                     highlightthickness=1, highlightbackground=LINE, cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.config(highlightbackground=MUTE))
        b.bind("<Leave>", lambda e: b.config(highlightbackground=LINE))
        return b

    def _on_screen(self, x, y) -> bool:
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)     # virtual screen (all monitors)
        vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
        return vx <= x < vx + vw - 40 and vy <= y < vy + vh - 40

    def _remember_pos(self):
        if self.root.state() == "normal":
            self.s["pos"] = [self.root.winfo_x(), self.root.winfo_y()]
            self._save_soon()

    def _refresh(self):
        n = self.guard.blocked_count
        if self.armed:
            self.big.config(text="Armed", fg=FG)
            self.sub.config(text=f"new windows are closed  ·  {n} blocked this session")
            self.dot.config(fg=ACCENT)
            self.btn.config(text="Disarm")
        else:
            self.big.config(text="Open", fg=MUTE)
            self.sub.config(text=f"windows open normally  ·  {n} blocked this session")
            self.dot.config(fg=LINE)
            self.btn.config(text="Arm")
        self.list.delete("1.0", "end")
        if not self.recent:
            self.list.insert("end", "nothing blocked yet", "m")
        for i, (action, exe, title, ts) in enumerate(self.recent[-RECENT:][::-1]):
            if i:
                self.list.insert("end", "\n")
            label = (title or "(untitled)")
            self.list.insert("end", ts + "  ", "t")
            self.list.insert("end", f"{exe:<15.15} ", "w" if action != "closed" else "x")
            self.list.insert("end", label[:24] + ("  · " + action if action != "closed" else ""))

    # -- actions --------------------------------------------------------------------------------
    def arm(self):
        self.guard.arm()
        self.armed = True
        self.s["armed"] = True
        write_log(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  armed    ({len(self.guard.allowed)} windows allowed)")
        self._refresh()
        self._save_soon()

    def disarm(self):
        self.guard.disarm()
        self.armed = False
        self.s["armed"] = False
        write_log(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  disarmed")
        self._refresh()
        self._save_soon()

    def toggle(self):
        self.disarm() if self.armed else self.arm()

    def open_log(self):
        if not LOG_PATH.exists():
            write_log(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  log created")
        try:
            p = subprocess.Popen(["notepad.exe", str(LOG_PATH)])
            self.guard.trust_pid(p.pid)         # Ward's own log viewer gets through
        except OSError:
            pass

    def show_panel(self):
        self.s["panel"] = True
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.update_idletasks()
        hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        self.root.focus_force()
        self._save_soon()

    def hide_panel(self):
        self.s["panel"] = False
        self.root.withdraw()
        self._save_soon()

    def quit(self):
        write_log(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  quit     ({self.guard.blocked_count} blocked)")
        save_settings(self.s)
        self.truly.stop()
        self.guard.stop()
        self.hk.stop()
        try:
            self.sock.close()
        except OSError:
            pass
        self.root.destroy()

    # -- Truly ------------------------------------------------------------------------------------
    def _truly_link(self) -> tl.Link:
        A, Arg = tl.Action, tl.Arg
        acts = [
            A("status", "Says whether Ward is armed and how many new windows it has blocked.", "look",
              self._t_status, timeout_s=5),
            A("recent_blocks", "Lists the windows Ward closed most recently, from its log.", "look",
              self._t_recent, {"count": Arg("number", False, "how many lines (default 15, at most 100)", 15)},
              timeout_s=5),
            A("arm", "Arms Ward: every window open right now stays allowed, and any new window is closed the "
              "moment it appears.", "change", self._t_arm, timeout_s=5),
            A("disarm", "Disarms Ward: new windows open normally again.", "change", self._t_disarm, timeout_s=5),
            A("allow_program", "Always lets one program's windows through, even while Ward is armed.", "change",
              self._t_allow, {"exe": Arg("text", True, "the program's file name, e.g. notepad.exe")}, timeout_s=5),
            A("show_panel", "Opens Ward's panel on screen.", "make", self._t_panel, timeout_s=5),
        ]
        link = tl.Link("ward", "Ward",
                       "Blocks new windows: while armed, the windows already open stay and any new one is closed "
                       "as it appears (logged to ward.log). Truly's own windows are never blocked.",
                       TRULY_PORT, acts, app_dir=APP_DIR,
                       start=sys.executable if getattr(sys, "frozen", False) else None,
                       start_wait_s=15, close_after_idle_s=0,     # Truly leaves Ward running: it holds the guard
                       truly_dir=str(self.s.get("truly_folder") or ""), on_quit=self._truly_quit)
        if link.install():
            link.serve()
        return link

    def _t_state(self) -> str:
        n = self.guard.blocked_count
        return (f"Ward is armed: new windows are closed ({len(self.guard.allowed)} windows were allowed when it "
                f"was armed). " if self.armed else "Ward is disarmed: windows open normally. ") + \
            f"{n} window{'s' if n != 1 else ''} blocked since Ward started."

    def _t_status(self, a):
        return ("Armed" if self.armed else "Disarmed") + f", {self.guard.blocked_count} blocked", self._t_state()

    def _t_recent(self, a):
        n = int(min(100, max(1, a.get("count") or 15)))
        try:
            lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        hits = [ln for ln in lines if any(f"  {w} " in ln for w in ("closed", "ended", "hidden"))][-n:]
        if not hits:
            return "Nothing blocked yet", "Ward's log has no blocked windows yet. " + self._t_state()
        return f"Last {len(hits)} blocked windows", "Newest last (time, what Ward did, program, title):\n" + \
            "\n".join(hits)

    def _t_arm(self, a):
        was = self.armed
        self.arm()
        return "Ward armed", self._t_state() + (" (It was already armed; the allowed set is now what's open "
                                                 "right now.)" if was else " disarm turns it off.")

    def _t_disarm(self, a):
        if not self.armed:
            return "Ward was already disarmed", self._t_state()
        self.disarm()
        return "Ward disarmed", self._t_state() + " arm turns it back on."

    def _t_allow(self, a):
        exe = a["exe"].strip().strip('"').replace("/", "\\").split("\\")[-1].lower()
        if not exe:
            raise tl.Failed("give the program's file name, like notepad.exe")
        if not exe.endswith(".exe"):
            exe += ".exe"
        if exe in self.s["allow"]:
            return f"{exe} was already allowed", f"{exe} is already on Ward's always-allowed list."
        self.s["allow"].append(exe)
        self._save_soon()
        return f"Always allowing {exe}", (f"{exe} is now always allowed, even while Ward is armed. To undo it, take "
                                          f"it out of \"allow\" in ward.json.")

    def _t_panel(self, a):
        self.show_panel()
        return "Opened Ward's panel", "Ward's panel is open on screen (Ctrl+Alt+Shift+W hides it)."

    def _truly_quit(self, reason: str):
        if self.armed:
            return False, "Ward is staying open because it's armed (disarm first to close it)."
        self.root.after(300, self.quit)
        return True, "Ward is closing."

    # -- background chores ----------------------------------------------------------------------
    def _poll(self):
        self.truly.pump()
        changed = False
        while True:
            try:
                ev = self.q.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "log":
                self.recent.append(ev[1:])
                self.recent = self.recent[-50:]
                changed = True
            elif kind == "arm":
                self.toggle()
            elif kind == "panel":
                self.hide_panel() if self.s["panel"] else self.show_panel()
            elif kind == "show":
                self.show_panel()
        if changed:
            self._refresh()
        self.root.after(80, self._poll)

    def _listen(self):
        while True:
            try:
                data, _ = self.sock.recvfrom(64)
            except OSError:
                return
            if data == b"show":
                self.q.put(("show",))

    _save_job = None

    def _save_soon(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(600, lambda: save_settings(self.s))

    def run(self):
        self.root.mainloop()


def main():
    sock = claim_instance(poke=not BACKGROUND)
    if sock is None:
        return
    Ward(sock).run()


if __name__ == "__main__":
    main()
