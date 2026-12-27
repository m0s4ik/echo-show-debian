#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""The screen without an application (echoshow-screen.service), on a framebuffer that is only memory, with the shape of
the device's. The backlight is a folder, the setup is a file written here, the touch panel is worked from here too.
tests/qemu.sh sends this into the machine, after the modules in /tmp/screen.

What is in the framebuffer is turned back and compared with what "echoshow-screen render" draws, which a person has
looked at. This program sees it through a device node of its own: opening /dev/fb0 is what an application does.
"""
import fcntl
import json
import mmap
import os
import random
import re
import shutil
import signal
import stat
import struct
import subprocess
import sys
import textwrap
import time
import uuid
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader

from PIL import Image, ImageChops

HERE = "/run/screen-test"
STATE, LIGHT = f"{HERE}/setup/state.json", f"{HERE}/backlight/brightness"
UNIT = "echoshow-screen.service"
PAGE = 480 * 960 * 4                            # bytes; the framebuffer has three, and the second is in sight
DARK_AFTER = 4                                  # s
os.environ.update(ECHOSHOW_SCREEN_STATE=STATE, ECHOSHOW_SCREEN_BACKLIGHT=f"{HERE}/backlight")
sys.dont_write_bytecode = True
loader = SourceFileLoader("screen", "/usr/local/sbin/echoshow-screen")
screen = module_from_spec(spec_from_loader("screen", loader))
loader.exec_module(screen)
EXAMPLES = screen.examples()


def run(*command):
    """What it prints, its errors too."""
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          check=False).stdout.rstrip("\n")


def read(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def write(path, words):
    """As the setup does: the file is there whole, or is not there."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".new", "wb") as f:
        f.write(words if isinstance(words, bytes) else words.encode())
    os.replace(path + ".new", path)


def until(true, seconds=10):
    end = time.monotonic() + seconds
    while not true():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def in_sight():
    """Which of the pages of the framebuffer, from 0."""
    return struct.unpack_from("I", fcntl.ioctl(fb, 0x4600, bytes(160)), 20)[0] // 960


def seen():
    """What a person in front of the device sees: the top of the panel is at their left."""
    at = in_sight() * PAGE
    return Image.frombytes("RGBX", (480, 960), eye[at:at + PAGE]).convert("RGB").transpose(Image.Transpose.ROTATE_90)


def shows(items, what, seconds=10):
    """Waits for a picture. Why it is not there, or nothing."""
    wanted = screen.paint(items).convert("RGB")
    if until(lambda: seen().tobytes() == wanted.tobytes(), seconds):
        return ""
    return f"not the picture of {what}: it differs in {ImageChops.difference(seen(), wanted).getbbox()}"


def lit(level, seconds=10):
    """The same for the backlight."""
    if until(lambda: read(LIGHT).strip() == str(level), seconds):
        return ""
    return f"the backlight is at {read(LIGHT)}, not at {level}"


def pid():
    return run("systemctl", "show", "-P", "MainPID", UNIT)


def memory():
    """kB of memory that only the service uses."""
    group = run("systemctl", "show", "-P", "ControlGroup", UNIT)
    return sum(int(re.search(r"RssAnon:\s+(\d+)", read(f"/proc/{process}/status"))[1])
               for process in read(f"/sys/fs/cgroup{group}/cgroup.procs").split())


def show_setup(name, **more):
    write(STATE, json.dumps(EXAMPLES[name] | more))
    return shows(screen.setup(EXAMPLES[name] | more), name)


class Application:
    """Another program with the screen. It closes the framebuffer once it is in its memory, as some do."""
    COLOUR = b"\x20\x40\x60\xff"

    def __enter__(self):
        self.program = subprocess.Popen([sys.executable, "-c", f"""if True:
            import mmap, os, sys
            file = os.open("/dev/fb0", os.O_RDWR)
            memory = mmap.mmap(file, {3 * PAGE}, trackfd=False)
            os.close(file)
            memory[:] = {self.COLOUR!r} * {3 * PAGE // 4}
            print(flush=True)
            sys.stdin.read()"""], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.program.stdout.readline()
        self.page = in_sight()
        self.wants(77)
        return self

    def __exit__(self, *_):
        self.program.stdin.close()
        self.program.wait()

    @staticmethod
    def wants(level):
        """In one go, as the device's own file takes it: to empty it first would be a level too."""
        with open(LIGHT, "r+b", buffering=0) as f:
            f.write(b"%-3d" % level)

    def disturbed(self):
        if in_sight() != self.page or eye[:] != self.COLOUR * (3 * PAGE // 4):
            return "something was drawn over the application"
        return lit(77, 0)

    def back(self, level):
        """It is in sight, as it left its page, with the light it wants. Why not, or nothing."""
        if not until(lambda: in_sight() == self.page):
            return f"page {in_sight()} is in sight, not the application's, which is {self.page}"
        if eye[self.page * PAGE:(self.page + 1) * PAGE] != self.COLOUR * (PAGE // 4):
            return "something was drawn over the application"
        return lit(level, 2)


# --- the checks: each returns why it fails, or nothing

def without():
    """This machine has started without one, and systemd has said so."""
    words = run("journalctl", "-q", "-b", "-o", "cat", "-u", UNIT)
    return "" if "ConditionPathExists=/dev/fb0" in words else words or "nobody has tried to start it"


def starts():
    run("systemctl", "start", UNIT)
    return shows(screen.status(screen.facts(False)), "the status") or lit(110) or \
        ("" if not any(eye[:PAGE]) and not any(eye[2 * PAGE:]) else "it has drawn outside of the page in sight")


def asks():
    """The device's kernel has to be asked for a page, once, if only for the one in sight (docs/hardware.md): with the
    first picture, or for an application that is there before it. This framebuffer does without: a copy of the program
    counts how often it asks."""
    calls = f"{HERE}/calls"
    command = [sys.executable, "-c", f"""if True:
        import fcntl, runpy, sys
        true_ioctl = fcntl.ioctl
        def ioctl(file, request, *words):
            if request == 0x4606:
                with open({calls!r}, "a") as f:
                    f.write(".")
            return true_ioctl(file, request, *words)
        fcntl.ioctl, sys.argv = ioctl, ["", "run"]
        runpy.run_path("/usr/local/sbin/echoshow-screen", run_name="__main__")"""]

    def start():
        write(calls, "")
        return subprocess.Popen(command, stderr=subprocess.DEVNULL, start_new_session=True)

    def leave():
        os.killpg(program.pid, signal.SIGTERM)
        program.wait()

    def waits():                                # as a shell, for who has the screen
        return read(f"/proc/{program.pid}/comm") == "sh\n"
    run("systemctl", "stop", UNIT)
    eye[:] = bytes(3 * PAGE)                    # or the picture that is there already would do
    program = start()
    why = shows(screen.status(screen.facts(False)), "the status")
    if not until(lambda: read(calls), 2):
        why = why or "not with the first picture"
    leave()
    with Application() as it:
        program = start()
        first = until(waits)
        run("sh", "-c", "exec 3<> /dev/fb0")    # somebody has a look: it starts itself again, to see who has the screen
        if not (first and until(lambda: not waits()) and until(waits)):
            why = why or "it does not wait for the application"
        why = why or it.disturbed() or ("" if read(calls) == "." else f"{len(read(calls))} times for an application")
        leave()
    run("systemctl", "start", UNIT)
    return why or shows(screen.status(screen.facts(False)), "the status")


def truth():
    """What the status says, against what others say. The user is the one of tests/in-guest-setup.py; the key of these
    tests is in a file where the setup does not look either."""
    info, address = screen.facts(False), run("sh", "-c", "ip -4 -o address show eth0 | sed 's/.*inet //; s,/.*,,'")
    said = {"host": run("uname", "-n"), "logins": ["alex"], "cable": "eth0", "address": address}
    return "" if said.items() <= info.items() else f"it says {info}\nand not {said}"


def network():
    """A simulated Wi-Fi network with an odd name comes and goes (its files are those of tests/in-guest-wifi.sh). Next
    to it there is one whose name would like to be the address of the device."""
    os.chdir("/tmp/wifi")
    profile = "/etc/NetworkManager/system-connections/wifi.nmconnection"
    false = "203.0.113.66"
    write("./neighbour.conf", "interface=wlan2\ndriver=nl80211\nhw_mode=g\nchannel=1\nssid2=" +
          f"\nIP4.ADDRESS[1]:{false}/2".encode().hex() + "\n")
    points = [subprocess.Popen(["ap/usr/sbin/hostapd", file], stdout=subprocess.DEVNULL)
              for file in ("odd.conf", "neighbour.conf")]

    def search(found):                          # by itself NetworkManager may search only once in two minutes
        run("nmcli", "device", "wifi", "rescan")
        return found()
    try:
        # no DHCP server here; and another uuid, because the one that was switched off by hand stays off
        words = read("odd.nmconnection").replace("method=auto", "method=link-local")
        write(profile, re.sub("uuid=.*", f"uuid={uuid.uuid4()}", words))
        os.chmod(profile, 0o600)
        run("nmcli", "connection", "reload")
        if not until(lambda: search(lambda: screen.network().get("wifi")), 60):
            return "NetworkManager did not join it\n" + run("nmcli", "device") + run("nmcli", "device", "wifi")
        if not until(lambda: search(lambda: false in run("nmcli", "-f", "AP", "device", "show")), 60):
            return "the other network is not there"
        info, name = screen.facts(False), bytes.fromhex(re.search(r"ssid2=(\w+)", read("odd.conf"))[1]).decode()
        if info["wifi"] != name or not info["address"].startswith("169.254."):
            return f"its name is {name!r}, not {info['wifi']!r}, and the address is not {info['address']}"
        why = shows(screen.status(info), "the status with the Wi-Fi network")
    finally:
        run("nmcli", "-w", "5", "connection", "delete", "wifi")
        for point in points:
            point.terminate()                   # killed, it leaves its network on, and the next one cannot start
            point.wait()
    return why or shows(screen.status(screen.facts(False)), "the status without the Wi-Fi network")


def follows_setup():
    """The folder of state.json comes and goes with the setup."""
    for name in ("starting", "waiting-closes", "wifi", "finish-apps", "long-error", "ready"):
        if why := show_setup(name):
            return why
    shutil.rmtree(os.path.dirname(STATE))
    return shows(screen.status(screen.facts(False)), "the status, after the setup")


def qr():
    """The dark squares in the framebuffer, against those of qrencode; and enough white around them."""
    if why := show_setup("waiting"):
        return why
    payload = EXAMPLES["waiting"]["wifi_qr"]
    rows = [row[::2] for row in run("qrencode", "-t", "ASCII", "-m", "0", "-l", "M", "-o", "-", payload).splitlines()]
    right = seen().crop((480, 0, 960, 480)).convert("L")
    left, top, end, bottom = right.point(lambda level: 255 - level).getbbox()
    size = (end - left) / len(rows)
    if size != int(size) or bottom - top != end - left or min(left, top, 480 - end, 480 - bottom) < 3 * size:
        return f"the code is in {left, top, end, bottom}, for {len(rows)} squares"
    found = ["".join("#" if right.getpixel((left + int((x + 0.5) * size), top + int((y + 0.5) * size))) < 128 else " "
                     for x in range(len(rows))) for y in range(len(rows))]
    return "" if found == rows else "\n".join(found)


def way_in():
    """What a person needs to read, whole: there is no other place that tells the code."""
    state = EXAMPLES["waiting"]
    words = [(str(item[5]), item[6]) for item in screen.setup(state) if item[0] == "text"]
    digits = [(word, size) for word, size in words if re.fullmatch("[0-9]", word)]
    largest = max((size for _, size in digits), default=0)      # the others are the numbers of the steps
    code = "".join(word for word, size in digits if size == largest)
    missing = [state[key] for key in ("ssid", "url") if not any(state[key] in word for word, _ in words)]
    if code != state["code"] or missing:
        return f"the code is {code}, not {state['code']}; missing: {missing}"
    return ""


def nonsense():
    """Whatever is in state.json, the service goes on, and what cannot be read changes nothing."""
    before, picture = pid(), seen().tobytes()
    for words in (b"", b'{"state": "acti', b"\xff\xfe\x00", b"[1, 2]", b"null", b"[" * 60000):
        write(STATE, words)
        time.sleep(0.2)
        if seen().tobytes() != picture:
            return f"the picture has changed with {words[:20]}"
    for state in ({}, {"state": 7, "checklist": 7},
                  {"state": "active", "checklist": [7, None, {"percent": "x", "text": []}]},
                  {"state": "waiting", "wifi_qr": "\0-o/x", "code": None, "closes_at": 1e300}):
        write(STATE, json.dumps(state))
        if why := shows(screen.setup(state), json.dumps(state)):
            return why
    return show_setup("login") or ("" if pid() == before else "it has started again")


def leaves_nothing_out():
    """All the examples, and strange ones: nothing leaves the screen, nothing covers something else."""
    pick = random.Random(1).choice
    strange = (None, True, -1, float("inf"), 10 ** 30, [], {}, "", " ", "W@" * 40, "\u5bb6" * 32, "\ud800\u0301\n\0",
               "one two " * 90, "https://downloads.example.org/" + "a" * 90 + "/x", "kitchen-display")
    states = list(EXAMPLES.values())
    for _ in range(300):
        state = {key: pick(strange) for key in EXAMPLES["ready"]}
        items = [{key: pick(strange) for key in ("label", "text", "detail", "error", "percent")} |
                 {"state": pick(("done", "active", "error", "pending"))} for _ in range(pick(range(12)))]
        states.append(state | {"state": pick(("waiting", "active", "finishing", "failed", "ready", "error")),
                               "checklist": items, "wifi_qr": pick(("", EXAMPLES["waiting"]["wifi_qr"])),
                               "away": pick((True, False))})
    for state in states:
        items = screen.status(state) if "host" in state else screen.setup(state)
        for n, (_, x, y, w, h, *_) in enumerate(items):
            covered = [o[5] for o in items[:n]
                       if x < o[1] + o[3] and o[1] < x + w and y < o[2] + o[4] and o[2] < y + h]
            if x < 0 or y < 0 or x + w > 960 or y + h > 480 or covered:
                return f"{items[n]} covers {covered} or leaves the screen, in\n{state}"
    return ""


def device_colours():
    """The device's framebuffer has blue in the first byte, and the one of this test red."""
    shape = struct.pack("20I", 480, 960, 480, 2880, 0, 1920, 32, 0, 16, 8, 0, 8, 8, 0, 0, 8, 0, 24, 8, 0) + bytes(80)
    answer = {0x4600: shape, 0x4602: bytes(48) + struct.pack("I", 1920) + bytes(28)}
    screen.FRAMEBUFFER, true_ioctl = f"{HERE}/framebuffer", fcntl.ioctl
    write(screen.FRAMEBUFFER, bytes(3 * PAGE))
    try:
        fcntl.ioctl = lambda file, request, data: answer[request]
        framebuffer = screen.Framebuffer()
        framebuffer.look()
        framebuffer.copy(Image.new("RGBA", (2, 1), (1, 2, 3, 255)), 10, 20, framebuffer.page)
        framebuffer.close()
    finally:
        screen.FRAMEBUFFER, fcntl.ioctl = "/dev/fb0", true_ioctl
    data = open(f"{HERE}/framebuffer", "rb").read()
    # ten from the left and twenty from the top, on the third page: the tenth row, the twentieth point from its right
    where = [2 * PAGE + row * 1920 + (479 - 20) * 4 for row in (10, 11)]
    right = all(data[at:at + 4] == b"\x03\x02\x01\xff" for at in where) and len(data.replace(b"\0", b"")) == 8
    return "" if right else f"bytes that are not 0: {[(n, b) for n, b in enumerate(data) if b][:20]}"


def starts_to_look():
    """How many times it has started itself again to see who has the screen, and found an application."""
    return run("journalctl", "-q", "-b", "-o", "cat", "-u", UNIT).count("has the screen")


def application():
    """It gets the screen, whatever happens meanwhile, and gives it back. No memory is kept for later. It comes while
    the service is busy: the question about the network takes four seconds here."""
    write(f"{HERE}/nmcli", "#!/bin/sh\nsleep 4\n")
    os.chmod(f"{HERE}/nmcli", 0o755)
    run("mount", "--bind", f"{HERE}/nmcli", "/usr/bin/nmcli")
    shutil.rmtree(os.path.dirname(STATE))       # the setup closes, and there is the status to draw
    time.sleep(1)
    with Application() as it:
        run("umount", "-l", "/usr/bin/nmcli")
        time.sleep(6)
        looks = starts_to_look()
        write(f"{HERE}/something", "")          # next to where the folder of the setup would be: not for it
        time.sleep(2)
        idle_looks = starts_to_look() - looks
        run("sh", "-c", "exec 3<> /dev/fb0")    # and somebody has a look at the framebuffer
        time.sleep(3)
        why, kept = it.disturbed(), memory()
        if idle_looks or starts_to_look() == looks:
            why = why or f"{idle_looks} starts for a file of somebody else, {starts_to_look() - looks} in all"
    if kept > 1000:
        why = why or f"{kept} kB kept"
    return why or shows(screen.status(screen.facts(False)), "the status") or lit(110)


def covered():
    """The setup over an application, which must not notice: its page, its light and its touches are its own again
    however the setup ends."""
    finger = Touch()
    mirror = subprocess.Popen(["sh", "-c", "exec 3< /dev/fb0; exec sleep 300"])     # it only looks, all the time
    with Application() as it:
        time.sleep(2)
        hand = screen.touch_panel()             # the application's
        write(STATE, json.dumps(EXAMPLES["waiting"]))
        until(lambda: os.path.exists(screen.COVERED))
        it.wants(60)                            # while the first picture is being drawn: for later
        run("sh", "-c", "exec 3< /dev/fb0")     # and somebody takes a picture of the screen
        why = show_setup("waiting") or lit(10)  # no brighter than it was, and dimmed at once: somebody may be sleeping
        if why or in_sight() == it.page:
            return why or "it is drawn on the application's page"
        finger.touch()
        why = lit(110, 2)
        if touched(hand):
            why = why or "the application has been touched"
        shown = in_sight()
        run("sh", "-c", "exec 3< /dev/fb0; sleep 1")            # somebody takes a picture of the screen
        time.sleep(1)
        why = why or lit(110, 2) or ("" if in_sight() == shown else "a picture was taken, and the setup has moved")
        shutil.rmtree(os.path.dirname(STATE), ignore_errors=True)               # the setup closes
        why = why or it.back(60)
        finger.touch()
        if not why and not touched(hand):
            why = "the application is not touched any more"
        why = why or show_setup("away") or lit(10)              # it opens again, and this program is killed
        time.sleep(0.5)                         # the service has to know that the light it sees is its own
        it.wants(10)                            # which is what it has now, but asked for
        time.sleep(0.5)
        run("systemctl", "kill", "-s", "KILL", UNIT)
        why = why or it.back(10) or shows(screen.setup(EXAMPLES["away"]), "away, after the kill", 30)
        run("systemctl", "stop", UNIT)          # and stopped
        why = why or it.back(10)
        framebuffer = screen.Framebuffer()      # and killed with all of its unit: this is what it leaves
        framebuffer.look()
        framebuffer.show((it.page + 1) % framebuffer.pages)
        framebuffer.close()
        write(screen.COVERED, f"{it.page} 55 {it.program.pid}\n")
        shutil.rmtree(os.path.dirname(STATE), ignore_errors=True)
        run("systemctl", "reset-failed", UNIT)
        run("systemctl", "start", UNIT)
        why = why or it.back(55)
        write(STATE, json.dumps(EXAMPLES["waiting"]))           # it closes while the first picture is being drawn
        until(lambda: os.path.exists(screen.COVERED))
        shutil.rmtree(os.path.dirname(STATE))
        why = why or it.back(55) or show_setup("away")
        shown = in_sight()
    with Application() as it:                   # the application starts again: it draws on the page in sight
        why = why or shows(screen.setup(EXAMPLES["away"]), "away, over another application")
        if not why and in_sight() == shown:
            why = "two are drawing on the same page"
    os.close(hand)
    finger.leave()
    mirror.kill()
    mirror.wait()
    last = show_setup("failed")                 # for the checks after this one, whatever has happened in it
    return why or last


def in_passing():
    """Somebody writes in the framebuffer and closes it."""
    run("sh", "-c", "head -c 5000000 /dev/urandom > /dev/fb0")
    return shows(screen.setup(EXAMPLES["failed"]), "failed")


class Touch:
    """A touch panel with the name of the device's."""

    def __init__(self):
        self.file = os.open("/dev/uinput", os.O_WRONLY)
        fcntl.ioctl(self.file, 0x40045564, 1)                   # UI_SET_EVBIT, EV_KEY
        fcntl.ioctl(self.file, 0x40045565, 0x14a)               # UI_SET_KEYBIT, BTN_TOUCH
        os.write(self.file, b"goodix-ts".ljust(1116, b"\0"))    # struct uinput_user_dev
        fcntl.ioctl(self.file, 0x5501)                          # UI_DEV_CREATE
        time.sleep(1)

    def touch(self):
        for down in (1, 0):
            os.write(self.file, struct.pack("qqHHi", 0, 0, 1, 0x14a, down) + struct.pack("qqHHi", 0, 0, 0, 0, 0))

    def leave(self):
        os.close(self.file)


def touched(panel):
    """Has a touch arrived to who reads the panel here?"""
    time.sleep(0.2)
    try:
        return bool(os.read(panel, 4096))
    except BlockingIOError:
        return False


def shut_in():
    """It may write in its own folder and to the backlight, and nowhere else."""
    mounts = {line.split()[4]: line.split()[5].split(",") for line in read(f"/proc/{pid()}/mountinfo").splitlines()}
    places = [place for place in ("/", "/run", "/sys", "/proc/sys") if "ro" not in mounts.get(place, ())]
    return f"it can write in {places}" if places else ""


def light():
    """The setup goes down to 10 and the status to 0. A touch makes them bright, and so does somebody who enters the
    code; a setup that opens and closes by itself, as it does at night when the router is off, does not."""
    finger = Touch()                            # the service has started before there is a panel
    why = lit(10, DARK_AFTER + 5)
    finger.touch()
    why = why or lit(110, 2) or lit(10, DARK_AFTER + 5)
    os.remove(STATE)
    why = why or shows(screen.status(screen.facts(False)), "the status") or lit(0, 2)
    why = why or show_setup("waiting") or lit(10, 2) or show_setup("wifi-connected") or lit(110, 2)
    why = why or lit(10, DARK_AFTER + 5)
    for name, away in ("wifi-connected", True), ("wifi-connected", False), ("wifi", False):
        # the phone sleeps, and is back; then the router goes: nobody is there
        why = why or show_setup(name, away=away) or time.sleep(0.5) or lit(10, 0)
    os.remove(STATE)
    why = why or lit(0, DARK_AFTER + 5)
    finger.touch()
    return why or lit(110, 2)


def idle():
    """Twenty seconds in which nothing happens. It should sleep through them; twice is for an address that is renewed.
    One change of the network just before or meanwhile is a question to the system, which wakes it ten times and more:
    then the next twenty seconds have to be quiet. What wakes it again and again does not pass.
    The memory is what it uses here, 13 MB, and a quarter more: an application needs the rest."""
    def spent():
        status, times = read(f"/proc/{pid()}/status"), read(f"/proc/{pid()}/stat").split()[13:17]
        return int(re.search(r"\nvoluntary_ctxt_switches:\s+(\d+)", status)[1]), sum(map(int, times)) * 10
    if why := lit(0, DARK_AFTER + 5):
        return why
    for _ in range(2):
        before = spent()
        time.sleep(20)
        times, used = (now - then for now, then in zip(spent(), before))
        if times <= 2 and used <= 10:
            break
    return "" if times <= 2 and used <= 10 and memory() < 16000 else f"woken {times} times, {used} ms, {memory()} kB"


def stops():
    """At once, and dark; but not when the screen is an application's."""
    start = time.monotonic()
    run("systemctl", "stop", UNIT)
    seconds, why = time.monotonic() - start, lit(0, 0)
    run("systemctl", "start", UNIT)
    why = why or lit(110)
    with Application() as it:
        time.sleep(3)
        run("systemctl", "stop", UNIT)
        why = why or it.disturbed()
    result = run("systemctl", "show", "-P", "Result", UNIT)
    run("systemctl", "start", UNIT)             # for when the machine is switched off, which must not wait for it
    return why or ("" if seconds < 3 and result == "success" else f"{result}, after {seconds:.1f} s")


# --- the machine: a framebuffer as the device's, 480x960 upright with three pages, 32 bits, the second page in sight
# Do not rmmod vfb: the kernel lets it go even while a program has it open, and stops when that program ends.

run("systemctl", "stop", UNIT, *(f"thinksmart-setup{part}" for part in ("-boot.service", "-watch.timer", ".service")))
for module in f"vfb.ko vfb_enable=1 videomemorysize={3 * PAGE}", "uinput.ko":
    why_not = run("insmod", *f"/tmp/screen/{module}".split())
    if why_not and "File exists" not in why_not:        # it does, when this is run twice
        sys.exit(f"FAIL  {why_not}")
if not os.path.exists("/dev/screen-test"):
    os.mknod("/dev/screen-test", 0o600 | stat.S_IFCHR, os.stat("/dev/fb0").st_rdev)
fb = os.open("/dev/screen-test", os.O_RDWR)
wanted_shape = bytearray(fcntl.ioctl(fb, 0x4600, bytes(160)))
struct.pack_into("8I", wanted_shape, 0, 480, 960, 480, 2880, 0, 960, 32, 0)
fcntl.ioctl(fb, 0x4601, bytes(wanted_shape))
eye = mmap.mmap(fb, 3 * PAGE)
eye[:] = bytes(3 * PAGE)
write(f"{HERE}/backlight/max_brightness", "255")
write(LIGHT, "0")
write(f"{HERE}/settings", f"BRIGHTNESS=110\nDIM_BRIGHTNESS=10\nOFF_AFTER_MINUTES={DARK_AFTER / 60}\n")
write(f"/run/systemd/system/{UNIT}.d/test.conf",
      f"[Service]\nEnvironment=ECHOSHOW_SCREEN_STATE={STATE} ECHOSHOW_SCREEN_BACKLIGHT={HERE}/backlight\n"
      f"EnvironmentFile={HERE}/settings\nReadWritePaths={HERE}\n")
run("systemctl", "daemon-reload")

bad = 0
for name, check in (
        ("without a framebuffer it is not started", without),
        ("it starts: the status, turned, in its place, and then the light", starts),
        ("it can change nothing else", shut_in),
        ("it asks the kernel for the page, once, for an application too", asks),
        ("the status says the truth", truth),
        ("the status follows the network", network),
        ("the setup in place of the status, and back", follows_setup),
        ("the QR code is the one of the setup's network", qr),
        ("the code of the setup is there, with its network and address", way_in),
        ("a state.json that makes no sense", nonsense),
        ("nothing leaves the screen, or covers something else", leaves_nothing_out),
        ("the colours in the device's order", device_colours),
        ("an application has the screen for itself, and then the picture is back", application),
        ("the setup covers an application, which does not notice", covered),
        ("somebody writes in the framebuffer in passing", in_passing),
        ("faint, dark, and bright again for somebody who is there", light),
        ("nothing to do when nothing changes", idle),
        ("it stops at once, dark, unless an application has the screen", stops)):
    began = time.monotonic()
    try:
        problem = check()
    except Exception as error:                  # the others are tried all the same
        problem = f"{type(error).__name__}: {error}"
    if problem:
        problem += "\n" + run("journalctl", "-q", "-b", "-o", "cat", "-u", UNIT, "-n", "10")
    print(f"FAIL  {name}\n" + textwrap.indent(problem, " " * 6) if problem else f"ok    {name}",
          *[f"({time.monotonic() - began:.1f} s)"] if "-v" in sys.argv else [], flush=True)
    bad += bool(problem)
sys.exit(1 if bad else 0)
