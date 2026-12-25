#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Wi-Fi without a radio: the kernel makes some (mac80211_hwsim), hostapd is an access point on the second, and the
# NetworkManager and wpa_supplicant of this image join it with the first, through this kernel's cfg80211, with a profile
# made as image/build.sh makes it. The driver of the board is not in this: it needs its chip.
# tests/qemu.sh sends it, after the files in /tmp/wifi:  bash in-guest-wifi.sh
cd /tmp/wifi || exit 1
bad=0
check() { local what=$1; shift; if "$@" > check.log 2>&1; then echo "ok    $what"; else echo "FAIL  $what"; sed 's/^/      /' check.log | head -n 30; bad=1; fi; }
country() { echo WIFI_COUNTRY=IT > /etc/default/wifi-country; systemctl restart echoshow-wifi-country.service && sleep 1 && iw reg get && iw reg get | grep -q '^country IT: DFS-ETSI'; }
joined() {  # joined AKM: the kind of key it ends up with
    local i
    for ((i = 0; i < 40; i++)); do
        [ "$(nmcli -g GENERAL.STATE device show wlan0 2>&1)" != "100 (connected)" ] || { wpa_cli -i wlan0 status; wpa_cli -i wlan0 status | grep -q "^key_mgmt=$1\$"; return; }
        sleep 1
    done
    nmcli device; journalctl -q -b --no-pager -o cat -u NetworkManager -u wpa_supplicant | tail -n 20; tail -n 5 hostapd.log; return 1
}
check "three simulated radios" sh -c 'insmod ./mac80211_hwsim.ko radios=3 && sleep 1 && nmcli device set wlan1 managed no &&
    nmcli device set wlan2 managed no && ip link show wlan0'
check "channels of a country, from the rules in the kernel" country
dpkg-deb -x hostapd.deb ap
access_point() { ap/usr/sbin/hostapd "$1.conf" > hostapd.log 2>&1 & }
profile() {
    install -m 0600 "$1.nmconnection" /etc/NetworkManager/system-connections/wifi.nmconnection
    # There is no DHCP server here; and a new uuid, or it is the one just switched off by hand, which stays off.
    sed -i "s/^method=auto/method=link-local/; s/^uuid=.*/uuid=$(cat /proc/sys/kernel/random/uuid)/" /etc/NetworkManager/system-connections/wifi.nmconnection
    nmcli connection reload
}
refused() {  # NetworkManager has asked for another password, and has given up
    local i
    for ((i = 0; i < 40; i++)); do
        journalctl -q -b -o cat -u NetworkManager | grep "asking for new key" && [[ "$(nmcli -g GENERAL.STATE device show wlan0)" = 30* ]] && return
        sleep 1
    done
    return 1
}
seldom() {  # NetworkManager, that has already met two access points of this network, would look for others every five minutes
    local i
    systemctl stop NetworkManager
    { echo '[seen-bssids]'; sed -n 's/^uuid=//p' /etc/NetworkManager/system-connections/wifi.nmconnection |
        sed "s/$/=$(cat /sys/class/net/wlan1/address),$(cat /sys/class/net/wlan2/address),/"; } > /var/lib/NetworkManager/seen-bssids
    systemctl start NetworkManager; nmcli device set wlan1 managed no; nmcli device set wlan2 managed no
    joined WPA2-PSK || return
    for ((i = 0; i < 10; i++)); do
        wpa_cli -i wlan0 get_network 0 bgscan
        [ "$(wpa_cli -i wlan0 get_network 0 bgscan)" != '"simple:300:-65:3600"' ] || return 0
        sleep 1
    done
    journalctl -q -b --no-pager -o cat -u NetworkManager-dispatcher | tail; return 1
}
again() { systemctl is-active echoshow-wifi-again.timer && systemctl start echoshow-wifi-again.service && joined WPA2-PSK; }

while read -r name akm what; do
    access_point "$name"; profile "$name"
    check "Wi-Fi joined: $what" joined "$akm"
    nmcli -w 5 connection down wifi > /dev/null 2>&1; kill %% ; wait
done <<'NETWORKS'
plain WPA2-PSK WPA2
odd WPA2-PSK WPA2, odd name and password
mixed SAE WPA2 and WPA3, it takes WPA3
NETWORKS

# an access point that does not finish the handshake: for NetworkManager the password is wrong
sed 's/^wpa_psk=.*/wpa_psk=0000000000000000000000000000000000000000000000000000000000000000/' plain.conf > refuses.conf
access_point refuses; profile plain
check "Wi-Fi refused" refused
kill %% ; wait; access_point plain
check "Wi-Fi joined all the same, at the next try of echoshow-wifi-again" again
check "Wi-Fi: other access points are looked for once an hour" seldom
nmcli -w 5 connection down wifi > /dev/null 2>&1; kill %% ; wait
rm -f /etc/NetworkManager/system-connections/wifi.nmconnection /etc/default/wifi-country
nmcli connection reload
exit $bad
