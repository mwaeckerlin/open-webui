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
stack_image_rm "${PRIVATE_IMAGE}" || exit 1

BUILD=""
interrupted() {
    trap - INT TERM
    if [[ -n "${BUILD}" ]]; then
        kill "${BUILD}" 2> /dev/null
        wait "${BUILD}" 2> /dev/null
    fi
    # a build that ended before the interrupt left an image that no run asked for
    stack_image_rm "${PRIVATE_IMAGE}" > /dev/null 2>&1
    exit "$1"
}
trap 'interrupted 130' INT
trap 'interrupted 143' TERM

docker build --target open-webui --build-arg "OPEN_WEBUI_SOURCE=${SOURCE}" -t "${PRIVATE_IMAGE}" . &
BUILD=$!
wait "${BUILD}"
STATUS=$?
BUILD=""
exit "${STATUS}"
