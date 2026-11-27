#!/usr/bin/env bash
# Image contract: the shipped image runs as the unprivileged user of the
# family, keeps its state in the volume /data, carries its models outside
# that volume, and contains no tool to pivot with: no shell, no busybox, no
# perl, no package manager.
#
# The checks run a program as the container entrypoint instead of asking the
# image to look at itself. `--pull=never` keeps docker from silently pulling a
# stale image from the registry when the local build is missing; that would
# test the wrong artefact.
#
# Usage: tests/image-contract.sh IMAGE

set -uo pipefail

IMAGE="${1:?usage: tests/image-contract.sh IMAGE}"
PYTHON=/opt/open-webui/venv/bin/python
PASS=0
FAIL=0
declare -a FAILED_NAMES

_pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
_fail() { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); echo "  FAIL  $1: $2"; }

_no_program() {
    local path="$1" name="$2"
    shift 2
    if docker run --rm --pull=never --network none --entrypoint "${path}" "${IMAGE}" "$@" > /dev/null 2>&1; then
        _fail "no_${name}" "${path} exists — the image is not headless"
    else
        _pass "no_${name}"
    fi
}

# prints what the Python of the image prints for the given code
_python() {
    docker run --rm --pull=never --network none --entrypoint "${PYTHON}" "${IMAGE}" -c "$1" 2>&1
}

echo "==> Image contract: ${IMAGE}"

# absence of a program is a pass condition, so the image must exist
if ! docker image inspect "${IMAGE}" > /dev/null 2>&1; then
    _fail "image_exists" "image not built — run 'npm run build' first"
    echo "==> Image contract results: ${PASS} passed, ${FAIL} failed"
    exit 1
fi
_pass "image_exists"

_no_program /bin/sh          sh       -c :
_no_program /usr/bin/sh      sh_usr   -c :
_no_program /bin/bash        bash     -c :
_no_program /usr/bin/bash    bash_usr -c :
_no_program /usr/bin/dash    dash     -c :
_no_program /bin/busybox     busybox  ls /
_no_program /usr/bin/perl    perl     -e 1
_no_program /usr/bin/apt-get apt      --version
_no_program /usr/bin/dpkg    dpkg     --version

USER_IDS=$(_python 'import os; print(os.getuid(), os.getgid(), *sorted(os.getgroups()))')
if [[ "${USER_IDS}" == "100 1000 500 1000" ]]; then
    _pass "runs_as_somebody_uid_100_gid_1000_with_shared_access"
else
    _fail "runs_as_somebody_uid_100_gid_1000_with_shared_access" "uid gid groups: ${USER_IDS}"
fi

VOLUMES=$(docker image inspect --format '{{range $path, $_ := .Config.Volumes}}{{$path}} {{end}}' "${IMAGE}")
DATA=$(_python 'import os; s = os.stat("/data"); print(os.environ["DATA_DIR"], s.st_uid, os.access("/data", os.W_OK))')
if [[ "${VOLUMES}" == "/data " && "${DATA}" == "/data 100 True" ]]; then
    _pass "state_in_the_volume_data_writable_for_somebody"
else
    _fail "state_in_the_volume_data_writable_for_somebody" "volumes '${VOLUMES}', DATA_DIR owner writable: ${DATA}"
fi

MODELS=$(_python '
import glob, os
def hub(model):
    return glob.glob(os.environ["SENTENCE_TRANSFORMERS_HOME"] + "/models--" + model.replace("/", "--") + "/snapshots/*/config.json")
paths = {
    "embedding": hub(os.environ["RAG_EMBEDDING_MODEL"]),
    "auxiliary": hub(os.environ["AUXILIARY_EMBEDDING_MODEL"]),
    "whisper": glob.glob(os.environ["WHISPER_MODEL_DIR"] + "/**/model.bin", recursive=True),
    "tiktoken": [p for p in glob.glob(os.environ["TIKTOKEN_CACHE_DIR"] + "/*") if os.path.getsize(p) > 0],
}
outside = all(not p.startswith("/data") for v in paths.values() for p in v)
print(" ".join(sorted(k for k, v in paths.items() if v)), outside)')
if [[ "${MODELS}" == "auxiliary embedding tiktoken whisper True" ]]; then
    _pass "models_baked_in_outside_the_volume"
else
    _fail "models_baked_in_outside_the_volume" "found: ${MODELS}"
fi

# each tool runs with the libraries of the runtime closure
TOOLS=$(_python '
import subprocess
print(*(subprocess.run([tool, flag], capture_output=True).returncode
        for tool, flag in (("ffmpeg", "-version"), ("ffprobe", "-version"), ("pandoc", "--version"))))')
if [[ "${TOOLS}" == "0 0 0" ]]; then
    _pass "ffmpeg_ffprobe_pandoc_run"
else
    _fail "ffmpeg_ffprobe_pandoc_run" "exit codes: ${TOOLS}"
fi

# the Python modules of the features that load native libraries at import
IMPORTS=$(_python '
import importlib
for name in ("torch", "sentence_transformers", "faster_whisper", "chromadb", "cv2", "onnxruntime", "av", "soundfile", "pydub", "pypandoc", "unstructured"):
    importlib.import_module(name)
print("ok")')
if [[ "${IMPORTS}" == *ok ]]; then
    _pass "native_modules_import"
else
    _fail "native_modules_import" "${IMPORTS: -500}"
fi

START=$(_python '
import os
variables = open("/opt/open-webui/variables.txt").read().split()
print(sorted(name for name in os.listdir("/opt/open-webui/bin") if name != "__pycache__"), len(variables) > 100,
      all(name in variables for name in ("OPENAI_API_KEY", "WEBUI_SECRET_KEY")), os.environ["WEBUI_AUTH"], os.environ["ENABLE_SIGNUP"])')
if [[ "${START}" == "['start.py'] True True true false" ]]; then
    _pass "start_and_variable_list_without_build_helper"
else
    _fail "start_and_variable_list_without_build_helper" "bin, list, required, WEBUI_AUTH, ENABLE_SIGNUP: ${START}"
fi

HEALTH=$(docker image inspect --format '{{json .Config.Healthcheck.Test}}' "${IMAGE}")
if [[ "${HEALTH}" == '["CMD","/opt/open-webui/venv/bin/python","/opt/open-webui/bin/start.py","--health"]' ]]; then
    _pass "healthcheck_by_the_launcher"
else
    _fail "healthcheck_by_the_launcher" "healthcheck: ${HEALTH}"
fi

echo ""
echo "==> Image contract results: ${PASS} passed, ${FAIL} failed"
if [[ ${FAIL} -gt 0 ]]; then
    echo "==> Failed contracts: ${FAILED_NAMES[*]}"
    exit 1
fi
