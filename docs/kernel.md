# The kernel

Linux 4.9.337, the tree that [amazon-oss](https://github.com/amazon-oss/android_kernel_amazon_mt8163) keeps for the
Echo Show boards with a MediaTek MT8163, at the commit written in [upstream.lock](../upstream.lock). It is an Android
kernel: this page says what we change to run Debian on it, and why. `kernel/build.sh BOARD` does everything here.

## Options

The start is the board's own configuration in that tree (`checkers_defconfig`). On top go the files of
[kernel/config](../kernel/config), one line per option, with the reason next to it:

| File | What |
|---|---|
| `debian.config` | what systemd 257 and ordinary Debian programs need, for every board |
| `mt8163.config` | what the hardware needs besides its own configuration |
| `qemu.config` | the virtual machine of the tests, in place of the hardware |

The build stops if one of those lines is not in the final configuration. It matters: with
`CONFIG_ANDROID_DEFAULT_SETTING`, which these boards have on, some 190 options cannot be changed, and `make` says
nothing about it.

What goes: Android's binder, ashmem and sdcardfs, SELinux and audit, the rule that lets only some groups open a socket,
the old iptables tables, the helper program for missing firmware. What comes: `devtmpfs`, file handles, namespaces,
the pids and memory control groups, `autofs`, access lists on `tmpfs`, nftables, a serial port and a network card over
USB. All the drivers of the hardware are compiled exactly as before.

### What this kernel does not have

| Missing | What it means |
|---|---|
| cpu controller in the unified control groups (4.15) | `CPUWeight=` and `CPUQuota=` of a unit do nothing |
| longest-prefix map for BPF (4.11) | `IPAddressAllow=` and `IPAddressDeny=` do nothing: the firewall is nftables, and it is on |
| `cgroup.freeze` (5.2), `cgroup.kill` (5.14) | nothing that depends on them works |
| `hidepid=` for one mount of `/proc` (5.8) | `ProtectProc=` does nothing |
| BPF programs on a control group, for devices and sockets (4.15 on) | `DevicePolicy=`, `DeviceAllow=`, `SocketBindAllow=`, `SocketBindDeny=` and `RestrictNetworkInterfaces=` do nothing; `PrivateDevices=` works |
| cpuset controller in the unified control groups (5.0) | `AllowedCPUs=` does nothing; `CPUAffinity=` works |
| user namespaces | left out by choice; a unit with `PrivateUsers=yes` does not start |

What does nothing says nothing, or a line in the journal. These work: `MemoryMax=`, `TasksMax=`, `ProtectSystem=`,
`PrivateTmp=`, `PrivateDevices=`, `DynamicUser=`, `RestrictNamespaces=`, `RestrictAddressFamilies=`, system call filters.
[tests/in-guest.sh](../tests/in-guest.sh) tries the main ones.

## Patches

First the six of TECHO5, downloaded and unchanged ([CREDITS.md](../CREDITS.md)). Then ours, in
[kernel/patches](../kernel/patches); each file says what it is for.

| Patch | Boards | Why |
|---|---|---|
| `0001-mediatek-firmware-files-without-a-user-helper` | all | the vendor's platform option forces the firmware helper on: a missing file would cost a minute |
| `0002-mt8163-amzn-playback-ring-always-in-dram` | all | playing a sound could stop the kernel |
| `0003-mt8163-amzn-playback-no-mmap-whole-blocks` | all | or write where it should not: past the end of its buffer, or in the first page of the memory |
| `0004-ext4-umount-in-a-namespace-is-not-the-last-one` | all | an error in the log and a write on the disk for every service that starts |
| `0005-mtk_wdt-no-line-in-the-log-at-every-ping` | all | the watchdog, fed as it should be, filled the log |
| `0006-waitid-with-a-pidfd` | all | NetworkManager could not tell how the programs it starts had ended |
| `0007-mtk_wdt-on-from-the-probe` | all | a kernel that hung while starting stayed there until somebody pulled the plug |
| `0008-mediatek-uart-send-later-what-does-not-fit-now` | all | systemd could wait 30 seconds to close the serial console, and the watchdog restarted the device: half of the starts and restarts |
| `0009-mt8163-amzn-no-mmap-on-any-device` | all | fifteen more devices of the card gave that first page to any program in the group `audio`; the first one, `hw:0,0`, is closed |
| `0010-mt8163-amzn-play-all-that-is-written` | all | a program that writes blocks not made of 16 samples lost a piece of each, in silence |
| `0011-mediatek-three-threads-that-wait-are-not-hung` | all | after ten minutes the kernel had no warnings left for a program that is really blocked |
| `checkers/0001-checkers-the-two-microphones-apart` | checkers | without it the two microphones arrive already mixed |
| `checkers/0002-rt5616-the-amplifier-only-while-the-line-out-plays` | checkers | the amplifier of the speaker is on only when there is something to hear: left on, it hums |
| `checkers/0003-amzn-mt-spi-pcm-a-stop-counts-before-the-reader-begins` | checkers, cronos | a start of the microphones taken back at once left them busy until the next restart, and the program that had them could not be stopped. After an overrun, up to 160 ms of old sound came once more |
| `checkers/0004-mt8163-amzn-the-microphones-are-back-when-their-power-is` | checkers | the mute button cuts their power, and a program that was recording heard nothing more until it was restarted |
| `checkers/0005-misc-gating-more-time-for-the-latch` | checkers | the latch behind the mute button can take a second, and the driver gave up after little more: the microphones would have stayed on |
| `mt76x8_wlan/0001-no-null-pointers-in-two-cfg80211-calls` | Wi-Fi driver | two calls that would stop the kernel |
| `mt76x8_wlan/0002-ft-sae-is-not-sae` | Wi-Fi driver | WPA3 with fast roaming could not join |
| `mt76x8_wlan/0003-private-commands-need-net-admin` | Wi-Fi driver | any program could give commands to the driver, and stop the kernel |
| `qemu/0001-irqchip-gic-v3-build-without-mediatek` | qemu | that kernel has no MediaTek code |

Nothing has been proposed to anybody yet. A correction to somebody else's code belongs with them; ours goes when theirs is
there. For that reason the Wi-Fi driver is taken one commit after the branch it comes from: that commit, proposed there by
Michał Szczepaniak ([pull request 2](https://github.com/amazon-oss/android_kernel_amazon_mt76x8-wifi/pull/2)), lets a
current wpa_supplicant (2.11) join.

## Two more things from outside

The Wi-Fi driver is compiled with fewer words than its authors chose: warnings and errors only, and never the names of the
networks or the address of the device. The rules of every country for Wi-Fi come from
[wireless-regdb](https://git.kernel.org/pub/scm/linux/kernel/git/wens/wireless-regdb.git) and are compiled in: this
kernel is too old for the file Debian has.

## Compiler

GCC 8.3 of Debian 10, in a container: the tree does not build with a current one. With the options of TECHO5's kernel
it gives, for the same source, a kernel of the same size to the byte, and the five device trees are identical to the
ones in their image: what we learn from their kernel holds for ours.

## Changing version

One source at a time, with the reason in the commit ([upstream.lock](../upstream.lock)). Then: every option still taken,
no unknown symbol in the modules (the build checks both), `tests/qemu.sh`, and the device. The branch we follow has moved
since our commit and already has some of the fixes above, such as the headphone jack and the two microphones: the next
move will take patches away.
