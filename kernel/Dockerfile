# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# The compiler for this 4.9 vendor tree: GCC 8.3 of Debian 10, native on arm64, cross on x86_64. Newer compilers stop
# on the vendor drivers. Debian 10 lives in the archive and does not change any more, so this image does not either.
FROM debian:10@sha256:58ce6f1271ae1c8a2006ff7d3e54e9874d839f573d8009c20154ad0f2fb0a225
RUN printf 'deb http://archive.debian.org/debian buster main\ndeb http://archive.debian.org/debian-security buster/updates main\n' > /etc/apt/sources.list \
 && printf 'Acquire::Check-Valid-Until "false";\n' > /etc/apt/apt.conf.d/90archive \
 && cross=$([ "$(dpkg --print-architecture)" = arm64 ] || echo gcc-aarch64-linux-gnu) \
 && apt-get update -q \
 && apt-get install -y -q --no-install-recommends gcc libc6-dev make bc bison flex libssl-dev libelf-dev python perl \
      kmod cpio git ca-certificates xz-utils device-tree-compiler $cross \
 && rm -rf /var/lib/apt/lists/*
