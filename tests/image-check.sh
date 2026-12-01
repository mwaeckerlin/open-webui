#!/usr/bin/env bash
# Runs the image contract against the image under test of this checkout,
# open-webui-test:<owner>, which tests/image-build.sh built. The lock of the
# stack is held while the contract runs; no other tag of the image is read.
#
# Usage: tests/image-check.sh

set -uo pipefail
cd "$(dirname "$0")/.."

source tests/stack.sh
stack_use open-webui-e2e

if stack_require_image "${PRIVATE_IMAGE}"; then
    exec bash tests/image-contract.sh "${PRIVATE_IMAGE}"
fi
exit 1
