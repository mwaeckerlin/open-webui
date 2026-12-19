#!/usr/bin/env bash
# Builds the image once and runs every test group of package.json in turn; a
# red group does not stop the groups after it, so one run names everything
# there is to repair. `image`, `audit`, `e2e` and `homes` test the image `build` built.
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

# the tests build and test open-webui-test:<owner>, the private image of this
# checkout (tests/image-build.sh, under the lock of its stack); they never build,
# tag, read or remove mwaeckerlin/open-webui:*, which `npm run build` publishes
source tests/stack.sh
IMAGE="${PRIVATE_IMAGE}"
LABEL="org.mwaeckerlin.open-webui.source"

GROUPS_IN_ORDER=(build docs compose stack unprivileged unit image audit e2e homes)
NEEDS_IMAGE=(image audit e2e homes)
UPGRADE_PATH=false
FROM=""
TO=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --list) printf '%s\n' "${GROUPS_IN_ORDER[@]}"; exit 0 ;;
        --from | --to)
            # a missing value is refused before the shift, which would fail and leave the loop on the same argument
            if [[ $# -lt 2 || -z "$2" || "$2" == --* ]]; then
                echo "tests/run-all.sh: $1 needs a group; usage: tests/run-all.sh [--list] [--from <group>] [--to <group>] [--upgrade-path]" >&2
                exit 2
            fi
            [[ "$1" == --from ]] && FROM="$2" || TO="$2"
            shift 2 ;;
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
# the groups of the run, from its first to its last, unless --from or --to names another
FROM="${FROM:-${GROUPS_IN_ORDER[0]}}"
TO="${TO:-${GROUPS_IN_ORDER[-1]}}"
FIRST=$(index "${FROM}") || exit 2
LAST=$(index "${TO}") || exit 2
if [[ ${FIRST} -gt ${LAST} ]]; then
    echo "tests/run-all.sh: --from ${FROM} comes after --to ${TO}" >&2
    exit 2
fi

# the hash of every tracked file the Dockerfile copies from the repository, and of the
# Dockerfile, measured before anything is built; a source that cannot be measured stops the run
BASELINE=$(source_fingerprint) || { echo "tests/run-all.sh: the sources of the image cannot be measured; nothing is built or tested" >&2; exit 1; }

# why the image cannot be tested, or nothing when it is the image of the files as they are now
image_blocked() {
    local built current
    current=$(source_fingerprint) || { echo "the current files cannot be measured"; return; }
    built=$(docker image inspect --format "{{index .Config.Labels \"${LABEL}\"}}" "${IMAGE}" 2>/dev/null) \
        || { echo "${IMAGE} does not exist"; return; }
    [[ "${built}" == "${current}" ]] \
        || echo "${IMAGE} was built from other files (${LABEL} ${built:-missing}, the current files ${current})"
}

FAILED=()
BLOCKED=()
BUILD_FAILED=""
for group in "${GROUPS_IN_ORDER[@]:${FIRST}:$((LAST - FIRST + 1))}"; do
    script="test:${group}"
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
        # the build removes the private image first, so a failed build leaves no older image to be tested
        npm run --silent "${script}" || { FAILED+=(build); BUILD_FAILED="the build of this run failed"; }
    else
        npm run --silent "${script}" || FAILED+=("${script}")
    fi
done
if [[ ${#FAILED[@]} -gt 0 || ${#BLOCKED[@]} -gt 0 ]]; then
    [[ ${#FAILED[@]} -gt 0 ]] && echo "==> red: ${FAILED[*]}"
    [[ ${#BLOCKED[@]} -gt 0 ]] && echo "==> blocked: ${BLOCKED[*]}"
    exit 1
fi
# the verdict holds for the files as they were measured at the start
FINAL=$(source_fingerprint) || FINAL=""
if [[ "${FINAL}" != "${BASELINE}" ]]; then
    echo "==> the files the Dockerfile copies changed during the run (${BASELINE} at the start, ${FINAL:-not measurable} at the end), so no group counts as green"
    exit 1
fi
echo "==> every group from ${FROM} to ${TO} green"
