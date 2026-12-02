# Dusk — a full-screen dimmer

Dusk lays a black, see-through veil over every monitor and lets you choose how dark it is. Everything
underneath keeps working: clicks, typing, scrolling and video all go straight through the veil. Use it to take
the edge off a bright screen at night, beyond what the monitor's own brightness goes down to.

## Run it

The ready-made **`Dusk.exe`** (built by GitHub, see the main README) needs nothing installed: double-click it,
or click the **Dusk** hexagon in Storm. It keeps `dusk.json` next to itself.

To run from source instead, double-click **`Dusk.bat`**. It needs Python 3.9+ and nothing else (Tkinter ships with Python).

## Controls

| | |
|---|---|
| **Slider** | Drag, click or scroll on it to set the darkness (0–90 %). Scrolling anywhere on the panel works too. |
| **Turn off / Turn on** | Fades the veil out or back in, keeping your level. |
| **Hide** | Tucks the panel away; the dimmer keeps running. |
| **Quit** | Removes the veil and closes Dusk. |

Hotkeys work from anywhere, even while the panel is hidden:

| Keys | Does |
|---|---|
| **Ctrl+Alt+D** | on / off |
| **Ctrl+Alt+−** | darker (hold to keep going) |
| **Ctrl+Alt+=** | brighter |
| **Ctrl+Alt+Shift+D** | show / hide the panel |

Launching Dusk again while it's running just brings its panel back, so a hidden Dusk is never lost.

## Details

- **Never fully black.** The darkest setting is 90 %, so you can always see enough to turn it off. If anything goes
  wrong, quitting Dusk (or ending `pythonw.exe` in Task Manager) removes the veil instantly.
- **Every monitor.** There's one veil per monitor, sized in real pixels, so it fits scaled (125 %, 150 %) displays.
  Plugging in, unplugging or rearranging monitors is picked up within a few seconds.
- **Stays on top.** The veil re-asserts itself above the taskbar and Storm's Hive once a second. The panel always sits
  above the veil, so it's never dimmed.
- **Remembers.** Level, on/off, whether the panel was showing and where it was are saved in `dusk.json`, and
  restored the next time Dusk starts.
- **Limits.** Games running in *exclusive* fullscreen draw over everything, the veil included; borderless-window
  fullscreen is dimmed fine. Screenshots and screen recordings capture the veil, the same as anything else on screen.
- If a hotkey is already taken by another program, the panel says which one, and everything else keeps working.

## Files

```
Dusk/
├── Dusk.bat      launcher
├── dusk.py       the whole program
├── dusk.png      icon (window + Storm); dusk.svg is its source
└── dusk.json     your settings (created on first run)
```
