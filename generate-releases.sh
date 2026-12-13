#!/bin/sh
# Generate static index pages for the release archive in object storage (one
# bucket per series, e.g. openwrt-19-07) and optionally upload them.
#
# Usage:
#   ./generate-releases.sh <releases dir> <output dir> [<rclone remote> [<rclone flags>...]]
#
# Example:
#   sudo -u mirror ./generate-releases.sh /home/mirror/downloads/releases \
#       /tmp/archive hetzner:
#
# The output mirrors the object storage layout:
#   <output dir>/index.html                        general overview (bucket openwrt-overview)
#   <output dir>/openwrt-19-07/index.html          per-series overview (bucket root)
#   <output dir>/openwrt-19-07/19.07.10/index.html
#   <output dir>/openwrt-19-07/19.07.10/targets/ath79/generic/index.html
#   ...
# With an rclone remote, each <output dir>/<bucket>/ is copied to
# <remote><bucket>/ and the general overview to <remote>openwrt-overview/,
# which the "(root)" breadcrumb and the per-series overviews link to. Only
# the generated pages (index.html, .overview.json, .targets.json) are
# uploaded, the data must already be there. Arguments after the remote are
# passed to rclone, e.g. --dry-run.
#
# Links point at index.html explicitly (no directory index in object storage)
# and symlinked directories link to their target (e.g. 19.07.0/packages/ ->
# ../packages-19.07/), as object storage has no symlinks. Releases of
# unsupported series get the "no longer supported" banner. The releases are
# listed in archive-releases.txt.

set -eu

if [ $# -lt 2 ]; then
    echo "Usage: $0 <releases dir> <output dir> [<rclone remote> [<rclone flags>...]]" >&2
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
BASE_URL=${BASE_URL:-https://nbg1.your-objectstorage.com}
OVERVIEW_BUCKET=${OVERVIEW_BUCKET:-openwrt-overview}
OVERVIEW_URL="$BASE_URL/$OVERVIEW_BUCKET/index.html"

# Series that no longer receive security updates
UNSUPPORTED_SERIES="17.01 18.06 19.07 21.02 22.03 23.05"

RELEASES=$(sed 's/#.*//' "$SCRIPT_DIR/archive-releases.txt")

failed=""
buckets=""
for rel in $RELEASES; do
    src="$RELEASES_DIR/$rel"
    if [ ! -d "$src" ]; then
        echo "skip $rel: $src is not a directory" >&2
        continue
    fi

    # 19.07.10 -> 19.07, faillogs-21.02 -> 21.02, packages-17.01 -> 17.01
    series=$(echo "$rel" | sed -n 's/^[a-z-]*\([0-9][0-9]\.[0-9][0-9]\).*/\1/p')
    if [ -z "$series" ]; then
        echo "skip $rel: no series, so no bucket" >&2
        continue
    fi
    bucket="$BUCKET_PREFIX$(echo "$series" | tr . -)"

    set --
    case " $UNSUPPORTED_SERIES " in
        *" $series "*) set -- --unsupported ;;
    esac

    echo "generate $bucket/$rel $*"
    if python3 "$SCRIPT_DIR/generate-index.py" --output-root "$OUTPUT_DIR/$bucket/$rel" \
            --link-index --link-symlinks --root-url "$OVERVIEW_URL" "$@" "$src"; then
        case " $buckets " in
            *" $bucket "*) ;;
            *) buckets="$buckets $bucket" ;;
        esac
    else
        echo "FAILED $rel" >&2
        failed="$failed $rel"
    fi
done

# General overview and the per-series overviews for the bucket roots
python3 "$SCRIPT_DIR/generate-archive-overview.py" --base-url "$BASE_URL" \
    --bucket-prefix "$BUCKET_PREFIX" --overview-url "$OVERVIEW_URL" "$OUTPUT_DIR"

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

    for bucket in $buckets; do
        echo "upload $bucket"
        # Only ever upload the generated indexes, never data files: the
        # --include rules exclude everything else, even if the output dir
        # contains other files. (index.main.html is for the primary server.)
        # --no-traverse: only a few files go into huge buckets, so don't list
        # the destination.
        rclone copy -P --no-traverse \
            --include index.html --include .overview.json --include .targets.json \
            "$@" "$OUTPUT_DIR/$bucket/" "$REMOTE$bucket/"
    done
    echo "upload $OVERVIEW_BUCKET"
    rclone copyto -P "$@" "$OUTPUT_DIR/index.html" "$REMOTE$OVERVIEW_BUCKET/index.html"
fi

echo "Done, pages are in $OUTPUT_DIR/"
