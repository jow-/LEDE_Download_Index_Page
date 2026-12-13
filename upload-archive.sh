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
# <remote>openwrt-overview/index.html. Only index.html, .overview.json and
# .targets.json are ever uploaded, never data files. Arguments after the
# remote are passed to rclone, e.g. --dry-run.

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

if [ ! -f "$OUTPUT_DIR/index.html" ]; then
    echo "$OUTPUT_DIR/index.html not found, run generate-releases.sh first" >&2
    exit 1
fi

found=""
for dir in "$OUTPUT_DIR/$BUCKET_PREFIX"*/; do
    [ -d "$dir" ] || continue
    bucket=$(basename "$dir")
    [ "$bucket" = "$OVERVIEW_BUCKET" ] && continue
    found=1
    echo "upload $bucket"
    # Only ever upload the generated indexes, never data files: the --include
    # rules exclude everything else, even if the output dir contains other
    # files. (index.main.html is for the primary server.)
    # --no-traverse: only a few files go into huge buckets, so don't list the
    # destination.
    rclone copy -P --no-traverse \
        --include index.html --include .overview.json --include .targets.json \
        "$@" "$dir" "$REMOTE$bucket/"
done

if [ -z "$found" ]; then
    echo "no $BUCKET_PREFIX* bucket folders in $OUTPUT_DIR" >&2
    exit 1
fi

echo "upload $OVERVIEW_BUCKET"
rclone copyto -P "$@" "$OUTPUT_DIR/index.html" "$REMOTE$OVERVIEW_BUCKET/index.html"
