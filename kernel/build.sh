#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Builds the kernel of a board and its modules, the Wi-Fi and Bluetooth drivers included, from the sources pinned in
# upstream.lock.
#
#   ./tools/upstream.py fetch        first: the sources
#   ./kernel/build.sh [BOARD]        BOARD is a folder of devices/ (default checkers)
#
# Needs Docker. Everything is compiled in the container of kernel/Dockerfile; only build/ is written.
# JOBS (default: every core), BUILD_DIR (default build/) and UPSTREAM_DIR (default build/upstream) can be set.
#
# Output, in build/out/BOARD/:
#   Image.gz-dtb      the kernel followed by the board's device trees, as the bootloader wants it
#   modules.tar.gz    usr/lib/modules/RELEASE: the kernel's modules, and mt76x8_wlan and mt76x8_bt
#   config, System.map, kernel.release, build.txt
set -euo pipefail

if [ "${1:-}" != --inside ]; then
    REPO=$(cd "$(dirname "$0")/.." && pwd)
    BOARD=${1:-checkers}
    [ -r "$REPO/devices/$BOARD/board.env" ] || { echo "no board $BOARD in devices/" >&2; exit 1; }
    BUILD_DIR=${BUILD_DIR:-$REPO/build}
    UPSTREAM_DIR=${UPSTREAM_DIR:-$BUILD_DIR/upstream}
    UPSTREAM_DIR=$UPSTREAM_DIR "$REPO/tools/upstream.py" verify kernel wifi bluetooth kernel-patches wireless-regdb
    mkdir -p "$BUILD_DIR"
    docker build -q -t echo-show-kernel "$REPO/kernel" >/dev/null
    # --init and that setting: a Ctrl-C reaches what is running in the container, and not only the docker command
    exec docker run --rm --init -e TINI_KILL_PROCESS_GROUP=1 -u "$(id -u):$(id -g)" -e HOME=/tmp -e JOBS="${JOBS:-}" \
        -v "$REPO:/repo:ro" -v "$UPSTREAM_DIR:/upstream:ro" -v "$BUILD_DIR:/build" -w /build \
        echo-show-kernel /repo/kernel/build.sh --inside "$BOARD"
fi

# --- in the container ------------------------------------------------------------------------------------------------
BOARD=$2
# shellcheck disable=SC1090
. "/repo/devices/$BOARD/board.env"
JOBS=${JOBS:-$(nproc)}
W=/build/kernel-$BOARD
SRC=$W/src
O=$W/obj
OUT=/build/out/$BOARD
mkdir -p "$W" "$OUT"

export ARCH=arm64 TZ=UTC LC_ALL=C
# set even when empty: the vendor configuration names a compiler of its own
export CROSS_COMPILE=
[ "$(uname -m)" = aarch64 ] || CROSS_COMPILE=aarch64-linux-gnu-
# the same input gives the same kernel: no builder, host or time of the build inside
export KBUILD_BUILD_USER=echo-show-debian KBUILD_BUILD_HOST=build KBUILD_BUILD_VERSION=1
# with "sudo docker" the sources are of somebody else here, and this git takes the permission from its settings only
git config --global safe.directory '*'
KBUILD_BUILD_TIMESTAMP=$(git -C /upstream/kernel log -1 --format=%cd --date=format-local:'%a %b %e %H:%M:%S UTC %Y')
export KBUILD_BUILD_TIMESTAMP
# an empty LOCALVERSION keeps scripts/setlocalversion from adding "+" for a tree that is not at a tag
export LOCALVERSION=

step() { echo "=== $(date +%T) $*"; }

# The rules of each country for Wi-Fi, which the kernel compiles in (CONFIG_CFG80211_INTERNAL_REGDB), come from their own
# source. Patches: other people's first, unchanged and in the board's order, then ours, for every board and for this one (the
# folders of kernel/patches; those named after a driver are applied to it below). The source is copied again
# only when a patch changes, so that a second build compiles only what is needed.
patches=()
for f in $UPSTREAM_PATCHES; do patches+=("/upstream/kernel-patches/$f"); done
for f in /repo/kernel/patches/*.patch /repo/kernel/patches/"$BOARD"/*.patch; do [ ! -e "$f" ] || patches+=("$f"); done
stamp=$(git -C /upstream/kernel rev-parse HEAD; sha256sum /upstream/wireless-regdb/db.txt "${patches[@]}")
if [ "$(cat "$W/patched" 2>/dev/null)" != "$stamp" ]; then
    step "source and ${#patches[@]} patches"
    rm -rf "$SRC" "$W/patched"
    git -c advice.detachedHead=false clone -q --shared /upstream/kernel "$SRC"
    for p in "${patches[@]}"; do
        git -C "$SRC" apply --whitespace=nowarn "$p" || { echo "does not apply: $p" >&2; exit 1; }
        echo "applied $(basename "$p")"
    done
    cp /upstream/wireless-regdb/db.txt "$SRC/net/wireless/db.txt"
    echo "$stamp" > "$W/patched"
fi

step "configuration ($DEFCONFIG, ${KERNEL_CONFIGS// /, })"
mkdir -p "$O"
make -s -C "$SRC" O="$O" "$DEFCONFIG"
{
    for f in $KERNEL_CONFIGS; do grep -E '^(CONFIG_|# CONFIG_.* is not set)' "/repo/kernel/config/$f"; done
    # the name of this kernel, 4.9.337-BOARD: its modules never mix with those of another build of the same version
    echo "CONFIG_LOCALVERSION=\"-$BOARD\""
    echo "# CONFIG_LOCALVERSION_AUTO is not set"
    echo "CONFIG_CROSS_COMPILE=\"\""
} > "$W/fragment"
cat "$W/fragment" >> "$O/.config"
make -s -C "$SRC" O="$O" olddefconfig 2>&1 | grep -v 'override: reassigning' || true
# Kconfig drops silently what has an unmet dependency: every line we ask for must be there
bad=0
while read -r line; do
    case "$line" in
        "# "*) name=${line#\# }; name=${name%% *}
               ! grep -q "^$name=" "$O/.config" || { echo "still on: $(grep "^$name=" "$O/.config")" >&2; bad=1; } ;;
        *)     grep -qxF -- "$line" "$O/.config" || { echo "not taken: $line" >&2; bad=1; } ;;
    esac
done < "$W/fragment"
[ $bad = 0 ] || { echo "the configuration is not the one asked for" >&2; exit 1; }

step "kernel, device trees, modules ($JOBS jobs)"
make -s -C "$SRC" O="$O" -j"$JOBS" "$KERNEL_IMAGE" modules
RELEASE=$(cat "$O/include/config/kernel.release")

step "modules of $RELEASE"
rm -rf "$W/root"
make -s -C "$SRC" O="$O" INSTALL_MOD_PATH="$W/root/usr" INSTALL_MOD_STRIP=1 modules_install
driver() { # driver NAME SOURCE CONFIG: a driver from its own tree, with our patches from kernel/patches/NAME
    rm -rf "${W:?}/$1"; mkdir -p "$W/$1"
    cp -R "/upstream/$2/module/." "$W/$1/"
    for p in /repo/kernel/patches/"$1"/*.patch; do
        [ -e "$p" ] || continue
        (cd "$W/$1" && git apply --whitespace=nowarn -p2 "$p") || { echo "does not apply: $p" >&2; exit 1; }
        echo "applied $1/$(basename "$p")"
    done
    # as it comes it writes all it does in the kernel log, with the names of the networks and the address of the device:
    # warnings and errors only, and never those
    [ -z "$3" ] || { sed 's/^CFG_DEFAULT_DBG_LEVEL=.*/CFG_DEFAULT_DBG_LEVEL=0x3/' "/upstream/$2/$3" > "$W/$1/.config"
                     grep -qx CFG_DEFAULT_DBG_LEVEL=0x3 "$W/$1/.config"; }
    make -s -C "$O" M="$W/$1" MODULE_NAME="$1" SDIO_MOD_NAME="$1" KCFLAGS="${3:+-DCFG_SUPPORT_PRIVACY_INFO}" -j"$JOBS" modules \
        > "$W/$1.log" 2>&1 || { tail -n 40 "$W/$1.log" >&2; exit 1; }
    make -s -C "$O" M="$W/$1" MODULE_NAME="$1" SDIO_MOD_NAME="$1" INSTALL_MOD_PATH="$W/root/usr" INSTALL_MOD_STRIP=1 modules_install
}
if [ -n "$WIFI_CONFIG" ]; then
    driver mt76x8_wlan wifi "$WIFI_CONFIG"
    driver mt76x8_bt bluetooth ""
fi
rm -f "$W/root/usr/lib/modules/$RELEASE"/{build,source}
/sbin/depmod -b "$W/root/usr" -e -F "$O/System.map" "$RELEASE" > "$W/depmod.log" 2>&1
! grep -q 'needs unknown symbol' "$W/depmod.log" || { cat "$W/depmod.log" >&2; exit 1; }

step "output"
cp "$O/arch/arm64/boot/$KERNEL_IMAGE" "$OUT/"
cp "$O/.config" "$OUT/config"
cp "$O/System.map" "$O/include/config/kernel.release" "$OUT/"
tar -C "$W/root" --sort=name --mtime="$KBUILD_BUILD_TIMESTAMP" --owner=0 --group=0 --numeric-owner -cf - usr | gzip -9 -n > "$OUT/modules.tar.gz"
{
    echo "kernel $RELEASE for $BOARD"
    ${CROSS_COMPILE:-}gcc --version | head -n1
    echo "source $(git -C /upstream/kernel rev-parse HEAD)"
    echo "wifi $(git -C /upstream/wifi rev-parse HEAD)"
    echo "bluetooth $(git -C /upstream/bluetooth rev-parse HEAD)"
    echo "wireless-regdb db.txt $(sha256sum < /upstream/wireless-regdb/db.txt | cut -d' ' -f1)"
    echo "this repository $(git -C /repo describe --always --dirty --tags 2>/dev/null || echo unknown)"
    for p in "${patches[@]}" /repo/kernel/patches/mt76x8_*/*.patch; do echo "patch $(basename "$p") $(sha256sum < "$p" | cut -d' ' -f1)"; done
    sed -n 's/^CONFIG_BUILD_ARM64_APPENDED_DTB_IMAGE_NAMES="\(.*\)"$/device trees \1/p' "$O/.config"
    echo "made from $(/repo/kernel/made-from.sh "$BOARD")"
} > "$OUT/build.txt"
(cd "$OUT" && sha256sum "$KERNEL_IMAGE" modules.tar.gz config System.map > SHA256SUMS && ls -l && cat build.txt)
step "done"
