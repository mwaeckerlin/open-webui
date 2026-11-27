#!/usr/bin/env bash
# End to end: starts the built image in tests/e2e/docker-compose.yml without
# internet access, in front of the stand-in for LiteLLM, and checks the page,
# the sign-in through the trusted header, the closed sign-up, the chat with the
# key from the file secret and the data volume; then a new container with
# another key, another address of the backend and every model shown to every
# user, and the chat in Chromium. The compose project and the container names
# derive from the path of the checkout, so two checkouts never share a stack.
#
# Usage: tests/run-e2e.sh   (after `npm run build`)
# Writes the log of open-webui to build/e2e-open-webui.log and the pictures
# of Chromium to build/screenshots/.

set -uo pipefail
cd "$(dirname "$0")/e2e"

export E2E_LITELLM_KEY_A="e2e-litellm-key-a-of-the-test-stack"
export E2E_LITELLM_KEY_B="e2e-litellm-key-b-of-the-test-stack"
CHECKOUT=$(cd ../.. && pwd)
PROJECT="open-webui-e2e-$(printf '%s' "${CHECKOUT}" | sha256sum | cut -c1-8)"
COMPOSE=(docker compose -p "${PROJECT}" -f docker-compose.yml)
ARTIFACTS=../../build
LOG="${ARTIFACTS}/e2e-open-webui.log"
BROWSER="${PROJECT}-browser"
# what Python, aiohttp, httpx and requests log for a request that found no way out
OUTSIDE_FAILURE='Temporary failure in name resolution|Name or service not known|No address associated with hostname|Cannot connect to host|Failed to establish a new connection|Max retries exceeded|ConnectError|ClientConnectorError|Network is unreachable'
FAIL=0

cleanup() {
    docker rm -f "${BROWSER}" > /dev/null 2>&1
    "${COMPOSE[@]}" down -v --remove-orphans > /dev/null 2>&1
}
trap cleanup EXIT
cleanup
mkdir -p "${ARTIFACTS}"
: > "${LOG}"

container() { "${COMPOSE[@]}" ps -q open-webui; }

wait_healthy() {
    local id
    id=$(container)
    for _ in $(seq 1 120); do
        case "$(docker inspect --format '{{.State.Health.Status}}' "${id}" 2>/dev/null)" in
            healthy) return 0 ;;
            unhealthy) break ;;
        esac
        sleep 5
    done
    echo "  FAIL  open-webui_becomes_healthy: $(docker inspect --format '{{.State.Health.Status}}' "${id}")"
    "${COMPOSE[@]}" logs --tail 80 open-webui
    return 1
}

echo "==> Open WebUI end to end, compose project ${PROJECT}"
"${COMPOSE[@]}" build check browser || exit 1
"${COMPOSE[@]}" up -d stand-in open-webui || exit 1
wait_healthy || exit 1
echo "  PASS  open-webui_becomes_healthy_without_internet"

OUTPUT=$("${COMPOSE[@]}" run --rm check first)
STATUS=$?
grep -v '^TOKEN ' <<< "${OUTPUT}"
TOKEN=$(sed -n 's/^TOKEN //p' <<< "${OUTPUT}")
[[ ${STATUS} -eq 0 && -n "${TOKEN}" ]] || FAIL=1

# docker inspect shows the path of the key, never the key
CONFIGURATION=$(docker inspect --format '{{join .Config.Env "\n"}}' "$(container)")
if grep -q -e "${E2E_LITELLM_KEY_A}" -e "${E2E_LITELLM_KEY_B}" <<< "${CONFIGURATION}" \
    || ! grep -qx 'OPENAI_API_KEY_FILE=/run/secrets/litellm_key_a' <<< "${CONFIGURATION}"; then
    echo "  FAIL  litellm_key_only_as_path_in_the_container_configuration"
    FAIL=1
else
    echo "  PASS  litellm_key_only_as_path_in_the_container_configuration"
fi

# the hardening of the compose file: user 100, group shared-access, no
# capability, no new privileges
PROCESS=$(docker exec "$(container)" /opt/open-webui/venv/bin/python -c '
import os
status = open("/proc/self/status").read().splitlines()
fields = dict(line.split(":\t", 1) for line in status if ":\t" in line)
print(os.getuid(), os.getgid(), 500 in os.getgroups(), fields["CapEff"].strip(), fields["NoNewPrivs"].strip())')
if [[ "${PROCESS}" == "100 1000 True 0000000000000000 1" ]]; then
    echo "  PASS  runs_as_uid_100_gid_1000_group_500_without_capabilities"
else
    echo "  FAIL  runs_as_uid_100_gid_1000_group_500_without_capabilities: uid gid group-500 CapEff NoNewPrivs ${PROCESS}"
    FAIL=1
fi
if docker exec "$(container)" /usr/bin/ffmpeg -hide_banner -f lavfi -i anullsrc -t 0.1 -f mp3 -y /tmp/e2e.mp3 > /dev/null 2>&1; then
    echo "  PASS  ffmpeg_converts_in_the_hardened_container"
else
    echo "  FAIL  ffmpeg_converts_in_the_hardened_container"
    FAIL=1
fi

"${COMPOSE[@]}" run --rm check database || FAIL=1

# a new container on the same volume, with the second key, the second address
# of the backend and every model shown to every user
"${COMPOSE[@]}" logs --no-color open-webui >> "${LOG}" 2>&1
E2E_KEY_SECRET=litellm_key_b E2E_OPENAI_URL=http://stand-in-b:8000/v1 E2E_BYPASS_MODEL_ACCESS_CONTROL=true \
    "${COMPOSE[@]}" up -d open-webui || exit 1
wait_healthy || exit 1
echo "  PASS  open-webui_becomes_healthy_again_on_the_same_volume"
E2E_TOKEN="${TOKEN}" "${COMPOSE[@]}" run --rm check restarted || FAIL=1

# Chromium, with the headers of the forwardAuth middleware, as a role user
docker rm -f "${BROWSER}" > /dev/null 2>&1
"${COMPOSE[@]}" run --name "${BROWSER}" browser || FAIL=1
rm -rf "${ARTIFACTS}/screenshots"
docker cp "${BROWSER}:/tmp/screenshots" "${ARTIFACTS}/screenshots" > /dev/null 2>&1
docker rm -f "${BROWSER}" > /dev/null 2>&1
"${COMPOSE[@]}" logs --no-color open-webui >> "${LOG}" 2>&1

FAILURES=$(grep -E -c "${OUTSIDE_FAILURE}" "${LOG}")
if [[ ! -s "${LOG}" || "${FAILURES}" -ne 0 ]]; then
    echo "  FAIL  log_names_no_failed_request_to_the_outside: ${FAILURES} lines in ${LOG}"
    grep -E -m 10 "${OUTSIDE_FAILURE}" "${LOG}"
    FAIL=1
else
    echo "  PASS  log_names_no_failed_request_to_the_outside"
fi

if [[ ${FAIL} -ne 0 ]]; then
    "${COMPOSE[@]}" logs --tail 80 open-webui
    exit 1
fi
echo "==> Open WebUI end to end: green"
