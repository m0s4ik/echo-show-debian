# Notes for coding agents

You are probably helping someone build this system or put it on an Echo Show. This file says where things are, how to
check them, and **where to stop and ask**.

## Stop and ask the person

A wrong write can leave the device unable to start, some of them for good. So:

- **Never write to a device without an explicit "yes" for that exact command.** Before asking, say which partition it
  writes, what is lost, and how to go back.
- **Never write any partition but `boot`**, whatever a guide says. `expdb` holds the unlock itself; `boot0`, `boot1`, `lk`,
  `tee1`, `tee2`, `kb`, `dkb` and `logo` are the bootloader's, and every other row marked "never" or "no" in
  [docs/boot.md](docs/boot.md#partitions) is as much out of bounds. A backup made after the unlock is not the original
  either.
- **`boot` is written from fastboot, from a computer**, never from the running system. After `fastboot flash` comes `boot`
  and nothing else: `fastboot flash lk` is accepted, and destroys the unlock.
- **Never repartition.** Amazon's partition table stays as it is.
- **Physical steps are the person's**: buttons, cables, looking at the screen. Say what to do, then wait.
- **Secrets**: `image/config.env` holds a Wi-Fi password, and an image built with it holds that and the ssh keys. Do
  not print it, commit it, or pass the image on.
- **Sound and microphones**: tell the person before playing or recording anything. With `SPEAKER=off` in
  `/etc/default/echoshow-audio` nothing is heard, and what plays can still be measured ([docs/hardware.md](docs/hardware.md),
  "Sound").
- **Never write to `enable` of `/sys/devices/platform/amazon-gating`, and never send a press to the input `gating`**, which
  `echoshow-audio.service` answers by writing there: it cuts the microphones, and only a finger on the button gives them
  back.
- **Firmware** of Amazon and MediaTek never enters the repository, an image that is published, or an issue.

## Map

| Path | What |
|---|---|
| `upstream.lock`, `tools/upstream.py` | what is not ours: where from, which commit, licence; download and check |
| `kernel/build.sh`, `made-from.sh` | kernel, device trees and modules of a board, in a container; the number that tells whether they are still those of this repository |
| `kernel/config/*.config` | options on top of the vendor's: `debian.config` for every board, one file per chip |
| `kernel/patches/` | our patches: for every board, in a folder named after a board, or after a driver |
| `image/build.sh`, `verify.sh` | Debian, initramfs and boot image of a board; the checks that stop a bad one |
| `image/initramfs/` | `init`, the first program: finds Debian, checks the file system, starts systemd, or a rescue shell; `reboot-to`, a restart into fastboot |
| `image/wifi-profile.py` | the NetworkManager profile of the network in `config.env` |
| `image/patches/setup/` | our patches for the setup from a phone, which is thinksmart-view-debian's, as is the application it offers ([docs/wifi-setup.md](docs/wifi-setup.md)) |
| `image/rootfs/` | files added to Debian on every board |
| `devices/BOARD/` | what one board needs: `board.env`, `rootfs/`, `verify.sh`; `check-boot.py`, the bootloader's rules for `boot.img` |
| `tests/qemu.sh`, `in-guest*` | starts the image in QEMU and checks it from inside; `in-guest.sh` works on a device too |
| `tests/rescue.py` | what the initramfs does when Debian cannot start, case by case, in QEMU |
| `tools/install.py`, `tests/test_install.py` | Debian on an unlocked device, from a computer; its tests, with a made-up device (`tests/fake-echo.py`) |
| `tests/test_screen.py` | the letters of the setup on the screen, from one picture to the next; needs nothing but Python |
| `.github/workflows/` | `ci.yml`, on every push; `release.yml`, a release up to its draft; `upstream.yml`, once a month |
| `tools/release.sh`, `image/release.env`, `.github/scripts/release-notes.sh` | the files of a release and their checks, the settings of its image, the notes its draft starts with |
| `docs/` | how to install, how the device starts (`boot.md`), its hardware, what the screen shows, the kernel, a first trial, what may be published |

## Commands and checks

- `tools/upstream.py fetch`, then `kernel/build.sh BOARD`, then `image/build.sh BOARD`. Output in `build/out/BOARD/`.
- After any change to the kernel options, the initramfs, `image/` or `devices/`: `kernel/build.sh qemu`, then
  `tests/rescue.py`, and `tests/qemu.sh` both plain and with `ROOT_DIR=debian`. All three can run together, in three
  minutes. What QEMU cannot show (the Wi-Fi chip, sound, the real screen and buttons, the USB port, the watchdog) is
  checked on the device, and said to be unchecked until then.
- After any change to `tools/install.py`: `tests/test_install.py`. It writes on the device only what its first lines say, and
  each command line it sends has to be one that TWRP's own programs understand, tried there and not only with the made-up
  device.
- `devices/checkers/check-boot.py FILE` before any image goes to a device, whoever built it. A copy of the device's own
  `boot` is checked with its sha256 instead.

## A release

GitHub builds it, from the sources of one commit, and tries it; **a person publishes it**. Nothing is built by hand.

1. The commit is on `main`, and its CI is green.
2. Push its tag, `v0.2` or `v0.2-rc1`: `git tag -a v0.2 -m v0.2 && git push origin v0.2`. Or, for a tag that is made only
   when the draft is published: `gh workflow run release.yml -f version=v0.2 -f commit=COMMIT` (without `commit`, the last
   one of `main`). By hand it takes only a commit with the workflows that `main` has now: GitHub lets no workflow name another
   one in a release, and the tag is the way for that. Pushing a tag is for the owner to ask for.
3. `release.yml` calls `ci.yml`, which does what it does on every push (scripts, private data, `test_install.py`,
   `test_screen.py`, kernels, image, `rescue.py`, `qemu.sh` in both ways), then builds the image of the release, with
   `image/release.env`, and tries that one too. `tools/release.sh` puts its files together with the source of the kernel,
   and checks them: checksums, `check-boot.py`, the installer's own look at them. Half an hour, forty minutes at most so far.
4. The result is a **draft**, a prerelease when the version has `-rc`, with the seven files and notes to start from. If a
   draft or a release of that version is there already, the last job stops and touches nothing: delete the draft, then
   "Re-run failed jobs".
5. The owner tries the image on a device if there is a reason to, completes the notes (what is new for who uses it, what was
   tried on a device and what not) and publishes. To look at the files first: `gh release download v0.2 -D DIR`, then
   `tools/release.sh check v0.2 DIR`.

Never publish a release, and never move or delete a tag or a release that is published, without being asked for exactly that.
The version is inside the kernel's `build.txt` and the system, so a draft cannot be renamed: it is built again.

## Known traps

- `kernel/build.sh` stops when an option asked for in `kernel/config` is not in the final configuration. A missing one
  has a dependency that is off: find it with `make menuconfig`'s help or in the `Kconfig` file; do not remove the check.
- `CONFIG_ANDROID_DEFAULT_SETTING` selects some 190 options and must stay off, or half of `debian.config` is ignored.
- Kernel and Wi-Fi module are built together: `MODVERSIONS` refuses a module of another build.
- systemd 257 on 4.9 has no cpu controller, no address filters per unit and no `cgroup.kill`. The firewall is nftables.
- The bootloader adds some 815 characters to ours in a buffer of 1024, and does not check: at most 150 in `CMDLINE`, or it
  overwrites its own memory. Settings go in the initramfs (`/etc/boot.conf`). Never `CONFIG_CMDLINE_FORCE`.
- Every `MTK_AEE` option stays off: that code writes crash dumps in `expdb`, where the unlock lives.
- Nothing may read all the controls of the sound card in a row (`amixer contents`, `alsactl`): the kernel can stop. A package
  that brings a service doing it is masked, as those of `alsa-utils` are in `devices/checkers/rootfs`.
- `CONFIG_MTK_KERNEL_POWER_OFF_CHARGING` and the `i2s_to_spi` file in the kernel look useless and are not (`mt8163.config`).
- The mute button is the power key: without `devices/checkers/rootfs/etc/systemd/logind.conf.d` it switches the device
  off.

## Before committing

- `.github/scripts/check-private.sh`: no addresses, names or keys of somebody's home. Put your own strings in the
  git-ignored `.private-patterns`.
- `shellcheck -S warning` on the scripts you touched.
- English in code, comments and documents. New files start with the SPDX header of their neighbours: GPL-2.0-only for
  what enters the kernel, GPL-3.0-or-later for the rest.
- Someone else's work is downloaded at a fixed version and named in `upstream.lock` and `CREDITS.md`, not copied in.
