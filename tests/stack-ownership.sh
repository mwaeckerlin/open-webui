#!/usr/bin/env bash
# Ownership contract of tests/stack.sh, tests/run-e2e.sh, tests/image-check.sh and
# tests/image-contract.sh, with a fake `docker` first in PATH: a stack is changed
# only when its containers, volumes and networks were listed and every one of them
# carries this checkout's owner label, only while the lock of the stack is free,
# and a failed removal stops the runner before it starts anything. The fake docker
# records its calls; no stack is started.
#
# Usage: tests/stack-ownership.sh

set -uo pipefail
ROOT="$(dirname "$(dirname "$(realpath "$0")")")"
OWNER="$(printf '%s' "${ROOT}" | sha256sum | cut -c1-8)"
STACK=open-webui-e2e
RUNNER=run-e2e.sh

PASS=0
FAIL=0
declare -a FAILED_NAMES

_pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
_fail() { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); echo "  FAIL  $1: $2"; }

WORK=$(mktemp -d)
trap '[[ -n "${OSV_PID:-}" ]] && kill "${OSV_PID}" 2> /dev/null; rm -rf "${WORK}"' EXIT
mkdir "${WORK}/bin" "${WORK}/gitbin"
REAL_GIT=$(command -v git)
# a git that fails, lists nothing or lists one more file from a given call on, and an npm that only succeeds
cat > "${WORK}/gitbin/git" << FAKE
#!/usr/bin/env bash
if [[ "\$1" == ls-files ]]; then
    count=\$(cat "\${FAKE_GIT_COUNT}" 2> /dev/null || echo 0)
    echo \$((count + 1)) > "\${FAKE_GIT_COUNT}"
    [[ "\${FAKE_GIT:-ok}" == fail ]] && { echo "fatal: not a git repository" >&2; exit 128; }
    [[ "\${FAKE_GIT:-ok}" == empty ]] && exit 0
    ${REAL_GIT} "\$@"
    [[ -n "\${FAKE_GIT_CHANGE_AT:-}" && \$((count + 1)) -ge \${FAKE_GIT_CHANGE_AT} ]] && echo README.md
    exit 0
fi
exec ${REAL_GIT} "\$@"
FAKE
cat > "${WORK}/gitbin/npm" << 'FAKE'
#!/usr/bin/env bash
echo "npm $*" >> "${FAKE_DOCKER_LOG}"
exit 0
FAKE
chmod +x "${WORK}/gitbin/git" "${WORK}/gitbin/npm"
cat > "${WORK}/bin/docker" << 'FAKE'
#!/usr/bin/env bash
echo "$* [project=${COMPOSE_PROJECT_NAME:-}]" >> "${FAKE_DOCKER_LOG}"
# a daemon that holds state in FAKE_STATE: a container outlives the client that attached to it
# until it is removed through the API, a tag exists after its build, and every removal of a tag
# observes whether the lock of the stack is still held
if [[ -n "${FAKE_STATE:-}" ]]; then
    case "$1" in
        build)
            tag=""
            for ((i = 1; i <= $#; i++)); do [[ "${!i}" == -t ]] && { j=$((i + 1)); tag="${!j}"; }; done
            if [[ -n "${FAKE_BUILD_SLEEP:-}" ]]; then
                trap '' TERM
                touch "${FAKE_STATE}/active-build"
                sleep "${FAKE_BUILD_SLEEP}"
            fi
            [[ -n "${tag}" ]] && touch "${FAKE_STATE}/tag-${tag//[:\/]/_}"
            exit 0 ;;
        run)
            if [[ " $* " != *" -d "* ]]; then
                label=""
                for arg in "$@"; do [[ "${arg}" == open-webui.e2e-run=* ]] && label="${arg}"; done
                id=$(printf '%064d' "$$")
                echo "${label}" > "${FAKE_STATE}/container-${id}"
                touch "${FAKE_STATE}/active-run"
                waited=0
                while [[ -f "${FAKE_STATE}/container-${id}" && ${waited} -lt $((${FAKE_RUN_SLEEP:-0} * 10)) ]]; do
                    sleep 0.1
                    waited=$((waited + 1))
                done
                # a container removed through the API ends the client of its run
                [[ -f "${FAKE_STATE}/container-${id}" ]] || exit 137
                # a container that stays behind although the run ended
                [[ -n "${FAKE_LEAVE_CONTAINER:-}" ]] || rm -f "${FAKE_STATE}/container-${id}"
                FAKE_RUN_SLEEP=0
            fi ;;
        rm)
            if [[ " $* " == *" -fv "* ]]; then
                [[ -n "${FAKE_RM_V_FAIL:-}" ]] && { echo "Error: cannot remove" >&2; exit 1; }
                # a removal that is answered with success and leaves the container
                [[ -n "${FAKE_RM_KEEPS:-}" ]] && exit 0
                rm -f "${FAKE_STATE}/container-${!#}"
                exit 0
            fi ;;
        ps)
            if [[ " $* " == *" --quiet "* ]]; then
                [[ "${FAKE_LABEL_LIST:-ok}" == fail ]] && exit 1
                [[ -n "${FAKE_STATE_EXTRA_ID:-}" ]] && echo "${FAKE_STATE_EXTRA_ID}"
                filter=""
                for arg in "$@"; do [[ "${arg}" == label=open-webui.e2e-run=* ]] && filter="${arg#label=}"; done
                for file in "${FAKE_STATE}"/container-*; do
                    [[ -f "${file}" ]] && grep -q -F -- "${filter}" "${file}" && echo "${file##*container-}"
                done
                exit 0
            fi ;;
        image)
            if [[ "$2" == ls ]]; then
                reference="${*: -1}"
                reference="${reference#reference=}"
                [[ -f "${FAKE_STATE}/tag-${reference//[:\/]/_}" ]] && echo "0123456789ab"
                exit 0
            fi
            if [[ "$2" == rm ]]; then
                touch "${FAKE_STATE}/cleanup"
                exec 7> "${FAKE_LOCK_FILE}"
                if flock -n 7; then echo "lock free during removal" >> "${FAKE_DOCKER_LOG}"; else echo "lock held during removal" >> "${FAKE_DOCKER_LOG}"; fi
                [[ -n "${FAKE_RM_SLEEP:-}" ]] && sleep "${FAKE_RM_SLEEP}"
                rm -f "${FAKE_STATE}/tag-${3//[:\/]/_}"
                exit 0
            fi ;;
    esac
fi
# compose refuses a file whose ${VAR:?message} variable is unset or empty
if [[ "$1" == compose ]]; then
    args=("$@")
    for ((i = 0; i < ${#args[@]}; i++)); do
        [[ "${args[i]}" == -f ]] || continue
        for var in $(grep -o -E '\$\{[A-Za-z_][A-Za-z0-9_]*:\?' "${args[i+1]}" 2> /dev/null | tr -d '${:?'); do
            if [[ -z "${!var:-}" ]]; then
                echo "required variable ${var} is missing a value" >&2
                exit 1
            fi
        done
    done
fi
# the observations of tests/e2e-helpers.sh
if [[ "$1" == compose && " $* " == *" ps -q "* ]]; then
    [[ "${FAKE_COMPOSE_PS:-ok}" == fail ]] && exit 1
    [[ -n "${FAKE_COMPOSE_IDS:-}" ]] && printf '%s\n' ${FAKE_COMPOSE_IDS}
    exit 0
fi
if [[ "$1" == compose && " $* " == *" logs "* ]]; then
    echo "a line of the log"
    [[ "${FAKE_LOGS:-ok}" == fail ]] && exit 1
    exit 0
fi
# the containers a contract started, found by the label of its invocation
if [[ "$1" == ps && " $* " == *" --quiet "* ]]; then
    [[ -n "${FAKE_LABEL_SLEEP:-}" ]] && sleep "${FAKE_LABEL_SLEEP}"
    [[ "${FAKE_LABEL_LIST:-ok}" == fail ]] && exit 1
    [[ -n "${FAKE_LABEL_IDS:-}" ]] && printf '%s\n' ${FAKE_LABEL_IDS}
    exit 0
fi
if [[ "$1" == ps ]]; then
    case "${FAKE_PS:-empty}" in
        fail) exit 1 ;;
        empty) ;;
        own) echo "c1 ${FAKE_OWNER}" ;;
        foreign) echo "c1 ffffffff" ;;
        unlabelled) echo "c1 " ;;
        mixed) echo "c1 ${FAKE_OWNER}"; echo "c2 ${FAKE_OWNER}"; echo "c3 " ;;
    esac
fi
if [[ "$1" == compose && " $* " == *" down "* && "${FAKE_DOWN:-ok}" == fail ]]; then
    exit 1
fi
if [[ "$1 $2" == "image rm" && "${FAKE_RM:-ok}" == fail ]]; then
    exit 1
fi
case "$1" in
    rm)
        [[ "${FAKE_CONTAINER_RM:-ok}" == fail ]] && { echo "Error: cannot remove" >&2; exit 1; }
        [[ -n "${FAKE_RM_FAIL_ID:-}" && " $* " == *" ${FAKE_RM_FAIL_ID} "* ]] && { echo "Error: cannot remove" >&2; exit 1; } ;;
    tag) [[ "${FAKE_TAG:-ok}" == fail ]] && { echo "Error: no such image" >&2; exit 1; } ;;
    build)
        # a build that an interrupt ends before it finishes
        if [[ -n "${FAKE_BUILD_SLEEP:-}" ]]; then
            trap 'echo "build terminated" >> "${FAKE_DOCKER_LOG}"; exit 143' TERM
            sleep "${FAKE_BUILD_SLEEP}" &
            wait $!
        fi ;;
    run)
        [[ -n "${FAKE_RUN_STATUS:-}" ]] && exit "${FAKE_RUN_STATUS}"
        if [[ " $* " == *" -d "* ]]; then
            case "${FAKE_RUN_D:-ok}" in
                fail) echo "Error response from daemon: start failed" >&2; exit 1 ;;
                none) echo "not an id" ;;
                idfail) printf '%064d\n' 0; exit 1 ;;
                *) printf '%064d\n' 0 ;;
            esac
            exit 0
        fi
        [[ -n "${FAKE_RUN_SLEEP:-}" ]] && sleep "${FAKE_RUN_SLEEP}"
        # the answers of the frontend image and of the Python of the image to the audit
        if [[ "${FAKE_AUDIT:-no}" == yes ]]; then
            case " $* " in
                *" --entrypoint npm "*) echo '{"vulnerabilities":{},"metadata":{"vulnerabilities":{"total":0}}}'; exit "${FAKE_NPM_STATUS:-0}" ;;
                *" --entrypoint cat "*) echo '{"packages":{}}'; exit "${FAKE_LOCK_STATUS:-0}" ;;
                *" --entrypoint /opt/open-webui/venv/bin/python "*) echo '[["pkg","1.0"]]'; exit 0 ;;
            esac
        fi
        # the answers of the real image to the probes of the image contract
        if [[ "${FAKE_REAL:-no}" == yes ]]; then
            entry=""
            for ((i = 1; i <= $#; i++)); do
                [[ "${!i}" == --entrypoint ]] && { j=$((i + 1)); entry="${!j}"; }
            done
            code="${*: -1}"
            if [[ "${entry}" != /opt/open-webui/venv/bin/python ]]; then
                exit "${FAKE_PROBE_STATUS:-127}"
            fi
            case "${code}" in
                *homes.Records*) echo "[[('u-json', 'text'), ('u-none', 'null'), ('u-null', 'text')], (False, None), ['u-json', True, False, False, False, {'oidc': {'sub': 'mallory'}}, True, {'oidc': {'sub': 'marc', 'idp_sub': 'h'}}], ['u-none', True, True, False, False, {'oidc': {'sub': 'mallory'}}, True, {'oidc': {'sub': 'marc', 'idp_sub': 'h'}}], ['u-null', True, False, True, False, {'oidc': {'sub': 'mallory'}}, True, {'oidc': {'sub': 'marc', 'idp_sub': 'h'}}]]" ;;
                *DATA_DIR*) echo "/data 100 True" ;;
                *getgroups*) echo "100 1000 500 1000" ;;
                *AutoTokenizer*) echo "a warning of a library"; echo "True True True True" ;;
                *find_spec*) echo "[] False openai openai" ;;
                *HOST_GNU_TYPE*) echo "x86_64-linux-musl True False" ;;
                *ffmpeg*) echo "0 0 0" ;;
                */tmp/serverless*) echo "3 3 ['first']" ;;
                */tmp/threaded*) echo "['first']" ;;
                */tmp/chroma*) echo "['first']" ;;
                *variables.txt*) echo "['open_webui_homes.py', 'open_webui_homes_app.py', 'start.py'] True True true false" ;;
                *EpubLoader*) echo "[True, True]" ;;
                *ctypes.CDLL*) echo "True []" ;;
            esac
            exit "${FAKE_PYTHON_STATUS:-0}"
        fi ;;
    exec) [[ -n "${FAKE_EXEC_SLEEP:-}" ]] && sleep "${FAKE_EXEC_SLEEP}" ;;
    # the package.json of the image under test, which tests/image-build.sh reads from its release probe
    cp)
        if [[ "$2" == *:/app/package.json ]]; then
            printf '{\n  "name": "open-webui",\n  "version": "%s"\n}\n' "${FAKE_VERSION:-9.9.9}" > "$3"
        fi ;;
    volume | network)
        if [[ "$2" == ls ]]; then
            mode="${FAKE_VOLUMES:-absent}"
            [[ "$1" == network ]] && mode="${FAKE_NETWORKS:-absent}"
            # the filter of the call: the project label of Compose or the name prefix; the
            # resource shows up only under the filters of FAKE_VIA (label, name or both)
            filter=none
            [[ " $* " == *" --filter label="* ]] && filter=label
            [[ " $* " == *" --filter name="* ]] && filter=name
            via="${FAKE_VIA:-both}"
            if [[ "${via}" == both || "${via}" == "${filter}" ]]; then
                case "${mode}" in
                    fail) exit 1 ;;
                    own) echo "${COMPOSE_PROJECT_NAME}_x ${FAKE_OWNER}" ;;
                    foreign) echo "${COMPOSE_PROJECT_NAME}_x ffffffff" ;;
                    unlabelled) echo "${COMPOSE_PROJECT_NAME}_x " ;;
                    mixed) echo "${COMPOSE_PROJECT_NAME}_x ${FAKE_OWNER}"; echo "${COMPOSE_PROJECT_NAME}_y " ;;
                esac
            fi
            # the name filter also matches inside a name: a resource of another project
            [[ "${filter}" == name && "${FAKE_SUBSTRING:-no}" == yes ]] && echo "backup_${COMPOSE_PROJECT_NAME}_data "
        fi ;;
    image)
        [[ "$2" == inspect && "${FAKE_INSPECT:-ok}" == absent ]] && exit 1
        # a producer that fails after it printed what the assertion expects
        if [[ "$2" == inspect && "${FAKE_INSPECT:-ok}" == failwithoutput && "$*" == *Config.Volumes* ]]; then
            echo "/data "
            exit 1
        fi
        if [[ "$2" == inspect && "$*" == *org.mwaeckerlin.open-webui.source* && -n "${FAKE_LABEL:-}" ]]; then
            echo "${FAKE_LABEL}"
            exit 0
        fi
        if [[ "$2" == inspect && "${FAKE_REAL:-no}" == yes ]]; then
            case "$*" in
                *Config.Volumes*) echo "/data " ;;
                *Healthcheck*) echo '["CMD","/opt/open-webui/venv/bin/python","/opt/open-webui/bin/start.py","--health"]' ;;
            esac
            exit 0
        fi
        if [[ "$2" == ls ]]; then
            case "${FAKE_IMAGE_LS:-present}" in
                fail) exit 1 ;;
                absent) ;;
                *) echo "0123456789ab" ;;
            esac
        fi ;;
esac
exit 0
FAKE
chmod +x "${WORK}/bin/docker"
# the release redirect of GitHub, which tests/image-build.sh reads, without the network
cat > "${WORK}/bin/curl" << 'FAKE'
#!/usr/bin/env bash
printf 'HTTP/2 302\r\nlocation: https://github.com/open-webui/open-webui/releases/tag/%s\r\n\r\n' "${FAKE_RELEASE:-v9.9.9}"
FAKE
chmod +x "${WORK}/bin/curl"
export PATH="${WORK}/bin:${PATH}"
export FAKE_DOCKER_LOG="${WORK}/docker.log"
export FAKE_OWNER="${OWNER}"
export E2E_LOCK_DIR="${WORK}/locks"

# a command of the fake log that changes a stack
_changed() { grep -q -E '^(compose .* )?(down|up|run|build|rm|kill|start|restart|exec|tag|save|image)( |$)' "${FAKE_DOCKER_LOG}"; }

# _helper <listing> <down>: stack_down of the helper under the fake listing
_helper() {
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(FAKE_PS="$1" FAKE_DOWN="$2" bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); stack_down' _ "${ROOT}" "${STACK}" 2>&1)
    STATUS=$?
}

echo "==> Ownership contract: tests/stack.sh and tests/${RUNNER}"

# the own stack, and a successfully listed empty one, are removed under the project of the checkout
for listing in own empty; do
    _helper "${listing}" ok
    if [[ ${STATUS} -eq 0 ]] && grep -q "^compose -f x.yml down --volumes --remove-orphans \[project=${STACK}-${OWNER}\]" "${FAKE_DOCKER_LOG}"; then
        _pass "${listing}_stack_is_removed_under_the_project_of_the_checkout"
    else
        _fail "${listing}_stack_is_removed_under_the_project_of_the_checkout" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"
    fi
done

# a failing removal fails the helper
_helper own fail
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"failed"* ]]; then
    _pass "failed_removal_fails_the_helper"
else
    _fail "failed_removal_fails_the_helper" "exit ${STATUS}: ${OUTPUT}"
fi

# the final cleanup of a runner: it keeps the status of the work, and a green
# run turns red when the removal of the stack or of an image fails
# _finish <work-status> <down> <image-rm>: a runner trap around work that exits with <work-status>
_finish() {
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(FAKE_PS=own FAKE_DOWN="$2" FAKE_RM="$3" bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); cleanup() { stack_down && stack_image_rm img:1; }; STACK_CLEANUP=cleanup; trap stack_finish EXIT; exit "$3"' _ "${ROOT}" "${STACK}" "$1" 2>&1)
    STATUS=$?
}
_finish 0 ok ok
if [[ ${STATUS} -eq 0 ]]; then _pass "green_run_stays_green_after_a_clean_cleanup"; else _fail "green_run_stays_green_after_a_clean_cleanup" "exit ${STATUS}: ${OUTPUT}"; fi
_finish 0 fail ok
if [[ ${STATUS} -ne 0 ]]; then _pass "green_run_turns_red_when_the_stack_removal_fails"; else _fail "green_run_turns_red_when_the_stack_removal_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_finish 0 ok fail
if [[ ${STATUS} -ne 0 ]]; then _pass "green_run_turns_red_when_the_image_removal_fails"; else _fail "green_run_turns_red_when_the_image_removal_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_finish 3 fail fail
if [[ ${STATUS} -eq 3 ]]; then _pass "red_run_keeps_its_status_when_the_cleanup_fails"; else _fail "red_run_keeps_its_status_when_the_cleanup_fails" "exit ${STATUS}: ${OUTPUT}"; fi

# the runner keeps a stack it cannot list, one with a container of another
# owner, and one with a container without an owner label, also at the end of a list
for listing in fail foreign unlabelled mixed; do
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(FAKE_PS="${listing}" bash "${ROOT}/tests/${RUNNER}" 2>&1)
    STATUS=$?
    if [[ ${STATUS} -ne 0 ]] && ! _changed && [[ "${OUTPUT}" == *"could not be listed"* || "${OUTPUT}" == *"another owner or without an owner label"* ]]; then
        _pass "runner_keeps_the_stack_on_a_${listing}_listing"
    else
        _fail "runner_keeps_the_stack_on_a_${listing}_listing" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
    fi
done

# a removal that fails at the start stops the runner before it tags, builds or starts anything
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own FAKE_DOWN=fail bash "${ROOT}/tests/${RUNNER}" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 ]] && ! grep -q -E '^(compose .* )?(up|run|build|exec|tag|save|image)( |$)' "${FAKE_DOCKER_LOG}" && [[ "${OUTPUT}" == *"failed, so it may still stand"* ]]; then
    _pass "runner_does_not_start_after_a_failed_removal"
else
    _fail "runner_does_not_start_after_a_failed_removal" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi

# the variables the compose file requires are defined before the first compose
# call, with none of them in the environment of the runner; the fake compose
# refuses a missing one like compose does
for variable in E2E_OWNER E2E_IMAGE E2E_CHECK_IMAGE E2E_BROWSER_IMAGE E2E_PROXY_IMAGE E2E_EMBEDDING_IMAGE E2E_WHISPER_IMAGE E2E_PREVIOUS_IMAGE; do unset "${variable}"; done
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own FAKE_DOWN=fail bash "${ROOT}/tests/${RUNNER}" 2>&1)
if [[ "${OUTPUT}" != *"required variable"* ]] && grep -q -E '^compose .* down ' "${FAKE_DOCKER_LOG}"; then
    _pass "runner_defines_the_required_variables_before_the_first_compose_call"
else
    _fail "runner_defines_the_required_variables_before_the_first_compose_call" "${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi

# the runner takes the private image of the checkout as it is: it reads it, tags nothing and
# touches no tag of mwaeckerlin/open-webui; without that image it stops before it builds or starts
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own FAKE_INSPECT=absent bash "${ROOT}/tests/${RUNNER}" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  image_exists"* ]] && grep -q "^image inspect open-webui-test:${OWNER}" "${FAKE_DOCKER_LOG}" && ! grep -q -E '^(tag|pull) ' "${FAKE_DOCKER_LOG}" && ! grep -q -E '^compose .* (build|up|run) ' "${FAKE_DOCKER_LOG}"; then
    _pass "runner_stops_without_the_private_image_and_tags_nothing"
else
    _fail "runner_stops_without_the_private_image_and_tags_nothing" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi
# the runner with --previous takes the released image as its own reference, pulled when absent,
# and the private image of the checkout is not read
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own FAKE_INSPECT=absent bash "${ROOT}/tests/${RUNNER}" --previous 2>&1)
if grep -q "^pull mwaeckerlin/open-webui:1.0.0-20261127" "${FAKE_DOCKER_LOG}" && ! grep -q "open-webui-test:${OWNER}" "${FAKE_DOCKER_LOG}" && ! grep -q -E '^(tag|rmi) |^image rm mwaeckerlin/' "${FAKE_DOCKER_LOG}"; then
    _pass "previous_run_uses_the_released_image_as_its_own_reference"
else
    _fail "previous_run_uses_the_released_image_as_its_own_reference" "${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi
# the image build builds the private image under the lock, with the fingerprint of the sources,
# removes the old one first, and a failed removal stops it before the build
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(bash "${ROOT}/tests/image-build.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -eq 0 ]] && grep -q "^image rm open-webui-test:${OWNER}" "${FAKE_DOCKER_LOG}" && grep -q -E "^build --target open-webui --build-arg OPEN_WEBUI_SOURCE=[0-9a-f]{16} --build-arg OPEN_WEBUI_RELEASE=v9\.9\.9 -t open-webui-test:${OWNER} \." "${FAKE_DOCKER_LOG}" && grep -q "^rm -f open-webui-e2e-${OWNER}-release-probe " "${FAKE_DOCKER_LOG}"; then
    _pass "image_build_builds_the_private_image_of_the_checkout"
else
    _fail "image_build_builds_the_private_image_of_the_checkout" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"
fi
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_RM=fail bash "${ROOT}/tests/image-build.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 ]] && ! grep -q '^build ' "${FAKE_DOCKER_LOG}"; then _pass "image_build_stops_when_the_old_image_cannot_be_removed"; else _fail "image_build_stops_when_the_old_image_cannot_be_removed" "exit ${STATUS}: ${OUTPUT: -300}"; fi
# an image whose Open WebUI is not the latest release fails the build
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_VERSION=9.9.8 bash "${ROOT}/tests/image-build.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"the image carries 9.9.8, the latest release is v9.9.9"* ]] && grep -q "^rm -f open-webui-e2e-${OWNER}-release-probe " "${FAKE_DOCKER_LOG}"; then _pass "image_build_fails_when_the_image_carries_another_release"; else _fail "image_build_fails_when_the_image_carries_another_release" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"; fi
# a release probe that a killed build left holds the image: the build removes it before the image
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_LABEL_IDS=probe1 bash "${ROOT}/tests/image-build.sh" 2>&1)
STATUS=$?
PROBE_LINE=$(grep -n -m 1 "^rm -f probe1 " "${FAKE_DOCKER_LOG}" | cut -d: -f1)
IMAGE_LINE=$(grep -n -m 1 "^image rm open-webui-test:${OWNER} " "${FAKE_DOCKER_LOG}" | cut -d: -f1)
if [[ ${STATUS} -eq 0 && -n "${PROBE_LINE}" && -n "${IMAGE_LINE}" && ${PROBE_LINE} -lt ${IMAGE_LINE} ]] && grep -q -F -- "ps -a --quiet --filter name=^/open-webui-e2e-${OWNER}-release-probe\$ --filter ancestor=open-webui-test:${OWNER} " "${FAKE_DOCKER_LOG}"; then _pass "image_build_removes_a_release_probe_left_by_a_killed_build_before_the_image"; else _fail "image_build_removes_a_release_probe_left_by_a_killed_build_before_the_image" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"; fi
# the shared tags are never read: no call of any test script names mwaeckerlin/open-webui, so a
# build of that tag in between cannot change what is checked
: > "${FAKE_DOCKER_LOG}"
for script in image-build.sh image-check.sh audit-check.sh; do FAKE_PS=own bash "${ROOT}/tests/${script}" > /dev/null 2>&1; done
FAKE_PS=own FAKE_INSPECT=absent bash "${ROOT}/tests/${RUNNER}" > /dev/null 2>&1
if [[ -s "${FAKE_DOCKER_LOG}" ]] && ! grep -q "mwaeckerlin/open-webui" "${FAKE_DOCKER_LOG}"; then
    _pass "no_call_of_the_test_scripts_names_the_shared_tag"
else
    _fail "no_call_of_the_test_scripts_names_the_shared_tag" "$(grep "mwaeckerlin/open-webui" "${FAKE_DOCKER_LOG}")"
fi
# the scripts and the audit name the shared repository only for the released image of --previous
SHARED=$(grep -n "mwaeckerlin/open-webui" "${ROOT}"/tests/*.sh "${ROOT}/tests/audit.py" "${ROOT}/tests/e2e/docker-compose.yml" | grep -v -E 'stack-ownership.sh|compose-contract.sh|run-e2e.sh:.*E2E_PREVIOUS_IMAGE|^[^:]+:[0-9]+:\s*#')
if [[ -z "${SHARED}" ]]; then _pass "scripts_name_the_shared_repository_only_for_the_released_image"; else _fail "scripts_name_the_shared_repository_only_for_the_released_image" "${SHARED}"; fi
# the audit builds its frontend stage and reads the image under the private tags, and removes the
# frontend image again
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own bash "${ROOT}/tests/audit-check.sh" 2>&1)
if grep -q "^build --quiet --target frontend -t open-webui-audit-frontend:${OWNER} " "${FAKE_DOCKER_LOG}" && grep -q "^image rm open-webui-audit-frontend:${OWNER}" "${FAKE_DOCKER_LOG}" && ! grep -q "image rm open-webui-test" "${FAKE_DOCKER_LOG}"; then
    _pass "audit_builds_and_removes_its_frontend_image_of_the_checkout"
else
    _fail "audit_builds_and_removes_its_frontend_image_of_the_checkout" "${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi
OUTPUT=$(FAKE_INSPECT=absent bash "${ROOT}/tests/audit-check.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  image_exists"* ]]; then _pass "audit_stops_without_the_private_image"; else _fail "audit_stops_without_the_private_image" "exit ${STATUS}: ${OUTPUT: -300}"; fi

# the audit with answers of the frontend image, of the Python of the image and of an OSV stand-in:
# green with a clean cleanup, red with its status kept, and at every end, an interrupt included,
# the frontend image is looked up and removed and a failed lookup or removal turns a green run red
cat > "${WORK}/osv.py" << 'PY'
import http.server
import json
import sys


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        queries = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["queries"]
        data = json.dumps({"results": [{} for _ in queries]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *arguments):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
open(sys.argv[1], "w").write(str(server.server_port))
server.serve_forever()
PY
python3 "${WORK}/osv.py" "${WORK}/osv.port" &
OSV_PID=$!
for _ in $(seq 1 50); do [[ -s "${WORK}/osv.port" ]] && break; sleep 0.1; done
export AUDIT_OSV_URL="http://127.0.0.1:$(cat "${WORK}/osv.port")"
FRONT_RM="^image rm open-webui-audit-frontend:${OWNER}"
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_AUDIT=yes bash "${ROOT}/tests/audit-check.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -eq 0 ]] && grep -q "${FRONT_RM}" "${FAKE_DOCKER_LOG}" && ! grep -q "^image rm open-webui-test" "${FAKE_DOCKER_LOG}"; then _pass "green_audit_removes_its_frontend_image_and_keeps_the_private_image"; else _fail "green_audit_removes_its_frontend_image_and_keeps_the_private_image" "exit ${STATUS}: ${OUTPUT: -400}; $(cat "${FAKE_DOCKER_LOG}")"; fi
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_AUDIT=yes FAKE_LOCK_STATUS=1 bash "${ROOT}/tests/audit-check.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"cannot be read"* ]] && grep -q "${FRONT_RM}" "${FAKE_DOCKER_LOG}"; then _pass "red_audit_keeps_its_status_and_removes_its_frontend_image"; else _fail "red_audit_keeps_its_status_and_removes_its_frontend_image" "exit ${STATUS}: ${OUTPUT: -400}"; fi
# the interrupts go through the real wrapper, as a TERM to the wrapper alone while a controlled
# fake child is active (not to its process group), against a daemon that holds state: a container
# that outlives the killed client until it is removed through the API, the tag of a build, and an
# observation of the lock of the stack at the removal of the tag
LOCK_FILE="${E2E_LOCK_DIR}/e2e-${STACK}.lock"
# _audit_interrupt <wrapper> <active marker> <signals> <build seconds> [VAR=value]...
_audit_interrupt() {
    local wrapper="$1" marker="$2" signals="$3" build="$4"
    shift 4
    rm -rf "${WORK}/state"
    mkdir "${WORK}/state"
    : > "${FAKE_DOCKER_LOG}"
    env FAKE_STATE="${WORK}/state" FAKE_LOCK_FILE="${LOCK_FILE}" FAKE_AUDIT=yes FAKE_BUILD_SLEEP="${build}" "$@" bash "${wrapper}" > "${WORK}/wrapper.out" 2>&1 &
    local wrap=$!
    for _ in $(seq 1 100); do [[ -e "${WORK}/state/${marker}" ]] && break; sleep 0.1; done
    ACTIVE_SEEN=no
    [[ -e "${WORK}/state/${marker}" ]] && ACTIVE_SEEN=yes
    CONTAINERS_BEFORE=$(ls "${WORK}/state" | grep -c '^container-')
    kill "${wrap}"
    if [[ "${signals}" == 2 ]]; then
        sleep 0.5
        kill "${wrap}"
    fi
    wait "${wrap}"
    STATUS=$?
    # the lock is free once the wrapper has ended, and a build that the wrapper left behind has ended
    LOCK_AFTER=held
    flock -n "${LOCK_FILE}" true && LOCK_AFTER=free
    sleep $((build + 1))
    CONTAINERS_AFTER=$(ls "${WORK}/state" | grep -c '^container-')
    TAGS_AFTER=$(ls "${WORK}/state" | grep -c '^tag-')
}
# _audit_clean <owner>: the interrupted audit left nothing and held the lock while it cleaned up
_audit_clean() {
    [[ ${STATUS} -eq ${EXPECT_STATUS:-143} && "${ACTIVE_SEEN}" == yes && ${CONTAINERS_AFTER} -eq 0 && ${TAGS_AFTER} -eq 0 && "${LOCK_AFTER}" == free ]] \
        && grep -q "lock held during removal" "${FAKE_DOCKER_LOG}" && ! grep -q "lock free during removal" "${FAKE_DOCKER_LOG}" \
        && ! grep -q "^image rm open-webui-test" "${FAKE_DOCKER_LOG}"
}
_audit_report() {
    echo "exit ${STATUS}, active ${ACTIVE_SEEN}, containers ${CONTAINERS_BEFORE} before and ${CONTAINERS_AFTER} after, tags after ${TAGS_AFTER}, lock ${LOCK_AFTER}; $(cat "${FAKE_DOCKER_LOG}")"
}
_audit_interrupt "${ROOT}/tests/audit-check.sh" active-build 1 3
if _audit_clean && grep -q "^image rm open-webui-audit-frontend:${OWNER}" "${FAKE_DOCKER_LOG}"; then _pass "terminate_to_the_wrapper_alone_during_the_build_lets_the_build_end_and_removes_its_tag"; else _fail "terminate_to_the_wrapper_alone_during_the_build_lets_the_build_end_and_removes_its_tag" "$(_audit_report)"; fi
_audit_interrupt "${ROOT}/tests/audit-check.sh" active-run 1 0 FAKE_RUN_SLEEP=20
if _audit_clean && [[ ${CONTAINERS_BEFORE} -eq 1 ]] && grep -q -E '^rm -fv [0-9]{64}' "${FAKE_DOCKER_LOG}"; then _pass "terminate_to_the_wrapper_alone_during_the_audit_removes_the_container_that_outlived_its_client"; else _fail "terminate_to_the_wrapper_alone_during_the_audit_removes_the_container_that_outlived_its_client" "$(_audit_report)"; fi
_audit_interrupt "${ROOT}/tests/audit-check.sh" active-build 2 3 FAKE_RM_SLEEP=1
if _audit_clean && grep -q "^image rm open-webui-audit-frontend:${OWNER}" "${FAKE_DOCKER_LOG}"; then _pass "a_second_terminate_during_the_cleanup_cannot_cut_it_short"; else _fail "a_second_terminate_during_the_cleanup_cannot_cut_it_short" "$(_audit_report)"; fi
# negatives in a copy of the wrapper: without the ignored signals during the cleanup the second
# terminate ends it with the build running and the tag to come; without the removal of the
# containers by their label the container that outlived its client stays
MUT="$(realpath "${WORK}")/mut"
mkdir -p "${MUT}/tests"
cp "${ROOT}/tests/stack.sh" "${ROOT}/tests/audit.py" "${MUT}/tests/"
MOWNER="$(printf '%s' "${MUT}" | sha256sum | cut -c1-8)"
WRAPPER=$(<"${ROOT}/tests/audit-check.sh")
IGNORE="    trap '' INT TERM"
NOIGNORE="    :"
MUTANT="${WRAPPER/"${IGNORE}"/"${NOIGNORE}"}"
if [[ "${MUTANT}" != "${WRAPPER}" ]]; then
    printf '%s\n' "${MUTANT}" > "${MUT}/tests/audit-check.sh"
    _audit_interrupt "${MUT}/tests/audit-check.sh" active-build 2 3 FAKE_RM_SLEEP=1
    if [[ ${TAGS_AFTER} -ne 0 || "${LOCK_AFTER}" == held ]] || grep -q "lock free during removal" "${FAKE_DOCKER_LOG}"; then _pass "mutant_that_does_not_ignore_signals_during_the_cleanup_leaves_the_tag_behind"; else _fail "mutant_that_does_not_ignore_signals_during_the_cleanup_leaves_the_tag_behind" "$(_audit_report)"; fi
else
    _fail "mutant_of_the_ignored_signals_was_built" "the cleanup of tests/audit-check.sh has another form"
fi
SWEEP="    if ! remove_owned_containers; then"
NOSWEEP="    if false; then"
MUTANT="${WRAPPER/"${SWEEP}"/"${NOSWEEP}"}"
if [[ "${MUTANT}" != "${WRAPPER}" ]]; then
    printf '%s\n' "${MUTANT}" > "${MUT}/tests/audit-check.sh"
    _audit_interrupt "${MUT}/tests/audit-check.sh" active-run 1 0 FAKE_RUN_SLEEP=20
    if [[ ${CONTAINERS_AFTER} -ne 0 ]]; then _pass "mutant_without_the_removal_by_label_leaves_the_container_behind"; else _fail "mutant_without_the_removal_by_label_leaves_the_container_behind" "$(_audit_report)"; fi
else
    _fail "mutant_of_the_removal_by_label_was_built" "the cleanup of tests/audit-check.sh has another form"
fi
# an INT to the wrapper alone ends it with 130 after the same cleanup: timeout --foreground
# signals only the wrapper, not its process group, and a foreground command keeps INT enabled;
# the container of the audit is demonstrably there, as the sweep by its label removes it
rm -rf "${WORK}/state"
mkdir "${WORK}/state"
: > "${FAKE_DOCKER_LOG}"
env FAKE_STATE="${WORK}/state" FAKE_LOCK_FILE="${LOCK_FILE}" FAKE_AUDIT=yes FAKE_BUILD_SLEEP=0 FAKE_RUN_SLEEP=20 timeout --foreground --preserve-status --signal=INT 3 bash "${ROOT}/tests/audit-check.sh" > "${WORK}/wrapper.out" 2>&1
STATUS=$?
ACTIVE_SEEN=no
[[ -e "${WORK}/state/active-run" ]] && ACTIVE_SEEN=yes
LOCK_AFTER=held
flock -n "${LOCK_FILE}" true && LOCK_AFTER=free
CONTAINERS_AFTER=$(ls "${WORK}/state" | grep -c '^container-')
TAGS_AFTER=$(ls "${WORK}/state" | grep -c '^tag-')
EXPECT_STATUS=130
if _audit_clean && grep -q -E '^rm -fv [0-9]{64}' "${FAKE_DOCKER_LOG}" && grep -q "^image rm open-webui-audit-frontend:${OWNER}" "${FAKE_DOCKER_LOG}"; then _pass "interrupt_to_the_wrapper_during_the_audit_ends_with_130_sweeps_the_container_and_removes_the_tag"; else _fail "interrupt_to_the_wrapper_during_the_audit_ends_with_130_sweeps_the_container_and_removes_the_tag" "exit ${STATUS}, active ${ACTIVE_SEEN}, containers ${CONTAINERS_AFTER}, tags ${TAGS_AFTER}, lock ${LOCK_AFTER}; $(cat "${FAKE_DOCKER_LOG}")"; fi
EXPECT_STATUS=143

# the failures of the sweep of the containers turn a green audit red while the lock is held for the
# removal of the frontend image that follows; _audit_sweep_failure <expected text> [VAR=value]...
_audit_sweep_failure() {
    local expected="$1"
    shift
    rm -rf "${WORK}/state"
    mkdir "${WORK}/state"
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(env FAKE_STATE="${WORK}/state" FAKE_LOCK_FILE="${LOCK_FILE}" FAKE_AUDIT=yes "$@" bash "${ROOT}/tests/audit-check.sh" 2>&1)
    STATUS=$?
    LOCK_AFTER=held
    flock -n "${LOCK_FILE}" true && LOCK_AFTER=free
    [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"${expected}"* && "${OUTPUT}" == *"the containers of this audit could not all be removed"* \
        && "${LOCK_AFTER}" == free ]] \
        && grep -q "^image rm open-webui-audit-frontend:${OWNER}" "${FAKE_DOCKER_LOG}" \
        && grep -q "lock held during removal" "${FAKE_DOCKER_LOG}" && ! grep -q "lock free during removal" "${FAKE_DOCKER_LOG}"
}
if _audit_sweep_failure "could not be listed" FAKE_LABEL_LIST=fail; then _pass "green_audit_turns_red_when_the_listing_of_its_containers_fails"; else _fail "green_audit_turns_red_when_the_listing_of_its_containers_fails" "exit ${STATUS}, lock ${LOCK_AFTER}: ${OUTPUT: -400}; $(cat "${FAKE_DOCKER_LOG}")"; fi
if _audit_sweep_failure "which is no container id" FAKE_STATE_EXTRA_ID=not-an-id && ! grep -q "^rm -fv not-an-id" "${FAKE_DOCKER_LOG}"; then _pass "green_audit_turns_red_when_a_listed_id_is_no_64_hex_id_and_nothing_is_removed_by_it"; else _fail "green_audit_turns_red_when_a_listed_id_is_no_64_hex_id_and_nothing_is_removed_by_it" "exit ${STATUS}, lock ${LOCK_AFTER}: ${OUTPUT: -400}; $(cat "${FAKE_DOCKER_LOG}")"; fi
if _audit_sweep_failure "cannot remove" FAKE_LEAVE_CONTAINER=1 FAKE_RM_V_FAIL=1 && grep -q -E '^rm -fv [0-9]{64}' "${FAKE_DOCKER_LOG}"; then _pass "green_audit_turns_red_when_the_removal_of_a_container_fails"; else _fail "green_audit_turns_red_when_the_removal_of_a_container_fails" "exit ${STATUS}, lock ${LOCK_AFTER}: ${OUTPUT: -400}; $(cat "${FAKE_DOCKER_LOG}")"; fi
if _audit_sweep_failure "is still there" FAKE_LEAVE_CONTAINER=1 FAKE_RM_KEEPS=1 && grep -q -E '^rm -fv [0-9]{64}' "${FAKE_DOCKER_LOG}"; then _pass "green_audit_turns_red_when_a_container_is_still_listed_at_the_confirmation"; else _fail "green_audit_turns_red_when_a_container_is_still_listed_at_the_confirmation" "exit ${STATUS}, lock ${LOCK_AFTER}: ${OUTPUT: -400}; $(cat "${FAKE_DOCKER_LOG}")"; fi
OUTPUT=$(FAKE_AUDIT=yes FAKE_RM=fail bash "${ROOT}/tests/audit-check.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"could not be removed"* ]]; then _pass "green_audit_turns_red_when_the_frontend_image_cannot_be_removed"; else _fail "green_audit_turns_red_when_the_frontend_image_cannot_be_removed" "exit ${STATUS}: ${OUTPUT: -300}"; fi
OUTPUT=$(FAKE_AUDIT=yes FAKE_IMAGE_LS=fail bash "${ROOT}/tests/audit-check.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"could not be listed"* ]]; then _pass "green_audit_turns_red_when_the_frontend_image_cannot_be_looked_up"; else _fail "green_audit_turns_red_when_the_frontend_image_cannot_be_looked_up" "exit ${STATUS}: ${OUTPUT: -300}"; fi

# the freshness of the sources, with the real command line of tests/run-all.sh and tests/image-build.sh
# under a git that fails, lists nothing or lists one more file from a given call on, and an npm that
# only logs: the sources are measured before any build, again before the built image is used and at
# the end
FINGERPRINT=$(bash -c 'source "$1/tests/stack.sh"; source_fingerprint' _ "${ROOT}")
_run_all() {
    : > "${FAKE_DOCKER_LOG}"
    rm -f "${WORK}/git.count"
    OUTPUT=$(PATH="${WORK}/gitbin:${PATH}" FAKE_GIT_COUNT="${WORK}/git.count" timeout 60 bash "${ROOT}/tests/run-all.sh" "$@" 2>&1)
    STATUS=$?
}
for listing in fail empty; do
    FAKE_GIT="${listing}" _run_all --from build --to build
    if [[ ${STATUS} -eq 1 && "${OUTPUT}" == *"cannot be measured"* ]] && ! grep -q -E '^(build|npm) ' "${FAKE_DOCKER_LOG}"; then _pass "run_all_stops_before_the_build_on_a_${listing}_listing_of_the_sources"; else _fail "run_all_stops_before_the_build_on_a_${listing}_listing_of_the_sources" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"; fi
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(PATH="${WORK}/gitbin:${PATH}" FAKE_GIT="${listing}" FAKE_GIT_COUNT="${WORK}/git.count" bash "${ROOT}/tests/image-build.sh" 2>&1)
    STATUS=$?
    if [[ ${STATUS} -ne 0 ]] && ! grep -q -E '^(build|image rm) ' "${FAKE_DOCKER_LOG}"; then _pass "image_build_stops_before_it_removes_or_builds_on_a_${listing}_listing"; else _fail "image_build_stops_before_it_removes_or_builds_on_a_${listing}_listing" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"; fi
done
FAKE_LABEL="${FINGERPRINT}" _run_all --from image --to image
if [[ ${STATUS} -eq 0 && "${OUTPUT}" == *"green"* ]] && grep -q "^npm run --silent test:image" "${FAKE_DOCKER_LOG}"; then _pass "run_all_is_green_when_the_image_and_the_sources_agree"; else _fail "run_all_is_green_when_the_image_and_the_sources_agree" "exit ${STATUS}: ${OUTPUT: -300}"; fi
FAKE_LABEL="${FINGERPRINT}" FAKE_GIT_CHANGE_AT=2 _run_all --from image --to image
if [[ ${STATUS} -eq 1 && "${OUTPUT}" == *"was built from other files"* ]] && ! grep -q "^npm run --silent test:image" "${FAKE_DOCKER_LOG}"; then _pass "run_all_does_not_use_an_image_when_the_sources_changed_after_the_build"; else _fail "run_all_does_not_use_an_image_when_the_sources_changed_after_the_build" "exit ${STATUS}: ${OUTPUT: -300}"; fi
FAKE_LABEL="${FINGERPRINT}" FAKE_GIT_CHANGE_AT=3 _run_all --from image --to image
if [[ ${STATUS} -eq 1 && "${OUTPUT}" == *"changed during the run"* && "${OUTPUT}" != *"every group from image to image green"* ]]; then _pass "run_all_is_not_green_when_the_sources_changed_during_the_run"; else _fail "run_all_is_not_green_when_the_sources_changed_during_the_run" "exit ${STATUS}: ${OUTPUT: -300}"; fi
FAKE_GIT=ok FAKE_LABEL="" _run_all --from docs --to docs
if [[ ${STATUS} -eq 0 && "${OUTPUT}" == *"green"* ]]; then _pass "run_all_keeps_a_range_that_needs_no_image"; else _fail "run_all_keeps_a_range_that_needs_no_image" "exit ${STATUS}: ${OUTPUT: -300}"; fi
if grep -q -E '^\s+image: (mwaeckerlin/|open-webui)' "${ROOT}/tests/e2e/docker-compose.yml"; then
    _fail "compose_images_come_from_variables" "$(grep -n -E '^\s+image: (mwaeckerlin/|open-webui)' "${ROOT}/tests/e2e/docker-compose.yml")"
else
    _pass "compose_images_come_from_variables"
fi

# the image check runs the contract on the private image of the checkout, keeps it, and fails
# when it is not built
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own bash "${ROOT}/tests/image-check.sh" 2>&1)
if grep -q "^image inspect open-webui-test:${OWNER} " "${FAKE_DOCKER_LOG}" && grep -q "^run .* open-webui-test:${OWNER}" "${FAKE_DOCKER_LOG}" && ! grep -q -E '^(tag|image rm) ' "${FAKE_DOCKER_LOG}"; then
    _pass "image_check_runs_the_contract_on_the_private_image_and_keeps_it"
else
    _fail "image_check_runs_the_contract_on_the_private_image_and_keeps_it" "${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi
OUTPUT=$(FAKE_INSPECT=absent bash "${ROOT}/tests/image-check.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  image_exists"* ]]; then _pass "image_check_fails_when_the_image_is_not_built"; else _fail "image_check_fails_when_the_image_is_not_built" "exit ${STATUS}: ${OUTPUT: -300}"; fi

# the lock of the stack is held: the runner touches nothing
mkdir -p "${E2E_LOCK_DIR}"
exec 8> "${E2E_LOCK_DIR}/e2e-${STACK}.lock"
flock -n 8
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own bash "${ROOT}/tests/${RUNNER}" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 ]] && [[ ! -s "${FAKE_DOCKER_LOG}" ]] && [[ "${OUTPUT}" == *"another command of the stack ${STACK}"* ]]; then
    _pass "runner_changes_nothing_while_the_lock_is_held"
else
    _fail "runner_changes_nothing_while_the_lock_is_held" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi
# the image check takes the same lock before it tags anything
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_PS=own bash "${ROOT}/tests/image-check.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -ne 0 ]] && [[ ! -s "${FAKE_DOCKER_LOG}" ]] && [[ "${OUTPUT}" == *"another command of the stack ${STACK}"* ]]; then
    _pass "image_check_tags_nothing_while_the_lock_is_held"
else
    _fail "image_check_tags_nothing_while_the_lock_is_held" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
fi
# the image build and the audit take the same lock before they build or read anything
for script in image-build.sh audit-check.sh; do
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(FAKE_PS=own bash "${ROOT}/tests/${script}" 2>&1)
    STATUS=$?
    if [[ ${STATUS} -ne 0 ]] && [[ ! -s "${FAKE_DOCKER_LOG}" ]] && [[ "${OUTPUT}" == *"another command of the stack ${STACK}"* ]]; then
        _pass "${script%.sh}_changes_nothing_while_the_lock_is_held"
    else
        _fail "${script%.sh}_changes_nothing_while_the_lock_is_held" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"
    fi
done
exec 8>&-

# _contract <script> <image>...: the real contract script under the fake docker
# (environment of the call: FAKE_*); its output in OUTPUT, its status in STATUS
_contract() {
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(bash "${ROOT}/tests/$1" "${@:2}" 2>&1)
    STATUS=$?
}

# the check of unprivileged helpers, on fixtures of its own
_fixture() {
    rm -rf "${WORK}/fx" && mkdir -p "${WORK}/fx/$1"
    printf '%b' "$2" > "${WORK}/fx/$1/$3"
}
_unprivileged() {
    OUTPUT=$(bash "${ROOT}/tests/unprivileged-contract.sh" "${WORK}/fx" 2>&1)
    STATUS=$?
}
_fixture a 'FROM python:3.12-slim\nRUN true\n' Dockerfile
_unprivileged
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  dockerfile_a_Dockerfile_ends_with_a_non_root_user"* ]]; then _pass "dockerfile_without_user_fails"; else _fail "dockerfile_without_user_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_fixture a 'FROM python:3.12-slim\nUSER root\n' Dockerfile
_unprivileged
if [[ ${STATUS} -ne 0 ]]; then _pass "dockerfile_with_root_user_fails"; else _fail "dockerfile_with_root_user_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_fixture a 'FROM python:3.12-slim\nUSER app:app\n' Dockerfile
_unprivileged
if [[ ${STATUS} -eq 0 ]]; then _pass "dockerfile_with_non_root_user_passes"; else _fail "dockerfile_with_non_root_user_passes" "exit ${STATUS}: ${OUTPUT}"; fi
_fixture a 'ARG OPEN_WEBUI_IMAGE\nFROM ${OPEN_WEBUI_IMAGE}\nRUN true\n' Dockerfile
_unprivileged
if [[ ${STATUS} -eq 0 ]]; then _pass "dockerfile_on_the_product_without_user_passes"; else _fail "dockerfile_on_the_product_without_user_passes" "exit ${STATUS}: ${OUTPUT}"; fi
_fixture a 'services:\n  helper:\n    image: alpine\n' docker-compose.yml
_unprivileged
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  compose_a_docker-compose.yml_helper_sets_user"* ]]; then _pass "compose_foreign_image_without_user_fails"; else _fail "compose_foreign_image_without_user_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_fixture a 'services:\n  helper:\n    image: alpine\n    user: "10001:10001"\n' docker-compose.yml
_unprivileged
if [[ ${STATUS} -eq 0 ]]; then _pass "compose_foreign_image_with_user_passes"; else _fail "compose_foreign_image_with_user_passes" "exit ${STATUS}: ${OUTPUT}"; fi
_fixture a 'services:\n  helper:\n    image: alpine\n    user: "0:0"\n' docker-compose.yml
_unprivileged
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  compose_a_docker-compose.yml_helper_sets_user"* ]]; then _pass "foreign_image_with_user_0_0_fails"; else _fail "foreign_image_with_user_0_0_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_fixture a 'services:\n  helper:\n    image: ${E2E_IMAGE}\n    user: 0\n' docker-compose.yml
_unprivileged
if [[ ${STATUS} -ne 0 ]]; then _pass "product_image_with_user_0_fails"; else _fail "product_image_with_user_0_fails" "exit ${STATUS}: ${OUTPUT}"; fi

# the images of this checkout are found by reference first; an absent one is left alone,
# a listing or a removal that fails fails, and nothing is pruned
_image_rm() {
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(FAKE_IMAGE_LS="$1" FAKE_RM="$2" bash -c 'source "$1/tests/stack.sh"; stack_image_rm img:1' _ "${ROOT}" 2>&1)
    STATUS=$?
}
_image_rm present ok
if [[ ${STATUS} -eq 0 ]] && grep -q "^image ls --quiet --filter reference=img:1" "${FAKE_DOCKER_LOG}" && grep -q "^image rm img:1" "${FAKE_DOCKER_LOG}" && ! grep -q "prune" "${FAKE_DOCKER_LOG}"; then _pass "image_is_listed_by_reference_then_removed"; else _fail "image_is_listed_by_reference_then_removed" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"; fi
_image_rm absent ok
if [[ ${STATUS} -eq 0 ]] && ! grep -q "^image rm" "${FAKE_DOCKER_LOG}"; then _pass "absent_image_is_not_removed"; else _fail "absent_image_is_not_removed" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"; fi
_image_rm fail ok
if [[ ${STATUS} -ne 0 ]] && ! grep -q "^image rm" "${FAKE_DOCKER_LOG}"; then _pass "failed_image_listing_fails_and_removes_nothing"; else _fail "failed_image_listing_fails_and_removes_nothing" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"; fi
_image_rm present fail
if [[ ${STATUS} -ne 0 ]]; then _pass "failed_image_removal_fails"; else _fail "failed_image_removal_fails" "exit ${STATUS}: ${OUTPUT}"; fi

# a container of the runner that is started by name is removed only when it is
# listed with this checkout's owner label
_rm_container() {
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(FAKE_PS="$1" FAKE_CONTAINER_RM="$2" bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; stack_rm_container browser-1' _ "${ROOT}" "${STACK}" 2>&1)
    STATUS=$?
}
_rm_container own ok
if [[ ${STATUS} -eq 0 ]] && grep -q "^rm -f c1" "${FAKE_DOCKER_LOG}"; then _pass "own_container_is_removed_by_its_id"; else _fail "own_container_is_removed_by_its_id" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"; fi
_rm_container empty ok
if [[ ${STATUS} -eq 0 ]] && ! grep -q "^rm " "${FAKE_DOCKER_LOG}"; then _pass "absent_container_is_left_alone"; else _fail "absent_container_is_left_alone" "exit ${STATUS}: ${OUTPUT}"; fi
for listing in foreign unlabelled fail; do
    _rm_container "${listing}" ok
    if [[ ${STATUS} -ne 0 ]] && ! grep -q "^rm " "${FAKE_DOCKER_LOG}"; then _pass "container_on_a_${listing}_listing_stays"; else _fail "container_on_a_${listing}_listing_stays" "exit ${STATUS}: ${OUTPUT}"; fi
done
_rm_container own fail
if [[ ${STATUS} -ne 0 ]]; then _pass "failed_container_removal_fails"; else _fail "failed_container_removal_fails" "exit ${STATUS}: ${OUTPUT}"; fi

# the observations of the runner: one container with a valid id per service, a log that was read,
# and files that were written
_helper_call() {
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(bash -c 'source "$1/tests/e2e-helpers.sh"; COMPOSE=(docker compose -f x.yml); shift; "$@"' _ "${ROOT}" "$@" 2>&1)
    STATUS=$?
}
ONE=1111111111111111111111111111111111111111111111111111111111111111
FAKE_COMPOSE_IDS="${ONE}" _helper_call container open-webui
if [[ ${STATUS} -eq 0 && "${OUTPUT}" == "${ONE}" ]]; then _pass "container_prints_the_one_valid_id_of_a_service"; else _fail "container_prints_the_one_valid_id_of_a_service" "exit ${STATUS}: ${OUTPUT}"; fi
for ids in "" "${ONE} ${ONE}" "not-an-id" "${ONE}0"; do
    FAKE_COMPOSE_IDS="${ids}" _helper_call container open-webui
    if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"has no single container with a valid id"* ]]; then _pass "container_fails_on_the_ids_'${ids:0:12}'"; else _fail "container_fails_on_the_ids_'${ids:0:12}'" "exit ${STATUS}: ${OUTPUT}"; fi
done
FAKE_COMPOSE_PS=fail _helper_call container open-webui
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"could not be listed"* ]]; then _pass "container_fails_when_the_listing_fails"; else _fail "container_fails_when_the_listing_fails" "exit ${STATUS}: ${OUTPUT}"; fi
rm -f "${WORK}/log.txt"
_helper_call collect_log "${WORK}/log.txt" open-webui
if [[ ${STATUS} -eq 0 && -s "${WORK}/log.txt" ]]; then _pass "collect_log_appends_the_log"; else _fail "collect_log_appends_the_log" "exit ${STATUS}: ${OUTPUT}"; fi
FAKE_LOGS=fail _helper_call collect_log "${WORK}/log.txt" open-webui
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"log_read"* ]]; then _pass "collect_log_fails_when_the_log_cannot_be_read"; else _fail "collect_log_fails_when_the_log_cannot_be_read" "exit ${STATUS}: ${OUTPUT}"; fi
: > "${WORK}/empty.txt"
_helper_call require_artifact the_artifact "${WORK}/empty.txt"
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  the_artifact"* ]]; then _pass "empty_artifact_fails"; else _fail "empty_artifact_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_helper_call require_artifact the_artifact "${WORK}/absent.txt"
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  the_artifact"* ]]; then _pass "missing_artifact_fails"; else _fail "missing_artifact_fails" "exit ${STATUS}: ${OUTPUT}"; fi
_helper_call require_artifact the_artifact "${WORK}/log.txt"
if [[ ${STATUS} -eq 0 ]]; then _pass "written_artifact_passes"; else _fail "written_artifact_passes" "exit ${STATUS}: ${OUTPUT}"; fi
# pull_retrying of tests/stack.sh: a pull that a registry answers with a status 5xx runs
# again, up to the bound of attempts; every other failure ends at once with the status
# and the output of the command, and the temporary file of the output is gone. The
# stand-in for the pull answers with the next line of its answers, worded as Docker Hub
# and BuildKit word them, and fails with its own status 18
cat > "${WORK}/fake-pull" <<'EOF'
#!/usr/bin/env bash
echo "pull $*" >> "${FAKE_DOCKER_LOG}"
answer=$(head -n 1 "${FAKE_PULL_ANSWERS}")
sed -i 1d "${FAKE_PULL_ANSWERS}"
case "${answer}" in
    ok) echo "pulled $*"; exit 0 ;;
    build-*) echo "ERROR: failed to resolve source metadata for docker.io/library/python:3: unexpected status from HEAD request to https://registry-1.docker.io/v2/library/python/manifests/3: ${answer#build-}" >&2; exit 18 ;;
    5*) echo "Error response from daemon: Head \"https://registry-1.docker.io/v2/apache/tika/manifests/latest-full\": received unexpected HTTP status: ${answer}" >&2; exit 18 ;;
    ERROR*) echo "${answer}" >&2; exit 18 ;;
    *) echo "Error response from daemon: ${answer}" >&2; exit 18 ;;
esac
EOF
chmod +x "${WORK}/fake-pull"
_stack_call() {
    : > "${FAKE_DOCKER_LOG}"
    rm -rf "${WORK}/pulltmp"
    mkdir -p "${WORK}/pulltmp"
    OUTPUT=$(TMPDIR="${WORK}/pulltmp" bash -c 'source "$1/tests/stack.sh"; shift; "$@"' _ "${ROOT}" "$@" 2>&1)
    STATUS=$?
}
_pull() {
    local name="$1" expected_status="$2" expected_pulls="$3" expected_text="$4" pulls
    shift 4
    printf '%s\n' "$@" > "${WORK}/pull-answers"
    FAKE_PULL_ANSWERS="${WORK}/pull-answers" PULL_RETRY_DELAY=1 _stack_call pull_retrying "${WORK}/fake-pull" tika
    pulls=$(grep -c '^pull tika$' "${FAKE_DOCKER_LOG}")
    if [[ ${STATUS} -eq ${expected_status} && ${pulls} -eq ${expected_pulls} && "${OUTPUT}" == *"${expected_text}"* \
          && -z "$(ls -A "${WORK}/pulltmp")" ]]; then
        _pass "${name}"
    else
        _fail "${name}" "exit ${STATUS}, ${pulls} pulls, ${expected_pulls} expected, left $(ls -A "${WORK}/pulltmp"): ${OUTPUT}"
    fi
}
_pull a_pull_that_succeeds_runs_once 0 1 "pulled tika" ok
_pull a_pull_answered_with_502_and_503_runs_again_until_it_succeeds 0 3 "pulled tika" "502 Bad Gateway" "503 Service Unavailable" ok
_pull a_build_whose_base_image_is_answered_with_504_runs_again 0 2 "pulled tika" "build-504 Gateway Timeout" ok
_pull a_pull_answered_with_5xx_ends_after_four_attempts_with_its_status 18 4 "received unexpected HTTP status: 502 Bad Gateway" "502 Bad Gateway" "502 Bad Gateway" "502 Bad Gateway" "502 Bad Gateway" ok
_pull a_pull_of_an_unknown_image_ends_at_once_with_its_status 18 1 "manifest unknown" "manifest for apache/tika:latest-full not found: manifest unknown" ok
_pull a_pull_refused_by_the_rate_limit_ends_at_once_with_its_status 18 1 "429 Too Many Requests" "toomanyrequests: You have reached your pull rate limit. 429 Too Many Requests" ok
_pull a_build_that_fails_in_a_step_of_its_own_ends_at_once_with_its_status 18 1 'ERROR: process "/bin/sh -c pip install x" did not complete successfully: exit code: 1' 'ERROR: process "/bin/sh -c pip install x" did not complete successfully: exit code: 1' ok
# the bound and the delay are positive whole numbers; another value runs nothing and says so
for setting in PULL_ATTEMPTS=0 PULL_ATTEMPTS=x PULL_RETRY_DELAY=0 PULL_RETRY_DELAY=-1 PULL_RETRY_DELAY=1.5; do
    printf 'ok\n' > "${WORK}/pull-answers"
    OUTPUT=$(env "${setting}" FAKE_PULL_ANSWERS="${WORK}/pull-answers" TMPDIR="${WORK}/pulltmp" \
             bash -c 'source "$1/tests/stack.sh"; shift; "$@"' _ "${ROOT}" pull_retrying "${WORK}/fake-pull" tika 2>&1)
    STATUS=$?
    if [[ ${STATUS} -eq 2 && "${OUTPUT}" == *"${setting%%=*} is '${setting#*=}', which is no positive whole number"* ]] \
        && [[ "$(cat "${WORK}/pull-answers")" == ok ]]; then
        _pass "the_setting_${setting/=/_is_}_runs_no_pull_and_names_itself"
    else
        _fail "the_setting_${setting/=/_is_}_runs_no_pull_and_names_itself" "exit ${STATUS}: ${OUTPUT}"
    fi
done
# the runner checks what it observes: the removal of a phase container, the reads of the logs,
# the copy of the pictures and the record of the requests; none of them is silenced or ignored
UNCHECKED=$(grep -n -E '^"\$\{COMPOSE\[@\]\}" (rm|logs|stop)( |$)|docker cp .*2>&1|\$\(container [a-z-]+\)\)?"' "${ROOT}/tests/run-e2e.sh" | grep -v -E '\|\| exit 1|\|\| FAIL=1')
if [[ -z "${UNCHECKED}" ]] && grep -q -E '^\s+if ! docker cp ' "${ROOT}/tests/run-e2e.sh"; then _pass "runner_checks_every_removal_log_read_copy_and_container_lookup"; else _fail "runner_checks_every_removal_log_read_copy_and_container_lookup" "${UNCHECKED}"; fi

# tests/run-all.sh refuses a missing value of --from and --to before it shifts, with status 2 and
# the usage, within the time limit; the list and an unknown group keep their behaviour
for arguments in "--from" "--to" "--from docs --to" "--from --to docs" "--to --from"; do
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(timeout 20 bash "${ROOT}/tests/run-all.sh" ${arguments} 2>&1)
    STATUS=$?
    if [[ ${STATUS} -eq 2 && "${OUTPUT}" == *"needs a group"* ]]; then _pass "run_all_refuses_the_missing_value_of_${arguments// /_}"; else _fail "run_all_refuses_the_missing_value_of_${arguments// /_}" "exit ${STATUS} (124 is a loop): ${OUTPUT: -200}"; fi
done
OUTPUT=$(timeout 20 bash "${ROOT}/tests/run-all.sh" --list 2>&1)
STATUS=$?
if [[ ${STATUS} -eq 0 && "${OUTPUT}" == *"build"*"e2e"* ]]; then _pass "run_all_lists_its_groups"; else _fail "run_all_lists_its_groups" "exit ${STATUS}: ${OUTPUT}"; fi
OUTPUT=$(timeout 20 bash "${ROOT}/tests/run-all.sh" --from nothing 2>&1)
STATUS=$?
if [[ ${STATUS} -eq 2 && "${OUTPUT}" == *"unknown group"* ]]; then _pass "run_all_refuses_an_unknown_group"; else _fail "run_all_refuses_an_unknown_group" "exit ${STATUS}: ${OUTPUT}"; fi
OUTPUT=$(timeout 20 bash "${ROOT}/tests/run-all.sh" --from e2e --to docs 2>&1)
STATUS=$?
if [[ ${STATUS} -eq 2 && "${OUTPUT}" == *"comes after"* ]]; then _pass "run_all_refuses_a_range_that_runs_backwards"; else _fail "run_all_refuses_a_range_that_runs_backwards" "exit ${STATUS}: ${OUTPUT}"; fi

# the probe of a program shows its absence only with status 127
# the fake answers every probe as the real image does (FAKE_REAL), so the contract runs green with
# status 127 and the other statuses of the probes turn it red with its own exit status
FAKE_REAL=yes FAKE_RUN_D=ok _contract image-contract.sh img:1
if [[ ${STATUS} -eq 0 && "${OUTPUT}" == *"PASS  no_sh"* && "${OUTPUT}" == *"PASS  no_perl"* && "${OUTPUT}" == *"PASS  starts_and_answers_health"* && "${OUTPUT}" == *"0 failed"* ]]; then
    _pass "contract_runs_green_on_a_fake_that_answers_as_the_real_image"
else
    _fail "contract_runs_green_on_a_fake_that_answers_as_the_real_image" "exit ${STATUS}: ${OUTPUT: -600}"
fi
for status in 126 125 0; do
    FAKE_REAL=yes FAKE_RUN_D=ok FAKE_PROBE_STATUS="${status}" _contract image-contract.sh img:1
    if [[ ${STATUS} -ne 0 ]]; then
        if [[ "${status}" == 0 ]]; then
            if [[ "${OUTPUT}" == *"FAIL  no_sh: /bin/sh exists"* ]]; then _pass "probe_status_0_fails_as_not_headless"; else _fail "probe_status_0_fails_as_not_headless" "${OUTPUT: -300}"; fi
        elif [[ "${OUTPUT}" == *"FAIL  no_sh: docker run of /bin/sh ended with status ${status}"* && "${OUTPUT}" == *"FAIL  no_perl: docker run of /usr/bin/perl ended with status ${status}"* ]]; then
            _pass "probe_status_${status}_fails_naming_the_status"
        else
            _fail "probe_status_${status}_fails_naming_the_status" "${OUTPUT: -300}"
        fi
    else
        _fail "probe_status_${status}_turns_the_contract_red" "exit 0: ${OUTPUT: -300}"
    fi
done
# a producer that fails after it printed what the assertion expects turns that case red
FAKE_REAL=yes FAKE_RUN_D=ok FAKE_PYTHON_STATUS=1 _contract image-contract.sh img:1
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  runs_as_somebody_uid_100_gid_1000_with_shared_access"* && "${OUTPUT}" == *"FAIL  every_shared_library_loads"* ]]; then _pass "failed_python_producer_with_the_expected_output_is_red"; else _fail "failed_python_producer_with_the_expected_output_is_red" "exit ${STATUS}: ${OUTPUT: -500}"; fi
FAKE_REAL=yes FAKE_INSPECT=failwithoutput FAKE_RUN_D=ok _contract image-contract.sh img:1
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  state_in_the_volume_data_writable_for_somebody"* ]]; then _pass "failed_inspect_producer_with_the_expected_output_is_red"; else _fail "failed_inspect_producer_with_the_expected_output_is_red" "exit ${STATUS}: ${OUTPUT: -500}"; fi
# the id of a container printed by a failed start is no started container
FAKE_REAL=yes FAKE_RUN_D=idfail _contract image-contract.sh img:1
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  starts_and_answers_health: the container could not be started"* ]] && ! grep -q "^exec " "${FAKE_DOCKER_LOG}"; then _pass "id_printed_by_a_failed_start_is_red_and_not_used"; else _fail "id_printed_by_a_failed_start_is_red_and_not_used" "exit ${STATUS}: ${OUTPUT: -300}"; fi

# the volumes and networks of the project are owner-checked as the containers are: with no
# container listed, a missing, foreign or mixed owner or a failed listing keeps everything
for kind in volume network; do
    var=FAKE_VOLUMES
    [[ "${kind}" == network ]] && var=FAKE_NETWORKS
    for state in unlabelled foreign mixed fail; do
        : > "${FAKE_DOCKER_LOG}"
        OUTPUT=$(env FAKE_PS=empty "${var}=${state}" bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); stack_down' _ "${ROOT}" "${STACK}" 2>&1)
        STATUS=$?
        if [[ ${STATUS} -ne 0 ]] && ! grep -q -E '^compose .* down ' "${FAKE_DOCKER_LOG}" && [[ "${OUTPUT}" == *"another owner or without an owner label"* || "${OUTPUT}" == *"could not be listed"* ]]; then
            _pass "empty_containers_with_${state}_${kind}s_keep_the_stack"
        else
            _fail "empty_containers_with_${state}_${kind}s_keep_the_stack" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"
        fi
    done
done
# the same rows found by the project label alone or by the name prefix alone keep the stack too
for kind in volume network; do
    var=FAKE_VOLUMES
    [[ "${kind}" == network ]] && var=FAKE_NETWORKS
    for via in label name; do
        for state in unlabelled foreign mixed fail; do
            : > "${FAKE_DOCKER_LOG}"
            OUTPUT=$(env FAKE_PS=empty "${var}=${state}" FAKE_VIA="${via}" bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); stack_down' _ "${ROOT}" "${STACK}" 2>&1)
            STATUS=$?
            if [[ ${STATUS} -ne 0 ]] && ! grep -q -E '^compose .* down ' "${FAKE_DOCKER_LOG}" && [[ "${OUTPUT}" == *"another owner or without an owner label"* || "${OUTPUT}" == *"could not be listed"* ]]; then
                _pass "${state}_${kind}s_found_by_${via}_alone_keep_the_stack"
            else
                _fail "${state}_${kind}s_found_by_${via}_alone_keep_the_stack" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"
            fi
        done
    done
    # control: a name that only contains the project name (another project's volume or network) does not block
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(env FAKE_PS=empty "${var}=own" FAKE_SUBSTRING=yes bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); stack_down' _ "${ROOT}" "${STACK}" 2>&1)
    STATUS=$?
    if [[ ${STATUS} -eq 0 ]] && grep -q -E '^compose .* down ' "${FAKE_DOCKER_LOG}"; then
        _pass "unrelated_${kind}_name_containing_the_project_does_not_block"
    else
        _fail "unrelated_${kind}_name_containing_the_project_does_not_block" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"
    fi
done
# negative in a copy: counting every row of the name filter lets the unrelated name block
mkdir -p "${WORK}/sub/tests"
SUB=$(<"${ROOT}/tests/stack.sh")
GUARD='[[ "${filter}" == name=* && "${name}" != "${COMPOSE_PROJECT_NAME}_"* ]] && continue'
SUB="${SUB/"${GUARD}"/:}"
if [[ "${SUB}" != *"${GUARD}"* ]]; then
    printf '%s\n' "${SUB}" > "${WORK}/sub/tests/stack.sh"
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(env FAKE_PS=empty FAKE_VOLUMES=own FAKE_SUBSTRING=yes bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); stack_down' _ "${WORK}/sub" "${STACK}" 2>&1)
    STATUS=$?
    if [[ ${STATUS} -ne 0 ]] && ! grep -q -E '^compose .* down ' "${FAKE_DOCKER_LOG}"; then _pass "mutant_counting_every_name_row_is_blocked_by_the_unrelated_name"; else _fail "mutant_counting_every_name_row_is_blocked_by_the_unrelated_name" "exit ${STATUS}: ${OUTPUT}"; fi
else
    _fail "mutant_of_the_name_prefix_check_was_built" "the guard of stack_owned has another form"
fi
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(env FAKE_PS=empty FAKE_VOLUMES=own FAKE_NETWORKS=own bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); stack_down' _ "${ROOT}" "${STACK}" 2>&1)
STATUS=$?
if [[ ${STATUS} -eq 0 ]] && grep -q "^compose -f x.yml down --volumes --remove-orphans \[project=${STACK}-${OWNER}\]" "${FAKE_DOCKER_LOG}" && grep -q "^volume ls --filter name=${STACK}-${OWNER}_" "${FAKE_DOCKER_LOG}" && grep -q "^network ls --filter label=com.docker.compose.project=${STACK}-${OWNER}" "${FAKE_DOCKER_LOG}"; then _pass "owned_volumes_and_networks_are_removed_with_the_stack"; else _fail "owned_volumes_and_networks_are_removed_with_the_stack" "exit ${STATUS}: ${OUTPUT}; $(cat "${FAKE_DOCKER_LOG}")"; fi
for var in FAKE_VOLUMES FAKE_NETWORKS; do
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(env FAKE_PS=empty "${var}=foreign" bash "${ROOT}/tests/${RUNNER}" 2>&1)
    STATUS=$?
    if [[ ${STATUS} -ne 0 ]] && ! _changed && [[ "${OUTPUT}" == *"another owner or without an owner label"* ]]; then _pass "runner_keeps_a_stack_with_foreign_${var#FAKE_}"; else _fail "runner_keeps_a_stack_with_foreign_${var#FAKE_}" "exit ${STATUS}: ${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"; fi
done

# negative in a copy: without the volume and network check, the same foreign volume is removed with the stack
mkdir -p "${WORK}/idle/tests"
IDLE=$(<"${ROOT}/tests/stack.sh")
LOOP='for kind in volume network; do'
NOLOOP='for kind in; do'
IDLE="${IDLE/"${LOOP}"/"${NOLOOP}"}"
if [[ "${IDLE}" != *"${LOOP}"* ]]; then
    printf '%s\n' "${IDLE}" > "${WORK}/idle/tests/stack.sh"
    : > "${FAKE_DOCKER_LOG}"
    OUTPUT=$(env FAKE_PS=empty FAKE_VOLUMES=foreign bash -c 'source "$1/tests/stack.sh"; stack_use "$2"; COMPOSE=(docker compose -f x.yml); stack_down' _ "${WORK}/idle" "${STACK}" 2>&1)
    STATUS=$?
    if [[ ${STATUS} -eq 0 ]] && grep -q -E '^compose .* down ' "${FAKE_DOCKER_LOG}"; then _pass "mutant_without_the_volume_and_network_check_removes_the_foreign_volume"; else _fail "mutant_without_the_volume_and_network_check_removes_the_foreign_volume" "exit ${STATUS}: ${OUTPUT}"; fi
else
    _fail "mutant_of_the_volume_check_was_built" "the loop of stack_owned has another form"
fi

# the container of the image contract: started with labels, named by its id afterwards, removed by that id
ZEROS=0000000000000000000000000000000000000000000000000000000000000000
FAKE_RUN_D=fail _contract image-contract.sh img:1
if [[ "${OUTPUT}" == *"FAIL  starts_and_answers_health: the container could not be started"* ]] && ! grep -q -E '^(exec|logs|rm|stop) ' "${FAKE_DOCKER_LOG}"; then _pass "failed_start_fails_the_case_and_names_no_container"; else _fail "failed_start_fails_the_case_and_names_no_container" "${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"; fi
FAKE_RUN_D=none _contract image-contract.sh img:1
if [[ "${OUTPUT}" == *"FAIL  starts_and_answers_health: the container could not be started"* ]] && ! grep -q -E '^(exec|logs|rm|stop) ' "${FAKE_DOCKER_LOG}"; then _pass "output_without_an_id_fails_the_case_and_names_no_container"; else _fail "output_without_an_id_fails_the_case_and_names_no_container" "${OUTPUT: -300}; $(cat "${FAKE_DOCKER_LOG}")"; fi
FAKE_RUN_D=ok _contract image-contract.sh img:1
if grep -q -E "^run -d --label claude.machine-run=${PACTA_LOCK_HOLDER_MACHINE:-} --label open-webui.e2e-owner=${OWNER} --label open-webui.e2e-run=[^ ]+ --pull=never --network none img:1" "${FAKE_DOCKER_LOG}" && grep -q "^exec ${ZEROS} " "${FAKE_DOCKER_LOG}" && grep -q "^rm -fv ${ZEROS}" "${FAKE_DOCKER_LOG}" && ! grep -q -E '^run .*--name' "${FAKE_DOCKER_LOG}"; then _pass "started_container_carries_the_labels_and_is_named_and_removed_by_its_id_with_its_volume"; else _fail "started_container_carries_the_labels_and_is_named_and_removed_by_its_id_with_its_volume" "$(cat "${FAKE_DOCKER_LOG}")"; fi
if grep -E '^run ' "${FAKE_DOCKER_LOG}" | grep -q -v -E -- "--label open-webui.e2e-owner=${OWNER} --label open-webui.e2e-run=[^ ]+"; then _fail "every_container_of_the_contract_carries_the_owner_and_the_run_label" "$(grep -E '^run ' "${FAKE_DOCKER_LOG}" | grep -v -E -- "--label open-webui.e2e-run=")"; else _pass "every_container_of_the_contract_carries_the_owner_and_the_run_label"; fi
if grep -q -E '^rm -f ' "${FAKE_DOCKER_LOG}"; then _fail "containers_are_removed_with_their_anonymous_volumes" "$(grep -E '^rm -f ' "${FAKE_DOCKER_LOG}")"; else _pass "containers_are_removed_with_their_anonymous_volumes"; fi
FAKE_RUN_D=ok FAKE_CONTAINER_RM=fail _contract image-contract.sh img:1
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"FAIL  health_container_removed: container ${ZEROS} could not be removed"* ]]; then _pass "failed_container_removal_fails_the_contract"; else _fail "failed_container_removal_fails_the_contract" "exit ${STATUS}: ${OUTPUT: -300}"; fi
# an interrupt during the health start removes the container by its id and keeps the status of the interrupt
: > "${FAKE_DOCKER_LOG}"
FAKE_REAL=yes FAKE_RUN_D=ok FAKE_EXEC_SLEEP=5 FAKE_LABEL_IDS="${ZEROS}" timeout --preserve-status --signal=TERM 2 bash "${ROOT}/tests/image-contract.sh" img:1 > "${WORK}/interrupted.out" 2>&1
STATUS=$?
if [[ ${STATUS} -eq 143 ]] && grep -q "^rm -fv ${ZEROS}" "${FAKE_DOCKER_LOG}"; then _pass "interrupt_during_the_health_start_removes_the_container_by_its_id"; else _fail "interrupt_during_the_health_start_removes_the_container_by_its_id" "exit ${STATUS}: $(cat "${FAKE_DOCKER_LOG}")"; fi
# _second_terminate <contract>: a terminate during the health start and a second one while the
# cleanup lists the containers of the contract
_second_terminate() {
    : > "${FAKE_DOCKER_LOG}"
    FAKE_REAL=yes FAKE_RUN_D=ok FAKE_EXEC_SLEEP=2 FAKE_LABEL_IDS="${ZEROS}" FAKE_LABEL_SLEEP=2 bash "$1" img:1 > "${WORK}/interrupted.out" 2>&1 &
    local contract=$!
    for _ in $(seq 1 100); do grep -q "^exec ${ZEROS} " "${FAKE_DOCKER_LOG}" && break; sleep 0.1; done
    kill "${contract}"
    for _ in $(seq 1 100); do grep -q "^ps -a --quiet --no-trunc --filter label=open-webui.e2e-run=" "${FAKE_DOCKER_LOG}" && break; sleep 0.1; done
    kill "${contract}"
    wait "${contract}"
    STATUS=$?
}
_second_terminate "${ROOT}/tests/image-contract.sh"
if [[ ${STATUS} -eq 143 ]] && grep -q "^rm -fv ${ZEROS}" "${FAKE_DOCKER_LOG}"; then _pass "a_second_terminate_during_the_cleanup_of_the_contract_cannot_cut_it_short"; else _fail "a_second_terminate_during_the_cleanup_of_the_contract_cannot_cut_it_short" "exit ${STATUS}: $(cat "${FAKE_DOCKER_LOG}")"; fi
# an interrupt during a probe, before any id is known, removes what carries the label of the invocation
ONE=1111111111111111111111111111111111111111111111111111111111111111
: > "${FAKE_DOCKER_LOG}"
FAKE_REAL=yes FAKE_RUN_SLEEP=5 FAKE_LABEL_IDS="${ONE}" timeout --preserve-status --signal=TERM 2 bash "${ROOT}/tests/image-contract.sh" img:1 > "${WORK}/interrupted.out" 2>&1
STATUS=$?
if [[ ${STATUS} -eq 143 ]] && grep -q "^ps -a --quiet --no-trunc --filter label=open-webui.e2e-run=" "${FAKE_DOCKER_LOG}" && grep -q "^rm -fv ${ONE}" "${FAKE_DOCKER_LOG}"; then _pass "interrupt_during_a_probe_removes_what_carries_the_run_label"; else _fail "interrupt_during_a_probe_removes_what_carries_the_run_label" "exit ${STATUS}: $(cat "${FAKE_DOCKER_LOG}")"; fi
# a green run turns red when the cleanup finds a container it cannot remove or cannot list, and a
# listing with something that is no id fails it too; the status of a red run stays
FAKE_REAL=yes FAKE_RUN_D=ok FAKE_LABEL_IDS="${ONE}" FAKE_RM_FAIL_ID="${ONE}" _contract image-contract.sh img:1
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"0 failed"* && "${OUTPUT}" == *"the final cleanup failed"* ]]; then _pass "green_run_turns_red_when_the_cleanup_cannot_remove_a_container"; else _fail "green_run_turns_red_when_the_cleanup_cannot_remove_a_container" "exit ${STATUS}: ${OUTPUT: -300}"; fi
FAKE_REAL=yes FAKE_RUN_D=ok FAKE_LABEL_LIST=fail _contract image-contract.sh img:1
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"0 failed"* && "${OUTPUT}" == *"could not be listed"* ]]; then _pass "green_run_turns_red_when_the_cleanup_cannot_list_the_containers"; else _fail "green_run_turns_red_when_the_cleanup_cannot_list_the_containers" "exit ${STATUS}: ${OUTPUT: -300}"; fi
FAKE_REAL=yes FAKE_RUN_D=ok FAKE_LABEL_IDS="not-an-id" _contract image-contract.sh img:1
if [[ ${STATUS} -ne 0 && "${OUTPUT}" == *"which is no container id"* ]] && ! grep -q "^rm -fv not-an-id" "${FAKE_DOCKER_LOG}"; then _pass "listing_with_something_that_is_no_id_fails_the_cleanup_and_removes_nothing_by_it"; else _fail "listing_with_something_that_is_no_id_fails_the_cleanup_and_removes_nothing_by_it" "exit ${STATUS}: ${OUTPUT: -300}"; fi
# the interrupt of the image build ends the build before the script exits, keeps the status of the
# interrupt and leaves no image behind
: > "${FAKE_DOCKER_LOG}"
# and no temporary file and no tail of pull_retrying of tests/stack.sh stays behind
rm -rf "${WORK}/buildtmp"
mkdir -p "${WORK}/buildtmp"
FAKE_BUILD_SLEEP=5 TMPDIR="${WORK}/buildtmp" timeout --preserve-status --signal=TERM 2 bash "${ROOT}/tests/image-build.sh" > "${WORK}/interrupted.out" 2>&1
STATUS=$?
FOLLOWERS=""
for proc in /proc/[0-9]*; do
    tr '\0' ' ' < "${proc}/cmdline" 2> /dev/null | grep -q -E "^tail .*${WORK}/buildtmp/" && FOLLOWERS+=" ${proc#/proc/}"
done
if [[ ${STATUS} -eq 143 && -z "$(ls -A "${WORK}/buildtmp")" && -z "${FOLLOWERS}" ]] && grep -q "^build terminated" "${FAKE_DOCKER_LOG}"; then _pass "interrupt_during_the_build_ends_the_build_and_keeps_the_status"; else _fail "interrupt_during_the_build_ends_the_build_and_keeps_the_status" "exit ${STATUS}, left $(ls -A "${WORK}/buildtmp"), tail${FOLLOWERS}: $(cat "${FAKE_DOCKER_LOG}")"; fi
# green control: the same build without an interrupt
: > "${FAKE_DOCKER_LOG}"
OUTPUT=$(FAKE_BUILD_SLEEP=1 bash "${ROOT}/tests/image-build.sh" 2>&1)
STATUS=$?
if [[ ${STATUS} -eq 0 ]] && ! grep -q "^build terminated" "${FAKE_DOCKER_LOG}"; then _pass "build_without_an_interrupt_ends_green"; else _fail "build_without_an_interrupt_ends_green" "exit ${STATUS}: ${OUTPUT}"; fi
# the same interrupt on a copy without the exit cleanup leaves the container behind
mkdir -p "${WORK}/leaky/tests"
cp "${ROOT}/tests/stack.sh" "${WORK}/leaky/tests/stack.sh"
LEAKY=$(<"${ROOT}/tests/image-contract.sh")
TRAP='trap finish EXIT'
NOTRAP='trap : EXIT'
LEAKY="${LEAKY/"${TRAP}"/"${NOTRAP}"}"
if [[ "${LEAKY}" == *"${NOTRAP}"* ]]; then
    printf '%s\n' "${LEAKY}" > "${WORK}/leaky/tests/image-contract.sh"
    : > "${FAKE_DOCKER_LOG}"
    FAKE_REAL=yes FAKE_RUN_D=ok FAKE_EXEC_SLEEP=5 FAKE_LABEL_IDS="${ZEROS}" timeout --preserve-status --signal=TERM 2 bash "${WORK}/leaky/tests/image-contract.sh" img:1 > "${WORK}/leaky.out" 2>&1
    if ! grep -q "^rm -fv ${ZEROS}" "${FAKE_DOCKER_LOG}"; then _pass "mutant_without_the_exit_cleanup_leaves_the_container_behind"; else _fail "mutant_without_the_exit_cleanup_leaves_the_container_behind" "$(cat "${FAKE_DOCKER_LOG}")"; fi
else
    _fail "mutant_of_the_exit_cleanup_was_built" "the trap of tests/image-contract.sh has another form"
fi
# the second terminate on a copy that does not ignore signals during the cleanup leaves the container behind
mkdir -p "${WORK}/unguarded/tests"
cp "${ROOT}/tests/stack.sh" "${WORK}/unguarded/tests/stack.sh"
UNGUARDED=$(<"${ROOT}/tests/image-contract.sh")
IGNORE="    trap '' INT TERM"
UNGUARDED="${UNGUARDED/"${IGNORE}"/"    :"}"
if [[ "${UNGUARDED}" != *"${IGNORE}"* ]]; then
    printf '%s\n' "${UNGUARDED}" > "${WORK}/unguarded/tests/image-contract.sh"
    _second_terminate "${WORK}/unguarded/tests/image-contract.sh"
    if ! grep -q "^rm -fv ${ZEROS}" "${FAKE_DOCKER_LOG}"; then _pass "mutant_that_does_not_ignore_signals_during_the_contract_cleanup_leaves_the_container_behind"; else _fail "mutant_that_does_not_ignore_signals_during_the_contract_cleanup_leaves_the_container_behind" "$(cat "${FAKE_DOCKER_LOG}")"; fi
else
    _fail "mutant_of_the_ignored_signals_was_built" "the cleanup of tests/image-contract.sh has another form"
fi

echo ""
echo "==> Ownership contract results: ${PASS} passed, ${FAIL} failed"
if [[ ${FAIL} -gt 0 ]]; then
    echo "==> Failed contracts: ${FAILED_NAMES[*]}"
    exit 1
fi
