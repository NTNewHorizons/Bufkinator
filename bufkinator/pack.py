"""The modpack on disk.

A mod in this pack is a JAR plus a record of where it came from, and the same
facts are kept in several files. Everything that changes them goes through
Pack, so they cannot drift apart:

  mods/*.jar                    the JAR itself, committed to the repository
  mods/<slug>.pw.toml           Packwiz metadata, always pinned
  packwiz-sources.json          source lock, read by the release scripts
  index.toml, pack.toml         Packwiz index and its hash
  server/client-only.txt        client mods, not synced to the server
  dev/package-release.py        RAW_MODS: JARs shipped without metadata
  server/packwiz-server.ignore  exceptions for raw mods the server needs
  docs/mod-credits.md, docs/pack-audit.md
"""
from bisect import bisect_left
from dataclasses import dataclass, field
import datetime
from fnmatch import fnmatchcase
import glob
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile

from .providers import file_brand, github_source, parse_release_url, slugify, split_asset

SOURCES = "packwiz-sources.json"
CLIENT_ONLY = "server/client-only.txt"
SERVER_IGNORE = "server/packwiz-server.ignore"
PACKAGE_RELEASE = "dev/package-release.py"
CREDITS = "docs/mod-credits.md"
AUDIT = "docs/pack-audit.md"
CHANGELOG = "MOD_UPDATE_CHANGELOG.md"
RAW_MODS = re.compile(r"^RAW_MODS = \((.*?)^\)", re.S | re.M)
PREFIXES = {"ntnh": "NTNH_", "gtnh": "GTNH_"}  # as in dev/package-release.py
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class PackError(Exception):
    pass


@dataclass
class Mod:
    slug: str
    path: str  # of the JAR, relative to the pack
    source: str  # ntnh, gtnh, github, modrinth, curseforge, direct or raw
    side: str
    license: str = ""
    metafile: str | None = None  # None for raw mods
    url: str = ""
    hold: str = ""
    problem: str = ""
    kind: str | None = None  # provider that lists its versions, None if there is none
    ref: str = ""  # project at that provider
    version_id: str = ""  # installed version at that provider

    @property
    def filename(self):
        return PurePosixPath(self.path).name

    @property
    def raw(self):
        return self.metafile is None

    @property
    def page(self):
        if self.kind == "github":
            return f"https://github.com/{self.ref}"
        if self.kind == "modrinth":
            return f"https://modrinth.com/mod/{self.ref}"
        if self.kind == "curseforge":
            return f"https://www.curseforge.com/projects/{self.ref}"
        return self.url


@dataclass
class Change:
    """A finished version change, for the changelog."""

    slug: str
    old: str
    new: str
    page: str = ""
    notes: list = field(default_factory=list)


@dataclass
class Problem:
    text: str
    fixable: bool = False


# --------------------------------------------------------------- helpers


def sha256(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def write_text(path, text):
    """Write through a temporary file, keeping the line endings the file already has."""
    path = Path(path)
    crlf = path.exists() and b"\r\n" in path.read_bytes()
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="\r\n" if crlf else "\n") as output:
        output.write(text)
    os.replace(temporary, path)


def toml_value(value):
    return str(value) if isinstance(value, int) else json.dumps(value)


def render_metafile(filename, side, url, digest, update):
    lines = [
        f"name = {toml_value(PurePosixPath(filename).stem)}",
        f"filename = {toml_value(filename)}",
        f"side = {toml_value(side)}",
        "pin = true",
        "",
        "[download]",
        'hash-format = "sha256"',
        f"hash = {toml_value(digest)}",
        f"url = {toml_value(url)}",
    ]
    for source, values in update.items():
        lines += ["", f"[update.{source}]", *(f"{key} = {toml_value(value)}" for key, value in values.items())]
    return "\n".join(lines) + "\n"


def origin(url, update):
    """(kind, ref, version id) of an installed file, or (None, "", "")."""
    if table := update.get("curseforge"):
        return "curseforge", str(table["project-id"]), str(table["file-id"])
    if table := update.get("modrinth"):
        return "modrinth", table["mod-id"], table["version"]
    if release := parse_release_url(url):
        return "github", release[0], release[1]
    return None, "", ""


def source_entry(path, metafile, side, url, digest, update):
    """The packwiz-sources.json object for a mod."""
    entry = {"path": path, "source": "direct", "url": url}
    if "curseforge" in update:
        entry["source"] = "curseforge"
        entry.update({key: update["curseforge"][key] for key in ("project-id", "file-id")})
    elif "modrinth" in update:
        entry["source"] = "modrinth"
        entry.update({key: update["modrinth"][key] for key in ("mod-id", "version")})
    entry.update({"sha256": digest, "side": side, "metafile": metafile})
    if entry["source"] == "direct" and (release := parse_release_url(url)):
        # Mods of the two teams always count as theirs: the CurseForge release
        # puts NTNH_ or GTNH_ in front of their JARs, going by this field.
        # Others count as direct if the version is not in the file name.
        source = github_source(release[0])
        if source in PREFIXES or split_asset(release[1], release[2]):
            entry.update({"source": source, "project": release[0]})
    return entry


def check_jar(path, name):
    if not name.lower().endswith(".jar") or re.search(r'[<>:"/\\|?*\x00-\x1f]', name):
        raise PackError(f"Not a usable JAR name: {name!r}")
    if not zipfile.is_zipfile(path):
        raise PackError(f"{name} is not a JAR (the link may lead to a web page)")


def table_cells(line):
    """Cells of a numbered docs table row, without the number. None for other lines."""
    if not re.match(r"\| \d+ \|", line):
        return None
    return [cell.strip() for cell in line.strip().strip("|").split(" | ")][1:]


# ------------------------------------------------------------------ Pack


class Pack:
    def __init__(self, root, log=print):
        self.root = Path(root).resolve()
        self.log = log
        for name in ("pack.toml", "index.toml", SOURCES):
            if not (self.root / name).is_file():
                raise PackError(f"{self.root} is not a supported modpack: {name} is missing")
        self.reload()

    def file(self, relative):
        return self.root / relative

    def read(self, relative):
        path = self.file(relative)
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def reload(self):
        try:
            self.info = tomllib.loads(self.read("pack.toml"))
            self.entries = json.loads(self.read(SOURCES))
        except ValueError as error:
            raise PackError(f"Cannot read the modpack: {error}") from None
        self.licenses = self._audit_licenses()
        self.mods = [self._mod(entry) for entry in self.entries]
        self.mods += [self._raw_mod(path) for path in self.raw_paths()]
        self._sort()
        self._stamp = self._stat()

    def _audit_licenses(self):
        licenses = {}
        for line in self.read(AUDIT).splitlines():
            cells = table_cells(line)
            if not cells or len(cells) < 3:
                continue
            path, license = cells[0], cells[2]
            licenses[path] = license
            brand = file_brand(PurePosixPath(path).name)
            if brand:
                licenses.setdefault(f"brand:{brand.lower()}", license)
        return licenses

    def _license(self, path):
        license = self.licenses.get(path)
        if license is None:
            brand = file_brand(PurePosixPath(path).name)
            if brand:
                license = self.licenses.get(f"brand:{brand.lower()}")
        return license or ""

    def _stat(self):
        """Changes when another program (git, an editor, Packwiz) changes the mod list."""
        stats = [self.file(name).stat() for name in (SOURCES, PACKAGE_RELEASE) if self.file(name).is_file()]
        return [(stat.st_mtime_ns, stat.st_size) for stat in stats]

    @property
    def changed_on_disk(self):
        return self._stat() != self._stamp

    def _sort(self):
        self.mods.sort(key=lambda mod: mod.slug.lower())

    def _metadata(self, metafile):
        """A parsed metafile, or {} if it does not exist."""
        if not self.file(metafile).is_file():
            return {}
        try:
            data = tomllib.loads(self.read(metafile))
            data["filename"], data["download"]["url"], data["download"]["hash"]
            return data
        except (ValueError, KeyError) as error:
            raise PackError(f"{metafile} is broken: {error}") from None

    def _mod(self, entry):
        problem = ""
        try:
            data = self._metadata(entry["metafile"])
            if not data:
                problem = "metadata missing"
        except PackError:
            data, problem = {}, "metadata broken"
        # The metafile is what Packwiz uses, so it wins when the two disagree.
        url = data["download"]["url"] if data else entry["url"]
        update = data.get("update") or {}
        if not update and url == entry["url"]:
            if "file-id" in entry:
                update = {"curseforge": entry}
            elif "mod-id" in entry:
                update = {"modrinth": entry}
        kind, ref, version_id = origin(url, update)
        if not self.file(entry["path"]).is_file():
            disabled = self.file(entry["path"] + ".disabled").is_file()
            problem = "disabled in launcher" if disabled else "JAR missing"
        elif url != entry["url"]:
            problem = "sources differ"
        hold = entry.get("hold")
        return Mod(
            slug=PurePosixPath(entry["metafile"]).name.removesuffix(".pw.toml"), path=entry["path"],
            source=entry["source"], side=data.get("side") or entry["side"], license=self._license(entry["path"]),
            metafile=entry["metafile"], url=url,
            hold=(hold if isinstance(hold, str) else "held") if hold else "", problem=problem,
            kind=kind, ref=ref, version_id=version_id,
        )

    def _raw_mod(self, path):
        name = PurePosixPath(path).name
        return Mod(
            slug=slugify(file_brand(name) or PurePosixPath(name).stem), path=path, source="raw",
            side="client" if self._client_patterns(path) else "both", license=self._license(path),
            problem="" if self.file(path).is_file() else "JAR missing",
        )

    def raw_paths(self):
        match = RAW_MODS.search(self.read(PACKAGE_RELEASE))
        return re.findall(r'"([^"]+)"', match[1]) if match else []

    def find(self, name):
        """Mods whose slug is name, else those whose slug, JAR or project contains it."""
        name = name.lower()
        if any(character in name for character in "*?"):
            return [mod for mod in self.mods if fnmatchcase(mod.slug.lower(), name)]
        return [mod for mod in self.mods if mod.slug.lower() == name] or [
            mod for mod in self.mods if any(name in text.lower() for text in (mod.slug, mod.filename, mod.ref))
        ]

    def entry(self, mod):
        return next(entry for entry in self.entries if entry["metafile"] == mod.metafile)

    def _guard(self):
        """Never write a mod list that was loaded before someone else changed it."""
        if self.changed_on_disk:
            raise PackError("The modpack was changed by another program. Reload it and try again.")

    def save(self):
        self._guard()
        write_text(self.file(SOURCES), json.dumps(self.entries, indent=2) + "\n")
        self._stamp = self._stat()

    # ------------------------------------------------------ JAR on disk

    def _swap(self, old, new=None, staged=None):
        """Replace the JAR at old with the staged file, at new. Returns (commit, undo).

        Without new, just take old away. This is the first step of every change
        because it is the one that fails while the game has the JAR open.
        """
        backups = []

        def restore():
            for original, backup in reversed(backups):
                os.replace(backup, original)

        def undo():
            if new:
                new.unlink(missing_ok=True)
            restore()

        def commit():
            for _, backup in backups:
                backup.unlink()

        paths = [old, old.with_name(old.name + ".disabled")] if old else []
        for path in dict.fromkeys([*paths, *([new] if new else [])]):
            if not path.exists():
                continue
            backup = path.with_name(path.name + ".old")
            try:
                os.replace(path, backup)
            except PermissionError:
                restore()
                raise PackError(f"{path.name} is in use. Close the game and try again.") from None
            backups.append((path, backup))
        if new:
            try:
                shutil.move(staged, new)
            except OSError as error:
                undo()
                raise PackError(f"Cannot write {new.name}: {error}") from None
        return commit, undo

    def _check_free(self, path, mod=None):
        for other in self.mods:
            if other.path.lower() == path.lower() and other is not mod:
                raise PackError(f"{path} already belongs to {other.slug}")

    # ------------------------------------------------------- operations

    def install(self, mod, version, staged):
        """Put a downloaded version in place of the installed one. Returns the new Mod."""
        check_jar(staged, version.filename)
        path = str(PurePosixPath(mod.path).with_name(version.filename))
        self._check_free(path, mod)
        old_metafile, metafile = self.file(mod.metafile), self._renamed_metafile(mod, version.filename)
        digest = sha256(staged)
        entry = self.entry(mod)
        entry_before = dict(entry)
        metafile_before = old_metafile.read_bytes() if old_metafile.exists() else None
        commit, undo = self._swap(self.file(mod.path), self.file(path), staged)
        try:
            write_text(old_metafile, render_metafile(version.filename, mod.side, version.url, digest, version.update))
            if metafile != mod.metafile:
                os.replace(old_metafile, self.file(metafile))
            fresh = source_entry(path, metafile, mod.side, version.url, digest, version.update)
            for key in [key for key in entry if key not in fresh and key != "hold"]:
                del entry[key]
            entry.update(fresh)
            self.save()
        except BaseException:
            undo()
            if metafile != mod.metafile:
                self.file(metafile).unlink(missing_ok=True)
            if metafile_before is None:
                old_metafile.unlink(missing_ok=True)
            else:
                old_metafile.write_bytes(metafile_before)
            entry.clear()
            entry.update(entry_before)
            raise
        commit()
        if metafile != mod.metafile:
            self.log(f"Renamed {mod.metafile} to {metafile}")
        new = self._mod(entry)
        self.mods[self.mods.index(mod)] = new
        if new.side == "client":
            self._add_client_only(path)
        return new

    def _renamed_metafile(self, mod, filename):
        """Follow a mod that renamed itself (fentlib became angellib).

        Metafiles deliberately named differently from their JAR keep their name.
        """
        old, new = file_brand(mod.filename), file_brand(filename)
        if not old or not new or slugify(old) != mod.slug.lower() or slugify(new) == slugify(old):
            return mod.metafile
        renamed = str(PurePosixPath(mod.metafile).with_name(slugify(new) + ".pw.toml"))
        return mod.metafile if self.file(renamed).exists() else renamed

    def add(self, version, staged, slug, side="both", credit=None):
        """Add a downloaded version as a new mod. Returns the Mod."""
        check_jar(staged, version.filename)
        slug = slugify(slug)
        path, metafile = f"mods/{version.filename}", f"mods/{slug}.pw.toml"
        if not slug:
            raise PackError("The mod needs a slug")
        if self.file(metafile).exists() or any(entry["metafile"] == metafile for entry in self.entries):
            raise PackError(f"{metafile} already exists. Pick another slug.")
        self._check_free(path)
        digest = sha256(staged)
        entry = source_entry(path, metafile, side, version.url, digest, version.update)
        commit, undo = self._swap(None, self.file(path), staged)
        try:
            write_text(self.file(metafile), render_metafile(version.filename, side, version.url, digest, version.update))
            self.entries.append(entry)
            self.save()
        except BaseException:
            undo()
            self.file(metafile).unlink(missing_ok=True)
            self.entries = [other for other in self.entries if other is not entry]
            raise
        commit()
        if side == "client":
            self._add_client_only(path)
        return self._added(self._mod(entry), credit)

    def add_raw(self, jar, side="both", credit=None):
        """Add a local JAR that is shipped as is, without Packwiz metadata."""
        self._guard()
        jar = Path(jar).resolve()
        check_jar(jar, jar.name)
        path = f"mods/{jar.name}"
        self._check_free(path)
        if jar != self.file(path):
            shutil.copyfile(jar, self.file(path))
        self._set_raw(None, path)
        if side == "client":
            self._add_client_only(path)
        mod = self._raw_mod(path)
        self._server_exception(mod)
        return self._added(mod, credit)

    def _added(self, mod, credit):
        self.mods.append(mod)
        self._sort()
        if credit:
            self._add_row(CREDITS, [credit[key] for key in ("name", "author", "url", "license", "license_url")], 0)
            self._add_row(AUDIT, [mod.path, credit["name"], credit["license"]], 1)
            self.licenses = self._audit_licenses()
            mod.license = self._license(mod.path)
        self.log(f"Added {mod.slug} ({mod.path})")
        if mod.source in PREFIXES:
            self.log(f"Listed as {mod.source}: {PREFIXES[mod.source]}{mod.filename} in the CurseForge release")
        return mod

    def replace_raw(self, mod, jar):
        """Swap a raw mod's JAR for another local file. Returns the new Mod."""
        jar = Path(jar).resolve()
        check_jar(jar, jar.name)
        path = str(PurePosixPath(mod.path).with_name(jar.name))
        self._check_free(path, mod)
        if jar == self.file(mod.path):
            raise PackError(f"{jar.name} is already installed")
        staged = self.file(path + ".new")
        try:
            shutil.copyfile(jar, staged)
            commit, undo = self._swap(self.file(mod.path), self.file(path), staged)
        finally:
            staged.unlink(missing_ok=True)
        try:
            if path != mod.path:
                self._set_raw(mod.path, path)
        except BaseException:
            undo()
            raise
        commit()
        if mod.side == "client":
            self._add_client_only(path)
        new = self._raw_mod(path)
        self.mods[self.mods.index(mod)] = new
        self._server_exception(new)
        self.log(f"Replaced {mod.path} with {path}")
        return new

    def remove(self, mod):
        commit, undo = self._swap(self.file(mod.path))
        entries = self.entries
        try:
            if mod.raw:
                self._set_raw(mod.path, None)
            else:
                self.entries = [entry for entry in entries if entry["metafile"] != mod.metafile]
                self.save()
                self.file(mod.metafile).unlink(missing_ok=True)
        except BaseException:
            self.entries = entries
            undo()
            raise
        commit()
        self.mods.remove(mod)
        self._drop_patterns(CLIENT_ONLY, mod.path)
        if mod.raw:
            self._drop_patterns(SERVER_IGNORE, mod.path, "!/")
        self._remove_rows(mod)
        self.licenses = self._audit_licenses()
        self.log(f"Removed {mod.slug} ({mod.path})")

    def set_hold(self, mod, reason):
        """Keep a mod out of updates. An empty reason releases it."""
        if mod.raw:
            raise PackError(f"{mod.slug} is a raw mod and is never updated automatically")
        self._guard()
        entry = self.entry(mod)
        entry.pop("hold", None)
        if reason:
            entry["hold"] = reason
        self.save()
        mod.hold = reason
        self.log(f"Held {mod.slug}: {reason}" if reason else f"Released {mod.slug}")

    def set_side(self, mod, side):
        if side not in ("both", "client"):
            raise PackError("Side must be both or client")
        if not mod.raw:
            self._guard()
            self.entry(mod)["side"] = side
            self.save()
            text = self.read(mod.metafile)
            write_text(self.file(mod.metafile), re.sub(r'(?m)^side = ".*"$', f'side = "{side}"', text, count=1))
        if side == "client":
            self._add_client_only(mod.path)
        else:
            self._drop_patterns(CLIENT_ONLY, mod.path)
            if left := self._client_patterns(mod.path):
                self.log(f"! {CLIENT_ONLY}: {left[0]} covers {mod.filename} and other mods, edit it by hand")
        mod.side = side
        if mod.raw:
            self._server_exception(mod)
        self.log(f"{mod.slug} is now {'client only' if side == 'client' else 'on both sides'}")

    # ------------------------------------------- lists other tools read

    def _client_patterns(self, path):
        return [line for line in self.read(CLIENT_ONLY).splitlines() if fnmatchcase(path, line)]

    def _add_line(self, relative, line, after):
        """Add a line after the last one starting with `after`."""
        lines = self.read(relative).splitlines()
        if not self.file(relative).is_file() or line in lines:
            return
        places = [index for index, text in enumerate(lines) if text.startswith(after)]
        lines.insert(places[-1] + 1 if places else len(lines), line)
        write_text(self.file(relative), "\n".join(lines) + "\n")
        self.log(f"{relative}: added {line}")

    def _add_client_only(self, path):
        if not self._client_patterns(path):
            self._add_line(CLIENT_ONLY, self._pattern(path, "*"), "mods/")

    def _others(self, path):
        return [mod.path for mod in self.mods if mod.path != path]

    def _pattern(self, path, wildcard):
        """A pattern that survives version changes, or the exact path if that is ambiguous."""
        folder, name = path.rsplit("/", 1)
        pattern = f"{folder}/{glob.escape(file_brand(name) or name)}{wildcard}.jar"
        if fnmatchcase(path, pattern) and not any(fnmatchcase(other, pattern) for other in self._others(path)):
            return pattern
        return glob.escape(path)

    def _drop_patterns(self, relative, path, prefix=""):
        """Remove the patterns that cover this JAR and no other mod."""
        kept, dropped = [], []
        for line in self.read(relative).splitlines():
            pattern = line.removeprefix(prefix)
            alone = line.startswith(prefix + "mods/") and fnmatchcase(path, pattern) and not any(
                fnmatchcase(other, pattern) for other in self._others(path)
            )
            (dropped if alone else kept).append(line)
        if dropped:
            write_text(self.file(relative), "\n".join(kept) + "\n")
            self.log(f"{relative}: removed {', '.join(dropped)}")

    def _server_exception(self, mod):
        """A raw mod needs an exception in the server's ignore file, unless it is client only."""
        if mod.side == "client":
            self._drop_patterns(SERVER_IGNORE, mod.path, "!/")
        elif not any(
            line.startswith("!/") and fnmatchcase(mod.path, line[2:]) for line in self.read(SERVER_IGNORE).splitlines()
        ):
            self._add_line(SERVER_IGNORE, "!/" + self._pattern(mod.path, "-*"), "!/mods/")

    def _set_raw(self, old, new):
        """Rewrite RAW_MODS in the release script: replace, append (old=None) or remove (new=None)."""
        self._guard()
        text = self.read(PACKAGE_RELEASE)
        match = RAW_MODS.search(text)
        if not match:
            raise PackError(f"RAW_MODS was not found in {PACKAGE_RELEASE}")
        paths = [new if path == old else path for path in self.raw_paths()]
        if old is None:
            paths.append(new)
        body = "".join(f'    "{path}",\n' for path in paths if path)
        write_text(self.file(PACKAGE_RELEASE), text[:match.start(1)] + "\n" + body + text[match.end(1):])
        self._stamp = self._stat()
        self.log(f"{PACKAGE_RELEASE}: updated RAW_MODS")

    # ------------------------------------------------------ docs tables

    def _write_table(self, relative, lines):
        number = 0
        for index, line in enumerate(lines):
            if table_cells(line):
                number += 1
                lines[index] = re.sub(r"^\| \d+ \|", f"| {number} |", line)
        write_text(self.file(relative), "\n".join(lines) + "\n")

    def _add_row(self, relative, cells, name_column):
        lines = self.read(relative).splitlines()
        rows = [(index, row) for index, line in enumerate(lines) if (row := table_cells(line))]
        if not rows:
            return
        cells = [cell.replace("|", "/").strip() or "N/A" for cell in cells]
        name = cells[name_column].casefold()
        if any(row[name_column].casefold() == name for _, row in rows):
            self.log(f"{relative}: already lists {cells[name_column]}")
            return
        place = next((index for index, row in rows if row[name_column].casefold() > name), rows[-1][0] + 1)
        lines.insert(place, "| 0 | " + " | ".join(cells) + " |")
        self._write_table(relative, lines)
        self.log(f"{relative}: added {cells[name_column]}")

    def _remove_rows(self, mod):
        """Drop a removed mod's docs rows. The audit has old JAR names, so match them by brand."""
        names = set()
        brand = (file_brand(mod.filename) or "").lower()

        def in_audit(cells):
            jar_brand = (file_brand(PurePosixPath(cells[0]).name) or "").lower()
            if cells[0] == mod.path or (brand and jar_brand == brand):
                names.add(cells[1].casefold())
                return True
            return False

        def in_credits(cells):
            return cells[0].casefold() in names or (mod.kind == "github" and cells[2].lower() == mod.page.lower())

        for relative, matches in ((AUDIT, in_audit), (CREDITS, in_credits)):
            lines = self.read(relative).splitlines()
            if not lines:
                continue
            kept = [line for line in lines if not ((cells := table_cells(line)) and matches(cells))]
            if len(kept) < len(lines):
                self._write_table(relative, kept)
                self.log(f"{relative}: removed {len(lines) - len(kept)} row(s)")
            else:
                self.log(f"! {relative}: no row found for {mod.slug}, check it by hand")

    # ---------------------------------------------------- Packwiz index

    def _metafiles(self):
        return sorted(
            path.relative_to(self.root).as_posix() for path in self.file("mods").rglob("*.pw.toml")
            if ".index" not in path.parts
        )

    def _index(self):
        """index.toml as (header, {file: block})."""
        head, *blocks = self.read("index.toml").split("[[files]]\n")
        files = {}
        for block in blocks:
            match = re.match(r'file = (".*")\n', block)
            if not match:
                raise PackError("index.toml has an unexpected layout. Run a full packwiz refresh.")
            files[json.loads(match[1])] = block.strip()
        return head.strip(), files

    def _stale_index(self, files):
        """{metafile: correct block, or None if it should go} for the mods index.toml has wrong."""
        wanted = {
            name: f'file = {json.dumps(name, ensure_ascii=False)}\nhash = "{sha256(self.file(name))}"\nmetafile = true'
            for name in self._metafiles()
        }
        stale = {name: block for name, block in wanted.items() if files.get(name) != block}
        stale.update({
            name: None for name in files
            if name.startswith("mods/") and name.endswith(".pw.toml") and name not in wanted
        })
        return stale

    def sync_index(self):
        """Bring the mods in index.toml up to date, and the index hash in pack.toml.

        Only entries for mods/*.pw.toml are touched. A full `packwiz refresh`
        would also record every config file a launched game has rewritten.
        """
        head, files = self._index()
        if 'hash-format = "sha256"' not in head:
            raise PackError("index.toml does not use sha256. Run a full packwiz refresh.")
        if stale := self._stale_index(files):
            names = list(files)
            for name, block in stale.items():
                if block is None:
                    names.remove(name)
                    continue
                if name not in files:
                    names.insert(bisect_left(names, name), name)
                files[name] = block
            blocks = "\n\n".join(f"[[files]]\n{files[name]}" for name in names)
            write_text(self.file("index.toml"), f"{head}\n\n{blocks}\n")
        digest = sha256(self.file("index.toml"))
        text = self.read("pack.toml")
        fixed, count = re.subn(r'(\[index\][^\[]*?\nhash = ")[0-9a-f]*(")', rf"\g<1>{digest}\g<2>", text)
        if not count:
            raise PackError("pack.toml has no index hash. Run a full packwiz refresh.")
        if fixed != text:
            write_text(self.file("pack.toml"), fixed)

    def refresh(self):
        """Run a full `packwiz refresh`."""
        # The pack may carry packwiz for Windows and for Linux, but not for macOS.
        names = {"win32": ("packwiz.exe",), "linux": ("packwiz",)}.get(sys.platform, ())
        local = [str(self.file(name)) for name in names if self.file(name).is_file()]
        binary = os.environ.get("PACKWIZ_BIN") or (local[0] if local else shutil.which("packwiz"))
        if not binary:
            raise PackError("Packwiz was not found in the modpack folder or on PATH")
        try:
            result = subprocess.run(
                [binary, "refresh"], cwd=self.root, capture_output=True, text=True, errors="replace",
                stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
            )
        except OSError as error:
            raise PackError(f"Cannot run {binary}: {error}") from None
        output = (result.stdout + result.stderr).strip()
        if result.returncode:
            raise PackError(f"packwiz refresh failed: {output}")
        self.log("packwiz refresh finished")

    # ------------------------------------------------------------ check

    def check(self, fix=False):
        """Look for places where the files disagree. Returns the problems found.

        With fix, repair those that have one right answer, such as a JAR and
        metafile that agree while packwiz-sources.json has something else.
        """
        problems, changed = [], False

        def report(text, fixable=False):
            problems.append(Problem(text, fixable))
            return fix and fixable

        jars = {
            path.relative_to(self.root).as_posix(): sha256(path)
            for path in self.file("mods").rglob("*.jar") if ".index" not in path.parts
        }
        entries = {entry["metafile"]: entry for entry in self.entries}

        for metafile in self._metafiles():
            if metafile in entries:
                continue
            data = self._metadata(metafile)
            path = str(PurePosixPath(metafile).with_name(data["filename"]))
            good = jars.get(path) == data["download"]["hash"]
            if report(f"{metafile}: not in {SOURCES}" + ("" if good else ", and no JAR matches it"), good):
                self.entries.append(source_entry(
                    path, metafile, data.get("side", "both"), data["download"]["url"], jars[path], data.get("update") or {}
                ))
                changed = True

        for metafile, entry in entries.items():
            path, jar = entry["path"], jars.get(entry["path"])
            disabled = self.file(path + ".disabled").is_file()
            if not self.file(metafile).is_file():
                gone = jar is None and not disabled
                if report(f"{metafile}: in {SOURCES}, but the file{' and its JAR are' if gone else ' is'} gone", gone):
                    self.entries.remove(entry)
                    changed = True
                continue
            data = self._metadata(metafile)
            url, digest = data["download"]["url"], data["download"]["hash"]
            if jar is None:
                report(f"{path}: {'disabled in the launcher' if disabled else 'JAR is missing'}")
            elif jar != digest:
                report(f"{path}: does not match the hash in {metafile}")
            if PurePosixPath(path).name != data["filename"]:
                report(f"{metafile}: names {data['filename']}, but {SOURCES} has {path}")
            if not data.get("pin") and report(f"{metafile}: not pinned", True):
                text = re.sub(r"(?m)^pin = .*\n", "", self.read(metafile))
                write_text(self.file(metafile), re.sub(r"(?m)^(side = .*)$", r"\1\npin = true", text, count=1))
            fresh = source_entry(path, metafile, data.get("side", "both"), url, digest, data.get("update") or {})
            wrong = [key for key in ("url", "sha256", "side", "source", "project") if entry.get(key) != fresh.get(key)]
            if wrong and report(f"{metafile}: wrong {', '.join(wrong)} in {SOURCES}", jar == digest):
                hold = {"hold": entry["hold"]} if "hold" in entry else {}
                entry.clear()
                entry.update({**fresh, **hold})
                changed = True

        raw = self.raw_paths()
        for path in raw:
            if path not in jars:
                report(f"{path}: in RAW_MODS, but the file is missing")
        known = {entry["path"] for entry in self.entries} | {entry["path"] for entry in entries.values()} | set(raw)
        for path in self._not_ignored(sorted(set(jars) - known)):
            report(f"{path}: not managed by the pack")

        for mod in self.mods:
            if mod.raw or not self.file(mod.metafile).is_file() or not self.file(CLIENT_ONLY).is_file():
                continue
            listed = self._client_patterns(mod.path)
            if mod.side == "client" and not listed:
                if report(f"{mod.slug}: client only, but not in {CLIENT_ONLY}", True):
                    self._add_client_only(mod.path)
            elif mod.side != "client" and listed:
                report(f"{mod.slug}: side is {mod.side}, but {CLIENT_ONLY} has {listed[0]}")

        for name in self._stale_index(self._index()[1]):
            report(f"{name}: outdated in index.toml", True)
        if tomllib.loads(self.read("pack.toml")).get("index", {}).get("hash") != sha256(self.file("index.toml")):
            report("pack.toml: wrong hash for index.toml", True)
        if fix:
            if changed:
                self.save()
            self.sync_index()
            self.reload()
        return problems

    def _not_ignored(self, paths):
        """Leave out files git ignores: those are kept locally on purpose."""
        if not paths:
            return []
        try:
            result = subprocess.run(
                ["git", "check-ignore", "--stdin", "-z"], cwd=self.root, input="\0".join(paths).encode(),
                capture_output=True, creationflags=NO_WINDOW,
            )
        except OSError:
            return paths
        ignored = set(result.stdout.decode(errors="replace").split("\0"))
        return [path for path in paths if path not in ignored]

    # -------------------------------------------------------- changelog

    def write_changelog(self, changes):
        """Add a section to MOD_UPDATE_CHANGELOG.md, newest first."""
        title = "# Mod Update Changelog"
        lines = [title, "", f"## {datetime.date.today().isoformat()} · mods changed: {len(changes)}", ""]
        for change in sorted(changes, key=lambda change: change.slug.lower()):
            name = f"[{change.slug}]({change.page})" if change.page else change.slug
            lines += [f"### {name} `{change.old}` → `{change.new}`", ""]
            lines += [f"- {note}" for note in change.notes or ["No release notes."]] + [""]
        earlier = self.read(CHANGELOG).removeprefix(title).strip()
        write_text(self.file(CHANGELOG), "\n".join(lines) + (f"\n{earlier}\n" if earlier else ""))
