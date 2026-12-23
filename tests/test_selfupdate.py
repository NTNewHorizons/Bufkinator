"""Offline tests of Bufkinator updating itself. Run: python -m unittest"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from bufkinator import config, providers, selfupdate


class Api:
    """A GitHub with one release."""

    def __init__(self, tag="2.0.0", digest="sha256:abc"):
        self.tag, self.digest = tag, digest
        self.names = [f"Bufkinator-{tag}-{end}" for end in ("setup.exe", "portable.exe", "x86_64.AppImage", "macos.dmg")]
        self.names += [f"bufkinator_{tag}_amd64.deb", f"bufkinator-{tag}-1.x86_64.rpm"]

    def get(self, url):
        assets = [{"name": name, "browser_download_url": f"https://x/{name}", "digest": self.digest} for name in self.names]
        return {"tag_name": self.tag, "published_at": "2026-01-01", "html_url": "https://x", "assets": assets}

    def download(self, version, destination):
        Path(destination).write_text("new")


class SelfUpdate(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name).resolve()
        self.program = self.folder / "Bufkinator.exe"
        self.program.write_text("old")
        for patch in (
            mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", str(self.program)),
            mock.patch.object(selfupdate, "__version__", "1.10.0"),
            mock.patch.dict(os.environ, {"APPDATA": str(self.folder), "XDG_CONFIG_HOME": str(self.folder)}),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_only_newer_versions_count(self):
        for tag, expected in (("1.9.0", False), ("1.10.0", False), ("1.10.1", True), ("2.0", True), ("nightly", False)):
            self.assertEqual(bool(selfupdate.latest(Api(tag))), expected, tag)

    def test_picks_the_right_file(self):
        for kind, end in selfupdate.ASSETS.items():
            with mock.patch.object(selfupdate, "kind", return_value=kind):
                self.assertTrue(selfupdate.latest(Api()).filename.endswith(end))
                self.assertEqual(selfupdate.can_install(), kind not in ("package", "mac"))

    def test_waits_for_the_file_of_this_system(self):
        api = Api()
        api.names = [name for name in api.names if name.endswith(".exe")]
        for kind, expected in (("setup", True), ("portable", True), ("appimage", False), ("mac", False), ("package", False), ("source", True)):
            with mock.patch.object(selfupdate, "kind", return_value=kind):
                self.assertEqual(bool(selfupdate.latest(api)), expected, kind)

    def test_replaces_the_program(self):
        with mock.patch.object(selfupdate, "kind", return_value="portable"):
            selfupdate.install(Api(), selfupdate.latest(Api()))
            self.assertEqual(self.program.read_text(), "new")
            selfupdate.clean_up()
        self.assertEqual([path.name for path in self.folder.iterdir()], ["Bufkinator.exe"])

    def test_failed_download_changes_nothing(self):
        api = Api()
        api.download = mock.Mock(side_effect=providers.ProviderError("hash"))
        with mock.patch.object(selfupdate, "kind", return_value="portable"), self.assertRaises(providers.ProviderError):
            selfupdate.install(api, selfupdate.latest(api))
        self.assertEqual(self.program.read_text(), "old")

    def test_needs_a_hash(self):
        api = Api(digest=None)
        with mock.patch.object(selfupdate, "kind", return_value="portable"), self.assertRaises(selfupdate.UpdateError):
            selfupdate.install(api, selfupdate.latest(api))

    def test_relaunch_tells_the_new_version_once(self):
        with mock.patch.object(selfupdate.subprocess, "Popen") as popen, mock.patch.object(selfupdate, "kind", return_value="portable"):
            selfupdate.relaunch()
        environment = popen.call_args.kwargs["env"]
        with mock.patch.dict(os.environ, environment, clear=True):
            self.assertEqual(selfupdate.updated_from(), "1.10.0")
            self.assertIsNone(selfupdate.updated_from())

    def test_settings_do_not_erase_each_other(self):
        config.save(pack="x")
        config.save(auto_update=True)
        self.assertEqual(config.load(), {"pack": "x", "auto_update": True})
        config.config_file().write_text("broken")
        self.assertEqual(config.load(), {})


if __name__ == "__main__":
    unittest.main()
