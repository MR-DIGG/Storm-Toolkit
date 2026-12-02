# Mono — black-and-white screen, 1959 film look

Mono turns the whole screen black and white while you play, and can lay a moving film grain, projector flicker,
dust and the odd scratch over it, like a late-'50s print.

- The **color** change uses Windows' own full-screen color filter, the one behind *Settings → Accessibility →
  Color filters*. The Windows compositor does it after the game has drawn each frame.
- The **film** layer is a see-through, click-through window over the screen, the same kind as Dusk's veil.
- Nothing touches the game: no injection, no hooks into its renderer. To anti-cheat it looks the same as having a
  Windows accessibility setting turned on, or Dusk running.

## Run it

The ready-made **`Mono.exe`** (built by GitHub, see the main README) needs nothing installed: double-click it,
or click the **Mono** hexagon in Storm. It keeps `mono.json` next to itself.

To run from source instead, double-click **`Mono.bat`**. It needs **64-bit** Python 3.9+ (Windows' color
filter doesn't work from 32-bit programs). Quitting Mono gives the screen its color back.

## Panel

| | |
|---|---|
| **Mode** | **Auto**: gray only while one of your games is the window in front, normal color as soon as you Alt+Tab out. **Always**: gray everywhere. **Off**. |
| **Look** | **Gray** (true black and white), **Noir** (harder contrast, crushed blacks), **Sepia**, **Cool** (blue-steel). The slider blends between full color (0 %) and the full look (100 %). |
| **1959 film** | **Film** turns the whole film layer on or off. **Flicker**: an uneven projector lamp. **Dust & scratches**: specks, the odd hair, and now and then a vertical scratch. The slider sets how heavy the grain is. |
| **Games** | What Auto watches for. Click **+ Add the app in front**, switch to the game within 5 seconds, and it's added. Click **×** to remove one. |

In Auto mode, changing the look or film settings shows a short preview, since the panel (not the game) is in front
while you click.

| Keys | Does |
|---|---|
| **Ctrl+Alt+G** | off / back on (works in game) |
| **Ctrl+Alt+Shift+G** | show / hide the panel |

## Marvel Rivals

It's already in the list two ways: by program name (`marvel-win64-shipping.exe`) and by any window whose title
contains "Marvel Rivals" (browsers don't count, so a YouTube tab won't trigger it). If Auto doesn't turn gray in
game, use **+ Add the app in front** while the game is running and it'll pick up the right program name.

If the grain or the gray drops out in game, set the game's display mode to **Borderless** / **Windowed
fullscreen**. True exclusive fullscreen skips the Windows compositor, and with it both layers.

## Details

- **Grain** is 8 random tiles of film-like noise, shuffled across the screen 24 times a second, so it never
  repeats. Blending a gray layer over the picture flattens contrast a little, so Mono raises contrast by the same
  amount underneath. Midtones come out exactly where they were; blacks lift slightly, like a faded print.
- **Cost:** the color filter is free (the compositor already touches every pixel). The grain is redrawn by Mono
  24 times a second, which uses a little CPU. If you see any FPS drop, lower the grain or turn **Film** off.
  Gray on its own costs nothing.
- **Every monitor** gets grain; dust and scratches only on the main one. Plugging monitors in or out is picked up
  within a second.
- **Screenshots and clips** (Game Bar, OBS, NVIDIA) record the gray and the grain too, the same as anything else on
  screen.
- If Windows' own Color filters setting is turned on, it and Mono fight over the same filter; Mono re-applies its
  own once a second. Leave the Windows one off while using Mono.
- Settings live in `mono.json` and are restored the next time Mono starts.

## Files

```
Mono/
├── Mono.bat      launcher
├── mono.py       the whole program
├── mono.png      icon (window + Storm); mono.svg is its source
└── mono.json     settings (written on first run)
```
