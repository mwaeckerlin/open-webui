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

# the image of this checkout that tests/image-build.sh built
source "$(dirname "$(realpath "$0")")/stack.sh"
IMAGE="${1:-${PRIVATE_IMAGE}}"
PYTHON=/opt/open-webui/venv/bin/python
PASS=0
FAIL=0
declare -a FAILED_NAMES

_pass() { PASS=$((PASS + 1)); echo "  PASS  $1"; }
_fail() { FAIL=$((FAIL + 1)); FAILED_NAMES+=("$1"); echo "  FAIL  $1: $2"; }
# the last characters of a text, the whole text when it is shorter
_end() { local text="$1" size="$2"; (( ${#text} > size )) && text="${text: -size}"; printf '%s' "${text}"; }

# every container of this contract carries the owner of the checkout, the run of the machine
# queue and the label of this invocation, by which the cleanup finds them
RUN_LABEL="open-webui.e2e-run=$$-${RANDOM}-$(date +%s%N)"
LABELS=(--label "claude.machine-run=${PACTA_LOCK_HOLDER_MACHINE:-}" --label "${OWNER_LABEL}=${E2E_OWNER}" --label "${RUN_LABEL}")

# the containers of this invocation, found by their label and removed by their checked id with
# their anonymous volumes; a listing, an id or a removal that fails fails the cleanup
cleanup() {
    local listing id status=0
    if ! listing=$(docker ps -a --quiet --no-trunc --filter "label=${RUN_LABEL}"); then
        echo "the containers of this contract could not be listed, so they stay" >&2
        return 1
    fi
    for id in ${listing}; do
        if [[ ! "${id}" =~ ^[0-9a-f]{64}$ ]]; then
            echo "the listing of the containers of this contract holds ${id}, which is no container id" >&2
            status=1
            continue
        fi
        docker rm -fv "${id}" > /dev/null || status=1
    done
    return "${status}"
}
# the exit of the script, an interrupt included, removes what the invocation started, keeps the
# status of the work and turns a green run red when that removal fails; a second interrupt
# during the removal cannot cut it short
finish() {
    local status=$?
    trap '' INT TERM
    trap - EXIT
    if ! cleanup; then
        echo "the final cleanup failed" >&2
        [[ ${status} -eq 0 ]] && status=1
    fi
    exit "${status}"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# a program is absent when docker run ends with status 127, the shell status of a
# command that was not found; any other failure says nothing about the program
_no_program() {
    local path="$1" name="$2" status
    shift 2
    docker run "${LABELS[@]}" --rm --pull=never --network none --entrypoint "${path}" "${IMAGE}" "$@" > /dev/null 2>&1
    status=$?
    if [[ ${status} -eq 127 ]]; then
        _pass "no_${name}"
    elif [[ ${status} -eq 0 ]]; then
        _fail "no_${name}" "${path} exists — the image is not headless"
    else
        _fail "no_${name}" "docker run of ${path} ended with status ${status}, which does not show that it is absent"
    fi
}

# prints what the Python of the image prints for the given code; a run that fails prints
# nothing to stdout, so no assertion passes on the output of a failed producer
_python() {
    local output status
    output=$(docker run "${LABELS[@]}" --rm --pull=never --network none --entrypoint "${PYTHON}" "${IMAGE}" -c "$1" 2>&1)
    status=$?
    if [[ ${status} -ne 0 ]]; then
        echo "docker run of the Python of the image ended with status ${status}: $(_end "${output}" 300)" >&2
        return "${status}"
    fi
    printf '%s\n' "${output}"
}
# the same for docker image inspect with a format
_inspect() {
    local output status
    output=$(docker image inspect --format "$1" "${IMAGE}" 2>&1)
    status=$?
    if [[ ${status} -ne 0 ]]; then
        echo "docker image inspect of ${IMAGE} ended with status ${status}: $(_end "${output}" 300)" >&2
        return "${status}"
    fi
    printf '%s\n' "${output}"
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

VOLUMES=$(_inspect '{{range $path, $_ := .Config.Volumes}}{{$path}} {{end}}')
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
      not home.startswith("/data"), not os.environ["TIKTOKEN_CACHE_DIR"].startswith("/data"))')
# the last line is the answer, the lines before it are the warnings of the libraries
TOKENIZERS="${TOKENIZERS##*$'\n'}"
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
# and the vector database with a round trip
IMPORTS=$(_python '
import importlib
for name in ("chromadb", "soundfile", "re2", "sentencepiece", "tokenizers",
             "tiktoken", "pyarrow", "pandas", "lxml", "psycopg", "oracledb", "brotli", "google_crc32c"):
    importlib.import_module(name)
import chromadb
client = chromadb.PersistentClient(path="/tmp/chroma")
collection = client.create_collection("contract")
collection.add(ids=["a", "b"], embeddings=[[1.0, 0.0], [0.0, 1.0]], documents=["first", "second"])
print(collection.query(query_embeddings=[[0.9, 0.1]], n_results=1)["documents"][0])')
if [[ "${IMPORTS}" == *"['first']" ]]; then
    _pass "native_modules_import"
else
    _fail "native_modules_import" "$(_end "${IMPORTS}" 500)"
fi

START=$(_python '
import os
variables = open("/opt/open-webui/variables.txt").read().split()
print(sorted(name for name in os.listdir("/opt/open-webui/bin") if name != "__pycache__"), len(variables) > 100,
      all(name in variables for name in ("OPENAI_API_KEY", "WEBUI_SECRET_KEY")), os.environ["WEBUI_AUTH"], os.environ["ENABLE_SIGNUP"])')
if [[ "${START}" == "['open_webui_homes.py', 'open_webui_homes_app.py', 'start.py'] True True true false" ]]; then
    _pass "start_and_variable_list_without_build_helper"
else
    _fail "start_and_variable_list_without_build_helper" "bin, list, required, WEBUI_AUTH, ENABLE_SIGNUP: ${START}"
fi

# with the homes, Records of open_webui_homes.py writes the subjects of an account
# only over the column oauth it read: on the table user of Open WebUI in SQLite
# through aiosqlite, with the JSON codec of Open WebUI, another write between the
# read and the replace leaves the replace without effect, for a record of JSON, of
# SQL NULL and of the JSON null alike, and the replace of the record read again
# writes
RECORDS=$(_python '
import asyncio, contextlib, json, os, sys
# open_webui.env refuses an import without the key the start of the image sets;
# this container signs nothing
os.environ.setdefault("WEBUI_SECRET_KEY", "image-contract-records")
sys.path.insert(0, "/opt/open-webui/bin")
import open_webui_homes as homes
import open_webui.internal.db as db
from open_webui.models.users import User
from sqlalchemy import JSON, insert, null, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.pool import StaticPool
engine = db._create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
sessions = async_sessionmaker(bind=engine, expire_on_commit=False)
@contextlib.asynccontextmanager
async def context(session=None):
    async with sessions() as opened:
        yield opened
db.get_async_db_context = context
bound = {"oidc": {"sub": "marc", "idp_sub": "h"}}
async def check():
    async with engine.begin() as connection:
        await connection.run_sync(User.__table__.create)
        for id, oauth in (("u-json", {"oidc": {"sub": "marc"}}), ("u-none", null()), ("u-null", JSON.NULL)):
            await connection.execute(insert(User.__table__).values(id=id, name=id, oauth=oauth))
        stored = [tuple(row) for row in await connection.execute(text("SELECT id, typeof(oauth) FROM \"user\" ORDER BY id"))]
    records = homes.Records()
    results = [stored, await records.read("u-missing")]
    for id in ("u-json", "u-none", "u-null"):
        found, read = await records.read(id)
        async with sessions() as other:
            await other.execute(update(User).where(User.id == id).values(oauth={"oidc": {"sub": "mallory"}}))
            await other.commit()
        late = await records.replace(id, read, bound)
        _, between = await records.read(id)
        again = await records.replace(id, between, bound)
        _, now = await records.read(id)
        results.append([id, found, read is None, read == "null", late, json.loads(between), again, json.loads(now)])
    print(results)
asyncio.run(check())')
# the last line is the answer, the lines before it are the logs of Open WebUI
RECORDS="${RECORDS##*$'\n'}"
if [[ "${RECORDS}" == "[[('u-json', 'text'), ('u-none', 'null'), ('u-null', 'text')], (False, None), ['u-json', True, False, False, False, {'oidc': {'sub': 'mallory'}}, True, {'oidc': {'sub': 'marc', 'idp_sub': 'h'}}], ['u-none', True, True, False, False, {'oidc': {'sub': 'mallory'}}, True, {'oidc': {'sub': 'marc', 'idp_sub': 'h'}}], ['u-null', True, False, True, False, {'oidc': {'sub': 'mallory'}}, True, {'oidc': {'sub': 'marc', 'idp_sub': 'h'}}]]" ]]; then
    _pass "records_write_the_subjects_only_over_the_record_they_read"
else
    _fail "records_write_the_subjects_only_over_the_record_they_read" "$(_end "${RECORDS}" 800)"
fi

# the readers of Open WebUI read an EPUB and an OpenDocument Text without network
DOCUMENT=$(_python '
import os, tempfile, zipfile
from open_webui.retrieval.loaders.local import EpubLoader, OdtLoader
text = "The keeper is Elsa Brunner."
folder = tempfile.mkdtemp()
epub = os.path.join(folder, "document.epub")
with zipfile.ZipFile(epub, "w") as archive:
    archive.writestr("META-INF/container.xml", "<container xmlns=\"urn:oasis:names:tc:opendocument:xmlns:container\" version=\"1.0\"><rootfiles>"
                     "<rootfile full-path=\"OEBPS/content.opf\" media-type=\"application/oebps-package+xml\"/></rootfiles></container>")
    archive.writestr("OEBPS/content.opf", "<package xmlns=\"http://www.idpf.org/2007/opf\" version=\"3.0\"><manifest>"
                     "<item id=\"chapter\" href=\"chapter.xhtml\" media-type=\"application/xhtml+xml\"/></manifest>"
                     "<spine><itemref idref=\"chapter\"/></spine></package>")
    archive.writestr("OEBPS/chapter.xhtml", f"<html xmlns=\"http://www.w3.org/1999/xhtml\"><body><h1>Lighthouse</h1><p>{text}</p></body></html>")
odt = os.path.join(folder, "document.odt")
with zipfile.ZipFile(odt, "w") as archive:
    archive.writestr("content.xml", "<office:document-content xmlns:office=\"urn:oasis:names:tc:opendocument:xmlns:office:1.0\""
                     " xmlns:text=\"urn:oasis:names:tc:opendocument:xmlns:text:1.0\"><office:body><office:text>"
                     f"<text:h>Lighthouse</text:h><text:p>{text}</text:p></office:text></office:body></office:document-content>")
print([text in document.page_content for loader in (EpubLoader(epub), OdtLoader(odt)) for document in loader.load()])')
if [[ "${DOCUMENT}" == *"[True, True]" ]]; then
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
# the container is named by the id docker prints when the start succeeded, so no name of
# another run is touched; the cleanup of the exit finds it by the label of this invocation
# when an interrupt comes first, and removes it with its anonymous volume of /data
STARTED=0
if CREATED=$(docker run -d "${LABELS[@]}" --pull=never --network none "${IMAGE}" 2> /dev/null) && [[ "${CREATED}" =~ ^[0-9a-f]{64}$ ]]; then
    CONTAINER="${CREATED}"
    # the first start migrates the database; 300 seconds as the start period of the health check
    for _ in $(seq 1 100); do
        if docker exec "${CONTAINER}" "${PYTHON}" /opt/open-webui/bin/start.py --health > /dev/null 2>&1; then
            STARTED=1
            break
        fi
        [[ "$(docker inspect --format '{{.State.Running}}' "${CONTAINER}")" == true ]] || break
        sleep 3
    done
    if [[ ${STARTED} -eq 1 ]]; then
        _pass "starts_and_answers_health"
    else
        _fail "starts_and_answers_health" "$(docker logs --tail 20 "${CONTAINER}" 2>&1)"
    fi
    if docker rm -fv "${CONTAINER}" > /dev/null 2>&1; then
        _pass "health_container_removed"
    else
        _fail "health_container_removed" "container ${CONTAINER} could not be removed"
    fi
else
    _fail "starts_and_answers_health" "the container could not be started"
fi

HEALTH=$(_inspect '{{json .Config.Healthcheck.Test}}')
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
