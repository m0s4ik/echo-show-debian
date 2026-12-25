# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# What image/build.sh and tests/qemu.sh run in: Debian 13 with the tools to make a Debian file system, an initramfs
# and an Android boot image, a compiler for the one small program of ours, and QEMU to try the result, with an access
# point (hostapd) and the DHCP client of a phone (in busybox) to send into it: for arm64, as the machine in QEMU, whatever
# this runs on. Every one of them is Debian's own package.
FROM debian:trixie@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c
RUN apt-get update -q \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
      mmdebstrap ca-certificates e2fsprogs e2fsck-static busybox-static cpio xz-utils zstd mkbootimg python3 git \
      systemd nftables udev fdisk gcc libc6-dev qemu-system-arm openssh-client \
 && dpkg --add-architecture arm64 && apt-get update -q && cd /opt && apt-get download hostapd:arm64 busybox-static:arm64 \
 && mv hostapd_* hostapd.deb && mv busybox-static_* busybox.deb \
 && rm -rf /var/lib/apt/lists/*
