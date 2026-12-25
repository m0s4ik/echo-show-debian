# First trial of a kernel

How to start on the device a kernel that nobody has tried on it, beside a system that works and **without losing it**:
first only a shell, which touches no partition, then Debian. To install an image that is known to start,
[install.md](install.md) is all there is to do.

> **State**: done once, on 25 December 2026, on a device with TECHO5, with Debian copied from that system over ssh and
> not by the script: the shell answered 7 seconds after `fastboot continue`, Debian was on the network after 18. The way
> back has been tried up to fastboot and TECHO5's start, not since Debian has been in charge.

**Two rules.** After `fastboot flash` comes only `boot`: another name can leave the device dead for good
([boot.md](boot.md#partitions)). And do not pull the plug after a crash: the kernel log is lost with the power.

You need what [install.md](install.md#before) says, and nothing in the headphone jack. In `image/config.env` set
`ROOT_PASSWORD` too: the serial port on the USB cable is the way in that needs nothing else. If you put your network
there, take one that is WPA2 only: WPA3 has not been tried on this chip. An image with your settings is yours: do not
pass it on.

## 1. All but `boot`

```sh
tools/install.py --files build/out/checkers
```

Let it copy `/data` too: its file system is about to be used by a kernel nobody has tried there. To the last question
answer **no**: the copies are made, Debian is in its folder, `boot` is as it was, and the device waits in fastboot. Try
the way back now, without writing anything:

```sh
fastboot continue                   # the present system starts again
```

If that is an earlier Debian of this project, use `tools/install.py --restore` instead: the new one has its folder now.

## 2. Only a shell

The same kernel, stopped before it touches any partition. From fastboot (hold **volume down** alone while giving power):

```sh
fastboot flash boot build/out/checkers/boot-rescue.img
fastboot continue
```

Within half a minute a serial port appears on the computer, `/dev/cu.usbmodem*` on a Mac and `/dev/ttyACM0` on Linux:
`screen /dev/ttyACM0 115200`, and Enter for the prompt. In that shell:

```sh
touch /run/stay                                  # or in fifteen minutes it restarts into fastboot, also while you type
uname -r; cat /proc/device-tree/version; echo    # 4.9.337-checkers, dvt
cat /proc/wdk                                    # the watchdog: 1 (on) and 30 seconds
grep -h PARTNAME /sys/class/block/*/uevent       # the names of boot.md
e2fsck.static -n /dev/mmcblk0p16                 # userdata; it only reads
dmesg | grep -iE 'error|fail|mt76|musb' | head -40
reboot-to bootloader                             # fastboot, without touching the device
```

If no serial port comes, the device goes back to fastboot by itself after fifteen minutes; or hold volume down while it
restarts. If it keeps restarting, see [install.md](install.md#if-it-does-not-start). The system there was comes back
with `tools/install.py --restore`.

## 3. Debian

```sh
fastboot flash boot build/out/checkers/boot.img
fastboot continue
```

The first start takes a minute or two: it makes the ssh keys, and takes the Wi-Fi firmware from the partition `system`.
Then the device answers as `echoshow-xxxxxx.local`, or with the name you gave it, over Wi-Fi and over the USB cable,
which is a network card and a serial port together (the serial port asks for `ROOT_PASSWORD`; without one, only ssh).
From Linux the network over the cable wants [one command](hardware.md#usb) first.

```sh
ssh root@echoshow-xxxxxx.local 'bash -s first echo-show-debian' < tests/in-guest.sh
```

The way back, and how to take Debian away: [install.md](install.md#the-way-back).
