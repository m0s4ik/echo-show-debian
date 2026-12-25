#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""An unlocked Echo Show 5 for tests/test_install.py. Started as `adb` or as `fastboot` it answers as they do with the
real device: TWRP 3.7, whose tools are those of toybox 0.7.6, and kaeru 2.0. The device is the folder FAKE_ECHO:

  state     what answers on the cable: recovery, fastboot, system, off, or unnoticed (in fastboot, and the computer does
            not know until its cable is plugged in again)
  boot      the partition
  data      what is in /data, as JSON: {path: {mode, uid, gid, dev, mtime, body}}; body in latin-1, or where a link
            goes. The folders that are asked for their inode have an `ino` too
  set       settings, as JSON: see SETTINGS
  log       one line for each command

Its shell knows what the installer uses and nothing else: another command is an error, and has to be tried in TWRP
first.
"""
import hashlib
import json
import os
import posixpath
import re
import shlex
import stat
import sys
import tarfile

SETTINGS = {
    "serial": "FAKE0SERIAL0NUMB", "others": [],             # other devices on the cable, as lines of `adb devices`
    "later": "",                # another device, which is there in fastboot instead of this one
    "model": "checkers", "product": "CHECKERS", "kaeru": "kaeru v2.0.0-g7b11500", "uid": 0,
    "mount": "/dev/block/mmcblk0p16 /data ext4 rw,seclabel,noatime 0 0",
    "size": 3 << 30,            # of /data
    "restart": "fastboot",      # what comes after `adb reboot bootloader`
    "flash": "OKAY",            # or FAILED, or "" when it says nothing
    "cut": 0,                   # the connection drops in the middle of that command, counted from 1
    "closed": 255,              # what adb ends with then; 0, and not a word, as those of Debian and Ubuntu (29, 34)
    "wrong": "",                # the end of the name of a file that arrives with one byte changed
}
HERE = os.environ["FAKE_ECHO"]
BLOCK = "/dev/block/platform/bootdevice/by-name/"


def path(name):
    return os.path.join(HERE, name)


def load(name, default=None):
    if default is not None and not os.path.exists(path(name)):
        return default
    with open(path(name)) as f:
        return json.load(f)


def store(name, text):
    with open(path(name) + ".tmp", "w") as f:
        f.write(text)
    os.replace(path(name) + ".tmp", path(name))


config = {**SETTINGS, **load("set", {})}
with open(path("state")) as state_file:
    state = state_file.read().strip()


class Cut(Exception):
    """The connection drops here."""


def log(line):
    """One more command. -> does the connection drop in the middle of it?"""
    with open(path("log"), "a") as f:
        f.write(line + "\n")
    with open(path("log")) as f:
        return sum(1 for _ in f) == config["cut"]


def wrong(name, data):
    """The data as it arrives: with a byte changed, when that is asked for."""
    if config["wrong"] and name.endswith(config["wrong"]) and data:
        return bytes([data[0] ^ 1]) + data[1:]
    return data


class Shell:
    def __init__(self, stdin):
        self.data, self.cwd, self.stdin, self.out = load("data"), "/", stdin, b""

    # --- the language: lists, && and ||, pipes, groups, and the redirections that throw something away

    def line(self, text):
        words = shlex.shlex(text, posix=True, punctuation_chars=";&|<>")
        words.whitespace_split, words.commenters = True, ""
        self.words = list(words)
        code = self.sequence()
        if self.words:
            raise SystemExit(f"fake-echo: what is {self.words}?")
        return code

    def sequence(self):
        code = self.either(True)
        while self.words and self.words[0] == ";":
            self.words.pop(0)
            if self.words and self.words[0] != "}":
                code = self.either(True)
        return code

    def either(self, wanted):
        code = self.pipe(wanted)
        while self.words and self.words[0] in ("&&", "||"):
            word = self.words.pop(0)
            goes = (code == 0) == (word == "&&")
            new = self.pipe(goes)
            code = new if goes else code
        return code

    def pipe(self, goes):
        if self.words[0] == "{":
            self.words.pop(0)
            if goes:
                code = self.sequence()
            else:
                code, depth = 0, 1
                while depth:
                    depth += {"{": 1, "}": -1}.get(self.words[0], 0)
                    if depth:
                        self.words.pop(0)
            assert self.words.pop(0) == "}"
            return code
        code, said, first = 0, None, True
        while first or (self.words and self.words[0] == "|" and self.words.pop(0)):
            first, command = False, []
            while self.words and self.words[0] not in (";", "&&", "||", "|", "}"):
                command.append(self.words.pop(0))
            where = ""
            if ">" in command:                              # 2>/dev/null, or a file of /proc or /data
                at = command.index(">")
                where = command[at + 1] if command[at - 1] != "2" else ""
                command = command[:at - (not where)]
            if goes:
                before, self.out = self.out, b""
                code = self.command(command, said)
                if where.startswith("/data/"):
                    self.new(where, 0o100644, self.out.decode())
                said, self.out = b"" if where else self.out, before
        self.out += said or b""
        return code

    # --- files

    def real(self, name):
        full = posixpath.normpath(posixpath.join(self.cwd, name))
        return full if full != "/data" else "/data/."

    def under(self, folder):
        """What is in a folder, itself first, as find goes through it."""
        folder = posixpath.normpath(folder)
        inside = sorted(p for p in self.data if p.startswith(folder + "/") and p != "/data/.")
        return [folder] * (folder in self.data) + inside

    def new(self, name, mode, body="", uid=0, gid=0, dev=(0, 0), mtime=1700000000):
        same = {k: v for k, v in self.data.get(name, {}).items() if k == "ino"}
        self.data[name] = {"mode": mode, "uid": uid, "gid": gid, "dev": list(dev), "mtime": mtime, "body": body, **same}

    def size(self, name):
        n = self.data[name]
        return len(n["body"]) if stat.S_ISREG(n["mode"]) or stat.S_ISLNK(n["mode"]) else 4096

    def used(self, names):
        return sum(-(-self.size(p) // 4096) * 4096 for p in names)

    def body(self, name):
        if name == BLOCK + "boot":
            with open(path("boot"), "rb") as f:
                return f.read()
        n = self.data.get(name)
        return n["body"].encode("latin-1") if n and stat.S_ISREG(n["mode"]) else None

    def say(self, text):
        self.out += (text + "\n").encode("utf-8", "surrogateescape")

    # --- commands

    def command(self, words, said):
        cut = log("shell " + " ".join(words))
        name, args = words[0], [w for w in words[1:] if not re.fullmatch(r"-[a-zA-Z]+", w)]
        partial = name in ("tar", "rm", "cat", "find")
        if cut and not partial:
            raise Cut
        code = getattr(self, {"[": "test", "true": "yes"}.get(name, name))(args, words[1:], said, cut)
        if cut:
            raise Cut
        return code or 0

    def yes(self, *_):
        return 0

    sync = yes

    def echo(self, args, *_):
        self.say(" ".join(args))

    def sort(self, args, words, said, cut):
        self.out += b"".join(sorted(said.splitlines(True)))

    def id(self, *_):
        self.say(str(config["uid"]))

    def getprop(self, args, *_):
        self.say({"ro.product.device": config["model"]}[args[0]])

    def readlink(self, args, *_):
        assert len(args) == 1                               # it takes no more
        self.say("/dev/block/mmcblk0p16" if args == [BLOCK + "userdata"] else args[0])

    def grep(self, args, *_):
        assert args == [" /data ", "/proc/mounts"]
        if not config["mount"]:
            return 1
        self.say(config["mount"])

    def tail(self, args, words, said, cut):
        self.out += b"".join(said.splitlines(True)[-int(args[0]):])

    def head(self, args, words, said, cut):
        body = self.body(self.real(args[1]))
        if body is None:
            return 1
        self.out += b"".join(body.splitlines(True)[:int(args[0])])

    def cat(self, args, words, said, cut):
        for a in args:
            body = self.body(self.real(a))
            if body is None:
                return 1
            self.out += body[:len(body) // 2] if cut else wrong(a, body)

    def ls(self, args, *_):
        folder = posixpath.normpath(args[0])
        if folder != "/data" and folder not in self.data:
            return 1
        for p in self.under(folder):
            if posixpath.dirname(p) == folder and p != "/data/.":
                self.say(posixpath.basename(p))

    def df(self, args, *_):
        size, used = config["size"] >> 10, self.used(self.data) >> 10
        self.say("Filesystem     1K-blocks     Used Available Use% Mounted on")
        self.say(f"{config['mount'].split()[0]} {size} {used} {max(0, size - used)}   3% /data")

    def du(self, args, *_):
        self.say(f"{self.used(self.under(args[0])) >> 10}\t{args[0]}")

    def cd(self, args, *_):
        if args[0] not in ("/", "/data") and args[0] not in self.data:
            return 1
        self.cwd = args[0]

    def test(self, args, words, *_):
        assert words[-1] == "]"
        words = words[:-1]
        negative = words[0] == "!" and bool(words.pop(0))
        kind, name = words
        n = self.data.get(self.real(name))
        return int(negative == bool(n and (kind == "-e" or stat.S_ISREG(n["mode"]))))

    def mkdir(self, args, *_):
        if args[0] in self.data:
            return 1
        self.new(args[0], 0o40755)
        taken = {n.get("ino") for n in self.data.values()}  # the first free one: it can be that of a folder now deleted
        self.data[args[0]]["ino"] = next(i for i in range(12, 1 << 20) if i not in taken)

    def ln(self, args, *_):
        target, name = args
        self.new(name, 0o120777, target)

    def mv(self, args, *_):
        old, new = args
        if old not in self.data:
            return 1
        if new in self.data:                                # as mv does: into the folder that is there
            new = posixpath.join(new, posixpath.basename(old))
        for p in self.under(old):
            self.data[new + p[len(old):]] = self.data.pop(p)

    def rm(self, args, words, said, cut):
        gone = [p for a in args for p in self.under(self.real(a))]
        gone.sort(key=lambda p: (-p.count("/"), p))         # what is in a folder goes before the folder
        for p in gone[:len(gone) // 2] if cut else gone:
            del self.data[p]

    def sha256sum(self, args, words, said, cut):
        for a in args or "-":
            self.say(f"{hashlib.sha256(self.body(self.real(a)) if args else said).hexdigest()}  {a}")

    def stat(self, args, words, *_):
        if words == ["-c", "%i", "."]:
            self.say(str(self.data[self.cwd]["ino"]))
            return
        assert words[:2] == ["-c", "%f|%u|%g|%t|%T|%s|%Y|%N"]
        for a in args[1:]:
            n, size = self.data[self.real(a)], self.size(self.real(a))
            link = f" -> `{n['body']}'" if stat.S_ISLNK(n["mode"]) else ""
            who, dev = f"{n['uid']}|{n['gid']}", "|".join(f"{x:x}" for x in n["dev"])
            self.say(f"{n['mode']:x}|{who}|{dev}|{size}|{n['mtime']}|`{a}'{link}")

    def find(self, args, words, said, cut):
        """find . CONDITIONS -exec COMMAND {} +"""
        at = words.index("-exec")
        conditions, command = words[1:at], words[at + 1:-2]
        assert words[-2:] == ["{}", "+"]
        if conditions == ["-name", "*.ko"]:                 # in a folder of this one, or in none
            names = [p[len(self.cwd) + 1:] for p in self.under(self.real(words[0])) if p.endswith(".ko")]
            return self.sha256sum(names, command, None, False) if names else 1
        assert words[0] == "."
        top = self.cwd.rstrip("/")
        names = ["."] + ["." + p[len(top):] for p in self.under(top) if p != top]
        kind = {n: stat.S_IFMT(self.data[self.real(n)]["mode"]) for n in names}
        keep = {"! -type s": lambda n: kind[n] != stat.S_IFSOCK, "-type f": lambda n: kind[n] == stat.S_IFREG}
        if "-mindepth" in conditions:
            assert conditions[:6] == ["-mindepth", "1", "-maxdepth", "1", "!", "-name"]
            names = [n for n in names if n.count("/") == 1 and n != "./" + conditions[6]]
        else:
            names = [n for n in names if keep[" ".join(conditions)](n)]
        if cut:
            names = names[:len(names) // 2]
        if names:
            args = [a for a in command[1:] if not re.fullmatch(r"-[a-z]+", a)]
            getattr(self, command[0])(args + names, command[1:] + names, None, False)

    def tar(self, args, words, said, cut):
        assert words[:2] == ["-xzp", "-C"]
        with tarfile.open(fileobj=self.stdin, mode="r|gz") as t:
            for i, m in enumerate(t):
                if cut and i == 5:
                    return
                name = posixpath.normpath(posixpath.join(words[2], m.name))
                if m.islnk():
                    if len(m.linkname) > 100:
                        return 1
                    self.data[name] = self.data[posixpath.normpath(posixpath.join(words[2], m.linkname))]
                    continue
                kind = 0o40000 if m.isdir() else 0o120000 if m.issym() else 0o20000 if m.ischr() else 0o100000
                body = m.linkname[:100] if m.issym() else ""        # toybox 0.7.6 cuts it there, without a word
                if m.isreg():
                    body = wrong(m.name, t.extractfile(m).read()).decode("latin-1")
                self.new(name, kind | m.mode, body, m.uid, m.gid, (m.devmajor, m.devminor), int(m.mtime))


def adb(args):
    if args == ["devices"]:
        print("List of devices attached")
        for line in config["others"]:
            print(line)
        if state == "recovery":
            print(f"{config['serial']}\trecovery")
        print()
        return 0
    assert args[:2] == ["-s", config["serial"]], "not for this device"
    if state != "recovery":
        print(f"adb: device '{config['serial']}' not found")
        return 1
    if args[2:] == ["reboot", "bootloader"]:
        if log("reboot bootloader"):
            store("state", "off")
            return 1
        store("state", config["restart"])
        return 0
    how, line = args[2:]
    assert how in ("shell", "exec-out")
    shell = Shell(sys.stdin.buffer)
    code = 1
    try:
        code = shell.line(line)
    except Cut:
        store("state", "off")
        code = config["closed"]
        shell.out += b"error: closed\n" if code and how == "shell" else b""
    store("data", json.dumps(shell.data))
    sys.stdout.buffer.write(shell.out)
    return 0 if how == "exec-out" else code


def fastboot(args):
    config["serial"] = config["later"] or config["serial"]
    if args == ["devices"]:
        if state == "fastboot":
            print(f"{config['serial']}\t fastboot")
        return 0
    assert args[:2] == ["-s", config["serial"]], "not for this device"
    args = args[2:]
    end = "Finished. Total time: 0.002s"
    if state != "fastboot":
        print("< waiting for any device >")
        return 1
    if args == ["getvar", "product"]:
        print(f"product: {config['product']}\n{end}", file=sys.stderr)
    elif args == ["oem", "kaeru-version"]:
        if not config["kaeru"]:
            print("FAILED (remote: 'unknown command')\nfastboot: error: Command failed", file=sys.stderr)
            return 1
        print(f"(bootloader) {config['kaeru']}\nOKAY [  0.002s]\n{end}", file=sys.stderr)
    elif args == ["continue"]:
        log("continue")
        print(f"Resuming boot                                      OKAY [  0.002s]\n{end}", file=sys.stderr)
        store("state", "system")
    elif args[:1] == ["flash"]:
        cut = log("flash " + " ".join(args[1:]))
        assert args[1] == "boot", "it would destroy the device"
        with open(args[2], "rb") as f:
            image = f.read()
        print(f"Sending 'boot' ({len(image) >> 10} KB)                           OKAY [  0.255s]", file=sys.stderr)
        if config["flash"] == "FAILED":
            print("Writing 'boot'                                     FAILED (remote: 'no')", file=sys.stderr)
            print(f"fastboot: error: {config['serial']}: Command failed", file=sys.stderr)
            return 1
        with open(path("boot"), "r+b") as f:
            f.write(image[:len(image) // 2] if cut else image)
        if cut:
            store("state", "off")
            return 1
        if config["flash"]:
            print(f"Writing 'boot'                                     OKAY [  0.422s]\n{end}", file=sys.stderr)
    else:
        raise SystemExit(f"fake-echo: fastboot {args}?")
    return 0


sys.exit({"adb": adb, "fastboot": fastboot}[os.path.basename(sys.argv[0])](sys.argv[1:]))
