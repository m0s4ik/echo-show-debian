#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Checks a running system from inside (tests/qemu.sh sends it over ssh; it works on a device too):
#   bash in-guest.sh first|second [ROOT_DIR]
boot=${1:-second} root_dir=${2:-}
bad=0
check() { local what=$1; shift; if "$@" > /tmp/check.log 2>&1; then echo "ok    $what"; else echo "FAIL  $what"; sed 's/^/      /' /tmp/check.log | head -n 20; bad=1; fi; }

timeout 120 systemctl is-system-running --wait > /tmp/state 2>/dev/null
echo "      $(uname -r), systemd $(systemctl --version | sed -n '1s/systemd \([0-9]*\).*/\1/p'), $(systemd-analyze time 2>/dev/null | head -n1)"
check "systemd: running, no failed unit" sh -c '[ "$(cat /tmp/state)" = running ] || { cat /tmp/state; systemctl --failed --no-legend; exit 1; }'
check "unified control groups, with memory and pids" sh -c 'grep -q "^cgroup2 /sys/fs/cgroup cgroup2" /proc/mounts && grep -qw memory /sys/fs/cgroup/cgroup.controllers && grep -qw pids /sys/fs/cgroup/cgroup.controllers'
check "a unit can be limited in memory and tasks" sh -c '[ "$(systemd-run -q --wait --pipe -p MemoryMax=50M -p TasksMax=20 sh -c "cat /sys/fs/cgroup\$(cut -d: -f3 /proc/self/cgroup)/memory.max /sys/fs/cgroup\$(cut -d: -f3 /proc/self/cgroup)/pids.max" | tr "\n" " ")" = "52428800 20 " ]'
check "a unit can have a user of its own" systemd-run -q --wait --pipe -p DynamicUser=yes sh -c '[ "$(id -u)" != 0 ]'
# as root, whom nothing but the sandbox stops
check "a unit can be sandboxed" systemd-run -q --wait --pipe \
    -p ProtectSystem=strict -p PrivateTmp=yes -p PrivateDevices=yes -p ProtectHome=yes -p PrivateNetwork=yes \
    -p SystemCallFilter=@system-service -p SystemCallErrorNumber=EPERM sh -c '! touch /etc/.w && [ ! -e /dev/kmsg ] &&
    ! grep -E "eth0|wlan0" /proc/net/dev && [ -z "$(ls -A /root)$(ls -A /tmp)" ] && ! mount -t tmpfs none /mnt'
check "a program that is not root opens a socket" setpriv --reuid=65534 --regid=65534 --clear-groups python3 -c 'import socket; socket.create_connection(("127.0.0.1", 22), 5)'
check "a program waits for another through a pidfd" python3 -c 'import os; p = os.posix_spawn("/bin/false", ["false"], {}); assert os.waitid(os.P_PIDFD, os.pidfd_open(p), os.WEXITED).si_status == 1'
check "root on /, writable, the right folder" sh -c '[ "$(findmnt -no FSTYPE /)" = ext4 ] && touch /root/.w && rm /root/.w && case "$(findmnt -no SOURCE /)" in *"['"${root_dir:+/$root_dir}"']") exit 0;; *"["*) exit 1;; *) [ -z "'"$root_dir"'" ];; esac'
[ -n "$root_dir" ] || check "the file system fills its partition" sh -c 'part=$(lsblk -bnro SIZE "$(findmnt -no SOURCE /)"); fs=$(($(stat -f -c "%b * %S" /))); echo "$fs of $part"; [ "$fs" -gt $((part * 9 / 10)) ]'
check "devices from devtmpfs and udev" sh -c 'grep -q "^devtmpfs /dev" /proc/mounts && [ -e /dev/disk/by-partlabel/userdata ]'
[ ! -e /usr/local/sbin/echoshow-firmware ] || check "firmware of the Wi-Fi chip, from the device itself" sh -c 'cd /usr/lib/firmware && ls && [ "$(ls | wc -l)" = 6 ] && [ -s WIFI_RAM_CODE_MT7668.bin ] && grep -qx "RegP2pIfAtProbe 0" wifi.cfg && ! grep -q " /run/echoshow-firmware " /proc/mounts'
if [ -e /usr/local/sbin/echoshow-wifi-card ]; then
    # with a /sys/class/net of its own, and a systemctl that only says what it was asked
    mkdir -p /tmp/card/state; printf '#!/bin/sh\necho "$@"\n' > /tmp/card/systemctl; chmod 0755 /tmp/card/systemctl
    card() { unshare --mount sh -c 'mount -t tmpfs none /sys/class/net && [ "$1" = missing ] || mkdir /sys/class/net/wlan0
        PATH=/tmp/card:$PATH STATE_DIRECTORY=${2:-/tmp/card/state} /usr/local/sbin/echoshow-wifi-card 2>&1 | tail -n 1' sh "$@"; }
    export -f card
    check "no Wi-Fi card: it restarts twice, and then no more until the card has been there" bash -c 'said=$(for c in missing missing missing missing there missing; do card $c; done | tr "\n" ","); echo "$said"
        [ "$said" = "reboot,reboot,still no wlan0 after two restarts: left as it is,still no wlan0 after two restarts: left as it is,reboot," ]'
    check "nor when the restarts cannot be counted" bash -c 'said=$(card missing /proc); echo "$said"; [ "$said" = "no wlan0, and no way to count the restarts" ]'
    check "not looked for in QEMU" sh -c 'systemctl is-active echoshow-wifi-card.timer && { grep -qs mt8163 /proc/device-tree/compatible || { systemctl start echoshow-wifi-card.service; [ "$(systemctl show -P ConditionResult echoshow-wifi-card.service)" = no ]; }; }'
fi
check "firewall: loaded, closed by default, nothing goes through" sh -c 'for chain in input forward; do
    nft list chain inet filter $chain | grep "policy drop" || exit 1; done'
check "firewall: ssh and mDNS, from the local network only" sh -c '
    rules=$(nft list chain inet filter input | grep -E "dport (22|5353) accept"); echo "$rules"
    [ "$(echo "$rules" | grep -cE "saddr \{.*(tcp dport 22|udp dport 5353) accept")" = 4 ] &&
    ! echo "$rules" | grep -v saddr'
check "network: connected, name resolution" sh -c 'nmcli -t -f STATE general | grep -q "^connected" && getent hosts deb.debian.org'
check "time is kept (timesyncd)" systemctl -q is-active systemd-timesyncd
# the name is one that somebody has chosen, or the one of the first boot
check "the machine has its own identity" sh -c 'grep -qE "^[0-9a-f]{32}$" /etc/machine-id &&
    for key in ed25519 ecdsa rsa; do [ -s /etc/ssh/ssh_host_${key}_key ] || { echo "no $key key"; exit 1; }; done &&
    hostname &&
    if [ "$(systemctl show -P ConditionResult echoshow-hostname)" = yes ]; then hostname | grep -qE "^echoshow-[0-9a-f]{6}$"; else ! hostname | grep -qxE "localhost|"; fi'
check "systemd understands all its settings" sh -c '
    ! journalctl -q -b -o cat -t systemd -t systemd-journald | grep -E "Unknown (key|section)|Failed to parse"'
check "compressed swap" sh -c 'grep -q zram0 /proc/swaps'
[ ! -e /dev/watchdog0 ] || check "systemd has taken over the watchdog" sh -c 'systemctl show -p WatchdogDevice -p RuntimeWatchdogUSec -p WatchdogLastPingTimestamp | tee /dev/stderr | grep -qx WatchdogDevice=/dev/watchdog0 && [ -n "$(systemctl show -P WatchdogLastPingTimestamp)" ]'
check "journal on disk, with this boot" sh -c 'journalctl -q -b -n1 --no-pager && ls -d /var/log/journal/*/'
[ ! -e /proc/hps ] || check "all the processors are on, and stay on" sh -c 'cat /sys/devices/system/cpu/online; [ "$(cat /sys/devices/system/cpu/online)" = "$(cat /sys/devices/system/cpu/possible)" ]'
# The initramfs hands the watchdog over by killing its feeder, and the kernel complains. On the Echo Show 5 two files of the
# vendor's thermal driver have the same name.
check "no kernel warnings" sh -c '! { dmesg --level=emerg,alert,crit; dmesg | grep -E "WARNING:|BUG:|Oops"; } | grep -vE "watchdog did not stop!|sysfs_warn_dup" | grep .'
check "who logs in has services of their own (systemctl --user)" systemctl --user is-active basic.target
if [ "$boot" = second ]; then
    check "a name of the local network is found" sh -c 'getent hosts "$(hostname).local"'
    # the table that is not ours goes when the rules are loaded: nothing is open meanwhile
    check "firewall: closed also with an error in the file of an application" sh -c 'nft add table inet other; echo "}" > /etc/nftables.d/error.nft
        ! systemctl restart nftables; failed=$?; ! nft list tables | grep other && nft list chain inet filter input | grep -q "policy drop"; closed=$?
        rm /etc/nftables.d/error.nft; systemctl restart nftables && [ "$failed $closed" = "0 0" ]'
    check "the time is asked for when a network comes" sh -c 'pid() { systemctl show -P MainPID systemd-timesyncd; }; before=$(pid)
        rm -f /run/systemd/timesync/synchronized; /etc/NetworkManager/dispatcher.d/60-echoshow-clock wlan0 up; sleep 2; echo "$before $(pid)"; [ "$(pid)" != "$before" ]'
    check "the same identity as before" sh -c '[ "$(cat /etc/machine-id /etc/hostname /etc/ssh/ssh_host_ed25519_key.pub | sha256sum)" = "$(cat /root/.identity)" ]'
else
    cat /etc/machine-id /etc/hostname /etc/ssh/ssh_host_ed25519_key.pub | sha256sum > /root/.identity
fi
echo "      errors in the journal:"; journalctl -q -b -p err --no-pager -o cat | sort | uniq -c | sort -rn | head -n 15 | sed 's/^/      /'
exit $bad
