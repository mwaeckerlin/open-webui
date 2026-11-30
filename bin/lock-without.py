#!/usr/bin/env python3
"""Write upstream's lock file without the packages the image leaves out.

    lock-without.py LOCK OUTPUT PACKAGE...

Removes every named package and every package that the lock lists only for
removed ones (its `# via` lines), and keeps every other entry as it stands,
with its hashes. A named package that is not in the lock stops the build: the
release changed its dependencies, and the list of the Dockerfile needs a
look.
"""
import re
import sys

ENTRY = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?==")
REQUIREMENTS = "<requirements>"


def normalized(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def entries(text):
    """(name, lines, parents) for every entry of a uv or pip-compile lock."""
    result = []
    for line in text.splitlines(keepends=True):
        match = ENTRY.match(line)
        if match:
            result.append([normalized(match.group(1)), [line], set()])
        elif result:
            result[-1][1].append(line)
    for entry in result:
        via = False
        for line in entry[1]:
            stripped = line.strip()
            if stripped.startswith("# via"):
                via = True
                stripped = stripped[len("# via"):].strip()
            elif via and stripped.startswith("#"):
                stripped = stripped.lstrip("#").strip()
            else:
                via = False
                continue
            if stripped.startswith("-r"):
                entry[2].add(REQUIREMENTS)
            elif stripped:
                entry[2].add(normalized(stripped.split()[0].split("[")[0]))
    return result


def without(text, packages):
    """The lock text without the packages and what only they need, and the removed names."""
    found = entries(text)
    names = {entry[0] for entry in found}
    removed = {normalized(name) for name in packages}
    missing = sorted(removed - names)
    if missing:
        raise SystemExit(f"lock-without: the lock lists no {', '.join(missing)}")
    changed = True
    while changed:
        changed = False
        for name, _, parents in found:
            if name not in removed and parents and parents <= removed:
                removed.add(name)
                changed = True
    kept = "".join("".join(lines) for name, lines, _ in found if name not in removed)
    return kept, sorted(removed)


def main():
    if len(sys.argv) < 4:
        raise SystemExit("usage: lock-without.py LOCK OUTPUT PACKAGE...")
    lock, output, packages = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(lock, encoding="utf-8") as handle:
        kept, removed = without(handle.read(), packages)
    with open(output, "w", encoding="utf-8") as handle:
        handle.write(kept)
    print(f"lock-without: {len(removed)} packages left out: {' '.join(removed)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
