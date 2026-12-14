#!/usr/bin/env python3
"""
generate-index.py - Generate a static HTML directory index for an OpenWrt
download directory containing a sha256sums file.

Usage:
    generate-index.py [--output-root DIR] [--unsupported | --warning TEXT] /path/to/sha256sums
    generate-index.py [--output-root DIR] [--unsupported | --warning TEXT] /path/to/directory

Given a sha256sums file, generates index.html for its directory plus all
parent directories (inotify mode).  Given a directory, recursively generates
index.html for every directory below it (one-off mode, e.g. before archiving
an old release).

Output goes alongside the data, or under --output-root if specified.  In
directory mode, --output-root mirrors the given directory 1:1 (DIR/index.html
is the index of the given directory) and nothing outside it is generated, so
the output can be uploaded as-is next to the files, e.g. to S3.  Pages
are fully self-contained (CSS, JS and logo embedded, relative links only), so
a generated tree can be moved/merged into the data tree or synced to mirrors.
"""

import argparse
import base64
import fcntl
import html
import json
import os
import re
import time
from collections import Counter

# When set via --output-root, generated files (HTML, JSON) go to
# OUTPUT_ROOT/<virt_path>/ instead of alongside the source data.
OUTPUT_ROOT = ""

# Directory mode: the (resolved) directory given on the command line.  With
# OUTPUT_ROOT set, output paths are relative to it instead of the virtual path.
TREE_TOP = ""

# Directory mode: virtual path of TREE_TOP set via --virt-path, overriding the
# anchor-based detection (e.g. "/" for the root page of an archive).
VIRT_TOP = ""

# Directory mode: set via --no-recurse, only generate the given directory
NO_RECURSE = False

# Set via --link-symlinks, see link_name()
LINK_SYMLINKS = False

# When set via --link-index, links to directories point at their index.html
# explicitly (e.g. "targets/index.html" instead of "targets/"), for hosting
# without directory index support such as plain S3.
DIR_INDEX = ""

# When set via --root-url, the "(root)" breadcrumb links there instead of
# relatively to the root above the page (e.g. an archive overview page in
# another bucket).
ROOT_URL = ""

# When set via --unsupported/--warning, shown as a banner on every page inside the release
WARNING = ""
DEFAULT_WARNING = (
    "This release is no longer supported and does not receive security "
    "updates. Use it with caution and upgrade to a supported release if possible."
)

# Assets are embedded into every page so each index.html is standalone
ASSET_DIR = os.path.dirname(os.path.abspath(__file__))


def read_asset(name, mode="r"):
    with open(os.path.join(ASSET_DIR, name), mode) as f:
        return f.read()


STYLE_HTML = f"<style>\n{read_asset('style.css')}</style>"
SEARCH_SCRIPT = f"<script>\n{read_asset('search.js')}</script>"
LOGO_URI = "data:image/svg+xml;base64," + base64.b64encode(
    read_asset("openwrt_logo.svg", "rb")).decode("ascii")
LOGO_IMG = f'<img src="{LOGO_URI}" width="40" height="48" alt="OpenWrt">'


# Set via --asset-local: the assets are in the given directory (directory
# mode) and every page references them relatively, e.g. ../../style.css
ASSET_LOCAL = False


def use_asset_url(url):
    """Reference style.css, search.js and the logo at url instead of
    embedding them (--asset-url), so pages get smaller and browsers cache
    the assets across pages."""
    global STYLE_HTML, SEARCH_SCRIPT, LOGO_IMG
    url = html.escape(url.rstrip("/"))
    STYLE_HTML = f'<link rel="stylesheet" href="{url}/style.css">'
    SEARCH_SCRIPT = f'<script src="{url}/search.js"></script>'
    LOGO_IMG = f'<img src="{url}/openwrt_logo.svg" width="40" height="48" alt="OpenWrt">'

FOOTER_MAIN_HTML = '<footer>Open Source Downloads supported by <a href="https://www.fastly.com/">Fastly CDN</a>.</footer>'

COPY_SCRIPT = """<script>
function copyHash(el){var h=el.parentNode.title;if(!h||h==='-')return;
navigator.clipboard.writeText(h).then(function(){
el.dataset.orig=el.textContent;el.textContent='Copied!';
setTimeout(function(){el.textContent=el.dataset.orig},1500)})}</script>"""

# Metafile patterns for target directories
METAFILE_RE = re.compile(
    r"packages|config\.seed|\.buildinfo|manifest|"
    r"lede-imagebuilder|lede-sdk|"
    r"[Oo]pen[Ww]rt-[Ii]mage[Bb]uilder|[Oo]pen[Ww]rt-[Ss][Dd][Kk]|"
    r"[Oo]pen[Ww]rt-[Tt]oolchain|"
    r"md5sums|MD5SUMS|sha256sums"
)

HIDDEN_RE = re.compile(
    r"^/releases/\d\d\.\d\d-SNAPSHOT/?$|"
    r"^/releases/faillogs/?$|"
    r"^/packages-\d\d\.\d\d/?$|"
    r"/\.[^/]+$|"
    r"index(\.main)?\.html$"
)

TARGET_RE = re.compile(
    r"/targets/[^/]+/[^/]+/?$|"
    r"/(whiterussian|backfire|kamikaze)/[^/]+/[^/]+/?$|"
    r"/(attitude_adjustment|barrier_breaker|chaos_calmer)/[^/]+/[^/]+/[^/]+/?$"
)


def read_checksums(directory):
    """Read sha256sums (or md5sums/MD5SUMS fallback), return (type_label, {name: hash})."""
    sums = {}
    for name, label in [("sha256sums", "sha256sum"), ("md5sums", "md5sum"),
                        ("MD5SUMS", "md5sum")]:
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                m = re.match(r"^([a-f0-9]+) [* ](.+)$", line)
                if m:
                    sums[m.group(2)] = m.group(1)
                    continue
                m = re.match(r"^SHA256\((.+)\)= ([a-f0-9]+)$", line)
                if m:
                    sums[m.group(1)] = m.group(2)
        if sums:
            return label, sums
    return "sha256sum", {}


def find_prefix(entries, virt_path):
    """Find the most common image filename prefix based on target/subtarget."""
    m = re.search(r"/([^0-9][^/]+)/([^/]+)/?$", virt_path)
    if m:
        target, subtarget = m.group(1), m.group(2)
    else:
        m = re.search(r"/([^/]+)/?$", virt_path)
        target = m.group(1) if m else ""
        subtarget = ""

    prefixes = Counter()
    for entry in entries:
        base = os.path.basename(entry)
        if subtarget:
            i = base.find(f"-{target}-{subtarget}-")
            if i > 0:
                prefixes[base[: i + len(f"-{target}-{subtarget}-")]] += 1
                continue
        i = base.find(f"-{target}-")
        if i > 0:
            prefixes[base[: i + len(f"-{target}-")]] += 1

    prefix = prefixes.most_common(1)[0][0] if prefixes else ""
    tuple_name = f"{target}/{subtarget}" if subtarget else target
    return prefix, tuple_name


def format_size(nbytes):
    """Format bytes into human-readable size."""
    if nbytes >= 1073741824:
        return f"{nbytes / 1073741824:.1f} GB"
    if nbytes >= 1048576:
        return f"{nbytes / 1048576:.1f} MB"
    if nbytes >= 1024:
        return f"{nbytes / 1024:.1f} KB"
    return f"{nbytes} B"


def file_info(path):
    """Return (size_str, date_str) for a file."""
    try:
        st = os.stat(path)
    except OSError:
        return "-", "-"
    date = time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))
    if os.path.isdir(path):
        return "-", date
    return format_size(st.st_size), date


def breadcrumb(virt_path):
    """Breadcrumb with relative links, so pages work under any path prefix."""
    parts = [p for p in virt_path.split("/") if p]
    up = lambda n: ("../" * n or "./") + DIR_INDEX

    pieces = []
    for i, part in enumerate(parts):
        href = up(len(parts) - 1 - i)
        pieces.append(f'<a href="{href}">{html.escape(part)}</a>')

    root_href = html.escape(ROOT_URL) if ROOT_URL else up(len(parts))
    root = f'<a href="{root_href}"><em>(root)</em></a>'
    return f"{LOGO_IMG} Index of {' / '.join([root] + pieces)} /"


def header(virt_path, warning=""):
    lines = [
        f"<!DOCTYPE html>\n<html><head>\n"
        f'<meta charset="utf-8">\n'
        f'<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"{STYLE_HTML}\n"
        f"<title>Index of {html.escape(virt_path)}</title></head>\n"
        f"<body>\n<h1>{breadcrumb(virt_path)}</h1>\n<hr>"
    ]
    if warning:
        lines.append(f'<p class="warning"><b>Warning:</b> {html.escape(warning)}</p>')
    return "\n".join(lines)


def link_name(entry):
    """Relative link target for a listing entry.

    With --link-symlinks, a symlinked directory links to its target (e.g.
    releases/19.07.0/packages -> ../packages-19.07), for storage without
    symlinks such as S3, where the target is uploaded only once.
    """
    if LINK_SYMLINKS and os.path.islink(entry) and os.path.isdir(entry):
        parent = os.path.realpath(os.path.dirname(entry))
        return os.path.relpath(os.path.realpath(entry), parent)
    return os.path.basename(entry)


def row(name, is_dir, checksum, size, date):
    """Render one <tr>. name is the displayed label, href is always the full basename."""
    return row_with_href(name, name, is_dir, checksum, size, date)


def row_with_href(display, href, is_dir, checksum, size, date):
    if is_dir:
        href_str = html.escape(href) + "/" + DIR_INDEX
        label = html.escape(display) + "/"
        size = "-"
        checksum = "-"
    else:
        href_str = html.escape(href)
        label = html.escape(display)

    if checksum and checksum != "-":
        chk_td = (
            f'<td class="sh" title="{checksum}">'
            f'<span class="chk" onclick="copyHash(this)">{checksum}</span></td>'
        )
    else:
        chk_td = f'<td class="sh">-</td>'
    return (
        f'  <tr><td class="n"><a href="{href_str}">{label}</a></td>'
        f'{chk_td}<td class="s">{size}</td><td class="d">{date}</td></tr>'
    )



def generate_target_page(directory, virt_path, entries, checksums, checktype, footer="", warning=""):
    prefix, tuple_name = find_prefix(entries, virt_path)

    images, metas = [], []
    for e in entries:
        base = os.path.basename(e)
        if prefix and base.startswith(prefix) and not METAFILE_RE.search(base):
            images.append(e)
        else:
            metas.append(e)

    lines = [header(virt_path, warning)]

    lines.append(
        f"  <h2>Image Files</h2>\n"
        f"  <p>These are the image files for the <b>{html.escape(tuple_name)}</b> target.\n"
        f"  Check that the {checktype} of the file you downloaded matches the {checktype} below.<br/>\n"
        f"  <i>Shortened image file names below have the same prefix: "
        f"<code>{html.escape(prefix)}...</code></i></p>"
    )

    lines.append("<table>")
    lines.append(
        f'  <tr><th class="n">Image for your Device</th><th class="sh">{checktype}</th>'
        f'<th class="s">File Size</th><th class="d">Date</th></tr>'
    )
    for e in images:
        base = os.path.basename(e)
        size, date = file_info(e)
        display = base[len(prefix):] if prefix and base.startswith(prefix) else base
        chk = checksums.get(base, "-")
        lines.append(row_with_href(display, link_name(e), os.path.isdir(e), chk, size, date))
    lines.append("</table>")

    lines.append(
        f"  <h2>Supplementary Files</h2>\n"
        f"  <p>These are supplementary resources for the <b>{html.escape(tuple_name)}</b> target.\n"
        f"  They include build tools, the imagebuilder, {checktype}, GPG signature file, "
        f"and other useful files.</p>"
    )

    lines.append("<table>")
    lines.append(
        f'  <tr><th class="n">Filename</th><th class="sh">{checktype}</th>'
        f'<th class="s">File Size</th><th class="d">Date</th></tr>'
    )
    for e in metas:
        base = os.path.basename(e)
        size, date = file_info(e)
        chk = checksums.get(base, "-")
        lines.append(row_with_href(base, link_name(e), os.path.isdir(e), chk, size, date))
    lines.append("</table>")

    if footer:
        lines.append(footer)
    lines.append(COPY_SCRIPT)
    lines.append("</body></html>")
    return "\n".join(lines)


SEARCH_HTML = (
    '<div id="device-search" hidden>'
    '<input id="ds-input" type="text" placeholder="Search for your device (e.g. Archer C7, GL-MT6000)...">'
    '<p id="ds-status" hidden></p>'
    '<div id="ds-results"></div>'
    '</div>'
)


def has_profiles(targets_dir):
    """True if any targets/<target>/<subtarget>/profiles.json exists.

    The device search needs .overview.json, which is built from these; older
    releases (before 19.07.4) have none, so the search is left out there.
    """
    try:
        targets = os.listdir(targets_dir)
    except OSError:
        return False
    for target in targets:
        try:
            subtargets = os.listdir(os.path.join(targets_dir, target))
        except OSError:
            continue
        for subtarget in subtargets:
            if os.path.isfile(os.path.join(targets_dir, target, subtarget, "profiles.json")):
                return True
    return False


def generate_directory_page(directory, virt_path, entries, footer="", warning=""):
    lines = [header(virt_path, warning)]
    search = virt_path.rstrip("/").endswith("/targets") and has_profiles(directory)
    if search:
        lines.append(SEARCH_HTML)
    lines.append("<table>")
    lines.append(
        '  <tr><th class="n">File Name</th>'
        '<th class="s">File Size</th><th class="d">Date</th></tr>'
    )
    for e in entries:
        base = os.path.basename(e)
        size, date = file_info(e)
        is_dir = os.path.isdir(e)
        if is_dir:
            lines.append(
                f'  <tr><td class="n"><a href="{html.escape(link_name(e))}/{DIR_INDEX}">'
                f"{html.escape(base)}/</a></td>"
                f'<td class="s">-</td><td class="d">{date}</td></tr>'
            )
        else:
            lines.append(
                f'  <tr><td class="n"><a href="{html.escape(base)}">'
                f"{html.escape(base)}</a></td>"
                f'<td class="s">{size}</td><td class="d">{date}</td></tr>'
            )
    lines.append("</table>")
    if footer:
        lines.append(footer)
    if search:
        lines.append(SEARCH_SCRIPT)
    lines.append("</body></html>")
    return "\n".join(lines)


def list_entries(directory, virt_path):
    """List visible entries, dirs first, then alphabetical."""
    try:
        names = os.listdir(directory)
    except OSError:
        return []

    entries = []
    for name in names:
        if name in (".", ".."):
            continue
        if HIDDEN_RE.search(virt_path + name):
            continue
        entries.append(os.path.join(directory, name))

    entries.sort(key=lambda e: (not os.path.isdir(e), os.path.basename(e).lower()))
    return entries


def virt_path_for(directory):
    """Derive the virtual URL path from a physical directory path."""
    if TREE_TOP and VIRT_TOP:
        rel = os.path.relpath(os.path.abspath(directory), TREE_TOP)
        virt = VIRT_TOP.strip("/") + ("" if rel == "." else "/" + rel)
        return "/" + virt.strip("/") + "/" if virt.strip("/") else "/"
    parts = directory.rstrip("/").split("/")
    for i, p in enumerate(parts):
        if p in ANCHOR_DIRS:
            return "/" + "/".join(parts[i:]) + "/"
    if TREE_TOP:
        # No anchor dir in the path: name pages relative to the given
        # directory instead of leaking the full filesystem path
        rel = os.path.relpath(os.path.abspath(directory), TREE_TOP)
        virt = os.path.basename(TREE_TOP) + ("" if rel == "." else "/" + rel)
        return "/" + virt + "/"
    return "/" + "/".join(parts) + "/"


def output_dir_for(source_dir):
    """Map a source directory to its output directory.

    When OUTPUT_ROOT is set, output goes to OUTPUT_ROOT/<virt_path>, or in
    directory mode to OUTPUT_ROOT/<path relative to the given directory>.
    Otherwise, output goes alongside the source data.
    """
    if not OUTPUT_ROOT:
        return source_dir
    if TREE_TOP:
        rel = os.path.relpath(os.path.abspath(source_dir), TREE_TOP)
        return os.path.normpath(os.path.join(OUTPUT_ROOT, rel))
    virt = virt_path_for(source_dir)
    return os.path.join(OUTPUT_ROOT, virt.strip("/"))


def atomic_write(out_dir, filename, content):
    """Atomically write a file, creating directories as needed."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, filename)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, path)


def generate_for_directory(directory):
    """Generate index.html and index.main.html for a single directory."""
    if not directory.endswith("/"):
        directory += "/"

    virt_path = virt_path_for(directory)
    checktype, checksums = read_checksums(directory)
    entries = list_entries(directory, virt_path)

    if ASSET_LOCAL and TREE_TOP:
        # e.g. "../.." from <top>/targets/x86/ to <top>/
        use_asset_url(os.path.relpath(TREE_TOP, os.path.abspath(directory)))

    # The warning concerns a release, so keep it off the anchor listing
    # (e.g. releases/) which lists all releases
    _, anchor_dir = find_release_root(directory)
    warning = WARNING if os.path.realpath(directory) != anchor_dir else ""

    if TARGET_RE.search(virt_path):
        gen = lambda f="": generate_target_page(directory, virt_path, entries, checksums, checktype, footer=f, warning=warning)
    else:
        gen = lambda f="": generate_directory_page(directory, virt_path, entries, footer=f, warning=warning)

    out_dir = output_dir_for(directory)
    atomic_write(out_dir, "index.html", gen())
    atomic_write(out_dir, "index.main.html", gen(FOOTER_MAIN_HTML))


ANCHOR_DIRS = {"releases", "snapshots", "whiterussian", "kamikaze", "backfire",
               "attitude_adjustment", "barrier_breaker", "chaos_calmer"}


def find_release_root(directory):
    """Find the release root and anchor directory from a target directory path.

    For /home/mirror/downloads/releases/24.10.5/targets/mediatek/filogic/
    returns ("/home/mirror/downloads/releases/24.10.5",
             "/home/mirror/downloads/releases")

    For snapshots, the release root IS the anchor dir.
    """
    parts = os.path.realpath(directory).rstrip("/").split("/")
    for i, p in enumerate(parts):
        if p in ANCHOR_DIRS:
            anchor = "/".join(parts[:i + 1])
            if p in ("releases",):
                # release root is one level deeper: releases/<version>/
                if i + 1 < len(parts):
                    return "/".join(parts[:i + 2]), anchor
            elif p in ("snapshots",):
                return anchor, anchor
            else:
                # legacy codenames: codename/<version>/
                if i + 1 < len(parts):
                    return "/".join(parts[:i + 2]), anchor
            return anchor, anchor
    return None, None


def generate_parent_pages(directory, release_root, anchor_dir):
    """Walk up from directory's parent to anchor_dir, regenerating dir pages."""
    directory = os.path.realpath(directory).rstrip("/")
    release_root = os.path.realpath(release_root).rstrip("/")
    anchor_dir = os.path.realpath(anchor_dir).rstrip("/")

    current = os.path.dirname(directory)
    while len(current) >= len(anchor_dir) and current.startswith(anchor_dir):
        generate_for_directory(current)
        if current == anchor_dir:
            break
        current = os.path.dirname(current)


def atomic_write_json(out_dir, filename, data):
    """Atomically write a JSON file."""
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, filename)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(tmp, path)


def generate_json_files(release_root):
    """Generate .targets.json and .overview.json from profiles.json files."""
    targets_dir = os.path.join(release_root, "targets")
    if not os.path.isdir(targets_dir):
        return

    profiles_data = []
    for arch in sorted(os.listdir(targets_dir)):
        arch_dir = os.path.join(targets_dir, arch)
        if not os.path.isdir(arch_dir):
            continue
        for subtarget in sorted(os.listdir(arch_dir)):
            pj = os.path.join(arch_dir, subtarget, "profiles.json")
            if not os.path.isfile(pj):
                continue
            try:
                with open(pj, encoding="utf-8") as f:
                    profiles_data.append(json.load(f))
            except (json.JSONDecodeError, OSError):
                continue

    if not profiles_data:
        return

    # .targets.json: {target: arch_packages}
    targets = {}
    for pd in profiles_data:
        targets[pd["target"]] = pd["arch_packages"]

    # .overview.json: {release, profiles: [{id, titles, target}]}
    overview = {
        "release": profiles_data[0]["version_number"],
        "profiles": [],
    }
    for pd in profiles_data:
        target = pd["target"]
        for pid, pdata in pd.get("profiles", {}).items():
            overview["profiles"].append({
                "id": pid,
                "titles": pdata.get("titles", []),
                "target": target,
            })

    out_dir = output_dir_for(release_root)
    atomic_write_json(out_dir, ".targets.json", targets)
    atomic_write_json(out_dir, ".overview.json", overview)


def inside(path, top):
    return path == top or path.startswith(top.rstrip("/") + "/")


def generate_tree(top):
    """One-off mode: generate pages for every directory below top.

    With OUTPUT_ROOT the output mirrors top and only covers top itself: no
    parent pages, and JSON only for release roots inside top.  Symlinked
    directories are not descended into (see --link-symlinks).
    """
    release_roots = set()
    for directory, dirs, _ in os.walk(top):
        if NO_RECURSE:
            dirs[:] = []
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith(".")
            # don't descend into the output dir if it lies inside top
            and not (OUTPUT_ROOT and os.path.realpath(os.path.join(directory, d)) == OUTPUT_ROOT))
        generate_for_directory(directory)
        release_root, _ = find_release_root(directory)
        if release_root:
            release_roots.add(release_root)
    if not release_roots:
        # No anchor dir in the path: treat the given directory as the release
        release_roots.add(top)

    if not OUTPUT_ROOT:
        release_root, anchor_dir = find_release_root(top)
        if release_root:
            generate_parent_pages(top, release_root, anchor_dir)
    for release_root in sorted(release_roots):
        if not OUTPUT_ROOT or inside(release_root, top):
            generate_json_files(release_root)


def main():
    global OUTPUT_ROOT, TREE_TOP, VIRT_TOP, NO_RECURSE, LINK_SYMLINKS, WARNING, DIR_INDEX, ROOT_URL, ASSET_LOCAL

    parser = argparse.ArgumentParser(
        description="Generate static index.html pages for OpenWrt downloads.")
    parser.add_argument(
        "path",
        help="sha256sums file (generate its directory and parents) or "
             "directory (recursively generate everything below it)")
    parser.add_argument(
        "--output-root", metavar="DIR",
        help="write generated files to DIR instead of alongside the data: "
             "DIR/<virtual path>/ for a sha256sums file, or mirroring the "
             "given directory 1:1 in directory mode")
    parser.add_argument(
        "--virt-path", metavar="PATH", default="",
        help="directory mode: URL path of the given directory used in titles "
             "and breadcrumbs (e.g. / or /releases/), instead of detecting it "
             "from anchor directory names")
    parser.add_argument(
        "--no-recurse", action="store_true",
        help="directory mode: only generate the given directory itself")
    parser.add_argument(
        "--link-symlinks", action="store_true",
        help="link symlinked directories to their target instead of through "
             "the symlink, for storage without symlinks (e.g. S3)")
    parser.add_argument(
        "--asset-url", metavar="URL", default="",
        help="reference style.css, search.js and openwrt_logo.svg below URL "
             "instead of embedding them into every page")
    parser.add_argument(
        "--asset-local", action="store_true",
        help="directory mode: reference style.css, search.js and "
             "openwrt_logo.svg in the given directory with relative links "
             "instead of embedding them (copy them there yourself)")
    parser.add_argument(
        "--root-url", metavar="URL", default="",
        help="link the (root) breadcrumb to URL, e.g. an overview page "
             "hosted elsewhere")
    parser.add_argument(
        "--link-index", action="store_true",
        help="link directories as dir/index.html instead of dir/, for "
             "hosting without directory index support (e.g. S3)")
    parser.add_argument(
        "--unsupported", action="store_true",
        help="show an 'unsupported release, use with caution' banner on "
             "the release pages")
    parser.add_argument(
        "--warning", metavar="TEXT", default="",
        help="show a warning banner with custom TEXT on the release pages")
    args = parser.parse_args()

    if args.output_root:
        OUTPUT_ROOT = os.path.realpath(args.output_root)
    VIRT_TOP = args.virt_path
    NO_RECURSE = args.no_recurse
    LINK_SYMLINKS = args.link_symlinks
    if args.link_index:
        DIR_INDEX = "index.html"
    ROOT_URL = args.root_url
    if args.asset_url:
        use_asset_url(args.asset_url)
    ASSET_LOCAL = args.asset_local
    WARNING = args.warning or (DEFAULT_WARNING if args.unsupported else "")

    path = os.path.abspath(args.path)
    if os.path.isdir(path):
        TREE_TOP = os.path.realpath(path)
        generate_tree(TREE_TOP)
        return
    if not os.path.isfile(path):
        parser.error(f"{path} is not a file or directory")

    directory = os.path.dirname(path)

    # Find release root for locking and parent page generation
    release_root, anchor_dir = find_release_root(directory)

    # Single lock per release serializes concurrent inotify events
    lock_fd = None
    if release_root:
        lock_dir = output_dir_for(release_root)
        os.makedirs(lock_dir, exist_ok=True)
        lock_path = os.path.join(lock_dir, ".lock")
        lock_fd = open(lock_path, "w")
        fcntl.flock(lock_fd, fcntl.LOCK_EX)

    try:
        # 1. Generate the target page
        generate_for_directory(directory)

        if release_root:
            # 2. Regenerate parent directory pages
            generate_parent_pages(directory, release_root, anchor_dir)

            # 3. Generate .overview.json and .targets.json
            generate_json_files(release_root)
    finally:
        if lock_fd:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
            lock_fd.close()


if __name__ == "__main__":
    main()
