#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""Does the first program (image/initramfs/init) leave a way out when it cannot start Debian? Each case starts it in QEMU
on a small disk with something wrong, all at the same time. The shell is the one on the USB port, as on the device: the
kernel of the test has one that is plugged into the machine itself.

  ./kernel/build.sh qemu && ./image/build.sh BOARD
  ./tests/rescue.py [BOARD]             (default checkers)

Exit status 0 when every case ends as it should. Needs Docker; about a minute.
"""
import hashlib
import os
import pathlib
import re
import select
import subprocess
import sys
import time

REPO = pathlib.Path(__file__).resolve().parent.parent
if "--inside" not in sys.argv:
    board = (sys.argv[1:] or ["checkers"])[0]
    build = os.environ.get("BUILD_DIR", str(REPO / "build"))
    subprocess.run(["docker", "build", "-q", "-t", "echo-show-test", str(REPO / "image")], check=True, stdout=subprocess.DEVNULL)
    os.execvp("docker", ["docker", "run", "--rm", "--init", "-e", "TINI_KILL_PROCESS_GROUP=1", "-v", f"{REPO}:/repo:ro", "-v", f"{build}:/build:ro",
                         "echo-show-test", "python3", "/repo/tests/rescue.py", "--inside", board])

OUT = pathlib.Path("/build/out")
BOARD = sys.argv[2]
WORK = pathlib.Path("/work")


def sh(command, **more):
    return subprocess.run(command, shell=True, check=True, cwd=WORK, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **more)


def disk(name, partition="userdata", damage=""):
    """A disk with one ext4 partition that holds a file and no Debian."""
    sh(f"mkdir -p {name}.d && echo something > {name}.d/file")
    if damage:                                      # a program for another machine: as long as it is there, it fails
        sh(f"cd {name}.d && mkdir -p sbin usr/lib/systemd && printf '\\177ELF' | tee sbin/init usr/lib/systemd/systemd && "
           "chmod 755 sbin/init usr/lib/systemd/systemd")
    sh(f"mke2fs -q -t ext4 -d {name}.d {name}.fs 40M")
    # Blocks of 1 KB: the superblock, and after it the descriptors, which say where the files of each group are. In the
    # second group there is a copy of both; one without the first can be of what was there before.
    for block in {"superblock": [1], "groups": [2], "groups and copy": [2, 8194]}.get(damage, []):
        sh(f"dd if=/dev/zero of={name}.fs bs=1k seek={block} count=1 conv=notrunc")
    if damage == "file":                            # a file of a type that does not exist, on a file system marked as damaged
        sh(f"debugfs -w -R 'sif /file mode 0170644' {name}.fs && debugfs -w -R 'ssv state 2' {name}.fs")
    sh(f"truncate -s 44M {name}.img && echo 'label: gpt\nstart=2048, size=81920, name=\"{partition}\"' | sfdisk -q {name}.img")
    sh(f"dd if={name}.fs of={name}.img bs=1M seek=1 conv=notrunc")


# Started before the real first program: joins the computer's end of the USB cable, /dev/ttyACM0, to the serial port of the
# machine, which the test reads and types into.
CABLE = """#!/bin/busybox sh
/bin/busybox mkdir -p /dev
/bin/busybox mknod /dev/null c 1 3      # what a command in the background gets as its input
/bin/busybox sh -c '
    while ! [ -c /dev/ttyACM0 ]; do /bin/busybox sleep 0.2; done
    /bin/busybox stty -F /dev/ttyACM0 raw -echo
    /bin/busybox stty -F /dev/ttyAMA0 raw -echo
    /bin/busybox cat /dev/ttyACM0 > /dev/ttyAMA0 &
    exec /bin/busybox cat /dev/ttyAMA0 > /dev/ttyACM0' &
exec /init
"""


def initramfs(name, settings):
    sh(f"mkdir {name}.i && cd {name}.i && gzip -dc {OUT}/{BOARD}/initramfs.gz | cpio -i --quiet")
    with open(WORK / f"{name}.i/etc/boot.conf", "a", encoding="ascii") as f:
        f.write("ROOT_DIR=\n" + settings)       # the whole partition, also when the image is for a folder of it
    cable = WORK / f"{name}.i/cable"
    cable.write_text(CABLE)
    cable.chmod(0o755)
    sh(f"cd {name}.i && find . | cpio -o -H newc -R 0:0 --quiet | gzip -1 > ../{name}.cpio.gz")


class Machine:
    def __init__(self, name, words=""):
        self.disk = WORK / f"{name}.img"
        self.before = hashlib.sha256(self.disk.read_bytes()).hexdigest()
        self.text = ""
        self.process = subprocess.Popen(
            ["qemu-system-aarch64", "-M", "virt,gic-version=2", "-cpu", "cortex-a53", "-smp", "2", "-m", "512", "-kernel",
             f"{OUT}/qemu/Image.gz", "-initrd", str(WORK / f"{name}.cpio.gz"), "-append", f"console=ttyAMA0 rdinit=/cable {words}",
             "-drive", f"file={self.disk},format=raw,if=none,id=d", "-device", "virtio-blk-device,drive=d",
             "-nic", "none", "-display", "none", "-monitor", "none", "-serial", "stdio", "-no-reboot"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        os.set_blocking(self.process.stdout.fileno(), False)

    def read(self):
        if select.select([self.process.stdout], [], [], 0)[0]:
            self.text += (self.process.stdout.read() or b"").decode("utf-8", "replace").replace("\r", "")

    def type(self, line):
        self.process.stdin.write(line.encode() + b"\n")
        self.process.stdin.flush()

    def untouched(self):
        return hashlib.sha256(self.disk.read_bytes()).hexdigest() == self.before


SHELL = r"rescue shell: (?s:.)*?~ # "          # its first lines, which say why, and the prompt
RESTARTED = r"reboot: Restarting system with command 'bootloader'"
# name: disk, settings of boot.conf, words for the kernel, what to wait for and what to type then, is the disk untouched
CASES = {
    "asked for": (dict(), "", "rescue",
                  [(r"RESCUE: asked for on the command line", None),
                   (SHELL, "grep -c ' /sys/fs/pstore pstore ' /proc/mounts"),
                   (r"^1$", "reboot-to bootloader"), (RESTARTED, None)], True),
    "no USB port": (dict(), "", "rescue dummy_hcd.num=0", [(SHELL, "echo still $((40 + 2))"), (r"still 42", None)], True),
    "the system hangs": (dict(), "", "rescue", [(SHELL, "killall -9 watchdog"), (r"softdog: Initiating system reboot", None)], True),
    "the kernel stops": (dict(), "", "rescue", [(SHELL, "echo c > /proc/sysrq-trigger"), (r"Rebooting in 1 seconds", None)], True),
    "nobody comes": (dict(), "RESCUE_LIMIT=5\n", "rescue", [(r"5 s in the rescue shell, and no /run/stay: restarting", None), (RESTARTED, None)], True),
    # longer than all that could end it: the two limits, and the 30 s of the watchdog
    "somebody stays": (dict(), "RESCUE_LIMIT=5\nSTART_LIMIT=20\n", "rescue",
                       [(SHELL, "touch /run/stay; sleep 38; echo still $((40 + 2))"), (r"still 42", None)], True),
    "start takes too long": (dict(partition="other"), "START_LIMIT=4\n", "",
                             [(r"no system after 4 s: restarting", None), (RESTARTED, None)], True),
    "no such partition": (dict(partition="other"), "", "", [(r"RESCUE: no partition named userdata", None), (SHELL, None)], True),
    "no such folder": (dict(), "ROOT_DIR=debian\n", "", [(r"RESCUE: no folder debian in userdata", None), (SHELL, None)], None),
    "no Debian": (dict(), "", "", [(r"RESCUE: no /sbin/init in userdata", None), (SHELL, None)], None),
    "a systemd that does not run": (dict(damage="systemd"), "", "",
                                    [(r"RESCUE: systemd does not run: .*can't execute", None), (SHELL, None)], None),
    "file system gone": (dict(damage="superblock"), "", "", [(r"RESCUE: e2fsck of /dev/vda1: 8", None), (SHELL, None)], True),
    "file system damaged": (dict(damage="file"), "", "",
                            [(r"e2fsck -p: 4, full repair", None), (r"e2fsck: 1\n", None),
                             (r"RESCUE: systemd does not", None)], None),
    "group descriptors damaged": (dict(damage="groups"), "", "",
                                  [(r"repair from their copies", None), (r"RESCUE: systemd does not", None)], None),
    "and their copy too": (dict(damage="groups and copy"), "", "",
                           [(r"RESCUE: e2fsck of /dev/vda1: 12", None), (SHELL, None)], True),
}

WORK.mkdir(exist_ok=True)
machines = {}
for number, (case, (kind, settings, words, steps, untouched)) in enumerate(CASES.items()):
    name = f"case{number}"
    disk(name, **kind)
    initramfs(name, settings)
for number, (case, (kind, settings, words, steps, untouched)) in enumerate(CASES.items()):
    machines[case] = [Machine(f"case{number}", words), list(steps), 0, 0]

deadline = time.monotonic() + 90     # one of them stays for 38
while time.monotonic() < deadline and any(state[1] for state in machines.values()):
    for state in machines.values():
        machine, steps, at, enter = state
        machine.read()
        while steps:
            found = re.compile(steps[0][0], re.M).search(machine.text, at)
            if not found:
                break
            state[2] = at = found.end()
            if steps[0][1]:
                machine.type(steps[0][1])
            steps.pop(0)
        if steps and steps[0][0] == SHELL and time.monotonic() > enter:     # as a person does: Enter until the prompt comes
            machine.type("")
            state[3] = time.monotonic() + 2
    time.sleep(0.2)

bad = 0
for case, (machine, steps, *_) in machines.items():
    machine.process.kill()
    machine.process.wait()
    why = f"never came: {steps[0][0]}" if steps else ""
    if not why and CASES[case][4] and not machine.untouched():
        why = "it wrote on the disk"
    print(f"FAIL  {case}: {why}\n" + "\n".join("      " + line for line in machine.text.splitlines()[-15:]) if why else f"ok    {case}")
    bad += bool(why)
# the word that the cases above are given, on the command line of the images for the device
images = [OUT / BOARD / name for name in ("boot.img", "boot-rescue.img")]
if images[0].exists():
    asked = [b"rescue" in image.read_bytes()[64:576].rstrip(b"\0").split() for image in images]
    print("ok    boot-rescue.img asks for the shell, and boot.img does not" if asked == [False, True] else
          f"FAIL  rescue on the command line of boot.img, boot-rescue.img: {asked}")
    bad += asked != [False, True]
sys.exit(1 if bad else 0)
