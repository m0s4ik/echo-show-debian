#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
# Debian on an Echo Show 5 that is already unlocked, in one command: fetches install.py (next to this file in the
# repository) and what it needs, and runs it with the arguments given here. What it does and asks: docs/install.md.
#
#   curl -fsSL https://raw.githubusercontent.com/m0s4ik/echo-show-debian/main/tools/install.sh | sh
#   ... | sh -s -- --restore                     arguments go after "sh -s --"
#
# The answers are read from the terminal, not from the pipe this script comes through.
set -eu

REF=${ECHO_SHOW_REF:-main}
FROM=${ECHO_SHOW_FROM:-https://raw.githubusercontent.com/m0s4ik/echo-show-debian/$REF}

PY=                                 # what is called python3 can be older than another one that is there
for p in python3 python3.15 python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 python; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        PY=$p
        break
    fi
done
if [ -z "$PY" ]; then
    echo "Python 3.9 or newer is needed and was not found."
    echo "  macOS: brew install python   (or https://www.python.org/downloads/)"
    echo "  Debian, Ubuntu: sudo apt install python3"
    exit 1
fi
command -v curl >/dev/null 2>&1 || { echo "curl is needed and was not found."; exit 1; }

# a folder of its own: next to the script Python also looks for its modules, and /tmp is everybody's
dir=$(mktemp -d "${TMPDIR:-/tmp}/echo-show-install.XXXXXX")
trap 'rm -rf "$dir"' EXIT
trap 'exit 130' INT TERM
mkdir -p "$dir/tools" "$dir/devices/checkers"
for f in tools/install.py devices/checkers/check-boot.py; do
    if ! curl -fsSL "$FROM/$f" -o "$dir/$f"; then
        echo "Could not download $FROM/$f: check the connection and run this again."
        exit 1
    fi
done
# how install.py is run again, for the lines it tells the person to use
export ECHO_SHOW_COMMAND="curl -fsSL $FROM/tools/install.sh | sh -s --"
if (exec </dev/tty) 2>/dev/null; then
    "$PY" "$dir/tools/install.py" "$@" </dev/tty
else
    "$PY" "$dir/tools/install.py" "$@"
fi
