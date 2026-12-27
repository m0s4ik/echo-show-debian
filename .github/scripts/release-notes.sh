#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# The notes a draft starts with: what is true of every release, and the commits since the one before (for a version that is
# not a candidate, the last one that was not either). What the commits mean for who uses it, and what was tried on a device,
# is written by a person before publishing.
# Usage: .github/scripts/release-notes.sh VERSION DIR RUN   (DIR: the files of the release; RUN: the page of the workflow)
set -euo pipefail
VERSION=$1 DIR=$2 RUN=$3
REPO=https://github.com/m0s4ik/echo-show-debian
here=$REPO/blob/$VERSION
archive=$(cd "$DIR" && ls linux-*-source.tar.xz)
skip=(--exclude "$VERSION")
[[ $VERSION == *-rc* ]] || skip+=(--exclude '*-rc*')
before=$(git describe --tags --abbrev=0 --match 'v[0-9]*' "${skip[@]}" HEAD 2> /dev/null || true)

cat <<NOTES
<!-- A draft made by GitHub, which nobody has read yet. Before publishing: say what is new for who uses it, and what was
tried on a real device. The comments like this one are not shown. -->
**Debian 13 for the Amazon Echo Show 5, 1st generation** (2019, \`checkers\`): systemd, apt, ssh, nothing of Android left running.

## New${before:+ since $before}

<!-- the commits, as they are -->
$(git log --no-merges --reverse --format='- %s' "${before:+$before..}HEAD")

## Install

**The device has to be unlocked already**, by hand, with [its author's guide on XDA](https://xdaforums.com/t/unlock-root-twrp-unbrick-amazon-echo-show-5-1st-gen-2019-checkers.4762900/). That erases it, can leave it dead for good if it is interrupted, and does not work with every version of Fire OS. It is not part of this project, and none of its files are here. No other Echo Show is supported.

On a Mac or a Linux computer, with the device's power supply and a micro-USB cable that carries data:

\`\`\`
curl -fsSL https://raw.githubusercontent.com/m0s4ik/echo-show-debian/main/tools/install.sh | sh -s -- --release $VERSION
\`\`\`

It says what it will do and waits for Enter, and asks before it writes \`boot\`, the only partition it touches. Keep the folder with the copies that it makes: it is the way back. The guide: [docs/install.md]($here/docs/install.md).

## Tested, and not

**This image**: [built and tried by GitHub]($RUN) from the commit of this tag. It was started in QEMU, on a kernel of the same source without the drivers of the hardware, both in its own folder and in another one, with the setup from a simulated phone and an application from made-up releases; and in every case in which Debian cannot start. The installer was tried with a made-up device.

**Not tried on a real device**: this image. <!-- or what was tried, on which day -->

## Files

- \`boot.img\`, \`rootfs.tar.gz\`: the kernel and the system. Nothing of anyone is inside. The firmware of the Wi-Fi chip is not there either: the installed system takes it from your own device.
- \`boot-rescue.img\`: the same kernel, stopped at a shell on the USB port.
- \`$archive\`: the complete source of the kernel and of the Wi-Fi and Bluetooth drivers, every patch, the configuration and the build scripts (GPL-2.0).
- \`packages.txt\`: the Debian packages inside, with versions (their source: [snapshot.debian.org](https://snapshot.debian.org)); \`build.txt\`: what the kernel was made from.
- \`SHA256SUMS\`: the checksums of all of them.

What may be passed on, and under which terms: [docs/redistribution.md]($here/docs/redistribution.md). Who did what: [CREDITS.md]($here/CREDITS.md).

<sub>Not affiliated with or endorsed by Amazon. Echo and Echo Show are trademarks of their owner.</sub>
NOTES
