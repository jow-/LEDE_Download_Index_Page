# OpenWrt Download Page Generator

Generates static `index.html` files for the OpenWrt firmware download server
(`downloads.openwrt.org`).

## How it works

`generate-index.py` takes a path to a `sha256sums` file and generates an
`index.html` for that directory. It is designed to be called from an inotify
watcher whenever a `sha256sums` file is created or modified.

```shell
python3 generate-index.py --output-root /home/mirror/generated \
  /home/mirror/downloads/releases/24.10.5/targets/ath79/generic/sha256sums
```

The `--output-root` flag separates generated HTML/JSON from the download data
tree, so `rsync --delete` on the data directory won't remove generated pages.
Without `--output-root`, files are written alongside the data.

For **target directories** (paths matching `/targets/<arch>/<subtarget>/`), the
page splits files into "Image Files" and "Supplementary Files" tables, trims the
common filename prefix for readability, and displays sha256 checksums inline.

For **generic directories** (e.g. `/releases/24.10.5/targets/mediatek/`), it
produces a simple file listing with name, size, and date.

In addition to the target page itself, the script:
- Generates all **parent directory pages** up to the anchor directory (e.g.
  `releases/`)
- Generates **`.overview.json`** and **`.targets.json`** at the release root by
  aggregating per-target `profiles.json` files

Pages are fully self-contained: CSS, JavaScript and the logo are embedded in
each `index.html`, and all links are relative. A generated tree can therefore
be moved into the data directory, synced to mirrors or archived as-is.

### One-off generation (e.g. before archiving an old release)

Pass a directory instead of a `sha256sums` file to recursively generate pages
for every directory below it (plus the JSON files). With `--output-root`, the
output folder mirrors the given folder 1:1. Only the given folder is
covered, and the source tree is never written to:

```shell
python3 generate-index.py --output-root /tmp/generated --unsupported \
  /home/mirror/downloads/releases/19.07.10
# /tmp/generated/index.html                      -> index of 19.07.10/
# /tmp/generated/targets/ath79/generic/index.html -> ...
# upload the pages next to the files, e.g.
aws s3 sync /tmp/generated/ s3://bucket/releases/19.07.10/
```

For hosting without directory index support (e.g. plain S3), add
`--link-index` so links to directories point at `dir/index.html` instead of
`dir/`. As S3 has no symlinks, `--link-symlinks` links a symlinked directory
such as `19.07.0/packages -> ../packages-19.07` to its target instead of
through the symlink, so shared folders are stored only once (upload the data
without following symlinks, e.g. plain `rclone copy` without `-L`).

### Release archive in object storage

The archived releases are listed in `archive-releases.txt`, stored in one
bucket per series (`openwrt-19-07`, ...). `generate-releases.sh` generates the
pages for all of them (with `--link-index`, `--link-symlinks`, and
`--unsupported` for end-of-life series) plus the overviews, and uploads them
with rclone if a remote is given:

```shell
sudo -u mirror ./generate-releases.sh /home/mirror/downloads/releases \
  /tmp/archive hetzner: --dry-run   # drop --dry-run to upload
# only some series (the general overview is always included):
sudo -u mirror ./generate-releases.sh --only 17.01,18.06 \
  /home/mirror/downloads/releases /tmp/archive hetzner: --dry-run
# upload already generated pages again, without regenerating:
sudo -u mirror ./upload-archive.sh /tmp/archive hetzner: --dry-run
```

The output mirrors the storage (`/tmp/archive/openwrt-19-07/19.07.10/...`).
The general overview goes to the `openwrt-overview` bucket; the "(root)"
breadcrumb of every archive page (`--root-url`) and the per-series overviews
link to it. `style.css`, `search.js` and `openwrt_logo.svg` are stored at the
root of every bucket (and of `openwrt-overview`) and referenced by its pages
(`--asset-url`) instead of being embedded, so each bucket is self-contained
and a directory page shrinks from ~14 KB to ~1 KB. Pages are titled
`/releases/<release>/` (`--virt-path`), so the data may be in any folder,
e.g. `/home/mirror/archives/lede-17.01`.
Only the generated indexes are ever uploaded, never data files: rclone is
restricted to `index.html`, `.overview.json` and `.targets.json` with
`--include` rules, whatever else is in the output folder. The data must already
be in the buckets.

`generate-archive-overview.py OUTPUT_DIR` (called by `generate-releases.sh`,
but also usable alone) turns the list into a single
self-contained overview page, grouped by series, linking into one bucket per
series (`https://nbg1.your-objectstorage.com/openwrt-19-07/19.07.10/index.html`;
see `--base-url` and `--bucket-prefix`), plus a per-series overview for each
bucket root (`OUTPUT_DIR/openwrt-19-07/index.html`, relative links, linking
back to the general overview with `--overview-url`). It doesn't need the data.

`--virt-path PATH` sets the URL path shown in titles and
breadcrumbs when it can't be derived from the directory names.

Without `--output-root` the pages are written directly next to the files, and
the parent directory pages up to e.g. `releases/` are regenerated too.

`--unsupported` adds a banner ("This release is no longer supported ... use it
with caution") to every page of the release; use `--warning TEXT` for a custom
message. Both options work in either mode.

Two HTML files are written per directory: `index.html` (for mirrors) and
`index.main.html` (for the primary server, includes a Fastly CDN footer). Nginx
is configured to prefer `index.main.html`.

## Scripts

| Script                 | Purpose                                                                  |
| ---------------------- | ------------------------------------------------------------------------ |
| `generate-index.py`    | Target pages, parent directory pages, `.overview.json`/`.targets.json`   |
| `generate-homepage.py` | Root landing page from `.versions.json`                                  |

## Requirements

- Python 3.6+ (stdlib only, no external dependencies)

## Deployment

On the production server, nginx uses a two-root overlay: generated HTML/JSON
from `/home/mirror/generated/` with a `try_files` fallback to
`/home/mirror/downloads/` for actual files. This lets `rsync --delete` manage
the data directory without affecting generated pages.

`generate-index.py` is triggered by an inotify watcher on `sha256sums` changes;
`generate-homepage.py` is triggered on `.versions.json` changes. See
`inotify-example.sh` for a sample watcher script and `nginx-snippet.conf` for
the full nginx configuration.

## Testing

```bash
./test.sh
open docs/generated/releases/24.10.5/targets/mediatek/filogic/index.html
```

`test.sh` builds a complete static site in `docs/` from the sample data in
`data/` (5 devices). The output in `docs/` is gitignored.

To test with a local nginx server:

```bash
./test.sh serve
# opens http://localhost:8080
```

## Demo

A CI workflow deploys the generated site to GitHub Pages on every push to
`staging`. Set the Pages source to "GitHub Actions" in repository settings.
