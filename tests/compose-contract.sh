#!/usr/bin/env bash
# Compose contract: the deployment wiring the stack promises.
#
#   - the compose file renders, without a warning, and builds exactly the
#     image mwaeckerlin/open-webui
#   - the volume sits on /data, the DATA_DIR and the VOLUME of the Dockerfile
#   - the key of LiteLLM comes as a Docker secret file, never as a value
#   - the service runs as 100:1000 in the group 500 without capabilities, without new
#     privileges and with an init process, and takes the sign-in from the
#     headers X-authentik-email and X-authentik-name
#   - the published port is 8092 on the container port 8080 and takes its
#     host address from BIND_ADDRESS: unset or empty publishes it on every
#     address of the host, IPv4 and IPv6, a set BIND_ADDRESS on that one
#   - `npm run deploy` pushes every image the compose file builds, and the
#     workflow calls the shared build from the branch master
#
# Usage: tests/compose-contract.sh

set -uo pipefail
cd "$(dirname "$0")/.."

PASS=0
FAIL=0
declare -a FAILED_NAMES

_pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
_fail() { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); echo "  FAIL  $1: $2"; }

FORM='${BIND_ADDRESS:+${BIND_ADDRESS:-}:}'
COMPOSE=docker-compose.yml
DATA_PATH=/data

# the empty env file keeps a .env of the repository out of the rendering
EMPTY_ENV=$(mktemp)
trap 'rm -f "${EMPTY_ENV}"' EXIT
_config() { "$@" docker compose --env-file "${EMPTY_ENV}" -f "${COMPOSE}" config --format json 2> /dev/null; }

echo "==> Compose contract: open-webui stack wiring"

if ! CONFIG=$(_config env -u BIND_ADDRESS -u OPEN_WEBUI_TAG); then
    _fail "compose_renders" "docker compose config failed"
    CONFIG='{"services": {}}'
else
    _pass "compose_renders"
fi

# compose warns about every variable it substitutes without a value, and a
# warning is a failure
WARNINGS=$(env -u BIND_ADDRESS -u OPEN_WEBUI_TAG docker compose --env-file "${EMPTY_ENV}" -f "${COMPOSE}" config --format json 2>&1 > /dev/null)
if [[ -z "${WARNINGS}" ]]; then
    _pass "compose_renders_without_warning"
else
    _fail "compose_renders_without_warning" "${WARNINGS}"
fi

BUILT=$(python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
print(" ".join(sorted("{}={}".format(n, s.get("image")) for n, s in services.items() if "build" in s)))' <<< "${CONFIG}")
BUILT_TEST=$(_config env -u BIND_ADDRESS OPEN_WEBUI_TAG=test | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
print(" ".join(sorted("{}={}".format(n, s.get("image")) for n, s in services.items() if "build" in s)))')
if [[ "${BUILT}" == "open-webui=mwaeckerlin/open-webui:latest" && "${BUILT_TEST}" == "open-webui=mwaeckerlin/open-webui:test" ]]; then
    _pass "builds_mwaeckerlin_open_webui"
else
    _fail "builds_mwaeckerlin_open_webui" "built services: ${BUILT}; with OPEN_WEBUI_TAG=test: ${BUILT_TEST}"
fi

TARGETS=$(python3 -c '
import json, sys
service = json.load(sys.stdin)["services"].get("open-webui", {})
print(" ".join("{}:{}:{}".format(v.get("type"), v.get("source"), v.get("target")) for v in service.get("volumes", [])))' <<< "${CONFIG}")
if [[ "${TARGETS}" == "volume:data:${DATA_PATH}" ]] \
    && grep -qx "VOLUME \[\"${DATA_PATH}\"\]" Dockerfile \
    && grep -qE "^\s+DATA_DIR=\"${DATA_PATH}\"" Dockerfile; then
    _pass "data_volume_on_data_dir"
else
    _fail "data_volume_on_data_dir" "volumes: '${TARGETS}'; the Dockerfile must declare VOLUME and DATA_DIR ${DATA_PATH}"
fi

KEY=$(python3 -c '
import json, sys
service = json.load(sys.stdin)["services"].get("open-webui", {})
environment = service.get("environment", {})
secrets = [s.get("source") for s in service.get("secrets", [])]
path = environment.get("OPENAI_API_KEY_FILE", "")
print("ok" if "OPENAI_API_KEY" not in environment and path.startswith("/run/secrets/")
      and path.rsplit("/", 1)[1] in secrets else f"OPENAI_API_KEY_FILE={path!r}, secrets {secrets}")' <<< "${CONFIG}")
if [[ "${KEY}" == ok ]]; then
    _pass "litellm_key_from_secret_file"
else
    _fail "litellm_key_from_secret_file" "${KEY}"
fi

HARDENING=$(python3 -c '
import json, sys
service = json.load(sys.stdin)["services"].get("open-webui", {})
print(service.get("user"), service.get("group_add"), service.get("cap_drop"), service.get("security_opt"), service.get("init"))' <<< "${CONFIG}")
if [[ "${HARDENING}" == "100:1000 ['500'] ['ALL'] ['no-new-privileges:true'] True" ]]; then
    _pass "hardened_user_group_capabilities_privileges_init"
else
    _fail "hardened_user_group_capabilities_privileges_init" "user group_add cap_drop security_opt init: ${HARDENING}"
fi

HEADERS=$(python3 -c '
import json, sys
environment = json.load(sys.stdin)["services"].get("open-webui", {}).get("environment", {})
print(environment.get("WEBUI_AUTH_TRUSTED_EMAIL_HEADER"), environment.get("WEBUI_AUTH_TRUSTED_NAME_HEADER"))' <<< "${CONFIG}")
if [[ "${HEADERS}" == "X-authentik-email X-authentik-name" ]]; then
    _pass "trusted_headers_of_authentik"
else
    _fail "trusted_headers_of_authentik" "email and name header: ${HEADERS}"
fi

# Tika for the text in the images of PDF documents: off unless the profile
# tika is active, and then hardened and wired to open-webui
TIKA_OFF=$(python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
environment = services.get("open-webui", {}).get("environment", {})
print("tika" in services, repr(environment.get("CONTENT_EXTRACTION_ENGINE")), environment.get("PDF_EXTRACT_IMAGES"))' <<< "${CONFIG}")
TIKA_ON=$(_config env -u BIND_ADDRESS COMPOSE_PROFILES=tika CONTENT_EXTRACTION_ENGINE=tika PDF_EXTRACT_IMAGES=true | python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
tika = services.get("tika", {})
environment = services.get("open-webui", {}).get("environment", {})
print(tika.get("image"), tika.get("user"), tika.get("cap_drop"), tika.get("security_opt"), tika.get("ports"),
      environment.get("CONTENT_EXTRACTION_ENGINE"), environment.get("PDF_EXTRACT_IMAGES"),
      environment.get("TIKA_SERVER_URL"), environment.get("TIKA_SERVER_VERSION"))')
if [[ "${TIKA_OFF}" == "False '' false" \
    && "${TIKA_ON}" == "apache/tika:latest-full 35002:35002 ['ALL'] ['no-new-privileges:true'] None tika true http://tika:9998 4" ]]; then
    _pass "tika_optional_for_pdf_images"
else
    _fail "tika_optional_for_pdf_images" "off: ${TIKA_OFF}; on: ${TIKA_ON}"
fi

PUBLISHED=$(python3 -c '
import json, sys
service = json.load(sys.stdin)["services"].get("open-webui", {})
print(" ".join("{}:{}:{}".format(p.get("host_ip", ""), p.get("published"), p.get("target")) for p in service.get("ports", [])))' <<< "${CONFIG}")
if [[ "${PUBLISHED}" == ":8092:8080" ]]; then
    _pass "port_8092_on_every_address_by_default"
else
    _fail "port_8092_on_every_address_by_default" "ports: '${PUBLISHED}'"
fi

PUBLISHED_SET=$(_config env BIND_ADDRESS=192.0.2.10 | python3 -c '
import json, sys
service = json.load(sys.stdin)["services"].get("open-webui", {})
print(" ".join("{}:{}:{}".format(p.get("host_ip", ""), p.get("published"), p.get("target")) for p in service.get("ports", [])))')
if [[ "${PUBLISHED_SET}" == "192.0.2.10:8092:8080" ]]; then
    _pass "port_on_bind_address"
else
    _fail "port_on_bind_address" "ports with BIND_ADDRESS=192.0.2.10: '${PUBLISHED_SET}'"
fi

# prints the entries of every `ports:` list of the YAML text on stdin
_ports() {
    awk '
        /^[[:space:]]*ports:[[:space:]]*$/ { match($0, /^[[:space:]]*/); indent = RLENGTH; inside = 1; next }
        inside && /^[[:space:]]*#/ { next }
        inside && /^[[:space:]]*-/ { match($0, /^[[:space:]]*/); if (RLENGTH > indent) { sub(/^[[:space:]]*-[[:space:]]*/, ""); print; next } }
        inside && /^[[:space:]]*$/ { next }
        { inside = 0 }
    '
}

# prints the entries that do not start with the form, quotes removed
_other_form() {
    local entry
    while IFS= read -r entry; do
        entry="${entry#[\"\']}"
        [[ "${entry}" == "${FORM}"* ]] || echo "${entry}"
    done
}

# prints the YAML code blocks of a markdown file
_yaml_blocks() {
    awk '/^```(yaml|yml)/ { inside = 1; next } /^```/ { inside = 0 } inside { print }' "$1"
}

for source in "${COMPOSE}" README.md; do
    if [[ "${source}" == README.md ]]; then
        ports=$(_yaml_blocks README.md | _ports)
    else
        ports=$(_ports < "${source}")
    fi
    open=$(_other_form <<< "${ports}")
    if [[ "${source}" == "${COMPOSE}" && -z "${ports}" ]]; then
        _fail "${source}_ports_bind_address" "no published port found"
    elif [[ -n "${open}" ]]; then
        _fail "${source}_ports_bind_address" "published without ${FORM}: $(echo ${open})"
    else
        _pass "${source}_ports_bind_address"
    fi
done

# the detection itself: a bare entry and an entry with a fixed default address
# must both be found
if [[ "$(printf 'services:\n  x:\n    ports:\n      - 8080:8080\n      - "${BIND_ADDRESS:-127.0.0.1}:8443:8443"\n      - "${BIND_ADDRESS:+${BIND_ADDRESS:-}:}80:8080"\n' | _ports | _other_form | wc -l)" -eq 2 ]]; then
    _pass "selftest_fixed_address_detected"
else
    _fail "selftest_fixed_address_detected" "an entry without ${FORM} was not found"
fi

DEPLOYED=$(python3 -c '
import json
words = json.load(open("package.json"))["scripts"].get("deploy", "").split()
print(" ".join(sorted(words[words.index("push") + 1:])) if words[:3] == ["docker", "compose", "push"] else "")')
BUILT_NAMES=$(python3 -c '
import json, sys
services = json.load(sys.stdin)["services"]
print(" ".join(sorted(n for n, s in services.items() if "build" in s and s.get("image"))))' <<< "${CONFIG}")
if [[ -n "${BUILT_NAMES}" && "${BUILT_NAMES}" == "${DEPLOYED}" ]]; then
    _pass "deploy_pushes_every_built_image"
else
    _fail "deploy_pushes_every_built_image" "built: '${BUILT_NAMES}', deploy pushes: '${DEPLOYED}'"
fi

if grep -q 'uses: mwaeckerlin/scratch/.github/workflows/docker-image.yml@master' .github/workflows/docker.yml \
    && grep -q 'secrets: inherit' .github/workflows/docker.yml \
    && grep -qE '^\s+branches: \[master\]$' .github/workflows/docker.yml; then
    _pass "workflow_calls_shared_build"
else
    _fail "workflow_calls_shared_build" ".github/workflows/docker.yml does not call the shared docker-image workflow on master"
fi

echo ""
echo "==> Compose contract results: ${PASS} passed, ${FAIL} failed"
if [[ ${FAIL} -gt 0 ]]; then
    echo "==> Failed contracts: ${FAILED_NAMES[*]}"
    exit 1
fi
