#!/usr/bin/env python3
"""
Mono — black-and-white screen for games
=======================================

Turns the whole screen black and white (or noir, sepia, cool) using Windows' own full-screen color filter, the
same one behind Settings → Accessibility → Color filters. Nothing is injected into any game: the color change
happens in the Windows compositor after the game has drawn its frame, so it's anti-cheat safe and costs no FPS.

Modes:
    Auto     gray only while one of your games is the window in front (Marvel Rivals out of the box)
    Always   gray all the time
    Off      normal color

Run:      double-click Mono.bat   (or: pythonw mono.py)
Needs:    64-bit Python 3.9+ on Windows 10/11 (Tkinter is built in). No other dependencies.

Hotkeys (work from anywhere, in game too):
    Ctrl+Alt+G          off / back on
    Ctrl+Alt+Shift+G    show / hide this panel

Quitting Mono (or Mono closing for any reason) gives the screen its color back.

Truly (Ian's assistant) can use Mono too: see truly_link.py and the README. Started with --truly-background,
Mono shows no panel and starts with its mode Off, then does what Truly asks.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import queue
import random
import socket
import struct
import sys
import threading
import time
import tkinter as tk
import zlib
from ctypes import wintypes
from pathlib import Path

APP = "Mono"
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "mono.json"
ICON_PATH = APP_DIR / "mono.png"
if not ICON_PATH.exists() and hasattr(sys, "_MEIPASS"):   # the exe carries its own copy of the icon
    ICON_PATH = Path(sys._MEIPASS) / "mono.png"
PORT = 47643            # localhost single-instance port (Dusk 47641, Ward 47642)
FADE_MS = 180
CAPTURE_S = 5           # "Add the app in front": seconds to switch to the game
TRULY_PORT = 47653      # Truly's requests (127.0.0.1 only); Storm 47650, Dusk 47651, Ward 47652

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # truly_link.py sits at the repo root
import truly_link as tl  # noqa: E402
BACKGROUND = tl.background_mode()

DEFAULTS = {
    "mode": "auto",                                 # off | auto | always
    "last_on": "auto",                              # what Ctrl+Alt+G switches back to
    "look": "gray",
    "strength": 1.0,
    "games": ["marvel-win64-shipping.exe"],         # exe names (lower case) that turn the screen gray
    "game_titles": ["Marvel Rivals"],               # …or a window title containing one of these (not browsers)
    "film": True,                                   # 1959 film look while gray: grain, flicker, dust
    "grain": 0.5,                                   # 0..1 on the slider (1 = heavy)
    "flicker": True,
    "dust": True,
    "panel": True,
    "pos": None,
}
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
            "discord.exe"}

BG, LINE, FG, MUTE, ACCENT = "#111214", "#26282d", "#e8e6e1", "#8b8f98", "#d6d6d6"
WARN = "#e0a96d"

if sys.platform != "win32":
    sys.exit("Mono is a Windows program.")
if struct.calcsize("P") != 8:
    sys.exit("Mono needs 64-bit Python: Windows' full-screen color filter doesn't work from 32-bit programs.")

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except (AttributeError, OSError):
    pass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
mag = ctypes.WinDLL("Magnification.dll")

H = wintypes.HWND
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
VK_G = 0x47
EVENT_SYSTEM_FOREGROUND = 0x0003
WINEVENT_OUTOFCONTEXT = 0x0
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10

WINEVENTPROC = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND, wintypes.LONG,
                                  wintypes.LONG, wintypes.DWORD, wintypes.DWORD)


class MAGCOLOREFFECT(ctypes.Structure):
    _fields_ = [("transform", ctypes.c_float * 25)]


mag.MagInitialize.restype = wintypes.BOOL
mag.MagUninitialize.restype = wintypes.BOOL
mag.MagSetFullscreenColorEffect.argtypes = [ctypes.POINTER(MAGCOLOREFFECT)]
mag.MagSetFullscreenColorEffect.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = H
user32.GetWindowThreadProcessId.argtypes = [H, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowTextW.argtypes = [H, wintypes.LPWSTR, ctypes.c_int]
user32.GetParent.argtypes = [H]
user32.GetParent.restype = H
user32.SetWindowPos.argtypes = [H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE, WINEVENTPROC,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
user32.SetWinEventHook.restype = wintypes.HANDLE
user32.UnhookWinEvent.argtypes = [wintypes.HANDLE]
user32.RegisterHotKey.argtypes = [H, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [H, ctypes.c_int]
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), H, wintypes.UINT, wintypes.UINT]
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

# ───────────────────────────── color matrices ─────────────────────────────
# Windows applies the 5×5 matrix to the row vector [R G B A 1]: out[c] = Σ in[i] · M[i][c].
# Row i says how much input channel i feeds each output; row 4 is a constant offset.

LUMA = (0.2126, 0.7152, 0.0722)             # Rec.709 brightness weights (what "gray" looks like to the eye)
IDENTITY = [1.0 if r == c else 0.0 for r in range(5) for c in range(5)]


def _matrix(rows3: list[list[float]], offset=(0.0, 0.0, 0.0)) -> list[float]:
    m = [0.0] * 25
    for i in range(3):
        for c in range(3):
            m[i * 5 + c] = rows3[i][c]
    m[3 * 5 + 3] = 1.0
    m[4 * 5 + 0], m[4 * 5 + 1], m[4 * 5 + 2] = offset
    m[4 * 5 + 4] = 1.0
    return m


def _tinted_gray(tint, contrast=1.0) -> list[float]:
    """Brightness → (contrast around mid-gray) → multiplied by a tint."""
    rows = [[LUMA[i] * contrast * tint[c] for c in range(3)] for i in range(3)]
    off = tuple(0.5 * (1 - contrast) * tint[c] for c in range(3))
    return _matrix(rows, off)


LOOKS = {
    "gray":  ("Gray",  _tinted_gray((1.0, 1.0, 1.0))),
    "noir":  ("Noir",  _tinted_gray((1.0, 1.0, 1.0), contrast=1.45)),
    "sepia": ("Sepia", _tinted_gray((1.10, 0.93, 0.72))),
    "cool":  ("Cool",  _tinted_gray((0.82, 0.94, 1.10))),
}


def blend(a: list[float], b: list[float], t: float) -> list[float]:
    return [x + (y - x) * t for x, y in zip(a, b)]


def contrast_gain(m: list[float], k: float, gain: float = 1.0) -> list[float]:
    """Follow m with: contrast ×k around mid-gray, then brightness ×gain."""
    out = list(m)
    for c in range(3):
        for i in range(4):
            out[i * 5 + c] = m[i * 5 + c] * k * gain
        out[20 + c] = (m[20 + c] * k + 0.5 * (1 - k)) * gain
    return out


# ───────────────────────────── 1959 film overlay ─────────────────────────────
# The color filter can't make noise, so grain lives in a separate see-through, click-through window over each
# monitor (the same kind of window as Dusk's veil). It holds mid-gray noise and is blended over the screen at a
# low opacity, swapping noise tiles 24 times a second. Dust and scratches get their own window on the primary
# monitor where one colour is keyed out, so specks can be stronger than the grain.

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x00080000, 0x00000020
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x00000080, 0x08000000, 0x00000008
LWA_COLORKEY, LWA_ALPHA = 0x1, 0x2
SWP_SHOWWINDOW = 0x40
KEY = "#ff00fe"                         # dust window: this colour is see-through
KEY_REF = 0xFE00FF                      # same, as COLORREF (0x00BBGGRR)
GRAIN_MAX_ALPHA = 0.26
FILM_FPS = 24

user32.GetWindowLongW.argtypes = [H, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [H, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetLayeredWindowAttributes.argtypes = [H, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]
user32.SetForegroundWindow.argtypes = [H]

MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)


def monitors() -> list[tuple[int, int, int, int]]:
    out: list[tuple[int, int, int, int]] = []

    def cb(_hmon, _hdc, rect, _lp):
        r = rect.contents
        out.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return sorted(out) or [(0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))]


def gray_png(w: int, h: int, pixels: bytes) -> bytes:
    """Minimal 8-bit grayscale PNG (Tk reads PNG natively; no PIL needed)."""
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + pixels[y * w:(y + 1) * w] for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def grain_tile(size: int) -> bytes:
    """Film-like grain: centred on mid-gray, bell-shaped (sum of randoms), a touch of clumping."""
    n = size * size
    r = os.urandom(n * 3)
    px = bytearray(n)
    for i in range(n):
        v = (r[i] + r[n + i] + r[2 * n + i]) / 3.0          # ≈ normal around 127.5
        v = 128 + (v - 127.5) * 2.4
        px[i] = 0 if v < 0 else 255 if v > 255 else int(v)
    # light clumping: blend each pixel with its right and lower neighbours (film grains aren't single pixels)
    out = bytearray(n)
    for y in range(size):
        row, below = y * size, ((y + 1) % size) * size
        for x in range(size):
            out[row + x] = (px[row + x] * 2 + px[row + (x + 1) % size] + px[below + x]) // 4
    return bytes(out)


def _style(hwnd: int, extra: int = 0):
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
                          | WS_EX_NOACTIVATE | WS_EX_TOPMOST | extra)


class Film:
    TILE, ZOOM, FRAMES = 128, 2, 8      # 8 noise tiles of 256 px, shuffled across the screen every frame

    def __init__(self, root: tk.Tk, on_frame):
        self.root, self.on_frame = root, on_frame
        self.tiles = [tk.PhotoImage(data=base64.b64encode(gray_png(self.TILE, self.TILE, grain_tile(self.TILE))))
                      .zoom(self.ZOOM) for _ in range(self.FRAMES)]
        self.wins: list[dict] = []
        self.dust: dict | None = None
        self.rects: list[tuple] = []
        self.alpha = 0.0
        self.dust_on = False
        self.active = False
        self._job = None
        self._scratch = None            # (x, frames left)

    def build(self, after_build=None):
        prev = user32.GetForegroundWindow()
        for w in self.wins + ([self.dust] if self.dust else []):
            w["top"].destroy()
        self.wins, self.dust = [], None
        self.rects = monitors()
        step = self.TILE * self.ZOOM
        for (x, y, w, h) in self.rects:
            t = tk.Toplevel(self.root, bg="black")
            t.overrideredirect(True)
            t.geometry(f"{w}x{h}+{x}+{y}")
            c = tk.Canvas(t, width=w, height=h, bg="#808080", highlightthickness=0, bd=0)
            c.pack()
            items = [c.create_image(cx, cy, image=self.tiles[0], anchor="nw")
                     for cy in range(0, h, step) for cx in range(0, w, step)]
            self.wins.append({"top": t, "canvas": c, "items": items, "hwnd": 0, "rect": (x, y, w, h)})
        px, py, pw, ph = self._primary()
        t = tk.Toplevel(self.root, bg=KEY)
        t.overrideredirect(True)
        t.geometry(f"{pw}x{ph}+{px}+{py}")
        c = tk.Canvas(t, width=pw, height=ph, bg=KEY, highlightthickness=0, bd=0)
        c.pack()
        self.dust = {"top": t, "canvas": c, "hwnd": 0, "rect": (px, py, pw, ph)}
        # Windows are shown once and then kept: hiding is done with opacity 0, so the game never loses focus.
        for w in self.wins + [self.dust]:
            w["top"].attributes("-alpha", 0.0)
            w["top"].update_idletasks()
            w["hwnd"] = user32.GetParent(w["top"].winfo_id()) or w["top"].winfo_id()
            _style(w["hwnd"])
        user32.SetLayeredWindowAttributes(self.dust["hwnd"], KEY_REF, 0, LWA_COLORKEY | LWA_ALPHA)
        if prev:
            user32.SetForegroundWindow(prev)
        self.raise_()
        self._apply_alpha()
        if after_build:
            after_build()

    def _primary(self):
        for m in self.rects:
            if m[0] <= 0 < m[0] + m[2] and m[1] <= 0 < m[1] + m[3]:
                return m
        return self.rects[0]

    def set(self, active: bool, alpha: float, dust: bool):
        changed = (active, round(alpha, 3), dust) != (self.active, round(self.alpha, 3), self.dust_on)
        self.active, self.alpha, self.dust_on = active, alpha, dust
        if changed:
            self._apply_alpha()
        if active and not self._job:
            self._tick()

    def _apply_alpha(self):
        a = int(self.alpha * 255) if self.active else 0
        for w in self.wins:
            if w["hwnd"]:
                user32.SetLayeredWindowAttributes(w["hwnd"], 0, a, LWA_ALPHA)
        if self.dust and self.dust["hwnd"]:
            da = 150 if (self.active and self.dust_on) else 0
            user32.SetLayeredWindowAttributes(self.dust["hwnd"], KEY_REF, da, LWA_COLORKEY | LWA_ALPHA)
            if not da:
                self.dust["canvas"].delete("all")

    def raise_(self):
        for w in self.wins + ([self.dust] if self.dust else []):
            if w["hwnd"]:
                user32.SetWindowPos(w["hwnd"], HWND_TOPMOST, 0, 0, 0, 0,
                                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)

    def _tick(self):
        self._job = None
        if not self.active:
            return
        for w in self.wins:
            c, tiles = w["canvas"], self.tiles
            for it in w["items"]:
                c.itemconfigure(it, image=tiles[random.randrange(self.FRAMES)])
        if self.dust_on and self.dust:
            self._draw_dust()
        self.on_frame()
        self._job = self.root.after(1000 // FILM_FPS, self._tick)

    def _draw_dust(self):
        c = self.dust["canvas"]
        _, _, w, h = self.dust["rect"]
        c.delete("all")
        # dust and hair: a speck most frames, sometimes two; mostly dark (dirt on the print), some light
        for _ in range(random.choice((0, 0, 1, 1, 1, 2))):
            x, y, r = random.uniform(0, w), random.uniform(0, h), random.uniform(1.5, 4.5)
            col = "#101010" if random.random() < 0.75 else "#f4f4f4"
            if random.random() < 0.12:                                   # a little hair
                pts = [x, y]
                for _ in range(4):
                    x += random.uniform(-14, 14)
                    y += random.uniform(4, 16)
                    pts += [x, y]
                c.create_line(*pts, fill=col, width=1.5, smooth=True)
            else:
                c.create_oval(x - r, y - r * random.uniform(0.6, 1.0), x + r, y + r, fill=col, outline="")
        # a vertical scratch that hangs around for a few frames, then wanders off
        if self._scratch is None and random.random() < 0.012:
            self._scratch = [random.uniform(w * 0.1, w * 0.9), random.randint(6, 30)]
        if self._scratch:
            sx = self._scratch[0] = self._scratch[0] + random.uniform(-2, 2)
            c.create_line(sx, 0, sx + random.uniform(-6, 6), h, fill="#d8d8d8", width=1)
            self._scratch[1] -= 1
            if self._scratch[1] <= 0:
                self._scratch = None

    def destroy(self):
        self.active = False
        for w in self.wins + ([self.dust] if self.dust else []):
            try:
                w["top"].destroy()
            except tk.TclError:
                pass


class ScreenFilter:
    """Thin wrapper over the Magnification API. Must stay on the thread that initialised it (Tk's)."""

    def __init__(self):
        self.ok = bool(mag.MagInitialize())
        self.current = list(IDENTITY)       # the look as chosen; `shape` may add film flicker on the way out
        self.shape = None

    def apply(self, m: list[float]) -> bool:
        if not self.ok:
            return False
        self.current = list(m)
        out = self.shape(m) if self.shape else m
        eff = MAGCOLOREFFECT()
        eff.transform[:] = out
        return bool(mag.MagSetFullscreenColorEffect(ctypes.byref(eff)))

    def close(self):
        if self.ok:
            self.apply(IDENTITY)
            mag.MagUninitialize()
            self.ok = False


# ───────────────────────────── helpers ─────────────────────────────

def foreground() -> tuple[int, str, str]:
    """(pid, exe name, title) of the window in front."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return 0, "", ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buf, 256)
    return pid.value, process_name(pid.value), buf.value


_exe_cache: dict[int, str] = {}


def process_name(pid: int) -> str:
    if pid in _exe_cache:
        return _exe_cache[pid]
    name = ""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if h:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                name = os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(h)
    if len(_exe_cache) > 256:
        _exe_cache.clear()
    _exe_cache[pid] = name
    return name


def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULTS))
    try:
        s.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    if s.get("mode") not in ("off", "auto", "always"):
        s["mode"] = "auto"
    if s.get("last_on") not in ("auto", "always"):
        s["last_on"] = "auto"
    if s.get("look") not in LOOKS:
        s["look"] = "gray"
    s["strength"] = min(1.0, max(0.0, float(s.get("strength", 1.0))))
    s["games"] = [str(g).lower() for g in s.get("games", [])]
    s["grain"] = min(1.0, max(0.0, float(s.get("grain", 0.5))))
    return s


def save_settings(s: dict) -> None:
    try:
        tmp = CONFIG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
        os.replace(tmp, CONFIG_PATH)
    except OSError:
        pass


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


# ───────────────────────────── background threads ─────────────────────────────

class Watcher(threading.Thread):
    """One message loop for the hotkeys and the 'window in front changed' event; both just post to a queue."""
    KEYS = {
        "toggle": (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_G),
        "panel": (MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_G),
    }

    def __init__(self, q: "queue.Queue[str]"):
        super().__init__(daemon=True)
        self.q, self.tid, self.failed = q, 0, []
        self.ready = threading.Event()
        self._proc = WINEVENTPROC(lambda *a: self.q.put("fg"))

    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        names = list(self.KEYS)
        for i, name in enumerate(names, 1):
            if not user32.RegisterHotKey(None, i, *self.KEYS[name]):
                self.failed.append(name)
        hook = user32.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None, self._proc, 0, 0,
                                      WINEVENT_OUTOFCONTEXT)
        self.ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and 1 <= msg.wParam <= len(names):
                self.q.put(names[msg.wParam - 1])
        if hook:
            user32.UnhookWinEvent(hook)
        for i in range(1, len(names) + 1):
            user32.UnregisterHotKey(None, i)

    def stop(self):
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)


# ───────────────────────────── widgets ─────────────────────────────

class Slider(tk.Canvas):
    PAD, H = 12, 30

    def __init__(self, master, on_change):
        super().__init__(master, height=self.H, bg=BG, highlightthickness=0, cursor="hand2")
        self.on_change, self.value = on_change, 1.0
        self.bind("<Configure>", lambda e: self.draw())
        self.bind("<Button-1>", self._mouse)
        self.bind("<B1-Motion>", self._mouse)
        self.bind("<MouseWheel>", lambda e: self.on_change(self.value + (0.05 if e.delta > 0 else -0.05)))

    def _mouse(self, e):
        self.on_change((e.x - self.PAD) / max(self.winfo_width() - 2 * self.PAD, 1))

    def set(self, v: float):
        self.value = v
        self.draw()

    def draw(self):
        self.delete("all")
        w, cy = self.winfo_width(), self.H / 2
        x0, x1 = self.PAD, w - self.PAD
        x = x0 + (x1 - x0) * self.value
        self.create_line(x0, cy, x1, cy, fill=LINE, width=4, capstyle="round")
        self.create_line(x0, cy, x, cy, fill=ACCENT, width=4, capstyle="round")
        self.create_oval(x - 8, cy - 8, x + 8, cy + 8, fill=FG, outline="")


class Segmented(tk.Frame):
    """A row of word-buttons; the chosen one is lit."""

    def __init__(self, master, options: list[tuple[str, str]], on_pick):
        super().__init__(master, bg=BG)
        self.labels: dict[str, tk.Label] = {}
        for i, (key, text) in enumerate(options):
            b = tk.Label(self, text=text, bg=BG, fg=MUTE, font=("Segoe UI", 9), padx=11, pady=4,
                         highlightthickness=1, highlightbackground=LINE, cursor="hand2")
            b.pack(side="left", padx=(0 if i == 0 else 6, 0))
            b.bind("<Button-1>", lambda e, k=key: on_pick(k))
            self.labels[key] = b

    def set(self, key: str):
        for k, b in self.labels.items():
            on = k == key
            b.config(fg=BG if on else MUTE, bg=ACCENT if on else BG, highlightbackground=ACCENT if on else LINE)


# ───────────────────────────── app ─────────────────────────────

class Mono:
    def __init__(self, sock: socket.socket):
        self.sock = sock
        self.s = load_settings()
        if not CONFIG_PATH.exists():
            save_settings(self.s)
        if BACKGROUND:
            self.s["mode"] = "off"          # started by Truly: normal color until she asks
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

        self.filter = ScreenFilter()
        self.filter.shape = self._shape
        self.own_pid = os.getpid()
        self.gray = False                   # is the effect on right now
        self.why = ""
        self.preview_until = 0.0            # briefly show the look while you adjust it
        self._fade = None                   # (from, to, t0)
        self._capture_at = 0.0
        self._last_game = None              # (pid, exe) of the last game seen, for the panel
        self._flick = 1.0                   # projector flicker: current brightness multiplier
        self.film = Film(self.root, self._film_frame)
        self._build_panel()
        self.film.build(after_build=self._panel_on_top)

        self.q: "queue.Queue[str]" = queue.Queue()
        self.watch = Watcher(self.q)
        self.watch.start()
        self.watch.ready.wait(2)
        notes = []
        if not self.filter.ok:
            notes.append("Windows' color filter couldn't start, so Mono can't change the screen.")
        if self.watch.failed:
            notes.append("Hotkey in use by another app: " + ", ".join(self.watch.failed))
        if notes:
            self.hint.config(text="\n".join(notes), fg=WARN)
        threading.Thread(target=self._listen, daemon=True).start()

        self._evaluate()
        if not self.s["panel"] or BACKGROUND:
            self.root.withdraw()
        self.truly = self._truly_link()
        self.root.after(50, self._poll)
        self.root.after(1000, self._heartbeat)

    # -- panel ----------------------------------------------------------------------------------
    def _build_panel(self):
        r = self.root
        f = tk.Frame(r, bg=BG, padx=20, pady=16)
        f.pack(fill="both", expand=True)
        top = tk.Frame(f, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="M O N O", bg=BG, fg=MUTE, font=("Segoe UI", 9)).pack(side="left")
        self.dot = tk.Label(top, text="●", bg=BG, fg=ACCENT, font=("Segoe UI", 9))
        self.dot.pack(side="right")

        self.big = tk.Label(f, text="", bg=BG, fg=FG, font=("Segoe UI Light", 30))
        self.big.pack(anchor="w", pady=(6, 0))
        self.sub = tk.Label(f, text="", bg=BG, fg=MUTE, font=("Segoe UI", 9))
        self.sub.pack(anchor="w")

        self._section(f, "MODE")
        self.mode_seg = Segmented(f, [("off", "Off"), ("auto", "Auto"), ("always", "Always")], self.set_mode)
        self.mode_seg.pack(anchor="w")

        self._section(f, "LOOK")
        self.look_seg = Segmented(f, [(k, v[0]) for k, v in LOOKS.items()], self.set_look)
        self.look_seg.pack(anchor="w")
        self.slider = Slider(f, self.set_strength)
        self.slider.configure(width=280)
        self.slider.pack(fill="x", pady=(8, 0))
        self.strength_lbl = tk.Label(f, text="", bg=BG, fg=MUTE, font=("Segoe UI", 8))
        self.strength_lbl.pack(anchor="w")

        self._section(f, "1959 FILM  (while gray)")
        self.film_row = tk.Frame(f, bg=BG)
        self.film_row.pack(anchor="w")
        self.film_btns = {}
        for i, (key, text) in enumerate((("film", "Film"), ("flicker", "Flicker"), ("dust", "Dust & scratches"))):
            b = tk.Label(self.film_row, text=text, bg=BG, fg=MUTE, font=("Segoe UI", 9), padx=11, pady=4,
                         highlightthickness=1, highlightbackground=LINE, cursor="hand2")
            b.pack(side="left", padx=(0 if i == 0 else 6, 0))
            b.bind("<Button-1>", lambda e, k=key: self.toggle_film(k))
            self.film_btns[key] = b
        self.grain_slider = Slider(f, self.set_grain)
        self.grain_slider.configure(width=280)
        self.grain_slider.pack(fill="x", pady=(8, 0))
        self.grain_lbl = tk.Label(f, text="", bg=BG, fg=MUTE, font=("Segoe UI", 8))
        self.grain_lbl.pack(anchor="w")

        self._section(f, "GAMES  (Auto turns gray while one is in front)")
        self.games_box = tk.Frame(f, bg=BG)
        self.games_box.pack(fill="x")
        self.add_btn = self._button(f, "+  Add the app in front", self.start_capture)
        self.add_btn.pack(anchor="w", pady=(6, 0))

        row = tk.Frame(f, bg=BG)
        row.pack(fill="x", pady=(16, 0))
        self._button(row, "Hide", self.hide_panel).pack(side="left")
        self._button(row, "Quit", self.quit).pack(side="right")

        self.hint = tk.Label(f, bg=BG, fg=MUTE, font=("Segoe UI", 8), justify="left",
                             text="Ctrl+Alt+G  off / on      Ctrl+Alt+Shift+G  show / hide panel")
        self.hint.pack(anchor="w", pady=(14, 0))

        self._draw_games()
        r.update_idletasks()
        pos = self.s.get("pos")
        if pos and self._on_screen(*pos):
            r.geometry(f"+{pos[0]}+{pos[1]}")
        else:
            r.geometry(f"+{r.winfo_screenwidth() - r.winfo_reqwidth() - 48}+48")
        r.bind("<Configure>", lambda e: self._remember_pos() if e.widget is r else None)
        r.bind("<Escape>", lambda e: self.hide_panel())

    def _section(self, master, text):
        tk.Label(master, text=text, bg=BG, fg=MUTE, font=("Segoe UI", 8)).pack(anchor="w", pady=(14, 5))

    def _button(self, master, text, cmd):
        b = tk.Label(master, text=text, bg=BG, fg=FG, font=("Segoe UI", 9), padx=12, pady=5,
                     highlightthickness=1, highlightbackground=LINE, cursor="hand2")
        b.bind("<Button-1>", lambda e: cmd())
        b.bind("<Enter>", lambda e: b.config(highlightbackground=MUTE))
        b.bind("<Leave>", lambda e: b.config(highlightbackground=LINE))
        return b

    def _draw_games(self):
        for w in self.games_box.winfo_children():
            w.destroy()
        entries = [("exe", g) for g in self.s["games"]] + [("title", t) for t in self.s.get("game_titles", [])]
        if not entries:
            tk.Label(self.games_box, text="none yet", bg=BG, fg=MUTE, font=("Segoe UI", 9)).pack(anchor="w")
        for kind, val in entries:
            row = tk.Frame(self.games_box, bg=BG)
            row.pack(fill="x")
            label = val if kind == "exe" else f"title contains “{val}”"
            tk.Label(row, text=label, bg=BG, fg=FG, font=("Consolas", 9)).pack(side="left")
            x = tk.Label(row, text="×", bg=BG, fg=MUTE, font=("Segoe UI", 10), cursor="hand2", padx=6)
            x.pack(side="right")
            x.bind("<Button-1>", lambda e, k=kind, v=val: self.remove_game(k, v))
            x.bind("<Enter>", lambda e, w=x: w.config(fg=FG))
            x.bind("<Leave>", lambda e, w=x: w.config(fg=MUTE))

    def _on_screen(self, x, y) -> bool:
        vx, vy = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        vw, vh = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
        return vx <= x < vx + vw - 40 and vy <= y < vy + vh - 40

    def _remember_pos(self):
        if self.root.state() == "normal":
            self.s["pos"] = [self.root.winfo_x(), self.root.winfo_y()]
            self._save_soon()

    def _refresh(self):
        self.mode_seg.set(self.s["mode"])
        self.look_seg.set(self.s["look"])
        self.slider.set(self.s["strength"])
        self.strength_lbl.config(text=f"strength {round(self.s['strength'] * 100)}%")
        film_on = self.s["film"]
        for k, b in self.film_btns.items():
            on = self.s[k] and (k == "film" or film_on)
            b.config(fg=BG if on else MUTE, bg=ACCENT if on else BG, highlightbackground=ACCENT if on else LINE)
        self.grain_slider.set(self.s["grain"])
        self.grain_lbl.config(text=f"grain {round(self.s['grain'] * 100)}%" if film_on else "film look off")
        look = LOOKS[self.s["look"]][0]
        if self.gray and film_on:
            look = {"gray": "1959", "noir": "Noir '59"}.get(self.s["look"], look)
        self.big.config(text=look if self.gray else "Color", fg=FG if self.gray else MUTE)
        self.dot.config(fg=ACCENT if self.gray else LINE)
        if self._capture_at:
            left = max(0, int(self._capture_at - time.monotonic() + 0.99))
            self.sub.config(text=f"switch to your game… adding it in {left} s", fg=WARN)
        else:
            self.sub.config(text=self.why, fg=MUTE)

    # -- the decision -----------------------------------------------------------------------------
    def _is_game(self, exe: str, title: str) -> bool:
        if exe in self.s["games"]:
            return True
        if exe in BROWSERS or not title:
            return False
        t = title.lower()
        return any(x.lower() in t for x in self.s.get("game_titles", []) if x)

    def _evaluate(self):
        mode = self.s["mode"]
        if time.monotonic() < self.preview_until and mode != "off":
            want, self.why = True, "preview"
        elif mode == "off":
            want, self.why = False, "off"
        elif mode == "always":
            want, self.why = True, "always on"
        else:
            pid, exe, title = foreground()
            if pid == self.own_pid and self._last_game:
                want = False
                self.why = "auto · waiting for a game"
            else:
                want = self._is_game(exe, title)
                if want:
                    self._last_game = (pid, exe)
                self.why = f"auto · {exe} in front" if want else "auto · waiting for a game"
        target = blend(IDENTITY, LOOKS[self.s["look"]][1], self.s["strength"]) if want else IDENTITY
        self.gray = want and self.s["strength"] > 0.001
        was = self.film.active
        self.film.set(self.gray and self.s["film"], self.s["grain"] * GRAIN_MAX_ALPHA, self.s["dust"])
        self._fade_to(target)
        if was != self.film.active and not self._fade:
            self.filter.apply(self.filter.current)          # add / drop the film's contrast and flicker
        self._refresh()

    # -- film -----------------------------------------------------------------------------------------
    def _shape(self, m: list[float]) -> list[float]:
        """What actually goes to the screen: the chosen look, plus film adjustments while the film is on.
        The grain layer is blended over the screen, which flattens contrast a little; this wins it back."""
        if not self.film.active:
            return m
        a = self.film.alpha
        gain = self._flick if self.s["flicker"] else 1.0
        return contrast_gain(m, 1.0 / max(0.5, 1.0 - a), gain)

    def _film_frame(self):
        if self.s["flicker"]:
            # an uneven projector lamp: small wobble every frame, an occasional dip
            target = random.gauss(1.0, 0.012)
            if random.random() < 0.02:
                target = random.uniform(0.92, 0.96)
            self._flick = self._flick * 0.55 + target * 0.45
            if not self._fade:
                self.filter.apply(self.filter.current)

    def toggle_film(self, key: str):
        if key != "film" and not self.s["film"]:
            self.s["film"] = True
        else:
            self.s[key] = not self.s[key]
        self._flick = 1.0
        self._preview()
        self._evaluate()
        self.filter.apply(self.filter.current)
        self._save_soon()

    def set_grain(self, v: float):
        self.s["grain"] = round(min(1.0, max(0.0, v)), 3)
        self.s["film"] = True
        self._preview()
        self._evaluate()
        self._save_soon()

    def _panel_on_top(self):
        if self.s["panel"] and self.root.state() == "normal":
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

    # -- fade ---------------------------------------------------------------------------------------
    def _fade_to(self, target: list[float]):
        if self._fade and self._fade[1] == target:
            return
        if not self._fade and self.filter.current == target:
            return
        self._fade = (list(self.filter.current), target, time.perf_counter())
        self._fade_step()

    def _fade_step(self):
        if not self._fade:
            return
        a, b, t0 = self._fade
        t = min(1.0, (time.perf_counter() - t0) * 1000 / FADE_MS)
        self.filter.apply(blend(a, b, t * t * (3 - 2 * t)))
        if t < 1.0:
            self.root.after(16, self._fade_step)
        else:
            self._fade = None

    # -- actions --------------------------------------------------------------------------------------
    def set_mode(self, mode: str):
        self.s["mode"] = mode
        if mode != "off":
            self.s["last_on"] = mode
        self.preview_until = 0.0
        self._evaluate()
        self._save_soon()

    def toggle(self):
        self.set_mode("off" if self.s["mode"] != "off" else self.s.get("last_on", "auto"))

    def _preview(self):
        if self.s["mode"] == "auto":
            self.preview_until = time.monotonic() + 1.6     # let you see the look while choosing it

    def set_look(self, key: str):
        self.s["look"] = key
        self._preview()
        self._evaluate()
        self._save_soon()

    def set_strength(self, v: float):
        self.s["strength"] = round(min(1.0, max(0.0, v)), 3)
        self._preview()
        self._fade = None
        self._evaluate()
        if self._fade:                                       # dragging: follow the mouse, no lag
            self._fade = None
            target = blend(IDENTITY, LOOKS[self.s["look"]][1], self.s["strength"]) if self.gray else IDENTITY
            self.filter.apply(target)
        self._save_soon()

    def start_capture(self):
        self._capture_at = time.monotonic() + CAPTURE_S
        self._refresh()

    def _finish_capture(self):
        self._capture_at = 0.0
        pid, exe, title = foreground()
        if not exe or pid == self.own_pid:
            self.sub.config(text="nothing added: Mono was still in front", fg=WARN)
        elif exe in ("explorer.exe",) or exe in BROWSERS:
            self.sub.config(text=f"not adding {exe}: it isn't a game", fg=WARN)
        elif exe not in self.s["games"]:
            self.s["games"].append(exe)
            self._draw_games()
            self._save_soon()
        self._evaluate()
        if not self.s["panel"]:
            return
        self.show_panel()

    def remove_game(self, kind: str, val: str):
        key = "games" if kind == "exe" else "game_titles"
        if val in self.s.get(key, []):
            self.s[key].remove(val)
        self._draw_games()
        self._evaluate()
        self._save_soon()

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
        save_settings(self.s)
        self.truly.stop()
        self.film.destroy()
        self.filter.shape = None
        self.filter.close()                 # color back
        self.watch.stop()
        try:
            self.sock.close()
        except OSError:
            pass
        self.root.destroy()

    # -- Truly ----------------------------------------------------------------------------------------
    def _truly_link(self) -> tl.Link:
        A, Arg = tl.Action, tl.Arg
        looks = ", ".join(LOOKS)
        acts = [
            A("status", "Says Mono's mode, look, film settings and game list, and whether the screen is gray now.",
              "look", self._t_status, timeout_s=5),
            A("set_mode", "Sets Mono's mode: off (normal color), auto (gray only while one of Ian's games is in "
              "front) or always (gray all the time).", "change", self._t_mode,
              {"mode": Arg("text", True, "off, auto or always")}, timeout_s=5),
            A("set_look", f"Picks how the screen looks while gray ({looks}), and optionally how strong.",
              "change", self._t_look, {"look": Arg("text", True, f"one of: {looks}"),
                                       "strength": Arg("number", False, "0 to 100 percent (100 = full)")},
              timeout_s=5),
            A("set_film", "Turns the 1959 film look (grain, flicker, dust and scratches) on or off while gray.",
              "change", self._t_film, {"on": Arg("yes_no", True, "yes for the film look"),
                                       "grain": Arg("number", False, "grain amount, 0 to 100 percent"),
                                       "flicker": Arg("yes_no", False, "projector flicker on or off"),
                                       "dust": Arg("yes_no", False, "dust and scratches on or off")}, timeout_s=5),
            A("add_game", "Adds a game to the list that turns the screen gray in auto mode, by its program "
              "name or by words in its window title.", "make", self._t_add_game,
              {"exe": Arg("text", False, "the game's program name, e.g. marvel-win64-shipping.exe"),
               "title_contains": Arg("text", False, "words in the game's window title, e.g. Marvel Rivals")},
              timeout_s=5),
            A("remove_game", "Removes a game from Mono's list.", "remove", self._t_remove_game,
              {"game": Arg("text", True, "the program name or title words, as status lists them")}, timeout_s=5),
            A("show_panel", "Opens Mono's control panel on screen.", "make", self._t_panel, timeout_s=5),
        ]
        link = tl.Link("mono", "Mono",
                       "Turns Ian's screen black and white (or noir, sepia, cool) with Windows' own color "
                       "filter, always or only while a game is in front, with an optional 1959 film look.",
                       TRULY_PORT, acts, app_dir=APP_DIR,
                       start=sys.executable if getattr(sys, "frozen", False) else None,
                       start_wait_s=15, close_after_idle_s=0,     # Truly leaves Mono running: it holds the effect
                       truly_dir=str(self.s.get("truly_folder") or ""), on_quit=self._truly_quit)
        if link.install():
            link.serve()
        return link

    def _t_games(self) -> str:
        g = list(self.s["games"]) + [f"title contains \"{t}\"" for t in self.s.get("game_titles", [])]
        return ", ".join(g) if g else "none"

    def _t_now(self) -> str:
        mode = {"off": "Off (normal color)", "auto": "Auto (gray while a listed game is in front)",
                "always": "Always (gray all the time)"}[self.s["mode"]]
        film = "off"
        if self.s["film"]:
            film = (f"on, grain {round(self.s['grain'] * 100)}%, flicker {'on' if self.s['flicker'] else 'off'}, "
                    f"dust {'on' if self.s['dust'] else 'off'}")
        return (f"Mode: {mode}. Look: {LOOKS[self.s['look']][0]} at {round(self.s['strength'] * 100)}% strength. "
                f"Film look: {film}. The screen is {'gray' if self.gray else 'in color'} right now"
                f"{' (' + self.why + ')' if self.why else ''}.")

    def _t_status(self, a):
        return f"Mode {self.s['mode']}; screen {'gray' if self.gray else 'in color'}", \
            self._t_now() + f" Games: {self._t_games()}."

    def _t_mode(self, a):
        m = a["mode"].strip().lower()
        m = {"on": "always", "gray": "always", "normal": "off", "color": "off"}.get(m, m)
        if m not in ("off", "auto", "always"):
            raise tl.Failed("the mode should be off, auto or always")
        was = self.s["mode"]
        self.set_mode(m)
        return f"Mono mode: {m}", f"{self._t_now()} (It was {was}; Ctrl+Alt+G switches off and back.)"

    def _t_look(self, a):
        k = a["look"].strip().lower()
        k = {"grey": "gray", "black and white": "gray", "bw": "gray"}.get(k, k)
        if k not in LOOKS:
            raise tl.Failed(f"the look should be one of {', '.join(LOOKS)}")
        was = f"{LOOKS[self.s['look']][0]} at {round(self.s['strength'] * 100)}%"
        self.set_look(k)
        if a.get("strength") is not None:
            self.set_strength(min(100.0, max(0.0, a["strength"])) / 100)
        return f"Mono look: {LOOKS[k][0]}", f"{self._t_now()} (Before: {was}.)"

    def _t_film(self, a):
        self.s["film"] = bool(a["on"])
        if a.get("grain") is not None:
            self.s["grain"] = round(min(100.0, max(0.0, a["grain"])) / 100, 3)
        for k in ("flicker", "dust"):
            if a.get(k) is not None:
                self.s[k] = bool(a[k])
        self._flick = 1.0
        self._preview()
        self._evaluate()
        self.filter.apply(self.filter.current)
        self._save_soon()
        return f"Film look {'on' if self.s['film'] else 'off'}", self._t_now()

    def _t_add_game(self, a):
        exe, title = (a.get("exe") or "").strip().lower(), (a.get("title_contains") or "").strip()
        if not exe and not title:
            raise tl.Failed("give the game's program name (exe) or words from its window title (title_contains)")
        added = []
        if exe:
            if not exe.endswith(".exe"):
                exe += ".exe"
            if exe in BROWSERS or exe == "explorer.exe":
                raise tl.Failed(f"{exe} isn't a game, so Mono won't add it")
            if exe not in self.s["games"]:
                self.s["games"].append(exe)
                added.append(exe)
        if title:
            titles = self.s.setdefault("game_titles", [])
            if title.lower() not in (t.lower() for t in titles):
                titles.append(title)
                added.append(f"title contains \"{title}\"")
        self._draw_games()
        self._evaluate()
        self._save_soon()
        if not added:
            return "Already on the list", f"That game was already on Mono's list. Games: {self._t_games()}."
        return f"Added {', '.join(added)}", f"Added {', '.join(added)}. Games: {self._t_games()}. remove_game undoes it."

    def _t_remove_game(self, a):
        g = a["game"].strip()
        gl = g.lower()
        for kind, key in (("exe", "games"), ("title", "game_titles")):
            for v in list(self.s.get(key, [])):
                if v.lower() in (gl, gl + ".exe") or (kind == "title" and gl in v.lower()):
                    self.remove_game(kind, v)
                    back = f"exe \"{v}\"" if kind == "exe" else f"title_contains \"{v}\""
                    return f"Removed {v}", f"Removed {v} from Mono's games. Games now: {self._t_games()}. " \
                                           f"add_game with {back} puts it back."
        raise tl.Failed(f"'{g}' isn't on Mono's list (games: {self._t_games()})")

    def _t_panel(self, a):
        self.show_panel()
        return "Opened Mono's panel", "Mono's panel is open on screen (Ctrl+Alt+Shift+G hides it)."

    def _truly_quit(self, reason: str):
        if self.s["mode"] != "off":
            return False, f"Mono is staying open because its mode is {self.s['mode']} (set_mode off first to close it)."
        self.root.after(300, self.quit)
        return True, "Mono is closing."

    # -- loop -----------------------------------------------------------------------------------------
    def _poll(self):
        self.truly.pump()
        again = False
        while True:
            try:
                k = self.q.get_nowait()
            except queue.Empty:
                break
            if k == "fg":
                again = True
            elif k == "toggle":
                self.toggle()
            elif k == "panel":
                self.hide_panel() if self.s["panel"] else self.show_panel()
            elif k == "show":
                self.show_panel()
        if again:
            self._evaluate()
        if self._capture_at:
            if time.monotonic() >= self._capture_at:
                self._finish_capture()
            else:
                self._refresh()
        self.root.after(30, self._poll)

    def _heartbeat(self):
        """Safety net: re-check once a second (a missed event, a preview ending), and re-assert the effect,
        since Windows' own Color filters setting can overwrite it."""
        self._evaluate()
        if not self._fade:
            self.filter.apply(self.filter.current)
        if monitors() != self.film.rects:               # monitor plugged in / removed / rearranged
            self.film.build(after_build=self._panel_on_top)
        elif self.film.active:
            self.film.raise_()                          # other topmost windows can slip above the grain
            self._panel_on_top()
        self.root.after(1000, self._heartbeat)

    def _listen(self):
        while True:
            try:
                data, _ = self.sock.recvfrom(64)
            except OSError:
                return
            if data == b"show":
                self.q.put("show")

    _save_job = None

    def _save_soon(self):
        if self._save_job:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(600, lambda: save_settings(self.s))

    def run(self):
        try:
            self.root.mainloop()
        finally:
            self.filter.close()


def main():
    sock = claim_instance(poke=not BACKGROUND)
    if sock is None:
        return
    Mono(sock).run()


if __name__ == "__main__":
    main()
