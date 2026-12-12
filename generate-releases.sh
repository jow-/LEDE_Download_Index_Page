#!/bin/sh
# Generate static index pages for an archive of releases, e.g. on S3. The
# output mirrors the bucket root, ready to upload next to the files:
#
# Usage:
#   ./generate-releases.sh /path/to/downloads/releases /path/to/output
#
# Result:
#   /path/to/output/index.html                     root page, lists releases/
#   /path/to/output/releases/index.html            lists the generated releases
#   /path/to/output/releases/19.07.10/index.html
#   /path/to/output/releases/19.07.10/targets/ath79/generic/index.html
#   ...
#   upload with e.g.: aws s3 sync /path/to/output/ s3://bucket/
#
# Links point at index.html explicitly (S3 has no directory index), and
# symlinked directories link to their target (e.g. 19.07.0/packages/ ->
# ../packages-19.07/), as S3 has no symlinks: upload the data without
# following symlinks (aws s3 sync --no-follow-symlinks) so shared folders
# like packages-19.07 are stored only once. Releases of unsupported series
# get the "no longer supported" banner.

set -eu

if [ $# -ne 2 ]; then
    echo "Usage: $0 <releases dir> <output dir>" >&2
    exit 1
fi

RELEASES_DIR=$1
OUTPUT_DIR=$2
GENERATE="$(cd "$(dirname "$0")" && pwd)/generate-index.py"

# Series that no longer receive security updates
UNSUPPORTED_SERIES="17.01 18.06 19.07 21.02 22.03 23.05"

RELEASES="
17.01.1 17.01.2 17.01.3 17.01.4 17.01.5 17.01.6 17.01.7
18.06.0 18.06.1 18.06.2 18.06.3 18.06.4 18.06.5 18.06.6 18.06.7 18.06.8
18.06.9
19.07.0 19.07.1 19.07.2 19.07.3 19.07.4 19.07.5 19.07.6 19.07.7 19.07.8
19.07.9 19.07.10
21.02.0-rc2 21.02.0-rc3 21.02.0-rc4 21.02.0 21.02.1 21.02.2 21.02.3 21.02.4
21.02.5 21.02.6 21.02.7
22.03.0-rc1 22.03.0-rc4 22.03.0-rc5 22.03.0-rc6 22.03.0 22.03.1 22.03.2
22.03.3 22.03.4 22.03.5 22.03.6 22.03.7
23.05.0-rc1 23.05.0-rc2 23.05.0-rc3 23.05.0-rc4 23.05.0 23.05.1 23.05.2
23.05.3 23.05.4 23.05.5 23.05.6
24.10.0-rc1 24.10.0-rc2 24.10.0-rc3 24.10.0-rc4 24.10.0-rc5 24.10.0-rc6
24.10.0-rc7 24.10.0 24.10.1 24.10.2 24.10.3 24.10.4 24.10.5 24.10.6 24.10.7
24.10.8 24.10-SNAPSHOT
25.12.0-rc1 25.12.0-rc2 25.12.0-rc3 25.12.0-rc4 25.12.0-rc5 25.12.0 25.12.1
25.12.2 25.12.3 25.12.4 25.12.5 25.12.6 25.12-SNAPSHOT
faillogs faillogs-18.06 faillogs-19.07 faillogs-21.02 faillogs-22.03
faillogs-23.05 faillogs-24.10 faillogs-25.12
packages-17.01 packages-18.06 packages-19.07 packages-21.02 packages-22.03
packages-23.05 packages-24.10
"
# "lastupdate" is a plain file, nothing to generate

failed=""
generated=""
for rel in $RELEASES; do
    src="$RELEASES_DIR/$rel"
    if [ ! -d "$src" ]; then
        echo "skip $rel: $src is not a directory" >&2
        continue
    fi

    # 19.07.10 -> 19.07, faillogs-21.02 -> 21.02, packages-17.01 -> 17.01
    series=$(echo "$rel" | sed -n 's/^[a-z-]*\([0-9][0-9]\.[0-9][0-9]\).*/\1/p')
    set --
    case " $UNSUPPORTED_SERIES " in
        *" $series "*) set -- --unsupported ;;
    esac

    echo "generate $rel $*"
    if python3 "$GENERATE" --output-root "$OUTPUT_DIR/releases/$rel" --link-index \
            --link-symlinks "$@" "$src"; then
        generated="$generated $rel"
    else
        echo "FAILED $rel" >&2
        failed="$failed $rel"
    fi
done

# Overview pages: the root page and releases/, listing only what was
# generated above. Built from symlinks so the listings show the real dates;
# --no-recurse keeps generate-index.py from descending into them.
if [ -n "$generated" ]; then
    LISTING=$(mktemp -d)
    trap 'rm -rf "$LISTING"' EXIT
    mkdir "$LISTING/releases" "$LISTING/root"
    for rel in $generated; do
        ln -s "$(cd "$RELEASES_DIR/$rel" && pwd)" "$LISTING/releases/$rel"
    done
    ln -s "$(cd "$RELEASES_DIR" && pwd)" "$LISTING/root/releases"

    echo "generate releases/ overview"
    python3 "$GENERATE" --output-root "$OUTPUT_DIR/releases" --link-index --no-recurse \
        --virt-path /releases/ "$LISTING/releases"
    echo "generate root overview"
    python3 "$GENERATE" --output-root "$OUTPUT_DIR" --link-index --no-recurse \
        --virt-path / "$LISTING/root"
fi

if [ -n "$failed" ]; then
    echo "Failed:$failed" >&2
    exit 1
fi
echo "Done, pages are in $OUTPUT_DIR/"
