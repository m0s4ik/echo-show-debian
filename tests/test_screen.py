#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""The letters of the setup on the screen (echoshow-screen): how large they are from one picture to the next. Without a
device, a framebuffer or a font: only where the words are put is looked at. What is drawn is for in-guest-screen.py."""
import json
import os
import sys
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import SimpleNamespace

sys.dont_write_bytecode = True
loader = SourceFileLoader("screen", str(Path(__file__).resolve().parent.parent / "image/rootfs/usr/local/sbin/echoshow-screen"))
screen = module_from_spec(spec_from_loader("screen", loader))
loader.exec_module(screen)
# as wide as the letters of DejaVu Sans Mono, and every character is there
screen.font = lambda size, bold=False: SimpleNamespace(getlength=lambda words: len(words) * size * 0.602)
screen.printed = lambda character: character
screen.qr = lambda payload: ("#" * 29,) * 29 if payload else None
EXAMPLES = screen.examples()
VOICES = "installing v0.6.0, a few minutes ({}): Vosk models for the reflexes"


def size(items):
    """The letters of the checklist, or of the way in: those of its first mark or number."""
    return next(item[6] for item in items if item[0] == "text" and (item[5].startswith("[") or item[5] == "1"))


def installing(detail, percent=None, state="active", **more):
    """The last step of the setup, with the application at this point."""
    example = EXAMPLES["finish-apps"]
    app = example["checklist"][-1] | {"detail": detail, "percent": percent, "state": state} | more
    return example | {"checklist": example["checklist"][:-1] + [app]}


class Letters(unittest.TestCase):
    def sizes(self, *states):
        """Of the pictures of a setup, one after the other."""
        kept = {}
        return [size(screen.setup(state, kept)) for state in states]

    def test_an_installation_has_one_size(self):
        """Seen on the device: they grew and shrank with every line of the installer."""
        begins = EXAMPLES["finish-login"]
        states = [begins, installing("", state="pending"), installing("starting"),
                  installing("looking for the latest release"),
                  *(installing("downloading v0.6.0", percent) for percent in range(101)),
                  installing("checking sha256"), installing("unpacking v0.6.0"),
                  installing("installing v0.6.0, a few minutes"),
                  *(installing(VOICES.format(f"{s // 60}:{s % 60:02d}")) for s in range(0, 700, 2)),
                  installing("installing v0.6.0, a few minutes (11:42): " + "w" * 48),
                  installing("", state="done")]
        self.assertEqual(len(set(self.sizes(*states))), 1)
        # each on its own too, whenever this program has started
        self.assertEqual({self.sizes(state)[0] for state in states[:-1]}, set(self.sizes(begins)))

    def test_they_never_grow_again(self):
        trying, wrong = EXAMPLES["wifi-trying"], EXAMPLES["wifi-error"]
        first, small, after = self.sizes(trying, wrong, trying)
        self.assertGreater(first, small)
        self.assertEqual(small, after)
        self.assertGreater(self.sizes(trying)[0], small)              # it is not that they are always so small
        failed = installing("", state="error", error="https://downloads.example.org/" + "a" * 300) | {"state": "failed"}
        before, small, after = self.sizes(installing("starting"), failed, installing("starting"))
        self.assertGreater(before, small)
        self.assertEqual(small, after)                                # "retry"

    def test_nor_those_of_the_way_in(self):
        away, closes = EXAMPLES["away"], EXAMPLES["away-closes"]
        first, small, after = self.sizes(away, closes, away)
        self.assertGreater(first, small)
        self.assertEqual(small, after)
        steps = self.sizes(EXAMPLES["wifi"], closes, EXAMPLES["wifi"])
        self.assertEqual(steps[0], steps[2])                          # each has its own

    def test_lines_left_out_come_back(self):
        """A list too long for the smallest letters loses its first lines, and only while it is too long."""
        example = EXAMPLES["long-error"]
        many = example | {"checklist": example["checklist"] * 4}
        kept = {}
        words = [[item[5] for item in screen.setup(state, kept) if item[0] == "text"] for state in (many, example)]
        self.assertEqual([lines.count("wifi") for lines in words], [1, 1])
        self.assertLess(words[0].count("login"), 4)

    def test_a_new_setup_begins_anew(self):
        kept = {}
        large = size(screen.setup(EXAMPLES["wifi"], kept))
        screen.setup(EXAMPLES["wifi-error"], kept)
        screen.setup(EXAMPLES["starting"], kept)
        self.assertEqual(size(screen.setup(EXAMPLES["wifi"], kept)), large)

    def test_the_service_keeps_them_as_long_as_the_setup_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            screen.STATE = os.path.join(folder, "state.json")
            service = object.__new__(screen.Screen)
            service.watches, service.state, service.sizes = SimpleNamespace(add=lambda *_: None), None, {}

            def shows(state):
                Path(screen.STATE).write_text(json.dumps(state), encoding="utf-8")
                service.read_state()
                return size(screen.setup(service.state, service.sizes))
            large, small, still = (shows(EXAMPLES[name]) for name in ("wifi", "wifi-error", "wifi"))
            os.remove(screen.STATE)
            service.read_state()
            self.assertEqual((shows(EXAMPLES["wifi"]), still), (large, small))
            self.assertGreater(large, small)


if __name__ == "__main__":
    unittest.main()
