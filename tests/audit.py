#!/usr/bin/env python3
"""Dependency audit of the image under test.

- npm: `npm audit --omit=dev` over the package.json and package-lock.json the
  frontend stage of the build resolved, the security overrides applied.
- Python: OSV for every distribution installed in the image.

A finding passes only when the advisory, or one of its aliases, stands in a
`SECURITY-WORKAROUND: kept, …` marker of the repository, which names an
advisory the image keeps for want of a version that fits. Every other finding
turns the audit red, an advisory whose fixed version a marker raises among
them, as when a pin is lost. The audit needs the registry of npm and
api.osv.dev.

    tests/audit.py            audits mwaeckerlin/open-webui:${OPEN_WEBUI_TAG:-latest}
"""
import json
import os
import re
import subprocess
import sys
import urllib.request

IMAGE = f"mwaeckerlin/open-webui:{os.environ.get('OPEN_WEBUI_TAG') or 'latest'}"
FRONTEND = "mwaeckerlin/open-webui:audit-frontend"
PYTHON = "/opt/open-webui/venv/bin/python"
OSV = "https://api.osv.dev/v1"
ADVISORY = re.compile(r"GHSA(?:-[0-9a-z]{4}){3}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d+")
KEPT = re.compile(r"^[\s#/*]*SECURITY-WORKAROUND:\s*kept\b")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISTRIBUTIONS = ("import importlib.metadata as m, json; "
                 "print(json.dumps(sorted({(d.metadata['Name'], d.version) for d in m.distributions()})))")


def run(*command):
    result = subprocess.run(command, capture_output=True, text=True, cwd=ROOT)
    return result.returncode, result.stdout, result.stderr


def kept(lines):
    """Every advisory a `SECURITY-WORKAROUND: kept` marker among lines names."""
    return {advisory for line in lines if KEPT.match(line) for advisory in ADVISORY.findall(line)}


def unexplained(findings, accepted):
    """The findings whose advisory and aliases no accepted advisory names."""
    return [finding for finding in findings if not finding[3] & accepted]


def allowed():
    """Every advisory a kept marker of a tracked file outside tests/ names."""
    _, files, _ = run("git", "ls-files")
    lines = []
    for name in files.split():
        if name.startswith("tests/"):
            continue
        try:
            with open(os.path.join(ROOT, name), encoding="utf-8") as handle:
                lines.extend(handle)
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
    return kept(lines)


def post(url, body):
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def get(url):
    with urllib.request.urlopen(url, timeout=120) as response:
        return json.load(response)


def npm_findings():
    """(package, version, advisory) of every finding of npm audit for the shipped packages."""
    status, _, error = run("docker", "build", "--quiet", "--target", "frontend", "-t", FRONTEND, ".")
    if status:
        raise SystemExit(f"audit: the frontend stage does not build: {error[-1500:]}")
    _, output, error = run("docker", "run", "--rm", "-w", "/tmp/resolved", "--entrypoint", "npm", FRONTEND,
                           "audit", "--omit=dev", "--package-lock-only", "--json")
    try:
        report = json.loads(output)
    except ValueError:
        raise SystemExit(f"audit: npm audit gave no report: {output[-500:]} {error[-1000:]}")
    _, lock, _ = run("docker", "run", "--rm", "--entrypoint", "cat", FRONTEND, "/tmp/resolved/package-lock.json")
    packages = json.loads(lock).get("packages", {})
    findings = []
    for name, vulnerability in sorted(report.get("vulnerabilities", {}).items()):
        versions = sorted({entry.get("version", "?") for path, entry in packages.items()
                           if path.endswith(f"node_modules/{name}")})
        for via in vulnerability.get("via", []):
            if isinstance(via, dict):
                advisory = (ADVISORY.findall(via.get("url", "")) or [str(via.get("source"))])[0]
                findings.append((name, ", ".join(versions), advisory, {advisory}))
    return findings


def python_findings():
    """(package, version, advisory, aliases) of every OSV finding for the distributions of the image."""
    status, output, error = run("docker", "run", "--rm", "--network", "none", "--entrypoint", PYTHON, IMAGE,
                                "-c", DISTRIBUTIONS)
    if status:
        raise SystemExit(f"audit: the distributions of {IMAGE} cannot be listed: {error[-1000:]}")
    distributions = json.loads(output)
    answer = post(f"{OSV}/querybatch", {"queries": [{"package": {"name": name, "ecosystem": "PyPI"}, "version": version}
                                                    for name, version in distributions]})
    findings = []
    for (name, version), result in zip(distributions, answer.get("results", [])):
        for vulnerability in result.get("vulns", []):
            details = get(f"{OSV}/vulns/{vulnerability['id']}")
            findings.append((name, version, vulnerability["id"], {vulnerability["id"], *details.get("aliases", [])}))
    return findings


def main():
    known = allowed()
    print(f"==> Dependency audit of {IMAGE}; {len(known)} advisories kept as SECURITY-WORKAROUND", flush=True)
    red = 0
    for ecosystem, findings in (("npm", npm_findings()), ("PyPI", python_findings())):
        failing = unexplained(findings, known)
        for package, version, advisory, aliases in findings:
            if (package, version, advisory, aliases) in failing:
                print(f"  FAIL  {ecosystem} {package} {version}: {advisory}, aliases {', '.join(sorted(aliases))}")
            else:
                print(f"  kept  {ecosystem} {package} {version}: {advisory} ({', '.join(sorted(aliases & known))})")
        red += len(failing)
        print(f"==> {ecosystem}: {len(findings)} findings", flush=True)
    if red:
        print(f"==> {red} findings that no kept SECURITY-WORKAROUND names")
        return 1
    print("==> every finding is a kept, documented advisory")
    return 0


if __name__ == "__main__":
    sys.exit(main())
