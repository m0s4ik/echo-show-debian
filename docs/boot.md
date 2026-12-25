# How it starts

From power to systemd on an Echo Show 5 (1st generation) unlocked with amonet and kaeru, and what happens when a step
fails. What the bootloader does was read in its program, in kaeru's source and in the start of a real device.

> **State**: it starts like this on an Echo Show 5 since 25 December 2026, dozens of times. There too: the shell, the
> watchdog, the restart after an error of the kernel and its log. The ways out that wait for minutes, and a file system
> that needs a repair, have been tried in QEMU only.

1. **Preloader and LK**, Amazon's. The unlock puts **kaeru** in the partition `expdb`, and LK continues from there.
2. kaeru looks at the keys and at what the last restart asked for, then starts `boot`, or its **fastboot**, or the recovery.
3. LK unpacks the kernel of `boot`, picks a device tree, completes the command line, and starts the kernel.
4. **`/init`** of our initramfs ([image/initramfs/init](../image/initramfs/init)) finds the partition with Debian,
   checks it, mounts it, and hands over to **systemd**.

## The boot image

| | |
|---|---|
| Header | Android, version 0, page of 2048 bytes; no signature is checked after the unlock |
| Kernel | gzip only, at `0x40080000` (a multiple of `0x80000`), 28 MiB at most when unpacked |
| Device trees | after the kernel, all five, and nothing after them. LK takes the one whose `version` matches the board: `dvt` on the devices sold, `proto` for one it does not know; there is a fifth, `pvt`, which LK has no name for |
| Initramfs | gzip, or xz with `--check=crc32`, at `0x69244e00` |
| Command line | starts with `bootopt=64S3,32N2,64N2`: without it the kernel is entered in 32-bit mode |
| Size | 16 MiB with everything, the size of `boot` |

An image that breaks one of these rules stops at the logo without a word. That is why the build ends with
[check-boot.py](../devices/checkers/check-boot.py), which can also be run on an image built by somebody else. A copy of
the device's own `boot`, taken to go back to it, is checked with its sha256 instead: it has already started there, and
Fire OS's follows rules of its own.

**The command line is short.** LK writes it in a buffer of 1024 characters, adds some 815 of its own, and does not
check: what does not fit overwrites its memory. `check-boot.py` allows 150. LK also always adds `root=/dev/ram`, so
`root=` in ours would mean nothing: the settings of the start are in `/etc/boot.conf`, inside the initramfs. The kernel
is not to be built with `CONFIG_CMDLINE_FORCE`: the panel's driver needs what LK writes there.

There is no way to try a kernel without writing it: this fastboot has no `boot` command.

## When something goes wrong

| What happens | What the device does |
|---|---|
| no partition, no folder, no Debian, a systemd that does not run, a file system that cannot be repaired | a root shell on the USB port (a serial port, `/dev/ttyACM0` or `/dev/cu.usbmodem*`): Enter, and its first lines say why |
| 15 minutes in that shell, used or not, without `touch /run/stay` | restarts into fastboot |
| systemd has not started two minutes after the kernel | restarts into fastboot |
| a line of `/etc/fstab` does not mount | starts without that folder: `systemctl --failed` names it |
| the whole system hangs, from the first drivers of the kernel on | the watchdog of the chip restarts it, half a minute later |
| one processor hangs in the kernel, and the others go on | nothing: the watchdog is still fed. Pull the plug |
| the kernel stops with an error | restarts after a second |
| systemd itself gives up, over a damaged file of its own | restarts after ten seconds (tried by hand, in QEMU) |

`rescue` as the last word of the command line goes straight to the shell, and no partition is touched: it is the first
thing to try on a new device ([first-trial.md](first-trial.md)). [tests/rescue.py](../tests/rescue.py) goes through
these cases in QEMU; the watchdog and the USB port, there, are simulated ones.

The kernel log is kept in reserved memory across a restart, not across a power cut: **do not pull the plug** after a
crash. The next system that starts finds it: the rescue shell in `/sys/fs/pstore`; Debian moves it to
`/var/lib/systemd/pstore`, where the restart after that writes over it, so copy it elsewhere; TECHO5 to
`/data/techo5-linux/crash`.

The file system is checked at every start and repaired without asking, also from the copies of its superblock and group
descriptors when those at the beginning are damaged. Nothing is written when there is no ext4 at the beginning any more,
or when the first copy is no good either. If Debian was there, in the shell:

```sh
e2fsck.static -n -b 32768 /dev/mmcblk0p16        # only looks: with a good copy it ends with the number of files
e2fsck.static -fy -b 32768 /dev/mmcblk0p16       # then repair from it,
e2fsck.static -fy /dev/mmcblk0p16                # and what is left
```

With a copy that is no good it stops at once, or never: Ctrl-C, and the same with the second one, 98304.

## Fastboot, and back

| To get | Do |
|---|---|
| fastboot | hold **volume down** alone while giving power; or `systemctl reboot --reboot-argument=bootloader`; or `reboot-to bootloader` in the rescue shell |
| the recovery (TWRP, if you put it there) | hold **volume up** alone while giving power; or `--reboot-argument=recovery` |
| out of fastboot | `fastboot continue` |

When the screen says FASTBOOT and `fastboot devices` shows nothing, the computer may not have noticed that something else
now answers on the same cable (seen once, with a Mac). It has to look at the port again: unplug the cable there and plug
it in, or ask for a new enumeration from a program, as we did (`USBDeviceReEnumerate`).

The recovery starts 32-bit kernels only: ours cannot be tried from there.

`poweroff` has not been tried: the device has no battery and no power key, and the source says it ends in a loop, with the
watchdog off, that only the plug can break. Use `reboot`.

## Partitions

| Name | Size | What it is | May it be written? |
|---|---|---|---|
| `boot0`, `boot1` | | Preloader; serial number, addresses and calibration of the device | **never** |
| `kb`, `dkb`, `lk`, `tee1`, `logo`, `tee2` | | bootloader, secure world, keys | **never** |
| `expdb` | 16 MB | kaeru: the unlock itself | **never** |
| `MISC` | 512 KB | a message for the bootloader | no |
| `boot` | 16 MB | kernel and initramfs | **yes**, from fastboot |
| `recovery`, `swdl` | 16, 32 MB | recovery; after the unlock it is started from `swdl` | no: it is the second way back |
| `system` | 3.2 GB | the device's own system, or the one put in its place; our Wi-Fi firmware comes from there | no |
| `cache` | 256 MB | unused | no |
| `persist`, `metadata` | | calibration and keys | **never** |
| `userdata` | 3.9 GB | Debian, alone or in a folder | yes: see [install.md](install.md) |

`fastboot flash lk` is not refused: kaeru sends it to `expdb`, over itself, and the device may not come back. The same
care for `flash expdb`, `flash preloader`, `flash tee1` and `tee2`, `flashing unlock_critical`, `oem part-remap`, every
`oem idme` that writes, `-w`, and for running the unlock again.
