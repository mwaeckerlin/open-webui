# Sourced by the runners of tests/: the compose stack of a runner belongs to
# the checkout. Its project name carries the hash of the path of the checkout,
# each of its containers, volumes and networks carries that hash as the label
# open-webui.e2e-owner and the run of the machine queue as claude.machine-run,
# one command of a stack runs at a time under its flock in build/, and a stack
# is removed only after its containers, volumes and networks were listed and
# all carry this checkout; a listing that fails keeps the stack.

STACK_ROOT="$(dirname "$(dirname "$(realpath "${BASH_SOURCE[0]}")")")"
E2E_OWNER="$(printf '%s' "${STACK_ROOT}" | sha256sum | cut -c1-8)"
export E2E_OWNER
OWNER_LABEL=open-webui.e2e-owner

# the images of this checkout: the image under test, which tests/image-build.sh builds
# under the lock, and the frontend stage of the audit; tests never build, tag, read or
# remove the tags mwaeckerlin/open-webui:*
PRIVATE_IMAGE="open-webui-test:${E2E_OWNER}"
AUDIT_FRONTEND_IMAGE="open-webui-audit-frontend:${E2E_OWNER}"

# source_fingerprint: the hash of every tracked file the Dockerfile copies from the
# repository and of the Dockerfile, the label org.mwaeckerlin.open-webui.source of the image
# A listing that fails or is empty, a file that cannot be read and a failing hash are
# failures, never a fingerprint of nothing.
source_fingerprint() {
    local listing files digest
    if ! listing=$(cd "${STACK_ROOT}" && git ls-files Dockerfile .dockerignore bin security-overrides.txt security-overrides.json security-downloads.txt); then
        echo "the files the Dockerfile copies could not be listed with git" >&2
        return 1
    fi
    if [[ -z "${listing}" ]]; then
        echo "git lists no file the Dockerfile copies" >&2
        return 1
    fi
    mapfile -t files <<< "${listing}"
    if ! digest=$(cd "${STACK_ROOT}" && set -o pipefail && cat "${files[@]}" | sha256sum | cut -c1-16) || [[ ! "${digest}" =~ ^[0-9a-f]{16}$ ]]; then
        echo "the files the Dockerfile copies could not be hashed" >&2
        return 1
    fi
    printf '%s\n' "${digest}"
}

# stack_require_image <image>: the image exists, as the build of this checkout left it
stack_require_image() {
    if ! docker image inspect "$1" > /dev/null 2>&1; then
        echo "FAIL  image_exists: the image $1 of this checkout is not built; run npm run test:build first" >&2
        return 1
    fi
}

# stack_use <name>: the project of the stack <name> of this checkout, under its lock
stack_use() {
    export COMPOSE_PROJECT_NAME="$1-${E2E_OWNER}"
    STACK_NAME="$1"
    local lock="${E2E_LOCK_DIR:-${STACK_ROOT}/build}/e2e-$1.lock"
    mkdir -p "$(dirname "${lock}")"
    exec 9> "${lock}"
    if ! flock -n 9; then
        echo "FAIL  another command of the stack $1 of this checkout runs"
        exit 1
    fi
}

# stack_owned: the stack is empty or this checkout's. The containers, the volumes and
# the networks of the project were listed, and every one of them carries this
# checkout's owner label; a resource without the label, with another one, or a
# listing that fails keeps everything. Volumes and networks are found by the
# project label of Compose and by the name prefix `<project>_`.
stack_owned() {
    local listing id name owner kind filter
    if ! listing=$(docker ps -a --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}" --format "{{.ID}} {{.Label \"${OWNER_LABEL}\"}}"); then
        echo "the containers of the stack ${COMPOSE_PROJECT_NAME} could not be listed, so the stack stays" >&2
        return 1
    fi
    while read -r id owner; do
        [[ -z "${id}" ]] && continue
        if [[ "${owner}" != "${E2E_OWNER}" ]]; then
            echo "the stack ${COMPOSE_PROJECT_NAME} holds the container ${id} of another owner or without an owner label and stays" >&2
            return 1
        fi
    done <<< "${listing}"
    for kind in volume network; do
        for filter in "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}" "name=${COMPOSE_PROJECT_NAME}_"; do
            if ! listing=$(docker "${kind}" ls --filter "${filter}" --format "{{.Name}} {{.Label \"${OWNER_LABEL}\"}}"); then
                echo "the ${kind}s of the stack ${COMPOSE_PROJECT_NAME} could not be listed, so the stack stays" >&2
                return 1
            fi
            while read -r name owner; do
                [[ -z "${name}" ]] && continue
                # the name filter matches inside a name; only the prefix belongs to this project
                [[ "${filter}" == name=* && "${name}" != "${COMPOSE_PROJECT_NAME}_"* ]] && continue
                if [[ "${owner}" != "${E2E_OWNER}" ]]; then
                    echo "the stack ${COMPOSE_PROJECT_NAME} holds the ${kind} ${name} of another owner or without an owner label and stays" >&2
                    return 1
                fi
            done <<< "${listing}"
        done
    done
}

# stack_down: removes the stack of COMPOSE with its volumes, when it is this checkout's;
# a failing `compose down` fails the function
stack_down() {
    stack_owned || return 1
    if ! "${COMPOSE[@]}" down --volumes --remove-orphans; then
        echo "removing the stack ${COMPOSE_PROJECT_NAME} failed, so it may still stand" >&2
        return 1
    fi
}

# stack_rm_container <name>: removes the container <name> of the stack when it is listed
# with this checkout's owner label; an absent container is left alone, a listing that
# fails or another owner fails the function
stack_rm_container() {
    local listing id owner
    if ! listing=$(docker ps -a --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}" --filter "name=^/$1\$" --format "{{.ID}} {{.Label \"${OWNER_LABEL}\"}}"); then
        echo "the container $1 could not be listed, so it stays" >&2
        return 1
    fi
    while read -r id owner; do
        [[ -z "${id}" ]] && continue
        if [[ "${owner}" != "${E2E_OWNER}" ]]; then
            echo "the container $1 is of another owner or without an owner label and stays" >&2
            return 1
        fi
    done <<< "${listing}"
    while read -r id owner; do
        [[ -z "${id}" ]] && continue
        docker rm -f "${id}" > /dev/null || return 1
    done <<< "${listing}"
}

# stack_image_rm <image>...: removes the images of this checkout that exist, found
# by `docker image ls --filter reference=`; a listing or a removal that fails fails the function
stack_image_rm() {
    local image listing status=0
    for image in "$@"; do
        if ! listing=$(docker image ls --quiet --filter "reference=${image}"); then
            echo "the image ${image} could not be listed, so it stays" >&2
            status=1
            continue
        fi
        [[ -z "${listing}" ]] && continue
        docker image rm "${image}" > /dev/null || status=1
    done
    return "${status}"
}

# stack_finish: the EXIT trap of a runner; it calls the function named in
# STACK_CLEANUP, keeps the status of the work, and turns a green run red when
# that final cleanup fails
stack_finish() {
    local status=$?
    trap - EXIT
    if ! "${STACK_CLEANUP}"; then
        echo "the final cleanup failed" >&2
        [[ ${status} -eq 0 ]] && status=1
    fi
    exit "${status}"
}

# pull_retrying <command>...: runs a command that pulls images, such as `docker build`,
# `docker pull`, `docker compose pull` or `docker compose build`, and runs it again when
# a registry answered with a status 5xx. Docker Hub answers 502, 503 or 504 now and then,
# and such an answer says nothing about the image under test. The command runs at most
# PULL_ATTEMPTS times, 4 by default, and waits PULL_RETRY_DELAY seconds, 15 by default,
# times the number of the failed attempt before the next one, 15, 30 and 45 seconds by
# default: a hiccup that ends within those 90 seconds passes, and a registry that stays
# down fails the run after the fourth attempt. Every other failure ends at once with the
# status of the command, a 429 of the rate limit and an unknown image among them;
# tests/audit.py follows the same rule. The output appears while the command runs, and
# a temporary file keeps it for the check. An INT or TERM ends the command, waits for
# it, removes the file and reaches the trap the caller set, or ends the caller.
REGISTRY_5XX='(unexpected HTTP status|status code|response status)[: ]+5[0-9]{2}|5[0-9]{2} (Bad Gateway|Service Unavailable|Gateway Timeout|Internal Server Error)'
PULL_CHILD=""
PULL_FOLLOW=""
PULL_LOG=""
PULL_TRAPS=""
pull_retrying() {
    local name value attempt status
    for name in PULL_ATTEMPTS PULL_RETRY_DELAY; do
        value="${!name:-}"
        if [[ -n "${value}" && ! "${value}" =~ ^[1-9][0-9]*$ ]]; then
            echo "FAIL  ${name} is '${value}', which is no positive whole number; set it to one, or remove it for the default" >&2
            return 2
        fi
    done
    local attempts="${PULL_ATTEMPTS:-4}" delay="${PULL_RETRY_DELAY:-15}"
    if ! PULL_LOG=$(mktemp); then
        echo "no temporary file for the output of $1, so it does not run" >&2
        return 1
    fi
    PULL_TRAPS=$(trap -p INT TERM)
    trap 'pull_signal INT' INT
    trap 'pull_signal TERM' TERM
    for ((attempt = 1; ; attempt++)); do
        "$@" > "${PULL_LOG}" 2>&1 &
        PULL_CHILD=$!
        tail -n +1 -f --pid="${PULL_CHILD}" "${PULL_LOG}" &
        PULL_FOLLOW=$!
        wait "${PULL_CHILD}"
        status=$?
        PULL_CHILD=""
        # pull_signal ran and a trap of the caller returned: pull_restore has run already
        [[ -z "${PULL_LOG}" ]] && return "${status}"
        wait "${PULL_FOLLOW}"
        PULL_FOLLOW=""
        [[ -z "${PULL_LOG}" ]] && return "${status}"
        if [[ ${status} -eq 0 || ${attempt} -ge ${attempts} ]] || ! grep -q -E "${REGISTRY_5XX}" "${PULL_LOG}"; then
            break
        fi
        echo "  a registry answered with a status 5xx: attempt $((attempt + 1)) of ${attempts} in $((attempt * delay)) seconds" >&2
        # the wait between the attempts, which an interrupt ends at once
        sleep "$((attempt * delay))" &
        PULL_CHILD=$!
        wait "${PULL_CHILD}"
        PULL_CHILD=""
        [[ -z "${PULL_LOG}" ]] && return "${status}"
    done
    pull_restore
    return "${status}"
}

# pull_restore: removes the output of pull_retrying and gives the caller its traps back
pull_restore() {
    rm -f "${PULL_LOG}"
    PULL_LOG=""
    trap - INT TERM
    eval "${PULL_TRAPS}"
    PULL_TRAPS=""
}

# pull_signal <INT|TERM>: the trap of pull_retrying. A command that runs in the background
# of a script ignores INT, so it gets the default signal of kill, TERM; the signal then
# reaches the caller's trap
pull_signal() {
    if [[ -n "${PULL_CHILD}" ]]; then
        kill "${PULL_CHILD}" 2> /dev/null
        wait "${PULL_CHILD}" 2> /dev/null
    fi
    if [[ -n "${PULL_FOLLOW}" ]]; then
        kill "${PULL_FOLLOW}" 2> /dev/null
        wait "${PULL_FOLLOW}" 2> /dev/null
    fi
    PULL_CHILD=""
    PULL_FOLLOW=""
    pull_restore
    kill -s "$1" "${BASHPID}"
}
