"""Offline tests on a small made-up modpack. Run: python -m unittest"""
import hashlib
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
import zipfile

from bufkinator import ops, providers
from bufkinator.pack import AUDIT, CLIENT_ONLY, CREDITS, PACKAGE_RELEASE, SERVER_IGNORE, SOURCES, Pack, PackError
from bufkinator.pack import render_metafile, sha256, source_entry
from bufkinator.providers import Version, file_brand, is_newer, parse_link, version_key


def version(label, filename=None, date="", channel="release", **extra):
    return Version(id=label, label=label, date=date, channel=channel, filename=filename or f"x-{label}.jar", url="", **extra)


def release(repo, name, tag):
    filename = f"{name}-{tag}.jar"
    url = f"https://github.com/{repo}/releases/download/{tag}/{filename}"
    update = {"github": {"slug": repo, "tag": tag, "regex": f"^{name}\\-.+\\.jar$"}}
    return Version(tag, tag, "2026-01-01", "release", filename, url, update=update, notes="* A fix")


class Versions(unittest.TestCase):
    def test_version_key(self):
        for text, expected in {
            "modularui2-2.4.7-1.7.10": (2, 4, 7),
            "0.1.0-45": (0, 1, 0, 45),
            "BiblioCraftv1.11.7MC1.7.10": (1, 11, 7),
            "HBM-NTM-.1.0.27_X5917_1_NTNH": (1, 0, 27),
            "c49b5f4-snapshot": None,
            "1.7.10": None,
        }.items():
            self.assertEqual(version_key(text), expected, text)

    def test_backport_is_not_newer(self):
        self.assertFalse(is_newer(version("1.3.8", date="2026-02"), version("1.4.1", date="2026-01")))

    def test_dates_decide_without_numbers(self):
        self.assertTrue(is_newer(version("beta-b", "b.jar", "2026-02"), version("beta-a", "a.jar", "2026-01")))

    def test_file_brand(self):
        for name, expected in {
            "+unimixins-all-1.7.10-0.3.2.jar": "unimixins-all",
            "chunkapi-mc1.7.10-0.8.4.jar": "chunkapi",
            "1.7.10-ASJCore-1.7.0.2.2.jar": "ASJCore",
            "CoFHCore-[1.7.10]3.1.4-329.jar": "CoFHCore",
            "BiblioCraftv1.11.7MC1.7.10.jar": "BiblioCraft",
            "anextratouch-21a1d02-snapshot.jar": "anextratouch",
            "immersivevehicleslegacy-c9a0b23-backport.jar": "immersivevehicleslegacy",
            "modularui2-2.4.7-1.7.10.jar": "modularui2",
        }.items():
            self.assertEqual(file_brand(name), expected, name)

    def test_updates_respect_channel(self):
        old, beta, new = version("1.0"), version("1.2", channel="beta"), version("1.1")
        self.assertIs(ops.evaluate([beta, new, old], old).latest, new)
        self.assertIs(ops.evaluate([beta, new, old], old, prereleases=True).latest, beta)

    def test_previous_version(self):
        a, b, c = version("1.0"), version("1.1"), version("1.2")
        self.assertIs(ops.previous_version([c, b, a], c), b)
        with self.assertRaises(PackError):
            ops.previous_version([a], a)

    def test_links(self):
        self.assertEqual(parse_link("github.com/A/B"), ("github", "A/B", None, None))
        self.assertEqual(
            parse_link("https://github.com/A/B/releases/download/1.0/b%2B-1.0.jar"), ("github", "A/B", "1.0", "b+-1.0.jar")
        )
        self.assertEqual(parse_link("https://modrinth.com/mod/x/version/abc"), ("modrinth", "x", "abc", None))
        self.assertEqual(
            parse_link("https://www.curseforge.com/minecraft/mc-mods/chisel/files/12"), ("curseforge", "chisel", "12", None)
        )
        self.assertEqual(parse_link("https://www.curseforge.com/projects/238123"), ("curseforge", "238123", None, None))
        self.assertIsNone(parse_link("chisel"))

    def test_abandoned_curseforge_mod(self):
        class Api:
            def get(self, url, **params):
                if url.endswith("/mods/search"):
                    return {"data": []}
                if url == f"{providers.CFWIDGET}/old-mod":
                    return {"id": 5}
                if url == f"{providers.CURSEFORGE}/mods/5":
                    return {"data": {"id": 5, "name": "Old Mod", "slug": "old-mod"}}
                raise providers.NotFound(url)

        self.assertEqual(providers.get_project(Api(), "curseforge", "old-mod").ref, "5")
        with self.assertRaisesRegex(providers.NotFound, "No CurseForge mod called nope"):
            providers.get_project(Api(), "curseforge", "nope")

    def test_notes(self):
        body = "## What's Changed\n* Fix it by @me in https://github.com/a/b/pull/7\n* Bump deps by @x[bot] in https://github.com/a/b/pull/8\n"
        body += "## New Contributors\n* @me\n\n**Full Changelog**: x"
        self.assertEqual(ops.note_lines(body), ["Fix it ([#7](https://github.com/a/b/pull/7))"])


class PackTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        for name in ("mods", "docs", "dev", "server"):
            (self.root / name).mkdir()
        entries = []
        for slug, side in (("alpha", "both"), ("beta", "client")):
            new = release(f"GTNewHorizons/{slug}", slug, "1.0")
            digest = sha256(self.jar(f"mods/{new.filename}"))
            meta = f"mods/{slug}.pw.toml"
            self.write(meta, render_metafile(new.filename, side, new.url, digest, new.update))
            entries.append(source_entry(f"mods/{new.filename}", meta, side, new.url, digest, new.update))
        self.jar("mods/secret-1.0.jar")
        self.write(SOURCES, json.dumps(entries, indent=2) + "\n")
        self.write(CLIENT_ONLY, "mods/beta*.jar\nresourcepacks/**\n")
        self.write(SERVER_IGNORE, "/mods/*.jar\n!/mods/secret-*.jar\n/logs/\n")
        self.write(PACKAGE_RELEASE, 'A = 1\nRAW_MODS = (\n    "mods/secret-1.0.jar",\n)\nB = 2\n')
        rows = [("Alpha", "alpha"), ("Beta", "beta"), ("Secret", "secret")]
        self.write(CREDITS, "# Credits\n" + "".join(
            f"| {n} | {name} | me | https://github.com/GTNewHorizons/{slug} | MIT | N/A |\n" for n, (name, slug) in enumerate(rows, 1)
        ))
        self.write(AUDIT, "".join(f"| {n} | mods/{slug}-0.9.jar | {name} | MIT |\n" for n, (name, slug) in enumerate(rows, 1)))
        self.write("index.toml", 'hash-format = "sha256"\n\n[[files]]\nfile = "config/a.cfg"\nhash = "00"\n\n[[files]]\nfile = "scripts/z.zs"\nhash = "11"\n')
        self.write("pack.toml", 'name = "Test"\n\n[index]\nfile = "index.toml"\nhash-format = "sha256"\nhash = ""\n\n[versions]\nminecraft = "1.7.10"\n')
        self.logged = []
        self.pack = Pack(self.root, self.logged.append)
        self.pack.sync_index()

    def write(self, name, text):
        (self.root / name).write_bytes(text.encode())

    def read(self, name):
        return (self.root / name).read_text(encoding="utf-8")

    def jar(self, name, content=""):
        with zipfile.ZipFile(self.root / name, "w") as jar:
            jar.writestr("mcmod.info", content or name)
        return self.root / name

    def mod(self, slug):
        return next(mod for mod in self.pack.mods if mod.slug == slug)

    def assertConsistent(self):
        self.assertEqual([problem.text for problem in Pack(self.root).check()], [])

    def test_license(self):
        self.assertEqual(self.mod("alpha").license, "MIT")
        mod = self.pack.add(release("Some/aaa", "aaa", "3"), self.jar("new"), "aaa", "both",
                            {"name": "Aaa", "author": "me", "url": "", "license": "Apache-2.0", "license_url": ""})
        self.assertEqual(mod.license, "Apache-2.0")
        ops.remove(self.pack, [mod])
        self.assertEqual(self.mod("alpha").license, "MIT")

    def test_index(self):
        index = tomllib.loads(self.read("index.toml"))["files"]
        self.assertEqual([file["file"] for file in index], ["config/a.cfg", "mods/alpha.pw.toml", "mods/beta.pw.toml", "scripts/z.zs"])
        self.assertEqual(index[1]["hash"], hashlib.sha256((self.root / "mods/alpha.pw.toml").read_bytes()).hexdigest())
        self.assertConsistent()
        before = self.read("index.toml")
        self.pack.sync_index()
        self.assertEqual(self.read("index.toml"), before)

    def test_install(self):
        self.pack.set_hold(self.mod("alpha"), "reason")
        self.pack.install(self.mod("alpha"), release("GTNewHorizons/alpha", "alpha", "1.1"), self.jar("new"))
        self.pack.sync_index()
        self.assertFalse((self.root / "mods/alpha-1.0.jar").exists())
        self.assertTrue((self.root / "mods/alpha-1.1.jar").exists())
        self.assertEqual(self.pack.entries[0]["hold"], "reason")
        self.assertEqual(self.pack.entries[0]["source"], "gtnh")
        self.assertEqual(self.mod("alpha").version_id, "1.1")
        self.assertConsistent()

    def test_install_follows_rename(self):
        new = self.pack.install(self.mod("beta"), release("GTNewHorizons/beta", "gamma", "2.0"), self.jar("new"))
        self.pack.sync_index()
        self.assertEqual(new.metafile, "mods/gamma.pw.toml")
        self.assertFalse((self.root / "mods/beta.pw.toml").exists())
        self.assertIn("mods/gamma*.jar", self.read(CLIENT_ONLY))
        self.assertConsistent()

    def test_failed_install_changes_nothing(self):
        before = {path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        self.pack.save = lambda: (_ for _ in ()).throw(OSError("disk full"))
        with self.assertRaises(OSError):
            self.pack.install(self.mod("alpha"), release("GTNewHorizons/alpha", "gamma", "1.1"), self.jar("new"))
        (self.root / "new").unlink(missing_ok=True)
        self.assertEqual({path: path.read_bytes() for path in self.root.rglob("*") if path.is_file()}, before)
        self.assertEqual(self.mod("alpha").version_id, "1.0")

    def test_web_page_is_not_a_jar(self):
        self.write("page", "<html>")
        with self.assertRaises(PackError):
            self.pack.install(self.mod("alpha"), release("GTNewHorizons/alpha", "alpha", "1.1"), self.root / "page")
        self.assertConsistent()

    def test_add_and_remove(self):
        before = {name: self.read(name) for name in (SOURCES, CLIENT_ONLY, CREDITS, AUDIT, "index.toml", "pack.toml")}
        credit = {"name": "Aaa", "author": "me", "url": "", "license": "MIT", "license_url": ""}
        self.pack.add(release("Some/aaa", "aaa", "3"), self.jar("new"), "aaa", "client", credit)
        self.pack.sync_index()
        self.assertEqual(self.pack.entries[-1]["source"], "github")
        self.assertIn("| 1 | Aaa | me | N/A | MIT | N/A |\n| 2 | Alpha", self.read(CREDITS))
        self.assertIn("mods/aaa*.jar", self.read(CLIENT_ONLY))
        self.assertConsistent()
        with self.assertRaises(PackError):
            self.pack.add(release("Some/aaa", "aaa", "4"), self.jar("new"), "aaa")
        ops.remove(self.pack, [self.mod("aaa")])
        self.assertEqual({name: self.read(name) for name in before}, before)

    def test_add_without_version_in_name_is_direct(self):
        odd = Version("v1", "v1", "", "release", "odd.jar", "https://github.com/a/b/releases/download/v1/odd.jar")
        self.pack.add(odd, self.jar("new"), "odd")
        self.assertEqual(self.pack.entries[-1]["source"], "direct")
        self.assertEqual(self.mod("odd").kind, "github")  # its versions can still be listed

    def test_team_mods_are_listed_as_theirs(self):
        for owner, name, expected in (
            ("NTNewHorizons", "a-v1.jar", "ntnh"), ("GTNewHorizons", "b-v1.jar", "gtnh"), ("someone", "c-v1.jar", "github"),
            ("ntnewhorizons", "odd.jar", "ntnh"), ("GTNewHorizons", "odd.jar", "gtnh"), ("someone", "odd.jar", "direct"),
        ):
            url = f"https://github.com/{owner}/x/releases/download/v1/{name}"
            entry = source_entry("mods/x.jar", "mods/x.pw.toml", "both", url, "00", {})
            self.assertEqual(entry["source"], expected, url)
            self.assertEqual(entry.get("project"), None if expected == "direct" else f"{owner}/x")

    def test_check_finds_wrong_team(self):
        entries = json.loads(self.read(SOURCES))
        entries[0]["source"] = "ntnh"
        self.write(SOURCES, json.dumps(entries))
        problems = Pack(self.root, self.logged.append).check(fix=True)
        self.assertEqual([p.text for p in problems], [f"mods/alpha.pw.toml: wrong source in {SOURCES}"])
        self.assertEqual(json.loads(self.read(SOURCES))[0]["source"], "gtnh")

    def test_raw_mods(self):
        self.pack.replace_raw(self.mod("secret"), self.jar("secret-2.0.jar"))
        self.assertEqual(self.pack.raw_paths(), ["mods/secret-2.0.jar"])
        self.assertFalse((self.root / "mods/secret-1.0.jar").exists())
        self.pack.add_raw(self.jar("other-1.0.jar"))
        self.assertIn("!/mods/secret-*.jar\n!/mods/other-*.jar\n", self.read(SERVER_IGNORE))
        self.assertConsistent()
        for slug in ("secret", "other"):
            self.pack.remove(self.mod(slug))
        self.assertEqual(self.read(PACKAGE_RELEASE), "A = 1\nRAW_MODS = (\n)\nB = 2\n")
        self.assertNotIn("!/mods", self.read(SERVER_IGNORE))
        self.assertConsistent()

    def test_side(self):
        ops.set_side(self.pack, [self.mod("alpha")], "client")
        ops.set_side(self.pack, [self.mod("beta")], "both")
        self.assertEqual(self.read(CLIENT_ONLY), "mods/alpha*.jar\nresourcepacks/**\n")
        self.assertConsistent()

    def test_check_and_fix(self):
        entries = json.loads(self.read(SOURCES))
        entries[1]["url"] = "https://github.com/GTNewHorizons/beta/releases/download/0.9/beta-0.9.jar"
        entries.append({**entries[0], "path": "mods/gone.jar", "metafile": "mods/gone.pw.toml"})
        self.write(SOURCES, json.dumps(entries[1:]))
        self.jar("mods/stray.jar")
        problems = Pack(self.root, self.logged.append).check(fix=True)
        self.assertEqual(sum(problem.fixable for problem in problems), 3)
        self.assertEqual([p.text for p in Pack(self.root).check()], ["mods/stray.jar: not managed by the pack"])
        self.assertEqual({e["metafile"] for e in json.loads(self.read(SOURCES))}, {"mods/alpha.pw.toml", "mods/beta.pw.toml"})

    def test_does_not_overwrite_outside_changes(self):
        self.write(SOURCES, "[]\n")
        with self.assertRaises(PackError):
            self.pack.remove(self.mod("alpha"))
        self.assertEqual(self.read(SOURCES), "[]\n")
        self.assertTrue((self.root / "mods/alpha-1.0.jar").exists())

    def test_keeps_line_endings(self):
        self.write(SOURCES, self.read(SOURCES).replace("\n", "\r\n"))
        self.pack.reload()
        self.pack.set_hold(self.mod("alpha"), "x")
        data = (self.root / SOURCES).read_bytes()
        self.assertEqual(data.count(b"\n"), data.count(b"\r\n"))

    def test_install_many(self):
        jar = self.jar("new")

        class Api:
            def download(self, version, destination, cancelled):
                if version.id == "bad":
                    raise providers.ProviderError("hash does not match")
                destination.write_bytes(jar.read_bytes())

        alpha, beta = self.mod("alpha"), self.mod("beta")
        old, new = release("GTNewHorizons/alpha", "alpha", "1.0"), release("GTNewHorizons/alpha", "alpha", "1.1")
        status = ops.Status("update", current=old, latest=new, versions=[new, old])
        changes, errors = ops.install_many(Api(), self.pack, [(alpha, new, status), (beta, version("bad"), None)])
        self.assertEqual([change.slug for change in changes], ["alpha"])
        self.assertEqual(errors, {"beta": "hash does not match"})
        self.assertIn("`1.0` → `1.1`\n\n- A fix", self.read("MOD_UPDATE_CHANGELOG.md"))
        self.assertTrue((self.root / "mods/beta-1.0.jar").exists())
        self.assertConsistent()


if __name__ == "__main__":
    unittest.main()
