#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""tools/install.py against a made-up device (fake-echo.py), and a person who does only what the screen says.

  python3 tests/test_install.py            half a minute; needs nothing but Python, 3.9 or later
"""
import concurrent.futures
import contextlib
import copy
import gzip
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import pty
import random
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import types
import unittest
import zlib
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("install", HERE.parent / "tools" / "install.py")
inst = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inst)

SERIAL = "FAKE0SERIAL0NUMB"
FOLDER = "/data/echo-show-debian"
LONG = "/usr/share/ca-certificates/mozilla/" + "A_Certificate_Authority_With_A_Very_Long_Name_" * 2 + "Root.crt"
BEFORE = b"ANDROID!" + b"the system there was before" * 1000         # what `boot` holds, up to its 16 MB
BUILDS = ("zero", "one", "two", "three")


# --- the files to install ---------------------------------------------------------------------------------------------

def padded(data, size):
    return data.ljust(-(-len(data) // size) * size, b"\0")


def device_tree(version):
    """The least that has a root property `version`."""
    value = version.encode() + b"\0"
    body = struct.pack(">5I", 1, 0, 3, len(value), 0) + padded(value, 4) + struct.pack(">II", 2, 9)
    names = b"version\0"
    head = struct.pack(">4I", 0xD00DFEED, 40 + len(body) + len(names), 40, 40 + len(body))
    return head.ljust(40, b"\0") + body + names


def cpio(name, data):
    numbers = (1, 0o100644, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0)
    head = b"070701" + b"".join(b"%08x" % n for n in numbers)
    return padded(head + name + b"\0", 4) + padded(data, 4)


def boot_image(folder="echo-show-debian", partition="userdata", tag="one"):
    """A boot image that devices/checkers/check-boot.py lets through."""
    kernel = gzip.compress(bytes(8) + struct.pack("<Q", 0x80000) + bytes(40) + b"ARM\x64" + tag.encode() * 50, mtime=0)
    kernel += b"".join(device_tree(v) for v in ("proto", "hvt", "evt", "dvt", "pvt"))
    conf = f"ROOT_PARTITION={partition}\nROOT_DIR={folder or repr('')}\n".encode()
    files = cpio(b"etc/boot.conf", conf) + cpio(b"build", random.Random(tag).randbytes(6000))      # half of it is none
    initramfs = gzip.compress(files + cpio(b"TRAILER!!!", b""), mtime=0)
    head = struct.pack("<8s10I", b"ANDROID!", len(kernel), 0x40080000, len(initramfs), 0x69244E00, 0, 0, 0x48000000,
                       2048, 0, 0)
    head = head.ljust(64, b"\0") + b"bootopt=64S3,32N2,64N2 x"
    head = head.ljust(576, b"\0") + hashlib.sha1(kernel + initramfs).digest()
    return padded(head, 2048) + padded(kernel, 2048) + padded(initramfs, 2048)


def build_of(boot):
    """The build that a boot image is of; None for another system, and for an image that was written in part."""
    return next((tag for tag in BUILDS if boot.startswith(boot_image(tag=tag))), None)


def make_files(folder, tag="one", kernel="", caps=False, wifi=False, **boot):
    """What image/build.sh leaves, small. `kernel`: the build that its kernel and modules come from, when it is not this
    one: `boot.img` is the same then, byte for byte."""
    folder.mkdir()
    (folder / "boot.img").write_bytes(boot_image(tag=kernel or tag, **boot))
    folders = {name: (tarfile.DIRTYPE, 0o755, 0, "") for name in
               (".", "./etc", "./usr", "./usr/lib", "./usr/lib/systemd", "./usr/lib/modules", "./usr/bin", "./dev")}
    entries = {
        **folders,
        "./etc/echoshow-version": (tarfile.REGTYPE, 0o644, 0, f"echo-show-debian {tag} for a test\nmore\n"),
        "./etc/machine-id": (tarfile.REGTYPE, 0o444, 0, "uninitialized\n"),
        "./etc/shadow": (tarfile.REGTYPE, 0o640, 42, "root:*:\n"),
        "./etc/ssl.pem": (tarfile.SYMTYPE, 0o777, 0, LONG),
        "./usr/lib/systemd/systemd": (tarfile.REGTYPE, 0o755, 0, "\x7fELF" + tag * 3000),
        "./usr/lib/modules/wlan.ko": (tarfile.REGTYPE, 0o644, 0, f"module of {kernel or tag}"),
        "./usr/bin/sudo": (tarfile.REGTYPE, 0o4755, 0, "sudo"),
        "./usr/bin/perl": (tarfile.REGTYPE, 0o755, 0, "perl"),
        "./usr/bin/perl5": (tarfile.LNKTYPE, 0o755, 0, "./usr/bin/perl"),
        "./bin": (tarfile.SYMTYPE, 0o777, 0, "usr/bin"),
        "./dev/null": (tarfile.CHRTYPE, 0o666, 0, ""),
        "./tmp": (tarfile.DIRTYPE, 0o1777, 0, ""),
        "./empty": (tarfile.REGTYPE, 0o600, 0, "")}
    if wifi:
        entries["./etc/NetworkManager/system-connections/wifi.nmconnection"] = (tarfile.REGTYPE, 0o600, 0, "[wifi]")
    with tarfile.open(folder / "rootfs.tar.gz", "w:gz", format=tarfile.PAX_FORMAT) as t:
        for name, (kind, mode, gid, body) in entries.items():
            m = tarfile.TarInfo(name)
            m.type, m.mode, m.gid, m.mtime = kind, mode, gid, 1700000000
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                m.linkname, body = body, ""
            if kind == tarfile.CHRTYPE:
                m.devmajor, m.devminor = 1, 3
            if caps and name == "./usr/bin/perl":
                m.pax_headers = {"SCHILY.xattr.security.capability": "x"}
            m.size = len(body)
            t.addfile(m, io.BytesIO(body.encode()))
    sums = [f"{inst.sha256(folder / name)}  {name}\n" for name in ("boot.img", "rootfs.tar.gz")]
    (folder / "SHA256SUMS").write_text("".join(sums) + "0" * 64 + "  rootfs.img\n")
    return folder


# --- the device, and the person in front of it ------------------------------------------------------------------------

def node(body="", mode=0o100644, uid=0, gid=0):
    return {"mode": mode, "uid": uid, "gid": gid, "dev": [0, 0], "mtime": 1600000000, "body": body}


def folder(mode=0o40755):
    return node(mode=mode)


OTHER = {"/data/media": folder(0o40770), "/data/other system": folder(),
         "/data/other system/it's a \"key\"\n-of mine": node("secret\0\xff", 0o100600, 1000, 1000),
         "/data/other system/link": node("/" + "far/" * 40 + "away", 0o120777), "/data/other system/empty": node(),
         "/data/other system/socket": node(mode=0o140755)}


def started(tag="one", name=FOLDER):
    """A Debian of ours that has been in use, put there by hand."""
    return {name: {**folder(), "ino": zlib.crc32(tag.encode())}, name + "/etc": folder(),
            name + "/etc/echoshow-version": node(f"echo-show-debian {tag} for a test\nmore\n"),
            name + "/etc/machine-id": node("0123456789abcdef\n"), name + "/usr/lib/modules": folder(),
            name + "/usr/lib/modules/wlan.ko": node(f"module of {tag}"),
            name + "/home": node("my files", 0o100600, 1000, 1000)}


FAKE = compile((HERE / "fake-echo.py").read_text(), "fake-echo.py", "exec")
POPEN, CLOCK, LOOKS_FOR = subprocess.Popen, time.monotonic, inst.looks_for


def looks_for(path, known={}):
    """The real one, asked once for each image."""
    image = hashlib.sha256(pathlib.Path(path).read_bytes()).digest()
    if image not in known:
        known[image] = LOOKS_FOR(path)
    return known[image]


class Program:
    """subprocess.Popen, with `adb` and `fastboot` run in here and not as processes: a hundred times as fast."""

    def __new__(cls, cmd, **how):
        return super().__new__(cls) if cmd[0] in ("adb", "fastboot") else POPEN(cmd, **how)

    def __init__(self, cmd, stdin=None, stdout=None, stderr=None, start_new_session=False):
        out, away = (io.TextIOWrapper(io.BytesIO(), "utf-8", write_through=True) for _ in "12")
        with mock.patch.multiple(sys, argv=cmd, stdin=types.SimpleNamespace(buffer=stdin), stdout=out,
                                 stderr=out if stderr == subprocess.STDOUT else away):
            try:
                exec(FAKE, {"__name__": "__main__"})
            except SystemExit as e:
                assert isinstance(e.code, int), e.code
                self.returncode = e.code
        self.stdout, self.looks = io.BytesIO(out.buffer.getvalue()), 0

    def communicate(self, timeout=None):
        """It takes its time: what it says comes in three parts, as with a real one."""
        self.looks += 1
        if timeout and self.looks < 3:
            said = self.stdout.getvalue()
            raise subprocess.TimeoutExpired("", timeout, said[:len(said) * self.looks // 3])
        return self.stdout.read(), None

    def kill(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class Echo:
    """The device, the folder of the copies, and the person. `real`: with processes, and a `boot` of its true size."""

    def __init__(self, home, data=None, state="off", real=False, boot=BEFORE, **settings):
        self.here, self.copies, self.output = pathlib.Path(home), pathlib.Path(home) / "copies", ""
        self.real, self.size = real, inst.BOOT_SIZE if real else 1 << 20
        (self.here / "bin").mkdir(parents=True)
        for name in ("adb", "fastboot"):
            program = (f"import sys; sys.argv[0] = '{name}'; "
                       f"exec(compile(open('{HERE}/fake-echo.py').read(), '{name}', 'exec'))")
            (self.here / "bin" / name).write_text(f"#!/bin/sh\nexec '{sys.executable}' -I -S -c \"{program}\" \"$@\"\n")
            (self.here / "bin" / name).chmod(0o755)
        with open(self.here / "boot", "wb") as f:
            f.write(boot)
            f.truncate(self.size)
        self.before = self.boot()
        self.set(**settings)
        self.data = {"/data/.": node(mode=0o40771, uid=1000, gid=1000), "/data/lost+found": folder(0o40700),
                     **(data or {})}
        self.state = state

    def set(self, **settings):
        """Other settings, and the log from the beginning."""
        (self.here / "set").write_text(json.dumps(settings))
        (self.here / "log").write_text("")

    @property
    def data(self):
        return json.loads((self.here / "data").read_text())

    @data.setter
    def data(self, tree):
        (self.here / "data").write_text(json.dumps(tree))

    @property
    def state(self):
        return (self.here / "state").read_text()

    @state.setter
    def state(self, word):
        (self.here / "state").write_text(word)

    @property
    def log(self):
        return (self.here / "log").read_text().splitlines()

    def boot(self):
        return (self.here / "boot").read_bytes()

    def under(self, name):
        return {p[len(name):]: n for p, n in self.data.items() if p == name or p.startswith(name + "/")}

    def power(self):
        """Unplugged, and plugged in again: `boot` starts the Debian in its folder, whoever that is, and it writes."""
        self.state = "off"
        if build_of(self.boot()) and FOLDER in self.data:
            self.data = {**self.data, FOLDER + "/var": node("it was started")}
            self.state = "system"

    def twin(self, home):
        """Another device in the same state."""
        e = copy.copy(self)
        shutil.copytree(self.here, home)
        e.here, e.copies = pathlib.Path(home), pathlib.Path(home) / "copies"
        return e

    def goes_together(self):
        """Do the kernel in `boot` and the modules in FOLDER come from the same build? True for another system, too."""
        if self.boot().startswith(BEFORE):
            return True
        module = self.data.get(FOLDER + "/usr/lib/modules/wlan.ko", node())["body"]
        return module == f"module of {build_of(self.boot())}"

    def environment(self):
        return {"FAKE_ECHO": str(self.here), "PATH": f"{self.here / 'bin'}{os.pathsep}{os.environ['PATH']}"}

    def person(self, _):
        """Reads the screen and does what it asks for, once for each time it asks."""
        self.naps += 1
        assert self.naps < 200, "it waits for ever:\n" + self.screen.getvalue()
        text = self.screen.getvalue()[self.read:]
        if self.state == "unnoticed":                       # whatever is done with the buttons
            if "unplug the USB cable from the computer and plug it in again" not in text:
                return
            self.state = "fastboot"
        elif "Hold volume " in text:
            key = re.findall(r"Hold volume (up|down), that button alone", text)[-1]
            self.state = {"up": "recovery", "down": "fastboot"}[key]
        else:
            return
        self.read = len(self.screen.getvalue())

    def run(self, *args, answers=("yes", "", "yes"), copies=None, files=None, keyboard=False):
        """-> the exit status. `answers`: what is typed, in order; one question more is an error. `keyboard`: standard
        input is a terminal, and it waits for Enter between steps."""
        answers = list(answers)
        self.screen, self.read, self.naps = io.StringIO(), 0, 0

        def ask(question):
            print(question)
            assert answers, "a question that nobody expects: " + question
            if answers[0] is KeyboardInterrupt:
                raise KeyboardInterrupt
            return answers.pop(0)

        args = ["--backup-dir", str(copies or self.copies), *args]
        if files != "":
            args += ["--files", str(files or self.here / "files")]
        with contextlib.redirect_stdout(self.screen), mock.patch.dict(os.environ, self.environment()), \
                mock.patch.object(sys, "stdin", types.SimpleNamespace(isatty=lambda: keyboard)), \
                mock.patch.object(inst.glob, "glob", lambda _: ["a port"] * (self.state == "system")), \
                mock.patch.object(inst, "sleep", self.person), mock.patch.object(inst, "BOOT_SIZE", self.size), \
                mock.patch.object(inst, "looks_for", looks_for), \
                mock.patch.object(inst.time, "monotonic", lambda: CLOCK() + self.naps), \
                mock.patch.object(inst.subprocess, "Popen", POPEN if self.real else Program):
            code = inst.main(args, ask)
        self.output = self.screen.getvalue()
        assert SERIAL not in self.output, "the serial number is on the screen:\n" + self.output
        self.left = answers
        return code


def same(files, have):
    """Is a folder of the device what the archive says? As the device has it, not as the installer reads it."""
    tree = {}
    with tarfile.open(files / "rootfs.tar.gz") as t:
        for m in t:
            body = m.linkname if m.issym() else t.extractfile(m).read().decode() if m.isreg() or m.islnk() else ""
            tree[os.path.normpath("/" + m.name) if m.name != "." else ""] = (m.mode, m.uid, m.gid, body)
    return tree == {name: (stat.S_IMODE(n["mode"]), n["uid"], n["gid"], n["body"]) for name, n in have.items()
                    if name != "/" + inst.MARK}


class Case(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.here = pathlib.Path(temporary.name)
        self.files = make_files(self.here / "files")
        self.devices = []

    def echo(self, *args, **settings):
        """One more device: each in a folder of its own."""
        self.device = Echo(tempfile.mkdtemp(dir=self.here), *args, **settings)
        (self.device.here / "files").symlink_to(self.files)
        self.devices.append((self.device, self.device.data))
        self.remember()
        return self.device

    def remember(self):
        self.was = self.device.data

    def tearDown(self):
        """Whatever a test does: only `boot` is flashed, what else was in /data is there as it was, and the serial
        number is nowhere."""
        for e, data in self.devices:
            for line in e.log:
                if line.startswith("flash"):
                    self.assertRegex(line, r"^flash boot /")
            for name, n in data.items():
                if not name.startswith(FOLDER):
                    self.assertEqual(e.data.get(name), n)
        for p in filter(pathlib.Path.is_file, self.here.rglob("copies*/*")):
            self.assertNotIn(SERIAL.encode(), p.read_bytes())

    def untouched(self, code, *words):
        """It stopped, said so, and nothing was written on the device."""
        self.assertEqual(code, 1, self.device.output)
        self.assertEqual(self.device.data, self.was)
        self.assertEqual(self.device.boot(), self.device.before)
        for word in words:
            self.assertIn(word, self.device.output)


class FromARelease(Case):
    """No --files: what a person does, with the line of the README."""

    def size(self, name):
        return (self.files / name).stat().st_size if (self.files / name).exists() else 0

    def github(self, tag="v0.1-rc1", without=(), spoil=None):
        """GitHub's answers, for urlopen; self.asked: what was asked."""
        self.asked = []
        names = [n for n in ("boot.img", "rootfs.tar.gz", "SHA256SUMS", "packages.txt") if n not in without]
        api = f"https://api.github.com/repos/{inst.PROJECT}/releases/"
        assets = [{"name": n, "browser_download_url": f"https://example.org/{n}", "size": self.size(n)} for n in names]
        there = {api + "tags/" + tag: json.dumps({"tag_name": tag, "assets": assets}).encode()}
        for n in names:
            if (self.files / n).exists():
                there[f"https://example.org/{n}"] = (self.files / n).read_bytes()
        if spoil:
            there[f"https://example.org/{spoil}"] += b"x"

        def urlopen(ask, timeout):
            self.asked.append(ask.full_url)
            if ask.full_url not in there:
                raise inst.urllib.error.HTTPError(ask.full_url, 404, "Not Found", {}, io.BytesIO())
            answer = io.BytesIO(there[ask.full_url])
            answer.headers = {"Content-Length": str(len(there[ask.full_url]))}
            return answer
        return mock.patch.object(inst.urllib.request, "urlopen", urlopen)

    def test_downloaded_checked_and_installed(self):
        e = self.echo(OTHER)
        with self.github():
            self.assertEqual(e.run("--release", "v0.1-rc1", files="", answers=["yes", "n", "yes"]), 0, e.output)
        self.assertTrue(same(self.files, e.under(FOLDER)))
        self.assertTrue(e.goes_together())
        self.assertIn("The system: downloaded, checksum right", e.output)
        e.state = "off"
        with self.github():                                             # a second run does not download it again
            self.assertEqual(e.run("--release", "v0.1-rc1", files="", answers=["yes", "yes"]), 0, e.output)
        self.assertEqual([x.rsplit("/")[-1] for x in self.asked], ["v0.1-rc1", "SHA256SUMS"])
        self.assertIn("The system: already here, checksum right", e.output)
        self.assertEqual(e.run("--restore", files="", answers=["", "yes"]), 0, e.output)
        self.assertEqual(e.boot(), e.before)

    def test_nothing_is_downloaded_before_enter(self):
        """At a keyboard: until the first Enter it has only asked GitHub what there is, and made no folder."""
        api = f"https://api.github.com/repos/{inst.PROJECT}/releases/tags/v0.1-rc1"
        for word, code in ("q", 1), ("no", 1), (KeyboardInterrupt, 130):
            e = self.echo(OTHER)
            before = sorted(e.here.iterdir())
            with self.subTest(word), self.github():
                self.assertEqual(e.run("--release", "v0.1-rc1", files="", answers=[word], keyboard=True), code)
                self.assertEqual((self.asked, sorted(e.here.iterdir()), e.log), ([api], before, []))
                self.assertIn("1 MB to download: Debian and its kernel, release v0.1-rc1", e.output)
                self.assertNotIn("Step 1", e.output)
        e = self.echo(OTHER)
        with self.github():                                             # stopped at the second one: the files stay
            self.assertEqual(e.run("--release", "v0.1-rc1", files="", answers=["", "q"], keyboard=True), 1, e.output)
            self.assertEqual((len(self.asked), e.log, kept(e)), (4, [], []))
            self.assertIn("What was downloaded stays in", e.output)
        with self.github():
            self.assertEqual(e.run("--release", "v0.1-rc1", files="", answers=["", "", "yes", "n", "yes"],
                                   keyboard=True), 0, e.output)
        self.assertIn("the files of release v0.1-rc1, here already", e.output)
        self.assertEqual((len(self.asked), e.left), (2, []))

    def test_who_is_not_asked_to_press_enter(self):
        """--yes, and nobody at a keyboard; --dry-run at a keyboard waits, as it downloads too."""
        for args, answers, keyboard in ((["--yes"], [], True), (["--yes"], [], False), (["--dry-run"], [], False),
                                        (["--dry-run"], ["", ""], True), (["--dry-run", "--yes"], [], True)):
            e = self.echo(OTHER)
            with self.subTest(args, keyboard=keyboard), self.github():
                self.assertEqual(e.run("--release", "v0.1-rc1", *args, files="", answers=answers, keyboard=keyboard), 0,
                                 e.output)
                self.assertEqual((e.left, len(self.asked)), ([], 4))

    def test_no_room_on_this_computer(self):
        e = self.echo(OTHER)
        with self.github(), mock.patch.object(inst.shutil, "disk_usage", lambda _: mock.Mock(free=1 << 20)):
            self.untouched(e.run("--release", "v0.1-rc1", files="", answers=[], keyboard=True), "1 MB are free")
        self.assertEqual((len(self.asked), e.copies.exists()), (1, False))

    def test_releases_that_cannot_be_used(self):
        for more, args, word in (({}, [], "release latest of"),
                                 ({"without": ["rootfs.tar.gz"]}, None, "no rootfs.tar.gz"),
                                 ({"without": ["SHA256SUMS"]}, None, "no SHA256SUMS"),
                                 ({"spoil": "boot.img"}, None, "boot.img does not match the checksum")):
            self.echo(OTHER)
            with self.subTest(word), self.github(**more):
                code = self.device.run(*(["--release", "v0.1-rc1"] if args is None else args), files="", answers=[])
                self.untouched(code, word)

    def test_adb_is_installed_when_the_person_wants_it(self):
        here, ran = [], []

        def run(cmd, *_):
            ran.append(cmd[0])
            here.extend(("adb", "fastboot"))
            return 0, ""
        for word, want in (("", ["brew"]), ("n", []), ("q", [])):
            here.clear(), ran.clear()
            with mock.patch.object(inst.shutil, "which", lambda t: t if t == "brew" or t in here else None), \
                    mock.patch.object(inst.sys, "platform", "darwin"), mock.patch.object(inst, "run", run), \
                    contextlib.redirect_stdout(io.StringIO()):
                if want:
                    inst.need_tools(lambda _, word=word: word)
                else:
                    self.assertRaises(inst.Stop, inst.need_tools, lambda _, word=word: word)
            self.assertEqual(ran, want)

    def test_the_one_line(self):
        """install.sh: it takes what install.py needs, and the lines to run again are its own."""
        env = {**os.environ, "ECHO_SHOW_FROM": HERE.parent.as_uri(), "TMPDIR": str(self.here)}
        r = subprocess.run(["/bin/sh", HERE.parent / "tools" / "install.sh", "--files", str(self.files), "--restore",
                            "--backup-dir", str(self.here / "none")], env=env, text=True, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True, check=False)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertRegex(r.stdout, "has no copy of `boot`|not found on this computer")
        self.assertEqual(list(self.here.glob("echo-show-install.*")), [])
        with mock.patch.dict(os.environ, {"ECHO_SHOW_COMMAND": "curl x | sh -s --"}):
            self.assertEqual(inst.command("--restore"), "curl x | sh -s -- --restore")


    def test_the_one_line_at_a_keyboard(self):
        """`curl | sh`: standard input is the script, and the answer comes from the terminal. q leaves no folder."""
        e = self.echo()
        env = {**os.environ, **e.environment(), "ECHO_SHOW_FROM": HERE.parent.as_uri(), "TMPDIR": str(self.here)}
        line = (f"cat {shlex.quote(str(HERE.parent / 'tools' / 'install.sh'))} | sh -s -- --files "
                f"{shlex.quote(str(self.files))} --backup-dir {shlex.quote(str(e.copies))}")
        pid, terminal = pty.fork()
        if not pid:
            os.execve("/bin/sh", ["sh", "-c", line], env)
        said, typed = b"", False
        with contextlib.suppress(OSError):                              # Linux: the terminal is gone with its programs
            while part := os.read(terminal, 4096):
                said += part
                if b"(q stops)" in said and not typed:
                    typed = bool(os.write(terminal, b"q\n"))
        os.close(terminal)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 1, said)
        self.assertIn(b"Stopped: nothing was written", said)
        self.assertNotIn(b"Step 1", said)
        self.assertEqual((e.copies.exists(), e.log, list(self.here.glob("echo-show-install.*"))), (False, [], []))


class Install(Case):
    def test_a_device_with_nothing_on_it(self):
        e = self.echo(real=True)
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)    # /data is empty: no question about it
        self.assertTrue(same(self.files, e.under(FOLDER)))
        self.assertEqual({p.split("/")[2] for p in e.data}, {".", "lost+found", "echo-show-debian"})
        self.assertTrue(e.boot().startswith((self.files / "boot.img").read_bytes()))
        self.assertEqual(kept(e), [e.before, (self.files / "boot.img").read_bytes()])
        self.assertEqual(e.state, "system")
        self.assertIn("http://10.42.0.1/", e.output)
        writes = [x for x in e.log if re.match(r"flash|shell (mv|rm|mkdir|tar|touch|ln)", x)]
        self.assertEqual(writes, [f"shell mkdir {FOLDER}.new", f"shell tar -xzp -C {FOLDER}.new",
                                  f"shell ln -sfn {LONG} {FOLDER}.new/etc/ssl.pem", f"shell mv {FOLDER}.new {FOLDER}",
                                  f"flash boot {e.here / 'files' / 'boot.img'}"])

    def test_beside_another_system_with_a_copy_of_data(self):
        e = self.echo(OTHER, real=True)
        self.assertEqual(e.run(), 0, e.output)
        made = list(e.copies.glob("data-*.tar.gz"))
        self.assertEqual(len(made), 1)
        self.assertEqual(stat.S_IMODE(made[0].stat().st_mode), 0o600)
        with tarfile.open(made[0]) as t:
            inside = {("/data/" + m.name): m for m in t}
            for name, n in OTHER.items():
                if name.endswith("socket"):
                    self.assertNotIn(name, inside)
                    continue
                m = inside[name]
                body = m.linkname if m.issym() else t.extractfile(m).read().decode("latin-1") if m.isreg() else ""
                self.assertEqual((m.mode, m.uid, m.gid, body),
                                 (stat.S_IMODE(n["mode"]), n["uid"], n["gid"], n["body"]))

    def test_every_wait_has_its_bar(self):
        """Wherever a total is known. None: the seconds, where a program does not say how far it is."""
        e, shown = self.echo({**OTHER, **started("zero"), FOLDER + ".new": folder()}), {}

        def status(msg, pct=None):
            shown.setdefault(re.sub(r"( \.\.\.|, \d+ min left).*", "", msg), []).append(pct)

        with mock.patch.object(inst, "status", status):
            self.assertEqual(e.run(), 0, e.output)
        bars = {label: seen for label, seen in shown.items() if seen != [None] * len(seen)}
        self.assertEqual(set(shown) - set(bars), {
            "TWRP is starting", "waiting for TWRP", "Taking away an unfinished copy",
            "Reading /data: the device's disk", "Reading it back: the device's disk"})
        self.assertEqual(set(bars), {
            "Checking the files", "Reading rootfs.tar.gz", "Reading `boot`", "Reading /data: names",
            "Reading /data: contents", "Copying /data to this computer", "Checking the copy of /data", "Copying Debian",
            "Reading it back: names", "Reading it back: contents", "Writing `boot`"})
        for label, seen in bars.items():
            with self.subTest(label):
                self.assertEqual(seen, sorted(seen))
                self.assertTrue(0 <= seen[0] and 0 < seen[-1] <= 100, seen)

    def test_a_bar_goes_by_the_bytes(self):
        """A line that is not whole yet does not count, and each one counts once."""
        progress = inst.by_lines(rb"^(\d+)$", lambda m: int(m[1]), 100)
        said = b"", b"1", b"10\n2", b"10\n20\n", b"10\n20\n70\n"
        self.assertEqual([progress(x) for x in said], [0, 0, 10, 30, 100])
        shown = []
        slow = "import time\nfor n in 10, 20, 70: print(n, flush=True); time.sleep(0.7)"
        with mock.patch.object(inst, "status", lambda msg, pct=None: shown.append(pct)):
            code, _ = inst.run([sys.executable, "-c", slow], label="Something", progress=inst.by_lines(
                rb"^(\d+)$", lambda m: int(m[1]), 100))
        self.assertEqual((code, shown), (0, sorted(shown)))
        self.assertTrue({10, 30} <= set(shown) and max(shown) <= 99, shown)

    def test_the_copy_of_data_is_a_choice(self):
        e = self.echo(OTHER)
        self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
        self.assertEqual(list(e.copies.glob("data-*")), [])
        e = self.echo(OTHER)
        self.assertEqual(e.run("--yes", answers=[]), 0, e.output)
        self.assertIn("is not copied: that takes --copy-data", e.output)
        e.state = "off"
        self.assertEqual(e.run("--yes", "--copy-data", answers=[]), 0, e.output)
        self.assertEqual(len(list(e.copies.glob("data-*.tar.gz"))), 1)

    def test_over_a_debian_in_use(self):
        e = self.echo({**OTHER, **started("zero")})
        self.assertEqual(e.run(), 0, e.output)
        self.assertTrue(same(self.files, e.under(FOLDER)))
        self.assertEqual(e.under(FOLDER + ".old"), {p[len(FOLDER):]: n for p, n in started("zero").items()})
        self.assertIn(FOLDER + ".old", e.output)

    def test_the_same_again(self):
        """Copied and never started: nothing is copied twice, and the copy of `boot` stays the first one."""
        e = self.echo(OTHER)
        self.assertEqual(e.run(answers=["yes", "n", "no"]), 1)
        self.assertIn("`boot` was not written: `fastboot continue` starts the system that it holds", e.output)
        self.assertEqual(e.boot(), e.before)
        e.set()
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)
        self.assertNotIn("tar", " ".join(e.log))
        e.state = "off"
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)    # `boot` is ours by now
        self.assertEqual(kept(e), [e.before, (self.files / "boot.img").read_bytes()])

    def used(self, **more):
        """Debian "one", installed and in use."""
        e = self.echo(OTHER, **more)
        self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
        e.power()
        e.mine, e.one = e.under(FOLDER), e.boot()
        self.two, self.three = (make_files(self.here / tag, tag) for tag in ("two", "three"))
        self.remember()
        return e

    def test_the_same_image_over_a_debian_in_use(self):
        """A new one. The one that was in use has the same `boot`, and --restore finds it again all the same."""
        e = self.used()
        self.assertEqual(e.run(answers=["yes", "n", "no"]), 1)
        self.assertIn("`fastboot continue` starts the system that it holds", e.output)
        self.assertNotIn("not go together", e.output)
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)
        self.assertTrue(same(self.files, e.under(FOLDER)))
        self.assertEqual(e.under(FOLDER + ".old"), e.mine)
        self.assertEqual(e.run("--restore", answers=["2", "yes"]), 0, e.output)
        self.assertEqual(e.under(FOLDER), e.mine)

    def test_over_one_with_a_kernel_of_ones_own(self):
        """The same image, but the modules in the folder are not those of its `boot`: it is another Debian by now."""
        e = self.used()
        e.data = {**e.data, FOLDER + "/usr/lib/modules/wlan.ko": node("module of mine")}
        mine = e.under(FOLDER)
        with open(e.here / "boot", "r+b") as f:
            f.write(boot_image(tag="mine"))
        self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
        self.assertEqual((e.under(FOLDER + ".old"), e.goes_together()), (mine, True))
        self.assertIn(boot_image(tag="mine"), [image[:len(boot_image())] for image in kept(e)])
        self.assertIn("a kernel of your own?", e.output)                # --restore would stop: it is not promised
        self.assertNotIn("--restore", e.output.split("The last question")[1])

    def test_over_one_in_a_folder_with_another_name(self):
        """It is not touched, and to go back `boot` is enough."""
        e = self.echo({**OTHER, **started("zero", "/data/debian")}, boot=boot_image("debian", tag="zero"))
        mine, boot = e.under("/data/debian"), e.boot()
        self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
        self.assertNotIn("a kernel of your own?", e.output)
        self.assertEqual(e.run("--restore", answers=["", "yes"]), 0, e.output)
        self.assertEqual((e.under("/data/debian"), e.boot()), (mine, boot))

    def test_two_builds_of_one_commit_are_told_apart(self):
        says = "7\n\nsum\necho-show-debian v1-dirty for X\nDebian 13\n9 packages, built on 2026-12-25 "
        for hour in ("10:00:00", "11:00:00"):
            self.assertEqual(inst.image_of(says + hour + " UTC"),
                             "echo-show-debian v1-dirty for X, built on 2026-12-25 " + hour)

    def test_over_one_that_was_put_there_by_hand(self):
        for tag in ("one", "zero"):                                     # the same image, and another
            e = self.echo({**OTHER, **started(tag)}, boot=boot_image(tag=tag))
            mine = e.under(FOLDER)
            self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
            self.assertEqual((e.under(FOLDER + ".old"), e.goes_together()), (mine, True))
            self.assertEqual(e.run("--restore", answers=["", "yes"]), 0, e.output)
            self.assertEqual((e.under(FOLDER), e.goes_together()), (mine, True))
            three = make_files(self.here / f"three after {tag}", "three")
            self.assertEqual(e.run(files=three, answers=[]), 1)         # a copy says that `boot` is of the first one
            self.assertIn("Only if you want nothing", e.output)

    def test_started_before_its_boot(self):
        """Stopped before `boot`, and then the power goes: the old kernel starts with the new files. Only `boot` is
        missing, and nothing on the screen may send anybody to delete what is in .old: that was the one in use."""
        e = self.used()
        self.assertEqual(e.run(files=self.two, answers=["yes", "n", "no"]), 1)
        self.assertIn("Until `boot` is written", e.output)
        self.assertIn(f"does not go together with the Debian that is in {FOLDER} now", e.output)
        self.assertNotIn("or by hand", e.output)
        e.power()
        self.assertFalse(e.goes_together())
        now = e.data
        self.assertEqual(e.run(files=self.three, answers=[]), 1)
        self.assertIn("the second one is the one in use", e.output)
        self.assertIn("--restore", e.output)
        self.assertNotIn("rm -rf", e.output)
        self.assertEqual((e.data, e.boot()), (now, e.one))
        self.assertEqual(e.run(files=self.three, answers=[], copies=self.here / "others"), 1)
        self.assertIn("the second one is the one in use", e.output)     # also where there are no copies
        self.assertNotIn("rm -rf", e.output)
        there = e.twin(self.here / "back")
        self.assertEqual(there.run("--restore", answers=["2", "yes"]), 0, there.output)
        self.assertEqual((there.under(FOLDER), there.boot()), (e.mine, e.one))
        self.assertEqual(e.run(files=self.two, answers=["yes", "yes"]), 0, e.output)
        self.assertEqual(e.data, now)
        self.assertTrue(e.goes_together())

    def test_a_boot_written_in_part(self):
        """The same, and then the power goes while `boot` is written: what it holds is no copy of anything."""
        e = self.used()
        self.assertEqual(e.run(files=self.two, answers=["yes", "n", "no"]), 1)
        e.power()
        there = e.twin(self.here / "there")
        there.set()
        self.assertEqual(there.run(files=self.two, answers=["yes", "yes"]), 0, there.output)
        e.set(cut=[x[:5] for x in there.log].index("flash") + 1)
        self.assertEqual(e.run(files=self.two, answers=["yes", "yes"]), 1)
        self.assertIsNone(build_of(e.boot()))
        copies = kept(e)
        self.assertEqual(e.run(files=self.three, answers=[]), 1)
        self.assertIn("the second one is the one in use", e.output)
        self.assertNotIn("rm -rf", e.output)
        e.set()
        self.assertEqual(e.run(files=self.two, answers=["yes", "no"]), 1)
        self.assertIn(f"does not go together with the Debian that is in {FOLDER} now", e.output)
        self.assertEqual(e.run(files=self.two, answers=["yes", "yes"]), 0, e.output)
        self.assertEqual((kept(e), e.goes_together()), (copies, True))

    def test_after_another_system(self):
        """--restore went back to the system of before; the same image again finds the Debian there, with its files."""
        e = self.used()
        self.assertEqual(e.run("--restore", answers=["", "yes"]), 0, e.output)
        self.assertEqual(e.boot(), e.before)
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)
        self.assertEqual((e.data, e.boot()), (self.was, e.one))

    def test_a_third_one_has_no_place(self):
        """The two that are there stay, and what is said of the second one is the truth."""
        e = self.used()
        self.assertEqual(e.run(files=self.two, answers=["yes", "n", "yes"]), 0, e.output)
        e.power()
        now = e.data, e.boot()
        for files, finished in ((self.three, False), (self.two, True)):
            self.assertEqual(e.run(files=files, answers=[]), 1)
            for words in (f"{FOLDER}: echo-show-debian two", f"{FOLDER}.old: echo-show-debian one", "--restore",
                          "Only if you want nothing", f"adb shell rm -rf {FOLDER}.old"):
                self.assertIn(words, e.output)
            self.assertEqual("nothing is left to do" in e.output, finished)
            self.assertEqual((e.data, e.boot()), now)
        self.assertEqual(e.run("--restore", answers=["1", "yes"]), 0, e.output)
        self.assertEqual(e.run(files=self.three, answers=[]), 1)
        self.assertIn("Only if you want nothing", e.output)             # neither of them is in use
        e = self.echo({**OTHER, **started("zero"), **started("older", FOLDER + ".old")})
        self.untouched(e.run(answers=[]), "Nothing says that `boot` is of the first one", "docs/install.md")
        for words in ("--restore", "rm -rf"):                           # it does not know the one, nor which is in use
            self.assertNotIn(words, e.output)

    def test_another_folder_for_the_copies(self):
        """The Debian that is there already is known in that folder too, and can be put back from there."""
        e = self.echo(OTHER)
        self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
        e.copies = self.here / "copies too"
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)
        self.assertIn("what was there before it is not in this folder", e.output)
        self.assertEqual(kept(e), [(self.files / "boot.img").read_bytes()])
        self.assertEqual(e.run("--restore", answers=["yes"]), 0, e.output)

    def test_a_copy_that_is_cut(self):
        """The disk of the computer is full at each of the files in turn: none of them passes for a copy."""
        rename = os.rename
        for n in range(1, 9):                                           # `device`, and three for each of the two copies
            e, names = self.echo(OTHER), []

            def full(old, new, n=n, names=names):
                names.append(new)
                if len(names) == n:
                    raise OSError(28, "No space left on device")
                rename(old, new)

            with mock.patch.object(inst.os, "rename", full):
                self.assertEqual(e.run(answers=["yes", "n", "yes"]), int(n < 8), e.output)
            for path in inst.copies(str(e.copies)):
                inst.contents(path)
            if n < 8:
                self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
            self.assertEqual(kept(e), [e.before, (self.files / "boot.img").read_bytes()])

    def test_only_a_typed_yes(self):
        e = self.echo(OTHER)
        self.untouched(e.run(answers=["", "y", "no"]), "nothing was written")
        self.assertFalse(e.copies.exists())
        self.assertEqual(e.run(answers=["yes", "n", "", "ok", "no"]), 1)
        self.assertEqual((e.boot(), e.left), (e.before, []))

    def test_ctrl_c_at_a_question(self):
        e = self.echo(OTHER)
        self.assertEqual(e.run(answers=[KeyboardInterrupt]), 130)
        self.assertEqual((e.data, e.boot()), (self.was, e.before))
        for answers in (["yes", KeyboardInterrupt], ["yes", "n", KeyboardInterrupt]):
            self.assertEqual(e.run(answers=answers), 130)
            self.assertEqual(e.boot(), e.before)
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)

    def test_dry_run_writes_nothing(self):
        for data in (OTHER, {**OTHER, FOLDER + ".new": folder()}, {**OTHER, **started("zero")}):
            e = self.echo(data)
            self.assertEqual(e.run("--dry-run", answers=[]), 0, e.output)
            self.assertEqual((e.data, e.boot(), e.copies.exists(), e.state), (self.was, e.before, False, "recovery"))
            self.assertIn("nothing was written", e.output)

    def test_an_image_of_ones_own(self):
        e = self.echo()
        files = make_files(self.here / "mine", caps=True, wifi=True)
        self.assertEqual(e.run(files=files, answers=["yes", "yes"]), 0, e.output)
        self.assertIn("cannot keep the capabilities of usr/bin/perl", e.output)
        self.assertIn("It joins the Wi-Fi network", e.output)

    def test_what_the_restart_can_do(self):
        for restart, words in (("unnoticed", "The USB cable, not the power"),
                               ("recovery", "The device is in TWRP, and fastboot is needed now"),
                               ("system", "If the screen shows something else:")):
            e = self.echo(restart=restart)
            self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)
            self.assertIn(words, e.output)

    def test_what_it_can_begin_with(self):
        for state, words in (("off", "No device on the USB cable yet"),
                             ("fastboot", "The device is in fastboot, and TWRP is needed now"),
                             ("system", "a Debian may be running on the device")):
            e = self.echo(state=state)
            self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)
            self.assertIn(words, e.output)

    def test_data_under_another_name(self):
        e = self.echo(mount="/dev/block/platform/bootdevice/by-name/userdata /data ext4 rw,noatime 0 0")
        self.assertEqual(e.run(answers=["yes", "yes"]), 0, e.output)

    def test_a_computer_that_does_not_notice(self):
        """The screen says FASTBOOT, and there is not a word on the cable: after a minute it says what to do."""
        e = self.used()
        e.state = "unnoticed"
        self.assertEqual(e.run("--restore", answers=["", "yes"]), 0, e.output)
        self.assertEqual(e.boot(), e.before)

    def test_the_command_that_it_prints(self):
        """Word for word, and in another folder than the one where the script was started."""
        e = self.echo(OTHER)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(e.here)
        with mock.patch.object(sys, "argv", [os.path.relpath(HERE.parent / "tools" / "install.py")]):
            self.assertEqual(e.run(answers=["yes", "n", "no"], copies="copies of mine"), 1)
        line = re.search("To go back: (.*)", e.output)[1]
        p = subprocess.run(line, shell=True, cwd=e.here / "copies of mine", input="q\n", capture_output=True, text=True,
                           env={**os.environ, **e.environment()})
        self.assertIn("The boot images there are", p.stdout, p.stderr)
        self.assertIn("Stopped: nothing was written", p.stdout, p.stderr)

    def test_what_a_full_disk_leaves(self):
        """Half a copy of /data, with its passwords: it goes away, and before anybody counts the free space."""
        e = self.echo(OTHER)
        for wanted in ("", "n"):
            e.copies.mkdir(exist_ok=True)
            (e.copies / "data.part").write_bytes(bytes(1000))

            def free(_):
                return mock.Mock(free=(65 << 20) - sum(1 << 20 for _ in e.copies.glob("data.part")))

            with mock.patch.object(inst.shutil, "disk_usage", free):
                self.assertEqual(e.run(answers=["yes", wanted, "no"]), 1)
            self.assertIn("`boot` was not written", e.output)
            self.assertEqual(list(e.copies.glob("*.part")), [])
            e.data, e.state = self.was, "off"


class Refused(Case):
    def test_the_files(self):
        e = self.echo(OTHER)
        good = {p.name: p.read_bytes() for p in self.files.iterdir()}

        def broken(name, data, sums=False):
            for n, d in good.items():
                (self.files / n).write_bytes(d)
            (self.files / name).write_bytes(data)
            if sums:
                old, new = (hashlib.sha256(x).hexdigest().encode() for x in (good[name], data))
                (self.files / "SHA256SUMS").write_bytes(good["SHA256SUMS"].replace(old, new))

        for name in ("boot.img", "rootfs.tar.gz"):
            broken(name, good[name][:-1] + b"?")
            self.untouched(e.run(answers=[]), "is not the file that")
        broken("boot.img", good["boot.img"].replace(b"64S3,32N2,64N2", b"64S3,32N2,32N2"), True)
        self.untouched(e.run(answers=[]), "the bootloader would not start")
        for name in ("", "a;reboot", "x.old", "../system"):
            broken("boot.img", boot_image(folder=repr(name)), True)
            self.untouched(e.run(answers=[]), "ROOT_DIR=echo-show-debian")
        broken("rootfs.tar.gz", good["rootfs.tar.gz"][:-300], True)
        self.untouched(e.run(answers=[]), "cannot be used")
        for name in ("../../boot", "/etc/x"):
            out = io.BytesIO()
            with tarfile.open(fileobj=out, mode="w:gz") as t:
                t.addfile(tarfile.TarInfo(name))
            broken("rootfs.tar.gz", out.getvalue(), True)
            self.untouched(e.run(answers=[]), "outside its folder")
        (self.files / "SHA256SUMS").unlink()
        self.untouched(e.run(answers=[]), "has no SHA256SUMS")
        self.assertEqual(e.log, [])                                     # the device was not even asked

    def test_another_device(self):
        for settings, words in (({"model": "cronos"}, "not an Echo Show 5 of the 1st generation"),
                                ({"uid": 2000}, "adb is not root"),
                                ({"others": ["1234567890\tdevice"]}, "leave only the Echo Show 5")):
            e = self.echo(OTHER, **settings)
            self.untouched(e.run(answers=[]), words)
            self.assertFalse(e.copies.exists())

    def test_fastboot_of_another_device_or_unlock(self):
        for settings, words in (({"product": "CRONOS"}, "not CHECKERS"), ({"kaeru": ""}, "kaeru does not answer"),
                                ({"later": "ANOTHER0ONE00000"}, "another device than the one that was in TWRP")):
            e = self.echo(OTHER, **settings)
            self.assertEqual(e.run(answers=["yes", "n"]), 1)
            self.assertIn(words, e.output)
            self.assertEqual(e.boot(), e.before)
            self.assertNotIn("flash", " ".join(e.log))

    def test_data_that_cannot_hold_it(self):
        for mount, words, repair in (("", "TWRP could not open it", True),
                                     ("/dev/block/dm-0 /data ext4 rw 0 0", "It is encrypted (/dev/block/dm-0)", False),
                                     ("/dev/block/mmcblk0p16 /data f2fs rw 0 0", "f2fs, not ext4", False),
                                     ("/dev/block/mmcblk0p16 /data ext4 ro,noatime 0 0", "can only read it", True)):
            e = self.echo(OTHER, mount=mount)
            self.untouched(e.run(answers=[]), words, "Wipe, Format Data")
            self.assertFalse(e.copies.exists())
            before = e.output.partition("has to be formatted")[0]       # a damaged one may hold the system in use
            self.assertEqual("Repair File System" in before, repair)

    def test_no_room(self):
        e = self.echo(OTHER, size=200 << 20)
        self.untouched(e.run(answers=[]), "Debian needs")
        e.set()
        with mock.patch.object(inst.shutil, "disk_usage", return_value=mock.Mock(free=1 << 20)):
            self.untouched(e.run(answers=["yes", ""]), "Make room")

    def test_room_for_debian_and_not_for_alfred(self):
        for size, said in (600 << 20, True), (3 << 30, False):
            e = self.echo(OTHER, size=size)
            self.assertEqual(e.run("--dry-run", answers=[]), 0, e.output)
            self.assertEqual("Alfred may not" in e.output, said, e.output)

    def test_the_folder_of_another_device(self):
        e = self.echo(OTHER)
        self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
        kept = {p.name: p.read_bytes() for p in e.copies.iterdir()}
        other = self.echo(OTHER, serial="ANOTHER0ONE00000")
        self.untouched(other.run(copies=e.copies, answers=[]), "of another Echo Show 5")
        for n in "12":                                                  # of another system, and of a Debian
            self.untouched(other.run("--restore", copies=e.copies, answers=[n]), "of another Echo Show 5")
        self.assertEqual({p.name: p.read_bytes() for p in e.copies.iterdir()}, kept)
        (e.copies / inst.DEVICE).unlink()                               # and when nothing says whose they are
        self.untouched(other.run(copies=e.copies, answers=[]), "nothing says of which device")

    def test_a_folder_that_is_not_ours(self):
        for name, words in ((FOLDER + ".new", "did not make it"), (FOLDER, "not a system of this project")):
            e = self.echo({**OTHER, name: folder(), name + "/mine": node("mine")})
            self.untouched(e.run(answers=[]), words)

    def test_what_appears_after_the_look(self):
        """The line that renames looks again by itself: nothing goes over a folder, or into it."""
        files = inst.check_files(str(self.files))
        for name, names in ((FOLDER, set()), (FOLDER + ".old", {"echo-show-debian"})):
            e = self.echo({**OTHER, **started("zero"), name + "/mine": node("mine"), name: folder()}, state="recovery")
            e.copies.mkdir()
            with mock.patch.dict(os.environ, e.environment()), self.assertRaises(inst.Stop), \
                    contextlib.redirect_stdout(io.StringIO()):
                inst.put_debian(inst.Twrp(SERIAL), files, inst.Data(names, 0, 1 << 30), str(e.copies))
            self.assertEqual({p: n for p, n in e.data.items() if not p.startswith(FOLDER + ".new")}, self.was)

    def test_an_adb_that_says_nothing(self):
        """As that of Debian and Ubuntu, when the connection drops: it ends well, and that is no answer."""
        with mock.patch.object(inst, "run", return_value=(0, "")), mock.patch.object(inst, "sleep"):
            self.assertFalse(inst.Twrp(SERIAL).ready())
            self.assertRaises(inst.Stop, inst.Twrp(SERIAL).sh, "true")

    def test_what_arrives_wrong(self):
        e = self.echo(OTHER, wrong="by-name/boot")                      # on its way to the computer
        self.untouched(e.run(answers=[]), "is not what the device has")
        self.assertFalse(e.copies.exists())
        e.set(wrong="-of mine")                                         # a file of /data
        self.untouched(e.run(answers=["yes", ""]), "the copy of /data is not what the device has")
        self.assertEqual(list(e.copies.glob("data*")), [])
        e.set(wrong="systemd/systemd")                                  # and Debian, on its way to the device
        self.assertEqual(e.run(answers=["yes", "n"]), 1)
        self.assertIn("1 files are not on the device as they should be (usr/lib/systemd/systemd)", e.output)
        self.assertNotIn(FOLDER, e.data)
        self.assertEqual((e.boot(), kept(e)), (e.before, [e.before]))

    def test_a_new_build_meanwhile(self):
        """What is written, and what is kept, goes with the Debian that was copied, also when a build ends meanwhile."""
        e, copy_boot = self.echo(OTHER), inst.keep

        def keep(*args):
            (self.files / "boot.img").write_bytes(boot_image(tag="newer"))
            return copy_boot(*args)

        with mock.patch.object(inst, "keep", keep):
            self.assertEqual(e.run(answers=["yes", "n", "yes"]), 1)
        self.assertIn("a new build ended meanwhile", e.output)
        self.assertEqual((e.boot(), kept(e)), (e.before, [e.before, boot_image()]))

    def test_a_boot_that_could_not_be_put_back(self):
        e = self.echo(OTHER)
        with open(e.here / "boot", "r+b") as f:
            f.write(b"another ")
        e.before = e.boot()
        self.untouched(e.run(answers=[]), "could not put a copy of it back")

    def test_a_damaged_copy(self):
        e = self.echo(OTHER)
        self.assertEqual(e.run(answers=["yes", "n", "no"]), 1)
        with open(e.copies / "boot-before.img", "r+b") as f:
            f.write(b"ANDROID?")
        self.remember()
        self.untouched(e.run(answers=[]), "is not what was kept there any more")
        self.untouched(e.run("--restore", answers=[""]), "is not what was kept there any more")
        (e.copies / "boot-before.img.sha256").unlink()
        self.untouched(e.run("--restore", answers=[""]), "nothing says that it is whole")
        self.assertEqual(e.run("--restore", answers=["2", "yes"]), 0, e.output)     # the other one is

    def test_a_flash_that_fails(self):
        for word in ("FAILED", ""):
            e = self.echo(OTHER, flash=word)
            self.assertEqual(e.run(answers=["yes", "n", "yes"]), 1)
            self.assertIn("does not say that `boot` is written", e.output)
            self.assertEqual(e.state, "fastboot")                       # left there, not started

    def test_no_adb(self):
        e = self.echo()
        with mock.patch.object(inst.shutil, "which", return_value=None):
            self.untouched(e.run(answers=[]), "adb and fastboot not found")


def kept(e):
    """The boot images among the copies, the first one first."""
    return [pathlib.Path(path).read_bytes() for path in inst.copies(str(e.copies))]


def two_builds(home):
    """A device with another system, and two Debians of ours that have both been in use: "one", in .old by now, and
    "two". Its copies: 1 is of the other system, 2 of "one", 3 of "two"."""
    e = Echo(home / "device", OTHER)
    e.files = {tag: make_files(home / tag, tag) for tag in ("one", "two", "three")}
    for tag in ("one", "two"):
        assert e.run(files=e.files[tag], answers=["yes", "n", "yes"]) == 0, e.output
        e.data = {**e.data, FOLDER + "/home": node(f"files of {tag}")}
    e.debians = {"2": e.under(FOLDER + ".old"), "3": e.under(FOLDER)}
    return e


class Restore(Case):
    def setUp(self):
        super().setUp()
        self.device = e = two_builds(self.here)
        self.devices.append((e, e.data))
        self.remember()

    def right(self, e, n):
        """Does it hold what copy n is about: `boot`, the Debian of the same build in FOLDER, and the other in .old?"""
        self.assertTrue(e.boot().startswith(kept(e)[int(n) - 1]))
        self.assertTrue(e.goes_together())
        if n in e.debians:
            other = {"2": "3", "3": "2"}[n]
            self.assertEqual((e.under(FOLDER), e.under(FOLDER + ".old")), (e.debians[n], e.debians[other]))
        self.assertEqual((e.under(FOLDER + ".swap"), e.state), ({}, "system"))

    def test_the_system_of_before(self):
        e = self.echo(OTHER, real=True)
        self.assertEqual(e.run("--restore", answers=[]), 1)
        self.assertIn("has no copy of `boot`", e.output)
        self.assertEqual(e.run(answers=["yes", "n", "yes"]), 0, e.output)
        self.assertEqual(e.run("--restore", "--dry-run", answers=[""]), 0, e.output)
        self.assertNotEqual(e.boot(), e.before)
        self.assertEqual(e.run("--restore", answers=["", "no"]), 1)
        self.assertNotEqual(e.boot(), e.before)
        self.assertEqual(e.run("--restore", answers=["", "yes"]), 0, e.output)
        self.assertEqual((e.boot(), e.state), (e.before, "system"))
        self.assertTrue(same(self.files, e.under(FOLDER)))              # nothing is taken away

    def test_each_of_them(self):
        """The number is all that is asked for: the Debian that goes with that `boot` takes its place by itself."""
        e = self.device
        for n in "2", "2", "3", "1", "3", "1", "2", "3":
            moves = n != "1" and e.under(FOLDER) != e.debians[n]
            self.assertEqual(e.run("--restore", answers=[n, "yes"]), 0, e.output)
            self.right(e, n)
            self.assertEqual("Until `boot` is written" in e.output, moves)
        for words in ("another system", "echo-show-debian one for a test", "echo-show-debian two for a test"):
            self.assertIn(words, e.output)
        self.assertEqual(len(kept(e)), 3)

    def test_nothing_before_the_yes(self):
        e = self.device
        was = e.data, e.boot()
        self.assertEqual(e.run("--restore", answers=["2", "", "no"]), 1)
        self.assertEqual((e.data, e.boot()), was)
        self.assertEqual(e.run("--restore", "--dry-run", answers=["2"]), 0, e.output)
        self.assertEqual((e.data, e.boot()), was)
        self.assertIn(f"{FOLDER}.old becomes {FOLDER}", e.output)
        self.assertEqual(e.run("--restore", answers=["q"]), 1)
        self.assertEqual(e.run("--restore", "--yes", answers=[]), 0, e.output)
        self.assertEqual((e.data, e.boot()), (was[0], e.before))        # the first one

    def test_builds_with_the_same_kernel(self):
        """The same `boot`, byte for byte: which of the two Debians was meant is known all the same."""
        e = self.echo(OTHER)
        twin = make_files(self.here / "twin", "twin", kernel="one")
        self.assertEqual((twin / "boot.img").read_bytes(), (self.files / "boot.img").read_bytes())
        for files in (self.files, twin):
            self.assertEqual(e.run(files=files, answers=["yes", "n", "yes"]), 0, e.output)
        for n, files, other in ("2", self.files, twin), ("3", twin, self.files):
            self.assertEqual(e.run("--restore", answers=[n, "yes"]), 0, e.output)
            self.assertTrue(same(files, e.under(FOLDER)) and same(other, e.under(FOLDER + ".old")))

    def test_its_debian_is_not_there(self):
        """Deleted, or with other kernel modules, or nobody knows which it is: it stops, and says so."""
        e = self.device

        def deleted(e):
            e.data = {p: n for p, n in e.data.items() if not p.startswith(FOLDER + ".old")}

        def changed(e):
            e.data = {**e.data, FOLDER + ".old/usr/lib/modules/wlan.ko": node("module of mine")}

        def unknown(e):
            (e.copies / "boot-before-2.img.debian").unlink()

        for how, words in ((deleted, "is not there any more"), (changed, "or has other kernel modules now"),
                           (unknown, "nothing says which Debian")):
            there = e.twin(self.here / how.__name__)
            how(there)
            was = there.data, there.boot()
            self.assertEqual(there.run("--restore", answers=["2"]), 1)
            self.assertIn(words, there.output)
            self.assertEqual((there.data, there.boot()), was)
            self.assertEqual(there.run("--restore", answers=["3", "yes"]), 0, there.output)
            self.assertTrue(there.goes_together())

    def test_a_copy_keeps_its_debian(self):
        """Stopped before `boot`; the power goes; the one in use is deleted, against all advice; a third one comes. The
        copy of the first `boot` is still that of the Debian that is gone, not of the one that it started by mistake."""
        files, e = self.device.files, self.echo(OTHER)
        for tag, last in ("one", "yes"), ("two", "no"):
            self.assertEqual(e.run(files=files[tag], answers=["yes", "n", last]), int(last == "no"))
        e.power()
        e.data = {p: n for p, n in e.data.items() if not p.startswith(FOLDER + ".old")}
        there = e.twin(self.here / "there")
        self.assertEqual(e.run(files=files["three"], answers=["yes", "n", "yes"]), 0, e.output)
        was = e.data, e.boot()
        self.assertEqual(e.run("--restore", answers=["2"]), 1, e.output)
        self.assertEqual((e.data, e.boot()), was)
        self.assertEqual(e.run("--restore", answers=["3", "yes"]), 0, e.output)
        self.assertTrue(e.goes_together())
        there.copies = self.here / "copies too"                         # and where nothing is known of the two
        self.assertEqual(there.run(files=files["three"], answers=["yes", "n", "yes"]), 0, there.output)
        self.assertEqual(there.run("--restore", answers=["1"]), 1, there.output)
        self.assertIn("nothing says which Debian", there.output)

    def test_an_exchange_left_half_way(self):
        """At each of its renames, and then with either of the two; `install` leaves it alone."""
        for moved in ([("", ".swap")], [("", ".swap"), (".old", "")], [("", None)]):
            data = dict(self.was)
            for old, new in moved:
                for p in [p for p in data if p == FOLDER + old or p.startswith(FOLDER + old + "/")]:
                    n = data.pop(p)
                    if new is not None:
                        data[FOLDER + new + p[len(FOLDER + old):]] = n
            for n in "123":
                e = self.device.twin(tempfile.mkdtemp(dir=self.here) + "/device")
                e.data = data
                if moved[0][1]:
                    self.assertEqual(e.run(files=e.files["three"], answers=[]), 1)
                    self.assertIn("was left half way", e.output)
                    self.assertEqual(e.data, data)
                    self.assertEqual(e.run("--restore", answers=[n, "yes"]), 0, e.output)
                    if n != "1":
                        self.right(e, n)
                else:                                                   # an install cut between its own two renames
                    self.assertEqual(e.run("--restore", answers=[n, "yes"][:2 - (n == "3")]), int(n == "3"), e.output)
                self.assertTrue(e.goes_together() or n == "3")


    def test_three_names_that_are_taken(self):
        """That is not of this script: nothing goes into a folder that is there."""
        e = self.device
        e.data = {**e.data, FOLDER + ".swap": folder(), FOLDER + ".swap/mine": node("mine")}
        was = e.data, e.boot()
        for n in "23":
            self.assertEqual(e.run("--restore", answers=[n, "yes"]), 1)
            self.assertEqual((e.data, e.boot()), was)


# --- cut off at every command -----------------------------------------------------------------------------------------

def wrong(e, code, debians):
    """What no run may leave or say, however it ends."""
    found, there = [], [e.under(FOLDER + name) for name in ("", ".old", ".swap")]
    for tree in there:
        tree.pop("/var", None)                              # it was started
    if any(mine not in there for mine in debians):
        found.append("a Debian that was in use is not there, or not whole")
    if any(e.data.get(p) != x for p, x in OTHER.items()):
        found.append("something else in /data is not as it was")
    if e.boot() != e.before and e.before not in kept(e):
        found.append("`boot` was written without a copy of it")
    if any(image != e.before and not build_of(image) for image in kept(e)):
        found.append("a copy is of an image that was written in part")
    if code == 0 and not e.goes_together():
        found.append("Done, with a kernel and a Debian of two builds")
    if code and not re.search("Stopped: |Interrupted", e.output):
        found.append("it does not say that it stopped")
    if "rm -rf" in e.output and not e.goes_together():
        found.append("it speaks of deleting the Debian in use")
    return [f"{x}\n{e.output}" for x in found]


def install_cut(n, closed, power):
    """An install over a Debian in use, beside another system and what an earlier run left, cut in the middle of its
    command number n, the power too if `power`; then run again, and then the way back. -> what is wrong with it; None
    when the install has no command number n."""
    with tempfile.TemporaryDirectory() as home:
        home = pathlib.Path(home)
        new, files, three = FOLDER + ".new", make_files(home / "files"), make_files(home / "three", "three")
        left = {new: {**folder(), "ino": 12}, f"{new}/{inst.MARK}": node(), new + "/bin": node("usr/bin", 0o120777),
                new + "/etc": folder(), new + "/etc/shadow": node("half of it")}
        e = Echo(home / "device", {**OTHER, **started("zero"), **left}, boot=boot_image(tag="zero"), cut=n,
                 closed=closed)
        mine = {p[len(FOLDER):]: x for p, x in started("zero").items()}
        first = e.run(files=files)
        if len(e.log) < n:
            return None if first == 0 else f"{n}: without a cut it ends with {first}\n{e.output}"
        where = f"cut in the middle of {n}, {e.log[n - 1]}, adb {closed}, power {power}"
        found = wrong(e, first, [mine])
        now = e.under(FOLDER)
        if now and now != mine and not same(files, now):
            found.append("a Debian that is not whole has the name of a whole one")
        if power:
            e.power()
        e.set()
        other = e.twin(home / "other")                      # and what is said when another image comes instead
        found += wrong(other, other.run(files=three, answers=["no"]), [mine])
        code = e.run(files=files, answers=["yes"] * 3)
        found += wrong(e, code, [mine])
        if e.state == "recovery" and "nothing is left to do" in e.output:   # it was cut after `boot`, and has started
            code = 0
        if code or not e.goes_together() or not same(files, {p: x for p, x in e.under(FOLDER).items() if p != "/var"}):
            found.append(f"run again it ends with {code}\n{e.output}")
        if e.under(FOLDER + ".old") not in (mine, {**mine, "/var": node("it was started")}) or e.under(new):
            found.append("run again it does not leave the two Debians as they should be")
        code = e.run("--restore", answers=["1", "yes"])
        found += wrong(e, code, [mine])
        if code or e.boot() != e.before or e.data[FOLDER + "/home"] != mine["/home"]:
            found.append(f"the way back ends with {code}\n{e.output}")
        return [where] + found if found else []


def restore_cut(device, to, n, closed, power, then):
    """The way back with the copy number `to`, cut in the same way; then something else is done. -> as above"""
    with tempfile.TemporaryDirectory() as home:
        e = device.twin(pathlib.Path(home) / "device")
        e.set(cut=n, closed=closed)
        debians = list(e.debians.values())
        first = e.run("--restore", answers=[to, "yes"])
        if len(e.log) < n:
            return None if first == 0 else f"{n}: without a cut it ends with {first}\n{e.output}"
        where = f"back to {to}, cut in the middle of {n}, {e.log[n - 1]}, adb {closed}, power {power}, then {then}"
        found = wrong(e, first, debians)
        if power:
            e.power()
        e.set()
        if then not in "123":                               # an install finds two of them, and leaves them as they are
            was = e.data, e.boot()
            code = e.run(files=e.files[then], answers=[])
            found += wrong(e, code, debians)
            if code != 1 or (e.data, e.boot()) != was:
                found.append(f"the install ends with {code}\n{e.output}")
        code = e.run("--restore", answers=[then if then in "123" else "2", "yes"])
        found += wrong(e, code, debians)
        if code or not e.boot().startswith(kept(e)[int(then) - 1 if then in "123" else 1]):
            found.append(f"run again it ends with {code}\n{e.output}")
        return [where] + found if found else []


class Interrupted(Case):
    def cuts(self, function, cases, least):
        with concurrent.futures.ProcessPoolExecutor() as pool:
            results = list(pool.map(function, *zip(*cases), chunksize=8))
        cut = [r for r in results if r is not None]
        self.assertGreater(len(cut), least)
        self.assertLess(len(cut), len(results))             # the last ones ran to the end
        self.assertEqual([r for r in cut if r], [])

    def test_an_install(self):
        self.cuts(install_cut, [(n, *how) for n in range(1, 130) for how in ((255, False), (0, True))], 150)

    def test_the_way_back(self):
        e = two_builds(self.here)
        self.cuts(restore_cut, [(e, "2", n, *(((255, False), (0, True))[n % 2 ^ i % 2]), then) for n in range(1, 70)
                                for i, then in enumerate(("2", "3", "1", "two", "three"))], 150)
        self.cuts(restore_cut, [(e, "1", n, 255, True, then) for n in range(1, 4) for then in "123"], 5)


if __name__ == "__main__":
    unittest.main()
