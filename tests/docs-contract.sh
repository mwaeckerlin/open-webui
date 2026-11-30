#!/usr/bin/env bash
# Docs contract: the feature and test registers stay consistent, and tests
# are never skipped.
#
# FEATURES.md numbers every end-user feature (`- **F<n> — ...`), TESTS.md
# maps every test to the feature number it covers (`- **F<n>** ...`). This
# guard fails when:
#   1. a feature number is defined more than once in FEATURES.md,
#   2. a feature has no test entry in TESTS.md (untested feature),
#   3. TESTS.md references a feature number that does not exist,
#   4. a test carries a skip or todo marker — tests are never skipped.
#
# Usage: tests/docs-contract.sh

set -uo pipefail
cd "$(dirname "$0")/.."

PASS=0
FAIL=0
declare -a FAILED_NAMES

_pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
_fail() { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); echo "  FAIL  $1: $2"; }

echo "==> Docs contract: feature/test registers"

for f in FEATURES.md TESTS.md; do
    if [[ -f "$f" ]]; then
        _pass "${f}_exists"
    else
        _fail "${f}_exists" "file missing"
    fi
done

if [[ -f FEATURES.md && -f TESTS.md ]]; then
    DEFINED=$(grep -oE '^- \*\*F[0-9]+' FEATURES.md | grep -oE 'F[0-9]+')
    REFERENCED=$(grep -oE '^- \*\*F[0-9]+(, F[0-9]+)*' TESTS.md | grep -oE 'F[0-9]+' | sort -u)

    DUPES=$(echo "${DEFINED}" | sort | uniq -d | tr '\n' ' ')
    if [[ -n "${DUPES// /}" ]]; then
        _fail "unique_feature_numbers" "defined more than once: ${DUPES}"
    else
        _pass "unique_feature_numbers"
    fi

    UNTESTED=""
    for n in ${DEFINED}; do
        echo "${REFERENCED}" | grep -qx "${n}" || UNTESTED="${UNTESTED} ${n}"
    done
    if [[ -n "${UNTESTED}" ]]; then
        _fail "every_feature_tested" "no test entry for:${UNTESTED}"
    else
        _pass "every_feature_tested"
    fi

    UNDEFINED=""
    for n in ${REFERENCED}; do
        echo "${DEFINED}" | grep -qx "${n}" || UNDEFINED="${UNDEFINED} ${n}"
    done
    if [[ -n "${UNDEFINED}" ]]; then
        _fail "no_dangling_references" "TESTS.md references unknown:${UNDEFINED}"
    else
        _pass "no_dangling_references"
    fi
fi

SKIPS=$(grep -rnE 'unittest\.skip|\bskipTest\(|pytest\.skip|mark\.(skip|skipif|xfail)|\.(skip|only|fixme)\(' tests --include='*.py' --include='*.sh' 2>/dev/null | grep -v 'tests/docs-contract.sh')
if [[ -n "${SKIPS}" ]]; then
    _fail "no_skipped_tests" "skip/todo markers found: ${SKIPS}"
else
    _pass "no_skipped_tests"
fi

# every security workaround names its review date, and the date has not passed
TODAY=$(date +%Y-%m-%d)
# a marker opens its line or follows only the comment sign; prose that names it does not count
EXPIRED=$(git grep -h -E '^[[:space:]#/*]*SECURITY-WORKAROUND:' -- . ':!tests/docs-contract.sh' | python3 -c '
import re, sys
today = sys.argv[1]
for line in sys.stdin:
    found = re.search(r"review (\d{4}-\d{2}-\d{2})", line)
    if not found or found.group(1) < today:
        print(line.strip()[:160])' "${TODAY}")
if [[ -n "${EXPIRED}" ]]; then
    _fail "security_workarounds_before_their_review_date" "review the workaround, its date passed or is missing: ${EXPIRED}"
else
    _pass "security_workarounds_before_their_review_date"
fi

echo ""
echo "==> Docs contract results: ${PASS} passed, ${FAIL} failed"
if [[ ${FAIL} -gt 0 ]]; then
    echo "==> Failed contracts: ${FAILED_NAMES[*]}"
    exit 1
fi
