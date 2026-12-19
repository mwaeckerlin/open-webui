#!/usr/bin/env bash
# End to end: starts the built image in tests/e2e/docker-compose.yml without
# internet access, behind LiteLLM with real model servers for embeddings and
# speech and the stand-in for the chat model. The start refuses the text in
# PDF images without Tika. The previous release builds a knowledge base and a
# chat file on a volume of its own; this release finds neither until
# `start.py --reindex` embeds them anew through LiteLLM, in a container with
# OpenID Connect alone and in one with the trusted header. Then the page, the sign-in through the trusted header, the closed
# sign-up, the chat, the documents and the speech with the key from the file
# secret and the data volume; a new container with another key, another
# address of LiteLLM and every model shown to every user; Chromium with chat,
# documents, speech and their errors; and Chromium again while LiteLLM is
# stopped. The compose project, the images, the containers, the volumes and
# the networks belong to the checkout (tests/stack.sh): its path gives the
# project name and the owner label, the image under test is the private image of
# the checkout that tests/image-build.sh built, and a stack that a listing does
# not show as this checkout's stays.
#
# Usage: tests/run-e2e.sh [--previous]   (after `npm run test:build`)
# Writes the log of open-webui to build/e2e-open-webui.log, the log while
# LiteLLM is stopped to build/e2e-open-webui-litellm-down.log, the calls LiteLLM
# recorded to build/e2e-litellm-requests.json and the pictures of Chromium to
# build/screenshots/.

set -uo pipefail
cd "$(dirname "$0")/.."

source tests/stack.sh
source tests/e2e-helpers.sh
stack_use open-webui-e2e

# the release before this one, the start of the upgrade check; with
# --previous the whole suite tests it in place of the image under test, as
# the reference a new image is compared with
export E2E_PREVIOUS_IMAGE="${E2E_PREVIOUS_IMAGE:-mwaeckerlin/open-webui:1.0.0-20261127}"

# the image under test is the one of this checkout, open-webui-test:<owner>, which
# tests/image-build.sh built; with --previous it is the released image itself. The
# helper images of this run carry the owner of the checkout in their tag
export E2E_IMAGE="${PRIVATE_IMAGE}"
[[ "${1:-}" == --previous ]] && E2E_IMAGE="${E2E_PREVIOUS_IMAGE}"
export E2E_CHECK_IMAGE="open-webui-e2e-check:${E2E_OWNER}"
export E2E_BROWSER_IMAGE="open-webui-e2e-browser:${E2E_OWNER}"
export E2E_PROXY_IMAGE="open-webui-e2e-litellm:${E2E_OWNER}"
export E2E_EMBEDDING_IMAGE="open-webui-e2e-embedding:${E2E_OWNER}"
export E2E_WHISPER_IMAGE="open-webui-e2e-whisper:${E2E_OWNER}"
IMAGES=("${E2E_CHECK_IMAGE}" "${E2E_BROWSER_IMAGE}" "${E2E_PROXY_IMAGE}" "${E2E_EMBEDDING_IMAGE}" "${E2E_WHISPER_IMAGE}")

export E2E_LITELLM_KEY_A="e2e-litellm-key-a-of-the-test-stack"
export E2E_LITELLM_KEY_B="e2e-litellm-key-b-of-the-test-stack"
export E2E_LITELLM_MASTER_KEY="${E2E_LITELLM_KEY_A}"
export E2E_LITELLM_HOST=litellm
COMPOSE=(docker compose -f tests/e2e/docker-compose.yml)
ARTIFACTS=build
LOG="${ARTIFACTS}/e2e-open-webui.log"
DOWN_LOG="${ARTIFACTS}/e2e-open-webui-litellm-down.log"
BROWSER="${COMPOSE_PROJECT_NAME}-browser"
REFUSED_START="${COMPOSE_PROJECT_NAME}-refused-start"
# what Python, aiohttp, httpx and requests log for a request that found no way out
OUTSIDE_FAILURE='Temporary failure in name resolution|Name or service not known|No address associated with hostname|Cannot connect to host|Failed to establish a new connection|Max retries exceeded|ConnectError|ClientConnectorError|Network is unreachable'
FAIL=0

# the containers started by name, the stack with its volumes and networks, and
# the images of this run; a resource of another owner stays and fails the cleanup
cleanup() {
    local status=0
    stack_rm_container "${BROWSER}" || status=1
    stack_rm_container "${REFUSED_START}" || status=1
    stack_down || status=1
    stack_image_rm "${IMAGES[@]}" || status=1
    return "${status}"
}
stack_rm_container "${BROWSER}" || exit 1
stack_rm_container "${REFUSED_START}" || exit 1
stack_down || exit 1
STACK_CLEANUP=cleanup
trap stack_finish EXIT

if [[ "${E2E_IMAGE}" == "${E2E_PREVIOUS_IMAGE}" ]]; then
    docker image inspect "${E2E_IMAGE}" > /dev/null 2>&1 || pull_retrying docker pull "${E2E_IMAGE}" || exit 1
fi
stack_require_image "${E2E_IMAGE}" || exit 1
mkdir -p "${ARTIFACTS}/screenshots"
: > "${LOG}"
: > "${DOWN_LOG}"

wait_healthy() {
    local service="$1" id
    id=$(container "${service}") || return 1
    for _ in $(seq 1 120); do
        case "$(docker inspect --format '{{.State.Health.Status}}' "${id}" 2>/dev/null)" in
            healthy) return 0 ;;
            unhealthy) break ;;
        esac
        sleep 5
    done
    echo "  FAIL  ${service}_becomes_healthy: $(docker inspect --format '{{.State.Health.Status}}' "${id}")"
    "${COMPOSE[@]}" logs --tail 80 "${service}"
    return 1
}

# Chromium, with the headers of the forwardAuth middleware, as a role user;
# the pictures of each run go to their own directory
browser() {
    local markers="$1" pictures="$2"
    stack_rm_container "${BROWSER}" || { FAIL=1; return; }
    # --no-deps: the browser joins the running open-webui, which keeps the
    # settings of its phase
    E2E_BROWSER_MARKERS="${markers}" "${COMPOSE[@]}" run --no-deps --name "${BROWSER}" browser || FAIL=1
    rm -rf "${ARTIFACTS}/screenshots/${pictures}"
    if ! docker cp "${BROWSER}:/tmp/screenshots" "${ARTIFACTS}/screenshots/${pictures}" > /dev/null; then
        echo "  FAIL  screenshots_of_${pictures}_copied: docker cp of the pictures of ${BROWSER} failed"
        FAIL=1
    fi
    stack_rm_container "${BROWSER}" || FAIL=1
}

echo "==> Open WebUI end to end, compose project ${COMPOSE_PROJECT_NAME}"
# the builds pull their base images, and `up` would pull Tika and the previous
# release once, without a second attempt on an answer 5xx of the registry
pull_retrying "${COMPOSE[@]}" build check || exit 1
pull_retrying "${COMPOSE[@]}" build browser proxy embedding whisper || exit 1
pull_retrying "${COMPOSE[@]}" pull --policy missing tika previous || exit 1
"${COMPOSE[@]}" up -d stand-in embedding whisper proxy tika || exit 1
for service in embedding whisper proxy tika; do
    wait_healthy "${service}" || exit 1
done
echo "  PASS  model_servers_litellm_and_tika_become_healthy"

# the text in the images of PDF documents needs Tika in this image: without it
# the start stops and names the variable and what to set
REFUSED=$(timeout 120 "${COMPOSE[@]}" run --rm --no-deps --name "${REFUSED_START}" -e PDF_EXTRACT_IMAGES=true open-webui 2>&1)
STATUS=$?
stack_rm_container "${REFUSED_START}" || FAIL=1
if [[ ${STATUS} -ne 0 && "${REFUSED}" == *"PDF_EXTRACT_IMAGES=true"*"CONTENT_EXTRACTION_ENGINE=tika"* ]]; then
    echo "  PASS  start_refuses_text_in_pdf_images_without_tika"
else
    echo "  FAIL  start_refuses_text_in_pdf_images_without_tika: exit ${STATUS}: ${REFUSED}"
    FAIL=1
fi

# the previous release with its local embedding model, then this release on
# its volume
"${COMPOSE[@]}" up -d previous || exit 1
wait_healthy previous || exit 1
E2E_CHECK_URL=http://previous:8080 "${COMPOSE[@]}" run --rm check upgrade-before || FAIL=1
"${COMPOSE[@]}" rm -sf previous > /dev/null || exit 1
"${COMPOSE[@]}" up -d upgraded || exit 1
wait_healthy upgraded || exit 1
echo "  PASS  this_release_becomes_healthy_on_the_volume_of_the_previous_one"
E2E_CHECK_URL=http://upgraded:8080 "${COMPOSE[@]}" run --rm check upgrade-after || FAIL=1
# the reindex of the upgrade in README.md, run in the container as an operator does
reindex() {
    local id
    id=$(container "${1:-upgraded}") || return 1
    docker exec "${id}" /opt/open-webui/venv/bin/python /opt/open-webui/bin/start.py --reindex "${@:2}" 2>&1
}
# an e-mail address after --reindex is refused before anything is read;
# upgrade-reindexed checks that no account was created
REINDEX=$(reindex upgraded unknown@e2e.test)
STATUS=$?
if [[ ${STATUS} -ne 0 && "${REINDEX}" == *"--reindex takes no argument any more"* ]]; then
    echo "  PASS  reindex_refuses_an_e_mail_address"
else
    echo "  FAIL  reindex_refuses_an_e_mail_address: exit ${STATUS}: ${REINDEX}"
    FAIL=1
fi
# the same volume in a container that signs in through OpenID Connect alone,
# with no trusted header, no password sign-in and no login form: the reindex
# runs there first, and the check on the header container afterwards finds
# the documents it embedded
collect_log "${LOG}" upgraded || FAIL=1
"${COMPOSE[@]}" rm -sf upgraded > /dev/null || exit 1
"${COMPOSE[@]}" up -d upgraded-oidc || exit 1
wait_healthy upgraded-oidc || exit 1
E2E_CHECK_URL=http://upgraded-oidc:8080 "${COMPOSE[@]}" run --rm check upgrade-oidc-only || FAIL=1
REINDEX=$(reindex upgraded-oidc)
STATUS=$?
echo "${REINDEX}" | sed 's/^/        /'
if [[ ${STATUS} -eq 0 && "${REINDEX}" == *"3 of 3 files embedded again, 0 without text, 0 failed"* \
      && "${REINDEX}" == *"runs as the administrator admin@e2e.test"* ]]; then
    echo "  PASS  reindex_without_trusted_header_and_sign_in_modes_embeds_every_file_again"
else
    echo "  FAIL  reindex_without_trusted_header_and_sign_in_modes_embeds_every_file_again: exit ${STATUS}"
    FAIL=1
fi
collect_log "${LOG}" upgraded-oidc || FAIL=1
"${COMPOSE[@]}" rm -sf upgraded-oidc > /dev/null || exit 1
"${COMPOSE[@]}" up -d upgraded || exit 1
wait_healthy upgraded || exit 1
E2E_CHECK_URL=http://upgraded:8080 "${COMPOSE[@]}" run --rm check upgrade-reindexed || FAIL=1
REINDEX=$(reindex)
STATUS=$?
echo "${REINDEX}" | sed 's/^/        /'
if [[ ${STATUS} -eq 0 && "${REINDEX}" == *"3 of 3 files embedded again, 0 without text, 0 failed"* ]]; then
    echo "  PASS  reindex_command_embeds_knowledge_memories_and_every_file_again"
else
    echo "  FAIL  reindex_command_embeds_knowledge_memories_and_every_file_again: exit ${STATUS}"
    FAIL=1
fi
E2E_CHECK_URL=http://upgraded:8080 "${COMPOSE[@]}" run --rm check upgrade-reindexed || FAIL=1
# a knowledge base whose name LiteLLM refuses to embed: «Reindex» of Open WebUI
# answers true and leaves it out of the knowledge search, while every file
# embeds, so the command has to fail, and without the refusal it exits 0
E2E_CHECK_URL=http://upgraded:8080 "${COMPOSE[@]}" run --rm check refused-arm || FAIL=1
REINDEX=$(reindex)
STATUS=$?
echo "${REINDEX}" | sed 's/^/        /'
if [[ ${STATUS} -ne 0 && "${REINDEX}" == *"3 of 3 files embedded again, 0 without text, 0 failed"* \
      && "${REINDEX}" == *"the knowledge search holds 1 of 2 knowledge bases"* ]]; then
    echo "  PASS  reindex_fails_when_the_knowledge_search_lacks_a_knowledge_base"
else
    echo "  FAIL  reindex_fails_when_the_knowledge_search_lacks_a_knowledge_base: exit ${STATUS}"
    FAIL=1
fi
E2E_CHECK_URL=http://upgraded:8080 "${COMPOSE[@]}" run --rm check refused-after-a-failed-reindex || FAIL=1
REINDEX=$(reindex)
STATUS=$?
echo "${REINDEX}" | sed 's/^/        /'
if [[ ${STATUS} -eq 0 && "${REINDEX}" == *"3 of 3 files embedded again, 0 without text, 0 failed"* ]]; then
    echo "  PASS  reindex_without_the_refusal_embeds_every_knowledge_base_and_exits_0"
else
    echo "  FAIL  reindex_without_the_refusal_embeds_every_knowledge_base_and_exits_0: exit ${STATUS}"
    FAIL=1
fi
collect_log "${LOG}" upgraded || FAIL=1
"${COMPOSE[@]}" rm -sf upgraded > /dev/null || exit 1

# E2E_UPGRADE_ONLY=true ends the run after the upgrade path, for a change that
# touches only `start.py --reindex`
if [[ "${E2E_UPGRADE_ONLY:-}" == true ]]; then
    [[ ${FAIL} -eq 0 ]] && echo "==> Open WebUI end to end, upgrade path: green" && exit 0
    exit 1
fi

"${COMPOSE[@]}" up -d open-webui || exit 1
wait_healthy open-webui || exit 1
echo "  PASS  open-webui_becomes_healthy_without_internet"

OUTPUT=$("${COMPOSE[@]}" run --rm check first)
STATUS=$?
grep -v '^TOKEN ' <<< "${OUTPUT}"
TOKEN=$(sed -n 's/^TOKEN //p' <<< "${OUTPUT}")
[[ ${STATUS} -eq 0 && -n "${TOKEN}" ]] || FAIL=1

# docker inspect shows the path of the key, never the key
OPEN_WEBUI=$(container open-webui) || exit 1
CONFIGURATION=$(docker inspect --format '{{join .Config.Env "\n"}}' "${OPEN_WEBUI}") || CONFIGURATION=""
if grep -q -e "${E2E_LITELLM_KEY_A}" -e "${E2E_LITELLM_KEY_B}" <<< "${CONFIGURATION}" \
    || ! grep -qx 'OPENAI_API_KEY_FILE=/run/secrets/litellm_key_a' <<< "${CONFIGURATION}"; then
    echo "  FAIL  litellm_key_only_as_path_in_the_container_configuration"
    FAIL=1
else
    echo "  PASS  litellm_key_only_as_path_in_the_container_configuration"
fi

# the hardening of the compose file: user 100, group shared-access, no
# capability, no new privileges
PROCESS=$(docker exec "${OPEN_WEBUI}" /opt/open-webui/venv/bin/python -c '
import os
status = open("/proc/self/status").read().splitlines()
fields = dict(line.split(":\t", 1) for line in status if ":\t" in line)
print(os.getuid(), os.getgid(), 500 in os.getgroups(), fields["CapEff"].strip(), fields["NoNewPrivs"].strip())') \
    || PROCESS="docker exec failed: ${PROCESS}"
if [[ "${PROCESS}" == "100 1000 True 0000000000000000 1" ]]; then
    echo "  PASS  runs_as_uid_100_gid_1000_group_500_without_capabilities"
else
    echo "  FAIL  runs_as_uid_100_gid_1000_group_500_without_capabilities: uid gid group-500 CapEff NoNewPrivs ${PROCESS}"
    FAIL=1
fi
if docker exec "${OPEN_WEBUI}" /usr/bin/ffmpeg -hide_banner -f lavfi -i anullsrc -t 0.1 -f mp3 -y /tmp/e2e.mp3 > /dev/null 2>&1; then
    echo "  PASS  ffmpeg_converts_in_the_hardened_container"
else
    echo "  FAIL  ffmpeg_converts_in_the_hardened_container"
    FAIL=1
fi

"${COMPOSE[@]}" run --rm check database || FAIL=1

# a new container on the same volume, with the second key, the second address
# of LiteLLM and every model shown to every user; LiteLLM now answers only
# under the second address and only to the second key
collect_log "${LOG}" open-webui || FAIL=1
export E2E_LITELLM_MASTER_KEY="${E2E_LITELLM_KEY_B}"
export E2E_LITELLM_HOST=litellm-b
"${COMPOSE[@]}" up -d proxy || exit 1
wait_healthy proxy || exit 1
E2E_KEY_SECRET=litellm_key_b E2E_OPENAI_URL=http://litellm-b:4000/v1 E2E_BYPASS_MODEL_ACCESS_CONTROL=true \
    "${COMPOSE[@]}" up -d open-webui || exit 1
wait_healthy open-webui || exit 1
echo "  PASS  open-webui_becomes_healthy_again_on_the_same_volume"
E2E_TOKEN="${TOKEN}" "${COMPOSE[@]}" run --rm check restarted || FAIL=1

browser "not litellm_down" litellm
collect_log "${LOG}" open-webui || FAIL=1

FAILURES=$(grep -E -c "${OUTSIDE_FAILURE}" "${LOG}")
if [[ ! -s "${LOG}" || "${FAILURES}" -ne 0 ]]; then
    echo "  FAIL  log_names_no_failed_request_to_the_outside: ${FAILURES} lines in ${LOG}"
    grep -E -m 10 "${OUTSIDE_FAILURE}" "${LOG}"
    FAIL=1
else
    echo "  PASS  log_names_no_failed_request_to_the_outside"
fi
# the page names only the status of the failed embedding; the log names the
# address that answered it
NAMED=$(grep -c "url='http://${E2E_LITELLM_HOST}:4000/v1/embeddings'" "${LOG}")
if [[ "${NAMED}" -gt 0 ]]; then
    echo "  PASS  log_names_the_address_of_the_failed_embedding"
else
    echo "  FAIL  log_names_the_address_of_the_failed_embedding: no line names ${E2E_LITELLM_HOST}:4000/v1/embeddings in ${LOG}"
    FAIL=1
fi

# the calls LiteLLM recorded, as Open WebUI sent them, for the operator of LiteLLM
"${COMPOSE[@]}" run --rm --entrypoint /opt/open-webui/venv/bin/python check -c \
    'import urllib.request; print(urllib.request.urlopen("http://stand-in:8000/e2e/requests").read().decode())' \
    > "${ARTIFACTS}/e2e-litellm-requests.json" || FAIL=1
if require_artifact litellm_requests_recorded "${ARTIFACTS}/e2e-litellm-requests.json"; then
    echo "  PASS  litellm_requests_recorded"
else
    FAIL=1
fi

# LiteLLM stopped: the page names the failure and keeps working
SINCE=$(date -u +%Y-%m-%dT%H:%M:%SZ)
"${COMPOSE[@]}" stop proxy > /dev/null || exit 1
browser "litellm_down" litellm-down
collect_log "${DOWN_LOG}" --since "${SINCE}" open-webui || FAIL=1
# the page of speech to text shows the fixed text of Open WebUI for a failed
# connection; the log names the address that did not answer
NAMED=$(grep -c "Cannot connect to host ${E2E_LITELLM_HOST}:4000" "${DOWN_LOG}")
if [[ "${NAMED}" -gt 0 ]]; then
    echo "  PASS  log_names_litellm_while_it_is_down"
else
    echo "  FAIL  log_names_litellm_while_it_is_down: no line names ${E2E_LITELLM_HOST}:4000 in ${DOWN_LOG}"
    FAIL=1
fi
OPEN_WEBUI=$(container open-webui) || exit 1
if docker exec "${OPEN_WEBUI}" /opt/open-webui/venv/bin/python /opt/open-webui/bin/start.py --health; then
    echo "  PASS  open-webui_stays_healthy_while_litellm_is_down"
else
    echo "  FAIL  open-webui_stays_healthy_while_litellm_is_down"
    FAIL=1
fi

if [[ ${FAIL} -ne 0 ]]; then
    "${COMPOSE[@]}" logs --tail 80 open-webui
    exit 1
fi
echo "==> Open WebUI end to end: green"
