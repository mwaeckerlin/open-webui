#!/usr/bin/env python3
"""Collect everything the headless runtime needs into a directory.

The final stage of the image is `mwaeckerlin/scratch`: no shell, no package
manager. This helper fills the directory the final stage copies, the way the
`tar cph … $(ldd …)` line of the other images of this family does, for a
runtime too large for one command line:

    collect-runtime.py ROOT [--scan DIR…] [--files PATH…] [--packages PKG…]
    collect-runtime.py --verify TREE

--scan      every ELF file below DIR contributes its shared libraries; DIR
            itself is copied by the Dockerfile and not by this helper
--files     files and directories copied as they are, symlinks included
--packages  every file of these installed Alpine packages; a package that is
            not installed fails
--verify    asks the musl loader inside TREE, the file tree of the final
            image, for the libraries of every ELF file there, and fails with
            the list of every library it does not find and of every file
            chroot or the loader gave no answer for

The shared libraries of every copied ELF file are collected as well. The
helper refuses a result that contains a shell or an interpreter to pivot with.
"""
import argparse
import os
import re
import shutil
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

# What a headless image never contains (image contract of this family).
FORBIDDEN = ("/bin/sh", "/bin/bash", "/bin/dash", "/bin/busybox", "/usr/bin/perl", "/sbin/apk")
LDD_PATH = re.compile(r"(?:=>\s*)?(/[^\s]+)\s+\(0x[0-9a-f]+\)")


class Collector:
    def __init__(self, root, scanned):
        self.root = root
        self.scanned = [os.path.abspath(directory) + "/" for directory in scanned]
        self.done = set()
        self.elves = []

    def target(self, path):
        return self.root + path

    def ensure_directory(self, directory):
        if directory == "/":
            return
        self.ensure_directory(os.path.dirname(directory))
        if os.path.islink(directory):
            self.copy(directory)
        elif not os.path.lexists(self.target(directory)):
            os.mkdir(self.target(directory))
            shutil.copystat(directory, self.target(directory))

    def copy(self, path):
        path = os.path.abspath(path)
        if path in self.done or not os.path.lexists(path):
            return
        self.done.add(path)
        self.ensure_directory(os.path.dirname(path))
        destination = self.target(path)
        if os.path.islink(path):
            if not os.path.lexists(destination):
                os.symlink(os.readlink(path), destination)
            self.copy(os.path.realpath(path))
        elif os.path.isdir(path):
            if not os.path.lexists(destination):
                os.mkdir(destination)
                shutil.copystat(path, destination)
        else:
            shutil.copy2(path, destination)
            if is_elf(path):
                self.elves.append(path)

    def copy_tree(self, path):
        self.copy(path)
        if os.path.isdir(path) and not os.path.islink(path):
            for directory, subdirectories, files in os.walk(path):
                for name in subdirectories + files:
                    self.copy(os.path.join(directory, name))

    def inside_scanned(self, path):
        return any(path.startswith(directory) for directory in self.scanned)

    def libraries(self, elves):
        with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
            for dependencies in pool.map(ldd, elves):
                for dependency in dependencies:
                    if not self.inside_scanned(os.path.abspath(dependency)):
                        self.copy(dependency)


def is_elf(path):
    try:
        mode = os.stat(path).st_mode
        if not stat.S_ISREG(mode):
            return False
        with open(path, "rb") as handle:
            return handle.read(4) == b"\x7fELF"
    except OSError:
        return False


def ldd(path):
    """The libraries ldd resolves for path. musl's ldd exits non-zero for a
    Python extension, whose symbols of libpython only the interpreter
    provides, and still lists every library it found."""
    result = subprocess.run(["ldd", path], capture_output=True, text=True, check=False)
    return LDD_PATH.findall(result.stdout)


MISSING = re.compile(r"Error loading shared library ([^:\s]+)|(\S+) => not found")
# what the musl loader answers for an ELF file without a dynamic section
STATIC = "Not a valid dynamic program"


def problems_of(path, result):
    """The libraries the loader did not find for path, or the failure of the
    check itself: chroot or the loader failed when the answer names no
    library and no static program."""
    output = result.stdout + result.stderr
    missing = sorted({a or b for a, b in MISSING.findall(output)})
    if missing:
        return [f"needs {library}, which the image does not hold" for library in missing]
    if not LDD_PATH.search(result.stdout) and STATIC not in output:
        return [f"has no answer of the loader (exit {result.returncode}): {output.strip()[:300] or 'no output'}"]
    return []


def unresolved(tree):
    """Every library the loader inside tree does not find, and every failed
    check, by the ELF file."""
    loaders = [name for name in os.listdir(os.path.join(tree, "lib")) if name.startswith("ld-musl-")]
    if not loaders:
        raise SystemExit(f"collect-runtime: {tree}/lib holds no musl loader")
    loader = "/lib/" + loaders[0]
    # a library auditwheel bundled into a wheel (pkg.libs/) finds its siblings
    # through the extension module that loads it, which the check covers
    elves = ["/" + os.path.relpath(path, tree) for path in scan([tree])
             if not any(part.endswith(".libs") for part in path.split(os.sep))]

    def check(path):
        result = subprocess.run(["chroot", tree, loader, "--list", path], capture_output=True, text=True, check=False)
        return path, problems_of(path, result)

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
        return {path: problems for path, problems in pool.map(check, elves) if problems}, len(elves)


def verify(tree):
    failed, checked = unresolved(tree)
    for path, problems in sorted(failed.items()):
        for problem in problems:
            print(f"collect-runtime: {path} {problem}", flush=True)
    if failed:
        raise SystemExit(f"collect-runtime: {len(failed)} of {checked} ELF files miss libraries or were not checked")
    print(f"collect-runtime: every library of {checked} ELF files is in {tree}", flush=True)
    return 0


def package_files(package):
    """Every path of an installed Alpine package; apk lists them without the leading slash."""
    result = subprocess.run(["apk", "info", "-L", package], capture_output=True, text=True, check=False)
    paths = ["/" + line for line in result.stdout.splitlines()[1:] if line and not line.endswith(" contains:")]
    if result.returncode != 0 or not paths:
        raise SystemExit(f"collect-runtime: package {package} is not installed")
    return paths


def scan(directories):
    for top in directories:
        for directory, _, files in os.walk(top):
            for name in files:
                path = os.path.join(directory, name)
                if is_elf(path):
                    yield path


def main():
    if sys.argv[1:2] == ["--verify"] and len(sys.argv) == 3:
        return verify(sys.argv[2])
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--scan", nargs="*", default=[])
    parser.add_argument("--files", nargs="*", default=[])
    parser.add_argument("--packages", nargs="*", default=[])
    options = parser.parse_args()

    root = os.path.abspath(options.root)
    os.makedirs(root, exist_ok=True)
    collector = Collector(root, options.scan)
    for path in options.files:
        collector.copy_tree(path)
    for package in options.packages:
        for path in package_files(package):
            if os.path.lexists(path) and (os.path.islink(path) or not os.path.isdir(path)):
                collector.copy(path)
    collector.libraries(list(scan(options.scan)))
    # Libraries pull in libraries; repeat until nothing new arrives.
    checked = 0
    while checked < len(collector.elves):
        batch = collector.elves[checked:]
        checked = len(collector.elves)
        collector.libraries(batch)

    present = [path for path in FORBIDDEN if os.path.lexists(root + path) and os.path.exists(root + path)]
    if present:
        raise SystemExit(f"collect-runtime: the runtime would contain {', '.join(present)}")
    print(f"collect-runtime: {len(collector.done)} paths collected into {root}", flush=True)


if __name__ == "__main__":
    sys.exit(main())
