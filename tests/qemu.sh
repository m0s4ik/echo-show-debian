#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Starts the system of a board in QEMU, twice, and checks it from inside over ssh: does this Debian start on this 4.9
# kernel, from the same initramfs and the same files that go on the device? The kernel is the "qemu" board's: same
# source and same debian.config, without the vendor's drivers, which need their hardware. Wi-Fi and the setup from a
# phone are tried with simulated radios (tests/in-guest-wifi.sh, tests/in-guest-setup.py), the USB port with a simulated
# cable (tests/in-guest-usb.py), the screen with a simulated framebuffer (tests/in-guest-screen.py).
#
#   ./kernel/build.sh qemu && ./image/build.sh BOARD
#   ./tests/qemu.sh [BOARD]                  where the image looks for Debian: rootfs.img alone in the partition, as in the
#                                            final layout, or, when it was built with a ROOT_DIR, that folder
#   ROOT_DIR=debian ./tests/qemu.sh [BOARD]  rootfs.tar.gz in a folder of a partition with other files, as in a trial
#
# BOARD is checkers by default. Exit status 0 when every check passes. Needs Docker; two and a half minutes.
set -euo pipefail

if [ "${1:-}" != --inside ]; then
    REPO=$(cd "$(dirname "$0")/.." && pwd)
    BOARD=${1:-checkers}
    BUILD_DIR=${BUILD_DIR:-$REPO/build}
    for f in "$BOARD/rootfs.img" "$BOARD/rootfs.tar.gz" "$BOARD/initramfs.gz" qemu/Image.gz qemu/modules.tar.gz; do
        [ -s "$BUILD_DIR/out/$f" ] || { echo "missing $BUILD_DIR/out/$f" >&2; exit 1; }
    done
    image=$(docker build -q -t echo-show-test "$REPO/image")
    exec docker run --rm --init -e TINI_KILL_PROCESS_GROUP=1 ${ROOT_DIR+-e "ROOT_DIR=$ROOT_DIR"} -v "$REPO:/repo:ro" -v "$BUILD_DIR:/build:ro" \
        "$image" /repo/tests/qemu.sh --inside "$BOARD"
fi

BOARD=$2
OUT=/build/out
/repo/kernel/made-from.sh qemu "$OUT/qemu/build.txt"
W=/work; mkdir -p $W/i; cd $W
START=65                                    # MiB: where the partition with Debian begins on the disk
OFFSET="?offset=$((START * 1048576))"         # and for the programs of e2fsprogs, after the name of the disk
step() { echo "=== $(date +%T) $*"; }
(cd i && gzip -dc "$OUT/$BOARD/initramfs.gz" | cpio -i --quiet)
[ -n "${ROOT_DIR+set}" ] || ROOT_DIR=$(. i/etc/boot.conf && echo "$ROOT_DIR")

step "disk with the partition names of the device; Debian in ${ROOT_DIR:-the whole partition}"
# A key for this run only, in authorized_keys2: sshd reads that file too, and the setup from a phone does not, so for it
# this is a device that nobody can log in to. Nor has it a network, also when the image was made with one: the setup has
# to open.
ssh-keygen -q -t ed25519 -N '' -f key
truncate -s 3G disk.img
sfdisk -q disk.img <<PARTITIONS
label: gpt
start=2048, size=131072, name="system"
start=$((START * 2048)), size=$((2900 * 2048)), name="userdata"
PARTITIONS
# The device's own system, with the firmware the image takes from it (devices/*/rootfs/usr/local/sbin/echoshow-firmware):
# invented files, one that must stay there, and a journal left half way, which a careless mount would write back.
mkdir -p system/vendor/firmware
for f in WIFI_RAM_CODE_MT7668.bin WIFI_RAM_CODE2_SDIO_MT7668.bin mt7668_patch_e2_hdr.bin EEPROM_MT7668.bin TxPwrLimit_MT76x8.dat gt9xx_fw.bin; do
    echo "not the real $f" > "system/vendor/firmware/$f"
done
printf 'ScreenOnBeaconTimeoutCount 20\nRegP2pIfAtProbe 1\n' > system/vendor/firmware/wifi.cfg
mke2fs -q -t ext4 -d system system.img 64M
debugfs -w -R 'feature needs_recovery' system.img > /dev/null 2>&1
dd if=system.img of=disk.img bs=1M seek=1 conv=notrunc status=none
system_sum() { dd if=disk.img bs=1M skip=1 count=64 status=none | sha256sum; }
system_before=$(system_sum)
if [ -n "$ROOT_DIR" ]; then
    R=disk/$ROOT_DIR
    mkdir -p "$R"
    tar -xzpf "$OUT/$BOARD/rootfs.tar.gz" -C "$R" --numeric-owner --xattrs --xattrs-include='security.capability'
    rm -f "$R/root/.ssh/authorized_keys" "$R/etc/NetworkManager/system-connections/wifi.nmconnection"
    install -d -m 0700 "$R/root/.ssh"; install -m 0600 key.pub "$R/root/.ssh/authorized_keys2"
    echo "not Debian's" > disk/another-system
    mke2fs -q -t ext4 -d disk userdata.img 2900M
    dd if=userdata.img of=disk.img bs=1M seek=$START conv=notrunc,sparse status=none
    rm -rf disk userdata.img
else
    dd if="$OUT/$BOARD/rootfs.img" of=disk.img bs=1M seek=$START conv=notrunc,sparse status=none
    debugfs -w -f /dev/stdin "disk.img$OFFSET" > debugfs.log 2>&1 <<COMMANDS
rm /etc/NetworkManager/system-connections/wifi.nmconnection
mkdir /root/.ssh
rm /root/.ssh/authorized_keys
write key.pub /root/.ssh/authorized_keys2
set_inode_field /root/.ssh mode 040700
set_inode_field /root/.ssh/authorized_keys2 mode 0100600
COMMANDS
fi
# the initramfs of the board, with the folder of this run in its settings
(cd i && sed -i "s|^ROOT_DIR=.*|ROOT_DIR='$ROOT_DIR'|" etc/boot.conf && find . | cpio -o -H newc -R 0:0 --quiet | gzip -1 > ../initramfs.gz)

# The networks to join: a plain one; one with a name and a password full of characters that mean something somewhere
# (hostapd takes them as numbers: only the profile has to get them right); one that offers WPA2 and WPA3, as many routers do.
mkdir -p wifi; cp /opt/hostapd.deb wifi/
dpkg-deb --fsys-tarfile /opt/busybox.deb | tar -xOf - ./usr/bin/busybox > wifi/busybox; chmod 0755 wifi/busybox
tar -xzOf "$OUT/qemu/modules.tar.gz" --wildcards '*/mac80211_hwsim.ko' > wifi/mac80211_hwsim.ko
wpa2_key() { python3 -c 'import hashlib, sys; print(hashlib.pbkdf2_hmac("sha1", sys.argv[2].encode(), sys.argv[1].encode(), 4096, 32).hex())' "$@"; }
network() {  # network NAME SSID PASSWORD [wpa3]
    WIFI_SSID=$2 WIFI_PSK=$3 /repo/image/wifi-profile.py "wifi/$1.nmconnection"
    {
        printf '%s\n' interface=wlan1 driver=nl80211 "ssid2=$(printf %s "$2" | od -An -tx1 | tr -d ' \n')" hw_mode=g channel=6 ieee80211n=1 \
            wmm_enabled=1 wpa=2 rsn_pairwise=CCMP
        if [ -z "${4:-}" ]; then printf '%s\n' wpa_key_mgmt=WPA-PSK "wpa_psk=$(wpa2_key "$2" "$3")"
        else printf '%s\n' "wpa_key_mgmt=WPA-PSK SAE" ieee80211w=1 "wpa_psk=$(wpa2_key "$2" "$3")" "sae_password=$3"; fi
    } > "wifi/$1.conf"
}
network plain "Test network" "correct horse battery"
network odd ' 12;ca\sà#' ' a\b;c "d" #=$x'
network mixed "Both" "correct horse battery" wpa3
# a framebuffer and an input device that are only memory
mkdir screen
for module in vfb uinput; do tar -xzOf "$OUT/qemu/modules.tar.gz" --wildcards "*/$module.ko" > screen/$module.ko; done

# One start of the machine, with its checks, up to the power off. Exit status 1: a check failed; 2: it did not start.
machine() (  # machine NAME DISK PORT: NAME is the function with the checks
    log=$1.log disk=$2 port=$3 result=0
    : > "$log"
    qemu-system-aarch64 -M virt,gic-version=2 -cpu cortex-a53 -smp 4 -m 1024 -accel tcg,thread=multi \
        -kernel "$OUT/qemu/Image.gz" -initrd initramfs.gz -append "console=ttyAMA0" \
        -drive "file=$disk,format=raw,if=none,id=d" -device virtio-blk-device,drive=d \
        -netdev "user,id=n,hostfwd=tcp:127.0.0.1:$port-:22" -device virtio-net-device,netdev=n \
        -display none -monitor none -serial "file:$log" -no-reboot &
    QEMU=$!
    trap 'kill $QEMU 2>/dev/null || true' EXIT
    wait_ssh || { explain; exit 2; }
    "$1" || result=1
    guest systemctl poweroff || true
    for ((i = 0; i < 30; i++)); do kill -0 $QEMU 2>/dev/null || break; sleep 1; done
    if kill -0 $QEMU 2>/dev/null; then echo "FAIL  it does not power off"; result=1; tail -n 15 "$log"; kill $QEMU; fi
    wait $QEMU 2>/dev/null || true
    ! grep -a -E 'Kernel panic|Oops|BUG:|WARNING:' "$log" || { echo "FAIL  kernel errors ($1)"; result=1; }
    exit $result
)
guest() { ssh -q -i key -p "$port" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=5 -o ServerAliveInterval=5 root@127.0.0.1 "$@"; }
# Nobody knocks before the login prompt. Packets that reach the simulated network card before Linux has opened it can leave
# its receiving side stuck for good: they go on arriving, and the kernel gets no more interrupts from it (one start in
# fifteen, on a busy computer).
wait_ssh() {  # until ssh answers: 70 s for the login prompt, 30 more for ssh
    local what="login prompt" end=$((SECONDS + 70))
    while :; do
        if [ "$what" = ssh ]; then guest true 2>/dev/null && return; elif grep -qa 'login: ' "$log"; then what=ssh end=$((SECONDS + 30)); fi
        kill -0 $QEMU 2>/dev/null || { echo "the machine stopped"; return 1; }
        [ $SECONDS -lt $end ] || { echo "no $what"; return 1; }
        sleep 0.5
    done
}
explain() {  # the end of the console and the errors of the journal, read from the disk of the machine
    tail -n 25 "$log"
    kill $QEMU 2>/dev/null || true; wait $QEMU 2>/dev/null || true
    mkdir -p "journal.$port"
    debugfs -R "rdump ${ROOT_DIR:+/$ROOT_DIR}/var/log/journal journal.$port" "$disk$OFFSET" > /dev/null 2>&1
    journalctl -q -D "journal.$port" -p warning --no-pager -o short-monotonic | tail -n 60
}

files() { tar -cf - wifi screen | guest 'tar -C /tmp -xf - --no-same-owner'; }
first() {  # the setup takes a minute, and waits for in-guest.sh before it changes the name of the machine
    local bad=0
    { files && guest python3 - first < /repo/tests/in-guest-setup.py; } > setup.txt 2>&1 &
    guest bash -s first "$ROOT_DIR" < /repo/tests/in-guest.sh || bad=1
    wait $! || bad=1
    cat setup.txt
    # as a power cut can leave it: the next start makes it again
    guest 'true > /etc/ssh/ssh_host_rsa_key; sync' || bad=1
    return $bad
}
second() {
    local bad=0
    guest bash -s second "$ROOT_DIR" < /repo/tests/in-guest.sh || bad=1
    files || bad=1
    guest python3 - < /repo/tests/in-guest-mute.py > mute.txt 2>&1 &    # beside the next, that has nothing to do with it
    guest bash -s < /repo/tests/in-guest-wifi.sh || bad=1
    wait $! || bad=1
    cat mute.txt
    guest python3 - < /repo/tests/in-guest-usb.py || bad=1
    guest python3 - < /repo/tests/in-guest-screen.py || bad=1       # after the first, whose network it joins
    return $bad
}
copy() { files && guest python3 - second < /repo/tests/in-guest-setup.py; }

result=0
step "first boot, without a network: the setup from a phone is open"
machine first disk.img 2222 || { [ $? = 1 ] || exit 1; result=1; }
# The setup and the other checks both want wlan0 for a minute: so two machines, at the same time.
step "second boot, and the setup again in a copy of the machine"
cp --sparse=always disk.img copy.img
machine copy copy.img 2223 > copy.txt 2>&1 &
machine second disk.img 2222 || result=1
wait $! || result=1
cat copy.txt
[ "$(system_sum)" = "$system_before" ] || { echo "FAIL  the partition of the device's own system was written"; result=1; }
step "$([ $result = 0 ] && echo 'every check passed' || echo 'SOME CHECKS FAILED')"
exit $result
