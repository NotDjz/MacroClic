# MacroClic

**Website:** https://notdjz.github.io/MacroClic/

Press one key or mouse button to make Windows repeat, or hold down, another one for you. Built for games: the trigger works while the game has focus, and the game never sees it.

![MacroClic](docs/screenshot.png)

## Download

Get `MacroClic.exe` from the [latest release](../../releases/latest). It is a single file, with nothing to install.

Or take `MacroClic-<version>-x64.msi` from the same release and double-click it: it installs for your account only (no admin prompt) into `%LOCALAPPDATA%\Programs\MacroClic` and adds MacroClic to the Start Menu. Uninstall it from Settings > Apps; your settings stay.

Windows SmartScreen or your antivirus may warn about it, because the exe is unsigned and it reads and sends input. The source is all here, and you can [build it yourself](#build-from-source).

## Use

1. Click the first key, then press the key or mouse button that will start and stop the macro. Left click can't be used here, since every click would then be swallowed.
2. Click the second key, then press what the macro should send: a key, or a left, right, middle or side mouse button.
3. Choose **Repeat** and set how often to press, in seconds, or **Hold** to keep it held down. In Repeat, tick **Anti-detection** to vary each wait at random by up to the percentage you set, either way: 1 s at 50 % presses about every 0.5 to 1.5 s.
4. Press your trigger anywhere to start, and press it again to stop.

**Advanced tab: chain several inputs.** The trigger runs whichever tab is open. In **Advanced**, list up to 6 steps: each one is a key or mouse button (not the trigger), pressed briefly, then a wait in seconds before the next step. After the last step the scenario starts over, until you press the trigger again. For example, Space then wait 0.5 s, Left click then wait 1 s: jump, then shoot, about every 1.5 s. Click a step's key to change it, ✕ to remove it. If you later pick a step's key as the trigger, that step is skipped. This tab has its own **Anti-detection**, applied to every wait. Tabs and steps are locked while it runs.

Press Esc while choosing a key to cancel. Settings are saved in `%APPDATA%\MacroClic\config.json`.

**Games running as administrator:** Windows blocks input from a normal program to an elevated one. Right-click `MacroClic.exe` and choose *Run as administrator*.

## How it works

- Keys are sent as hardware scan codes, and clicks as raw mouse events, through `SendInput`. Games reading DirectInput or Raw Input see them like real input.
- Low-level keyboard and mouse hooks catch the trigger and swallow it. They ignore injected events, so the macro can't trigger itself.
- Nothing is left pressed: every press is paired with its release, and everything is released on exit and on the next start.

## Build from source

Python 3.13 on Windows:

```
pip install -r requirements.txt pyinstaller
python macroclic.py
python test_macroclic.py
python -m PyInstaller --onefile --windowed --name MacroClic --icon macroclic.ico --add-data "macroclic.ico;." --collect-data sv_ttk macroclic.py
```

Pushing a `v*` tag builds the exe on GitHub Actions and publishes it as a release.

### Installer

`pwsh ./build-msi.ps1` builds the exe, then `dist\MacroClic-<version>-x64.msi` with [WiX 7](https://wixtoolset.org) (`dotnet tool install -g wix`). The release workflow does not build it: attach it to the release by hand (`gh release upload v<version> dist\MacroClic-<version>-x64.msi`).

## License

MIT
