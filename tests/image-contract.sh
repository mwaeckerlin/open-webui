#!/usr/bin/env bash
# Image contract: the shipped image runs as the unprivileged user of the
# family on musl, keeps its state in the volume /data, carries its tokenizers
# outside that volume and no local model, and contains no tool to pivot with:
# no shell, no busybox, no perl, no package manager.
#
# The checks run a program as the container entrypoint instead of asking the
# image to look at itself. `--pull=never` keeps docker from silently pulling a
# stale image from the registry when the local build is missing; that would
# test the wrong artefact.
#
# Usage: tests/image-contract.sh [IMAGE]

set -uo pipefail

# the image the tests build, mwaeckerlin/open-webui:test from tests/run-all.sh
IMAGE="${1:-mwaeckerlin/open-webui:${OPEN_WEBUI_TAG:-latest}}"
PYTHON=/opt/open-webui/venv/bin/python
PASS=0
FAIL=0
declare -a FAILED_NAMES

_pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
_fail() { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); echo "  FAIL  $1: $2"; }
# the last characters of a text, the whole text when it is shorter
_end() { local text="$1" size="$2"; (( ${#text} > size )) && text="${text: -size}"; printf '%s' "${text}"; }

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
_no_program /sbin/apk        apk      --version

USER_IDS=$(_python 'import os; print(os.getuid(), os.getgid(), *sorted(set(os.getgroups())))')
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

# the tokenizers of the text splitters load without network, from outside the volume
TOKENIZERS=$(_python '
import os, tiktoken
from transformers import AutoTokenizer
home = os.environ["SENTENCE_TRANSFORMERS_HOME"]
tokenizer = AutoTokenizer.from_pretrained(os.environ["RAG_TOKENIZER_MODEL"], cache_dir=home, local_files_only=True)
encoding = tiktoken.get_encoding(os.environ["TIKTOKEN_ENCODING_NAME"])
print(len(tokenizer.encode("fishing boats")) > 2, len(encoding.encode("fishing boats")) > 1,
      not home.startswith("/data"), not os.environ["TIKTOKEN_CACHE_DIR"].startswith("/data"))' | tail -n 1)
if [[ "${TOKENIZERS}" == "True True True True" ]]; then
    _pass "tokenizers_baked_in_outside_the_volume"
else
    _fail "tokenizers_baked_in_outside_the_volume" "transformers tiktoken outside outside: ${TOKENIZERS}"
fi

# embeddings and speech come from LiteLLM: no local model, no PyTorch
LEFT_OUT=$(_python '
import importlib.util, os
names = ("torch", "sentence_transformers", "faster_whisper", "ctranslate2", "onnxruntime", "cv2", "rapidocr", "playwright")
print(sorted(name for name in names if importlib.util.find_spec(name)), os.path.exists("/opt/open-webui/models/whisper"),
      os.environ["RAG_EMBEDDING_ENGINE"], os.environ["AUDIO_STT_ENGINE"])')
if [[ "${LEFT_OUT}" == "[] False openai openai" ]]; then
    _pass "embeddings_and_speech_through_litellm_without_local_models"
else
    _fail "embeddings_and_speech_through_litellm_without_local_models" "found, whisper, engines: ${LEFT_OUT}"
fi

# Python and every library run on musl
LIBC=$(_python '
import glob, sysconfig
print(sysconfig.get_config_var("HOST_GNU_TYPE"), bool(glob.glob("/lib/ld-musl-*.so.1")), bool(glob.glob("/lib*/libc.so.6") + glob.glob("/usr/lib*/libc.so.6")))')
if [[ "${LIBC}" == *-musl\ True\ False ]]; then
    _pass "python_on_musl_without_glibc"
else
    _fail "python_on_musl_without_glibc" "host, musl loader, glibc: ${LIBC}"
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

# the Python modules of the features that load native libraries at import,
# the vector database with a round trip, and pandoc through pypandoc
IMPORTS=$(_python '
import importlib
for name in ("chromadb", "soundfile", "pydub", "pypandoc", "unstructured", "re2", "sentencepiece", "tokenizers",
             "tiktoken", "pyarrow", "pandas", "lxml", "psycopg", "oracledb", "brotlicffi", "google_crc32c"):
    importlib.import_module(name)
import chromadb, pypandoc
client = chromadb.PersistentClient(path="/tmp/chroma")
collection = client.create_collection("contract")
collection.add(ids=["a", "b"], embeddings=[[1.0, 0.0], [0.0, 1.0]], documents=["first", "second"])
found = collection.query(query_embeddings=[[0.9, 0.1]], n_results=1)["documents"][0]
html = pypandoc.convert_text("Title\n=====\n\nThe *keeper*.", "html", format="rst")
print(found, "<em>keeper</em>" in html)')
if [[ "${IMPORTS}" == *"['first'] True" ]]; then
    _pass "native_modules_import"
else
    _fail "native_modules_import" "$(_end "${IMPORTS}" 500)"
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

# unstructured reads a document of a format pandoc converts without network,
# with the spaCy model of the image
DOCUMENT=$(_python '
import io
from unstructured.partition.rst import partition_rst
document = io.BytesIO(b"Lighthouse\n==========\n\nThe keeper is Elsa Brunner.\n")
print(" ".join(str(element) for element in partition_rst(file=document)))')
if [[ "${DOCUMENT}" == *"The keeper is Elsa Brunner."* ]]; then
    _pass "documents_of_pandoc_formats_read_offline"
else
    _fail "documents_of_pandoc_formats_read_offline" "$(_end "${DOCUMENT}" 300)"
fi

# the vector database answers in a thread, as in the worker threads of Open
# WebUI; on musl a thread has a small stack unless the image raises it
THREADED=$(_python '
import threading, chromadb
found = []
def query():
    collection = chromadb.PersistentClient(path="/tmp/threaded").create_collection("threaded")
    collection.add(ids=["a", "b"], embeddings=[[1.0, 0.0], [0.0, 1.0]], documents=["first", "second"])
    found.extend(collection.query(query_embeddings=[[0.9, 0.1]], n_results=1)["documents"][0])
thread = threading.Thread(target=query)
thread.start()
thread.join()
print(found)')
if [[ "${THREADED}" == *"['first']" ]]; then
    _pass "vector_database_answers_in_a_thread"
else
    _fail "vector_database_answers_in_a_thread" "$(_end "${THREADED}" 300) (exit 139 is a segmentation fault)"
fi

# the HTTP server of chromadb and its role authorization are not in the image;
# the database in the process of Open WebUI works without them
SERVERLESS=$(_python '
import glob, importlib, os, threading, chromadb
site = glob.glob("/opt/open-webui/venv/lib/python*/site-packages")[0]
absent = [path for path in ("chromadb/server", "chromadb/app.py", "chromadb/auth/simple_rbac_authz")
          if not os.path.exists(os.path.join(site, path))]
refused = []
for module in ("chromadb.server.fastapi", "chromadb.app", "chromadb.auth.simple_rbac_authz"):
    try:
        importlib.import_module(module)
    except ImportError:
        refused.append(module)
found = []
def query():
    collection = chromadb.PersistentClient(path="/tmp/serverless").create_collection("serverless")
    collection.add(ids=["a", "b"], embeddings=[[1.0, 0.0], [0.0, 1.0]], documents=["first", "second"])
    found.extend(collection.query(query_embeddings=[[0.9, 0.1]], n_results=1)["documents"][0])
thread = threading.Thread(target=query)
thread.start()
thread.join()
print(len(absent), len(refused), found)')
if [[ "${SERVERLESS}" == *"3 3 ['first']" ]]; then
    _pass "chromadb_without_its_server_answers_in_the_process"
else
    _fail "chromadb_without_its_server_answers_in_the_process" "absent, refused, found: $(_end "${SERVERLESS}" 300)"
fi

# every shared library below the venv, the Python of the image and /usr/lib
# loads with the libraries the image holds
LIBRARIES=$(_python '
import ctypes, os
failed = []
checked = 0
for top in ("/opt/open-webui", "/usr/lib"):
    for directory, _, files in os.walk(top):
        # a library a wheel bundles (pkg.libs/) loads through its extension module
        if any(part.endswith(".libs") for part in directory.split("/")):
            continue
        for name in files:
            path = os.path.join(directory, name)
            if ".so" not in name or os.path.islink(path):
                continue
            with open(path, "rb") as handle:
                if handle.read(4) != b"\x7fELF":
                    continue
            checked += 1
            try:
                ctypes.CDLL(path)
            except OSError as error:
                if "Error loading shared library" in str(error) or "No such file" in str(error):
                    failed.append(str(error))
print(checked > 100, failed[:10])')
if [[ "${LIBRARIES}" == "True []" ]]; then
    _pass "every_shared_library_loads"
else
    _fail "every_shared_library_loads" "$(_end "${LIBRARIES}" 800)"
fi

# the container starts and Open WebUI answers its health endpoint
CONTAINER="open-webui-contract-$(printf '%s' "${IMAGE}" | sha256sum | cut -c1-8)"
docker rm -f "${CONTAINER}" > /dev/null 2>&1
trap 'docker rm -f "${CONTAINER}" > /dev/null 2>&1' EXIT
STARTED=0
if docker run -d --pull=never --network none --name "${CONTAINER}" "${IMAGE}" > /dev/null; then
    # the first start migrates the database; 300 seconds as the start period of the health check
    for _ in $(seq 1 100); do
        if docker exec "${CONTAINER}" "${PYTHON}" /opt/open-webui/bin/start.py --health > /dev/null 2>&1; then
            STARTED=1
            break
        fi
        [[ "$(docker inspect --format '{{.State.Running}}' "${CONTAINER}")" == true ]] || break
        sleep 3
    done
fi
if [[ ${STARTED} -eq 1 ]]; then
    _pass "starts_and_answers_health"
else
    _fail "starts_and_answers_health" "$(docker logs --tail 20 "${CONTAINER}" 2>&1)"
fi
docker rm -f "${CONTAINER}" > /dev/null 2>&1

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
