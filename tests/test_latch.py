#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 the echo-show-debian contributors
"""echoshow-audio with the latch of the Echo Show 5, 2nd generation (gpio-privacy), made of files and a pipe. No device, no
root, nothing but Python: ./tests/test_latch.py. That of the 1st generation is in in-guest-mute.py.
"""
import os
import pathlib
import struct
import subprocess
import tempfile
import threading
import time
import unittest

SERVICE = pathlib.Path(__file__).resolve().parent.parent / "devices/checkers/rootfs/usr/local/sbin/echoshow-audio"
EVENT = struct.Struct("llHHi")


class Latch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at = pathlib.Path(folder.name)
        self.device = self.at / "input/input0"
        for name in "input/input0/device", "input/input0/event0", "dev", "kept", "bin":
            (self.at / name).mkdir(parents=True)
        (self.device / "name").write_text("gpio-privacy-state\n")
        self.state = self.device / "device/state"
        self.state.write_text("0\n")
        os.mkfifo(self.device / "device/enable")
        os.mkfifo(self.at / "dev/event0")
        self.pipe = os.open(self.at / "dev/event0", os.O_RDWR)
        self.addCleanup(os.close, self.pipe)
        self.mixer, self.switch = self.at / "mixer", self.at / "switch"
        self.mixer.write_text("")
        (self.at / "bin/amixer").write_text(f'#!/bin/sh\necho "$*" >> {self.mixer}\n')
        (self.at / "bin/amixer").chmod(0o755)
        (self.at / "settings").write_text("MICROPHONE_GAIN=15\n")
        self.asked = 0
        self.takes = True
        threading.Thread(target=self.enable, daemon=True).start()

    def enable(self):
        while True:
            try:
                with open(self.device / "device/enable", encoding="ascii") as f:
                    if f.read() == "1":
                        self.asked += 1
                        if self.takes:
                            self.state.write_text("1\n")
            except OSError:
                return

    def start(self):
        environment = dict(os.environ, INPUT=str(self.at / "input"), DEV=str(self.at / "dev"), SETTINGS=str(self.at / "settings"),
                           STATE_DIRECTORY=str(self.at / "kept"), PATH=f"{self.at}/bin:/usr/bin:/bin")
        self.switch.write_bytes(b"")
        # the switch is the file 3, as when systemd has kept it: what is written there is what programs would be told
        service = subprocess.Popen(["sh", "-c", f'LISTEN_PID=$$ exec python3 "{SERVICE}" 3>>"{self.switch}"'], env=environment,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (service.kill(), service.wait()))
        self.until(lambda: self.told())
        return service

    def until(self, what):
        end = time.monotonic() + 5
        while not what():
            self.assertLess(time.monotonic(), end, "it never came")
            time.sleep(0.02)

    def told(self):
        """The values of the switch so far: 1 when the microphones are on."""
        data = self.switch.read_bytes()
        events = [EVENT.unpack_from(data, at) for at in range(0, len(data) - EVENT.size + 1, EVENT.size)]
        return [value for _, _, kind, code, value in events if (kind, code) == (5, 4)]

    def press(self, state):
        self.state.write_text(f"{state}\n")
        os.write(self.pipe, EVENT.pack(0, 0, 5, 14, state) + EVENT.pack(0, 0, 0, 0, 0))

    def test_off_and_on(self):
        self.start()
        self.assertEqual(self.told(), [1])
        self.assertIn("'ADC_A MICPGA Volume Ctrl' 30", self.mixer.read_text())
        self.assertNotIn("DAC", self.mixer.read_text())
        self.mixer.write_text("")
        self.press(1)
        self.until(lambda: self.told() == [1, 0])
        self.assertEqual(self.mixer.read_text(), "")            # without power they take nothing
        self.assertTrue((self.at / "kept/muted").exists())
        self.press(0)
        self.until(lambda: self.told() == [1, 0, 1])
        self.assertIn("'ADC_A MICPGA Volume Ctrl' 30", self.mixer.read_text())
        self.assertFalse((self.at / "kept/muted").exists())
        self.assertEqual(self.asked, 0)                         # the kernel does it, not the service

    def test_muted_stays_muted_without_electricity(self):
        (self.at / "kept/muted").write_text("another start")
        self.start()
        self.assertEqual((self.told(), self.asked), ([0], 1))

    def test_a_finger_while_the_service_was_away(self):
        service = self.start()
        self.press(1)
        self.until(lambda: self.told() == [1, 0])
        service.kill()
        service.wait()
        self.state.write_text("0\n")
        self.start()
        self.assertEqual((self.told(), self.asked), ([1], 0))

    def test_a_latch_that_does_not_take(self):
        self.takes = False
        (self.at / "kept/muted").write_text("another start")
        self.start()
        self.assertEqual((self.told(), self.asked), ([1], 1))   # never "off" while they can hear

    def test_starts_muted(self):
        self.state.write_text("1\n")
        self.start()
        self.assertEqual((self.told(), self.mixer.read_text()), ([0], ""))
        self.press(0)
        self.until(lambda: self.told() == [0, 1])
        self.assertIn("MICPGA", self.mixer.read_text())


if __name__ == "__main__":
    unittest.main()
