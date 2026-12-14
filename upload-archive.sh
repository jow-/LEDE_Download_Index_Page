#!/bin/sh
# Upload already generated archive pages (see generate-releases.sh) to object
# storage, without regenerating them.
#
# Usage:
#   ./upload-archive.sh <output dir> <rclone remote> [<rclone flags>...]
#
# Example:
#   sudo -u mirror ./upload-archive.sh /tmp/archive hetzner: --dry-run
#
# Copies each <output dir>/<bucket>/ (openwrt-17-01, openwrt-19-07, ...) to
# <remote><bucket>/ and <output dir>/index.html (general overview) to
# <remote>openwrt-overview/index.html. Every bucket (and openwrt-overview)
# gets its own style.css, search.js and openwrt_logo.svg at its root, which
# its pages reference, so each bucket is self-contained. Only these and
# index.html, .overview.json and .targets.json are ever uploaded, never data
# files. Arguments after the remote are passed to rclone, e.g. --dry-run.

set -eu

if [ $# -lt 2 ]; then
    echo "Usage: $0 <output dir> <rclone remote> [<rclone flags>...]" >&2
    exit 1
fi

OUTPUT_DIR=$1
REMOTE=$2
shift 2
BUCKET_PREFIX=${BUCKET_PREFIX:-openwrt-}
OVERVIEW_BUCKET=${OVERVIEW_BUCKET:-openwrt-overview}
# If set (space separated, e.g. "openwrt-17-01 openwrt-18-06"), only these
# release buckets are uploaded; set by generate-releases.sh --only
ONLY_BUCKETS=${ONLY_BUCKETS:-}

if [ ! -f "$OUTPUT_DIR/index.html" ]; then
    echo "$OUTPUT_DIR/index.html not found, run generate-releases.sh first" >&2
    exit 1
fi

# --s3-no-check-bucket: the buckets exist; don't try to create them, which
# fails with LocationConstraintConflict if the remote's region differs.

# Overview bucket first, so the assets the pages reference are in place.
# The leading / anchors the rules to the top of the output dir.
echo "upload $OVERVIEW_BUCKET"
rclone copy -P --s3-no-check-bucket --max-depth 1 \
    --include /index.html --include /style.css --include /search.js \
    --include /openwrt_logo.svg \
    "$@" "$OUTPUT_DIR/" "$REMOTE$OVERVIEW_BUCKET/"

found=""
for dir in "$OUTPUT_DIR/$BUCKET_PREFIX"*/; do
    [ -d "$dir" ] || continue
    bucket=$(basename "$dir")
    [ "$bucket" = "$OVERVIEW_BUCKET" ] && continue
    if [ -n "$ONLY_BUCKETS" ]; then
        case " $ONLY_BUCKETS " in
            *" $bucket "*) ;;
            *) continue ;;
        esac
    fi
    found=1
    echo "upload $bucket"
    # Only ever upload the generated indexes and the assets (at the bucket
    # root for the series overview, and in every release folder for the
    # release pages; the leading / anchors the rules to the bucket root),
    # never data files: the --include rules
    # exclude everything else, even if the output dir contains other files.
    # (index.main.html is for the primary server.)
    # --no-traverse: only a few files go into huge buckets, so don't list the
    # destination.
    rclone copy -P --no-traverse --s3-no-check-bucket \
        --include index.html --include .overview.json --include .targets.json \
        --include "/style.css" --include "/search.js" --include "/openwrt_logo.svg" \
        --include "/*/style.css" --include "/*/search.js" --include "/*/openwrt_logo.svg" \
        "$@" "$dir" "$REMOTE$bucket/"
done

if [ -z "$found" ]; then
    echo "no $BUCKET_PREFIX* bucket folders in $OUTPUT_DIR" >&2
    exit 1
fi
