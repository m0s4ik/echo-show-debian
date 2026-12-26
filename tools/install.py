#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""Debian on an Echo Show 5 (1st generation, "checkers") that is already unlocked with amonet, from a computer.

  tools/install.py                  downloads the image of the latest release, and installs it
  tools/install.py --release TAG    the same from that release (a candidate, for instance)
  tools/install.py --files DIR      no download: what ./image/build.sh made, in build/out/checkers
  tools/install.py --dry-run        looks at the files and at the device, says what it would do, writes nothing
  tools/install.py --restore        puts back the system there was before, or an earlier Debian

It says first what it does, what is needed and how much it downloads, and waits for Enter: until then nothing of the
release is downloaded, and no folder is made. It waits again before the device is needed. Not with --yes, and not when
nobody is at a keyboard.

Debian goes in a folder of /data, next to what is there, and `boot` is the only partition written. Five steps, each
saying what comes next: the files, the device in its recovery (TWRP), the copies to go back with, Debian into /data, and
`boot` from fastboot. Nothing is written to the device before a typed "yes"; a second one comes right before `boot`.
Stopped at any point, it is run again and goes on.

A kernel and a Debian go together when they are of the same build: otherwise there is no Wi-Fi. So each Debian that this
script puts there, or finds there, has its boot image among the copies, with a file that says which Debian that is.

All that this script ever writes on the device:
  /data/FOLDER.new                  made, filled, and taken away again only if this script made it
  /data/FOLDER.new, FOLDER, FOLDER.old      renamed (.swap is on the way); a system that is there is never deleted
  /data/FOLDER/.echo-show-install   its own mark, which comes with FOLDER.new: the `boot` that this Debian goes with
  fastboot flash boot FILE

The unlock is not part of it, and has to be there already: the address is below, in UNLOCK. Needs Python 3.9, `adb` and
`fastboot`. More, and every step by hand: docs/install.md.
"""
import argparse
import collections
import contextlib
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zlib

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK_BOOT = os.path.join(REPO, "devices", "checkers", "check-boot.py")
UNLOCK = "https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-show-5-1st-gen-2019-checkers.4762900/"
PROJECT = "m0s4ik/echo-show-debian"
RELEASE_FILES = {"boot.img": "the kernel", "rootfs.tar.gz": "the system"}
BY_NAME = "/dev/block/platform/bootdevice/by-name/"     # the partitions, as TWRP's own list calls them
BOOT_SIZE = 16 << 20
ROOM = 200 << 20                # what Debian needs in /data besides its files, to start for the first time
ROOM_COPIES = 64 << 20          # what the copies of `boot` need on this computer, with some to spare
ROOM_ALFRED = 950 << 20         # what the setup wants free before it installs Alfred (docs/wifi-setup.md)
LINK_MAX = 100                  # TWRP's tar cuts the target of a longer link, without a word
ENDED = "=ended="               # what the device says last, after a command line that went well
MARK = ".echo-show-install"     # in a folder of /data that this script made: size and digest of its own boot image
VERSION = "etc/echoshow-version"
DEVICE = "device"               # next to the copies: whose they are, as a digest of a serial number
STEPS = 5
sleep = time.sleep


class Stop(Exception):
    """Something is not as expected: said in one line, nothing more is done."""


# --- what the person sees ---------------------------------------------------------------------------------------------

TTY = sys.stdout.isatty()
COLOR = TTY and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
UTF = "utf" in (getattr(sys.stdout, "encoding", "") or "").lower()
BOLD, DIM, ACCENT, GREEN, AMBER, RED = "1", "2", "38;5;161", "38;5;77", "38;5;215", "38;5;203"
MARKS = {"ok": ("\u2713" if UTF else "ok", GREEN), "do": ("\u203a" if UTF else ">", ACCENT),
         "warn": ("!", AMBER), "stop": ("\u2717" if UTF else "x", RED)}
# The device seen from the front: the screen, with the camera in its corner.
FRONT = ("\u256d" + "\u2500" * 34 + "\u256e", "\u2502" + " " * 31 + "\u25cf  \u2502", "\u2502{title}\u2502",
         "\u2502{sub}\u2502", "\u2502" + " " * 34 + "\u2502", "\u2570" + "\u2500" * 34 + "\u256f")
FRONT_ASCII = ("+" + "-" * 34 + "+", "|" + " " * 31 + "o  |", "|{title}|", "|{sub}|", "|" + " " * 34 + "|",
               "+" + "-" * 34 + "+")
_live = False


def paint(text, *codes):
    """Colour for a terminal that shows it; plain text otherwise (a pipe, NO_COLOR)."""
    return f"\033[{';'.join(codes)}m{text}\033[0m" if COLOR and codes else text


def say(msg=""):
    global _live
    if _live:
        sys.stdout.write("\r\033[K")
        _live = False
    print(msg, flush=True)


def note(kind, msg):
    """One line with its mark: ok (done or right), do (yours to do), warn, stop."""
    mark, colour = MARKS[kind]
    say(f"  {paint(mark, colour, BOLD)} {msg}")


def explain(text):
    say(paint("  " + text, DIM))


def status(msg, pct=None):
    """One line that is rewritten in place, with a bar when there is a percentage. Nothing when it is not a terminal."""
    global _live
    if TTY:
        # never as wide as the window: a line that wraps is not rewritten, it piles up
        room = max(20, min(78, shutil.get_terminal_size().columns - 2))
        wide = max(6, min(24, room - 40))
        text, full = max(6, room - wide - 9), min(100, pct or 0) * wide // 100
        bar = "\u2588" * full + "\u2591" * (wide - full) if UTF else "[" + "#" * full + "." * (wide - full) + "]"
        line = (paint(msg[:room - 2], DIM) if pct is None else
                f"{msg[:text]:<{text}} {paint(bar, ACCENT)} {min(100, pct):3d}%")
        sys.stdout.write("\r\033[K  " + line)
        sys.stdout.flush()
        _live = True


def left(start, pct):
    """What a bar still takes, for its label: once it has gone on long enough to tell, and only when it is minutes."""
    gone = time.monotonic() - start
    minutes = gone * (100 - pct) / max(pct, 0.1) / 60
    return f", {minutes + 0.5:.0f} min left" if gone > 20 and pct >= 1 and minutes >= 1 else ""


def banner(sub):
    say()
    for row in FRONT if UTF else FRONT_ASCII:
        for word, text, code in (("{title}", "Echo Show 5", BOLD), ("{sub}", sub, ACCENT)):
            if word in row:
                left, right = row.split(word)
                say("   " + paint(left, DIM) + paint(text.center(34), code) + paint(right, DIM))
                break
        else:
            say("   " + paint(row, DIM))
    say()


def step(n, title):
    say()
    say(f"{paint(chr(0x25a0) if UTF else '#', ACCENT)} {paint(f'Step {n} of {STEPS}', DIM)}  {paint(title, BOLD)}")


def answer(ask, question):
    return ask(f"  {paint(MARKS['do'][0], ACCENT, BOLD)} {question}: ").strip().lower()


def pause(args, ask, what, no="nothing was written"):
    """A stop between steps: the person reads what comes next and says when. Not with --yes, and not when nobody is at a
    keyboard."""
    if args.guided and answer(ask, f"Press {paint('Enter', BOLD)} to {what} (q stops)") in ("q", "quit", "n", "no"):
        raise Stop(no)


def confirm(args, ask, question, no):
    """Only a typed yes goes on, only no or q stops; anything else (an Enter by mistake) asks again."""
    while not args.yes:
        word = answer(ask, f"{question} Type {paint('yes', BOLD)} to go on, {paint('no', BOLD)} to stop")
        if word == "yes":
            return
        if word in ("no", "n", "q", "quit"):
            raise Stop(no)
        say(paint("    That is neither yes nor no.", AMBER))


def command(*args):
    """The line that runs this script with these arguments, from any folder. install.sh, whose copy of this script is
    gone when it ends, says its own in ECHO_SHOW_COMMAND."""
    if os.environ.get("ECHO_SHOW_COMMAND"):
        return f"{os.environ['ECHO_SHOW_COMMAND']} {shlex.join(args)}"
    return shlex.join(["python3", os.path.abspath(sys.argv[0]), *args])


def megabytes(size):
    return f"{-(-size >> 20)} MB"


def day(path):
    return time.strftime("%d %B %Y, %H:%M", time.localtime(os.path.getmtime(path))).lstrip("0")


# --- programs of this computer ----------------------------------------------------------------------------------------

def run(cmd, timeout=60, label=None, source=None, whole=False, progress=None):
    """A program, to its end: (exit status, what it said). One that does not end is stopped: a device that went away can
    keep adb and fastboot waiting for good. `source` is a file it reads, and how much of it is read is the progress
    shown; without one, `progress` makes a percentage of all that it has said so far. `whole`: a Ctrl-C waits until it
    has ended."""
    start = time.monotonic()
    size = os.fstat(source.fileno()).st_size if source else 0
    before = signal.signal(signal.SIGINT, signal.SIG_IGN) if whole else None
    try:
        with subprocess.Popen(cmd, stdin=source or subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              start_new_session=whole) as p:
            while True:
                try:
                    out = p.communicate(timeout=0.5)[0]
                    return p.returncode, out.decode("utf-8", "surrogateescape")
                except subprocess.TimeoutExpired as so_far:
                    waited = int(time.monotonic() - start)
                    if label and size:
                        pct = os.lseek(source.fileno(), 0, os.SEEK_CUR) * 100 // size
                        status(label + left(start, pct), pct)
                    elif label and progress:
                        pct = min(99, progress(so_far.output or b""))       # the end is when it ends
                        status(label + left(start, pct), pct)
                    elif label:
                        status(f"{label} ... {waited} s")
                    if waited > timeout:
                        p.kill()
                        return -1, f"no answer in {timeout} s"
                except BaseException:
                    p.kill()
                    raise
    finally:
        if whole:
            signal.signal(signal.SIGINT, before)


def on_ext4(size):
    """What a file of this size takes on the disk, more or less."""
    return -(-size // 4096) * 4096


def by_lines(pattern, weigh, total):
    """A `progress` for run(): what each whole line that came is worth, by `weigh`, out of a total in bytes."""
    at = done = 0

    def progress(said):
        nonlocal at, done
        end = said.rfind(b"\n") + 1
        done += sum(weigh(m) for m in re.finditer(pattern, said[at:end], re.M))
        at = max(at, end)
        return done * 100 // max(1, total)
    return progress


def last_line(said, serial):
    """What a program said at the end, without the serial number: adb and fastboot put it in some of their errors."""
    return ([x.strip() for x in said.splitlines() if x.strip()] or ["it said nothing"])[-1].replace(serial, "...")[:200]


def need_tools(ask):
    """adb and fastboot, or Stop. True when they were there already: what is installed here is said here."""
    missing = [t for t in ("adb", "fastboot") if not shutil.which(t)]
    if missing and sys.platform == "darwin" and shutil.which("brew"):
        note("do", f"{' and '.join(missing)}, the programs that talk to the device, are not on this computer yet")
        explain("Homebrew installs them, from Google's Android platform tools.")
        if answer(ask, "Install them now? Enter = yes, n = no") not in ("n", "no", "q", "quit"):
            code, said = run(["brew", "install", "--cask", "android-platform-tools"], 900,
                             "Installing adb and fastboot")
            missing = [t for t in missing if not shutil.which(t)]
            if code or missing:
                raise Stop(f"Homebrew did not install them ({last_line(said, 'no serial')})")
            note("ok", "adb and fastboot installed")
            return False
    if missing:
        how = ("brew install --cask android-platform-tools     (Homebrew: https://brew.sh)"
               if sys.platform == "darwin" else "sudo apt install adb fastboot     (Debian, Ubuntu)")
        raise Stop(f"{' and '.join(missing)} not found on this computer. To install: {how}\n"
                   "    or, for any system, https://developer.android.com/tools/releases/platform-tools")
    return True


def sha256(path, label=None):
    """The checksum of a file; with a label its bar is shown."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        source = Counted(f, label, os.path.getsize(path)) if label else f
        for chunk in iter(lambda: source.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --- the files --------------------------------------------------------------------------------------------------------

Release = collections.namedtuple("Release", "name urls sizes")
Files = collections.namedtuple("Files", "boot image rootfs folder tree version size long_links lost wifi")
# What is compared of a file: a time and a sum when it has contents, the target of a link, the numbers of a device.
Entry = collections.namedtuple("Entry", "mode uid gid device size mtime what")
KINDS = {tarfile.REGTYPE: stat.S_IFREG, tarfile.AREGTYPE: stat.S_IFREG, tarfile.DIRTYPE: stat.S_IFDIR,
         tarfile.SYMTYPE: stat.S_IFLNK, tarfile.CHRTYPE: stat.S_IFCHR, tarfile.BLKTYPE: stat.S_IFBLK,
         tarfile.FIFOTYPE: stat.S_IFIFO}


def entry(mode, uid, gid, major, minor, size, mtime, what):
    if not stat.S_ISREG(mode):
        size = mtime = 0
    if not stat.S_ISCHR(mode) and not stat.S_ISBLK(mode):
        major = minor = 0
    return Entry(mode, uid, gid, (major, minor), size, mtime, what)


def listing(archive, label, more=None):
    """{name: Entry} of everything in an archive, read to its end. In `more`: which image it is, and the files that have
    something else, which TWRP's tar does not know of."""
    tree = {}
    with open(archive, "rb") as raw, tarfile.open(fileobj=raw, mode="r:gz") as t:
        bar = Bar(label, os.path.getsize(archive))
        for m in t:
            bar.at(raw.tell())
            name = os.path.normpath(m.name)
            if name.startswith(("/", "../")) or name == "..":
                raise Stop(f"{archive} would write outside its folder ({name}): not used")
            if m.islnk():                                   # a second name of a file: it has the same contents
                tree[name] = tree[os.path.normpath(m.linkname)]
                continue
            what = m.linkname
            if m.isreg():
                h, f = hashlib.sha256(), t.extractfile(m)
                for chunk in iter(lambda f=f: f.read(1 << 20), b""):
                    h.update(chunk)
                    bar.at(raw.tell())
                    if more is not None and name == VERSION:
                        more["version"] = chunk.decode().splitlines()[0].strip()
                what = h.hexdigest()
            if more is not None and any(k.startswith("SCHILY.xattr.") for k in m.pax_headers):
                more.setdefault("lost", []).append(name)
            tree[name] = entry(KINDS[m.type] | m.mode & 0o7777, m.uid, m.gid, m.devmajor, m.devminor, m.size,
                               int(m.mtime), what)
    return tree


def looks_for(boot):
    """Asks devices/checkers/check-boot.py about a boot image: (would it start, the folder of userdata it finds Debian
    in, what it says). The folder is "" for the whole partition, None when the image is not one of ours."""
    code, said = run([sys.executable, "-I", CHECK_BOOT, boot])
    m = re.search(r"it looks for Debian in: partition userdata, (?:folder (\S+)|the whole of it)", said)
    return code == 0, (m[1] or "") if m else None, said


def download(url, path, what):
    """To path, through path.part; an interrupted download starts again."""
    ask = urllib.request.Request(url, headers={"User-Agent": "echo-show-install"})
    with urllib.request.urlopen(ask, timeout=60) as r, open(path + ".part", "wb") as f:
        size = int(r.headers.get("Content-Length") or 0)
        source = Counted(r, f"Downloading {what}, {megabytes(size)}", size)
        for chunk in iter(lambda: source.read(1 << 18), b""):
            f.write(chunk)
        if size and source.done != size:
            raise OSError("cut short")
    os.replace(path + ".part", path)


def find_release(tag):
    """What GitHub says of a release; none of its files is downloaded yet. Without a tag, the latest: a candidate never
    is, and has to be named."""
    where = f"https://api.github.com/repos/{PROJECT}/releases/" + (f"tags/{tag}" if tag else "latest")
    ask = urllib.request.Request(where, headers={"User-Agent": "echo-show-install",
                                                 "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(ask, timeout=60) as r:
            release = json.load(r)
    except urllib.error.HTTPError as e:
        raise Stop(f"release {tag or 'latest'} of {PROJECT}: not found ({e.code})") from None
    except (OSError, ValueError) as e:
        raise Stop(f"cannot reach GitHub ({e}): try again, or give files of your own with --files") from None
    name = str(release.get("tag_name", tag))
    assets = {a["name"]: a for a in release.get("assets", [])}
    wanted = ("SHA256SUMS", *RELEASE_FILES)
    missing = [n for n in wanted if n not in assets]
    if missing or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
        raise Stop(f"release {name} of {PROJECT} has no {' and no '.join(missing) or 'usable name'}")
    return Release(name, {n: assets[n]["browser_download_url"] for n in wanted}, {n: assets[n]["size"] for n in wanted})


def release_folder(release, folder):
    return os.path.join(folder, f"image-{release.name}")


def to_download(release, folder):
    """Bytes of the release that are not in its folder yet, going by the sizes: the checksums come with the download."""
    paths = {n: os.path.join(release_folder(release, folder), n) for n in RELEASE_FILES}
    return sum(release.sizes[n] for n, path in paths.items()
               if not os.path.isfile(path) or os.path.getsize(path) != release.sizes[n])


def fetch_release(release, folder):
    """The files of a release, in a folder of their own with its SHA256SUMS -> that folder. check_files() compares
    them."""
    folder = release_folder(release, folder)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        sums = os.path.join(folder, "SHA256SUMS")
        download(release.urls["SHA256SUMS"], sums, "the checksums")
        with open(sums) as f:
            known = {line[66:].strip(): line[:64] for line in f}
        for n, what in RELEASE_FILES.items():
            path = os.path.join(folder, n)
            here = os.path.isfile(path) and sha256(path) == known.get(n)
            if not here:
                download(release.urls[n], path, what)
                if sha256(path) != known.get(n):
                    os.remove(path)
                    raise Stop(f"{n} does not match the checksum of release {release.name}: removed, nothing written")
            note("ok", f"{what[0].upper()}{what[1:]}: " +
                 paint(f"{'already here' if here else 'downloaded'}, checksum right", DIM))
    except OSError as e:
        raise Stop(f"the download failed ({e}): run this again") from None
    return folder


def check_files(folder):
    """The files to install, checked. They are in a folder, as image/build.sh or fetch_release() leave them."""
    boot, rootfs, sums = (os.path.join(folder, n) for n in ("boot.img", "rootfs.tar.gz", "SHA256SUMS"))
    missing = [os.path.basename(p) for p in (boot, rootfs, sums) if not os.path.isfile(p)]
    if missing:
        raise Stop(f"{folder} has no {' and no '.join(missing)}. Build the image first (docs/install.md), or give the "
                   "folder where it is with --files")
    if not os.path.isfile(CHECK_BOOT):
        raise Stop(f"{CHECK_BOOT} is missing: run this script from a whole copy of the repository")
    with open(sums) as f:
        known = {line[66:].strip(): line[:64] for line in f}
    with open(boot, "rb") as f:                             # as it is now: a new build writes over the file
        image = f.read()
    for path, have in ((boot, hashlib.sha256(image).hexdigest()), (rootfs, sha256(rootfs, "Checking the files"))):
        if known.get(os.path.basename(path)) != have:
            raise Stop(f"{path} is not the file that {sums} speaks of: get it again, or build it again")
    starts, target, said = looks_for(boot)
    if not starts:
        say(said.rstrip())
        raise Stop(f"the bootloader would not start {boot} (above)")
    if target is None:
        raise Stop(f"{boot} is not a boot image of this system")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,60}", target) or target.endswith((".new", ".old", ".swap")):
        raise Stop(f"{boot} looks for Debian in " + (f"a folder named {target}" if target else "the whole of userdata")
                   + ", and this script puts it in a folder next to what is there: write ROOT_DIR=echo-show-debian in "
                   "image/config.env and build the image again")
    more = {}
    try:
        tree = listing(rootfs, "Reading rootfs.tar.gz", more)
    except (tarfile.TarError, EOFError, OSError, zlib.error, KeyError) as e:
        raise Stop(f"{rootfs} cannot be used ({e!r})") from None
    if "version" not in more or "usr/lib/systemd/systemd" not in tree:
        raise Stop(f"{rootfs} holds no system of this project")
    block = 4096
    size = sum(-(-e.size // block) * block or block for e in tree.values())
    long = {n: e.what for n, e in tree.items() if stat.S_ISLNK(e.mode) and len(os.fsencode(e.what)) > LINK_MAX}
    return Files(boot, image, rootfs, target, tree, more["version"], size, long, more.get("lost", []),
                 "etc/NetworkManager/system-connections/wifi.nmconnection" in tree)


# --- the copies to go back with ---------------------------------------------------------------------------------------

def digest(serial):
    return hashlib.sha256(f"Echo Show 5, {serial}".encode()).hexdigest()


def copies(folder):
    """The boot images kept in this folder, the oldest first."""
    names = os.listdir(folder) if os.path.isdir(folder) else ()
    found = [m for m in (re.fullmatch(r"boot-before(?:-(\d+))?\.img", n) for n in names) if m]
    return [os.path.join(folder, m[0]) for m in sorted(found, key=lambda m: int(m[1] or 1))]


def contents(path):
    """What is in a copy, which has to have the checksum that it was made with."""
    try:
        with open(path + ".sha256") as f:
            want = f.read()[:64]
    except FileNotFoundError:
        raise Stop(f"{path} has no {os.path.basename(path)}.sha256: nothing says that it is whole. Use another folder "
                   "with --backup-dir") from None
    with open(path, "rb") as f:
        data = f.read()
    if hashlib.sha256(data).hexdigest() != want:
        raise Stop(f"{path} is not what was kept there any more: it cannot bring the device back. Use another folder "
                   "with --backup-dir")
    return data


def goes_with(path):
    """The Debian that a copy starts, as whose() says it; "" when it starts another system, or nobody knows."""
    with contextlib.suppress(FileNotFoundError), open(path + ".debian") as f:
        return f.read().strip()
    return ""


def on_disk(f):
    f.flush()
    os.fsync(f.fileno())


def keep(folder, data, debian):
    """One more boot image among the copies, and the Debian that it starts. Nothing is written over: the first one is of
    the system there was before Debian, and what a copy goes with never changes. -> its path"""
    name = next(n for n in ["boot-before.img", *(f"boot-before-{i}.img" for i in range(2, 1000))]
                if not os.path.exists(os.path.join(folder, n)))
    path = os.path.join(folder, name)
    checksum = f"{hashlib.sha256(data).hexdigest()}  {name}\n"
    for end, what in ((".sha256", checksum.encode()), (".debian", f"{debian}\n".encode()), ("", data)):
        with open(f"{path}{end}.part", "wb") as f:
            f.write(what)
            on_disk(f)
        os.rename(f"{path}{end}.part", path + end)          # the image comes last: until then there is no copy
    return path


def same_device(folder, serial):
    """Stop, unless the copies in this folder are of the device that is connected, or there are none."""
    path = os.path.join(folder, DEVICE)
    if os.path.exists(path):
        with open(path) as f:
            if f.read().strip() == digest(serial):
                return
        raise Stop(f"the copies in {folder} are of another Echo Show 5. Nothing was written. Give this one a "
                   "folder of its own with --backup-dir")
    if copies(folder):
        raise Stop(f"nothing says of which device the copies in {folder} are. Nothing was written. Use another "
                   "folder with --backup-dir")


# --- the device -------------------------------------------------------------------------------------------------------

NAMES = {"recovery": ("TWRP", "volume up", "TWRP is on the screen"),
         "fastboot": ("fastboot", "volume down", "the screen says FASTBOOT")}


def connected():
    """{serial number: what answers there}: recovery, fastboot, device (a system with adb), or another word of adb's."""
    seen = {}
    for line in run(["adb", "devices"], 30)[1].splitlines():
        serial, tab, state = line.partition("\t")
        if tab:
            seen[serial] = "no permissions" if "permissions" in state else state.split()[0]
    for line in run(["fastboot", "devices"], 30)[1].splitlines():
        words = line.split()
        if len(words) > 1 and "fastboot" in line:
            seen[words[0]] = "no permissions" if "permissions" in line else "fastboot"
    return seen


def buttons(kind):
    """The things to do at the device, as a list one cannot misread."""
    name, key, sign = NAMES[kind]
    return "\n".join((
        f"    {paint('1', ACCENT, BOLD)}  {paint('Unplug', BOLD)} the power supply of the Echo Show.",
        f"    {paint('2', ACCENT, BOLD)}  {paint('Connect', BOLD)} its micro-USB port to this computer, with a cable "
        "that carries data.",
        f"    {paint('3', ACCENT, BOLD)}  {paint(f'Hold {key}', BOLD)}, that button alone, plug the power supply in, "
        f"and let go when\n       {sign}."))


def find(kind, restarted=False):
    """Waits until the device answers as `kind` -> its serial number. Says what it sees, which buttons to hold, and
    after a while what usually is wrong. It ends with the device found, or Ctrl-C."""
    name = NAMES[kind][0]
    start, told, looks = time.monotonic(), set(), 0

    def tell(what, *lines):
        if what not in told:
            told.add(what)
            note("warn", lines[0])
            for line in lines[1:]:
                say(line)

    while True:
        seen = connected()
        if len(seen) > 1:
            raise Stop(f"{len(seen)} devices answer to adb and fastboot: leave only the Echo Show 5 connected, and run "
                       "this again")
        serial, state = next(iter(seen.items()), ("", ""))
        if state == kind:
            if not re.fullmatch(r"[A-Za-z0-9._:-]{4,}", serial):
                raise Stop("the device does not say its serial number, and its copies could not be told from another's")
            note("ok", f"The device answers in {name}")
            return serial
        looks += 1
        waited = int(time.monotonic() - start)
        if state == "no permissions":
            tell(state, "This user may not talk to the device. On Debian and Ubuntu:",
                 "      sudo apt install android-sdk-platform-tools-common",
                 "    then unplug the USB cable and plug it in again.")
        elif state == "offline" or restarted and waited < 25 and looks < 25:
            pass                                            # on its way
        elif restarted and not state:
            tell("cable", f"Not in {name} yet, as far as this computer can see. If {NAMES[kind][2]}, the computer has",
                 f"    not noticed: {paint('unplug the USB cable from the computer and plug it in again', BOLD)}.",
                 "    The USB cable, not the power. If the screen shows something else:", buttons(kind))
        elif state in NAMES:
            tell(state, f"The device is in {NAMES[state][0]}, and {name} is needed now:", buttons(kind))
        elif state:
            tell("system", f"A system is running on the device, and {name} is needed now. Shut it down first, if you",
                 "    can. Then:", buttons(kind))
        elif glob.glob("/dev/cu.usbmodem*" if sys.platform == "darwin" else "/dev/ttyACM*"):
            tell("nothing", "There is a USB serial port: a Debian may be running on the device. Shut it down first, if",
                 f"    you can. To start {name}:", buttons(kind))
        else:
            tell("nothing", f"No device on the USB cable yet. To start it in {name}:", buttons(kind))
        if not state and waited >= 60:
            tell("cable", f"Still nothing. If {NAMES[kind][2]}, the computer has not noticed:",
                 f"    {paint('unplug the USB cable from the computer and plug it in again', BOLD)}, not the power.",
                 "    What helps too: another cable (many only charge), a port of the computer itself, not of a hub,",
                 "    and the button held before the power goes in.")
        status(f"waiting for {name} ... {waited} s  (Ctrl-C stops)")
        sleep(1)


class Twrp:
    """The device in its recovery, where adb is root."""

    def __init__(self, serial):
        self.serial = serial

    def sh(self, line, timeout=60, label=None, source=None, progress=None):
        """A command line in its shell -> what it says. Stop when it fails, or when its last word does not arrive: the
        adb of Debian and Ubuntu (29, 34) ends with 0 when the connection drops in the middle."""
        code, said = run(["adb", "-s", self.serial, "shell", f"{line} && echo {ENDED}"], timeout, label, source,
                         progress=progress)
        said, ended, errors = said.rpartition(ENDED + "\n")     # errors come by a way of their own, and can be late
        if code or not ended:
            raise Stop(f"the device did not do what it was asked ({last_line(said + errors, self.serial)}). What is "
                       "done stays done: run this again")
        return said + errors

    def read(self, line, take, label, size):
        """The output of a command line, byte for byte, given to `take` as an open file."""
        with subprocess.Popen(["adb", "-s", self.serial, "exec-out", line], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as p:
            try:
                take(Counted(p.stdout, label, size))
            finally:
                p.kill()

    def ready(self):
        """Waits for TWRP to be done with its own start: it answers before it has mounted /data, and soon after that it
        drops the connection once. False when /data does not come."""
        steady = 0
        for _ in range(15):
            code, said = run(["adb", "-s", self.serial, "shell", "grep ' /data ' /proc/mounts"], 20)
            steady = steady + 1 if code == 0 and " /data " in said else 0
            if steady == 2:
                return True
            status("TWRP is starting ...")
            sleep(3)
        return False

    def listing(self, folder, label, size):
        """{name: Entry} of everything in a folder, read again from the disk and not from memory. Sockets are left out:
        they are nothing without their program. `size`: what it takes on the disk, more or less, for the first bar; the
        second one goes by the sizes that the first pass found."""
        self.sh("sync; echo 3 > /proc/sys/vm/drop_caches; true", 300, f"{label}: the device's disk")
        names = self.sh(f"cd {folder} && find . ! -type s -exec stat -c '%f|%u|%g|%t|%T|%s|%Y|%N' {{}} +", 900,
                        f"{label}: names", progress=by_lines(rb"^[0-9a-f]+\|(?:[0-9a-f]+\|){4}(\d+)\|",
                                                                    lambda m: on_ext4(int(m[1])), size))
        files = re.finditer(r"^8[0-9a-f]{3}\|(?:[0-9a-f]+\|){4}(\d+)\|-?\d+\|`(.*)'$", names, re.M)
        sizes = {m[2]: int(m[1]) for m in files}
        sums = self.sh(f"cd {folder} && find . -type f -exec sha256sum {{}} +", 1800, f"{label}: contents",
                       progress=by_lines(rb"^[0-9a-f]{64}  (.*)$",
                                         lambda m: sizes.get(m[1].decode("utf-8", "surrogateescape"), 0),
                                         sum(sizes.values())))
        known = {os.path.normpath(x[66:]): x[:64] for x in re.split(r"\n(?=[0-9a-f]{64}  )", sums.rstrip("\n"))}
        tree = {}
        for x in re.split(r"\n(?=[0-9a-f]+\|\d+\|\d+\|)", names.rstrip("\n")):
            mode, uid, gid, major, minor, size, mtime, name = x.split("|", 7)
            name, target = name[1:-1], ""
            if stat.S_ISLNK(int(mode, 16)):
                name, _, target = name.partition("' -> `")
            name = os.path.normpath(name)
            tree[name] = entry(int(mode, 16), int(uid), int(gid), int(major, 16), int(minor, 16), int(size),
                               int(mtime), known.get(name) or target)
        tree.pop(MARK, None)
        return tree


class Bar:
    """How much of a known size is done, shown when the percentage changes."""

    def __init__(self, label, size):
        self.label, self.size, self.shown, self.start = label, max(1, size), -1, time.monotonic()

    def at(self, done):
        pct = done * 100 // self.size
        if pct > self.shown:
            self.shown = pct
            status(self.label + left(self.start, pct), pct)


class Counted:
    """An open file that shows how much of it was read."""

    def __init__(self, f, label, size):
        self.f, self.done, self.bar = f, 0, Bar(label, size)

    def read(self, n=-1):
        data = self.f.read(n)
        self.done += len(data)
        self.bar.at(self.done)
        return data


def unlike(want, have):
    """The names that are not the same in two listings."""
    return sorted(n for n in want.keys() | have.keys() if want.get(n) != have.get(n))


Data = collections.namedtuple("Data", "names used free")


def look(twrp):
    """Is it the right device, and can Debian live in its /data? -> what is in there."""
    there = twrp.ready()
    who, model = twrp.sh("id -u; getprop ro.product.device").split("\n")[:2]
    if model.strip() != "checkers":
        raise Stop("this is not an Echo Show 5 of the 1st generation (checkers) but "
                   f"{model.strip() or 'something unknown'}: nothing was written")
    if who.strip() != "0":
        raise Stop("adb is not root on it: this is not the recovery of the unlock")
    why = "TWRP could not open it: it is encrypted, or damaged"
    if there:
        device, _, kind, options = twrp.sh("grep ' /data ' /proc/mounts | tail -n 1").split()[:4]
        userdata, mounted = (twrp.sh(f"readlink -f {shlex.quote(x)}").strip() for x in (BY_NAME + "userdata", device))
        why = (f"it is encrypted ({device})" if mounted != userdata else
               f"its file system is {kind}, not ext4" if kind != "ext4" else
               "TWRP can only read it: its file system is damaged" if "rw" not in options.split(",") else "")
    if why:
        repair = ("    If it is damaged, and something in it matters, first try to repair it. In TWRP: Wipe, Advanced\n"
                  "    Wipe, Data alone, Repair or Change File System, Repair File System. Then Reboot, Recovery, and\n"
                  "    run this again. If that does not help:\n") if "damaged" in why else ""
        raise Stop(f"Debian cannot live in /data as it is now. {why[0].upper()}{why[1:]}.\n{repair}"
                   "    It has to be formatted, and that deletes everything in it: this script does not do it. In\n"
                   "    TWRP: Wipe, Format Data, type yes, then Reboot, Recovery. Then run this again.")
    names = set(twrp.sh("ls -A /data").splitlines())
    used, free = (int(x) << 10 for x in twrp.sh("df -k /data | tail -n 1").split()[-4:-2])
    note("ok", f"An Echo Show 5, 1st generation; /data is ext4, {megabytes(free)} free")
    return Data(names, used, free)


def read_boot(twrp):
    """The whole of the partition `boot`, compared with the device -> (its bytes, the folder it finds Debian in, as
    looks_for() says it)."""
    parts = []
    twrp.read(f"cat {BY_NAME}boot 2>/dev/null", lambda f: parts.extend(iter(lambda: f.read(1 << 20), b"")),
              "Reading `boot`", BOOT_SIZE)
    boot = b"".join(parts)
    if len(boot) != BOOT_SIZE or hashlib.sha256(boot).hexdigest() != twrp.sh(f"sha256sum {BY_NAME}boot").split()[0]:
        raise Stop("what arrived of `boot` is not what the device has. Nothing was written to it. Try another cable or "
                   "USB port, then run this again")
    if boot[:8] != b"ANDROID!":
        raise Stop("`boot` does not begin as a boot image does, and fastboot could not put a copy of it back. "
                   "Nothing was written. This is not the unlock that this script knows: " + UNLOCK)
    with tempfile.NamedTemporaryFile() as f:
        f.write(boot)
        f.flush()
        return boot, looks_for(f.name)[1]


def whose(twrp, folder):
    """Which Debian is in a folder of /data, "" when there is none. In lines: the number of the folder (its inode), that
    a rename does not change; our mark, or nothing; one sum of all its kernel modules; what it says of its image."""
    return twrp.sh(f"[ ! -f {folder}/{VERSION} ] || {{ cd {folder} && stat -c %i . && {{ cat {MARK} 2>/dev/null || "
                   "echo; } && find usr/lib/modules -name '*.ko' -exec sha256sum {} + 2>/dev/null | sort | sha256sum "
                   f"&& cat {VERSION}; }}").strip()


def image_of(debian):
    """What tells people which image it is, out of what whose() says: its first line, and when it was built, because two
    builds of one commit have the same first line."""
    says = debian.split("\n")[3:] or ["not a system of this project"]
    built = re.search(r"\bbuilt on [0-9: -]+[0-9]", "\n".join(says[1:]))
    return says[0] + (f", {built[0]}" if built else "")


def goes_together(boot, debian, same):
    """Does `boot` hold the image that the Debian came with? Its mark says so, or one of the copies that are the `same`
    as `boot`. None when nobody knows."""
    mark = re.match(r"\d+\n(\d+) (\w+)\n", debian)
    if mark:
        return hashlib.sha256(boot[:int(mark[1])]).hexdigest() == mark[2]
    return True if debian and debian in map(goes_with, same) else None


def remember(twrp, files, backup, folder):
    """The Debian in a folder of the device, which is of these files, has its boot image among the copies: that is how
    --restore finds it again, whatever comes after it."""
    debian = whose(twrp, folder)
    if debian not in map(goes_with, copies(backup)):
        keep(backup, files.image, debian)


def save_data(twrp, folder, used):
    """All of /data into a compressed archive, compared with the device file by file. TWRP's tar stops at a link longer
    than 100 characters: the archive is made here, out of the list of the files and of their contents in a row."""
    free = shutil.disk_usage(folder).free
    if free < used + (64 << 20):
        raise Stop(f"the copy of /data can take {megabytes(used)} in {folder}, and {megabytes(free)} are free. Nothing "
                   "was written. Make room, or give another folder with --backup-dir")
    tree = twrp.listing("/data", "Reading /data", used)
    path, part = os.path.join(folder, time.strftime("data-%Y%m%d-%H%M%S.tar.gz")), os.path.join(folder, "data.part")
    kinds = {v: k for k, v in KINDS.items() if k != tarfile.AREGTYPE}

    def take(f):
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as raw:
            with tarfile.open(fileobj=raw, mode="w:gz", compresslevel=3, format=tarfile.PAX_FORMAT) as t:
                for name, e in tree.items():
                    m = tarfile.TarInfo(name)
                    m.type, m.mode, m.uid, m.gid = kinds[stat.S_IFMT(e.mode)], stat.S_IMODE(e.mode), e.uid, e.gid
                    m.size, m.mtime, (m.devmajor, m.devminor) = e.size, e.mtime, e.device
                    m.linkname = e.what if stat.S_ISLNK(e.mode) else ""
                    t.addfile(m, f)
            on_disk(raw)

    try:
        twrp.read("cd /data && find . -type f -exec cat {} + 2>/dev/null", take, "Copying /data to this computer",
                  sum(e.size for e in tree.values()))
        wrong = unlike(tree, listing(part, "Checking the copy of /data"))
    except (OSError, EOFError, tarfile.TarError) as e:
        if getattr(e, "errno", None):                       # of this computer: its disk is full
            raise
        wrong = [str(e)]                                    # what came from the device is too short
    if wrong:
        os.remove(part)
        raise Stop(f"the copy of /data is not what the device has ({wrong[0]}). Nothing was written to it. Run this "
                   "again")
    os.rename(part, path)
    note("ok", f"/data copied, {len(tree)} files and folders, each the same as on the device: {path}")
    say(paint("    It holds passwords and keys, if the system there has any: keep it to yourself.", DIM))


def put_debian(twrp, files, data, backup):
    """Debian into /data/FOLDER.new, read back and compared, then renamed: a copy cut half way is never started."""
    target = f"/data/{files.folder}"
    new = f"{target}.new"
    mark = f"{len(files.image)} {hashlib.sha256(files.image).hexdigest()}"
    twrp.sh(f"mkdir {new} && echo {mark} > {new}/{MARK} && sync")
    with open(files.rootfs, "rb") as f:
        twrp.sh(f"tar -xzp -C {new}", 1800, "Copying Debian", f)
    for name, link in files.long_links.items():
        twrp.sh(f"ln -sfn {shlex.quote(link)} {shlex.quote(f'{new}/{name}')}")
    wrong = unlike(files.tree, twrp.listing(new, "Reading it back", files.size))
    if wrong:
        raise Stop(f"{len(wrong)} files are not on the device as they should be ({', '.join(wrong[:3])}). They are in "
                   f"{new}, which nothing starts; what was there before is as it was. Run this again, with another "
                   "cable or USB port if you can")
    remember(twrp, files, backup, new)
    old = f"[ ! -e {target}.old ] && mv {target} {target}.old && " if files.folder in data.names else ""
    twrp.sh(f"{old}[ ! -e {target} ] && mv {new} {target} && sync")
    note("ok", f"Debian is in {target}: {len(files.tree)} files and folders, each read back" +
         (f". The one of before is in {target}.old" if old else ""))


class Fastboot:
    """The device in the fastboot of the unlock (kaeru)."""

    def __init__(self, serial):
        self.serial = serial

    def ask(self, *words):
        return run(["fastboot", "-s", self.serial, *words], 15)[1]

    def check(self):
        product = re.search(r"^product:\s*(\S+)", self.ask("getvar", "product"), re.M)
        if not product or product[1] != "CHECKERS":
            raise Stop(f"fastboot says that this is {product[1] if product else 'nothing it knows'}, not CHECKERS: "
                       "`boot` was not written")
        kaeru = re.search(r"\bkaeru v\S+", self.ask("oem", "kaeru-version"))
        if not kaeru:
            raise Stop("kaeru does not answer in this fastboot: this is not the unlock that this script knows. `boot` "
                       "was not written. The unlock: " + UNLOCK)
        note("ok", f"CHECKERS, {kaeru[0]}")

    def flash_boot(self, path):
        """The only write to a partition in this script."""
        code, said = run(["fastboot", "-s", self.serial, "flash", "boot", path], 120, "Writing `boot`", whole=True,
                         progress=lambda said: 50 * said.count(b"OKAY"))    # it is sent, then it is written
        if code or not re.search(r"writing 'boot'\S*\s+OKAY", said, re.I):
            raise Stop(f"fastboot does not say that `boot` is written ({last_line(said, self.serial)}).\n"
                       "    Leave the device as it is, in fastboot, and do not unplug it. By hand, the same again:\n"
                       f"    fastboot flash boot {shlex.quote(path)}\n"
                       "    and, when it says OKAY twice:   fastboot continue")
        note("ok", "`boot` written")
        if "OKAY" not in self.ask("continue"):
            note("warn", "The device did not start by itself: unplug its power and plug it in again.")


def to_fastboot(twrp):
    """From TWRP into fastboot, and the same device there."""
    explain("The device restarts into fastboot by itself.")
    run(["adb", "-s", twrp.serial, "reboot", "bootloader"], 30)
    fastboot = Fastboot(find("fastboot", restarted=True))
    if fastboot.serial != twrp.serial:
        raise Stop("this is another device than the one that was in TWRP: `boot` was not written")
    return fastboot


# --- the two things this script does ----------------------------------------------------------------------------------

def go_back(folder):
    return command("--restore", "--backup-dir", os.path.abspath(folder))


def half_way(target):
    note("warn", f"Until `boot` is written, the Debian in {target} and the kernel do not go together: no Wi-Fi.")
    say("    If this stops before that, run it again, before anything else is done with the device.")


def two_already(target, first, second, safe, finished, back):
    """What to say when FOLDER and FOLDER.old are taken, and a third Debian has no place. The second one can well be the
    one in use: only when it is surely not (`safe`) is there a word of deleting it."""
    text = ("two systems are there already, and a third one has no place. Nothing was written.\n"
            f"    {target}: {image_of(first)}\n    {target}.old: {image_of(second)}\n")
    if finished:
        text += "    The first one is this same image, with its own `boot`: if it starts, nothing is left to do.\n"
    if not safe:
        text += ("    Nothing says that `boot` is of the first one: an earlier run may have stopped before its end,\n"
                 "    and then the second one is the one in use.\n")
    text += (f"    This puts the second one back, if you choose its number in the list:\n    {back}" if back else
             "    The copies here do not know the second one. If there are others, --backup-dir says where. By hand:\n"
             "    docs/install.md")
    if safe:
        text += ("\n    Only if you want nothing of what is in the second one, its network, users and files, delete it,"
                 f"\n    in TWRP. That cannot be undone:\n    adb shell rm -rf {target}.old")
    return text


def intro(args, release):
    """The first screen: what this is, what the person needs, what this computer has. It downloads and makes nothing."""
    say(f"  This puts Debian on an Echo Show 5 of the 1st generation, in {STEPS} steps: the files, the device in its")
    say("  recovery (TWRP), a copy of its `boot` to go back with, Debian next to what is there, and `boot`.")
    explain("What takes long shows how far it is. Ctrl-C stops at any time; run it again to go on.")
    if args.dry_run:
        note("ok", "--dry-run: the files and the device are looked at, nothing is written to the device")
    say()
    say(paint("  You need", BOLD))
    note("do", "the Echo Show 5, already unlocked: that comes first, and by hand")
    explain("  " + UNLOCK)
    note("do", "its power supply, and a micro-USB cable that carries data, to this computer")
    folder = there = os.path.abspath(args.backup_dir)
    while not os.path.isdir(there):                         # it is not made yet: the disk that it will be on
        there = os.path.dirname(there)
    free = shutil.disk_usage(there).free
    size = to_download(release, folder) if release else 0
    need = size + (0 if args.dry_run else ROOM_COPIES)
    if not release:
        what = f"your own files, in {os.path.abspath(args.files)}: nothing to download"
    elif size:
        what = f"{megabytes(size)} to download: Debian and its kernel, release {release.name}"
    else:
        what = f"the files of release {release.name}, here already: one with a wrong checksum is downloaded again"
    note("ok", what)
    room = f"{free >> 30} GB" if free >> 30 else megabytes(free)
    if need:
        note("stop" if free < need else "ok", f"{megabytes(need)} of disk in {folder} {paint(f'({room} free)', DIM)}")
    if free < need:
        raise Stop(f"{megabytes(need)} are needed in {folder}, and {megabytes(free)} are free. Nothing was written. "
                   "Make room, or give another folder with --backup-dir")


def install(args, ask, release):
    step(1, "The files")
    if release:
        explain(f"The kernel and the system come from release {release.name} on GitHub, into")
        explain(f"{os.path.abspath(args.backup_dir)}. Each is checked against the release's checksums.")
    files = check_files(fetch_release(release, args.backup_dir) if release else args.files)
    note("ok", f"{files.version}")
    explain(f"{len(files.tree)} files and folders, for /data/{files.folder}; the checksums are right, and the "
            "bootloader would start it.")
    if files.lost:
        note("warn", f"TWRP cannot keep the capabilities of {', '.join(files.lost[:3])}"
             f"{' and others' if files.lost[3:] else ''}:")
        say("    once Debian runs, `apt install --reinstall` the packages they come from.")

    step(2, "The device, in TWRP")
    explain("TWRP is the recovery that came with the unlock. It lets this computer read the device, and write /data.")
    explain("Have the USB cable and the device's power supply at hand.")
    pause(args, ask, "see how", "nothing was written to the device" +
          (f". What was downloaded stays in {os.path.abspath(args.backup_dir)}" if release else ""))
    twrp = Twrp(find("recovery"))
    data = look(twrp)
    same_device(args.backup_dir, twrp.serial)
    boot, wants = read_boot(twrp)
    kept = {path: contents(path) for path in copies(args.backup_dir)}
    same, known = [path for path in kept if boot.startswith(kept[path])], [goes_with(path) for path in kept]
    ours = boot.startswith(files.image)
    images = [files.image, *(kept[path] for path in kept if goes_with(path))]       # their first page tells them apart
    torn = not ours and not same and any(boot.startswith(image[:2048]) for image in images)     # one of them, in part
    back = go_back(args.backup_dir)
    target, there = f"/data/{files.folder}", files.folder in data.names
    done, whole, changed = False, False, []
    first, in_use = "", False                               # the Debian that gives its place; does `boot` start it?
    if f"{files.folder}.swap" in data.names:
        raise Stop(f"{target}.swap is there: an exchange with {target}.old was left half way. Nothing was written.\n"
                   f"    This finishes it, with the one of the two Debians that you choose:\n    {back}")
    if there:
        version = twrp.sh(f"head -n 1 {target}/{VERSION} 2>/dev/null; true").strip()
        if not version:
            raise Stop(f"{target} is there, and is not a system of this project. Nothing was written. Give it another "
                       "name, or build the image with another ROOT_DIR")
        if version == files.version:
            changed = unlike(files.tree, twrp.listing(target, "The Debian there", files.size))
            whole = not [n for n in changed if n == VERSION or n.endswith(".ko")]
            # Never started; or it was, and only its `boot` is missing: a run stopped before it, or a --restore since.
            done = not changed or whole and not ours
        if not done:
            first = whose(twrp, target)
            in_use = wants == files.folder and goes_together(boot, first, same)
        if not done and f"{files.folder}.old" in data.names:
            second = whose(twrp, f"{target}.old")
            raise Stop(two_already(target, first, second, in_use or same and wants != files.folder, whole,
                                   back if second and second in known else ""))
    if not done and f"{files.folder}.new" in data.names:    # of a run that was stopped: empty, or with our mark
        inside = twrp.sh(f"ls -A {target}.new").split("\n")
        if inside != [""] and MARK not in inside:
            raise Stop(f"{target}.new is there, and this script did not make it. Nothing was written. Look at it, and "
                       "give it another name")
        data = data._replace(free=data.free + (int(twrp.sh(f"du -sk {target}.new", 300).split()[0]) << 10))
    if not done and data.free < files.size + ROOM:
        raise Stop(f"Debian needs {megabytes(files.size + ROOM)} in /data, and {megabytes(data.free)} are free. "
                   "Nothing was written")

    say()
    say(paint("  What happens next", BOLD))
    others = sorted(data.names - {"lost+found", "media", files.folder + ".new"})
    say(f"    1. the partition `boot` is copied to {paint(os.path.abspath(args.backup_dir), BOLD)}")
    if done:
        say(f"    2. {target} holds this same Debian already{'' if changed else ', never started'}: it stays as it is")
    else:
        if there:
            say(f"    2. {target} ({version}) becomes {paint(target + '.old', BOLD)}: nothing of it is lost,")
            say("       and nothing of it, network, users or files, is in the new one")
        say(f"    {3 if there else 2}. Debian goes in {paint(target, BOLD)}, {megabytes(files.size)}. The rest of "
            "/data is not touched")
    say("    Then, after another question, `boot` is written and Debian starts.")
    left = data.free - (0 if done else files.size + ROOM)
    if left < ROOM_ALFRED and not files.wifi:
        note("warn", f"Debian has room, Alfred may not: it wants {megabytes(ROOM_ALFRED)}, and "
             f"{megabytes(max(left, 0))} will be left in /data.")
    say(paint("  Until this says Done, leave the cables alone, unless it asks for them.", AMBER))
    if args.dry_run:
        say()
        note("ok", "--dry-run: nothing was written, on the device or here. Run it again without --dry-run to install.")
        return
    say()
    confirm(args, ask, "Go on?", "nothing was written")

    step(3, "The copies to go back with")
    os.makedirs(args.backup_dir, mode=0o700, exist_ok=True)
    device = os.path.join(args.backup_dir, DEVICE)
    if not os.path.exists(device):
        with open(device + ".part", "w") as f:
            f.write(digest(twrp.serial) + "\n")
            on_disk(f)
        os.rename(device + ".part", device)
    with contextlib.suppress(FileNotFoundError):            # of a run that was stopped: as large as /data
        os.remove(os.path.join(args.backup_dir, "data.part"))
    alone = in_use is not False and first not in known      # its boot image is not here yet: it is what `boot` holds
    before = same[0] if same else ""
    if torn:
        note("warn", "`boot` holds only a part of an image: an earlier run was cut while it wrote it. That is no copy.")
    elif same and not alone:
        note("ok", f"`boot` is as in {before}, of {day(before)}")
    elif ours and done:                                     # the next step keeps it, with its Debian
        note("warn", "`boot` is of this Debian already: what was there before it is not in this folder.")
    else:
        starts = first if alone else ""
        if wants and wants != files.folder:                     # one of ours, in a folder that is not touched
            starts = whose(twrp, f"/data/{wants}")
        before = keep(args.backup_dir, boot, starts)
        note("ok", f"`boot` copied, and the same as on the device: {before}")
        if wants is not None and not starts:
            back = f"by hand, with {before}: docs/install.md, \"By hand\""
            note("warn", "This `boot` did not come with the Debian it starts: a kernel of your own? --restore does not "
                 "know which")
            say(f"    Debian goes with it. Keep a note of this copy, {before}: the way back is")
            say("    by hand, as docs/install.md says under \"By hand\".")
    wanted = args.copy_data
    if not wanted and not done and others and args.yes:
        note("warn", f"/data already holds {megabytes(data.used)}, and is not copied: that takes --copy-data")
    elif not wanted and not done and others:
        say(f"  /data already holds {megabytes(data.used)}: {', '.join(others[:6])}{' ...' if others[6:] else ''}")
        explain("Nothing of it is changed here, but from its first start Debian checks and writes that file system.")
        wanted = answer(ask, "Copy it to this computer first? It is safer. Enter = yes, n = no") not in ("n", "no")
    if wanted:
        save_data(twrp, args.backup_dir, data.used)

    step(4, "Debian")
    if done:
        remember(twrp, files, args.backup_dir, target)
        note("ok", f"{target} is there already")
    else:
        if f"{files.folder}.new" in data.names:             # the mark goes last: until then it is still ours
            twrp.sh(f"cd {target}.new && find . -mindepth 1 -maxdepth 1 ! -name {MARK} -exec rm -rf {{}} + && cd / "
                    f"&& rm -rf {target}.new", 300, "Taking away an unfinished copy")
        put_debian(twrp, files, data, args.backup_dir)
    mixed = torn or wants == files.folder and not ours
    if mixed:
        half_way(target)

    step(5, "`boot`")
    fastboot = to_fastboot(twrp)
    fastboot.check()
    say()
    say(paint("  The last question", BOLD))
    say(f"    What is written: the partition {paint('boot', BOLD)}, 16 MB, with {files.boot}")
    say("    What is lost: only what `boot` holds now, and its copy is on this computer. The system that it starts")
    say("       stays on the disk, and does not start any more. Debian does: it checks and writes the same /data.")
    say(f"    To go back: {paint(back, BOLD)}")
    if mixed:
        no = (f"what it holds does not go together with the Debian that is in {target} now. To go on, run this again. "
              f"To go back: {back}")
    else:
        no = f"`fastboot continue` starts the system that it holds. Debian waits in {target}. To go on, run this again"
        if not ours:
            say(f"       or by hand, in fastboot: fastboot flash boot {shlex.quote(before)}")
            say("       then: fastboot continue")
    confirm(args, ask, "Write `boot`, and start Debian?", f"`boot` was not written: {no}")
    if hashlib.sha256(files.image).hexdigest() != sha256(files.boot):
        raise Stop(f"{files.boot} is not the one that was checked, which goes with the Debian in {target}: a new build "
                   "ended meanwhile. `boot` was not written. Run this again")
    fastboot.flash_boot(files.boot)

    banner("Debian starts")
    say(paint("  Done.", GREEN, BOLD) + " The first start takes a minute or two.")
    say()
    say(paint("  Now, at the device", BOLD))
    if files.wifi:
        say(f"    {paint('1', ACCENT, BOLD)}  It joins the Wi-Fi network of your image/config.env, and its screen "
            "shows its name and address.")
        say(f"    {paint('2', ACCENT, BOLD)}  Log in from this computer: ssh root@ and that address.")
    else:
        say(f"    {paint('1', ACCENT, BOLD)}  Its screen shows a network, {paint('echoshow-setup-...', BOLD)}, with a "
            "QR code: join it with a phone.")
        say(f"    {paint('2', ACCENT, BOLD)}  The page opens by itself, or at {paint('http://10.42.0.1/', BOLD)}: type "
            "the six digits of the screen,")
        say("       then choose your Wi-Fi network, how you log in, and whether you want Alfred.")
        say("       At the end it shows the `ssh` line.")
    say()
    explain("If the screen shows none of this: a start that fails ends in fastboot by itself, after 2 minutes or 15.")
    explain("docs/install.md says what to look at. To go back to the system there was before:")
    explain("  " + back)


def restore(args, ask):
    there = copies(args.backup_dir)
    if not there:
        raise Stop(f"{args.backup_dir} has no copy of `boot`: give the folder where it is with --backup-dir")
    kinds, n = [looks_for(path)[1] for path in there], 1
    if len(there) > 1:
        say(paint("  The boot images there are, and what each of them starts", BOLD))
        for i, (path, folder) in enumerate(zip(there, kinds), 1):
            debian = goes_with(path)
            say(f"    {paint(str(i), ACCENT, BOLD)}  {day(path)}: "
                + (image_of(debian) if debian else "a Debian of this project" if folder else "another system"))
        while not args.yes:
            word = answer(ask, "Which one? Enter = 1, q stops") or "1"
            if word == "q":
                raise Stop("nothing was written")
            if word.isdigit() and 1 <= int(word) <= len(there):
                n = int(word)
                break
    path, folder = there[n - 1], kinds[n - 1]
    target = place = f"/data/{folder}"
    contents(path)
    note("ok", f"{path}, of {day(path)}, is as it was made")
    say()
    if folder:                                              # its kernel wants the files that were made with it
        explain("It starts a Debian of this project, and that one has to be in its folder: TWRP comes first.")
        twrp = Twrp(find("recovery"))
        look(twrp)
        same_device(args.backup_dir, twrp.serial)
        place = find_debian(twrp, target, path)
    else:
        fastboot = Fastboot(find("fastboot"))
        same_device(args.backup_dir, fastboot.serial)
        fastboot.check()
    say()
    say(f"    What is written: the partition {paint('boot', BOLD)}, 16 MB, with {path}")
    if place != target:
        say(f"       Before that, {place} becomes {target}, and what has that name now {target}.old")
    say("    What is lost: only what `boot` holds now. Nothing in /data is deleted, and nothing that was changed there")
    say("       is undone.")
    if args.dry_run:
        note("ok", "--dry-run: nothing was written")
        return
    confirm(args, ask, "Write `boot`, and start the system of that copy?",
            "nothing was written" if folder else
            "`boot` was not written: `fastboot continue` starts the device as it is")
    if folder:
        put_back(twrp, target, place)
        if place != target:
            note("ok", f"{target} is that Debian again")
            half_way(target)
        fastboot = to_fastboot(twrp)
        fastboot.check()
    fastboot.flash_boot(path)
    say()
    note("ok", "Done. The device starts with the system of that copy.")


def find_debian(twrp, target, path):
    """Where the Debian that a copy starts is now: FOLDER, FOLDER.old, or FOLDER.swap if an exchange was left half way.
    Stop when it is in none of them."""
    debian = goes_with(path)
    if not debian:
        raise Stop(f"nothing says which Debian {path} starts. Nothing was written. docs/install.md says how to put it "
                   "back by hand")
    for place in (target, f"{target}.old", f"{target}.swap"):
        if whose(twrp, place) == debian:
            note("ok", f"{place}: {image_of(debian)}, the one that this copy starts")
            return place
    raise Stop("the Debian that this copy starts is not there any more, or has other kernel modules now:\n"
               f"    {image_of(debian)}\n    Nothing was written. With this kernel another one has no Wi-Fi: choose "
               "another copy")


def put_back(twrp, target, place):
    """The Debian in `place` gets its name back, FOLDER, and the one that has it becomes FOLDER.old: a few renames, each
    after a look at what is there. Wherever this is cut, both are there, under two of the three names, and the next run
    goes on from that, with this copy or with another."""
    old, swap = f"{target}.old", f"{target}.swap"
    free = swap if place == old else old
    move = "" if place == target else (f"{{ [ ! -e {target} ] || {{ [ ! -e {free} ] && mv {target} {free}; }}; }} && "
                                       f"mv {place} {target} && ")
    twrp.sh(f"{move}{{ [ ! -e {swap} ] || {{ [ ! -e {old} ] && mv {swap} {old}; }}; }} && sync")


def main(argv=None, ask=input):
    ap = argparse.ArgumentParser(prog="install.py", epilog="How it goes, and every step by hand: docs/install.md",
                                 description="Debian on an Echo Show 5 (1st generation) that is unlocked with amonet.")
    ap.add_argument("--files", metavar="DIR", help="no download: a folder with boot.img, rootfs.tar.gz and SHA256SUMS, "
                    "as image/build.sh leaves in build/out/checkers")
    ap.add_argument("--release", metavar="TAG", help="the release to download (default: the latest)")
    ap.add_argument("--backup-dir", metavar="DIR", default="echo-show-backup",
                    help="where the copies to go back with are kept (default: echo-show-backup, here)")
    ap.add_argument("--copy-data", action="store_true", help="copy all of /data too, without asking")
    ap.add_argument("--restore", action="store_true", help="put back what was there before, or an earlier Debian")
    ap.add_argument("--dry-run", action="store_true", help="look at the files and at the device, write nothing")
    ap.add_argument("--yes", action="store_true", help="do not ask before writing")
    args = ap.parse_args(argv)
    args.guided = sys.stdin.isatty() and not args.yes
    try:
        banner("back to what was there" if args.restore else "Debian")
        if args.restore:
            need_tools(ask)
            restore(args, ask)
            return 0
        if not args.files:
            status("Looking at the release ...")
        release = None if args.files else find_release(args.release)
        intro(args, release)
        if need_tools(ask):
            note("ok", "adb and fastboot, the programs that talk to it")
        say()
        explain("Nothing is written to the device before you type yes.")
        pause(args, ask, "start")
        install(args, ask, release)
    except Stop as e:
        say()
        note("stop", f"Stopped: {e}")
        return 1
    except (KeyboardInterrupt, EOFError):
        say()
        note("warn", "Interrupted. What is done stays done: run it again to go on.")
        return 130
    except OSError as e:                                    # the disk is full, or a folder that cannot be written
        say()
        note("stop", f"Stopped: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
