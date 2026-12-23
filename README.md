# Bufkinator

A simple tool to add, update, downgrade and remove mods in the NTNH modpack. It has a window and a command line.

Bufka2011 replacement minus the nerfs

(haha gtnh i stole your quote!!1!)

![Bufkinator with the NTNH modpack open](docs/screenshot.png)

## Install

Download from [releases](https://github.com/NTNewHorizons/Bufkinator/releases):

- **Windows:** `setup.exe` installs it and adds `bufkinator` to your terminal, `portable.exe` runs without installing
- **Debian, Ubuntu:** `sudo apt install ./bufkinator_*.deb`
- **Fedora:** `sudo dnf install ./bufkinator-*.rpm`
- **Other Linux:** make the `.AppImage` executable and run it

Or run `Bufkinator.pyw` from source with Python 3.11+.

On first start, pick the modpack folder (the one with `pack.toml`). If you have the GitHub CLI, run `gh auth login` once to avoid GitHub's request limit.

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
```

`bufkinator --help` shows the rest.

## Development

Run the tests with `python -m unittest`. Every push builds the Windows and Linux packages.

To release, raise the version in `bufkinator/__init__.py`, push, and run the **Release** workflow.
