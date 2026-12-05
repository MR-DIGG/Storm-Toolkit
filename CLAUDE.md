# Storm Toolkit — notes for Claude Code

Ian's three helper apps for Windows, launched from Storm's Hive (repo MR-DIGG/Storm-Desktop):
`Dusk/` (screen dimmer), `Mono/` (black-and-white + film grain), `Ward/` (blocks new windows).
Each is one stdlib-only Python file (Tkinter + ctypes) with its icon (`.png`, SVG source) and a `.bat` launcher.
Each app's README is the user-facing manual; keep it up to date when controls change.

- `truly_link.py` (repo root) connects each app to Truly, Ian's offline assistant: it writes
  `<Truly>/connections/<app>/truly-connection.toml` (random secret, made on first run) and serves 127.0.0.1
  (Storm 47650, Dusk 47651, Ward 47652, Mono 47653). Identical copy in MR-DIGG/Storm-Desktop; change both together.
  Each app's commands are in its `_truly_link()` / `_t_*` methods; keep effects honest and the README tables current.
  Changing a command list rewrites the .toml, which switches that connection off until Ian approves it again.
  `--truly-background` = started by Truly: no panel, effect off until asked. The build passes `--paths` so
  PyInstaller finds it.
- Settings live next to the script or exe (`APP_DIR`): `dusk.json`, `mono.json`, `ward.json`, `ward.log`.
  These are personal and gitignored. Never commit them.
- Single-instance via localhost UDP ports: Dusk 47641, Ward 47642, Mono 47643.
- Ward trusts windows titled `Storm Hive`, `Storm Desktop`, `Dusk`, `Mono`, `Ward`; keep window titles stable.
- `.github/workflows/build.yml` builds Dusk.exe, Mono.exe and Ward.exe with PyInstaller (icon bundled via
  `--add-data`, found through `sys._MEIPASS`) on every push to `main`, smoke-tests that each starts and stays
  running, and publishes all three as release `build-<n>` marked latest.
- Ian runs the exes from `C:\Users\iguth\Documents\Claude\Projects\Storm Toolkit` and doesn't use git.
- Quick check without launching: `python -m py_compile Dusk/dusk.py Mono/mono.py Ward/ward.py`
