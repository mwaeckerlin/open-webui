#!/usr/bin/env bash
# Builds the image once and runs every test group of package.json in turn; a
# red group does not stop the groups after it, so one run names everything
# there is to repair. `image` and `e2e` test the image `build` built.
#
# The image carries the hash of the files its build copies as the label
# org.mwaeckerlin.open-webui.source. `image` and `e2e` run only against an
# image of the current files: after a failed build, or when the image was built
# from other files, they are blocked and the run is red.
#
# Usage: tests/run-all.sh [--list] [--from <group>] [--to <group>]
#   --list           prints the groups in their order
#   --from, --to     runs the groups from one to another, both included, such
#                    as the rest of a run that was interrupted; `--from docs`
#                    tests the image built last, if it was built from the
#                    current files
set -uo pipefail
cd "$(dirname "$0")/.."

# the tests build and test mwaeckerlin/open-webui:test, so a local run never
# replaces the published latest on its machine
export OPEN_WEBUI_TAG="${OPEN_WEBUI_TAG:-test}"
IMAGE="mwaeckerlin/open-webui:${OPEN_WEBUI_TAG}"
LABEL="org.mwaeckerlin.open-webui.source"
# every tracked file the Dockerfile copies from the repository, and the Dockerfile
mapfile -t SOURCE_FILES < <(git ls-files Dockerfile .dockerignore bin security-overrides.txt security-overrides.json security-downloads.txt)
OPEN_WEBUI_SOURCE=$(cat "${SOURCE_FILES[@]}" | sha256sum | cut -c1-16)
export OPEN_WEBUI_SOURCE

GROUPS_IN_ORDER=(build docs compose unit image audit e2e)
NEEDS_IMAGE=(image audit e2e)
UPGRADE_PATH=false
FROM="${GROUPS_IN_ORDER[0]}"
TO="${GROUPS_IN_ORDER[-1]}"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --list) printf '%s\n' "${GROUPS_IN_ORDER[@]}"; exit 0 ;;
        --from) FROM="${2:-}"; shift 2 ;;
        --to) TO="${2:-}"; shift 2 ;;
        # build, unit, image and the upgrade path of e2e, for a change of `start.py --reindex`
        --upgrade-path) UPGRADE_PATH=true; shift ;;
        *) echo "usage: tests/run-all.sh [--list] [--from <group>] [--to <group>] [--upgrade-path]" >&2; exit 2 ;;
    esac
done
index() {
    local i
    for i in "${!GROUPS_IN_ORDER[@]}"; do
        [[ "${GROUPS_IN_ORDER[$i]}" == "$1" ]] && { echo "$i"; return 0; }
    done
    echo "tests/run-all.sh: unknown group «$1», the groups are: ${GROUPS_IN_ORDER[*]}" >&2
    return 1
}
if [[ "${UPGRADE_PATH}" == true ]]; then
    GROUPS_IN_ORDER=(build unit image e2e)
    export E2E_UPGRADE_ONLY=true
fi
FIRST=$(index "${FROM}") || exit 2
LAST=$(index "${TO}") || exit 2
if [[ ${FIRST} -gt ${LAST} ]]; then
    echo "tests/run-all.sh: --from ${FROM} comes after --to ${TO}" >&2
    exit 2
fi

# why the image cannot be tested, or nothing when it is the image of the current files
image_blocked() {
    local built
    built=$(docker image inspect --format "{{index .Config.Labels \"${LABEL}\"}}" "${IMAGE}" 2>/dev/null) \
        || { echo "${IMAGE} does not exist"; return; }
    [[ "${built}" == "${OPEN_WEBUI_SOURCE}" ]] \
        || echo "${IMAGE} was built from other files (${LABEL} ${built:-missing}, the current files ${OPEN_WEBUI_SOURCE})"
}

FAILED=()
BLOCKED=()
BUILD_FAILED=""
for group in "${GROUPS_IN_ORDER[@]:${FIRST}:$((LAST - FIRST + 1))}"; do
    script="test:${group}"
    [[ "${group}" == build ]] && script=build
    if [[ " ${NEEDS_IMAGE[*]} " == *" ${group} "* ]]; then
        reason="${BUILD_FAILED:-$(image_blocked)}"
        if [[ -n "${reason}" ]]; then
            echo "==> npm run ${script}: blocked, ${reason}"
            BLOCKED+=("${script}")
            continue
        fi
    fi
    echo "==> npm run ${script}"
    if [[ "${group}" == build ]]; then
        # a failed build leaves no older image behind to be tested
        docker image rm "${IMAGE}" > /dev/null 2>&1
        npm run --silent build || { FAILED+=(build); BUILD_FAILED="the build of this run failed"; }
    else
        npm run --silent "${script}" || FAILED+=("${script}")
    fi
done
if [[ ${#FAILED[@]} -gt 0 || ${#BLOCKED[@]} -gt 0 ]]; then
    [[ ${#FAILED[@]} -gt 0 ]] && echo "==> red: ${FAILED[*]}"
    [[ ${#BLOCKED[@]} -gt 0 ]] && echo "==> blocked: ${BLOCKED[*]}"
    exit 1
fi
echo "==> every group from ${FROM} to ${TO} green"
