# Storm Toolkit

Three small Windows tools that sit alongside [Storm](https://github.com/MR-DIGG/Storm-Desktop) and launch from its Hive:

| App | What it does |
|---|---|
| [**Dusk**](Dusk/README.md) | A see-through black veil over every monitor, to dim the screen past the monitor's own minimum. |
| [**Mono**](Mono/README.md) | Black-and-white screen with an optional 1959 film look (grain, flicker, dust), automatically while a game is in front. |
| [**Ward**](Ward/README.md) | Blocks new windows: while armed, anything that opens after you arm it is closed and logged. |

Each one is a single Python file using only the standard library (Tkinter + ctypes), plus the shared
`truly_link.py`, which lets Truly (Ian's offline assistant) use their commands. Each app's README lists its commands.

## Getting the exes

Every change pushed to `main` builds **Dusk.exe**, **Mono.exe** and **Ward.exe** on GitHub, checks that each one
starts and keeps running and answers Truly's requests, and publishes them together as a new release (`build-<n>`, marked *Latest*).
Put the exes in one folder; each app keeps its own settings file next to itself
(`dusk.json`, `mono.json`, `ward.json` + `ward.log`), so they can share a folder.

## Run from source

Requires Windows and 64-bit Python 3.9 or newer. Double-click `Dusk\Dusk.bat`, `Mono\Mono.bat` or `Ward\Ward.bat`,
or run `pythonw dusk.py` etc. inside the app's folder.

To build an exe yourself:

```bat
python -m pip install pyinstaller pillow
cd Dusk
python -m PyInstaller --noconfirm --noconsole --onefile --name Dusk --paths .. --icon dusk.png --add-data "dusk.png;." dusk.py
```
