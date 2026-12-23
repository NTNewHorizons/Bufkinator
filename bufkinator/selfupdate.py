"""Updating Bufkinator itself from its GitHub releases.

An update takes the place of the running program, which then starts it with
relaunch() and quits.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

from . import __version__
from .providers import GITHUB, NotFound, ProviderError, Version

REPOSITORY = "NTNewHorizons/Bufkinator"
PAGE = f"https://github.com/{REPOSITORY}/releases/latest"
# How the release file for each kind of copy ends.
ASSETS = {
    "setup": "-setup.exe", "portable": "-portable.exe", "appimage": "-x86_64.AppImage",
    "package": "_amd64.deb", "mac": "-macos.dmg",
}
INSTALLABLE = ("setup", "portable", "appimage")
UPDATED_FROM = "BUFKINATOR_UPDATED_FROM"  # set for the version that relaunch() starts
_lock = threading.Lock()


class UpdateError(Exception):
    pass


def program():
    """The file to replace."""
    return Path(os.environ["APPIMAGE"] if kind() == "appimage" else sys.executable)


def kind():
    """How this copy was installed: setup, portable, appimage, package (.deb, .rpm), mac or source."""
    if not getattr(sys, "frozen", False):
        return "source"
    here = Path(sys.executable).resolve()
    if os.name == "nt":
        return "setup" if (here.parent / "unins000.exe").is_file() else "portable"
    if sys.platform == "darwin":
        return "mac"
    # Another AppImage may have started us, so make sure that we are in this one.
    if os.environ.get("APPIMAGE") and here.is_relative_to(Path(os.environ.get("APPDIR") or "/nowhere").resolve()):
        return "appimage"
    return "package"


def can_install():
    return kind() in INSTALLABLE


def how_to_update():
    """What to tell those who have to do it themselves."""
    if kind() == "source":
        return "This copy runs from source. Update it with git pull."
    if kind() == "mac":
        return "Download the new version from the web page and replace the app."
    return "This copy came as a Linux package. Install the new package from the web page."


def _numbers(version):
    try:
        return tuple(int(part) for part in version.removeprefix("v").split("."))
    except ValueError:
        return ()


def latest(api):
    """The newest release if it is newer than this copy, else None. Pre-releases do not count.

    Each system adds its files to a release when they are built, so a release
    without a file for this copy does not count yet either.
    """
    try:
        release = api.get(f"{GITHUB}/repos/{REPOSITORY}/releases/latest")
    except NotFound:
        return None
    tag = release["tag_name"]
    if _numbers(tag) <= _numbers(__version__):
        return None
    found = Version(tag, tag, release["published_at"], "release", "", "", page=release["html_url"])
    for asset in release["assets"]:
        if kind() != "source" and asset["name"].endswith(ASSETS[kind()]):
            found.filename, found.url = asset["name"], asset["browser_download_url"]
            algorithm, _, digest = (asset.get("digest") or "").partition(":")
            if algorithm == "sha256":
                found.hashes = {algorithm: digest}
    return found if found.filename or kind() == "source" else None


def install(api, release):
    """Download a release and put it in place of this copy."""
    if not can_install():
        raise UpdateError(how_to_update())
    if not release.hashes:
        raise UpdateError(f"Release {release.label} has no verifiable file for this copy. Get it from {PAGE}")
    if not _lock.acquire(blocking=False):
        raise UpdateError("An update is already being installed")
    try:
        if kind() == "setup":
            _run_setup(api, release)
        else:
            _replace(api, release, program())
    except PermissionError as error:
        raise UpdateError(f"Cannot replace {program()}: {error.strerror}") from None
    except OSError as error:
        raise UpdateError(f"Update failed: {error}") from None
    finally:
        _lock.release()


def _run_setup(api, release):
    folder = Path(tempfile.mkdtemp(prefix="bufkinator-update-"))
    try:
        api.download(release, folder / release.filename)
        # It moves the running program aside by itself, see installer.iss.
        result = subprocess.run([
            str(folder / release.filename), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/DIR={program().parent}",
        ])
        if result.returncode:
            raise UpdateError(f"The installer failed with code {result.returncode}")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _replace(api, release, target):
    new, old = target.with_name(target.name + ".new"), target.with_name(target.name + ".old")
    try:
        api.download(release, new)
        shutil.copymode(target, new)
        if os.name == "nt":
            # A running program cannot be overwritten, but it can be renamed.
            old.unlink(missing_ok=True)
            os.replace(target, old)
            try:
                os.replace(new, target)
            except OSError:
                os.replace(old, target)
                raise
        else:
            os.replace(new, target)
    finally:
        new.unlink(missing_ok=True)


def relaunch():
    """Start the installed update the way this copy was started. The caller has to quit."""
    environment = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1", UPDATED_FROM: __version__}
    subprocess.Popen([str(program()), *sys.argv[1:]], env=environment)


def updated_from():
    """The version that started this one after an update, or None. Only answers once."""
    return os.environ.pop(UPDATED_FROM, None)


def clean_up():
    """Remove the previous version, which was still running when it was replaced."""
    if os.name == "nt" and can_install():
        try:
            program().with_name(program().name + ".old").unlink(missing_ok=True)
        except OSError:
            pass  # another window still runs it
