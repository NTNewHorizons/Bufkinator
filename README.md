# Bufkinator

Add, update, downgrade and remove mods in the NTNH modpack, from a window or the command line.

## Install

Get one of these from the [releases](https://github.com/NTNewHorizons/Bufkinator/releases):

- **`Bufkinator-VERSION-setup.exe`** installs it for your user, without admin rights: Start menu entry, `bufkinator` in the terminal, and an uninstaller.
- **`Bufkinator-VERSION-portable.exe`** is a single file that runs from anywhere.

Both are the same program. Double-click it for the window, or run it in a terminal with a command. They are not signed, so Windows SmartScreen may warn about them the first time.

To run it from source you need Python 3.11 or newer with tkinter (included in the Windows installer), and nothing else: double-click `Bufkinator.pyw`, or use `python -m bufkinator` in place of `bufkinator`.

The window asks for the modpack folder (the one with `pack.toml`) once and remembers it. The command line uses, in this order: `--pack FOLDER`, the `BUFKINATOR_PACK` variable, the current folder, the remembered folder.

GitHub allows few requests without a login. Run `gh auth login` once, or set `GITHUB_TOKEN`.

## Commands

| Command | What it does |
| --- | --- |
| `list [MOD...]` | List mods |
| `outdated [MOD...]` | Look for updates, change nothing |
| `update MOD...` / `update --all` | Install updates |
| `update MOD --to VERSION` | Install exactly this version |
| `update MOD --url LINK` | New file for a direct download |
| `versions MOD` | List versions |
| `downgrade MOD [VERSION] [--hold REASON]` | Go back to the previous or a given version |
| `search TEXT` | Search NTNH and GTNH GitHub, Modrinth and CurseForge |
| `add LINK [--version V] [--side client] [--slug NAME]` | Add a mod from a link or a local JAR |
| `add FILE.jar --raw` | Add a JAR that has no download source |
| `replace MOD FILE.jar` | New JAR for a raw mod |
| `remove MOD...` | Remove mods |
| `hold MOD [REASON]` / `unhold MOD...` | Keep a mod out of updates, or release it |
| `side MOD client\|both` | Set whether a mod is client only |
| `check [--fix]` | Check that all files agree. Exits with 1 if they do not |
| `refresh` | Full `packwiz refresh` |
| `pack [FOLDER]` | Show or save the modpack folder |

`MOD` is a slug, a part of a name, or a pattern such as `modular*`. Commands that change mods ask first; `-y` skips that.

## What it changes

| File | When |
| --- | --- |
| `mods/*.jar`, `mods/*.pw.toml`, `packwiz-sources.json` | Always. New metadata is pinned |
| `index.toml`, `pack.toml` | Always, but only the entries of mods |
| `server/client-only.txt` | Client-only mods |
| `dev/package-release.py` (`RAW_MODS`), `server/packwiz-server.ignore` | Raw mods |
| `docs/mod-credits.md`, `docs/pack-audit.md` | Adding and removing |
| `MOD_UPDATE_CHANGELOG.md` | Version changes, newest on top |

It never commits anything, and never touches configs or scripts. Review with `git diff`.

Good to know:

- **No `packwiz refresh` needed.** A full refresh also records config files that a launched game has rewritten, so the index is edited directly, for mods only.
- **The newest version is chosen by number, not date**, so a backport to an older line is not an update. Labels without a number, such as commit hashes, are compared by date.
- **Files are checked before they are installed**, against the hashes the provider lists. A mod that fails stays as it was.
- **Close the game first.** Windows does not let anyone replace a JAR that is in use.
- **If metadata and `packwiz-sources.json` disagree**, the metadata counts. `check --fix` repairs the other file.

## Code

| File | Contents |
| --- | --- |
| `bufkinator/providers.py` | GitHub, Modrinth and CurseForge |
| `bufkinator/pack.py` | The modpack's files |
| `bufkinator/ops.py` | Update checks and version changes, shared by both front ends |
| `bufkinator/cli.py`, `bufkinator/gui.py` | The front ends |
| `packaging/` | The exe (PyInstaller) and its installer (Inno Setup) |

Tests: `python -m unittest`

Every push builds both exe files; they are attached to the run in the Actions tab. To release, raise `__version__` in `bufkinator/__init__.py`, push, and run the **Release** workflow by hand.
