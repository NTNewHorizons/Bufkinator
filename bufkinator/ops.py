"""What the GUI and the CLI have in common: update checks and version changes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile
import urllib.parse

from . import providers
from .pack import Change, PackError
from .providers import RANK, ProviderError, Version, is_newer, newest


class Cancelled(Exception):
    pass


@dataclass
class Status:
    """Result of an update check."""

    state: str  # current, update, manual or error
    text: str = ""
    current: Version | None = None
    latest: Version | None = None
    versions: list = field(default_factory=list)


def versions_of(api, mod):
    """(versions, installed one or None), latest upload first."""
    if not mod.kind:
        raise PackError(f"{mod.slug} has no provider that lists its versions")
    versions = providers.list_versions(api, mod.kind, mod.ref, mod.url)
    same = [version for version in versions if version.id == mod.version_id]
    current = next((version for version in same if version.filename == mod.filename), same[0] if same else None)
    if not current:
        current = providers.get_version(api, mod.kind, mod.ref, mod.version_id)
        if current:
            versions = sorted([*versions, current], key=lambda version: version.date, reverse=True)
    return versions, current


def check(api, mod, prereleases=False):
    if mod.raw:
        return Status("manual", "raw mod")
    if not mod.kind:
        return Status("manual", "direct download")
    try:
        versions, current = versions_of(api, mod)
    except (ProviderError, KeyError, TypeError) as error:
        return Status("error", str(error))
    return evaluate(versions, current, prereleases)


def evaluate(versions, current, prereleases=False):
    """Status of a mod with version `current` installed."""
    if not current:
        return Status("manual", "installed version is gone upstream", versions=versions)
    allowed = RANK["alpha"] if prereleases else RANK.get(current.channel, 2)
    newer = [v for v in versions if v is not current and RANK.get(v.channel, 2) <= allowed and is_newer(v, current)]
    latest = newest([version for version in newer if version.tracked])
    if latest and latest.restricted:
        return Status("manual", f"{latest.label} must be downloaded by hand", current, latest, versions)
    if latest:
        return Status("update", "", current, latest, versions)
    return Status("current", "", current, None, versions)


def check_all(api, mods, prereleases=False, progress=lambda done, total: None, cancelled=lambda: False):
    """{slug: Status} for all mods, looking them up in parallel."""
    result = {}
    with ThreadPoolExecutor(8) as pool:
        jobs = {pool.submit(check, api, mod, prereleases): mod for mod in mods}
        for done, job in enumerate(as_completed(jobs), 1):
            result[jobs[job].slug] = job.result()
            progress(done, len(mods))
            if cancelled():
                pool.shutdown(wait=False, cancel_futures=True)
                raise Cancelled
    return result


def match_version(versions, text):
    """The version the user typed: an id, label or file name."""
    def names(version):
        return {version.id, version.label, version.filename, version.label.removeprefix("v")}

    found = [version for version in versions if text in names(version)]
    found = found or [version for version in versions if text.lower() in version.filename.lower()]
    if len(found) == 1:
        return found[0]
    if not found:
        raise PackError(f"No version {text!r}")
    raise PackError(f"{text!r} matches several files: " + ", ".join(version.filename for version in found[:8]))


def previous_version(versions, current):
    """The newest version older than the installed one."""
    if not current:
        raise PackError("The installed version is gone upstream. Pick a version yourself.")
    allowed = RANK.get(current.channel, 2)
    older = [v for v in versions if v is not current and v.tracked and is_newer(current, v)]
    found = newest([v for v in older if RANK.get(v.channel, 2) <= allowed]) or newest(older)
    if not found:
        raise PackError("There is no older version")
    return found


def direct_version(url):
    """A version for a plain download link."""
    parsed = urllib.parse.urlparse(url.strip())
    name = PurePosixPath(urllib.parse.unquote(parsed.path)).name
    if parsed.scheme != "https" or not parsed.netloc or not name.lower().endswith(".jar"):
        raise PackError("The link must start with https:// and lead to a .jar file")
    return Version(id=name, label=name[:-4], date="", channel="release", filename=name, url=url.strip(), notes="")


# ------------------------------------------------------------- changelog

_PULL = re.compile(r"^(?P<title>.+?) by @(?P<author>\S+) in (?P<url>https://github\.com/\S+/pull/(?P<number>\d+))$")
_NOISE = re.compile(
    r"(?i)^(?:\*\*)?full changelog|^automated release build|^no changelog supplied|"
    r"^(?:changelog|changes|what'?s changed)\s*:?$|^-{3,}$|"
    r"^(?:bump|update|upgrade)\b.*\b(?:dependenc(?:y|ies)|deps|gradle|buildscript)\b"
)


def note_lines(body):
    """Release notes as short lines, without GitHub's boilerplate."""
    lines, skipping = [], False
    for line in map(str.strip, re.sub(r"<!--.*?-->", "", body, flags=re.S).splitlines()):
        if heading := re.match(r"^#+\s*(.*?)\s*#*$", line):
            skipping = heading[1].lower().startswith("new contributors")
            continue
        line = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", line).strip()
        if pull := _PULL.match(line):
            if pull["author"].endswith("[bot]"):
                continue
            line = f"{pull['title']} ([#{pull['number']}]({pull['url']}))"
        if line and not skipping and not _NOISE.search(line):
            lines.append(line)
    return lines


def _change(api, mod, version, versions, current):
    """Describe a version change, with the notes of every release in between."""
    old = current.label if current else mod.filename.removesuffix(".jar")
    change = Change(mod.slug, old, version.label, version.page)
    if mod.kind == "github" and version.update.get("github") and current:
        change.page = f"https://github.com/{mod.ref}/compare/{urllib.parse.quote(current.id)}...{urllib.parse.quote(version.id)}"
    if current and is_newer(version, current):
        between = [v for v in versions if v.tracked and is_newer(v, current) and not is_newer(v, version)]
        for release in reversed(between or [version]):
            try:
                lines = note_lines(providers.notes(api, release))
            except ProviderError:
                lines = [f"Could not load the notes of {release.label}."]
            change.notes += [line for line in lines if line not in change.notes]
    elif current and version is not current:
        change.notes = ["Downgraded."]
    return change


# -------------------------------------------------------------- changing


def install_many(api, pack, picks, progress=lambda done, total: None, cancelled=lambda: False):
    """Install [(mod, version, Status or None)]. Returns (changes, {slug: error}).

    Everything is downloaded and verified first. A mod that fails is left as
    it was and does not stop the others.
    """
    changes, errors, staged = [], {}, {}
    folder = Path(tempfile.mkdtemp(prefix="bufkinator-"))
    try:
        with ThreadPoolExecutor(4) as pool:
            jobs = {
                pool.submit(api.download, version, folder / f"{index}.jar", cancelled): (index, mod)
                for index, (mod, version, _) in enumerate(picks)
            }
            for done, job in enumerate(as_completed(jobs), 1):
                index, mod = jobs[job]
                try:
                    job.result()
                    staged[index] = folder / f"{index}.jar"
                except (ProviderError, OSError) as error:
                    errors[mod.slug] = str(error)
                progress(done, len(picks))
        if cancelled():
            raise Cancelled
        try:
            for index, (mod, version, status) in enumerate(picks):
                if index not in staged:
                    continue
                try:
                    pack.install(mod, version, staged[index])
                except (PackError, OSError) as error:
                    errors[mod.slug] = str(error)
                    continue
                current = status.current if status else None
                pack.log(f"{mod.slug}: {current.label if current else mod.filename} -> {version.label}")
                if version is not current:
                    changes.append(_change(api, mod, version, status.versions if status else [], current))
        finally:
            pack.sync_index()
            if changes:
                pack.write_changelog(changes)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for slug, error in errors.items():
        pack.log(f"! {slug}: {error}")
    return changes, errors


def add(api, pack, version, slug, side, credit=None, cancelled=lambda: False):
    """Download a version and add it to the pack as a new mod."""
    folder = Path(tempfile.mkdtemp(prefix="bufkinator-"))
    try:
        pack.log(f"Downloading {version.filename}")
        api.download(version, folder / "mod.jar", cancelled)
        if cancelled():
            raise Cancelled
        mod = pack.add(version, folder / "mod.jar", slug, side, credit)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    pack.sync_index()
    return mod


def remove(pack, mods):
    try:
        for mod in mods:
            pack.remove(mod)
    finally:
        pack.sync_index()


def set_side(pack, mods, side):
    try:
        for mod in mods:
            pack.set_side(mod, side)
    finally:
        pack.sync_index()


def installed(pack, project):
    """Mods in the pack that come from this project."""
    return [mod for mod in pack.mods if mod.kind == project.kind and mod.ref.lower() == project.ref.lower()]


def missing_dependencies(api, pack, project, version):
    """Names of required projects that do not seem to be in the pack."""
    def squash(text):
        return providers.slugify(text).replace("-", "")

    present = [squash(text) for mod in pack.mods for text in (mod.slug, mod.filename)]
    missing = []
    for ref in version.dependencies:
        if any(mod.kind == project.kind and mod.ref == ref for mod in pack.mods):
            continue
        try:
            needed = providers.get_project(api, project.kind, ref)
        except ProviderError:
            missing.append(ref)
            continue
        names = {squash(needed.name), squash(needed.slug)}
        if not any(name and name in text for name in names for text in present):
            missing.append(needed.name)
    return missing
