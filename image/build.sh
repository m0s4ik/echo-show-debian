#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Builds the system of a board: Debian 13 with systemd, the kernel and modules of kernel/build.sh, the first program
# (image/initramfs/init) and the Android boot image the bootloader starts.
#
#   ./tools/upstream.py fetch        first: the sources
#   ./kernel/build.sh BOARD          then: the kernel
#   ./image/build.sh [BOARD]         BOARD is a folder of devices/ (default checkers)
#
# Needs Docker; on a computer that is not arm64, also binfmt for arm64 (Debian: qemu-user-static). Only build/ is
# written, and nothing is ever sent to a device.
#
# Settings: image/config.env, or the file named by CONFIG (see image/config.env.example). Without one the image holds
# nothing of the person who builds it: no Wi-Fi network, key or password. In every image the machine-id, the ssh host
# keys and the host name are made by the device itself at its first boot.
#
# Output, in build/out/BOARD/:
#   boot.img          for the "boot" partition: kernel, device trees, initramfs, command line
#   boot-rescue.img   the same, but it stops at the shell of the initramfs and touches no partition
#   rootfs.img        ext4 image of Debian for ROOT_PARTITION; the first boot stretches it to the whole partition
#   rootfs.tar.gz     the same files, for a folder of a partition that holds something else too (ROOT_DIR)
#   packages.txt      every Debian package with its version
#   initramfs.gz, image.txt, SHA256SUMS
set -euo pipefail

if [ "${1:-}" != --inside ]; then
    REPO=$(cd "$(dirname "$0")/.." && pwd)
    BOARD=${1:-checkers}
    [ -r "$REPO/devices/$BOARD/board.env" ] || { echo "no board $BOARD in devices/" >&2; exit 1; }
    BUILD_DIR=${BUILD_DIR:-$REPO/build}
    [ -z "${CONFIG:-}" ] || [ -r "$CONFIG" ] || { echo "CONFIG: cannot read $CONFIG" >&2; exit 1; }
    CONFIG=${CONFIG:-$REPO/image/config.env}
    [ -s "$BUILD_DIR/out/$BOARD/modules.tar.gz" ] || { echo "no kernel for $BOARD: ./kernel/build.sh $BOARD" >&2; exit 1; }
    UPSTREAM_DIR=${UPSTREAM_DIR:-$BUILD_DIR/upstream}
    UPSTREAM_DIR=$UPSTREAM_DIR "$REPO/tools/upstream.py" verify setup wireless-regdb
    mounts=(-v "$UPSTREAM_DIR/setup:/setup:ro" -v "$UPSTREAM_DIR/wireless-regdb:/wireless-regdb:ro")
    if [ -r "$CONFIG" ]; then
        mounts+=(-v "$(cd "$(dirname "$CONFIG")" && pwd)/$(basename "$CONFIG"):/config.env:ro")
        # shellcheck disable=SC1090
        keys=$(. "$CONFIG" && echo "${SSH_AUTHORIZED_KEYS_FILE:-}")
        [ -z "$keys" ] || grep -qE '^([^#]*[[:space:]])?(ssh-(ed25519|rsa)|ecdsa-sha2-[a-z0-9-]+|sk-[a-z0-9@.-]+)[[:space:]]+AAAA' "$keys" || {
            echo "SSH_AUTHORIZED_KEYS_FILE: there is no public key in $keys (the name of its file usually ends in .pub)" >&2; exit 1; }
        [ -z "$keys" ] || mounts+=(-v "$(cd "$(dirname "$keys")" && pwd)/$(basename "$keys"):/authorized_keys:ro")
        # shellcheck disable=SC1090
        [ -n "$keys" ] || (. "$CONFIG" && [ -z "${WIFI_SSID:-}" ] || [ -n "${ROOT_PASSWORD:-}" ]) || {
            echo "$CONFIG has a Wi-Fi network, and nobody who can log in. The setup from a phone does not open by itself" \
                "when a network is saved: add SSH_AUTHORIZED_KEYS_FILE or ROOT_PASSWORD, or leave WIFI_SSID empty" >&2; exit 1; }
    fi
    image=$(docker build -q --platform linux/arm64 -t echo-show-image "$REPO/image")      # by its number: another copy of this may be building
    # root in the container, for the owners of the files; no privileges: nothing is mounted, no loop device is used. With
    # --init and that setting a Ctrl-C reaches what is running in the container, and not only the docker command.
    exec docker run --rm --init -e TINI_KILL_PROCESS_GROUP=1 --platform linux/arm64 -e OWNER="$(id -u):$(id -g)" -e DEBIAN_MIRROR="${DEBIAN_MIRROR:-}" \
        -v "$REPO:/repo:ro" -v "$BUILD_DIR:/build" "${mounts[@]}" -w /build \
        "$image" /repo/image/build.sh --inside "$BOARD"
fi

# --- in the container ------------------------------------------------------------------------------------------------
BOARD=$2
ROOT_PARTITION=
ROOTFS_LIKE=
CMDLINE=
# shellcheck disable=SC1090
. "/repo/devices/$BOARD/board.env"
DEVICE_HOSTNAME=; TIMEZONE=Etc/UTC; WIFI_SSID=; WIFI_PSK=; WIFI_COUNTRY=; ROOT_PASSWORD=; ROOT_DIR=; EXTRA_PACKAGES=
# shellcheck disable=SC1091
[ ! -r /config.env ] || . /config.env
TIMEZONE=${TIMEZONE:-Etc/UTC}
[[ -z $DEVICE_HOSTNAME || $DEVICE_HOSTNAME =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$ ]] || {
    echo "DEVICE_HOSTNAME: letters, digits and hyphens, 63 at most: not $DEVICE_HOSTNAME" >&2; exit 1; }
# the rules that are in the kernel
[ -z "$WIFI_COUNTRY" ] || { [[ $WIFI_COUNTRY =~ ^[A-Z][A-Z]$ ]] && grep -q "^country $WIFI_COUNTRY:" /wireless-regdb/db.txt; } || {
    echo "WIFI_COUNTRY: the two capital letters of a country (GB, not UK): not $WIFI_COUNTRY" >&2; exit 1; }
DEBIAN_MIRROR=${DEBIAN_MIRROR:-http://deb.debian.org/debian}
OUT=/build/out/$BOARD
NEW=$OUT/new                # everything is written here and moved at the end: a build that stops half way changes nothing
R=/work/root
rm -rf "$NEW"; mkdir -p /work "$NEW"
/repo/kernel/made-from.sh "$BOARD" "$OUT/build.txt"
RELEASE=$(cat "$OUT/kernel.release")
trap 'chown -R "$OWNER" /build/out /build/cache 2>/dev/null || true' EXIT
umask 022

PACKAGES="systemd systemd-sysv systemd-timesyncd systemd-zram-generator udev kmod dbus login linux-sysctl-defaults
  libpam-systemd dbus-user-session logrotate
  network-manager wpasupplicant iw openssh-server nftables avahi-daemon libnss-mdns
  dnsmasq-base qrencode python3-pil fonts-dejavu-mono
  alsa-utils python3 iproute2 iputils-ping curl ca-certificates e2fsprogs
  less vim-tiny procps sudo tzdata tzdata-legacy $EXTRA_PACKAGES"

step() { echo "=== $(date +%T) $*"; }
in_root() { chroot "$R" /usr/bin/env -i PATH=/usr/sbin:/usr/bin HOME=/root LANG=C.UTF-8 DEBIAN_FRONTEND=noninteractive "$@"; }

step "Debian 13 arm64"
# downloaded once a day for the same list of packages
# shellcheck disable=SC2086
list=$(echo $PACKAGES | tr ' ' '\n' | sort -u | paste -sd,)
base=/build/cache/debian-$(date -u +%Y%m%d)-$(echo "$list $DEBIAN_MIRROR" | sha256sum | cut -c1-12).tar
if [ ! -s "$base" ]; then
    rm -f /build/cache/debian-*.tar; mkdir -p /build/cache
    mmdebstrap --quiet --mode=root --format=tar --skip=check/canmount --architectures=arm64 --variant=apt --components=main \
        --include="$list" --aptopt='APT::Install-Recommends "false"' \
        --dpkgopt='path-exclude=/usr/share/man/*' --dpkgopt='path-exclude=/usr/share/locale/*' \
        --dpkgopt='path-exclude=/usr/share/doc/*' --dpkgopt='path-include=/usr/share/doc/*/copyright' \
        trixie "$base.new" \
        "deb $DEBIAN_MIRROR trixie main" "deb $DEBIAN_MIRROR trixie-updates main" \
        "deb http://security.debian.org/debian-security trixie-security main" > /work/mmdebstrap.log 2>&1 ||
        { cat /work/mmdebstrap.log >&2; exit 1; }
    mv "$base.new" "$base"
fi
mkdir -p "$R"
tar -xpf "$base" -C "$R" --numeric-owner --xattrs --xattrs-include='security.capability'

step "kernel modules, files of the image and of the board"
tar -xzf "$OUT/modules.tar.gz" -C "$R" --no-same-owner
[ -d "$R/usr/lib/modules/$RELEASE" ] || { echo "the modules are not those of $RELEASE" >&2; exit 1; }
rm -f "$R/etc/apt/sources.list" "$R"/etc/apt/sources.list.d/*
for tree in /repo/image/rootfs ${ROOTFS_LIKE:+"/repo/devices/$ROOTFS_LIKE/rootfs"} "/repo/devices/$BOARD/rootfs"; do
    [ -d "$tree" ] || continue
    rm -rf /work/tree; cp -R "$tree" /work/tree
    chmod -R u=rwX,go=rX /work/tree         # the modes git keeps, whatever the umask of who has cloned it
    cp -R --no-preserve=ownership,timestamps /work/tree/. "$R/"
done
find "$R/etc/NetworkManager/system-connections" -type f -exec chmod 0600 {} +

step "setup from a phone"
# from thinksmart-view-debian, at the version of upstream.lock, with our patches: back in its folders, as they name them
while read -r mode path; do install -D -m "$mode" "/setup/${path##*/}" "/work/setup/$path"; done <<'FILES'
0755 usr/local/sbin/thinksmart-setup
0755 usr/local/sbin/thinksmart-setup-needed
0755 usr/local/sbin/thinksmart-setup-watch
0755 usr/local/sbin/thinksmart-app-install
0644 usr/local/share/thinksmart-setup/index.html
0644 etc/systemd/system/thinksmart-setup.service
0644 etc/systemd/system/thinksmart-setup-boot.service
0644 etc/systemd/system/thinksmart-setup-watch.service
0644 etc/systemd/system/thinksmart-setup-watch.timer
0644 etc/systemd/system/thinksmart-app-install.service
0644 etc/NetworkManager/dnsmasq-shared.d/thinksmart-setup.conf
0644 etc/tmpfiles.d/thinksmart-app-install.conf
0644 etc/thinksmart-setup/apps.d/home-companion.json
0644 etc/thinksmart-setup/apps.d/home-companion.jpg
FILES
[ "$(find /work/setup -type f | wc -l)" = "$(find /setup -type f | wc -l)" ] || { echo "upstream.lock has files of the setup that this script does not install" >&2; exit 1; }
for p in /repo/image/patches/setup/*.patch; do (cd /work/setup && git apply -p3 --whitespace=error "$p"); done
cp -R --no-preserve=ownership,timestamps /work/setup/. "$R/"

step "settings"
# The disk is Android's: no file system is mounted because of what its partition table says.
mkdir -p "$R/etc/systemd/system-generators"
ln -s /dev/null "$R/etc/systemd/system-generators/systemd-gpt-auto-generator"
# Mounted and checked by the initramfs; the file system grows to the size of its partition at the first boot.
options=noatime,errors=remount-ro
[ -n "$ROOT_DIR" ] || options=$options,x-systemd.growfs
printf '# <file system> <mount point> <type> <options> <dump> <pass>\nPARTLABEL=%s / ext4 %s 0 0\n' "$ROOT_PARTITION" "$options" > "$R/etc/fstab"
echo 'LANG=C.UTF-8' > "$R/etc/locale.conf"
[ "$(head -c 4 "$R/usr/share/zoneinfo/$TIMEZONE" 2> /dev/null)" = TZif ] || { echo "TIMEZONE: there is no $TIMEZONE" >&2; exit 1; }
ln -sf "/usr/share/zoneinfo/$TIMEZONE" "$R/etc/localtime"
printf '127.0.0.1\tlocalhost\n::1\t\tlocalhost ip6-localhost ip6-loopback\nff02::1\t\tip6-allnodes\nff02::2\t\tip6-allrouters\n' > "$R/etc/hosts"
rm -f "$R/etc/hostname"
if [ -n "$DEVICE_HOSTNAME" ]; then
    echo "$DEVICE_HOSTNAME" > "$R/etc/hostname"
    printf '127.0.1.1\t%s\n' "$DEVICE_HOSTNAME" >> "$R/etc/hosts"
fi
# Made by each device at its first boot, never shared: machine-id (machine-id(5), "uninitialized"), ssh host keys.
echo uninitialized > "$R/etc/machine-id"
mkdir -p "$R/var/lib/dbus"; ln -sf /etc/machine-id "$R/var/lib/dbus/machine-id"
rm -f "$R"/etc/ssh/ssh_host_* "$R/var/lib/systemd/random-seed" "$R/var/lib/systemd/credential.secret" \
    "$R/var/lib/NetworkManager/secret_key"

# Until the network has told it the time the device takes this for today's date (systemd(1)): without it that of
# Debian's systemd, months ago, when the certificates of today's sites were not valid yet.
touch "$R/usr/lib/clock-epoch"

personal=${DEVICE_HOSTNAME:+1}${WIFI_COUNTRY:+1}; personal=${personal:+1}
if [ -s /authorized_keys ]; then
    install -d -m 0700 "$R/root/.ssh"; install -m 0600 /authorized_keys "$R/root/.ssh/authorized_keys"; personal=1
fi
if [ -n "$ROOT_PASSWORD" ]; then printf 'root:%s\n' "$ROOT_PASSWORD" | in_root chpasswd; personal=1; else in_root passwd -q -l root; fi
if [ -n "$WIFI_COUNTRY" ]; then
    echo "WIFI_COUNTRY=$WIFI_COUNTRY" > "$R/etc/default/wifi-country"
fi
if [ -n "$WIFI_SSID" ]; then
    personal=1
    # from the environment: never on a command line or in a log
    WIFI_SSID=$WIFI_SSID WIFI_PSK=$WIFI_PSK /repo/image/wifi-profile.py "$R/etc/NetworkManager/system-connections/wifi.nmconnection"
fi

step "services"
# One list says what starts: image/rootfs/etc/systemd/system-preset, plus the board's.
systemctl --root="$R" preset-all 2>&1 | grep -v '^\(Created\|Removed\|Unit .* is masked\)' || true
# It would ask for a language and a root password on the console of a device without a keyboard.
systemctl --root="$R" -q mask systemd-firstboot.service
# NetworkManager.service brings it along (Also=), whatever the list says, and at the first boot once more: so masked. It
# waits up to a minute for every network the device could have, and then fails; an application asked for on the setup's
# page would start only after that, when the device has long been online.
systemctl --root="$R" -q mask NetworkManager-wait-online.service
in_root depmod "$RELEASE"

step "what this image is"
commit=$(git -c safe.directory='*' -C /repo describe --always --dirty --tags 2>/dev/null || echo unknown)
# of the files it does not know git says nothing there, and they are in the image too
[ -z "$(git -c safe.directory='*' -C /repo status --porcelain --ignored -- image/rootfs "devices/$BOARD" ${ROOTFS_LIKE:+"devices/$ROOTFS_LIKE"} kernel 2>/dev/null)" ] || commit=${commit%-dirty}-dirty
# The standard fields for an image and its device (os-release(5)); applications choose their settings by VARIANT_ID.
# Debian's own file stays, and an update of it does not touch ours.
in_root dpkg-divert --quiet --local --rename --divert /etc/os-release.debian --add /etc/os-release
{
    grep -v '^DEBIAN_VERSION_FULL=' "$R/usr/lib/os-release"      # it would not follow the updates
    printf 'VARIANT="%s"\nVARIANT_ID=%s\nIMAGE_ID=echo-show-debian\nIMAGE_VERSION=%s\n' "$BOARD_NAME" "$VARIANT_ID" "$commit"
} > "$R/etc/os-release"
in_root dpkg-query -W -f='${Package} ${Version} ${Architecture}\n' > "$NEW/packages.txt"
{
    echo "echo-show-debian $commit for $BOARD_NAME${personal:+, with personal settings: do not pass it on}"
    echo "Debian $(cat "$R/etc/debian_version") arm64, systemd $(in_root dpkg-query -W -f='${Version}' systemd), kernel $RELEASE"
    echo "$(wc -l < "$NEW/packages.txt") packages, built on $(date -u '+%F %T') UTC"
} | tee "$NEW/image.txt" > "$R/etc/echoshow-version"
rm -rf "$R"/var/lib/apt/lists/* "$R"/var/cache/apt/* "$R"/var/log/*.log "$R"/var/log/apt "$R/etc/resolv.conf" "$R/root/.bash_history"
ln -s /run/NetworkManager/resolv.conf "$R/etc/resolv.conf"

step "checks"
/repo/image/verify.sh "$R" "$RELEASE" "${personal:-0}" "/repo/devices/$BOARD/verify.sh"

step "initramfs"
I=/work/initramfs
rm -rf "$I"; mkdir -p "$I/bin" "$I/etc"
install -m 0755 /repo/image/initramfs/init "$I/init"
install -m 0755 "$(command -v busybox)" "$I/bin/busybox"
install -m 0755 /usr/sbin/e2fsck.static "$I/bin/e2fsck.static"
gcc -Os -Wall -Werror -static -s -o "$I/bin/reboot-to" /repo/image/initramfs/reboot-to.c
printf 'ROOT_PARTITION=%q\nROOT_DIR=%q\n' "$ROOT_PARTITION" "$ROOT_DIR" > "$I/etc/boot.conf"
# with the C library inside the first two, which is not the version of the third
dpkg-query -W -f='${Package} ${Version} ${Architecture} (initramfs) ${Built-Using}\n' busybox-static e2fsck-static libc6-dev |
    sed 's/ $//' >> "$NEW/packages.txt"
find "$I" -exec touch -h -d @0 {} +
(cd "$I" && find . | LC_ALL=C sort | cpio -o -H newc -R 0:0 --reproducible --quiet) | gzip -9 -n > "$NEW/initramfs.gz"

step "file system"
[ -z "$personal" ] || umask 077         # a network with its password, a key: for who builds it and nobody else
tar -C "$R" --numeric-owner --xattrs --xattrs-include='security.capability' --sort=name -cf - . | gzip -6 -n > "$NEW/rootfs.tar.gz"
size=$(du -sm --apparent-size "$R" | cut -f1)
# Room for the blocks and inodes of the file system itself, and for a first boot before it grows. Kernel 4.9 does not know
# orphan_file: a file system a newer kernel has left in a hurry would be read-only for it.
mke2fs -q -t ext4 -O ^orphan_file -L debian -E lazy_itable_init=0,lazy_journal_init=0 -d "$R" "$NEW/rootfs.img" "$((size * 5 / 4 + 200))M"
e2fsck -fn "$NEW/rootfs.img" > /work/e2fsck.log 2>&1 || { cat /work/e2fsck.log >&2; exit 1; }

if [ -n "$CMDLINE" ]; then
    step "boot images"
    boot_image() { # boot_image FILE COMMAND_LINE; the addresses are those the bootloader uses (devices/BOARD/board.env)
        # shellcheck disable=SC2086
        mkbootimg --header_version 0 $BOOT_VERSION --pagesize "$BOOT_PAGE" --base 0 --kernel_offset "$BOOT_KERNEL" \
            --ramdisk_offset "$BOOT_RAMDISK" --tags_offset "$BOOT_TAGS" --second_offset 0 --cmdline "$2" \
            --kernel "$OUT/$KERNEL_IMAGE" --ramdisk "$NEW/initramfs.gz" -o "$NEW/$1"
        "/repo/devices/$BOARD/check-boot.py" "$NEW/$1"
    }
    boot_image boot.img "$CMDLINE"
    boot_image boot-rescue.img "$CMDLINE rescue"
fi

rm -f "$OUT/SHA256SUMS"; mv "$NEW"/* "$OUT/"; rmdir "$NEW"
(cd "$OUT" && sha256sum -- * > /work/sums && mv /work/sums SHA256SUMS && ls -l && cat image.txt)
step "done"
