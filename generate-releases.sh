#!/bin/sh
# Generate static index pages for the release archive in object storage (one
# bucket per series, e.g. openwrt-19-07) and optionally upload them.
#
# Usage:
#   ./generate-releases.sh [--only <series,...>] <releases dir> <output dir>
#       [<rclone remote> [<rclone flags>...]]
#
# --only 17.01,18.06 limits generation and upload to these series (the
# general overview and its assets are always generated and uploaded).
#
# Example:
#   sudo -u mirror ./generate-releases.sh /home/mirror/downloads/releases \
#       /tmp/archive hetzner:
#
# The output mirrors the object storage layout:
#   <output dir>/index.html                        general overview (bucket openwrt-overview)
#   <output dir>/style.css, search.js, openwrt_logo.svg  assets (bucket openwrt-overview)
#   <output dir>/openwrt-19-07/style.css, ...      assets of that bucket
#   <output dir>/openwrt-19-07/index.html          per-series overview (bucket root)
#   <output dir>/openwrt-19-07/19.07.10/index.html
#   <output dir>/openwrt-19-07/19.07.10/targets/ath79/generic/index.html
#   ...
# With an rclone remote, the pages are uploaded with upload-archive.sh (which
# can also be run on its own later): each <output dir>/<bucket>/ to
# <remote><bucket>/ and the general overview to <remote>openwrt-overview/,
# which the "(root)" breadcrumb and the per-series overviews link to. Only
# the generated pages (index.html, .overview.json, .targets.json) are
# uploaded, the data must already be there. Arguments after the remote are
# passed to rclone, e.g. --dry-run.
#
# The releases are looked up as <releases dir>/<release> or
# <releases dir>/*-<series>/<release>, so both /home/mirror/downloads/releases
# and /home/mirror/archives (lede-17.01/17.01.4, openwrt-18.06/18.06.9, ...)
# work. Pages are titled /releases/<release>/ (as on downloads.openwrt.org)
# either way.
#
# The pages are served via the CDN (Fastly), which appends index.html to
# directory URLs. Symlinked directories link to their target
# (e.g. 19.07.0/packages/ -> ../packages-19.07/), as object storage has no
# symlinks. Releases of
# unsupported series get the "no longer supported" banner. The releases are
# listed in archive-releases.txt.

set -eu

ONLY=""
if [ "${1:-}" = "--only" ]; then
    [ $# -ge 2 ] || { echo "--only needs a list of series, e.g. 17.01,18.06" >&2; exit 1; }
    ONLY=$(echo "$2" | tr , ' ')
    shift 2
fi

if [ $# -lt 2 ]; then
    echo "Usage: $0 [--only <series,...>] <releases dir> <output dir> [<rclone remote> [<rclone flags>...]]" >&2
    exit 1
fi

RELEASES_DIR=$1
OUTPUT_DIR=$2
REMOTE=${3:-}
shift $(($# < 3 ? $# : 3))
# remaining arguments: extra rclone flags, kept in $RCLONE_ARGS (one per line)
RCLONE_ARGS=$(printf '%s\n' "$@")
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BUCKET_PREFIX=${BUCKET_PREFIX:-openwrt-}
# Nothing links to the bucket host (nbg1.your-objectstorage.com) directly,
# everything goes through the CDN (Fastly):
#   https://downloads.openwrt.org/releases/<release>/   release pages
#   https://downloads.openwrt.org/<bucket>/...          bucket paths (S3 route),
#                                                       e.g. the overview pages
SITE_URL=${SITE_URL:-https://downloads.openwrt.org}
SITE_URL=${SITE_URL%/}
BASE_URL=${BASE_URL:-$SITE_URL}
OVERVIEW_BUCKET=${OVERVIEW_BUCKET:-openwrt-overview}
OVERVIEW_URL="$BASE_URL/$OVERVIEW_BUCKET/index.html"
OVERVIEW_ASSET_URL="$BASE_URL/$OVERVIEW_BUCKET"
# The release pages' "(root)" breadcrumb points to the main site, and
# style.css, search.js and the logo are copied into every release folder and
# referenced relatively (e.g. /releases/19.07.0/style.css), like any other
# release file. Directories are linked as "targets/" (no --link-index):
# Fastly and nginx append index.html, and tools like rclone's http backend
# only recurse into links ending in "/".

# Series that no longer receive security updates
UNSUPPORTED_SERIES="17.01 18.06 19.07 21.02 22.03 23.05"

RELEASES=$(sed 's/#.*//' "$SCRIPT_DIR/archive-releases.txt")

failed=""
for rel in $RELEASES; do
    # 19.07.10 -> 19.07, faillogs-21.02 -> 21.02, packages-17.01 -> 17.01
    series=$(echo "$rel" | sed -n 's/^[a-z-]*\([0-9][0-9]\.[0-9][0-9]\).*/\1/p')
    if [ -z "$series" ]; then
        echo "skip $rel: no series, so no bucket" >&2
        continue
    fi
    if [ -n "$ONLY" ]; then
        case " $ONLY " in
            *" $series "*) ;;
            *) continue ;;
        esac
    fi

    # <releases dir>/<release>, or <releases dir>/<name>-<series>/<release>
    # as in /home/mirror/archives/lede-17.01/17.01.4
    src="$RELEASES_DIR/$rel"
    if [ ! -d "$src" ]; then
        for dir in "$RELEASES_DIR"/*-"$series/$rel"; do
            [ -d "$dir" ] && src=$dir && break
        done
    fi
    if [ ! -d "$src" ]; then
        echo "skip $rel: not found in $RELEASES_DIR" >&2
        continue
    fi
    bucket="$BUCKET_PREFIX$(echo "$series" | tr . -)"

    set --
    case " $UNSUPPORTED_SERIES " in
        *" $series "*) set -- --unsupported ;;
    esac

    echo "generate $bucket/$rel $*"
    if ! python3 "$SCRIPT_DIR/generate-index.py" --output-root "$OUTPUT_DIR/$bucket/$rel" \
            --link-symlinks --root-url "$SITE_URL/" \
            --asset-local --virt-path "/releases/$rel/" "$@" "$src"; then
        echo "FAILED $rel" >&2
        failed="$failed $rel"
    fi
    cp "$SCRIPT_DIR/style.css" "$SCRIPT_DIR/search.js" "$SCRIPT_DIR/openwrt_logo.svg" \
        "$OUTPUT_DIR/$bucket/$rel/"
done

# General overview (bucket openwrt-overview) and the per-series overviews for
# the bucket roots, reachable through the CDN's bucket paths, e.g.
# https://downloads.openwrt.org/openwrt-19-07/index.html; they use their own
# asset copies at the bucket roots and link to the releases'
# /releases/<release>/ URLs
python3 "$SCRIPT_DIR/generate-archive-overview.py" --base-url "$BASE_URL" \
    --bucket-prefix "$BUCKET_PREFIX" --overview-url "$OVERVIEW_URL" \
    --asset-url "$OVERVIEW_ASSET_URL" --bucket-assets \
    --release-url "$SITE_URL/releases" "$OUTPUT_DIR"
# assets for the overview bucket and for every bucket folder
for dir in "$OUTPUT_DIR" "$OUTPUT_DIR/$BUCKET_PREFIX"*/; do
    cp "$SCRIPT_DIR/style.css" "$SCRIPT_DIR/search.js" "$SCRIPT_DIR/openwrt_logo.svg" "$dir"
done

if [ -n "$failed" ]; then
    echo "Failed:$failed" >&2
    echo "Not uploading, fix the failures first" >&2
    exit 1
fi

if [ -n "$REMOTE" ]; then
    # Extra rclone flags, split on newlines only so they may contain spaces
    IFS='
'
    # shellcheck disable=SC2086
    set -- $RCLONE_ARGS
    unset IFS
    only_buckets=""
    for series in $ONLY; do
        only_buckets="$only_buckets $BUCKET_PREFIX$(echo "$series" | tr . -)"
    done
    ONLY_BUCKETS=$only_buckets BUCKET_PREFIX=$BUCKET_PREFIX \
        OVERVIEW_BUCKET=$OVERVIEW_BUCKET \
        "$SCRIPT_DIR/upload-archive.sh" "$OUTPUT_DIR" "$REMOTE" "$@"
fi

echo "Done, pages are in $OUTPUT_DIR/"
