# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Checks of this board, read by image/verify.sh.
# shellcheck shell=bash disable=SC2154
check "the mute button does not switch the device off" grep -qx 'HandlePowerKey=ignore' "$R/etc/systemd/logind.conf.d/echoshow.conf"
check "no suspend" grep -qx 'AllowSuspend=no' "$R/etc/systemd/sleep.conf.d/echoshow.conf"
check "watchdog" grep -qx 'RuntimeWatchdogSec=30s' "$R/etc/systemd/system.conf.d/echoshow.conf"
check "nothing reads every control of the sound card" \
    sh -c '[ -f "$1" ] && ! grep -q "^[^#]" "$1"' sh "$R/etc/udev/rules.d/90-alsa-restore.rules"
for unit in alsa-restore.service alsa-state.service; do check "nor writes them back: no $unit" enabled "$unit" masked; done
for unit in echoshow-audio.service echoshow-firmware.service echoshow-wifi-card.timer; do
    check "enabled: $unit" enabled "$unit" enabled
done
# Device 0 has the driver that can stop the kernel. There is no card here, and what ALSA itself says is about the file.
check "speaker and microphones, by name, are the devices 23 and 22" sh -c '[ -x "$1/usr/bin/amixer" ] && cd "$1/etc" &&
    [ "$(sed -nE -e "s/^pcm\.(speaker|microphones) .*/\1/p; s/^\s*(playback|capture)\.pcm +/\1 /p" \
        -e "s/.*type hw card ([0-9]+) device ([0-9]+) .*/\1,\2/p" asound.conf | paste -sd" ")" = \
        "speaker 0,23 microphones 0,22 playback \"speaker\" capture \"microphones\"" ]' sh "$R"
check "and ALSA understands them" sh -c '! for program in aplay arecord; do
    chroot "$1" $program -q -d 1 -D default /dev/null; done 2>&1 | grep "ALSA lib"' sh "$R"
check "applications can tell which device this is" grep -qx 'VARIANT_ID=echo-show-5' "$R/etc/os-release"
check "and the speaker is not left off by a test" grep -qx 'SPEAKER=on' "$R/etc/default/echoshow-audio"
check "a press of the mute button cuts the power" grep -qx 'MUTE_BUTTON=power' "$R/etc/default/echoshow-audio"
check "Bluetooth waits for Wi-Fi" grep -qx 'blacklist mt76x8_bt' "$R/etc/modprobe.d/mt76x8.conf"
check "Wi-Fi driver" [ -s "$R/usr/lib/modules/$RELEASE/extra/mt76x8_wlan.ko" ]
check "Bluetooth driver" [ -s "$R/usr/lib/modules/$RELEASE/extra/mt76x8_bt.ko" ]
