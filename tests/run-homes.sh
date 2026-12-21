#!/usr/bin/env bash
# End to end of the per-user homes: the built image in
# tests/e2e/docker-compose.homes.yml on an internal network. The homes are a
# volume with the layout of the test client image: alice, bob and erin owned by
# uid 1000 with group 500, carol a link to the home of alice, dave without a home.
# The start refuses homes that are not mounted, the settings that let every
# user search the vectors of others, the Python code and the runtimes of
# administrators without OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE, the settings that
# give administrators the content of others without
# OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS, the sign-in through SAML and the password
# sign-in. The image first runs with the
# trusted header on a data volume, where alice and frank upload files, and with
# the sign-in through OpenID Connect by the claim `sub`, where erin signs in, then on
# the same volume with OPEN_WEBUI_HOMES and the sign-in through OpenID Connect
# against Keycloak, the stand-in chat model and llama.cpp for the embeddings:
# tests/e2e/check_homes.py signs in through the redirects and the login form
# of Keycloak and checks where every file lands and who reaches it,
# `start.py --reindex` reaches the files of every user, the administrator
# reaches no file of another user on any route, and the routes that would
# delete the files, records or knowledge bases of all users are refused, so
# every owner still opens his files. Then the homes start again with
# BYPASS_MODEL_ACCESS_CONTROL=true and the administrator chats with a model
# of the connection that has no record. Last, the homes start again with
# OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true and the administrator adds a function,
# and with OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true and ENABLE_ADMIN_CHAT_ACCESS=true
# the administrator reads the chats of bob.
# The compose project, the images, the containers and the volumes belong to the
# checkout (tests/stack.sh).
#
# Usage: tests/run-homes.sh   (after `npm run test:build`)
# Writes the log of the Open WebUI containers to build/homes-open-webui.log.

set -uo pipefail
cd "$(dirname "$0")/.."

source tests/stack.sh
source tests/e2e-helpers.sh
stack_use open-webui-homes

export HOMES_IMAGE="${PRIVATE_IMAGE}"
export HOMES_CHECK_IMAGE="open-webui-homes-check:${E2E_OWNER}"
export HOMES_KEYCLOAK_IMAGE="open-webui-homes-keycloak:${E2E_OWNER}"
export HOMES_EMBEDDING_IMAGE="open-webui-homes-embedding:${E2E_OWNER}"
IMAGES=("${HOMES_CHECK_IMAGE}" "${HOMES_KEYCLOAK_IMAGE}" "${HOMES_EMBEDDING_IMAGE}")
export HOMES_PASSWORD="homes-e2e-password-of-the-test-stack"
export HOMES_OIDC_SECRET="homes-e2e-client-secret-of-the-test-stack"
export HOMES_KEYCLOAK_PASSWORD="homes-e2e-keycloak-admin-of-the-test-stack"
COMPOSE=(docker compose -f tests/e2e/docker-compose.homes.yml)
ARTIFACTS=build
LOG="${ARTIFACTS}/homes-open-webui.log"
REFUSED_START="${COMPOSE_PROJECT_NAME}-refused-start"
FAIL=0

cleanup() {
    local status=0
    stack_rm_container "${REFUSED_START}" || status=1
    stack_down || status=1
    stack_image_rm "${IMAGES[@]}" || status=1
    return "${status}"
}
stack_rm_container "${REFUSED_START}" || exit 1
stack_down || exit 1
STACK_CLEANUP=cleanup
trap stack_finish EXIT

stack_require_image "${HOMES_IMAGE}" || exit 1
mkdir -p "${ARTIFACTS}"
: > "${LOG}"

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

# a setting that stops the start before uvicorn, with the text that names what to set
refused_start() {
    local name="$1" expected="$2" setting="$3" refused status
    refused=$(timeout 120 "${COMPOSE[@]}" run --rm --no-deps --name "${REFUSED_START}" -e "${setting}" homes 2>&1)
    status=$?
    stack_rm_container "${REFUSED_START}" || FAIL=1
    if [[ ${status} -ne 0 && ${status} -ne 124 && "${refused}" == *"${expected}"* ]]; then
        echo "  PASS  ${name}"
    else
        echo "  FAIL  ${name}: exit ${status}: ${refused: -600}"
        FAIL=1
    fi
}

echo "==> Open WebUI per-user homes, compose project ${COMPOSE_PROJECT_NAME}"
# the builds pull their base images, again after an answer 5xx of the registry
pull_retrying "${COMPOSE[@]}" build check keycloak embedding || exit 1
# the first container on the volume of the homes fills it with the layout of the image
"${COMPOSE[@]}" run --rm --no-deps check layout || FAIL=1

refused_start start_refuses_homes_that_are_not_mounted \
    "OPEN_WEBUI_HOMES=/absent is no directory in the container" OPEN_WEBUI_HOMES=/absent
for setting in ENABLE_RETRIEVAL_UNSCOPED_COLLECTIONS BYPASS_RETRIEVAL_ACCESS_CONTROL; do
    refused_start "start_refuses_${setting,,}_with_the_homes" \
        "${setting}=true lets every user search the vectors of the files of other users" "${setting}=true"
done
for setting in ENABLE_FUNCTIONS ENABLE_TOOLS; do
    refused_start "start_refuses_${setting,,}_with_the_homes_without_the_code_of_administrators" \
        "${setting}=true runs Python code that administrators add" "${setting}=true"
done
refused_start start_refuses_enable_runtimes_with_the_homes_without_the_code_of_administrators \
    "ENABLE_RUNTIMES=true installs and runs programs that administrators choose on the host" ENABLE_RUNTIMES=true
refused_start start_refuses_the_sign_in_through_saml_with_the_homes \
    "adds a sign-in through SAML" SAML_IDP_METADATA_URL=http://keycloak:8080/realms/e2e/protocol/saml/descriptor
for setting in ENABLE_ADMIN_CHAT_ACCESS ENABLE_ADMIN_EXPORT BYPASS_ADMIN_ACCESS_CONTROL; do
    refused_start "start_refuses_${setting,,}_with_the_homes_without_the_access_of_administrators" \
        "${setting}=true gives administrators content of other users" "${setting}=true"
done
refused_start start_refuses_the_password_sign_in_with_the_homes \
    "ENABLE_PASSWORD_AUTH=true lets an administrator sign in as another user" ENABLE_PASSWORD_AUTH=true

"${COMPOSE[@]}" up -d stand-in embedding keycloak header || exit 1
wait_healthy header || exit 1
# erin signs in to the deployment before the homes through Keycloak
wait_healthy keycloak || exit 1
"${COMPOSE[@]}" run --rm --no-deps check legacy || FAIL=1
collect_log "${LOG}" header || FAIL=1
"${COMPOSE[@]}" rm -sf header > /dev/null || exit 1

wait_healthy embedding || exit 1
"${COMPOSE[@]}" up -d homes || exit 1
wait_healthy homes || exit 1
echo "  PASS  open-webui_with_the_homes_becomes_healthy_on_the_volume_of_the_trusted_header"
"${COMPOSE[@]}" run --rm --no-deps check homes || FAIL=1

# the reindex reads the files of every user with the token start.py signs;
# the uploads of the check were not extracted, so every file has no text
HOMES_CONTAINER=$(container homes) || exit 1
REINDEX=$(docker exec "${HOMES_CONTAINER}" /opt/open-webui/venv/bin/python /opt/open-webui/bin/start.py --reindex 2>&1)
STATUS=$?
echo "${REINDEX}" | sed 's/^/        /'
if [[ ${STATUS} -eq 0 && "${REINDEX}" == *"runs as the administrator alice@e2e.test"* \
      && "${REINDEX}" =~ "0 of "[0-9]+" files embedded again, "[1-9][0-9]*" without text, 0 failed" ]]; then
    echo "  PASS  reindex_reaches_the_files_of_every_user"
else
    echo "  FAIL  reindex_reaches_the_files_of_every_user: exit ${STATUS}"
    FAIL=1
fi

"${COMPOSE[@]}" run --rm --no-deps check end || FAIL=1
collect_log "${LOG}" homes || FAIL=1

# every model of the connections open to every user, as the deployment sets it
export HOMES_BYPASS_MODEL_ACCESS_CONTROL=true
"${COMPOSE[@]}" up -d homes || exit 1
wait_healthy homes || exit 1
"${COMPOSE[@]}" run --rm --no-deps check bypass || FAIL=1
collect_log "${LOG}" homes || FAIL=1
export HOMES_BYPASS_MODEL_ACCESS_CONTROL=false

# the operator accepts the Python code of administrators in the process of the
# homes, and the chats of all users for administrators
export HOMES_ALLOW_ADMIN_CODE=true HOMES_ALLOW_ADMIN_ACCESS=true ENABLE_ADMIN_CHAT_ACCESS=true
"${COMPOSE[@]}" up -d homes || exit 1
wait_healthy homes || exit 1
"${COMPOSE[@]}" run --rm --no-deps check code || FAIL=1
"${COMPOSE[@]}" run --rm --no-deps check access || FAIL=1
collect_log "${LOG}" homes || FAIL=1

if [[ ${FAIL} -ne 0 ]]; then
    "${COMPOSE[@]}" logs --tail 80 homes
    exit 1
fi
echo "==> Open WebUI per-user homes: green"
