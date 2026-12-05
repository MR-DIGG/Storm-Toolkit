#!/usr/bin/env python3
"""
Dusk — a full-screen dimmer for Windows
=======================================

Lays a black, click-through veil over every monitor and lets you set how dark it is.
Everything underneath keeps working: clicks, typing and video all pass straight through.

Run:      double-click Dusk.bat   (or: pythonw dusk.py)
Needs:    Python 3.9+ (Tkinter is built in). No other dependencies.

Hotkeys (work from anywhere):
    Ctrl+Alt+D          dimmer on / off
    Ctrl+Alt+-          darker
    Ctrl+Alt+=          brighter
    Ctrl+Alt+Shift+D    show / hide this panel

Launching Dusk again while it runs just brings the panel back.

Truly (Ian's assistant) can use Dusk too: see truly_link.py and the README. Started with --truly-background,
Dusk shows no panel and starts with the screen undimmed, then does what Truly asks.
"""
from __future__ import annotations

import ctypes
import json
import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

APP = "Dusk"
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "dusk.json"
ICON_PATH = APP_DIR / "dusk.png"
if not ICON_PATH.exists() and hasattr(sys, "_MEIPASS"):   # the exe carries its own copy of the icon
    ICON_PATH = Path(sys._MEIPASS) / "dusk.png"
PORT = 47641            # localhost-only; a second launch tells the first one to show its panel
TRULY_PORT = 47651      # Truly's requests (127.0.0.1 only); Storm 47650, Ward 47652, Mono 47653

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # truly_link.py sits at the repo root
import truly_link as tl  # noqa: E402
BACKGROUND = tl.background_mode()

MAX_DIM = 0.90          # never fully black: you can always see enough to turn it off
STEP = 0.05
FADE_MS = 220

DEFAULTS = {"level": 0.40, "on": True, "panel": True, "pos": None}

# palette — quiet, dark, one warm accent
BG, LINE, FG, MUTE, ACCENT = "#111214", "#26282d", "#e8e6e1", "#8b8f98", "#e0a96d"

if sys.platform != "win32":
    sys.exit("Dusk is a Windows program.")

# Physical pixels everywhere, so the veil lines up exactly on scaled (125 %, 150 %) monitors.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)        # per-monitor aware
except (AttributeError, OSError):
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x00080000, 0x00000020
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x00000080, 0x08000000, 0x00000008
LWA_ALPHA = 0x2
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
VK_D, VK_OEM_PLUS, VK_OEM_MINUS = 0x44, 0xBB, 0xBD

user32.GetParent.argtypes = [wintypes.HWND]
user32.GetParent.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]

MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)


def monitors() -> list[tuple[int, int, int, int]]:
    """(x, y, width, height) of every monitor, in physical pixels."""
    out: list[tuple[int, int, int, int]] = []

    def cb(_hmon, _hdc, rect, _lp):
        r = rect.contents
        out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return sorted(out) or [(0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))]


# ───────────────────────────── settings ─────────────────────────────

def load_settings() -> dict:
    s = dict(DEFAULTS)
    try:
        s.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    s["level"] = min(MAX_DIM, max(0.0, float(s.get("level", DEFAULTS["level"]))))
    return s


def save_settings(s: dict) -> None:
    try:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)
    except OSError:
        pass


# ───────────────────────────── single instance ─────────────────────────────

def claim_instance(poke: bool = True) -> socket.socket | None:
    """Bind the localhost port. If another Dusk already holds it, poke it to show its panel."""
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


# ───────────────────────────── global hotkeys ─────────────────────────────

class Hotkeys(threading.Thread):
    """RegisterHotKey on a thread with its own message loop; hotkey ids go into a queue for Tk."""
    KEYS = {
        "toggle": (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_D),
        "darker": (MOD_CONTROL | MOD_ALT, VK_OEM_MINUS),            # repeats while held
        "brighter": (MOD_CONTROL | MOD_ALT, VK_OEM_PLUS),
        "panel": (MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_D),
    }

    def __init__(self, q: "queue.Queue[str]"):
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
                self.q.put(names[msg.wParam - 1])
        for i in range(1, len(names) + 1):
            user32.UnregisterHotKey(None, i)

    def stop(self):
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)


# ───────────────────────────── the veil ─────────────────────────────

class Veil:
    """One borderless black window per monitor: layered (for alpha), click-through, topmost, not in Alt+Tab."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self.wins: list[list] = []          # [Toplevel, hwnd-or-0]
        self.after_raise = lambda: None
        self.rects: list[tuple[int, int, int, int]] = []
        self.alpha = 0.0
        self.shown = False

    def build(self):
        for entry in self.wins:
            entry[0].destroy()
        self.wins = []
        self.rects = monitors()
        for (x, y, w, h) in self.rects:
            t = tk.Toplevel(self.root, bg="black")
            t.overrideredirect(True)
            t.geometry(f"{w}x{h}+{x}+{y}")       # "+-1920" = left of the primary; "-1920" would mean "from the right"
            t.withdraw()
            self.wins.append([t, 0])            # Tk makes the real window on first show; hwnd is fetched then
        self.shown = False
        if self.alpha > 0:
            self.show()

    def _style(self, hwnd: int):
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)

    def show(self):
        for entry in self.wins:
            t = entry[0]
            t.attributes("-alpha", 0.0)         # first frame invisible: no flash of solid black
            t.deiconify()
            t.update_idletasks()
            hwnd = user32.GetParent(t.winfo_id()) or t.winfo_id()
            entry[1] = hwnd
            self._style(hwnd)
            user32.SetLayeredWindowAttributes(hwnd, 0, int(self.alpha * 255), LWA_ALPHA)
        self.shown = True
        self.raise_()

    def hide(self):
        for entry in self.wins:
            entry[0].withdraw()
        self.shown = False

    def set_alpha(self, a: float):
        self.alpha = max(0.0, min(MAX_DIM, a))
        if self.alpha <= 0.001:
            if self.shown:
                self.hide()
            return
        if not self.shown:
            self.show()
        for _, hwnd in self.wins:
            if hwnd:
                user32.SetLayeredWindowAttributes(hwnd, 0, int(self.alpha * 255), LWA_ALPHA)

    def raise_(self):
        """Other topmost windows (the taskbar, Storm's Hive) can slip above us; push back on top."""
        if not self.shown:
            return
        for _, hwnd in self.wins:
            if hwnd:
                user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        self.after_raise()


# ───────────────────────────── slider ─────────────────────────────

class Slider(tk.Canvas):
    """Thin track, round handle. Click, drag, or scroll. Value 0 .. MAX_DIM."""
    PAD, H = 12, 34

    def __init__(self, master, on_change):
        super().__init__(master, height=self.H, bg=BG, highlightthickness=0, cursor="hand2")
        self.on_change, self.value, self.active = on_change, 0.0, True
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Button-1>", self._mouse)
        self.bind("<B1-Motion>", self._mouse)
        self.bind("<MouseWheel>", lambda e: self.on_change(self.value + (STEP if e.delta < 0 else -STEP)))

    def _mouse(self, e):
        w = self.winfo_width() - 2 * self.PAD
        self.on_change((e.x - self.PAD) / max(w, 1) * MAX_DIM)

    def set(self, v: float, active: bool = True):
        self.value, self.active = v, active
        self.draw()

    def draw(self):
        self.delete("all")
        w, cy = self.winfo_width(), self.H / 2
        x0, x1 = self.PAD, w - self.PAD
        x = x0 + (x1 - x0) * (self.value / MAX_DIM)
        self.create_line(x0, cy, x1, cy, fill=LINE, width=4, capstyle="round")
        self.create_line(x0, cy, x, cy, fill=ACCENT if self.active else MUTE, width=4, capstyle="round")
        self.create_oval(x - 8, cy - 8, x + 8, cy + 8, fill=FG if self.active else MUTE, outline="")


# ───────────────────────────── app ─────────────────────────────

class Dusk:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.s = load_settings()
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

        self.veil = Veil(self.root)
        self.veil.after_raise = self._panel_on_top
        if BACKGROUND:
            self.s["on"] = False            # started by Truly: don't dim until she asks
        self.target = self.s["level"] if self.s["on"] else 0.0
        self._fade_from, self._fade_t0, self._fading = 0.0, 0.0, False

        self._build_panel()
        self.veil.build()

        self.q: "queue.Queue[str]" = queue.Queue()
        self.hk = Hotkeys(self.q)
        self.hk.start()
        self.hk.ready.wait(2)
        if self.hk.failed:
            self.hint.config(text="Hotkey in use by another app: " + ", ".join(self.hk.failed), fg=ACCENT)
        threading.Thread(target=self._listen, daemon=True).start()

        self._refresh()
        self._fade_to(self.target)
        if not self.s["panel"] or BACKGROUND:
            self.root.withdraw()
        self.truly = self._truly_link()
        self.root.after(100, self._poll)
        self.root.after(1000, self._keep_on_top)
        self.root.after(3000, self._watch_monitors)

    # -- panel -------------------------------------------------------------------------------
    def _build_panel(self):
        r = self.root
        f = tk.Frame(r, bg=BG, padx=20, pady=16)
        f.pack(fill="both", expand=True)
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="D U S K", bg=BG, fg=MUTE, font=("Segoe UI", 9)).pack(side="left")
        self.dot = tk.Label(top, text="●", bg=BG, fg=ACCENT, font=("Segoe UI", 9))
        self.dot.pack(side="right")

        self.big = tk.Label(f, text="", bg=BG, fg=FG, font=("Segoe UI Light", 34))
        self.big.pack(anchor="w", pady=(6, 0))
        self.sub = tk.Label(f, text="", bg=BG, fg=MUTE, font=("Segoe UI", 9))
        self.sub.pack(anchor="w")

        self.slider = Slider(f, self.set_level)
        self.slider.configure(width=260)
        self.slider.pack(fill="x", pady=(12, 8))

        row = tk.Frame(f, bg=BG)
        row.pack(fill="x")
        self.btn = self._button(row, "", self.toggle)
        self.btn.pack(side="left")
        self._button(row, "Hide", self.hide_panel).pack(side="left", padx=(8, 0))
        self._button(row, "Quit", self.quit).pack(side="right")

        self.hint = tk.Label(f, bg=BG, fg=MUTE, font=("Segoe UI", 8), justify="left",
                             text="Ctrl+Alt+D  on / off      Ctrl+Alt+−  /  =  darker / brighter\n"
                                  "Ctrl+Alt+Shift+D  show / hide this panel")
        self.hint.pack(anchor="w", pady=(14, 0))

        r.update_idletasks()
        pos = self.s.get("pos")
        if pos and self._on_screen(*pos):
            r.geometry(f"+{pos[0]}+{pos[1]}")
        else:
            x0, y0, w, h = monitors()[0]
            for m in monitors():
                if m[0] <= 0 < m[0] + m[2] and m[1] <= 0 < m[1] + m[3]:
                    x0, y0, w, h = m          # the primary monitor contains (0, 0)
            r.geometry(f"+{x0 + w - r.winfo_reqwidth() - 48}+{y0 + 48}")
        r.bind("<Configure>", lambda e: self._remember_pos() if e.widget is r else None)
        r.bind("<MouseWheel>", lambda e: self.set_level(self.s["level"] + (STEP if e.delta < 0 else -STEP)))
        r.bind("<Escape>", lambda e: self.hide_panel())

    def _button(self, master, text, cmd):
        b = tk.Label(master, text=text, bg=BG, fg=FG, font=("Segoe UI", 9), padx=12, pady=5,
                     highlightthickness=1, highlightbackground=LINE, cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.config(highlightbackground=MUTE))
        b.bind("<Leave>", lambda e: b.config(highlightbackground=LINE))
        return b

    def _on_screen(self, x, y) -> bool:
        return any(mx <= x < mx + mw - 40 and my <= y < my + mh - 40 for mx, my, mw, mh in monitors())

    def _remember_pos(self):
        if self.root.state() == "normal":
            self.s["pos"] = [self.root.winfo_x(), self.root.winfo_y()]
            self._save_soon()

    def _refresh(self):
        lvl = self.s["level"]
        self.big.config(text=f"{round(lvl * 100)}%")
        self.sub.config(text="dimmed" if self.s["on"] else "off — screen at full brightness")
        self.big.config(fg=FG if self.s["on"] else MUTE)
        self.dot.config(fg=ACCENT if self.s["on"] else LINE)
        self.btn.config(text="Turn off" if self.s["on"] else "Turn on")
        self.slider.set(lvl, self.s["on"])

    # -- actions -----------------------------------------------------------------------------
    def set_level(self, v: float):
        v = round(min(MAX_DIM, max(0.0, v)), 3)
        self.s["level"] = v
        self.s["on"] = True
        self._refresh()
        self.veil.set_alpha(v)            # direct while dragging; fading would feel laggy
        self.target, self._fading = v, False
        self._save_soon()

    def toggle(self):
        self.s["on"] = not self.s["on"]
        self._refresh()
        self._fade_to(self.s["level"] if self.s["on"] else 0.0)
        self._save_soon()

    def show_panel(self):
        self.s["panel"] = True
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self.root.update_idletasks()
        self._panel_on_top()
        self.root.focus_force()
        self._save_soon()

    def hide_panel(self):
        self.s["panel"] = False
        self.root.withdraw()
        self._save_soon()

    def quit(self):
        save_settings(self.s)
        self.truly.stop()
        self.hk.stop()
        try:
            self.sock.close()
        except OSError:
            pass
        self.root.destroy()

    # -- fade --------------------------------------------------------------------------------
    def _fade_to(self, target: float):
        self.target, self._fade_from, self._fade_t0 = target, self.veil.alpha, time.perf_counter()
        if not self._fading:
            self._fading = True
            self._fade_step()

    def _fade_step(self):
        if not self._fading:
            return
        t = min(1.0, (time.perf_counter() - self._fade_t0) * 1000 / FADE_MS)
        t = t * t * (3 - 2 * t)                                   # smoothstep
        self.veil.set_alpha(self._fade_from + (self.target - self._fade_from) * t)
        if t < 1.0:
            self.root.after(16, self._fade_step)
        else:
            self._fading = False

    # -- Truly -------------------------------------------------------------------------------
    def _truly_link(self) -> tl.Link:
        A, Arg = tl.Action, tl.Arg
        acts = [
            A("status", "Says whether the screen is dimmed and how dark it is set.", "look", self._t_status, timeout_s=5),
            A("dim", "Dims the screen to a set darkness (0 to 90 percent; 0 turns dimming off).", "change",
              self._t_dim, {"percent": Arg("number", True, "how dark, 0 to 90 (40 is a good evening level)")}),
            A("darker", "Makes the screen a bit darker.", "change", self._t_darker,
              {"by": Arg("number", False, "how many percent darker (default 10)", 10)}),
            A("brighter", "Makes the screen a bit brighter.", "change", self._t_brighter,
              {"by": Arg("number", False, "how many percent brighter (default 10)", 10)}),
            A("turn_on", "Turns dimming on at Dusk's last level.", "change", self._t_on, timeout_s=5),
            A("turn_off", "Turns dimming off: full brightness. Dusk remembers the level.", "change", self._t_off,
              timeout_s=5),
            A("show_panel", "Opens Dusk's small control panel on screen.", "make", self._t_panel, timeout_s=5),
        ]
        link = tl.Link("dusk", "Dusk",
                       "Dims Ian's screen with a click-through dark veil over every monitor. Truly can turn it "
                       "on or off and set how dark it is.",
                       TRULY_PORT, acts, app_dir=APP_DIR,
                       start=sys.executable if getattr(sys, "frozen", False) else None,
                       start_wait_s=15, close_after_idle_s=0,     # Truly leaves Dusk running: it holds the dimming
                       truly_dir=str(self.s.get("truly_folder") or ""), on_quit=self._truly_quit)
        if link.install():
            link.serve()
        return link

    def _t_state(self) -> str:
        lvl = round(self.s["level"] * 100)
        return f"The screen is dimmed to {lvl}%." if self.s["on"] else \
            f"Dimming is off (full brightness); the level is set to {lvl}% for when it's turned on."

    def _t_status(self, a):
        return ("Dimmed to %d%%" % round(self.s["level"] * 100)) if self.s["on"] else "Dimming is off", \
            self._t_state() + (" Dusk's panel is open." if self.s["panel"] and self.root.state() == "normal" else "")

    def _t_go(self, v: float, was: str) -> tuple[str, str]:
        v = min(MAX_DIM, max(0.0, v))
        if v <= 0.001:
            self.s["on"] = False
            self._fade_to(0.0)
        else:
            self.s["level"], self.s["on"] = round(v, 3), True
            self._fade_to(self.s["level"])
        self._refresh()
        self._save_soon()
        return (f"Dimmed to {round(v * 100)}%" if self.s["on"] else "Dimming off"), \
            f"{self._t_state()} (Before: {was}) Ctrl+Alt+D toggles it."

    def _t_dim(self, a):
        p = a["percent"]
        if p < 0 or p > 100:
            raise tl.Failed("the darkness should be between 0 and 90 percent")
        note = " (90% is the darkest Dusk goes, so the screen stays readable)" if p > MAX_DIM * 100 else ""
        summary, out = self._t_go(p / 100, self._t_state())
        return summary, out + note

    def _t_darker(self, a):
        base = self.s["level"] if self.s["on"] else 0.0
        return self._t_go(base + abs(a["by"] or 10) / 100, self._t_state())

    def _t_brighter(self, a):
        if not self.s["on"]:
            return "Already at full brightness", "Dimming is already off, so the screen is as bright as it gets."
        return self._t_go(self.s["level"] - abs(a["by"] or 10) / 100, self._t_state())

    def _t_on(self, a):
        was = self._t_state()
        if not self.s["on"]:
            self.toggle()
        return "Dimmed to %d%%" % round(self.s["level"] * 100), f"{self._t_state()} (Before: {was})"

    def _t_off(self, a):
        was = self._t_state()
        if self.s["on"]:
            self.toggle()
        return "Dimming off", f"Dimming is off; full brightness. (Before: {was}) turn_on brings it back."

    def _t_panel(self, a):
        self.show_panel()
        return "Opened Dusk's panel", "Dusk's panel is open on screen (Ctrl+Alt+Shift+D hides it)."

    def _truly_quit(self, reason: str):
        if self.s["on"]:
            return False, "Dusk is staying open because the screen is dimmed (turn_off first to close it)."
        self.root.after(300, self.quit)
        return True, "Dusk is closing."

    # -- background chores -------------------------------------------------------------------
    def _poll(self):
        self.truly.pump()
        while True:
            try:
                k = self.q.get_nowait()
            except queue.Empty:
                break
            if k == "toggle":
                self.toggle()
            elif k == "darker":
                self.set_level(self.s["level"] + STEP)
            elif k == "brighter":
                self.set_level(self.s["level"] - STEP)
            elif k == "panel":
                self.hide_panel() if self.s["panel"] else self.show_panel()
            elif k == "show":
                self.show_panel()
        self.root.after(50, self._poll)

    def _listen(self):
        while True:
            try:
                data, _ = self.sock.recvfrom(64)
            except OSError:
                return
            if data == b"show":
                self.q.put("show")

    def _panel_on_top(self):
        """The panel stays above the veil, so it's never dimmed."""
        if self.s["panel"] and self.root.state() == "normal":
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    def _keep_on_top(self):
        self.veil.raise_()                      # also lifts the panel back above it
        self.root.after(1000, self._keep_on_top)

    def _watch_monitors(self):
        if monitors() != self.veil.rects:      # a monitor was plugged in, removed or rearranged
            self.veil.build()
        self.root.after(3000, self._watch_monitors)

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
        return                    # already running; it has been asked to show its panel
    Dusk(sock).run()


if __name__ == "__main__":
    main()
