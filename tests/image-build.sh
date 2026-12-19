#!/usr/bin/env bash
# Builds the image under test as open-webui-test:<owner> for this checkout, under
# the lock of its stack. The tests read no other tag of the image: another build
# of mwaeckerlin/open-webui:* on the machine cannot change what they check, and
# `npm run build` stays the build for publication. An interrupt ends the build
# before the script exits and keeps the lock until it has ended.
#
# Usage: tests/image-build.sh

set -uo pipefail
cd "$(dirname "$0")/.."

source tests/stack.sh
stack_use open-webui-e2e

# a source that cannot be measured stops the build before it removes anything
SOURCE=$(source_fingerprint) || exit 1
# the upstream release of today, which the image under test is built from
RELEASE=$(curl -fsSI --retry 10 --retry-all-errors --retry-delay 10 https://github.com/open-webui/open-webui/releases/latest \
          | tr -d '\r' | sed -n 's|^[Ll]ocation:.*/tag/\([^[:space:]]*\).*|\1|p')
if [[ ! "${RELEASE}" =~ ^v[0-9]+\.[0-9]+[A-Za-z0-9.-]*$ ]]; then
    echo "==> the latest release of Open WebUI cannot be read from GitHub: '${RELEASE}'"
    exit 1
fi
echo "==> Open WebUI upstream release ${RELEASE}"
# A build that was killed after it created the release probe below skipped its EXIT trap,
# and the probe holds the image, so `docker image rm` refuses it. A container with the
# name of the probe of this checkout's stack, made from this checkout's image, goes first.
PROBE="${COMPOSE_PROJECT_NAME}-release-probe"
if ! LEFT=$(docker ps -a --quiet --filter "name=^/${PROBE}\$" --filter "ancestor=${PRIVATE_IMAGE}"); then
    echo "the release probe ${PROBE} could not be listed, so the old image stays" >&2
    exit 1
fi
for id in ${LEFT}; do
    echo "==> removing the release probe ${PROBE} that an interrupted build left"
    docker rm -f "${id}" > /dev/null || exit 1
done
stack_image_rm "${PRIVATE_IMAGE}" || exit 1

interrupted() {
    trap - INT TERM
    # a build that ended before the interrupt left an image that no run asked for
    stack_image_rm "${PRIVATE_IMAGE}" > /dev/null 2>&1
    exit "$1"
}
trap 'interrupted 130' INT
trap 'interrupted 143' TERM

# the build pulls the base images of Docker Hub, again after an answer 5xx; an interrupt
# ends the build and waits for it in pull_retrying, then reaches interrupted
pull_retrying docker build --target open-webui --build-arg "OPEN_WEBUI_SOURCE=${SOURCE}" \
    --build-arg "OPEN_WEBUI_RELEASE=${RELEASE}" -t "${PRIVATE_IMAGE}" .
STATUS=$?
[[ ${STATUS} -eq 0 ]] || exit "${STATUS}"

# the version the built image carries in /app/package.json, read from a container that never starts
PACKAGE=$(mktemp)
trap 'docker rm -f "${PROBE}" > /dev/null 2>&1; rm -f "${PACKAGE}"' EXIT
docker create --name "${PROBE}" "${PRIVATE_IMAGE}" > /dev/null || exit 1
docker cp "${PROBE}:/app/package.json" "${PACKAGE}" || exit 1
VERSION=$(sed -n 's|^[[:space:]]*"version":[[:space:]]*"\([^"]*\)".*|\1|p' "${PACKAGE}" | head -n 1)
echo "==> the image under test carries Open WebUI ${VERSION}"
if [[ "v${VERSION}" != "${RELEASE}" ]]; then
    echo "==> FAIL: the image carries ${VERSION}, the latest release is ${RELEASE}"
    exit 1
fi
