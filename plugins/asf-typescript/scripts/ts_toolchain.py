#!/usr/bin/env python3
"""The pack's own ESLint: one `npm ci` per lock file into the user cache, shared by every project.

  python3 ts_toolchain.py install   install synchronously (prints the cache directory)
  python3 ts_toolchain.py status    print `ready <dir>` or `missing <dir>`

ASF_TS_CACHE_DIR overrides the cache directory; ASF_TS_NO_INSTALL=1 turns the background install off.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import time

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
DEPS_DIR = os.path.join(SCRIPTS, "eslint")
DEPS_FILES = ("package.json", "package-lock.json")
INSTALL_STALE_SECONDS = 600


def lock_hash():
    digest = hashlib.sha256()
    for name in DEPS_FILES:
        path = os.path.join(DEPS_DIR, name)
        if os.path.isfile(path):
            with open(path, "rb") as handle:
                digest.update(handle.read())
    return digest.hexdigest()[:12]


def cache_dir():
    override = os.environ.get("ASF_TS_CACHE_DIR")
    if override:
        return os.path.abspath(override)
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "agentic-sdd-flow", "asf-typescript", lock_hash())


def is_ready(cache=None):
    cache = cache or cache_dir()
    return (os.path.isfile(os.path.join(cache, ".ready"))
            and os.path.isfile(os.path.join(cache, "node_modules", "eslint", "package.json")))


def _marker(cache):
    return cache.rstrip(os.sep) + ".installing"


def is_installing(cache=None):
    marker = _marker(cache or cache_dir())
    try:
        return time.time() - os.path.getmtime(marker) < INSTALL_STALE_SECONDS
    except OSError:
        return False


def install(cache=None, timeout=300):
    """Install the pinned ESLint toolchain into the cache. True when it is ready afterwards."""
    cache = cache or cache_dir()
    npm = shutil.which("npm")
    if not npm:
        return False
    os.makedirs(cache, exist_ok=True)
    for name in DEPS_FILES:
        source = os.path.join(DEPS_DIR, name)
        if os.path.isfile(source):
            shutil.copy2(source, os.path.join(cache, name))
    command = "ci" if os.path.isfile(os.path.join(cache, "package-lock.json")) else "install"
    try:
        proc = subprocess.run([npm, command, "--no-audit", "--no-fund", "--ignore-scripts", "--loglevel=error"],
                              cwd=cache, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        try:
            os.remove(_marker(cache))
        except OSError:
            pass
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr[-2000:])
        return False
    with open(os.path.join(cache, ".ready"), "w", encoding="utf-8") as handle:
        handle.write(lock_hash() + "\n")
    return is_ready(cache)


def start_install(cache=None):
    """Start the install in a detached process unless it is ready, running, disabled or npm is missing."""
    cache = cache or cache_dir()
    if os.environ.get("ASF_TS_NO_INSTALL") == "1" or is_ready(cache) or is_installing(cache):
        return False
    if not shutil.which("npm"):
        return False
    os.makedirs(os.path.dirname(cache), exist_ok=True)
    with open(_marker(cache), "w", encoding="utf-8") as handle:
        handle.write(str(os.getpid()))
    env = dict(os.environ, ASF_TS_CACHE_DIR=cache)
    try:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "install"], env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except OSError:
        return False
    return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else "status"
    cache = cache_dir()
    if command == "install":
        ok = install(cache)
        print(cache)
        return 0 if ok else 1
    print(("ready " if is_ready(cache) else "missing ") + cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
