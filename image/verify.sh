#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Checks the files of a system before it becomes an image. Called by image/build.sh:
#   image/verify.sh ROOT KERNEL_RELEASE PERSONAL [BOARD_CHECKS]
# PERSONAL is 1 when config.env put a network, a key or a password in; BOARD_CHECKS is a file with more checks.
set -uo pipefail
R=$1 RELEASE=$2 PERSONAL=$3 BOARD_CHECKS=${4:-}
bad=0
ok()   { echo "ok    $1"; }
fail() { echo "FAIL  $1"; bad=1; }
check() { local what=$1; shift; if "$@" > /tmp/verify.log 2>&1; then ok "$what"; else fail "$what"; sed 's/^/      /' /tmp/verify.log; fi; }
missing() { ! compgen -G "$1" > /dev/null; }
enabled() { local s; s=$(systemctl --root="$R" is-enabled "$1" 2>&1); [ "$s" = "$2" ] || { echo "$1: $s"; return 1; }; }

# systemd 257 is the last version Debian 13 has and the last that starts on a 4.9 kernel
check "systemd 257" grep -q '^systemd 257[.~-]' <(chroot "$R" dpkg-query -W -f='${Package} ${Version}\n' systemd)
check "init is systemd" [ "$(readlink -f "$R/sbin/init")" = "$(readlink -f "$R/usr/lib/systemd/systemd")" ]
check "modules of $RELEASE" [ -s "$R/usr/lib/modules/$RELEASE/modules.dep" ]
# Written here again, and not read from image/rootfs/etc/systemd/system-preset: a line lost there would take its check
# with it.
for unit in NetworkManager.service avahi-daemon.service echoshow-{hostname,screen,usb,wifi-country}.service \
    echoshow-wifi-again.timer nftables.service ssh.service sshd-keygen.service systemd-{pstore,timesyncd}.service \
    thinksmart-setup-boot.service thinksmart-setup-watch.timer; do
    check "enabled: $unit" enabled "$unit" enabled
done
check "left off: systemd-networkd.service" enabled systemd-networkd.service disabled
check "nothing waits for every network: NetworkManager-wait-online.service" enabled NetworkManager-wait-online.service masked
check "a line of fstab that does not mount does not stop the start" sh -c '[ -s "$1" ] && ! grep ^OnFailure= "$1"' sh "$R/etc/systemd/system/local-fs.target"
check "units of this image are well formed, and what it adds to others" \
    systemd-analyze --root="$R" --recursive-errors=no --man=no verify \
    "$R"/etc/systemd/system/{echoshow,thinksmart}-*.{service,timer} \
    serial-getty@ttyGS0.service sshd-keygen.service nftables.service
check "setup from a phone: its chain in the firewall" grep -qE '^\s*jump setup ' "$R/etc/nftables.conf"
check "an application can open its ports" grep -qE '^\s*include "/etc/nftables\.d/\*\.nft"' "$R/etc/nftables.conf"
# as the installer reads its file: one with a mistake would only be left out
check "setup from a phone: the application it offers" sh -c 'offered=$(chroot "$1" /usr/local/sbin/thinksmart-app-install list) && echo "$offered" &&
    [ "$(echo "$offered" | cut -f 1,2 | tr "\t" :)" = "home-companion:not installed" ] && ls "$1/etc/thinksmart-setup/apps.d/home-companion.jpg"' sh "$R"
check "its box starts ticked" grep -qx 'APPS_TICKED="home-companion"' "$R/etc/default/thinksmart-setup"
check "and it is installed only when the setup asks" enabled thinksmart-app-install.service static
check "setup from a phone: what it needs" chroot "$R" sh -c 'for p in dnsmasq qrencode iw nft nmcli hostnamectl useradd chpasswd sudo; do command -v $p || exit 1; done; python3 -I /usr/local/sbin/thinksmart-setup render --state waiting --plain'
check "the screen: what it is drawn with" chroot "$R" sh -c 'cd /usr/share/fonts/truetype/dejavu &&
    ls DejaVuSansMono.ttf DejaVuSansMono-Bold.ttf && python3 -IBc "import PIL.Image, PIL._imagingft"'
check "a login for the serial console" [ -x "$R/usr/bin/login" ]
# as sshd itself understands its settings, with a key for this question only
check "sshd takes keys only" chroot "$R" sh -c 'd=$(mktemp -d) && mkdir /run/sshd
    ssh-keygen -q -t ed25519 -N "" -f "$d/key" && /usr/sbin/sshd -T -h "$d/key" > "$d/all"
    grep -E "^(passwordauth|kbdinteractiveauth|pubkeyauth)entication |^permitrootlogin " "$d/all" > "$d/ours"
    said=$(sort "$d/ours"); rm -r "$d" /run/sshd; echo "$said"
    [ "$(echo $said)" = "kbdinteractiveauthentication no passwordauthentication no permitrootlogin without-password \
pubkeyauthentication yes" ]'

check "every program can read what this image adds" sh -c 'cd "$1" && ! find etc/asound.conf etc/apt/apt.conf.d etc/systemd etc/udev usr/local \
    ! -type l \( ! -perm -o=r -o \( -type d -o -path "usr/local/sbin/*" \) ! -perm -o=x \) | grep .' sh "$R"
check "groups of the devices" chroot "$R" getent group audio video input tty render netdev
check "it says what it is" grep -qx 'IMAGE_ID=echo-show-debian' "$R/etc/os-release"
check "the disk becomes read-only after an error" \
    grep -qE '^PARTLABEL=\S+ / ext4 \S*\berrors=remount-ro\b' "$R/etc/fstab"
check "security updates, with the key they are signed with" sh -c 'sources=$1/etc/apt/sources.list.d/debian.sources
    grep -qx "Suites: trixie-security" "$sources" || exit 1
    for key in $(sed -n "s/^Signed-By: //p" "$sources"); do ls "$1$key" || exit 1; done' sh "$R"
check "it is still Debian 13" sh -c '. "$1" && [ "$ID $VERSION_ID" = "debian 13" ]' sh "$R/etc/os-release"

# what every device makes for itself
check "no machine-id" grep -qx uninitialized "$R/etc/machine-id"
check "no ssh host keys" missing "$R/etc/ssh/ssh_host_*"
if [ "$PERSONAL" = 0 ]; then
    check "no network but the one over USB" sh -c 'cd "$1" && [ "$(find etc/NetworkManager usr/lib/NetworkManager -name "*.nmconnection")" = etc/NetworkManager/system-connections/usb.nmconnection ]' sh "$R"
    check "no ssh key" missing "$R/root/.ssh/*"
    check "root has no password" grep -q '^root:[!*]' "$R/etc/shadow"
else        # with a network in the image the setup does not open by itself: what follows is the way in
    # shellcheck disable=SC1091
    [ ! -r /config.env ] || . /config.env
    [ ! -s /authorized_keys ] || check "config.env: the ssh key, where sshd looks for it" \
        sh -c 'cmp /authorized_keys "$1/authorized_keys" &&
        [ "$(stat -c "%a %u" "$1" "$1/authorized_keys" | paste -sd,)" = "700 0,600 0" ]' sh "$R/root/.ssh"
    [ -z "${ROOT_PASSWORD:-}" ] || check "config.env: the password of root" grep -q '^root:\$' "$R/etc/shadow"
    [ -z "${WIFI_SSID:-}" ] || check "config.env: the network" \
        sh -c '[ "$(stat -c "%a %u" "$1")" = "600 0" ]' sh "$R/etc/NetworkManager/system-connections/wifi.nmconnection"
    [ -z "${WIFI_COUNTRY:-}" ] || check "config.env: the country" \
        grep -qx "WIFI_COUNTRY=$WIFI_COUNTRY" "$R/etc/default/wifi-country"
fi
# files of the manufacturer are taken from the device itself, never put in an image (docs/redistribution.md)
check "no firmware" missing "$R/usr/lib/firmware/*"
check "nor anywhere else, by name" sh -c '! find "$1" \( -iname "*mt7668*" -o -iname "*mt76x8.dat" -o -iname wifi.cfg -o -iname "gt9xx*" -o -iname "*goodix_*" \) | grep .' sh "$R"
# shellcheck disable=SC1090
[ ! -r "$BOARD_CHECKS" ] || . "$BOARD_CHECKS"
exit $bad
