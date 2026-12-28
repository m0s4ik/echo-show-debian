#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""Would the bootloader of this board start this boot image? Run by image/build.sh, and before every flash:

  devices/checkers/check-boot.py boot.img

An image outside these rules is not refused: the device stops at its logo and says nothing. They come from the images
that are known to start and from the code of the bootloader of the MT8163 boards; docs/boot.md has each with its reason.
"""
import lzma
import os
import shlex
import struct
import sys
import zlib

PARTITION = 16 << 20
LOADED_AT = (0x40080000, 0x69244E00, 0x48000000)    # kernel, initramfs, device tree and command line
KERNEL_MAX = 0x1C00000                              # what it unpacks at most
TREES_MAX = 0x177001                                # how far from the end of the kernel it looks for device trees
# One of them is chosen by the root property "version". The board is the folder this file is called from: that of cronos is a
# link to it.
TREES = {
    "checkers": ["proto", "hvt", "evt", "dvt", "pvt"],
    "cronos": ["proto", "hvt", "evt", "dvt", "dvt_3_1", "dvt_3_2", "dvt_3_3", "pvt", "pvt_4_1", "pvt_4_2", "pvt_4_3"],
}[os.path.basename(os.path.dirname(os.path.abspath(__file__)))]
CMDLINE_MAX = 150                                   # of 1024 with its own words, written without checking the room

bad = 0


def check(what, ok, seen=""):
    global bad
    print(f"{'ok   ' if ok else 'FAIL '} {what}{f' ({seen})' if seen != '' else ''}")
    bad += not ok


def tree_version(tree):
    """The root property "version" of a flattened device tree."""
    structure, strings = struct.unpack(">II", tree[8:16])
    at, depth = structure, 0
    while True:
        token, at = struct.unpack(">I", tree[at:at + 4])[0], at + 4
        if token == 1:                              # a node: only the root is of interest, and its properties come first
            depth += 1
            if depth > 1:
                return "?"
            at = (tree.index(b"\0", at) + 4) & ~3
        elif token == 3:                            # a property
            size, name = struct.unpack(">II", tree[at:at + 8])
            value = tree[at + 8:at + 8 + size]
            if tree[strings + name:].startswith(b"version\0"):
                return value.rstrip(b"\0").decode()
            at = (at + 8 + size + 3) & ~3
        elif token != 4:
            return "?"


def unpack(packed):
    """The archive inside an initramfs; nothing when it is damaged, or closed by xz in a way the kernel does not know."""
    unpacker = zlib.decompressobj(31) if packed.startswith(b"\x1f\x8b") else lzma.LZMADecompressor()
    try:
        archive = unpacker.decompress(packed)
    except (zlib.error, lzma.LZMAError):
        return b""
    known = getattr(unpacker, "check", lzma.CHECK_NONE) in (lzma.CHECK_NONE, lzma.CHECK_CRC32)
    return archive if unpacker.eof and known and archive.startswith(b"0707") else b""


def boot_conf(archive):
    """The settings of our first program (image/initramfs/init); none when it is somebody else's."""
    at = 0
    while archive[at:at + 6] == b"070701":
        size, name_size = int(archive[at + 54:at + 62], 16), int(archive[at + 94:at + 102], 16)
        name, data = archive[at + 110:at + 109 + name_size], (at + 110 + name_size + 3) & ~3
        if name in (b"etc/boot.conf", b"./etc/boot.conf"):
            lines = archive[data:data + size].decode().splitlines()
            return dict(shlex.split(line)[0].split("=", 1) for line in lines if "=" in line)
        at = (data + size + 3) & ~3
    return {}


image = open(sys.argv[1], "rb").read()
magic, kernel_size, kernel_at, initramfs_size, initramfs_at, second_size, _, tags_at, page, header = struct.unpack(
    "<8s9I", image[:44])
cmdline = image[64:576].rstrip(b"\0").decode()
more_cmdline = image[608:1632].rstrip(b"\0")
check("Android boot image, header version 0, pages of 2048", magic == b"ANDROID!" and header == 0 and page == 2048)
check("where it is loaded", (kernel_at, initramfs_at, tags_at) == LOADED_AT, f"{kernel_at:#x} {initramfs_at:#x} {tags_at:#x}")
check("64-bit kernel asked for, first on the command line", cmdline.startswith("bootopt=64S3,32N2,64N2 "))
check(f"command line of {CMDLINE_MAX} characters at most", len(cmdline) <= CMDLINE_MAX and not more_cmdline, len(cmdline))
if bad:
    sys.exit(1)


def pages(size):
    return (size + page - 1) // page * page


end = page + pages(kernel_size) + pages(initramfs_size)
# The bootloader wants room for one page more than the image has. A copy of the whole partition is a boot image too, and
# after the image it may hold the end of a longer one that was there before.
check("fits in the partition, nothing after the initramfs", second_size == 0 and end <= len(image) <= PARTITION and
      end + page <= PARTITION and (len(image) == PARTITION or not any(image[end:])), end)

kernel = image[page:page + kernel_size]
initramfs = image[page + pages(kernel_size):][:initramfs_size]
check("kernel packed with gzip", kernel.startswith(b"\x1f\x8b\x08"))
unpacker = zlib.decompressobj(31)
unpacked = unpacker.decompress(kernel)
offset = struct.unpack("<Q", unpacked[8:16])[0]
check("arm64 kernel, not too big", unpacked[56:60] == b"ARM\x64" and offset == 0x80000 and len(unpacked) <= KERNEL_MAX, len(unpacked))

rest, versions, mixed = unpacker.unused_data, [], False
check("device trees at the end of the kernel, within reach", 0 < len(rest) <= TREES_MAX, len(rest))
while rest.startswith(b"\xd0\x0d\xfe\xed"):
    size = struct.unpack(">I", rest[4:8])[0]
    if size > len(rest):                            # cut short: what is left fails the check below
        break
    versions.append(tree_version(rest[:size]))
    mixed |= b"amzn,mic-downmix\0" in rest[:size]
    rest = rest[size:]
check("the device trees of this board, nothing after them", versions == TREES and not rest, " ".join(versions))
archive = unpack(initramfs)
check("initramfs packed with gzip, or xz with crc32, whole", archive, len(initramfs))
if settings := boot_conf(archive):                  # one of ours
    check("the two microphones apart", not mixed)
    print(f"      it looks for Debian in: partition {settings['ROOT_PARTITION']}, "
          f"{'folder ' + settings['ROOT_DIR'] if settings['ROOT_DIR'] else 'the whole of it'}")
elif mixed:                                         # not a rule of the bootloader: other systems start like this
    print("      the two microphones arrive mixed into one")
sys.exit(1 if bad else 0)
