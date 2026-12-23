# Bufkinator

A simple tool to add, update, downgrade and remove mods in the NTNH modpack. It has a window and a command line.

Bufka2011 replacement minus the nerfs

(haha gtnh i stole your quote!!1!)

![Bufkinator with the NTNH modpack open](docs/screenshot.png)

## Install

Download from [releases](https://github.com/NTNewHorizons/Bufkinator/releases):

- **Windows:** `setup.exe` installs it and adds `bufkinator` to your terminal, `portable.exe` runs without installing
- **macOS:** open the `.dmg` and drag Bufkinator to Applications. It is not signed, so allow it once in System Settings > Privacy & Security
- **Debian, Ubuntu:** `sudo apt install ./bufkinator_*.deb`
- **Fedora:** `sudo dnf install ./bufkinator-*.rpm`
- **Other Linux:** make the `.AppImage` executable and run it

Or run `Bufkinator.pyw` from source with Python 3.11+.

On first start, pick the modpack folder (the one with `pack.toml`). If you have the GitHub CLI, run `gh auth login` once to avoid GitHub's request limit.

## Updates

Bufkinator looks for a new version when it starts and asks before installing it. Turn on automatic updates in **About** to skip the question. On macOS, and with the `.deb` and `.rpm` packages, it only tells you about new versions.

## Command line

Run `bufkinator` without a command to open the window.

```bash
bufkinator pack FOLDER            # set the modpack folder
bufkinator list                   # list mods
bufkinator outdated               # look for updates
bufkinator update angelica        # update one mod
bufkinator update --all           # update everything
bufkinator versions angelica      # list versions
bufkinator downgrade angelica     # go back one version
bufkinator update angelica --to 2.2.50
bufkinator hold angelica "2.2.60 crashes"   # skip it in updates
bufkinator unhold angelica
bufkinator search waila
bufkinator add LINK               # GitHub, Modrinth, CurseForge or direct link
bufkinator remove angelica
bufkinator check --fix            # find and repair mismatched files
bufkinator self-update            # update Bufkinator itself
```

`bufkinator --help` shows the rest.

## Development

Run the tests with `python -m unittest`. Every push builds the packages for all systems.

To release, raise the version in `bufkinator/__init__.py`, push, and run the **Release** workflow.
