#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""The mute button (echoshow-audio.service), without a sound card. The button and its latch are files and pipes, worked
here as drivers/misc/gating.c of the kernel does; the mixer writes down what it is told; the switch for the programs is
a real one. tests/qemu.sh sends this into the machine, after uinput.ko in /tmp/screen.

What the kernel does with the microphones when their power is back is not tried here: that needs the hardware.
"""
import fcntl
import glob
import grp
import os
import shutil
import struct
import subprocess
import sys
import threading
import time

UNIT, HERE, KEPT = "echoshow-audio.service", "/run/mute-test", "/var/lib/echoshow-audio"
GATING = f"{HERE}/input/input0"
STATE, ENABLE = f"{GATING}/device/state", f"{GATING}/device/enable"
DROP_IN = f"/run/systemd/system/{UNIT}.d/test.conf"
WITHOUT_UINPUT = f"/run/systemd/system/{UNIT}.d/without.conf"


def run(*command):
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          check=False).stdout.rstrip("\n")


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def write(path, words):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(words)


def wait(until, seconds=10):
    end = time.monotonic() + seconds
    while not until() and time.monotonic() < end:
        time.sleep(0.1)


class Latch:
    """What cuts the power: any press gives it back, a long one cuts it when it was there, and so does "enable"."""

    def __init__(self):
        write(STATE, "0")
        self.takes = True                                       # not, when the camera is slow to go off
        self.asked = 0                                          # how many times "enable" has been written
        self.pipe = os.open(f"{HERE}/dev/event0", os.O_RDWR)
        threading.Thread(target=self.enable, daemon=True).start()

    def cut(self):
        write(STATE, "2")
        time.sleep(0.3)
        write(STATE, "1" if self.takes else "0")

    def enable(self):
        while True:
            if read(ENABLE) == "1":                             # a pipe: waits for who writes
                self.asked += 1
                self.cut()

    def event(self, value):
        now = divmod(time.time_ns() // 1000, 1000000)
        os.write(self.pipe, struct.pack("llHHi", *now, 1, 116, value) + struct.pack("llHHi", *now, 0, 0, 0))

    def press(self, seconds):
        was_cut = read(STATE) == "1"
        write(STATE, "0")
        self.event(1)
        time.sleep(seconds)
        if seconds >= 0.5 and not was_cut:
            write(STATE, "2")                                   # before it tells that the button was let go
            threading.Thread(target=self.cut).start()
        self.event(0)


def switches():
    return [name for name in glob.glob("/sys/class/input/input*/name")
            if run("cat", name) == "Echo Show microphones"]         # it can go away while it is read


class Switch:
    """What a program that follows it has open, from the first start of the service on."""

    def __init__(self):
        names = switches()
        if len(names) != 1:
            raise OSError(f"{len(names)} switches")
        self.node = "/dev/input/" + os.path.basename(glob.glob(os.path.dirname(names[0]) + "/event*")[0])
        self.group = grp.getgrgid(os.stat(self.node).st_gid).gr_name
        self.file = os.open(self.node, os.O_RDONLY)

    def ask(self, request):
        return int.from_bytes(fcntl.ioctl(self.file, 0x80000000 | 16 << 16 | request, bytes(16)), "little")

    def on(self):
        return bool(self.ask(0x451b) & 1 << 4)                  # EVIOCGSW: SW_MICROPHONE_INSERT


def service(what, mode="power"):
    """Starts it (again), up to when it says that it is ready."""
    write(f"{HERE}/settings", f"MUTE_BUTTON={mode}\n")
    said = run("systemctl", what, UNIT)
    state = run("systemctl", "is-active", UNIT)
    if state != "active":
        raise OSError(f"{what}: {state} {said}")


def microphones_set():
    """How many times the chip of the microphones has been set up: the last step of it."""
    return read(f"{HERE}/mixer").count("MICPGA Volume Ctrl' 40")


def after(what, on, cut, asked=0, chip=0):
    """What there is after "what", if it is not what is wanted. The last two count from the line before."""
    global last
    wanted = {"on": on, "cut": cut, "asked": asked, "chip": chip}

    def found():
        nonlocal count
        count = (latch.asked, microphones_set())
        return {"on": switch.on(), "cut": read(STATE) == "1", "asked": count[0] - last[0], "chip": count[1] - last[1]}

    count = last
    wait(lambda: found() == wanted)
    time.sleep(0.5)                                             # for what must not happen
    is_there, last = found(), count
    return "" if is_there == wanted else f"{what}: {is_there}, not {wanted}"


def presses(*steps):
    """Each is (what, seconds, what is wanted after it); up to the first that goes wrong."""
    for what, seconds, wanted in steps:
        latch.press(seconds)
        if why := after(what, **wanted):
            return why
    return ""


ON, CUT, TOLD = dict(on=True, cut=False), dict(on=False, cut=True), dict(on=False, cut=False)
CUT_BY_US = CUT | dict(asked=1)


def looks_like_a_switch():
    """What Home Companion looks for: the switch, without the one of a headset, among the inputs with a volume key."""
    switches, keys = switch.ask(0x4525), switch.ask(0x4521)     # EVIOCGBIT: EV_SW, EV_KEY
    return "" if (switches, keys >> 115 & 1, switch.group) == (1 << 4, 1, "input") else \
        f"switches {switches:#x}, volume key {keys >> 115 & 1}, group {switch.group}"


def cuts_the_power():
    return after("at the start", **ON, chip=1) or presses(
        ("a short press", 0.15, CUT_BY_US), ("another", 0.15, ON),
        ("a long one, that is the kernel's", 0.7, CUT), ("a long one again", 0.7, ON),
        ("a short one", 0.15, CUT_BY_US), ("and the last", 0.15, ON))


def follows_the_settings():
    """What the chips are told, and that the button could cut the power on the device: its file is in /sys."""
    global last
    wrong = []
    for more, out, gain in ("", 1, 40), ("SPEAKER=off\nMICROPHONE_GAIN=5\n", 0, 10):
        write(f"{HERE}/mixer", "")
        service("restart", f"power\n{more}")
        told = read(f"{HERE}/mixer").splitlines()
        for name, value in (("LOUT MIX OUTVOL L Switch", out), ("LOUT MIX OUTVOL R Switch", out),
                            ("ADC_A Left Mute", 0), ("ADC_A Right Mute", 0), ("ADC_A MICPGA Volume Ctrl", gain)):
            if sum(line.endswith(f"name='{name}' {value}") for line in told) != 1:
                wrong.append(f"{more.split() or 'as it is'}: {name} is not {value}")
    options = {line.split()[4]: line.split()[5].split(",") for line in
               read(f"/proc/{run('systemctl', 'show', '-P', 'MainPID', UNIT)}/mountinfo").splitlines()}
    if "ro" in options["/sys"]:
        wrong.append("it cannot write in /sys")
    write(f"{HERE}/mixer", "")
    service("restart")
    last = (latch.asked, microphones_set())
    return "; ".join(wrong)


def tells_the_program():
    service("restart", "program")
    return after("at the start", **ON, chip=1) or presses(
        ("a short press", 0.15, TOLD), ("another", 0.15, ON),
        ("a long one", 0.7, CUT), ("a short one after it", 0.15, ON),
        ("muted", 0.15, TOLD), ("and then without power", 0.7, CUT), ("all is back", 0.15, ON))


def stays():
    """The same switch, as it was, for a program that has it open while the service is restarted, or ends badly."""
    if why := presses(("muted", 0.15, TOLD)):
        return why
    service("restart", "program")
    if why := after("restarted", **TOLD, chip=1):
        return why
    was = run("systemctl", "show", "-P", "MainPID", UNIT)
    run("systemctl", "kill", "-s", "KILL", UNIT)
    wait(lambda: run("systemctl", "is-active", UNIT) == "active" and
         run("systemctl", "show", "-P", "MainPID", UNIT) not in (was, "0"), 20)
    return after("killed", **TOLD, chip=1) or presses(("a press", 0.15, ON), ("and another", 0.15, TOLD))


def after_a_night_off():
    """Stopped, its switch is gone, as after a restart of the device; and without electricity the latch forgets."""
    def off_and_on(mode):
        global switch
        os.close(switch.file)
        run("systemctl", "stop", UNIT)
        wait(lambda: not switches())
        if switches():
            raise OSError("the switch is still there")
        if os.path.exists(f"{KEPT}/muted"):
            write(f"{KEPT}/muted", "of another start")          # by which it tells this from a press in between
        write(STATE, "0")
        service("start", mode)
        switch = Switch()

    off_and_on("program")
    if why := after("muted before", **TOLD, chip=1) or presses(("a press", 0.15, ON)):
        return why
    off_and_on("power")
    if why := after("not muted before", **ON, chip=1) or presses(("a press", 0.15, CUT_BY_US)):
        return why
    off_and_on("power")
    return after("without power before", **CUT_BY_US, chip=1) or presses(("a press", 0.15, ON))


def starts_without_power():
    """The chip takes nothing until its power is back, and then it has to be set up."""
    if why := presses(("a long press", 0.7, CUT)):
        return why
    service("restart")
    return after("started", **CUT) or presses(("a press", 0.15, ON | dict(chip=1)), ("another", 0.15, CUT_BY_US),
                                              ("and the last", 0.15, ON))


def pressed_meanwhile():
    """While the service is not there nobody hears the button, but the finger has given the power back."""
    if why := presses(("a press", 0.15, CUT_BY_US)):
        return why
    write(STATE, "0")
    service("restart")
    return after("started", **ON, chip=1)


def does_not_take():
    """The red light stays off then: the switch must not go on saying that nothing can listen."""
    latch.takes = False
    try:
        for what in "a press", "another":
            latch.press(0.15)
            wait(lambda: not switch.on())                       # it believes it, for the time that a cut takes
            if why := after(what, **ON, asked=1):
                return why
        service("restart", "program")
        return after("at the start", **ON, chip=1) or presses(("a long press", 0.7, TOLD), ("a short one", 0.15, ON))
    finally:
        latch.takes = True


def cannot_write_it_down():
    """A disk that has had an error is read-only: the button goes on working."""
    run("chattr", "+i", KEPT)
    try:
        why = presses(("a press", 0.15, TOLD))
        return why or ("it has been written" if os.path.exists(f"{KEPT}/muted") else presses(("another", 0.15, ON)))
    finally:
        run("chattr", "-i", KEPT)


def without_a_switch():
    """No program can follow the button: then it has to cut the power, whatever the settings say."""
    global last
    write(WITHOUT_UINPUT, "[Service]\nInaccessiblePaths=/dev/uinput\n")
    run("systemctl", "daemon-reload")
    run("systemctl", "stop", UNIT)
    service("start", "program")
    last = (latch.asked, 0)
    latch.press(0.15)
    wait(lambda: read(STATE) == "1")
    return "" if read(STATE) == "1" and latch.asked == last[0] + 1 else "the power is still there"


if not os.path.exists(f"/usr/lib/systemd/system/{UNIT}") and not os.path.exists(f"/etc/systemd/system/{UNIT}"):
    sys.exit(0)                                                 # another board
if os.path.exists("/dev/snd/controlC0"):
    sys.exit("not on the device: this plays with the settings of its sound card")
no_module = run("insmod", "/tmp/screen/uinput.ko")
if no_module and "File exists" not in no_module:
    sys.exit(f"FAIL  {no_module}")
shutil.rmtree(HERE, ignore_errors=True)
for folder in f"{GATING}/device", f"{GATING}/event0", f"{HERE}/dev", f"{HERE}/bin":
    os.makedirs(folder)
os.mkfifo(f"{HERE}/dev/event0")
os.mkfifo(ENABLE)
write(f"{GATING}/name", "gating\n")
write(f"{HERE}/mixer", "")
write(f"{HERE}/bin/amixer", f'#!/bin/sh\necho "$*" >> {HERE}/mixer\n')
os.chmod(f"{HERE}/bin/amixer", 0o755)
write(DROP_IN, f"""[Unit]
ConditionPathExists=
StartLimitIntervalSec=0
[Service]
Environment=INPUT={HERE}/input DEV={HERE}/dev SETTINGS={HERE}/settings PATH={HERE}/bin:/usr/bin:/bin
ReadWritePaths={HERE}
RestartSec=1
""")
run("systemctl", "daemon-reload")
latch, last, bad = Latch(), (0, 0), 0
service("start")
switch = Switch()

for name, check in (
        ("the mute button is a switch that programs find", looks_like_a_switch),
        ("a press cuts the power of the microphones, the next gives it back", cuts_the_power),
        ("the speaker and the microphones follow the settings", follows_the_settings),
        ("or tells the program that listens, and a long one cuts", tells_the_program),
        ("the switch stays when the service is restarted", stays),
        ("muted stays muted after a restart of the device", after_a_night_off),
        ("started without power, the microphones are set up when it is back", starts_without_power),
        ("a press while the service was not there counts", pressed_meanwhile),
        ("a cut that does not take is noticed", does_not_take),
        ("the button works also when it cannot be written down", cannot_write_it_down),
        ("without a switch to tell it with, it cuts", without_a_switch)):
    try:
        wrong = check()
    except (OSError, subprocess.SubprocessError, IndexError) as error:
        wrong = f"{type(error).__name__}: {error}"
    print(f"FAIL  {name}\n      {wrong}" if wrong else f"ok    {name}", flush=True)
    bad |= bool(wrong)
if bad:
    said = run("journalctl", "-b", "-u", UNIT, "-o", "cat", "-n", "40")
    print("".join(f"      | {line}\n" for line in said.splitlines()))
run("systemctl", "stop", UNIT)
for drop_in in DROP_IN, WITHOUT_UINPUT:
    os.remove(drop_in)
run("systemctl", "daemon-reload")
sys.exit(bad)
