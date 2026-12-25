#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# One number for all that the kernel of a board is made from: script, options and patches of this folder, settings of the
# board, sources pinned in upstream.lock. kernel/build.sh writes it in build.txt, next to the kernel. After a change here, or
# after a "git pull", the kernel in build/ is still the old one: who uses it looks at the number first.
#
#   kernel/made-from.sh BOARD              print it
#   kernel/made-from.sh BOARD BUILD_TXT    stop if the kernel of that file is made from something else
set -euo pipefail
cd "$(dirname "$0")/.."
now=$({
    cat "devices/$1/board.env"
    find kernel \( -name build.sh -o -name Dockerfile -o -name '*.config' -o -name '*.patch' \) -print0 | LC_ALL=C sort -z | xargs -0 cat
    awk '/^\[/ { on = !/^\[setup/ } on && /^(commit|")/' upstream.lock
} | sha256sum | cut -c1-16)
if [ -z "${2:-}" ]; then echo "$now"; exit; fi
grep -qsx "made from $now" "$2" || { echo "the kernel of $1 is not made from what is here now: ./kernel/build.sh $1" >&2; exit 1; }
