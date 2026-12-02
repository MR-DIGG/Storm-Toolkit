# Ward — no new windows

While Ward is **armed**, the windows that are already open stay open, and any **new** window is closed the
moment it appears and written to `ward.log`. Popups, launchers, update nags, a stray click on a Storm hexagon:
nothing new gets onto the screen.

Arming takes a snapshot: whatever is open at that moment is allowed. So the routine is **disarm → open what you
want → arm**.

## Run it

The ready-made **`Ward.exe`** (built by GitHub, see the main README) needs nothing installed: double-click it,
or click the **Ward** hexagon in Storm. It keeps `ward.json` and `ward.log` next to itself.

To run from source instead, double-click **`Ward.bat`** (Python 3.9+, nothing else).
Ward arms itself on start-up (set `"armed": false` in `ward.json` to start disarmed).

## Controls

| | |
|---|---|
| **Arm / Disarm** | Turn blocking on or off. Arming re-snapshots what's open. |
| **Log** | Opens `ward.log` in Notepad (Ward lets its own Notepad through). |
| **Hide** | Tucks the panel away; Ward keeps guarding. |
| **Quit** | Stops Ward. |

| Keys | Does |
|---|---|
| **Ctrl+Alt+W** | arm / disarm |
| **Ctrl+Alt+Shift+W** | show / hide the panel |

The panel lists the last few blocked windows; `ward.log` has all of them:

```
2026-10-29 20:14:03  armed    (212 windows allowed)
2026-10-29 20:15:41  closed   notepad.exe              Untitled - Notepad
2026-10-29 20:16:10  closed   chrome.exe               New Tab - Google Chrome
2026-10-29 20:17:55  closed   setup.exe                Installer
2026-10-29 20:17:56  ended    setup.exe                Installer
```

## What counts as a new window

Real app windows: anything with a title bar, a title, or a taskbar button. Ward leaves alone:

- **The Windows shell**: Start, Alt+Tab, the taskbar, menus, drop-downs, tooltips, notifications, the touch keyboard.
- **Ward, Storm, Dusk and Mono** (any program that owns a window titled `Storm Hive`, `Storm Desktop`, `Dusk`, `Mono` or `Ward`).
- **Task Manager**, so you can always get out of trouble. Add others to `"allow"` in `ward.json`.
- **Dialogs of windows that were already open**: Save As, Open, "are you sure?" prompts. Set
  `"allow_dialogs": false` to block those too.

## When a window won't close

Ward asks politely first (the same as clicking ✕). If the window is still there 0.8 s later:

- `"stubborn": "auto"` *(default)*: if that program has no other windows (a freshly launched app), Ward **ends the
  program** (`ended` in the log). If it does have other windows (say a second Chrome window), Ward only **hides**
  the new one (`hidden`), so the rest of the program keeps running. Explorer and system processes are never ended.
- `"hide"`: always just hide it.
- `"none"`: ask once and leave it at that.

## Limits

- Ward can't see programs running as Administrator unless Ward itself is started as Administrator.
- UAC prompts and Ctrl+Alt+Del live on a secure desktop and are never touched.
- A window that's open-but-hidden when you arm (a tray app's main window) counts as already open, so it can still
  appear later.

## Files

```
Ward/
├── Ward.bat      launcher
├── ward.py       the whole program
├── ward.png      icon (window + Storm); ward.svg is its source
├── ward.json     settings (written on first run)
└── ward.log      every blocked window (rolls over to ward.log.1 at 1 MB)
```
