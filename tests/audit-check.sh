#!/usr/bin/env bash
# Runs the dependency audit of tests/audit.py against the image under test of this
# checkout, open-webui-test:<owner>, and builds the frontend stage it audits as
# open-webui-audit-frontend:<owner>.
#
# Every container of the audit carries the label of this invocation. At every end of the
# script, an interrupt included, the audit is told to end (a docker client that waits ends
# at once, a build in progress finishes), the script waits until it has ended, ends every
# container that carries the label through the docker API by its checked id, confirms that
# none is left, and removes the frontend image. Signals are ignored for the whole cleanup,
# so a second one cannot cut it short, and the lock is held until the cleanup is done. The
# status of the audit or of the interrupt stays, and a failed cleanup turns a green run red.
# No tag of mwaeckerlin/open-webui is built, read or removed.
#
# Usage: tests/audit-check.sh

set -uo pipefail
cd "$(dirname "$0")/.."

source tests/stack.sh
stack_use open-webui-e2e
export E2E_IMAGE="${PRIVATE_IMAGE}"
export AUDIT_FRONTEND_IMAGE
RUN_LABEL="open-webui.e2e-run=$$-${RANDOM}-$(date +%s%N)"
export AUDIT_RUN_LABEL="${RUN_LABEL}"

# the containers of this invocation are listed by their label, removed by their checked id with
# their anonymous volumes, and listed again: none may be left
remove_owned_containers() {
    local listing id status=0
    if ! listing=$(docker ps -a --quiet --no-trunc --filter "label=${RUN_LABEL}"); then
        echo "the containers of this audit could not be listed, so they stay" >&2
        return 1
    fi
    for id in ${listing}; do
        if [[ ! "${id}" =~ ^[0-9a-f]{64}$ ]]; then
            echo "the listing of the containers of this audit holds ${id}, which is no container id" >&2
            status=1
            continue
        fi
        docker rm -fv "${id}" > /dev/null || status=1
    done
    if ! listing=$(docker ps -a --quiet --no-trunc --filter "label=${RUN_LABEL}") || [[ -n "${listing}" ]]; then
        echo "a container of this audit is still there" >&2
        status=1
    fi
    return "${status}"
}

AUDIT=""
finish() {
    local status=$?
    trap '' INT TERM
    trap - EXIT
    if [[ -n "${AUDIT}" ]]; then
        kill "${AUDIT}" 2> /dev/null
        wait "${AUDIT}" 2> /dev/null
        AUDIT=""
    fi
    if ! remove_owned_containers; then
        echo "the containers of this audit could not all be removed" >&2
        [[ ${status} -eq 0 ]] && status=1
    fi
    if ! stack_image_rm "${AUDIT_FRONTEND_IMAGE}"; then
        echo "the frontend image of this audit could not be removed" >&2
        [[ ${status} -eq 0 ]] && status=1
    fi
    exit "${status}"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

stack_require_image "${E2E_IMAGE}" || exit 1
python3 tests/audit.py &
AUDIT=$!
wait "${AUDIT}"
STATUS=$?
AUDIT=""
exit "${STATUS}"
