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

    AUDIT_OSV_MAX_PAGES       the most requests per OSV query that follow its pages, 1000 by default
    tests/audit-check.sh      audits the image of this checkout, open-webui-test:<owner>,
                              and builds the frontend stage as open-webui-audit-frontend:<owner>
                              (E2E_IMAGE and AUDIT_FRONTEND_IMAGE name them for tests/audit.py)
"""
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request

IMAGE = os.environ.get("E2E_IMAGE", "")
FRONTEND = os.environ.get("AUDIT_FRONTEND_IMAGE", "")
# every container of the audit carries the owner of the checkout and the run of the machine queue
LABELS = ["--label", f"claude.machine-run={os.environ.get('PACTA_LOCK_HOLDER_MACHINE', '')}",
          "--label", f"open-webui.e2e-owner={os.environ.get('E2E_OWNER', '')}"]
# the label of this invocation, by which tests/audit-check.sh finds and ends what the audit
# started, whatever happened to the docker client that attached to it
if os.environ.get("AUDIT_RUN_LABEL"):
    LABELS += ["--label", os.environ["AUDIT_RUN_LABEL"]]
PYTHON = "/opt/open-webui/venv/bin/python"
OSV = os.environ.get("AUDIT_OSV_URL", "https://api.osv.dev/v1")
# the most requests per query that follow next_page_token, AUDIT_OSV_MAX_PAGES, 1000 by default;
# a set of pages that does not end by then is an incomplete observation and fails the audit
DEFAULT_MAX_PAGES = 1000


def osv_max_pages():
    value = os.environ.get("AUDIT_OSV_MAX_PAGES", "")
    if not value:
        return DEFAULT_MAX_PAGES
    if not value.isdigit() or int(value) < 1:
        raise SystemExit(f"audit: AUDIT_OSV_MAX_PAGES is '{value}', which is no positive whole number; "
                         f"set the most OSV requests per query, {DEFAULT_MAX_PAGES} by default, or remove it")
    return int(value)


# A build of the frontend pulls its base images, and Docker Hub answers 502, 503 or 504 now
# and then; such an answer says nothing about the image under test. The rule of
# pull_retrying of tests/stack.sh: the build runs again only after an answer 5xx of a
# registry, at most PULL_ATTEMPTS times, 4 by default, and waits PULL_RETRY_DELAY seconds,
# 15 by default, times the number of the failed attempt before the next one; every other
# failure ends at once.
REGISTRY_5XX = re.compile(r"(unexpected HTTP status|status code|response status)[: ]+5[0-9]{2}"
                          r"|5[0-9]{2} (Bad Gateway|Service Unavailable|Gateway Timeout|Internal Server Error)")
PULL_SETTINGS = (("PULL_ATTEMPTS", 4), ("PULL_RETRY_DELAY", 15))


def pull_settings():
    """PULL_ATTEMPTS and PULL_RETRY_DELAY, each a positive whole number or its default."""
    values = []
    for name, default in PULL_SETTINGS:
        value = os.environ.get(name, "")
        if value and not re.fullmatch(r"[1-9][0-9]*", value):
            raise SystemExit(f"audit: {name} is '{value}', which is no positive whole number; "
                             f"set it to one, {default} by default, or remove it")
        values.append(int(value) if value else default)
    return values


def pull_retrying(*command):
    """run(*command), run again after an answer 5xx of a registry, up to PULL_ATTEMPTS times."""
    attempts, delay = pull_settings()
    attempt = 1
    while True:
        status, output, error = run(*command)
        if not status or attempt >= attempts or not REGISTRY_5XX.search(output + error):
            return status, output, error
        print(f"audit: a registry answered with a status 5xx: attempt {attempt + 1} of {attempts} "
              f"in {attempt * delay} seconds", file=sys.stderr, flush=True)
        time.sleep(attempt * delay)
        attempt += 1


ADVISORY = re.compile(r"GHSA(?:-[0-9a-z]{4}){3}|PYSEC-\d{4}-\d+|CVE-\d{4}-\d+")
KEPT = re.compile(r"^[\s#/*]*SECURITY-WORKAROUND:\s*kept\b")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DISTRIBUTIONS = ("import importlib.metadata as m, json; "
                 "print(json.dumps(sorted({(d.metadata['Name'], d.version) for d in m.distributions()})))")


ACTIVE = None
INTERRUPTED = False


def interrupted(signum, frame):
    """A TERM ends the audit. A docker client that waits for a container ends at once, and
    tests/audit-check.sh removes the container by its label; a build in progress is let finish,
    so no half-built state is left, and the audit ends after it."""
    global INTERRUPTED
    INTERRUPTED = True
    if ACTIVE != "build":
        sys.exit(143)


def run(*command):
    global ACTIVE
    if INTERRUPTED:
        sys.exit(143)
    ACTIVE = command[1] if len(command) > 1 else None
    try:
        result = subprocess.run(command, capture_output=True, text=True, cwd=ROOT)
    finally:
        ACTIVE = None
    if INTERRUPTED:
        sys.exit(143)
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


def resolves(entries, name, path):
    """An entry of the report of npm audit leads to an advisory that can be read: its `via` is a
    non-empty list with an advisory (an object with an url or a source), or with the name of another
    entry that leads to one. A reference to an unknown entry, a cycle and an object with neither an
    url nor a source lead nowhere."""
    entry = entries.get(name)
    via = entry.get("via") if isinstance(entry, dict) else None
    if not isinstance(via, list) or not via:
        return False
    for item in via:
        if isinstance(item, dict):
            if item.get("url") or item.get("source") is not None:
                return True
        elif isinstance(item, str) and item not in path and resolves(entries, item, (*path, name)):
            return True
    return False


def npm_findings():
    """(package, version, advisory) of every finding of npm audit for the shipped packages."""
    status, _, error = pull_retrying("docker", "build", "--quiet", "--target", "frontend", "-t", FRONTEND, ".")
    if status:
        raise SystemExit(f"audit: the frontend stage does not build: {error[-1500:]}")
    # npm audit exits 0 for a clean report and non-zero when it finds vulnerabilities: a non-zero
    # status with advisories in the report is a finding, one with a clean report is a failure of
    # npm or docker, and a report without the summary of its counts is incomplete
    status, output, error = run("docker", "run", *LABELS, "--rm", "-w", "/tmp/resolved", "--entrypoint", "npm", FRONTEND,
                                "audit", "--omit=dev", "--package-lock-only", "--json")
    try:
        report = json.loads(output)
    except ValueError:
        raise SystemExit(f"audit: npm audit gave no report: {output[-500:]} {error[-1000:]}")
    if (not isinstance(report, dict) or "error" in report or not isinstance(report.get("vulnerabilities"), dict)
            or not isinstance(report.get("metadata"), dict)):
        raise SystemExit(f"audit: npm audit gave no report of vulnerabilities: {output[-500:]} {error[-1000:]}")
    summary = report["metadata"].get("vulnerabilities")
    if not isinstance(summary, dict) or not isinstance(summary.get("total"), int) or isinstance(summary.get("total"), bool):
        raise SystemExit(f"audit: the report of npm audit has no summary of its vulnerability counts: {output[-500:]}")
    # npm sets the total to the number of the entries it lists (arborist AuditReport.toJSON)
    if summary["total"] < 0 or summary["total"] != len(report["vulnerabilities"]):
        raise SystemExit(f"audit: the report of npm audit counts {summary['total']} vulnerabilities and lists "
                         f"{len(report['vulnerabilities'])}: {output[-500:]}")
    if status and not report["vulnerabilities"]:
        raise SystemExit(f"audit: npm audit ended with status {status} and a clean report: {error[-1000:]}")
    unresolved = [name for name in sorted(report["vulnerabilities"]) if not resolves(report["vulnerabilities"], name, ())]
    if unresolved:
        raise SystemExit(f"audit: npm audit lists {', '.join(unresolved)} as vulnerable without an advisory that can be read "
                         f"(its 'via' is missing, empty or only references that lead to no advisory): {output[-500:]}")
    status, lock, error = run("docker", "run", *LABELS, "--rm", "--entrypoint", "cat", FRONTEND,
                              "/tmp/resolved/package-lock.json")
    if status:
        raise SystemExit(f"audit: the package-lock.json of the frontend stage cannot be read (status {status}): {error[-1000:]}")
    try:
        packages = json.loads(lock)["packages"]
    except (ValueError, KeyError, TypeError):
        raise SystemExit(f"audit: the package-lock.json of the frontend stage lists no packages: {lock[-300:]}")
    if not isinstance(packages, dict):
        raise SystemExit("audit: the packages of the package-lock.json of the frontend stage are no object")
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
    status, output, error = run("docker", "run", *LABELS, "--rm", "--network", "none", "--pull=never", "--entrypoint", PYTHON, IMAGE,
                                "-c", DISTRIBUTIONS)
    if status:
        raise SystemExit(f"audit: the distributions of {IMAGE} cannot be listed: {error[-1000:]}")
    distributions = json.loads(output)
    queries = [{"package": {"name": name, "ecosystem": "PyPI"}, "version": version} for name, version in distributions]
    vulnerabilities = [[] for _ in distributions]
    # a result that carries a next_page_token has more vulnerabilities on a later page; each such
    # query is asked again with its token, so every page stays with its distribution
    pending = list(range(len(distributions)))
    limit = osv_max_pages()
    for _ in range(limit):
        if not pending:
            break
        answer = post(f"{OSV}/querybatch", {"queries": [queries[index] for index in pending]})
        results = answer.get("results") if isinstance(answer, dict) else None
        if not isinstance(results, list) or len(results) != len(pending):
            raise SystemExit(f"audit: OSV answered {len(results) if isinstance(results, list) else 'no list of'} results "
                             f"for {len(pending)} queries about the distributions of {IMAGE}")
        following = []
        for index, result in zip(pending, results):
            vulnerabilities[index].extend(result.get("vulns", []))
            if result.get("next_page_token"):
                queries[index] = {**queries[index], "page_token": result["next_page_token"]}
                following.append(index)
        pending = following
    if pending:
        raise SystemExit(f"audit: OSV still has pages for {len(pending)} distributions of {IMAGE} after {limit} requests per "
                         "query (AUDIT_OSV_MAX_PAGES), so the observation is incomplete; raise the limit")
    findings = []
    for (name, version), found in zip(distributions, vulnerabilities):
        for vulnerability in found:
            details = get(f"{OSV}/vulns/{vulnerability['id']}")
            findings.append((name, version, vulnerability["id"], {vulnerability["id"], *details.get("aliases", [])}))
    return findings


def main():
    if not IMAGE or not FRONTEND:
        raise SystemExit("audit: E2E_IMAGE and AUDIT_FRONTEND_IMAGE name the images of this checkout; run tests/audit-check.sh")
    signal.signal(signal.SIGTERM, interrupted)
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
