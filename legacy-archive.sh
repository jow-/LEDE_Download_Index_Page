#!/bin/sh
# Move the pre-LEDE releases (whiterussian ... chaos_calmer) from
# archive.openwrt.org into the object storage bucket openwrt-legacy, served
# via the CDN as https://downloads.openwrt.org/<codename>/... (same paths as
# on archive.openwrt.org).
#
# Usage:
#   ./legacy-archive.sh [--no-download] [--pages-only] <data dir> <output dir>
#       [<rclone remote> [<rclone flags>...]]
#
# Example:
#   sudo -u mirror ./legacy-archive.sh /home/mirror/archives/legacy \
#       /tmp/legacy hetzner:
#
# For each codename this
#   1. downloads it from archive.openwrt.org into <data dir>/<codename>/
#      (incremental: a re-run only fetches what is missing),
#   2. generates the index pages into <output dir>/<codename>/,
#   3. with an rclone remote, uploads the release files to
#      <remote>openwrt-legacy/<codename>/ (unlike the other archive buckets,
#      this one holds the data; files already there are skipped) and then
#      the pages: index.html and the assets (style.css, search.js,
#      openwrt_logo.svg at each codename root, referenced relatively).
#
#   --no-download  skip step 1, use what is in <data dir>
#   --pages-only   in step 3, upload only the pages, not the release files
#
# Arguments after the remote are passed to rclone, e.g. --dry-run.
# CODENAMES limits the codenames, e.g. CODENAMES=kamikaze.

set -eu

DOWNLOAD=1
UPLOAD_DATA=1
while [ $# -gt 0 ]; do
    case "$1" in
        --no-download) DOWNLOAD=""; shift ;;
        --pages-only) UPLOAD_DATA=""; shift ;;
        -*) echo "unknown option $1" >&2; exit 1 ;;
        *) break ;;
    esac
done

if [ $# -lt 2 ]; then
    echo "Usage: $0 [--no-download] [--pages-only] <data dir> <output dir> [<rclone remote> [<rclone flags>...]]" >&2
    exit 1
fi

DATA_DIR=$1
OUTPUT_DIR=$2
REMOTE=${3:-}
shift $(($# < 3 ? $# : 3))
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SOURCE_URL=${SOURCE_URL:-https://archive.openwrt.org}
SITE_URL=${SITE_URL:-https://downloads.openwrt.org}
SITE_URL=${SITE_URL%/}
BUCKET=${BUCKET:-openwrt-legacy}
CODENAMES=${CODENAMES:-whiterussian kamikaze backfire attitude_adjustment barrier_breaker chaos_calmer}

if [ -n "$DOWNLOAD" ]; then
    for cn in $CODENAMES; do
        echo "download $cn"
        # rclone's http backend follows the directory listing links.
        # The archived files never change, so skip the ones we have
        # (--ignore-existing) and don't HEAD every file for its size and
        # date (--http-no-head): a re-run only fetches the listings. The
        # trailing / marks the path as a directory; without HEAD, rclone
        # would take "kamikaze" for a file and save the listing page.
        rclone copy -P --http-url "$SOURCE_URL" --http-no-head --ignore-existing \
            --checkers 16 ":http:$cn/" "$DATA_DIR/$cn" "$@"
    done
fi

failed=""
for cn in $CODENAMES; do
    src="$DATA_DIR/$cn"
    if [ ! -d "$src" ]; then
        echo "skip $cn: $src is not a directory (download failed?)" >&2
        continue
    fi
    echo "generate $cn"
    # Directory mode, one codename at a time, so the assets copied to the
    # codename root are referenced relatively as /<codename>/style.css
    if ! python3 "$SCRIPT_DIR/generate-index.py" --output-root "$OUTPUT_DIR/$cn" \
            --link-symlinks --root-url "$SITE_URL/" --asset-local \
            --virt-path "/$cn/" --unsupported "$src"; then
        echo "FAILED $cn" >&2
        failed="$failed $cn"
        continue
    fi
    cp "$SCRIPT_DIR/style.css" "$SCRIPT_DIR/search.js" "$SCRIPT_DIR/openwrt_logo.svg" \
        "$OUTPUT_DIR/$cn/"
done

if [ -n "$failed" ]; then
    echo "Failed:$failed" >&2
    echo "Not uploading, fix the failures first" >&2
    exit 1
fi

[ -n "$REMOTE" ] || { echo "Done, pages are in $OUTPUT_DIR/"; exit 0; }

for cn in $CODENAMES; do
    [ -d "$OUTPUT_DIR/$cn" ] || continue
    if [ -n "$UPLOAD_DATA" ]; then
        echo "upload data $cn"
        # the release files; index pages come from the generated tree.
        # They never change: skip what is in the bucket already, which only
        # needs the bucket listing (no HEAD per object for its mtime).
        rclone copy -P --s3-no-check-bucket --ignore-existing --checkers 32 \
            --exclude index.html --exclude index.main.html \
            "$@" "$DATA_DIR/$cn" "$REMOTE$BUCKET/$cn"
    fi
    echo "upload pages $cn"
    # --checksum: compare MD5 against the ETag from the listing instead of
    # the mtime (a HEAD per object); regenerated but unchanged pages are
    # skipped too.
    rclone copy -P --s3-no-check-bucket --checksum --checkers 32 \
        --include index.html \
        --include /style.css --include /search.js --include /openwrt_logo.svg \
        "$@" "$OUTPUT_DIR/$cn" "$REMOTE$BUCKET/$cn"
done

echo "Done, pages are in $OUTPUT_DIR/"
