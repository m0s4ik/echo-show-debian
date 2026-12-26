# Install it

Debian on an Echo Show 5 (1st generation, `checkers`) that is already unlocked, with one script on a computer. Debian
goes in a folder of `/data`, next to what is there, and the only partition written is `boot`, after a copy of it.

> **State**: the script has been tried with a made-up device, cut off at every command it sends, going in and going back
> ([tests/test_install.py](../tests/test_install.py)), and with TWRP's own programs in a container. **On a real Echo Show
> 5, once**, on 26 December 2026, with `--release v0.1-rc2`: the copies of `boot` and of `/data`, Debian beside an earlier
> one, which became `.old`, `boot` written, and the first start. **Not on a real one yet**: `--restore`, and what has
> changed in the script since, for v0.1: the first screen, the question before the download and the bars.

## Before

- **The unlock**, by hand, with [its author's guide][amonet]. It leaves TWRP (hold **volume up** alone while giving
  power) and kaeru's fastboot (**volume down** alone).
- **A computer** with Linux or macOS, Python 3.9 or later, `adb` and `fastboot`: `apt install adb fastboot`, or
  `brew install --cask android-platform-tools`. And a micro-USB cable that carries data.
- **The image** comes from the release. It holds no network and no login: at the first start it asks for them
  [from a phone](wifi-setup.md). To install one of your own, [build it](../README.md#build-it) with
  `ROOT_DIR=echo-show-debian` in `image/config.env`, and run `tools/install.py --files build/out/checkers`.

[amonet]: https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-show-5-1st-gen-2019-checkers.4762900/

## Run it

```sh
curl -fsSL https://raw.githubusercontent.com/m0s4ik/echo-show-debian/main/tools/install.sh | sh
```

It takes the latest release. Options go after `sh -s --`. `--release v0.1` stays with that one; it names a candidate
too, which is never the latest. `--dry-run` downloads the files, looks at them and at the device, and writes nothing to
it. In a copy of the repository the same script is `tools/install.py`, as below.

First it says what it does, what you need, how much it will download and where it goes, and waits for Enter: until then
it downloads nothing of the release and makes no folder, and `q` leaves everything as it was. It waits for Enter again
before it needs the device. With `--yes`, or with nobody at a keyboard, it does not wait. If `adb` and `fastboot` are
missing on a Mac with Homebrew, it offers to install them, with a question of its own.

It says which buttons to hold and when, and before the first `yes` it lists what it will do. Stopped at any point, by
you or by a cable, it is run again and goes on.

1. **The files**, downloaded into `echo-show-backup/`: their checksums, and whether the bootloader would start `boot.img`.
2. **The device**, in TWRP: the right model, `/data` readable, ext4, not encrypted, with room.
3. **The copies**, in `echo-show-backup/` on the computer: all of `boot`, compared with the device. `/data` too, if you
   want it: advised when something is in there. The copies are of one device, and a later run adds to them, but never
   writes over one. Keep that folder: it is the way back.
4. **Debian**, into `/data/echo-show-debian.new`. Each file is read back and compared; only then it gets its name. A
   Debian that is there already becomes `echo-show-debian.old`; when there is an `.old` too, the script stops: it never
   deletes one. The boot image of each Debian is among the copies too, and next to it a file that says which one it is.
5. **`boot`**, from fastboot, after the last question.

Then the device starts, and its screen says how to go on: [what you do with the phone](wifi-setup.md#what-you-do). After
the Wi-Fi network and the login its page offers [Alfred](wifi-setup.md#the-application-it-offers), already ticked.

The kernel in `boot` and the Debian in its folder have to be of the same build, or there is no Wi-Fi. When a new Debian
takes the place of an earlier one they are not, from step 4 to the end of step 5, and the script says so. If it stops
there, run it again, or [go back](#the-way-back), before anything else: the Debian that you were using is in `.old`.

If `/data` is encrypted, as Fire OS leaves it, or is not ext4, the script stops. It has to be formatted, by you, and
that deletes all of it: in TWRP **Wipe**, **Format Data**, `yes`, then **Reboot**, **Recovery**. If there was a
system in it, and now TWRP cannot open it or can only read it, it may be damaged: try this first, **Wipe**, **Advanced
Wipe**, **Data** alone, **Repair or Change File System**, **Repair File System**.

**The copy of `/data`** is an ordinary archive to take files out of; nothing puts it back by itself. It has every file
with its owner, permissions and date, and not: sockets, extended attributes (capabilities, SELinux labels), the dates of
folders and links; two names of one file are two files. It holds the passwords of the system that is there: keep it to
yourself, and `boot-before.img` too, which is not ours to publish.

## The way back

```sh
tools/install.py --restore
```

It lists the copies of `boot`, with what each of them starts, and writes the one that you choose. The first, which Enter
chooses, is what the device had when the script first saw it. For an earlier Debian of this project it wants TWRP first:
it finds the folder that goes with that copy, and exchanges `echo-show-debian` and `echo-show-debian.old` if it has to.
There is one question, before all of that. Stopped at any point, it is run again and goes on, with that copy or another.
If the Debian of a copy is not there any more, or has other kernel modules, it says so and writes nothing. It does not
know a kernel that you wrote yourself: the installation says so when it copies one, and the way back is
[by hand](#by-hand).

What Debian has written in `/data` meanwhile, and the repairs of its file system, are not undone, and its files stay.
Once the script has said Done, the Debian in `echo-show-debian.old` is not the one in use. To delete it, for good, in
TWRP, after a look at which one it is:

```sh
adb shell cat /data/echo-show-debian.old/etc/echoshow-version
adb shell rm -rf /data/echo-show-debian.old
```

When you went back to another system, `echo-show-debian` is not in use either.

## By hand

The same, for a `/data` where `echo-show-debian` is not there yet. In TWRP:

```sh
P=/dev/block/platform/bootdevice/by-name/boot
adb exec-out cat $P > boot-before.img
adb shell sha256sum $P; sha256sum boot-before.img       # the same (on a Mac: shasum -a 256)
head -c 8 boot-before.img                               # ANDROID!
adb shell 'mkdir /data/echo-show-debian.new && tar -xzp -C /data/echo-show-debian.new' \
  < build/out/checkers/rootfs.tar.gz
adb shell '[ ! -e /data/echo-show-debian ] && mv /data/echo-show-debian.new /data/echo-show-debian && sync'
adb reboot bootloader
```

In fastboot. After `flash` comes only `boot`: another name can leave the device dead for good
([boot.md](boot.md#partitions)).

```sh
fastboot getvar product                                 # CHECKERS
fastboot oem kaeru-version                              # a version: kaeru v...
fastboot flash boot build/out/checkers/boot.img         # back: boot-before.img
fastboot continue
```

If kaeru does not answer, or the copy does not begin with `ANDROID!`, **stop**: the way back would not work.

**Back to the Debian in `.old`**, when `--restore` does not know which `boot` goes with it. It is the `boot.img` of the
same build, or the copy that was made while that Debian was in use. In TWRP, then in fastboot:

```sh
D=/data/echo-show-debian
adb shell cat $D.old/etc/echoshow-version               # which one it is
adb shell "[ ! -e $D.swap ] && mv $D $D.swap && mv $D.old $D && mv $D.swap $D.old && sync && ls -d $D*"
adb reboot bootloader
fastboot flash boot echo-show-backup/boot-before.img    # or the one that goes with it
fastboot continue
```

TWRP's `tar` cuts links that are longer than 100 characters, and leaves capabilities out, without a word. The image has
neither; the script looks, puts such links right, and says which files miss a capability.

## If it does not start

- **It goes to fastboot by itself after two minutes**: systemd was not reached.
- **Neither the network nor fastboot**: open the serial port over USB (`screen /dev/ttyACM0 115200`; on a Mac
  `/dev/cu.usbmodem*`) and press Enter: a shell, with the reason written above it. Mostly `ROOT_DIR` is not the name of
  the folder. After fifteen minutes it goes to fastboot by itself.
- **It starts, but no network**: the USB cable; then `journalctl -b -u echoshow-firmware -u NetworkManager` and
  `dmesg | grep -i wlan`. After ten minutes the [setup from a phone](wifi-setup.md) opens too.
- **It restarts again and again**, every few seconds or every half a minute: the kernel stops or hangs, or systemd gives
  up. Hold volume down while it does, without pulling the plug.
- **Not even fastboot**: volume up alone while giving power starts TWRP, and TWRP can write `boot` too.

The kernel log of the attempt is with the next system that starts, if the power was never cut
([boot.md](boot.md#when-something-goes-wrong)).
