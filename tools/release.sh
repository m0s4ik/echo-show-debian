#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# The files of a release, from what was built, and their checks. .github/workflows/ci.yml runs it when it builds a release
# (AGENTS.md, "A release"); it publishes nothing.
#
#   tools/release.sh make VERSION DIR     puts them in DIR, which must not be there yet, and checks them. Before: the commit
#                                         tagged VERSION, tools/upstream.py fetch, kernel/build.sh checkers and
#                                         CONFIG=image/release.env image/build.sh checkers
#   tools/release.sh check VERSION DIR    only checks them, those of a release that was downloaded for instance
#
# BUILD_DIR (default build/) and UPSTREAM_DIR (default build/upstream) as in kernel/build.sh. It asks for some 2 GB of disk.
set -euo pipefail
[ $# = 3 ] || { sed -n '5,13s/^# \{0,1\}//p' "$0" >&2; exit 2; }
command=$1 VERSION=$2 DIR=$3
REPO=$(cd "$(dirname "$0")/.." && pwd)
BOARD=checkers
BUILT="boot.img boot-rescue.img rootfs.tar.gz packages.txt build.txt"
SOURCES="kernel wifi bluetooth kernel-patches wireless-regdb"      # of all that is inside boot.img and the modules
stop() { echo "$*" >&2; exit 1; }

cmdline() { head -c 576 "$DIR/$1" | tail -c 512 | tr -d '\0'; }

make() {
    local OUT UPSTREAM name source d f
    OUT=${BUILD_DIR:-$REPO/build}/out/$BOARD
    UPSTREAM=${UPSTREAM_DIR:-${BUILD_DIR:-$REPO/build}/upstream}
    [ "$(git -C "$REPO" describe --tags --dirty)" = "$VERSION" ] || stop "what is here is not $VERSION, or was changed after it"
    mkdir "$DIR"
    DIR=$(cd "$DIR" && pwd)
    for f in $BUILT; do cp "$OUT/$f" "$DIR/"; done
    # The complete source of the kernel goes with it (docs/redistribution.md): the trees, our patches, options and scripts,
    # which are this repository, and the final configuration.
    name=linux-$(cat "$OUT/kernel.release")-source
    source=$DIR/.source/$name
    mkdir -p "$source/upstream"
    # shellcheck disable=SC2086
    UPSTREAM_DIR=$UPSTREAM "$REPO/tools/upstream.py" verify $SOURCES
    for d in $SOURCES; do cp -a "$UPSTREAM/$d" "$source/upstream/"; rm -rf "$source/upstream/$d/.git"; done
    git -C "$REPO" archive --prefix=echo-show-debian/ HEAD | tar -x -C "$source"
    cp "$OUT/config" "$OUT/build.txt" "$source/"
    # the same files give the same archive, whoever makes it
    tar -C "$DIR/.source" --sort=name --owner=0 --group=0 --numeric-owner --mode=u=rwX,go=rX \
        --mtime="@$(git -C "$REPO" log -1 --format=%ct)" -cf - "$name" | xz -T0 -3 > "$DIR/$name.tar.xz"
    rm -rf "$DIR/.source"
    # shellcheck disable=SC2086
    (cd "$DIR" && sha256sum $BUILT "$name.tar.xz" > SHA256SUMS)
}

check() {
    local archive name list f
    archive=$(cd "$DIR" && ls linux-*-source.tar.xz)
    name=${archive%.tar.xz}
    list=$(mktemp)
    # shellcheck disable=SC2064
    trap "rm -f '$list'" EXIT
    # shellcheck disable=SC2086
    printf '%s\n' $BUILT "$archive" SHA256SUMS | sort > "$list"
    (cd "$DIR" && find . -mindepth 1 | cut -c3- | sort | diff "$list" -) || stop "not the files of a release"
    [ "$(cut -c67- "$DIR/SHA256SUMS" | sort)" = "$(grep -vx SHA256SUMS "$list")" ] || stop "SHA256SUMS does not name every file"
    (cd "$DIR" && sha256sum -c SHA256SUMS)
    "$REPO/devices/$BOARD/check-boot.py" "$DIR/boot.img"
    "$REPO/devices/$BOARD/check-boot.py" "$DIR/boot-rescue.img"
    # one of the two, given the name of the other, would pass all of that
    [ "$(cmdline boot-rescue.img)" = "$(cmdline boot.img) rescue" ] || stop "boot-rescue.img is not boot.img stopped at its shell"
    # as the installer looks at them, before it touches a device; and the version, with nothing personal behind it
    python3 -B - "$REPO/tools" "$DIR" "$VERSION" <<'PYTHON'
import sys
sys.path.insert(0, sys.argv[1])
import install
files = install.check_files(sys.argv[2])
wanted = f"echo-show-debian {sys.argv[3]} for Echo Show 5 (1st gen)"
if files.version != wanted or files.folder != "echo-show-debian" or files.wifi:
    sys.exit(f"the image is {files.version!r}, for the folder {files.folder!r}: not {wanted!r}")
print(f"the installer takes them: {files.version}, for the folder {files.folder}")
PYTHON
    grep -qx "this repository $VERSION" "$DIR/build.txt" || stop "build.txt: the kernel is not of $VERSION"
    tar -tf "$DIR/$archive" > "$list"
    for f in config build.txt echo-show-debian/{upstream.lock,kernel/build.sh,image/build.sh,LICENSE} \
        upstream/{kernel/COPYING,kernel/Makefile,wifi/module/Makefile,bluetooth/module/Makefile,wireless-regdb/{db.txt,LICENSE}}; do
        grep -qxF "$name/$f" "$list" || stop "$archive has no $f"
    done
    ! grep -m1 '/\.git/' "$list" || stop "$archive has the history of a source"
    tar -xOf "$DIR/$archive" "$name/build.txt" | cmp - "$DIR/build.txt" || stop "$archive is not the source of this kernel"
    echo "the files of $VERSION are complete, and are what they say"
}

case $command in
    make) make; check ;;
    check) check ;;
    *) stop "make or check, not $command" ;;
esac
