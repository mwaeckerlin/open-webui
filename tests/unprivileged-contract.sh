#!/usr/bin/env bash
# Contract: every helper image and container of the tests runs unprivileged.
#
# A Dockerfile below the directory ends with a USER that is not root after its last
# FROM (a later USER root fails), unless it sets no USER and derives from the product
# under test (`mwaeckerlin/...` or the build argument OPEN_WEBUI_IMAGE), whose own user
# the e2e suite asserts. A compose service that starts a foreign image, without
# `build:`, sets `user:`; an explicit `user:` that is root fails, whatever the image or
# the Dockerfile sets; a service of the product under test (`mwaeckerlin/...` or an
# E2E_ image variable) keeps the user of the product.
#
# Usage: tests/unprivileged-contract.sh [DIRECTORY]   (default: tests/)

set -uo pipefail
DIR="${1:-$(dirname "$(realpath "$0")")}"

PASS=0
FAIL=0
declare -a FAILED_NAMES

_pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
_fail() { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); echo "  FAIL  $1: $2"; }

_root() {
    local user="${1%%:*}"
    [[ -z "${user}" || "${user}" == root || "${user}" == 0 ]]
}

# the Dockerfile ends with a non-root USER after its last FROM, or derives from the product
_dockerfile() {
    local file="$1" name last_from="" user="" keyword rest
    name="dockerfile_$(basename "$(dirname "${file}")")_$(basename "${file}")"
    while read -r keyword rest; do
        case "${keyword^^}" in
            FROM) last_from="${rest%% *}"; user="" ;;
            USER) user="${rest%% *}" ;;
        esac
    done < "${file}"
    if [[ -n "${user}" ]] && _root "${user}"; then
        _fail "${name}_ends_with_a_non_root_user" "${file} ends with USER '${user}' on ${last_from}"
        return
    fi
    case "${last_from}" in
        mwaeckerlin/* | '${OPEN_WEBUI_IMAGE}')
            _pass "${name}_derives_from_the_product"
            return ;;
    esac
    if [[ -n "${user}" ]]; then
        _pass "${name}_ends_with_a_non_root_user"
    else
        _fail "${name}_ends_with_a_non_root_user" "${file} sets no USER on ${last_from}"
    fi
}

# a compose file: every service that starts a foreign image sets user:
_compose() {
    local file="$1" line service="" image="" user_value="" has_build=0 has_user=0 in_services=0
    local base
    base="$(basename "$(dirname "${file}")")_$(basename "${file}")"
    _service_end() {
        [[ -n "${service}" ]] || return 0
        if [[ ${has_user} -eq 1 ]]; then
            # an explicit user: decides, whatever the image or the Dockerfile sets
            if _root "${user_value}"; then
                _fail "compose_${base}_${service}_sets_user" "${file}: service ${service} sets user: '${user_value}', which is root"
            else
                _pass "compose_${base}_${service}_runs_as_the_user_it_sets"
            fi
        elif [[ -z "${image}" || ${has_build} -eq 1 ]]; then
            _pass "compose_${base}_${service}_built_here"
        else
            case "${image}" in
                mwaeckerlin/* | '${E2E_'*)
                    _pass "compose_${base}_${service}_keeps_the_user_of_the_product" ;;
                *)
                    _fail "compose_${base}_${service}_sets_user" "${file}: service ${service} runs the foreign image ${image} without user:" ;;
            esac
        fi
        service=""; image=""; has_build=0; has_user=0; user_value=""
    }
    while IFS= read -r line; do
        if [[ "${line}" =~ ^[A-Za-z] ]]; then
            _service_end
            [[ "${line}" == "services:"* ]] && in_services=1 || in_services=0
            continue
        fi
        [[ ${in_services} -eq 1 ]] || continue
        if [[ "${line}" =~ ^\ \ ([A-Za-z0-9_-]+):[[:space:]]*$ ]]; then
            _service_end
            service="${BASH_REMATCH[1]}"
        elif [[ "${line}" =~ ^\ \ \ \ image:\ *(.*)$ ]]; then
            image="${BASH_REMATCH[1]}"
        elif [[ "${line}" =~ ^\ \ \ \ build: ]]; then
            has_build=1
        elif [[ "${line}" =~ ^\ \ \ \ user:\ *(.*)$ ]]; then
            has_user=1
            user_value="${BASH_REMATCH[1]}"
            user_value="${user_value//\"/}"
            user_value="${user_value//\'/}"
        fi
    done < "${file}"
    _service_end
}

echo "==> Unprivileged contract: helper images and containers of ${DIR}"

while IFS= read -r file; do
    _dockerfile "${file}"
done < <(find "${DIR}" -name 'Dockerfile*' -type f | sort)
while IFS= read -r file; do
    _compose "${file}"
done < <(find "${DIR}" -name 'docker-compose*.yml' -type f | sort)

echo ""
echo "==> Unprivileged contract results: ${PASS} passed, ${FAIL} failed"
if [[ ${FAIL} -gt 0 ]]; then
    echo "==> Failed contracts: ${FAILED_NAMES[*]}"
    exit 1
fi
