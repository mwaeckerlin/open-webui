# Ubuntu and not the Alpine very-base: PyTorch, onnxruntime and ctranslate2,
# which the local embedding and speech models need, exist for glibc only, so
# the backend builds on mwaeckerlin/ubuntu-very-base and runs on
# mwaeckerlin/ubuntu-scratch.

# the models baked into the image, the defaults of upstream's own image
ARG RAG_EMBEDDING_MODEL="sentence-transformers/all-MiniLM-L6-v2"
ARG AUXILIARY_EMBEDDING_MODEL="TaylorAI/bge-micro-v2"
ARG WHISPER_MODEL="base"
ARG TIKTOKEN_ENCODING_NAME="cl100k_base"

#### source: the latest upstream release ####
FROM mwaeckerlin/ubuntu-very-base AS source
RUN apt-get update && $PKG_INSTALL ca-certificates curl
# The release redirect names the latest tag; the archive of that tag is one
# download that is repeated when it breaks.
RUN latest="$(curl -fsSI --retry 10 --retry-all-errors --retry-delay 10 https://github.com/open-webui/open-webui/releases/latest \
        | sed -n 's|^location:.*/tag/\([^[:space:]]*\).*|\1|Ip')" \
    && test -n "${latest}" \
    && echo "**** Open WebUI latest release: ${latest}" \
    && curl -fL --retry 10 --retry-all-errors --retry-delay 10 --connect-timeout 30 \
         -o /tmp/open-webui.tar.gz "https://github.com/open-webui/open-webui/archive/refs/tags/${latest}.tar.gz" \
    && install -d /src /manifests \
    && tar -xzf /tmp/open-webui.tar.gz --strip-components=1 -C /src \
    && rm /tmp/open-webui.tar.gz \
    && echo "${latest}" > /manifests/release
RUN test -f /src/package.json && test -f /src/package-lock.json && test -f /src/backend/requirements.lock \
    && test -f /src/backend/open_webui/main.py
# PyTorch for the CPU, with the constraint of upstream's Dockerfile, which
# installs it from the PyTorch index and keeps it out of its lock file
RUN sed -n "s|.*pip3 install \(.*\) --index-url https://download.pytorch.org/whl/cpu.*|\1|p" /src/Dockerfile \
        | head -n 1 | tr -d "'" | tr ' ' '\n' > /manifests/torch.txt \
    && grep -q '^torch' /manifests/torch.txt \
    && cat /manifests/torch.txt

#### frontend: the SvelteKit build with Pyodide and its wheels bundled ####
FROM mwaeckerlin/nodejs-build AS frontend
# onnxruntime-node would fetch CUDA binaries and Cypress its browser; the build
# needs neither
ENV ONNXRUNTIME_NODE_INSTALL_CUDA="skip" \
    CYPRESS_INSTALL_BINARY="0"
COPY --from=source --chown=${BUILD_USER}:${BUILD_USER} /src/package.json /src/package-lock.json /src/.npmrc /app/
# --force as upstream: package.json allows Node.js up to 22 and .npmrc sets
# engine-strict
RUN --mount=type=cache,target=/home/coder/.npm,uid=101,gid=1001 \
    npm ci --force --fetch-timeout=1800000 --fetch-retries=10 --fetch-retry-mintimeout=10000
COPY --from=source --chown=${BUILD_USER}:${BUILD_USER} /src/ /app/
# upstream's build script sets a heap limit of 12GB; the build gets the limit
# of this argument instead
ARG FRONTEND_BUILD_HEAP_MB="6144"
RUN node -e " \
const fs = require('fs'); \
const pkg = JSON.parse(fs.readFileSync('package.json', 'utf8')); \
const flag = /--max-old-space-size=[0-9]+/; \
if (!flag.test(pkg.scripts.build)) throw new Error('the build script sets no heap limit: ' + pkg.scripts.build); \
pkg.scripts.build = pkg.scripts.build.replace(flag, '--max-old-space-size=${FRONTEND_BUILD_HEAP_MB}'); \
fs.writeFileSync('package.json', JSON.stringify(pkg, null, '\t') + '\n'); \
console.log(pkg.scripts.build);"
RUN NODE_ENV=production npm run build
RUN test -f build/index.html && test -f build/pyodide/pyodide-lock.json
# the source maps serve debugging only
RUN find build -name '*.map' -delete

#### backend: Python, the packages of upstream's lock file and the models ####
FROM mwaeckerlin/ubuntu-very-base AS backend
ARG RAG_EMBEDDING_MODEL
ARG AUXILIARY_EMBEDDING_MODEL
ARG WHISPER_MODEL
ARG TIKTOKEN_ENCODING_NAME
# ffmpeg converts speech input, pandoc reads rst, epub and odt documents
RUN apt-get update && $PKG_INSTALL ca-certificates curl build-essential ffmpeg pandoc tzdata
RUN curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
ENV UV_PYTHON_INSTALL_DIR="/opt/open-webui/python" \
    UV_CACHE_DIR="/root/.cache/uv" \
    VIRTUAL_ENV="/opt/open-webui/venv" \
    UV_LINK_MODE="copy" \
    UV_COMPILE_BYTECODE="1" \
    UV_PYTHON_PREFERENCE="only-managed" \
    UV_HTTP_TIMEOUT="600" \
    UV_HTTP_RETRIES="10" \
    HF_HOME="/opt/open-webui/models/embedding" \
    SENTENCE_TRANSFORMERS_HOME="/opt/open-webui/models/embedding" \
    WHISPER_MODEL_DIR="/opt/open-webui/models/whisper" \
    TIKTOKEN_CACHE_DIR="/opt/open-webui/models/tiktoken"
RUN uv venv --python 3.12 /opt/open-webui/venv
COPY --from=source /manifests/torch.txt /tmp/manifests/torch.txt
RUN --mount=type=cache,target=/root/.cache/uv,uid=0,gid=0 \
    uv pip install --index-url https://download.pytorch.org/whl/cpu -r /tmp/manifests/torch.txt
COPY --from=source /src/backend/requirements.lock /tmp/manifests/requirements.lock
# uv warns when the lock file pins a yanked release (pypdfium2 5.15.1 at
# v0.13.5); the lock file is upstream's and stays as it is
RUN --mount=type=cache,target=/root/.cache/uv,uid=0,gid=0 \
    uv pip install --no-deps --require-hashes -r /tmp/manifests/requirements.lock
# the web loader Playwright downloads its browser at start; the image runs
# without it
RUN uv pip uninstall playwright
# The models are part of the image: the container downloads nothing when it
# starts. The public models need no token; without one the Hub warns about
# rate limits, and transformers reports a weight of the embedding model that
# the sentence task does not use, neither of which the build wants as output.
ENV HF_HUB_VERBOSITY="error" \
    HF_HUB_DISABLE_PROGRESS_BARS="1" \
    TRANSFORMERS_VERBOSITY="error"
RUN /opt/open-webui/venv/bin/python -c "\
from sentence_transformers import SentenceTransformer; \
SentenceTransformer('${RAG_EMBEDDING_MODEL}', device='cpu'); \
SentenceTransformer('${AUXILIARY_EMBEDDING_MODEL}', device='cpu')"
RUN /opt/open-webui/venv/bin/python -c "\
from faster_whisper import WhisperModel; \
WhisperModel('${WHISPER_MODEL}', device='cpu', compute_type='int8', download_root='/opt/open-webui/models/whisper')"
RUN /opt/open-webui/venv/bin/python -c "import tiktoken; tiktoken.get_encoding('${TIKTOKEN_ENCODING_NAME}')"
COPY --from=source /src/backend /app/backend
COPY --from=source /src/package.json /src/CHANGELOG.md /app/
COPY --from=frontend /app/build /app/build
COPY bin/start.py /opt/open-webui/bin/start.py
COPY bin/collect-runtime.py /opt/build/collect-runtime.py
RUN /opt/open-webui/venv/bin/python -m compileall -q /app/backend /opt/open-webui/bin
# the variables Open WebUI reads: the start takes NAME_FILE as a secret only
# for such a NAME
RUN /opt/open-webui/venv/bin/python /opt/open-webui/bin/start.py --list-variables /app/backend/open_webui /opt/open-webui/variables.txt
# The runtime closure: the shared libraries of every binary below
# /opt/open-webui, ffmpeg with ffprobe for pydub, and pandoc with its data.
RUN /opt/open-webui/venv/bin/python /opt/build/collect-runtime.py /runtime \
      --scan /opt/open-webui \
      --files /etc/ssl/certs /usr/share/ca-certificates /usr/share/zoneinfo /usr/lib/locale/C.utf8 \
      --packages ffmpeg pandoc pandoc-data
RUN install -d -m 1777 /runtime/tmp
RUN install -d /volumes/data

#### open-webui: no shell, no package manager ####
FROM mwaeckerlin/ubuntu-scratch AS open-webui
ARG RAG_EMBEDDING_MODEL
ARG AUXILIARY_EMBEDDING_MODEL
ARG WHISPER_MODEL
ARG TIKTOKEN_ENCODING_NAME
ENV CONTAINERNAME="open-webui" \
    LANG="C.UTF-8" \
    LC_ALL="C.UTF-8" \
    TZ="UTC" \
    PATH="/opt/open-webui/venv/bin:/usr/bin" \
    VIRTUAL_ENV="/opt/open-webui/venv" \
    HOME="/data" \
    PYTHONUNBUFFERED="1" \
    PYTHONUTF8="1" \
    PYTHONDONTWRITEBYTECODE="1" \
    ENV="prod" \
    DOCKER="true" \
    DATA_DIR="/data" \
    FRONTEND_BUILD_DIR="/app/build" \
    WEBUI_AUTH="true" \
    ENABLE_SIGNUP="false" \
    OPENAI_API_BASE_URL="http://litellm:4000/v1" \
    ENABLE_OLLAMA_API="false" \
    ENABLE_PERSISTENT_CONFIG="false" \
    DEFAULT_USER_ROLE="user" \
    OFFLINE_MODE="true" \
    RAG_EMBEDDING_MODEL_AUTO_UPDATE="false" \
    ENABLE_VERSION_UPDATE_CHECK="false" \
    ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS="false" \
    ENABLE_COMMUNITY_SHARING="false" \
    SCARF_NO_ANALYTICS="true" \
    DO_NOT_TRACK="true" \
    ANONYMIZED_TELEMETRY="false" \
    HF_HUB_DISABLE_TELEMETRY="1" \
    HF_HUB_OFFLINE="1" \
    TRANSFORMERS_OFFLINE="1" \
    HF_HUB_VERBOSITY="error" \
    TRANSFORMERS_VERBOSITY="error" \
    RAG_EMBEDDING_MODEL="${RAG_EMBEDDING_MODEL}" \
    AUXILIARY_EMBEDDING_MODEL="${AUXILIARY_EMBEDDING_MODEL}" \
    WHISPER_MODEL="${WHISPER_MODEL}" \
    TIKTOKEN_ENCODING_NAME="${TIKTOKEN_ENCODING_NAME}" \
    HF_HOME="/opt/open-webui/models/embedding" \
    SENTENCE_TRANSFORMERS_HOME="/opt/open-webui/models/embedding" \
    WHISPER_MODEL_DIR="/opt/open-webui/models/whisper" \
    TIKTOKEN_CACHE_DIR="/opt/open-webui/models/tiktoken"
EXPOSE 8080
VOLUME ["/data"]
# the first start migrates the database and loads the embedding model
HEALTHCHECK --interval=30s --timeout=10s --start-period=300s --retries=3 \
    CMD ["/opt/open-webui/venv/bin/python", "/opt/open-webui/bin/start.py", "--health"]
WORKDIR /app/backend
ENTRYPOINT ["/opt/open-webui/venv/bin/python", "/opt/open-webui/bin/start.py"]
COPY --from=backend /runtime/ /
COPY --from=backend --chown=0:0 /opt/open-webui/python /opt/open-webui/python
COPY --from=backend --chown=0:0 /opt/open-webui/venv /opt/open-webui/venv
COPY --from=backend --chown=0:0 /opt/open-webui/models /opt/open-webui/models
COPY --from=backend --chown=0:0 /opt/open-webui/bin /opt/open-webui/bin
COPY --from=backend --chown=0:0 /opt/open-webui/variables.txt /opt/open-webui/variables.txt
COPY --from=backend --chown=0:0 /app /app
# upstream copies the frontend's static files into this directory at every start
COPY --from=backend --chown=${RUN_USER}:${RUN_GROUP} /app/backend/open_webui/static /app/backend/open_webui/static
COPY --from=backend --chown=${RUN_USER}:${RUN_GROUP} /volumes/ /

FROM open-webui
