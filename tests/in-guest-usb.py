#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""The way in through the USB port, tried from the other end of the cable (tests/qemu.sh sends this into the machine):
the kernel of the test has a USB device port that is plugged into the machine itself (dummy_hcd), so /dev/ttyACM0 is what
a computer sees of the serial console on /dev/ttyGS0, and enx06... its end of the network.
"""
import os
import re
import select
import subprocess
import sys
import termios
import time
import tty

PASSWORD = "only for this test"
HERE = "169.254.77.7"       # the computer's address
ASK = """if True:
    import socket, struct, sys
    address, here, name = sys.argv[1:]
    with socket.create_connection((address, 22), 5) as ssh:
        assert ssh.recv(4) == b"SSH-", "something else answers"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(5)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(here))
        words = b"".join(bytes([len(word)]) + word.encode() for word in (name, "local", ""))
        s.sendto(struct.pack(">6H", 1, 0, 1, 0, 0, 0) + words + struct.pack(">2H", 1, 1), ("224.0.0.251", 5353))
        assert socket.inet_aton(address) in s.recv(1500), "the name is another address"
"""


def send(port, line):
    data = line.encode() + b"\n"
    while data:
        try:
            data = data[os.write(port, data):]
        except BlockingIOError:
            time.sleep(0.1)


def listen(port, seconds):
    return os.read(port, 4096).decode("utf-8", "replace") if select.select([port], [], [], seconds)[0] else ""


def talk(steps, seconds=60):
    """Waits for each text on the console and types what follows it; returns what never came."""
    port = os.open("/dev/ttyACM0", os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    tty.setraw(port, termios.TCSANOW)
    text, end = "", time.monotonic() + seconds
    try:
        # What was written before is still on its way, and until the line above it came back as if somebody had typed it:
        # Enter, as a person does, until the last thing written is the question.
        while not text.endswith("login: "):
            if time.monotonic() > end:
                return f"never a clean login prompt\n{text[-600:]}"
            send(port, "")
            while more := listen(port, 4):          # a wrong login takes three seconds to say so
                text += more
        text = "login: "
        for wanted, answer in steps:
            while not (found := re.search(wanted, text)):
                if time.monotonic() > end:
                    return f"never came: {wanted}\n{text[-600:]}"
                text += listen(port, 0.5)
            text = text[found.end():]
            if answer:
                time.sleep(0.5)     # login throws away what is typed before its question is all out
                send(port, answer)
    finally:
        termios.tcflush(port, termios.TCIOFLUSH)
        os.close(port)
    return ""


def console():
    before = open("/etc/shadow", encoding="ascii").readline().split(":")[1]     # root is the first line
    subprocess.run(["chpasswd"], input=f"root:{PASSWORD}\n", text=True, check=True)
    try:
        return talk([("login: ", "root"), ("Password: ", PASSWORD), ("# ", "echo $((40 + 2)) $(tty)"), ("42 /dev/ttyGS0", "exit"),
                     ("login: ", "")])
    finally:
        subprocess.run(["usermod", "-p", before, "root"], check=True)


def network():
    state = ""
    for _ in range(30):
        state = subprocess.run("nmcli -g GENERAL.STATE connection show usb; ip -4 -br address", shell=True, text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False).stdout
        if state.startswith("activated") and re.search(r"^usb\d+ .* 169\.254\.", state, re.M):
            return ""
        time.sleep(1)
    return state


def shell(command):
    return subprocess.run(command, shell=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          check=False).stdout


def computer():
    """The other end gives itself an address, as a Mac does by itself and Linux if told so (docs/hardware.md): ssh answers
    there, and the device to its name. In a network of its own, or the packets would not go through the cable."""
    card = next(name for name in os.listdir("/sys/class/net") if name.startswith("enx06"))
    said = shell(f"ip netns add computer && ip link set {card} netns computer && "
                 f"ip -n computer address add {HERE}/16 dev {card} && ip -n computer link set {card} up")
    try:
        for _ in range(0 if said else 30):
            address = re.search(r"169\.254\.\d+\.\d+", shell("ip -4 -br address show dev usb0"))
            said = shell(f"ip netns exec computer python3 -c '{ASK}' {address[0]} {HERE} $(hostname)") if address else "none"
            if not said:
                break
            time.sleep(1)
        return said
    finally:
        shell("ip netns delete computer")       # the card comes back


bad = 0
for what, test in (("console over USB: login, password, shell, login again", console), ("network over USB", network),
                   ("from the computer: ssh, and the name", computer)):
    why = test()
    print(f"FAIL  {what}\n" + "\n".join("      " + line for line in why.splitlines()) if why else f"ok    {what}")
    bad += bool(why)
sys.exit(1 if bad else 0)
