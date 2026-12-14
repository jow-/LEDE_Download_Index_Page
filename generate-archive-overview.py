#!/usr/bin/env python3
"""
generate-archive-overview.py - Generate a single overview page for the
release archive in object storage, linking into one bucket per series.

Usage:
    generate-archive-overview.py [--base-url URL] [--bucket-prefix PREFIX]
                                 [--list FILE] OUTPUT_DIR

Reads the release folders from archive-releases.txt (no access to the data
needed) and writes, mirroring the object storage layout:

    OUTPUT_DIR/index.html               general overview, grouped by series
                                        (newest first), linking e.g. 19.07.10
                                        to <base-url>/<prefix>19-07/19.07.10/,
                                        or <release-url>/19.07.10/ if given
    OUTPUT_DIR/<prefix>19-07/index.html per-series overview for the bucket
                                        root, with relative links

Pages are self-contained (CSS and logo embedded).  The general overview can
be hosted anywhere; pass its URL as --overview-url to link back to it from
the per-series pages.
"""

import argparse
import base64
import html
import os
import re
from collections import defaultdict

ASSET_DIR = os.path.dirname(os.path.abspath(__file__))

WARNING = (
    "These releases are no longer supported and do not receive security "
    "updates. Use them with caution and upgrade to a supported release if possible."
)


def read_asset(name, mode="r"):
    with open(os.path.join(ASSET_DIR, name), mode) as f:
        return f.read()


def read_list(path):
    names = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            names.extend(line.split("#", 1)[0].split())
    return names


RELEASE_RE = re.compile(r"^(\d\d)\.(\d\d)\.(\d+)(?:-rc(\d+))?$")
EXTRA_RE = re.compile(r"^(packages|faillogs)-(\d\d\.\d\d)$")


def release_key(name):
    """Sort key: 19.07.10 > 19.07.9 > 19.07.0 > 19.07.0-rc1."""
    m = RELEASE_RE.match(name)
    major, minor, patch, rc = m.groups()
    return (int(major), int(minor), int(patch), rc is None, int(rc or 0))


def group(names):
    """Return {series: (releases newest first, extra folders)}."""
    releases, extras = defaultdict(list), defaultdict(list)
    for name in names:
        m = RELEASE_RE.match(name)
        if m:
            releases[f"{m.group(1)}.{m.group(2)}"].append(name)
            continue
        m = EXTRA_RE.match(name)
        if m:
            extras[m.group(2)].append(name)
        # anything else (e.g. faillogs, SNAPSHOTs) has no series bucket
    return {
        s: (sorted(releases[s], key=release_key, reverse=True), sorted(extras[s]))
        for s in sorted(set(releases) | set(extras), reverse=True)
    }


def page(title, body, asset_url=""):
    """asset_url: reference style.css and the logo there instead of
    embedding them."""
    if asset_url:
        url = html.escape(asset_url.rstrip("/"))
        style_html = f'<link rel="stylesheet" href="{url}/style.css">\n'
        logo = f"{url}/openwrt_logo.svg"
    else:
        style_html = f"<style>\n{read_asset('style.css')}</style>\n"
        logo = "data:image/svg+xml;base64," + base64.b64encode(
            read_asset("openwrt_logo.svg", "rb")).decode("ascii")
    return "\n".join([
        "<!DOCTYPE html>\n<html lang=\"en\"><head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"{style_html}"
        f"<title>{html.escape(title)}</title></head>\n<body>\n"
        f'<h1><img src="{logo}" width="40" height="48" alt="OpenWrt"> '
        f"{html.escape(title)}</h1>\n<hr>",
        f'<p class="warning"><b>Warning:</b> {html.escape(WARNING)}</p>',
    ] + body + ["</body></html>"])


def series_title(series):
    # 17.01 was released under the LEDE name
    return ("LEDE" if series == "17.01" else "OpenWrt") + " " + series


def table(rows):
    lines = ["<table>", '  <tr><th class="n">Release</th></tr>']
    for href, label in rows:
        lines.append(f'  <tr><td class="n"><a href="{html.escape(href)}">'
                     f"{html.escape(label)}/</a></td></tr>")
    lines.append("</table>")
    return lines


CURRENT_HTML = ('<p>Current releases are available at '
                '<a href="https://downloads.openwrt.org/">downloads.openwrt.org</a>.</p>')


def bucket_name(bucket_prefix, series):
    return bucket_prefix + series.replace(".", "-")


def release_href(base_url, bucket, name, release_url):
    """Link to a release: <release_url>/<name>/ (e.g. the CDN's /releases/)
    if given, else directly into the bucket."""
    if release_url:
        return f"{release_url}/{name}/"
    return f"{base_url}/{bucket}/{name}/index.html"


def generate(groups, base_url, bucket_prefix, asset_url="", release_url=""):
    """General overview: all series, absolute links to the releases."""
    body = [CURRENT_HTML]
    for series, (releases, extras) in groups.items():
        bucket = bucket_name(bucket_prefix, series)
        body.append(f"<h2>{html.escape(series_title(series))}</h2>")
        body.extend(table(
            (release_href(base_url, bucket, name, release_url), name)
            for name in releases + extras))
    return page("OpenWrt release archive", body, asset_url)


def generate_series(series, releases, extras, overview_url, asset_url="",
                    release_url=""):
    """Per-series overview for the bucket root; relative links into the
    bucket, or to <release_url>/<name>/ if given."""
    body = []
    if overview_url:
        body.append(f'<p>Other releases: <a href="{html.escape(overview_url)}">'
                    "OpenWrt release archive</a>. " + CURRENT_HTML[3:])
    else:
        body.append(CURRENT_HTML)
    body.extend(table(
        (f"{release_url}/{name}/" if release_url else f"{name}/index.html", name)
        for name in releases + extras))
    return page(series_title(series) + " archive", body, asset_url)


def write(out_dir, content):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, "index.html")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(path + ".tmp", path)
    print(f"Wrote {path}")


def main():
    parser = argparse.ArgumentParser(
        description="Generate the release archive overview page.")
    parser.add_argument("output_dir", help="directory to write index.html to")
    parser.add_argument(
        "--base-url", default="https://downloads.openwrt.org",
        help="URL the buckets are below, i.e. the CDN's bucket paths "
             "(default: %(default)s)")
    parser.add_argument(
        "--bucket-prefix", default="openwrt-",
        help="bucket name prefix, followed by the series with - instead of . "
             "(default: %(default)s, e.g. openwrt-19-07)")
    parser.add_argument(
        "--overview-url", default="",
        help="URL of the general overview, linked from the per-series pages")
    parser.add_argument(
        "--asset-url", default="",
        help="reference style.css and openwrt_logo.svg below this URL "
             "instead of embedding them")
    parser.add_argument(
        "--release-url", default="",
        help="link releases as <URL>/<release>/ (e.g. "
             "https://downloads.openwrt.org/releases) instead of directly "
             "into the buckets")
    parser.add_argument(
        "--bucket-assets", action="store_true",
        help="per-series pages reference the assets in their own bucket "
             "(<base-url>/<bucket>/style.css), so each bucket is self-contained; "
             "--asset-url then only applies to the general overview")
    parser.add_argument(
        "--list", default=os.path.join(ASSET_DIR, "archive-releases.txt"),
        help="release list (default: archive-releases.txt)")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    groups = group(read_list(args.list))
    write(args.output_dir,
          generate(groups, base_url, args.bucket_prefix, args.asset_url,
                   args.release_url.rstrip("/")))
    for series, (releases, extras) in groups.items():
        bucket = bucket_name(args.bucket_prefix, series)
        asset_url = f"{base_url}/{bucket}" if args.bucket_assets else args.asset_url
        write(os.path.join(args.output_dir, bucket),
              generate_series(series, releases, extras, args.overview_url, asset_url,
                              args.release_url.rstrip("/")))


if __name__ == "__main__":
    main()
