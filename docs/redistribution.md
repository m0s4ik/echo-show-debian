# What may be passed on

What an image built here contains, under which terms, and what has to go with it. **This is not legal advice**: it is a
careful reading of the licences that come with each part.

An image built with someone's `image/config.env` holds their Wi-Fi password and ssh keys: it is never passed on.

| Part of the image | Licence | What goes with it |
|---|---|---|
| Kernel, device trees, modules | GPL-2.0-only (Wi-Fi driver: GPL-2.0-only or BSD-3-Clause, per file) | the complete source next to the image: the trees at the commits of `upstream.lock`, every patch, the final `config` and the build script. A link to somebody else's repository is not enough (GPL-2.0, section 3) |
| The rules of each country for Wi-Fi, compiled into the kernel | ISC | the notice of wireless-regdb, `LICENSE`: `tools/upstream.py` downloads it with them |
| Debian packages | each its own (`/usr/share/doc/*/copyright`, kept in the image) | `packages.txt`, with the exact versions; their sources are on `snapshot.debian.org`, and are offered with the image |
| BusyBox and e2fsck in the initramfs, with the C library inside them and inside `reboot-to` | GPL-2.0-only; GPL-2.0-only and LGPL; LGPL-2.1-or-later | as the other Debian packages: they are Debian's `busybox-static`, `e2fsck-static` and `libc6-dev`, at the end of `packages.txt`, with the version of the C library inside the first two |
| Our files | GPL-3.0-or-later | this repository, at the commit written in `/etc/os-release` (`IMAGE_VERSION`) |

## A program inside the kernel

`i2s_to_spi_4ch_v193.bin` is the program of a small FPGA between the microphones and the processor. Amazon published it
in the `firmware/` folder of its kernel source, and the configuration of the board puts it inside the kernel, here as in
every other kernel for this device. It carries no licence statement of its own.

## Never in an image

Firmware of the Wi-Fi and Bluetooth chip, and anything else of Amazon or MediaTek that they did not publish as source.
The device has its own copy, and the installation takes it from there: it never leaves the device. `image/verify.sh`
stops a build with anything in `/usr/lib/firmware`, or with a file of these names anywhere.

The files of the bootloader unlock are not ours to give either: [CREDITS.md](../CREDITS.md) links to their authors.
