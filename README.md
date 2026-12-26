# Echo Show Debian

A plain **Debian 13** for the **Amazon Echo Show**: systemd, apt, ssh, and nothing of Android left running. The first
board is the **Echo Show 5, 1st generation** (2019, code name `checkers`). It is the sister of
[thinksmart-view-debian](https://github.com/m0s4ik/thinksmart-view-debian), made for the same use: the small Linux
under a voice assistant, a panel or a clock.

<sub>This project is not affiliated with or endorsed by Amazon. Echo and Echo Show are trademarks of their owner.</sub>

## State

**v0.1-rc2: a candidate, for who does not mind trying.** The system runs on a real Echo Show 5 since 25 December
2026, beside the one that was there ([first trial](docs/first-trial.md)): Wi-Fi, ssh, sound, screen, touch. Every image
is also started in QEMU ([tests/qemu.sh](tests/qemu.sh)), on a kernel of the same source without the drivers of the
hardware.

| | |
|---|---|
| Kernel 4.9.337 for Debian 13, Wi-Fi and Bluetooth modules | builds |
| Debian 13 with systemd 257 on that kernel, and a way out when it does not start | runs in QEMU |
| Start on a real Echo Show 5, console over USB, Wi-Fi, ssh, watchdog | works |
| Wi-Fi from a phone at the first start, screen with the code and the state | works in QEMU; on the device, not with a phone yet |
| [Alfred](docs/wifi-setup.md#the-application-it-offers) installed from the same page | since v0.1-rc2, with home-companion 0.6.0-rc3 or later; works with made-up releases, not on the device yet |
| Speaker, microphones, screen, touch, buttons | work ([what is still to be tried](docs/hardware.md)) |
| Light sensor, Bluetooth, limits for the heat of the case | to do |
| Graphics chip (Mali), and with it a web browser on the screen | no free driver for this kernel; programs draw with the processor |
| [Installation script](docs/install.md) | works with a made-up device and with TWRP's own programs; not on a real one yet |

## What it is made of

| Part | Whose it is |
|---|---|
| Debian 13 (trixie), arm64 | Debian, from its own servers, unmodified |
| Kernel | [amazon-oss](https://github.com/amazon-oss/android_kernel_amazon_mt8163)'s tree for LineageOS, with six fixes from [TECHO5](https://github.com/HuskerMinion/techo5) and [ours](kernel/patches) |
| Wi-Fi and Bluetooth drivers | MediaTek and Amazon, from amazon-oss too |
| Kernel options, first program, image, services, tests | this repository |
| Firmware of the Wi-Fi chip | nobody's to give away: the installation takes it from your own device |

Nothing of others is copied here, but for one patch that brings back a change of Linux itself
([CREDITS.md](CREDITS.md#written-here)). [upstream.lock](upstream.lock) says where each part comes from, at which commit
and under which licence; the build downloads it and checks it.

**About the kernel.** 4.9 is what makes all of this hardware work today, and it is old: its last fix came in January
2023. The firewall is closed by default, and unprivileged user namespaces, the usual way into an old kernel, are left
out; still, keep the device on your own network and expose nothing of it to the Internet. A move to a current kernel
stays inside [kernel/](kernel), and will be needed anyway: systemd 258, the one after Debian 13's, does not start on 4.9.

## Build it

On Linux with Docker, git, Python 3.11 or later and about 10 GB of disk. Everything is compiled in containers, without
privileges, and nothing is ever written to a device. On arm64 it takes a few minutes. On a PC the kernel is
cross-compiled, and the image needs binfmt for arm64 (Debian: `qemu-user-static`): nobody has tried that way yet.

```sh
tools/upstream.py fetch          # the sources, about 1 GB
./kernel/build.sh checkers
./image/build.sh checkers        # settings: image/config.env.example
```

The result is in `build/out/checkers/`. To start it without a device:

```sh
./kernel/build.sh qemu
./tests/qemu.sh checkers
```

## Install it

On an Echo Show 5 (1st generation) that is **already unlocked** with amonet, beside what is on it:

```sh
curl -fsSL https://raw.githubusercontent.com/m0s4ik/echo-show-debian/main/tools/install.sh | sh -s -- --release v0.1-rc2
```

It wants macOS or Linux, with Python 3.9 or later. It downloads the image, copies the partition `boot` to the computer,
puts Debian in a folder of `/data`, asks once more and writes `boot`; `--restore` puts the old one back. What it needs,
and every step by hand: [docs/install.md](docs/install.md).

Then the device asks a phone for the rest: your Wi-Fi network, a login and, if you want it,
**[home-companion](https://github.com/m0s4ik/home-companion)**, that is Alfred, our voice assistant and smart display for
Home Assistant. It is the same page as on the ThinkSmart View ([docs/wifi-setup.md](docs/wifi-setup.md)).

## Read more

How the device starts, and what must never be written on it: [docs/boot.md](docs/boot.md). How it gets a network, a
login and Alfred from a phone: [docs/wifi-setup.md](docs/wifi-setup.md). What is inside, and what works:
[docs/hardware.md](docs/hardware.md). What the screen shows, and how a program takes it:
[docs/screen.md](docs/screen.md). Kernel options and patches: [docs/kernel.md](docs/kernel.md).

## Add programs

`apt install` works as on any Debian, with a few differences:

- **A service or a timer that comes with a package stays off** until you switch it on with
  `systemctl enable --now NAME`: only the units on
  [the list of this image](image/rootfs/etc/systemd/system-preset/00-echoshow.preset) start by themselves. For `certbot`,
  which says that it has set up the renewal, that is `certbot.timer`; for `unattended-upgrades`, `apt-daily.timer` and
  `apt-daily-upgrade.timer`.
- **The firewall lets in ssh and mDNS, and nothing else.** A program that answers other computers needs a line in
  `/etc/nftables.d`: the README there has an example.
- `apt` does not add what a package only recommends: if it lacks something, install it again with
  `--install-recommends`. Translations and manual pages are left out.
- **No Docker, and no NFS or SMB folders**: this kernel is built without what they need. A service with
  `PrivateUsers=yes`, such as `redis-server`, does not start until a drop-in (`systemctl edit NAME`) says
  `PrivateUsers=no`.

## Credits

This system exists because of the work of others.

- **[TECHO5](https://github.com/HuskerMinion/techo5)** by HuskerMinion: the kernel patches for the Echo Show's
  microphones, camera, mute button and headphone jack, and most of what we know about this hardware. Our build
  downloads the patches from their repository, at a fixed commit, and applies them unchanged. TECHO5 is a complete
  system of its own, for many more devices.
- **[amonet](https://github.com/R0rt1z2/amonet)** by xyz, k4y0z, R0rt1z2 and bengris32, and
  **[kaeru](https://github.com/R0rt1z2/kaeru)** by R0rt1z2, AntiEngineer and Shomy: the bootloader unlock.
- **[amazon-oss](https://github.com/amazon-oss)**: the kernel tree and the Wi-Fi and Bluetooth drivers; and Michał
  Szczepaniak, for the correction that lets a current wpa_supplicant join.
- **jxlarrea**: two of those fixes are the same as in the LineageOS Echo Kiosk Satellite project.
- **[Empty2k12](https://github.com/HuskerMinion/techo5/pull/2)**: the first hardware findings on this model, including how
  to make its speaker play.

Who did what, piece by piece, with the licences: [CREDITS.md](CREDITS.md).

## Licence

GPL-3.0-or-later ([LICENSE](LICENSE)) for the scripts, the system files and the documents; GPL-2.0-only
([kernel/LICENSE](kernel/LICENSE)) for the kernel patches and options, and for the patches of the Wi-Fi driver, as for the
driver, also BSD-3-Clause. Scripts, patches and system files say their own.
