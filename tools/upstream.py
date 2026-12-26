#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Andrea Mattera
"""Downloads and checks what upstream.lock lists: the parts of this system that are not ours.

  tools/upstream.py fetch  [NAME...]   download them at the pinned versions (default: all) and check them
  tools/upstream.py verify [NAME...]   check what was downloaded, without the network
  tools/upstream.py check  [NAME...]   say what has moved since; changes nothing, exit status 3 if something has

They go to build/upstream/NAME, or $UPSTREAM_DIR/NAME. Python 3.11 or later, git; nothing else.
"""
import hashlib
import os
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LOCK = REPO / "upstream.lock"
DEST = Path(os.environ.get("UPSTREAM_DIR") or REPO / "build" / "upstream").resolve()


class Failed(Exception):
    pass


def git(*args, cwd=None):
    # the caller's own git settings (hooks, signing, url rewrites) have no say in what is downloaded
    env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_TERMINAL_PROMPT="0")
    if cwd:             # a source without its .git: never the repository above it, which is ours
        env["GIT_CEILING_DIRECTORIES"] = str(cwd.parent)
    done = subprocess.run(["git", *args], cwd=cwd, env=env, text=True, capture_output=True)
    if done.returncode:
        raise Failed(f"git {' '.join(args[:3])}: {done.stderr.strip()}")
    return done.stdout.strip()


def get(url, tries=5, wait=time.sleep):
    """The bytes at url. A server that is busy (429, 5xx) or does not answer is asked again, a little later each time;
    any other answer (404 above all) is final at once."""
    request = urllib.request.Request(url, headers={"User-Agent": "upstream-lock"})
    for attempt in range(1, tries + 1):
        try:
            with urllib.request.urlopen(request, timeout=60) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            if attempt == tries or not (error.code == 429 or error.code >= 500):
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries:
                raise
        wait(3 * 2 ** (attempt - 1))    # 3, 6, 12, 24 s


def sha256(data):
    return hashlib.sha256(data).hexdigest()


# --- one kind of source each: a whole git tree, or single files of a repository ------------------------------------

def git_verify(part, where):
    if not (where / ".git").exists():
        raise Failed("not downloaded")
    for what, name in (("commit", "HEAD"), ("tree", "HEAD^{tree}")):
        have = git("rev-parse", name, cwd=where)
        if have != part[what]:
            raise Failed(f"{what} is {have}, upstream.lock says {part[what]}")
    changed = git("status", "--porcelain", cwd=where)
    if changed:
        raise Failed(f"changed after the download: {changed.splitlines()[0].strip()}")


def git_fetch(part, where):
    try:
        return git_verify(part, where)
    except Failed:
        pass
    where.mkdir(parents=True, exist_ok=True)
    git("init", "-q", cwd=where)
    # a download that was cut short leaves its locks, and files that git does not know to be its own
    for lock in (where / ".git").glob("*.lock"):
        lock.unlink()
    git("fetch", "-q", "--depth", "1", part["url"], part["commit"], cwd=where)
    git("checkout", "-q", "--force", "--detach", "FETCH_HEAD", cwd=where)
    git_verify(part, where)


def git_check(part):
    line = git("ls-remote", part["url"], f"refs/heads/{part['follow']}")
    if not line:
        return [f"there is no branch {part['follow']} any more"]
    now, then = line.split()[0], part.get("seen", part["commit"])
    return [] if now == then else [f"{part['follow']} is at {now[:12]}, it was at {then[:12]}"]


def files_verify(part, where):
    for path, wanted in part["files"].items():
        file = where / Path(path).name
        if not file.is_file():
            raise Failed(f"{file.name}: not downloaded")
        have = sha256(file.read_bytes())
        if have != wanted:
            raise Failed(f"{file.name}: sha256 {have}, upstream.lock says {wanted}")
    extra = sorted({f.name for f in where.iterdir()} - {Path(p).name for p in part["files"]})
    if extra:
        raise Failed(f"files that are not in upstream.lock: {', '.join(extra)}")


def files_fetch(part, where):
    where.mkdir(parents=True, exist_ok=True)
    for path, wanted in part["files"].items():
        file = where / Path(path).name
        if file.is_file() and sha256(file.read_bytes()) == wanted:
            continue
        data = get(part["address"].format(version=part["commit"], path=path))
        if sha256(data) != wanted:
            raise Failed(f"{path}: sha256 {sha256(data)}, upstream.lock says {wanted}")
        file.write_bytes(data)
    files_verify(part, where)


def files_check(part):
    news = []
    for path, wanted in part["files"].items():
        try:
            if sha256(get(part["address"].format(version=part["follow"], path=path))) != wanted:
                news.append(f"{path} has changed on {part['follow']}")
        except urllib.error.HTTPError as error:
            if error.code != 404:           # a server that does not answer says nothing about the file
                raise
            news.append(f"{path} is not on {part['follow']}")
    return news


KINDS = {"git": (git_fetch, git_verify, git_check), "files": (files_fetch, files_verify, files_check)}


def main(argv):
    if len(argv) < 2 or argv[1] not in ("fetch", "verify", "check"):
        print(__doc__.strip(), file=sys.stderr)
        return 2
    command, names = argv[1], argv[2:]
    parts = tomllib.loads(LOCK.read_text(encoding="utf-8"))
    unknown = [n for n in names if n not in parts]
    if unknown:
        print(f"not in upstream.lock: {', '.join(unknown)}", file=sys.stderr)
        return 2
    failed = moved = False
    for name in names or parts:
        part = parts[name]
        fetch, verify, check = KINDS[part["kind"]]
        try:
            if command == "check":
                news = check(part)
                moved = moved or bool(news)
                print(f"{name}: " + ("; ".join(news) or "no news"))
            else:
                (fetch if command == "fetch" else verify)(part, DEST / name)
                print(f"{name}: ok ({part['commit'][:12]})")
        except (Failed, OSError) as error:
            print(f"{name}: {error}", file=sys.stderr)
            failed = True
    return 1 if failed else 3 if moved else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
