# Credits

Who made what this system is built from, under which licence, and how we use it. The exact versions are in
[upstream.lock](upstream.lock). If something is missing or wrong here, please open an issue: we will fix it.

## Downloaded at build time, at a fixed version

| Part | By | Licence | How it is used |
|---|---|---|---|
| Kernel 4.9.337 for the MT8163 boards | the Linux developers, MediaTek, Amazon; ported to 4.9 for LineageOS and kept by [amazon-oss](https://github.com/amazon-oss/android_kernel_amazon_mt8163) (R0rt1z2 and others) | GPL-2.0-only | compiled with the patches below and our options |
| Wi-Fi driver of the MT7668 | MediaTek, Amazon; kept by [amazon-oss](https://github.com/amazon-oss/android_kernel_amazon_mt76x8-wifi); its last commit, not in their branch yet, is Michał Szczepaniak's [pull request 2](https://github.com/amazon-oss/android_kernel_amazon_mt76x8-wifi/pull/2) | GPL-2.0-only or BSD-3-Clause, per file | compiled as a module, with the patches below |
| Bluetooth driver of the MT7668 | MediaTek, Amazon; kept by [amazon-oss](https://github.com/amazon-oss/android_kernel_amazon_mt76x8-bt) | GPL-2.0-only | compiled as a module |
| Six kernel patches (next table) | [TECHO5](https://github.com/HuskerMinion/techo5), by HuskerMinion and contributors | GPL-2.0-only, as the kernel | applied unchanged |
| The rules of each country for Wi-Fi | [wireless-regdb](https://git.kernel.org/pub/scm/linux/kernel/git/wens/wireless-regdb.git) | ISC | one file, compiled into the kernel |
| The setup from a phone, with the application it offers | [thinksmart-view-debian](https://github.com/m0s4ik/thinksmart-view-debian), by Andrea Mattera; the idea, an open network with a code on the screen, comes from [casdr/thinksmart-view-kiosk](https://github.com/casdr/thinksmart-view-kiosk) | GPL-3.0-or-later | goes in the image with the patches of `image/patches/setup` |
| Debian 13 | [Debian](https://www.debian.org) | each package its own | installed unmodified, from Debian's servers |

| Patch | What it fixes |
|---|---|
| `mt8163-0001-spi-late-interrupt-after-timeout` | a late interrupt of the SPI controller stopped the kernel. The same fix is in jxlarrea's LineageOS Echo Kiosk Satellite; part of it is Linux `f83a96e5f033` by Benjamin Gaignard |
| `mt8163-0002-mic-capture-survives-a-failed-transfer` | recording went on failing after one lost transfer. The same fix is in jxlarrea's project |
| `checkers-0001-mic-enable-on-capture` | the microphones are switched on when something records |
| `checkers-0002-camera-follows-the-latch` | the camera is off when the microphones are muted by the button |
| `checkers-0003-mute-button-follows-a-short-press` | the kernel notices when a short press has switched the microphones on again |
| `checkers-0004-jack-plugged-in-at-boot` | starting with something in the headphone jack |

## Learned from

Not code we carry, but work without which this would not exist.

- **[TECHO5](https://github.com/HuskerMinion/techo5)** (MIT): most of what is known about these devices under plain Linux
  comes from its documents and its code, among them the boot image layout this bootloader accepts, the audio routing,
  the order in which Wi-Fi and Bluetooth must start, the mute latch and the panic of the speaker's driver. Two of our
  corrections to the Wi-Fi driver start from what it found: the call that stops the kernel (the first half of `0001`) and
  the commands open to every program (`0003`). TECHO5 is a
  complete system of its own, with its own application, for many more devices: if you want a finished product today,
  start there.
- **[amonet](https://github.com/R0rt1z2/amonet)** by xyz (Ilya Zhuravlev), k4y0z and R0rt1z2, for this device with
  bengris32, and **[kaeru](https://github.com/R0rt1z2/kaeru)** (AGPL-3.0) by R0rt1z2, AntiEngineer and Shomy of KAERU Labs:
  the unlock of the bootloader. The files to do it with are in
  [the authors' thread on XDA](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-show-5-1st-gen-2019-checkers.4762900/),
  not here.
- **Empty2k12**, in [a proposal to TECHO5](https://github.com/HuskerMinion/techo5/pull/2): the first hardware findings on
  the Echo Show 5 of 2019, including the recipe that makes its speaker play.
- **[jxlarrea](https://github.com/jxlarrea/lineageos-echo-kiosk-satellite)**, LineageOS Echo Kiosk Satellite: the
  microphone fixes named above, and that a suspend silences the microphones.
- **[Nura](https://nura.eco)**, formerly postmarketOS, and its port to this device by User0, now archived: that a mapped
  playback buffer stops the kernel, which our patch `0003` corrects as theirs does (by Connor Eliffe, for the Echo Dot),
  and that a missing firmware file costs minutes.
- **[TarsOS](https://github.com/Andre0Luis/TarsOS)**, a small Linux for this device: that writes of odd sizes stop the
  kernel too, that reading every control of the sound card does, and where the kernel command line ends.
- **[thinksmart-view-debian](https://github.com/m0s4ik/thinksmart-view-debian)**: our own system for another device,
  and the model of this one.

## Written here

The build and test scripts, the first program of the system (`image/initramfs/init`), the services and settings in
`image/rootfs` and `devices/`, the kernel options in `kernel/config` and the patches in `kernel/patches`.
`0001-checkers-the-two-microphones-apart` does by a patch what TECHO5's `patch-dtb.py` does on the compiled device
tree; the reason and the finding are theirs, and amazon-oss has since made the same change.
`0006-waitid-with-a-pidfd` brings back to this kernel a change of Linux itself, 3695eae5fee0 by Christian Brauner.

## Not here, and never will be

Images, programs, logo and texts of TECHO5; the files of amonet; firmware, images or anything else of Amazon and
MediaTek that they did not publish as source.
