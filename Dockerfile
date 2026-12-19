# Alpine and musl: embeddings and speech to text come from LiteLLM, so the
# image carries no PyTorch, no local model and no glibc-only wheel. The backend
# builds on mwaeckerlin/python-build and runs on mwaeckerlin/scratch.

ARG TIKTOKEN_ENCODING_NAME="cl100k_base"
# the tokenizer of the text splitter «Token (Transformers)»
ARG RAG_TOKENIZER_MODEL="sentence-transformers/all-MiniLM-L6-v2"
# Left out of upstream's lock file, with every package the lock lists only for
# them: the local models (PyTorch is not in the lock), the OCR of images in
# PDF documents and the Playwright web loader.
ARG LEFT_OUT_PACKAGES="sentence-transformers faster-whisper onnxruntime accelerate av rapidocr opencv-python-headless playwright"

#### source: the latest upstream release ####
FROM mwaeckerlin/very-base AS source
RUN $PKG_INSTALL ca-certificates curl
# The feed of the releases changes with every new release. BuildKit fetches it
# on every build and builds the download below again when it changed, so a
# cached layer never keeps an older release.
ADD https://github.com/open-webui/open-webui/releases.atom /tmp/releases.atom
# The tag to build: OPEN_WEBUI_RELEASE when the build names one (tests/image-build.sh
# names the latest), else the tag the release redirect names. The archive of
# that tag is one download that is repeated when it breaks.
ARG OPEN_WEBUI_RELEASE=""
RUN latest="${OPEN_WEBUI_RELEASE:-$(curl -fsSI --retry 10 --retry-all-errors --retry-delay 10 https://github.com/open-webui/open-webui/releases/latest \
        | tr -d '\r' | sed -n 's|^[Ll]ocation:.*/tag/\([^[:space:]]*\).*|\1|p')}" \
    && test -n "${latest}" \
    && case "${latest}" in v[0-9]*.[0-9]*) ;; *) echo "OPEN_WEBUI_RELEASE=${latest} is no release tag such as v0.14.0"; exit 1 ;; esac \
    && case "${latest}" in *[!A-Za-z0-9.-]*) echo "OPEN_WEBUI_RELEASE=${latest} holds characters no release tag holds"; exit 1 ;; esac \
    && echo "**** Open WebUI latest release: ${latest}" \
    && curl -fL --retry 10 --retry-all-errors --retry-delay 10 --connect-timeout 30 \
         -o /tmp/open-webui.tar.gz "https://github.com/open-webui/open-webui/archive/refs/tags/${latest}.tar.gz" \
    && install -d /src /manifests \
    && tar -xzf /tmp/open-webui.tar.gz --strip-components=1 -C /src \
    && rm /tmp/open-webui.tar.gz \
    && echo "${latest}" > /manifests/release
RUN test -f /src/package.json && test -f /src/package-lock.json && test -f /src/backend/requirements.lock \
    && test -f /src/backend/open_webui/main.py
# the Python version of upstream's own image, which its pyproject.toml allows
RUN sed -n 's|^FROM python:\([0-9][0-9.]*\)-.*|\1|p' /src/Dockerfile | head -n 1 > /manifests/python-version \
    && grep -qE '^3\.[0-9]+$' /manifests/python-version \
    && cat /manifests/python-version
# the files of security-downloads.txt below /downloads/<host>/<path>, each used
# only when its SHA-256 (64 digits) or SHA-512 (128 digits) matches
COPY security-downloads.txt /manifests/security-downloads.txt
RUN grep -v -E '^(#|$)' /manifests/security-downloads.txt | while read -r url sum; do \
         file="/downloads/${url#https://}" \
         && case "${#sum}" in 64) check=sha256sum ;; 128) check=sha512sum ;; *) echo "no SHA-256 or SHA-512 for ${url}"; exit 1 ;; esac \
         && install -d "${file%/*}" \
         && curl -fsSL --retry 10 --retry-all-errors --retry-delay 10 -o "${file}" "${url}" \
         && echo "${sum}  ${file}" | "${check}" -c - \
         || exit 1; \
       done

#### frontend: the SvelteKit build with Pyodide and its wheels bundled ####
FROM mwaeckerlin/nodejs-build AS frontend
# onnxruntime-node would fetch CUDA binaries and Cypress its browser; the build
# needs neither
ENV ONNXRUNTIME_NODE_INSTALL_CUDA="skip" \
    CYPRESS_INSTALL_BINARY="0"
COPY --from=source --chown=${BUILD_USER}:${BUILD_USER} /src/package.json /src/package-lock.json /src/.npmrc /app/
# the packages raised above upstream's versions for a published vulnerability,
# see security-overrides.in; npm install then resolves them into the lock, an
# archive of security-downloads.txt from its checked file
COPY --from=source --chown=${BUILD_USER}:${BUILD_USER} /downloads/cdn.sheetjs.com/ /tmp/downloads/cdn.sheetjs.com/
COPY --chown=${BUILD_USER}:${BUILD_USER} security-overrides.json bin/package-overrides.js /tmp/manifests/
RUN node /tmp/manifests/package-overrides.js package.json /tmp/manifests/security-overrides.json
# --force as upstream: package.json allows Node.js up to 22 and .npmrc sets
# engine-strict
RUN --mount=type=cache,target=/home/coder/.npm,uid=101,gid=1001 \
    npm install --force --fetch-timeout=1800000 --fetch-retries=10 --fetch-retry-mintimeout=10000
# the resolved manifests for the dependency audit of tests/audit.py, before the
# source of upstream replaces them
RUN install -d /tmp/resolved && cp package.json package-lock.json /tmp/resolved/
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

#### backend: Python, the packages of upstream's lock file, the tokenizers ####
FROM mwaeckerlin/python-build AS backend
ARG TIKTOKEN_ENCODING_NAME
ARG RAG_TOKENIZER_MODEL
ARG LEFT_OUT_PACKAGES
USER root
# ffmpeg converts speech input; pandoc writes the fixtures of the end-to-end test
# rustup, protoc, re2, abseil and pybind11 build the packages without a musl wheel
RUN $PKG_INSTALL ca-certificates ffmpeg pandoc-cli libsndfile-dev tzdata uv rustup protoc protobuf-dev cmake re2-dev abseil-cpp-dev py3-pybind11-dev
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
    TIKTOKEN_CACHE_DIR="/opt/open-webui/models/tiktoken"
COPY --from=source /manifests/python-version /tmp/manifests/python-version
RUN uv venv --python "$(cat /tmp/manifests/python-version)" /opt/open-webui/venv
# tkinter needs Tcl and Tk, which the image does not carry; nothing imports it
RUN rm -f /opt/open-webui/python/*/lib/python*/lib-dynload/_tkinter*.so
# The CPython of uv for aarch64 musl was built with clang and names the clang
# option --rtlib=compiler-rt in its compiler flags; the g++ of Alpine refuses
# it when a package builds from source (google-re2 on arm64), so the flags the
# packages read leave it out. On x86_64 the flags do not contain it.
RUN sed -i 's/ *--rtlib=compiler-rt//g' /opt/open-webui/python/*/lib/python*/_sysconfigdata_*.py \
    && ! grep -q -e '--rtlib=compiler-rt' /opt/open-webui/python/*/lib/python*/_sysconfigdata_*.py
COPY --from=source /src/backend/requirements.lock /tmp/manifests/requirements.lock
COPY bin/lock-without.py /opt/build/lock-without.py
RUN /opt/open-webui/venv/bin/python /opt/build/lock-without.py /tmp/manifests/requirements.lock /tmp/manifests/requirements-musl.lock ${LEFT_OUT_PACKAGES}
# chromadb builds its Rust code from source on musl; a newer rustc than the one
# chroma names in the rust-toolchain.toml of the release in the lock stops on
# the depth of its async functions, so that toolchain builds it
ENV PATH="/root/.cargo/bin:${PATH}"
RUN chroma="$(sed -n 's/^chromadb==\([^ ]*\).*/\1/p' /tmp/manifests/requirements-musl.lock)" \
    && test -n "${chroma}" \
    && toolchain="$(curl -fsSL --retry 10 --retry-all-errors --retry-delay 10 \
         "https://raw.githubusercontent.com/chroma-core/chroma/${chroma}/rust-toolchain.toml" \
         | sed -n 's/^channel *= *"\(.*\)".*/\1/p')" \
    && test -n "${toolchain}" \
    && echo "**** chromadb ${chroma} builds with Rust ${toolchain}" \
    && rustup-init -y --no-modify-path --profile minimal --default-toolchain "${toolchain}"
# uv warns when the lock file pins a yanked release (pypdfium2 5.15.1 at
# v0.13.5); the lock file is upstream's and stays as it is
RUN --mount=type=cache,target=/root/.cache/uv,uid=0,gid=0 \
    uv pip install --no-deps --require-hashes -r /tmp/manifests/requirements-musl.lock
# the packages raised above the lock for a published vulnerability, pinned
# with their hashes as security-overrides.in names them
COPY security-overrides.txt /tmp/manifests/security-overrides.txt
RUN --mount=type=cache,target=/root/.cache/uv,uid=0,gid=0 \
    uv pip install --no-deps --require-hashes -r /tmp/manifests/security-overrides.txt
# every requirement of an installed package is met, except the left-out ones:
# each line of uv is a requirement of a left-out package or one of its summary
# lines, and a failure of uv names at least one left-out requirement
RUN status=0; uv pip check > /tmp/pip-check.txt 2>&1 || status=$?; \
    cat /tmp/pip-check.txt; \
    left_out="requires \`($(echo ${LEFT_OUT_PACKAGES} | tr ' ' '|'))[<>=!~;, \`]"; \
    grep -v -E -e "${left_out}" -e '^(Using Python .* environment at: |Checked [0-9]+ packages? in |Found [0-9]+ incompatibilit|All installed packages are compatible)' /tmp/pip-check.txt > /tmp/pip-problems.txt; \
    if test -s /tmp/pip-problems.txt; then echo "**** requirements not met:"; cat /tmp/pip-problems.txt; exit 1; fi; \
    if test "${status}" -ne 0 && ! grep -q -E "${left_out}" /tmp/pip-check.txt; then echo "**** uv pip check failed with ${status} and named no left-out requirement"; exit 1; fi
# chromadb serves its HTTP API from chromadb/server and chromadb/app.py and
# authorizes it with chromadb/auth/simple_rbac_authz. Open WebUI opens the
# database in its own process and imports none of them, so the image leaves
# them out, and with them the code of the advisories of the chromadb server;
# a release that moves them stops the build here.
RUN chroma="$(echo /opt/open-webui/venv/lib/python*/site-packages/chromadb)" \
    && test -d "${chroma}/server" && test -f "${chroma}/app.py" && test -d "${chroma}/auth/simple_rbac_authz" \
    && rm -rf "${chroma}/server" "${chroma}/app.py" "${chroma}/auth/simple_rbac_authz"
# The tokenizers are part of the image: the container downloads nothing when
# it starts. The public tokenizer needs no token; without one the Hub warns
# about rate limits, which the build does not want as output.
ENV HF_HUB_VERBOSITY="error" \
    HF_HUB_DISABLE_PROGRESS_BARS="1" \
    TRANSFORMERS_VERBOSITY="error"
# The files of the tokenizer come from security-downloads.txt, checked, and
# form the cache of the Hub, which the tokenizer then loads without network.
COPY --from=source /downloads/huggingface.co/ /tmp/huggingface/
COPY bin/tokenizer-cache.py /opt/build/tokenizer-cache.py
RUN /opt/open-webui/venv/bin/python /opt/build/tokenizer-cache.py /tmp/huggingface "${RAG_TOKENIZER_MODEL}" /opt/open-webui/models/embedding \
    && HF_HUB_OFFLINE=1 /opt/open-webui/venv/bin/python -c "\
from transformers import AutoTokenizer; \
AutoTokenizer.from_pretrained('${RAG_TOKENIZER_MODEL}', cache_dir='/opt/open-webui/models/embedding', local_files_only=True)"
# tiktoken checks the SHA-256 it carries for each of its encodings
RUN /opt/open-webui/venv/bin/python -c "import tiktoken; tiktoken.get_encoding('${TIKTOKEN_ENCODING_NAME}')"
# musl gives a thread 128kB of stack, glibc 8MB; the Rust code of chromadb
# overruns 128kB in the worker threads of Open WebUI, so every thread Python
# starts gets PYTHON_THREAD_STACK_SIZE, 8MB by default
COPY bin/thread-stack.pth /opt/build/thread-stack.pth
RUN cp /opt/build/thread-stack.pth /opt/open-webui/venv/lib/python*/site-packages/
COPY --from=source /src/backend /app/backend
COPY --from=source /src/package.json /src/CHANGELOG.md /app/
COPY --from=frontend /app/build /app/build
COPY bin/start.py /opt/open-webui/bin/start.py
COPY bin/open_webui_homes.py bin/open_webui_homes_app.py /opt/open-webui/bin/
COPY bin/collect-runtime.py /opt/build/collect-runtime.py
RUN /opt/open-webui/venv/bin/python -m compileall -q /app/backend /opt/open-webui/bin
# the variables Open WebUI reads: the start takes NAME_FILE as a secret only
# for such a NAME
RUN /opt/open-webui/venv/bin/python /opt/open-webui/bin/start.py --list-variables /app/backend/open_webui /opt/open-webui/variables.txt
# The runtime closure: the shared libraries of every binary below
# /opt/open-webui, ffmpeg with ffprobe for the audio conversion, pandoc, and libsndfile,
# which soundfile opens at import by the name libsndfile.so.
RUN /opt/open-webui/venv/bin/python /opt/build/collect-runtime.py /runtime \
      --scan /opt/open-webui \
      --files /etc/ssl /usr/share/ca-certificates /usr/share/zoneinfo /usr/lib/libsndfile.so \
      --packages ffmpeg pandoc-cli
# the loader of the final file tree finds every library of every ELF file in it
RUN cp -al /runtime /verify \
    && install -d /verify/opt \
    && cp -al /opt/open-webui /verify/opt/open-webui \
    && /opt/open-webui/venv/bin/python /opt/build/collect-runtime.py --verify /verify \
    && rm -rf /verify
RUN install -d -m 1777 /runtime/tmp
RUN install -d /volumes/data

#### open-webui: no shell, no package manager ####
FROM mwaeckerlin/scratch AS open-webui
ARG TIKTOKEN_ENCODING_NAME
ARG RAG_TOKENIZER_MODEL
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
    RAG_EMBEDDING_ENGINE="openai" \
    RAG_EMBEDDING_MODEL="text-embedding-3-small" \
    RAG_TOKENIZER_MODEL="${RAG_TOKENIZER_MODEL}" \
    AUDIO_STT_ENGINE="openai" \
    AUDIO_STT_MODEL="whisper-1" \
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
    TIKTOKEN_ENCODING_NAME="${TIKTOKEN_ENCODING_NAME}" \
    HF_HOME="/opt/open-webui/models/embedding" \
    SENTENCE_TRANSFORMERS_HOME="/opt/open-webui/models/embedding" \
    TIKTOKEN_CACHE_DIR="/opt/open-webui/models/tiktoken"
EXPOSE 8080
VOLUME ["/data"]
# the first start migrates the database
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
# the hash of the files the build copies, which tests/run-all.sh compares
ARG OPEN_WEBUI_SOURCE=""
LABEL org.mwaeckerlin.open-webui.source="${OPEN_WEBUI_SOURCE}"

#### security-lock: the pins of security-overrides.in with their hashes ####
# `npm run lock:security` builds this target and writes its file over
# security-overrides.txt; the image itself never builds it
FROM mwaeckerlin/python-build AS security-lock-compile
USER root
RUN $PKG_INSTALL uv
COPY --from=source /manifests/python-version /tmp/manifests/python-version
COPY security-overrides.in /tmp/manifests/security-overrides.in
RUN uv pip compile --no-deps --generate-hashes --no-annotate \
      --python-version "$(cat /tmp/manifests/python-version)" --python-platform x86_64-unknown-linux-musl \
      --output-file /tmp/manifests/security-overrides.txt /tmp/manifests/security-overrides.in
FROM scratch AS security-lock
COPY --from=security-lock-compile /tmp/manifests/security-overrides.txt /

FROM open-webui
