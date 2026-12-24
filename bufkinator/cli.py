"""Command line. Without a command it opens the window."""
import argparse
import os
from pathlib import Path
import sys

from . import __version__, config, ops, providers, selfupdate
from .pack import SOURCES, Pack, PackError
from .providers import ProviderError
from .selfupdate import UpdateError


# --------------------------------------------- which modpack to work on


def locate_pack(explicit=None):
    """--pack, then BUFKINATOR_PACK, then the current folder, then the saved one."""
    if explicit or os.environ.get("BUFKINATOR_PACK"):
        return explicit or os.environ["BUFKINATOR_PACK"]
    here = Path.cwd()
    for folder in (here, *here.parents):
        if (folder / "pack.toml").is_file() and (folder / SOURCES).is_file():
            return str(folder)
    return config.load().get("pack")


# --------------------------------------------------------------- helpers


def table(rows, header):
    rows = [header, *rows]
    widths = [max(len(str(row[column])) for row in rows) for column in range(len(header))]
    for row in rows:
        print("  ".join(str(cell).ljust(width) for cell, width in zip(row, widths)).rstrip())


def progress(label):
    if not sys.stderr.isatty():
        return lambda done, total: None
    return lambda done, total: print(
        f"\r{label} {done}/{total}", end="\n" if done == total else "", file=sys.stderr, flush=True
    )


def confirm(args, question):
    if args.yes:
        return
    if not sys.stdin.isatty():
        raise PackError("Nothing changed: pass --yes to confirm without a terminal")
    try:
        answer = input(f"{question} [y/N] ")
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        raise PackError("Cancelled")


def pick(pack, names):
    """The mods the user named. Every name has to match something."""
    mods = []
    for name in names:
        found = pack.find(name)
        if not found:
            raise PackError(f"No mod matches {name!r}")
        mods += [mod for mod in found if mod not in mods]
    return mods


def pick_one(pack, name):
    found = pick(pack, [name])
    if len(found) > 1:
        raise PackError(f"{name!r} matches several mods: " + ", ".join(mod.slug for mod in found[:12]))
    return found[0]


# -------------------------------------------------------------- commands


def cmd_list(args, pack, api):
    mods = pick(pack, args.mods) if args.mods else pack.mods
    table(
        [(m.slug, m.filename, m.source, m.side, m.license, "; ".join(filter(None, (m.problem, m.hold and f"held: {m.hold}")))) for m in mods],
        ("MOD", "FILE", "SOURCE", "SIDE", "LICENSE", "NOTE"),
    )


def find_updates(args, pack, api):
    mods = pick(pack, args.mods) if args.mods else pack.mods
    for mod in mods:
        if mod.hold:
            print(f"Held: {mod.slug}: {mod.hold}")
    mods = [mod for mod in mods if not mod.hold]
    found = ops.check_all(api, mods, args.pre, progress("Checking"))
    for mod in mods:
        if found[mod.slug].state in ("manual", "error"):
            print(f"{found[mod.slug].state.capitalize()}: {mod.slug}: {found[mod.slug].text}")
    picks = [(mod, found[mod.slug].latest, found[mod.slug]) for mod in mods if found[mod.slug].state == "update"]
    if picks:
        table([(mod.slug, s.current.label, v.label, v.date[:10]) for mod, v, s in picks], ("MOD", "INSTALLED", "AVAILABLE", "DATE"))
    else:
        print("No updates.")
    return picks, any(status.state == "error" for status in found.values())


def cmd_outdated(args, pack, api):
    _, failed = find_updates(args, pack, api)
    return 1 if failed else 0


def install(pack, api, picks):
    changes, errors = ops.install_many(api, pack, picks, progress("Downloading"))
    print(f"Changed: {len(changes)}, failed: {len(errors)}")
    return 1 if errors else 0


def cmd_update(args, pack, api):
    if args.to or args.url:
        if len(args.mods) != 1:
            raise PackError("--to and --url need exactly one mod")
        mod = pick_one(pack, args.mods[0])
        return change_version(args, pack, api, mod, args.to)
    if not args.mods and not args.all:
        raise PackError("Name the mods to update, or pass --all")
    picks, _ = find_updates(args, pack, api)
    if not picks:
        return 0
    confirm(args, f"Update {len(picks)} mods?")
    return install(pack, api, picks)


def change_version(args, pack, api, mod, wanted):
    if mod.raw:
        raise PackError(f"{mod.slug} is a raw mod. Use: bufkinator replace {mod.slug} FILE.jar")
    if getattr(args, "url", None):
        version, status = ops.direct_version(args.url), None
    else:
        versions, current = ops.versions_of(api, mod)
        version = ops.match_version(versions, wanted) if wanted else ops.previous_version(versions, current)
        status = ops.Status("", current=current, versions=versions)
    print(f"{mod.slug}: {mod.filename} -> {version.filename}")
    if version.restricted:
        print("The author disabled third-party downloads for this file; exports list it as a manual download.")
    confirm(args, "Install it?")
    failed = install(pack, api, [(mod, version, status)])
    if args.hold and not failed:
        pack.set_hold(next(m for m in pack.mods if m.path.endswith("/" + version.filename)), args.hold)
    return failed


def cmd_downgrade(args, pack, api):
    return change_version(args, pack, api, pick_one(pack, args.mod), args.version)


def cmd_versions(args, pack, api):
    mod = pick_one(pack, args.mod)
    versions, current = ops.versions_of(api, mod)
    shown = versions if args.all else versions[:20]
    table(
        [("*" if v is current else "", v.label, v.date[:10], v.channel, v.filename, v.id) for v in shown],
        ("", "VERSION", "DATE", "TYPE", "FILE", "ID"),
    )
    if len(shown) < len(versions):
        print(f"{len(versions) - len(shown)} older ones not shown, use --all")


def show_projects(found):
    table([(p.name[:40], p.kind, p.page, p.summary[:60]) for p in found], ("NAME", "SOURCE", "LINK", "SUMMARY"))


def cmd_search(args, pack, api):
    found = providers.search(api, " ".join(args.text), print)
    if not found:
        raise PackError("Nothing found")
    show_projects(found)


def cmd_add(args, pack, api):
    path = Path(args.reference)
    if args.raw:
        if not path.is_file():
            raise PackError(f"No such file: {path}")
        confirm(args, f"Add {path.name} as a raw mod?")
        credit = {"name": providers.file_brand(path.name) or path.stem, "author": "", "url": "", "license": "", "license_url": ""}
        pack.add_raw(path, args.side or "both", credit)
        return 0
    if path.suffix.lower() == ".jar" and path.is_file():
        found = providers.identify_jar(api, path, print)
        if not found:
            raise PackError(
                f"{path.name} is not on Modrinth or CurseForge. Add a GitHub or direct link to it,"
                " or pass --raw to ship the JAR itself."
            )
        project, version = found
    elif link := providers.parse_link(args.reference):
        kind, ref, wanted, filename = link
        project = providers.get_project(api, kind, ref)
        wanted = args.version or filename or wanted
        versions = providers.list_versions(api, kind, project.ref)
        if not versions:
            raise PackError(f"{project.name} has no files for Forge {providers.MINECRAFT}")
        if wanted:
            version = ops.match_version(versions, wanted)
        else:
            version = providers.newest([v for v in versions if v.channel == "release"] or versions)
            same = [v.filename for v in versions if v.id == version.id]
            if len(same) > 1:
                raise PackError(f"{version.label} has several JARs, pick one with --version: " + ", ".join(same))
    elif args.reference.lower().startswith("https://"):
        version = ops.direct_version(args.reference)
        name = providers.file_brand(version.filename) or version.label
        project = providers.Project("direct", "", name, providers.slugify(name), args.reference)
    else:
        found = providers.search(api, args.reference, print)
        if not found:
            raise PackError("Nothing found")
        show_projects(found)
        print("\nRun `bufkinator add LINK` with one of these.")
        return 1

    for mod in ops.installed(pack, project):
        raise PackError(f"{project.name} is already in the pack as {mod.slug} ({mod.filename})")
    slug, side = args.slug or project.slug, args.side or project.side
    print(f"{project.name} {version.label}: {version.filename}\nmods/{providers.slugify(slug)}.pw.toml, side: {side}")
    for name in ops.missing_dependencies(api, pack, project, version):
        print(f"! Required, but not found in the pack: {name}")
    if version.restricted:
        print("! The author disabled third-party downloads for this file; exports list it as a manual download.")
    confirm(args, "Add it?")
    ops.add(api, pack, version, slug, side, providers.credit(api, project))
    return 0


def cmd_replace(args, pack, api):
    mod = pick_one(pack, args.mod)
    if not mod.raw:
        raise PackError(f"{mod.slug} is not a raw mod. Use `update --to` or `update --url`.")
    if not Path(args.jar).is_file():
        raise PackError(f"No such file: {args.jar}")
    confirm(args, f"Replace {mod.filename} with {Path(args.jar).name}?")
    pack.replace_raw(mod, args.jar)


def cmd_remove(args, pack, api):
    mods = pick(pack, args.mods)
    for mod in mods:
        print(f"{mod.slug}  {mod.path}")
    confirm(args, f"Remove {len(mods)} mods?")
    ops.remove(pack, mods)
    print("Configs and scripts of removed mods are left alone.")


def cmd_hold(args, pack, api):
    pack.set_hold(pick_one(pack, args.mod), " ".join(args.reason) or "held")


def cmd_unhold(args, pack, api):
    for mod in pick(pack, args.mods):
        if mod.hold:
            pack.set_hold(mod, "")


def cmd_side(args, pack, api):
    ops.set_side(pack, [pick_one(pack, args.mod)], args.side)


def cmd_check(args, pack, api):
    problems = pack.check(fix=args.fix)
    for problem in problems:
        print(("fixed: " if args.fix else "fixable: ") * problem.fixable + problem.text)
    left = [problem for problem in problems if not (args.fix and problem.fixable)]
    print(f"Problems: {len(left)}" + ("" if args.fix or not any(p.fixable for p in left) else " (check --fix repairs the fixable ones)"))
    return 1 if left else 0


def cmd_refresh(args, pack, api):
    pack.refresh()


def cmd_pack(args, pack, api):
    if args.path:
        config.save(pack=str(Pack(args.path).root))
    print(config.load().get("pack") if args.path else locate_pack(args.pack))


def cmd_self_update(args, pack, api):
    if args.auto:
        if args.auto == "on" and not selfupdate.can_install():
            raise UpdateError(selfupdate.how_to_update())
        config.save(auto_update=args.auto == "on")
        print(f"Automatic updates are {args.auto}")
        return 0
    release = selfupdate.latest(api)
    if not release:
        print(f"Bufkinator {__version__} is up to date")
        return 0
    print(f"Bufkinator {release.label} is available, this is {__version__}\n{release.page}")
    if args.check:
        return 0
    selfupdate.install(api, release)
    print(f"Installed {release.label}")


def cmd_gui(args, pack, api):
    from .gui import run  # tkinter is only needed here
    return run(locate_pack(args.pack))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="bufkinator", description="Manage the mods of a Packwiz modpack. Without a command, opens the window.",
    )
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--pack", help="modpack folder (default: current folder, then the saved one)")
    commands = parser.add_subparsers(metavar="COMMAND")

    def command(name, function, help, needs_pack=True):
        sub = commands.add_parser(name, help=help, description=help)
        sub.set_defaults(function=function, needs_pack=needs_pack)
        return sub

    def yes(sub):
        sub.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")

    command("gui", cmd_gui, "Open the window", False)

    sub = command("list", cmd_list, "List mods")
    sub.add_argument("mods", nargs="*", help="slug, part of a name, or pattern with *")

    sub = command("outdated", cmd_outdated, "Look for updates without changing anything")
    sub.add_argument("mods", nargs="*")
    sub.add_argument("--pre", action="store_true", help="include beta, alpha and pre-release versions")

    sub = command("update", cmd_update, "Update mods, or move one to a given version")
    sub.add_argument("mods", nargs="*")
    sub.add_argument("--all", action="store_true", help="update everything that is not held")
    sub.add_argument("--pre", action="store_true", help="include beta, alpha and pre-release versions")
    sub.add_argument("--to", metavar="VERSION", help="install exactly this version")
    sub.add_argument("--url", help="install the JAR at this link (for direct downloads)")
    sub.add_argument("--hold", metavar="REASON", help="with --to or --url: hold the mod there")
    yes(sub)

    sub = command("downgrade", cmd_downgrade, "Go back to the previous version, or to a given one")
    sub.add_argument("mod")
    sub.add_argument("version", nargs="?")
    sub.add_argument("--hold", metavar="REASON", help="hold the mod there, so updates skip it")
    yes(sub)

    sub = command("versions", cmd_versions, "List the versions of a mod")
    sub.add_argument("mod")
    sub.add_argument("--all", action="store_true")

    sub = command("search", cmd_search, "Search NTNH and GTNH GitHub, Modrinth and CurseForge", False)
    sub.add_argument("text", nargs="+")

    sub = command("add", cmd_add, "Add a mod")
    sub.add_argument("reference", help="GitHub, Modrinth, CurseForge or direct link, or a local JAR")
    sub.add_argument("--version", help="version, file name or id (default: newest release)")
    sub.add_argument("--slug", help="name of the metadata file")
    sub.add_argument("--side", choices=("both", "client"))
    sub.add_argument("--raw", action="store_true", help="ship the local JAR itself, without a download source")
    yes(sub)

    sub = command("replace", cmd_replace, "Replace the JAR of a raw mod")
    sub.add_argument("mod")
    sub.add_argument("jar")
    yes(sub)

    sub = command("remove", cmd_remove, "Remove mods")
    sub.add_argument("mods", nargs="+")
    yes(sub)

    sub = command("hold", cmd_hold, "Keep a mod out of updates")
    sub.add_argument("mod")
    sub.add_argument("reason", nargs="*")

    sub = command("unhold", cmd_unhold, "Let mods be updated again")
    sub.add_argument("mods", nargs="+")

    sub = command("side", cmd_side, "Set whether a mod is client only")
    sub.add_argument("mod")
    sub.add_argument("side", choices=("both", "client"))

    sub = command("check", cmd_check, "Check that the JARs, metadata, source lock and index agree")
    sub.add_argument("--fix", action="store_true", help="repair what has one right answer")

    command("refresh", cmd_refresh, "Run a full `packwiz refresh` (also records changed config files)")

    sub = command("self-update", cmd_self_update, "Update Bufkinator itself", False)
    sub.add_argument("--check", action="store_true", help="only look for a new version")
    sub.add_argument("--auto", choices=("on", "off"), help="update by itself whenever the window is opened")

    sub = command("pack", cmd_pack, "Show or save the modpack folder", False)
    sub.add_argument("path", nargs="?")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        if not hasattr(args, "function"):
            return cmd_gui(args, None, None) or 0
        pack = None
        if args.needs_pack:
            folder = locate_pack(args.pack)
            if not folder:
                raise PackError("No modpack. Use --pack FOLDER, or save one with `bufkinator pack FOLDER`.")
            pack = Pack(folder)
        return args.function(args, pack, providers.Api()) or 0
    except (PackError, ProviderError, UpdateError, OSError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted", file=sys.stderr)
        return 130
