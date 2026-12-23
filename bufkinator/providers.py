"""Where mods come from: GitHub releases, Modrinth and CurseForge.

Everything here is read-only network access. Nothing in this file knows about
the modpack on disk; that is pack.py.
"""
from dataclasses import dataclass, field
import hashlib
from html.parser import HTMLParser
import http.client
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

MINECRAFT = "1.7.10"
USER_AGENT = "packwiz-mod-manager/1.0"
MODRINTH = "https://api.modrinth.com/v2"
CURSEFORGE = "https://api.curse.tools/v1/cf"  # keyless CurseForge API proxy
CFWIDGET = "https://api.cfwidget.com/minecraft/mc-mods"  # also knows abandoned mods
GITHUB = "https://api.github.com"
RANK = {"release": 0, "beta": 1, "alpha": 2}
CF_CHANNEL = {1: "release", 2: "beta", 3: "alpha"}
JUNK_JAR = re.compile(r"(?i)[-_.+](?:sources|dev|deobf|api|javadoc|src|preshadow|slim)(?=[-_.+])")
NETWORK_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)


class ProviderError(Exception):
    pass


class NotFound(ProviderError):
    pass


@dataclass
class Version:
    """One downloadable file of a project."""

    id: str  # GitHub tag, Modrinth version id or CurseForge file id
    label: str
    date: str
    channel: str  # release, beta or alpha
    filename: str
    url: str
    page: str = ""
    hashes: dict = field(default_factory=dict)
    update: dict = field(default_factory=dict)  # the Packwiz [update.*] table
    notes: str | None = None  # None: not fetched yet, see notes()
    dependencies: list = field(default_factory=list)  # required project ids
    tracked: bool = True  # False: file name differs from the installed one
    restricted: bool = False  # author disabled third-party downloads


@dataclass
class Project:
    kind: str  # github, modrinth or curseforge
    ref: str  # owner/repo, Modrinth project id or CurseForge project id
    name: str
    slug: str
    page: str
    summary: str = ""
    side: str = "both"
    data: dict = field(default_factory=dict)


# ------------------------------------------------------------------ HTTP


def github_token():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token
    try:
        return subprocess.check_output(
            ["gh", "auth", "token"], text=True, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).strip() or None
    except (OSError, subprocess.CalledProcessError):
        return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Api:
    def __init__(self, attempts=4, timeout=60):
        self.attempts, self.timeout = attempts, timeout
        self._token = None
        self._token_known = False
        self._lock = threading.Lock()

    @property
    def token(self):
        with self._lock:
            if not self._token_known:
                self._token = github_token()
                self._token_known = True
            return self._token

    def get(self, url, **params):
        if params:
            url += "?" + urllib.parse.urlencode(params)
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        github = url.startswith(GITHUB + "/")
        if github:
            headers["Accept"] = "application/vnd.github+json"
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
        error = None
        for attempt in range(self.attempts):
            if attempt:
                time.sleep(2 ** (attempt - 1))
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=self.timeout) as response:
                    return json.load(response)
            except urllib.error.HTTPError as caught:
                if caught.code == 404:
                    raise NotFound(f"Not found: {url}") from None
                if caught.code == 401 and github:
                    raise ProviderError("GitHub rejected the token. Run `gh auth login` or fix GITHUB_TOKEN.") from None
                if caught.code == 403 and github and caught.headers.get("X-RateLimit-Remaining") == "0":
                    hint = "" if self.token else " Run `gh auth login` or set GITHUB_TOKEN for a higher limit."
                    raise ProviderError("GitHub rate limit reached." + hint) from None
                if caught.code < 500 and caught.code != 429:
                    raise ProviderError(f"HTTP {caught.code} from {url}") from None
                error = caught
            except (*NETWORK_ERRORS, json.JSONDecodeError) as caught:
                error = caught
        raise ProviderError(f"Request failed: {url}: {error}")

    def post(self, url, payload):
        """POST JSON, posting again on redirects (curse.tools redirects every call)."""
        opener = urllib.request.build_opener(_NoRedirect)
        for _ in range(5):
            request = urllib.request.Request(
                url, data=json.dumps(payload).encode(),
                headers={"User-Agent": USER_AGENT, "Content-Type": "application/json", "Accept": "application/json"},
            )
            try:
                with opener.open(request, timeout=60) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                location = error.headers.get("Location")
                if error.code not in (301, 302, 307, 308) or not location:
                    raise ProviderError(f"HTTP {error.code} from {url}") from None
                url = urllib.parse.urljoin(url, location).replace("http://", "https://", 1)
            except (*NETWORK_ERRORS, json.JSONDecodeError) as error:
                raise ProviderError(f"Request failed: {url}: {error}") from None
        raise ProviderError(f"Too many redirects: {url}")

    def download(self, version, destination, cancelled=lambda: False):
        """Download a version, check the provider's hashes, return the SHA-256."""
        digests = {name: hashlib.new(name) for name in {"sha256", *version.hashes}}
        request = urllib.request.Request(version.url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=120) as response, open(destination, "wb") as output:
                while chunk := response.read(1 << 18):
                    if cancelled():
                        raise ProviderError("cancelled")
                    output.write(chunk)
                    for digest in digests.values():
                        digest.update(chunk)
        except (*NETWORK_ERRORS, ValueError) as error:
            raise ProviderError(f"Download failed: {version.url}: {error}") from None
        for name, expected in version.hashes.items():
            if digests[name].hexdigest().lower() != expected.lower():
                raise ProviderError(f"{version.filename}: {name} does not match the one the provider lists")
        return digests["sha256"].hexdigest()


# ------------------------------------------------------ version ordering

_MC_TOKEN = re.compile(r"(?i)(?:mc)?1\.7\.(?:10|x)")
# A trailing build number counts too: OpenFM "0.1.0-45" is (0, 1, 0, 45).
# The "v" may follow the name directly: BiblioCraftv1.11.7.
_NUMBER = re.compile(
    r"(?:(?<![0-9A-Za-z])(?<![0-9A-Za-z]\.)[vV]?|(?<=[A-Za-z])[vV])(\d+(?:\.\d+)+)(?:[-_+](\d+))?(?![0-9A-Za-z])"
)


def version_key(text):
    """Numeric version in a label, ignoring the Minecraft version. None if there is none."""
    match = _NUMBER.search(_MC_TOKEN.sub(" ", text or ""))
    if not match:
        return None
    parts = [int(part) for part in match[1].split(".")]
    if match[2]:
        parts.append(int(match[2]))
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(a, b):
    """True if version a is newer than b.

    Version numbers decide, not dates: MrTJPCore 1.3.8 was published after
    1.4.1. Dates are only used when there are no numbers to compare.
    """
    for text in (lambda v: v.label, lambda v: v.filename):
        key_a, key_b = version_key(text(a)), version_key(text(b))
        if key_a and key_b:
            if key_a != key_b:
                return key_a > key_b
            break
    return a.date > b.date


def newest(versions):
    best = None
    for version in versions:
        if best is None or is_newer(version, best):
            best = version
    return best


def file_brand(filename):
    """The mod's name part of a JAR name: "chisel-2.18.6-GTNH.jar" gives "chisel"."""
    stem = _MC_TOKEN.sub("", re.sub(r"\.jar$", "", filename, flags=re.I))
    match = re.match(r"^\W*(.+?)(?:[\s_\-.\[\]()]+(?:[vV]?\d|[0-9a-f]{7}(?![0-9A-Za-z]))|(?<=[A-Za-z][A-Za-z])[vV]\d)", stem)
    brand = match[1].strip("_-. ") if match else ""
    return brand if re.search(r"[A-Za-z]", brand) else None


def _mc_track(text):
    match = re.search(r"(?i)(?:^|[+_-])(1\.7(?:\.10|\.x))(?:$|[+_-])", text)
    return match[1].lower() if match else None


# ---------------------------------------------------------------- GitHub


def parse_release_url(url):
    """(owner/repo, tag, asset) of a GitHub release download URL, or None."""
    parsed = urllib.parse.urlparse(url or "")
    parts = [urllib.parse.unquote(part) for part in parsed.path.split("/") if part]
    if parsed.netloc.lower() == "github.com" and len(parts) == 6 and parts[2:4] == ["releases", "download"]:
        return f"{parts[0]}/{parts[1]}", parts[4], parts[5]
    return None


def split_asset(tag, asset):
    """Text around the version in an asset name, or None if the tag is not in it."""
    for version in (tag, tag.removeprefix("v")):
        if version and version in asset:
            prefix, suffix = asset.split(version, 1)
            return prefix, suffix
    return None


def _github_version(repo, release, asset, tracked=True):
    tag = release["tag_name"]
    around = split_asset(tag, asset["name"])
    update = {}
    if around:
        regex = "^" + re.escape(around[0]) + ".+" + re.escape(around[1]) + "$"
        update = {"github": {"slug": repo, "tag": tag, "regex": regex}}
    digest = asset.get("digest") or ""
    return Version(
        id=tag, label=tag, date=release.get("published_at") or release.get("created_at") or "",
        channel="beta" if release["prerelease"] else "release",
        filename=asset["name"], url=asset["browser_download_url"], page=release["html_url"],
        hashes={"sha256": digest[7:]} if digest.startswith("sha256:") else {},
        update=update, notes=release.get("body") or "", tracked=tracked,
    )


def github_versions(api, repo, installed_url=None, pages=10):
    """All JARs in a repository's releases.

    With installed_url, releases that name their JAR the same way are reduced
    to that JAR; other JARs are kept, marked as not tracked.
    """
    releases = []
    for page in range(1, pages + 1):
        batch = api.get(f"{GITHUB}/repos/{repo}/releases", per_page=100, page=page)
        releases += batch
        if len(batch) < 100:
            break
    installed = parse_release_url(installed_url)
    around = split_asset(*installed[1:]) if installed else None
    track = (_mc_track(installed[1]) or _mc_track(installed[2])) if installed else None
    versions = []
    for release in releases:
        if release["draft"]:
            continue
        tag = release["tag_name"]
        assets = [asset for asset in release["assets"] if asset["name"].lower().endswith(".jar")]
        if installed and tag == installed[1]:
            wanted = {installed[2]}
        elif around:
            wanted = {around[0] + version + around[1] for version in (tag, tag.removeprefix("v"))}
        else:
            wanted = set()
        same = [asset for asset in assets if asset["name"] in wanted]
        if track and track not in (_mc_track(tag), *(_mc_track(asset["name"]) for asset in same)):
            same = []
        if len(same) == 1:
            versions.append(_github_version(repo, release, same[0]))
        else:
            versions += [
                _github_version(repo, release, asset, tracked=not installed)
                for asset in assets if not JUNK_JAR.search(asset["name"])
            ]
    return versions


# -------------------------------------------------------------- Modrinth


def _modrinth_version(project, version):
    files = version.get("files", [])
    chosen = [file for file in files if file.get("primary")]
    if len(chosen) != 1:
        chosen = [f for f in files if f["filename"].endswith(".jar") and not JUNK_JAR.search(f["filename"])]
    if len(chosen) != 1:
        return None
    return Version(
        id=version["id"], label=version["version_number"], date=version["date_published"],
        channel=version["version_type"], filename=chosen[0]["filename"], url=chosen[0]["url"],
        page=f"https://modrinth.com/mod/{project}/version/{version['id']}",
        hashes={k: v for k, v in chosen[0].get("hashes", {}).items() if k in ("sha1", "sha512")},
        update={"modrinth": {"mod-id": project, "version": version["id"]}},
        notes=version.get("changelog") or "",
        dependencies=[
            d["project_id"] for d in version.get("dependencies", [])
            if d.get("dependency_type") == "required" and d.get("project_id")
        ],
    )


def modrinth_versions(api, project):
    found = api.get(
        f"{MODRINTH}/project/{urllib.parse.quote(project)}/version",
        loaders='["forge"]', game_versions=json.dumps([MINECRAFT]),
    )
    return [v for v in (_modrinth_version(project, version) for version in found) if v]


# ------------------------------------------------------------ CurseForge


class _Text(HTMLParser):
    BLOCKS = {"br", "p", "div", "li", "h1", "h2", "h3", "h4", "pre"}

    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCKS:
            self.parts.append("\n- " if tag == "li" else "\n")

    def handle_endtag(self, tag):
        if tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def html_to_text(body):
    parser = _Text()
    parser.feed(body)
    parser.close()
    text = re.sub(r"[ \t\r]+\n", "\n", "".join(parser.parts).replace("\r", ""))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _curseforge_version(project, file):
    url = file.get("downloadUrl")
    return Version(
        id=str(file["id"]), label=re.sub(r"\.jar$", "", file["displayName"]), date=file["fileDate"],
        channel=CF_CHANNEL.get(file["releaseType"], "alpha"), filename=file["fileName"],
        url=url or f"https://edge.forgecdn.net/files/{file['id'] // 1000}/{file['id'] % 1000}/"
                   f"{urllib.parse.quote(file['fileName'])}",
        page=f"https://www.curseforge.com/projects/{project}",
        hashes={{1: "sha1", 2: "md5"}[h["algo"]]: h["value"] for h in file.get("hashes", []) if h["algo"] in (1, 2)},
        update={"curseforge": {"project-id": int(project), "file-id": file["id"]}},
        dependencies=[str(d["modId"]) for d in file.get("dependencies", []) if d.get("relationType") == 3],
        restricted=not url,
    )


def curseforge_versions(api, project):
    files, index = [], 0
    while True:
        page = api.get(f"{CURSEFORGE}/mods/{project}/files", gameVersion=MINECRAFT, index=index, pageSize=50)
        files += page["data"]
        index += page["pagination"]["resultCount"]
        if not page["pagination"]["resultCount"] or index >= page["pagination"]["totalCount"]:
            break
    return [_curseforge_version(project, f) for f in files if f.get("isAvailable", True)]


# --------------------------------------------------------- common entries


def list_versions(api, kind, ref, installed_url=None):
    """Every version of a project, latest upload first."""
    if kind == "github":
        versions = github_versions(api, ref, installed_url)
    elif kind == "modrinth":
        versions = modrinth_versions(api, ref)
    else:
        versions = curseforge_versions(api, ref)
    return sorted(versions, key=lambda version: version.date, reverse=True)


def get_version(api, kind, ref, id):
    """One version by id, for those list_versions() leaves out. None if it is gone."""
    try:
        if kind == "modrinth":
            return _modrinth_version(ref, api.get(f"{MODRINTH}/version/{id}"))
        if kind == "curseforge":
            return _curseforge_version(ref, api.get(f"{CURSEFORGE}/mods/{ref}/files/{id}")["data"])
    except NotFound:
        pass
    return None


def notes(api, version):
    """Release notes as text. Only CurseForge needs a request of its own."""
    if version.notes is None:
        table = version.update["curseforge"]
        body = api.get(
            f"{CURSEFORGE}/mods/{table['project-id']}/files/{table['file-id']}/changelog", raw="true"
        ).get("data") or ""
        version.notes = html_to_text(body) if "<" in body and ">" in body else body
    return version.notes.replace("\r", "").strip()


def _github_project(data):
    return Project(
        "github", data["full_name"], data["name"], slugify(data["name"]), data["html_url"],
        data.get("description") or "", data=data,
    )


def _modrinth_project(data):
    return Project(
        "modrinth", data.get("id") or data["project_id"], data["title"], data["slug"],
        f"https://modrinth.com/mod/{data['slug']}", data.get("description") or "",
        "client" if data.get("server_side") == "unsupported" else "both", data,
    )


def _curseforge_project(data):
    page = (data.get("links") or {}).get("websiteUrl")
    return Project(
        "curseforge", str(data["id"]), data["name"], data["slug"],
        page or f"https://www.curseforge.com/minecraft/mc-mods/{data['slug']}", data.get("summary") or "", data=data,
    )


def get_project(api, kind, ref):
    if kind == "github":
        return _github_project(api.get(f"{GITHUB}/repos/{ref}"))
    if kind == "modrinth":
        return _modrinth_project(api.get(f"{MODRINTH}/project/{urllib.parse.quote(ref)}"))
    if ref.isdigit():
        return _curseforge_project(api.get(f"{CURSEFORGE}/mods/{ref}")["data"])
    found = api.get(f"{CURSEFORGE}/mods/search", gameId=432, classId=6, slug=ref)["data"]
    if found:
        return _curseforge_project(found[0])
    # CurseForge leaves abandoned mods out of its search, but still serves them by id.
    try:
        id = api.get(f"{CFWIDGET}/{urllib.parse.quote(ref)}").get("id")
    except NotFound:
        raise NotFound(f"No CurseForge mod called {ref}") from None
    if not id:
        raise ProviderError(f"{ref} is still being looked up. Try again in a minute.")
    return _curseforge_project(api.get(f"{CURSEFORGE}/mods/{id}")["data"])


def parse_link(text):
    """(kind, ref, version, filename) of a project link, or None if it is not one."""
    text = text.strip().strip("\"'")
    if not re.match(r"(?i)https?://", text):
        if not re.match(r"(?i)(www\.)?(github|modrinth|curseforge)\.com/", text):
            return None
        text = "https://" + text
    url = urllib.parse.urlparse(text)
    host = url.netloc.lower().removeprefix("www.")
    parts = [urllib.parse.unquote(part) for part in url.path.split("/") if part]
    if host == "github.com" and len(parts) >= 2:
        repo = f"{parts[0]}/{parts[1].removesuffix('.git')}"
        if len(parts) >= 5 and parts[2] == "releases" and parts[3] in ("tag", "download"):
            return "github", repo, parts[4], parts[5] if parts[3] == "download" and len(parts) > 5 else None
        return "github", repo, None, None
    if host == "modrinth.com" and len(parts) >= 2:
        return "modrinth", parts[1], parts[3] if len(parts) >= 4 and parts[2] == "version" else None, None
    if host == "curseforge.com" and "mc-mods" in parts[:-1]:
        rest = parts[parts.index("mc-mods") + 1:]
        picked = len(rest) >= 3 and rest[1] in ("files", "download") and rest[2].isdigit()
        return "curseforge", rest[0], rest[2] if picked else None, None
    if host == "curseforge.com" and len(parts) == 2 and parts[0] == "projects" and parts[1].isdigit():
        return "curseforge", parts[1], None, None
    return None


def search(api, text, log=lambda message: None):
    """Search by name, in the pack's source order: NTNH and GTNH GitHub, Modrinth, CurseForge."""
    def github():
        query = f"{text} in:name org:NTNewHorizons org:GTNewHorizons fork:true"
        found = api.get(f"{GITHUB}/search/repositories", q=query, per_page=10)["items"]
        return sorted(map(_github_project, found), key=lambda p: not p.ref.lower().startswith("ntnew"))

    def modrinth():
        facets = json.dumps([["project_type:mod"], [f"versions:{MINECRAFT}"], ["categories:forge"]])
        return map(_modrinth_project, api.get(f"{MODRINTH}/search", query=text, facets=facets, limit=10)["hits"])

    def curseforge():
        found = api.get(
            f"{CURSEFORGE}/mods/search", gameId=432, classId=6, gameVersion=MINECRAFT,
            searchFilter=text, sortField=2, sortOrder="desc", pageSize=10,
        )
        if found["data"]:
            return map(_curseforge_project, found["data"])
        try:
            return [get_project(api, "curseforge", slugify(text))]  # abandoned mods
        except NotFound:
            return []

    projects = []
    for name, provider in (("GitHub", github), ("Modrinth", modrinth), ("CurseForge", curseforge)):
        try:
            projects += provider()
        except ProviderError as error:
            log(f"{name} search failed: {error}")
    return projects


def credit(api, project):
    """Name, author and license for the docs tables, as far as the provider knows them."""
    data, author, license, license_url = project.data, "", "N/A", "N/A"
    try:
        if project.kind == "github":
            owner = project.ref.split("/")[0]
            author = {"ntnh": "NTNH Team", "gtnh": "GTNH Team"}.get(github_source(project.ref), owner)
            try:
                info = api.get(f"{GITHUB}/repos/{project.ref}/license")
                license_url = info.get("html_url") or "N/A"
                if (info.get("license") or {}).get("spdx_id") not in (None, "NOASSERTION"):
                    license = info["license"]["name"]
            except NotFound:
                pass
        elif project.kind == "modrinth":
            data = data if isinstance(data.get("license"), dict) else get_project(api, "modrinth", project.ref).data
            members = api.get(f"{MODRINTH}/project/{project.ref}/members")
            owners = [m for m in members if m.get("role") == "Owner"] or members
            author = " / ".join(m["user"]["username"] for m in owners[:2])
            terms = data.get("license") or {}
            fallback = re.sub(r"^LicenseRef-", "", terms.get("id") or "N/A").replace("-", " ")
            license, license_url = terms.get("name") or fallback, terms.get("url") or project.page
        else:
            author = (data.get("authors") or [{"name": ""}])[0]["name"]
            license_url = f"{project.page}/license"
            # CurseForge's API has no license; use the source repository's.
            source = re.match(r"https?://github\.com/([^/]+/[^/#?]+)", (data.get("links") or {}).get("sourceUrl") or "")
            if source:
                info = api.get(f"{GITHUB}/repos/{source[1].removesuffix('.git')}/license")
                if (info.get("license") or {}).get("spdx_id") not in (None, "NOASSERTION"):
                    license = info["license"]["name"]
    except ProviderError:
        pass  # the user can fill the gaps in
    return {"name": project.name, "author": author, "url": project.page, "license": license, "license_url": license_url}


def github_source(repo):
    """The `source` value packwiz-sources.json uses for a repository."""
    return {"ntnewhorizons": "ntnh", "gtnewhorizons": "gtnh"}.get(repo.split("/")[0].lower(), "github")


def slugify(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# ------------------------------------------------------- local JAR lookup


def curseforge_fingerprint(data):
    """CurseForge's MurmurHash2 (seed 1) over the file without whitespace bytes."""
    data = data.translate(None, b"\t\n\r ")
    m, mask = 0x5BD1E995, 0xFFFFFFFF
    whole = len(data) - len(data) % 4
    h = (1 ^ len(data)) & mask
    for (k,) in struct.iter_unpack("<I", data[:whole]):
        k = (k * m) & mask
        k = ((k ^ (k >> 24)) * m) & mask
        h = ((h * m) & mask) ^ k
    if tail := data[whole:]:
        h = ((h ^ int.from_bytes(tail, "little")) * m) & mask
    h = ((h ^ (h >> 13)) * m) & mask
    return h ^ (h >> 15)


def identify_jar(api, path, log=lambda message: None):
    """Find a local JAR on Modrinth or CurseForge by hash: (Project, Version) or None."""
    data = Path(path).read_bytes()
    try:
        found = api.get(f"{MODRINTH}/version_file/{hashlib.sha1(data).hexdigest()}", algorithm="sha1")
        version = _modrinth_version(found["project_id"], found)
        if version:
            return get_project(api, "modrinth", found["project_id"]), version
    except NotFound:
        pass
    except ProviderError as error:
        log(f"Modrinth lookup failed: {error}")
    try:
        result = api.post(f"{CURSEFORGE}/fingerprints/432", {"fingerprints": [curseforge_fingerprint(data)]})
        for match in result["data"]["exactMatches"]:
            ref = str(match["file"]["modId"])
            return get_project(api, "curseforge", ref), _curseforge_version(ref, match["file"])
    except (ProviderError, KeyError) as error:
        log(f"CurseForge lookup failed: {error}")
    return None
