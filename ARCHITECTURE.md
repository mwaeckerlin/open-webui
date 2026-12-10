# Open WebUI architecture

| Entry | Value |
| --- | --- |
| Reader | Operators who deploy the image, developers who change it |
| Subject | The image `mwaeckerlin/open-webui`, its start, its volume and its test stack |
| Basis | `Dockerfile`, `bin/start.py`, `bin/lock-without.py`, `docker-compose.yml`, `tests/`, Open WebUI release v0.13.5, [README.md](README.md), [FEATURES.md](FEATURES.md), [TESTS.md](TESTS.md) |
| Date | 2026-11-29 |

## 1. Introduction and Goals

The image runs Open WebUI for chat, document questions and speech input. Authentik authenticates users; LiteLLM handles chat completion, document embeddings and speech transcription. The optional Apache Tika service extracts text from scanned documents.

### 1.1 Requirements Overview

A user opens the address of the service, Authentik asks for his login, and the chat of Open WebUI appears without a sign-in page of its own; the first user is administrator, every later one has the role `user`. He chooses a model of LiteLLM and chats; a user of the role `user` chats once an administrator granted him the model, or when the stack sets `BYPASS_MODEL_ACCESS_CONTROL=true`. He attaches documents, and the answer names the document it used; he dictates, and the transcript lands in the chat input. Every feature is described in [FEATURES.md](FEATURES.md) (F1 to F17).

![User story](open-webui-user-story.svg)

<details>
<summary>PlantUML source</summary>

```plantuml
@startuml open-webui-user-story
hide empty description
state "Login of Authentik" as login
state "Sign-in page /auth" as auth
state "Chat" as chat
state "Answer" as answer
state "Documents attached" as documents
state "Recording" as recording
[*] --> login : user opens https://<host>:8092/
login --> auth : user signed in, Traefik adds\nX-authentik-email and X-authentik-name
auth --> chat : the page signs in from the headers,\nfirst user admin, later ones user
chat --> answer : user chooses a model of LiteLLM\nand sends a message
answer --> chat : next message
chat --> documents : user attaches documents,\nLiteLLM embeds them
documents --> answer : user asks, the answer\nnames its source
chat --> recording : user presses Voice Input
recording --> chat : user confirms, LiteLLM\ntranscribes into the input
chat --> auth : sign-out, without\nWEBUI_AUTH_SIGNOUT_REDIRECT_URL
@enduml
```

</details>

### 1.2 Quality Goals

| Goal | What it means | Feature |
| --- | --- | --- |
| Secret keys | the key of LiteLLM stands not in the container configuration and not in the database | F3 |
| Configuration from the environment | a changed key or address applies at the next start, to the chat, the embeddings and the speech | F4, F12, F13 |
| Offline | startup, pages, chat, document embeddings and speech work through the configured LiteLLM endpoint without internet access from the WebUI container; scanned documents can use the local Tika service | F7 |
| No privileges, small | uid 100, no shell, no package manager, no PyTorch and no local model | F8 |
| Current | each build takes the latest release of Open WebUI | F10 |

### 1.3 Stakeholders

| Role | Expectation |
| --- | --- |
| User | signs in once at Authentik, chats, attaches documents and dictates |
| Operator | deploys the image with environment variables and secrets, behind Traefik with Authentik, in front of LiteLLM with a chat, an embedding and a speech model |
| Developer | changes the image and its tests, and finds every test in [TESTS.md](TESTS.md) |

## 2. Architecture Constraints

- The build stages come from `mwaeckerlin/very-base`, `mwaeckerlin/nodejs-build` and `mwaeckerlin/python-build`, the runtime from `mwaeckerlin/scratch`, all on Alpine and musl.
- No version of Open WebUI stands in the Dockerfile: the build reads the latest release from the redirect of `github.com/open-webui/open-webui/releases/latest`.
- Python is the version of the base image of upstream's own Dockerfile, 3.12 at v0.13.5, which upstream's `pyproject.toml` allows (3.11 or 3.12); uv provides it for musl, since Alpine ships 3.14.
- The packages come from upstream's `backend/requirements.lock` with its hashes, without the packages of the local models (section 9.6).
- Open WebUI serves at the root of its port; a base path is not built (section 9.1).

## 3. Context and Scope

### 3.1 Business Context

![Context](open-webui-context.svg)

<details>
<summary>PlantUML source</summary>

```plantuml
@startuml open-webui-context
left to right direction
actor "User" as user
rectangle "Traefik with Authentik" as proxy
rectangle "mwaeckerlin/open-webui" as image
rectangle "LiteLLM" as litellm
user --> proxy : HTTPS, port 8092
proxy --> image : HTTP and websocket, port 8080,\nX-authentik-email, X-authentik-name
image --> litellm : OpenAI API with the Bearer key:\n/v1/chat/completions,\n/v1/embeddings,\n/v1/audio/transcriptions
@enduml
```

</details>

### 3.2 Technical Context

| Partner | Interface | Direction |
| --- | --- | --- |
| Traefik with Authentik | HTTP and Socket.IO on port 8080 at the root path; the forwardAuth middleware replaces `X-authentik-email` and `X-authentik-name` | in |
| LiteLLM | `OPENAI_API_BASE_URL`, by default `http://litellm:4000/v1`, with `Authorization: Bearer <key>` from `OPENAI_API_KEY_FILE`: `/v1/models`, `/v1/chat/completions`, `/v1/embeddings` with `RAG_EMBEDDING_MODEL` (`text-embedding-3-small`), `/v1/audio/transcriptions` with `AUDIO_STT_MODEL` (`whisper-1`) | out |
| Apache Tika, optional | `TIKA_SERVER_URL`, by default `http://tika:9998`, API version 4: `PUT /tika/json/md` with the document, when `CONTENT_EXTRACTION_ENGINE=tika`; with `PDF_EXTRACT_IMAGES=true` the header `X-Tika-PDFextractInlineImages: true` | out |
| Docker | the health check `start.py --health`, the volume `/data`, the secrets under `/run/secrets` | in |

## 4. Solution Strategy

- The image runs upstream's backend and frontend unchanged; what differs from upstream's image lies in the Dockerfile, the environment and the start `bin/start.py`, which replaces upstream's `start.sh` and execs uvicorn without a shell.
- Every setting comes from the environment: `ENABLE_PERSISTENT_CONFIG=false` makes Open WebUI read every setting from it at each start and write none into its database.
- Secrets can come from files: the startup program reads `NAME_FILE` into `NAME` where `NAME` is a variable Open WebUI reads; the build lists those variables from the source.
- LiteLLM does all the model work: `RAG_EMBEDDING_ENGINE=openai` and `AUDIO_STT_ENGINE=openai`, and the start gives the embeddings and the speech input the address and the key of the chat. The image carries no PyTorch and no model, only the tokenizers of the text splitters, and every switch of Open WebUI and its libraries that would download or report is off.

## 5. Building Block View

### 5.1 Whitebox Image

![Building blocks](open-webui-building-blocks.svg)

<details>
<summary>PlantUML source</summary>

```plantuml
@startuml open-webui-building-blocks
package "mwaeckerlin" {
  component "bin/start.py" as start
  storage "volume /data" as volume
  folder "/opt/open-webui/models\ntokenizers" as models
}
package "Open WebUI" {
  component "backend open_webui.main:app\non uvicorn" as backend
  component "frontend /app/build" as frontend
}
package "BerriAI" {
  component "LiteLLM" as litellm
}
start -right-> volume : .webui_secret_key
start -down-> backend : exec
backend -up-> volume : webui.db, uploads,\nvector_db, cache
backend -up-> models : tokenizers
backend -right-> frontend : serves
backend -down-> litellm : chat, embeddings,\ntranscriptions
@enduml
```

</details>

| Block | Content |
| --- | --- |
| `bin/start.py` | reads `NAME_FILE` into `NAME` for every `NAME` in `/opt/open-webui/variables.txt`, sets `RAG_OPENAI_API_BASE_URL`, `AUDIO_STT_OPENAI_API_BASE_URL`, `RAG_OPENAI_API_KEY` and `AUDIO_STT_OPENAI_API_KEY` that are not set to `OPENAI_API_BASE_URL` and `OPENAI_API_KEY`, generates `$DATA_DIR/.webui_secret_key` through a temporary file and a hard link or reads it and limits it to mode 600, and execs `python -m uvicorn open_webui.main:app --host 0.0.0.0 --port 8080` with `FORWARDED_ALLOW_IPS`, `UVICORN_WORKERS` and `UVICORN_WS_PER_MESSAGE_DEFLATE` as upstream's `start.sh`; `--health` checks `/health` without a proxy, `--list-variables` writes `variables.txt` at build time and stops the build when the source reads none of `OPENAI_API_BASE_URL`, `OPENAI_API_KEY` and `WEBUI_SECRET_KEY` |
| `bin/lock-without.py` | build stage only: writes upstream's lock file without the packages of `LEFT_OUT_PACKAGES` and without every package its `# via` lines list only for removed ones, and stops the build when a named package is not in the lock |
| `bin/package-overrides.js` | build stage only: writes the npm packages of `security-overrides.json` into upstream's `package.json`, a direct package into its own entry with an override that refers to it, every other one as an override, and leaves a direct package that upstream already raised far enough |
| `bin/collect-runtime.py` | build stage only: collects the shared libraries of every binary below `/opt/open-webui`, of ffmpeg and of pandoc, with the files of the Alpine packages `ffmpeg` and `pandoc-cli`, into the directory the final stage copies |
| `/app/backend` | upstream's backend; `open_webui/static` belongs to `somebody`, because Open WebUI copies the static files of the frontend into it at every start |
| `/app/build` | upstream's frontend in the full variant, with Pyodide and its wheels, without source maps |
| `/opt/open-webui` | CPython for musl, the virtual environment without the left-out packages, the tokenizers in `models`, the start and the list of variables |

### 5.2 Build Stages

| Stage | Base | Result |
| --- | --- | --- |
| `source` | `mwaeckerlin/very-base` | the archive of the latest release tag in `/src`, the Python version of upstream's Dockerfile in `/manifests/python-version` |
| `frontend` | `mwaeckerlin/nodejs-build` | `bin/package-overrides.js` raises the packages of `security-overrides.json` in upstream's `package.json`, `npm install --force` on it, `package-lock.json` and `.npmrc` alone, then `npm run build` with the heap limit `FRONTEND_BUILD_HEAP_MB` |
| `backend` | `mwaeckerlin/python-build` | ffmpeg, pandoc and the compilers from Alpine, the virtual environment, the reduced lock file, its packages, the tokenizers, the runtime closure |
| `open-webui` | `mwaeckerlin/scratch` | the image |

The package caches are BuildKit cache mounts, the one of npm with uid 101 and gid 1001 of `coder`, the one of uv with uid 0 of the root build stage; uv keeps the wheels it built from source there. A release that leaves the lock files unchanged reuses the installed packages.

## 6. Runtime View

### 6.1 Start

The start stops with the variable, its value and what to set instead when a setting cannot work in the image: a local embedding or speech engine, a local embedding model, `PDF_EXTRACT_IMAGES=true` without Tika, a setting of the local models of version 1.0.0, or a `PYTHON_THREAD_STACK_SIZE` that Python refuses. It reads the secrets, gives the embeddings and the speech input the address and the key of the chat, takes the session key from the volume or creates it there with mode 0600, and becomes uvicorn. Open WebUI migrates `webui.db`, copies the static files and asks LiteLLM for its models; the health check turns `healthy` when `/health` answers `{"status": true}`.

### 6.2 Sign-in

The page `/auth` reads `features.auth_trusted_header` from `/api/config` and calls `/api/v1/auths/signin` at once. The backend reads the e-mail from `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` (400 without it), creates a missing user with `DEFAULT_USER_ROLE`, the first one as admin, and answers with a token and the cookie `token`; `ENABLE_SIGNUP` does not apply to this path. Every later request with a token and a header of another e-mail is refused with 401. The sign-up with a password, `/api/v1/auths/signup`, answers 403 once a user exists, because the image sets `ENABLE_SIGNUP=false`; with upstream's default the end-to-end test measured 200 and a new user after every new start, since Open WebUI closes the sign-up after the first user only in memory when `ENABLE_PERSISTENT_CONFIG=false`. Before the first user exists, Open WebUI accepts the sign-up regardless of `ENABLE_SIGNUP`, so the operator signs in first.

### 6.3 Chat

The page sends the message to `/api/chat/completions`; Open WebUI calls `<OPENAI_API_BASE_URL>/chat/completions` with the key and streams the answer back over Socket.IO. Title and follow-up suggestions are further requests to the same backend. Without an answer of LiteLLM, Open WebUI finds no model for a message: a user who signs in while LiteLLM is stopped sees «Model '' was not found», and the log names the address of LiteLLM.

### 6.4 Documents

An attached document goes to `/api/v1/files/`; Open WebUI extracts its text (rst as plain text, epub, odt and msg with its own readers), splits it, and sends the chunks to `<RAG_OPENAI_API_BASE_URL>/embeddings` with `RAG_EMBEDDING_MODEL`, then stores the vectors in the chroma database below `/data/vector_db`. A chat model with tool calling gets the tool `query_chat_files` and calls it with its search; a chat file of up to `RAG_FULL_TEXT_THRESHOLD` characters (50000 by default) then reaches the model whole, without a further call of LiteLLM. Above that, and for a knowledge base, the search embeds the same way, once for every file it searches. The tool takes the nearest chunks of each file and keeps the first `RAG_TOP_K` of them in the order the files were attached, each with its score; the page lists them under the answer. An error of LiteLLM ends the processing of the file with its message, which the page shows. With `CONTENT_EXTRACTION_ENGINE=tika`, Open WebUI sends every document that is no plain text to Tika instead of reading it itself, and with `PDF_EXTRACT_IMAGES=true` Tika recognises the text in the images of PDF documents with Tesseract.

### 6.5 Speech Input

The page records with the microphone and sends the recording to `/api/v1/audio/transcriptions`; Open WebUI converts it with ffmpeg where it has to, sends it to `<AUDIO_STT_OPENAI_API_BASE_URL>/audio/transcriptions` with `AUDIO_STT_MODEL`, and the page writes the text into the chat input. An error of LiteLLM ends in a message on the page.

## 7. Deployment View

The cluster runs the image as one service with the volume `/data`, the secret `open_webui_litellm_key`, the environment and the hardening of [docker-compose.yml](docker-compose.yml) (`user: "100:1000"`, `group_add: ["500"]`, `cap_drop: [ALL]`, `no-new-privileges`, `init: true`), on a network it shares with Traefik and LiteLLM only. Traefik routes the port 8092 of the host to port 8080 of the service, behind the forwardAuth middleware of Authentik with `X-authentik-email` and `X-authentik-name` in `authResponseHeaders`. LiteLLM offers the chat models, `text-embedding-3-small` and `whisper-1`. One uvicorn worker is the default; with `ENABLE_PERSISTENT_CONFIG=false` a change in the admin panel reaches only the worker that took it.

## 8. Cross-cutting Concepts

### 8.1 Settings

The image sets `ENABLE_PERSISTENT_CONFIG=false`. In Open WebUI v0.13.5, `Config.configure(enable_persistent=False)` (`backend/open_webui/config.py`) makes `Config.get`, `get_many`, `get_namespace` and `get_all` return the defaults built from the environment, `Config.upsert` write a change into those defaults in memory only, and `seed_defaults` skip every key; nothing reaches the table `config`. A change in the admin panel thus applies until the next start. `RESET_CONFIG_ON_START=true` (`backend/open_webui/env.py`, `main.py` at start) deletes every row of the table `config` before `seed_registered_defaults` writes the environment into it again; the key then lies in the database.

`config.py` sets `OPENAI_API_KEY` to the empty string and `OPENAI_API_BASE_URL` to `https://api.openai.com/v1` after it read the connections of the chat (lines 347 to 353 at v0.13.5), unless the chat goes to api.openai.com itself; the defaults of `RAG_OPENAI_API_*` and `AUDIO_STT_OPENAI_API_*` take those values. The start therefore sets them from the environment of the chat before Open WebUI reads them.

### 8.2 Offline and Telemetry

| Call of Open WebUI or a library | Switch of the image |
| --- | --- |
| download of a local embedding or speech model | no local engine: `RAG_EMBEDDING_ENGINE=openai`, `AUDIO_STT_ENGINE=openai`; `OFFLINE_MODE=true`, `RAG_EMBEDDING_MODEL_AUTO_UPDATE=false`, `HF_HUB_OFFLINE=1` |
| tokenizers of the text splitters at first use | baked in, `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, `TIKTOKEN_CACHE_DIR` |
| release check at `api.github.com` | `ENABLE_VERSION_UPDATE_CHECK=false`, also implied by `OFFLINE_MODE` |
| `pip install` of tool requirements | `ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS=false` |
| sharing to openwebui.com | `ENABLE_COMMUNITY_SHARING=false` |
| telemetry of chromadb | off in Open WebUI's client, and `ANONYMIZED_TELEMETRY=false` |
| analytics of libraries | `SCARF_NO_ANALYTICS=true`, `DO_NOT_TRACK=true`, `HF_HUB_DISABLE_TELEMETRY=1` |
| Pyodide packages from jsdelivr in the browser | frontend built in the full variant, wheels bundled |
| Playwright browser download | Playwright left out |
| probe of the Ollama ports 11434 and 12434 at start | none; it stays on `localhost` and times out after one second |

### 8.3 Security

- Port 8080 trusts the headers of every request. Whoever reaches it directly sends `X-authentik-email` with the address of the administrator and is signed in as administrator; an administrator adds tools and functions in Python, which Open WebUI runs, so that is code execution as uid 100 in the container and a read of the key of LiteLLM from the process environment. The compose file publishes port 8092 on every address of the host: `BIND_ADDRESS` or the firewall must make sure that only Traefik reaches the service.
- `FORWARDED_ALLOW_IPS=*` lets a client that reaches port 8080 directly forge `X-Forwarded-For` and `X-Forwarded-Proto`; upstream's `CORS_ALLOW_ORIGIN=*` with `allow_credentials=True` lets any site send credentialed requests, against which the `SameSite=Lax` cookie `token` holds; README names both settings.
- The image carries no shell, busybox, perl or package manager; ffmpeg and ffprobe convert speech input and pandoc writes the fixtures of the end-to-end test; all three are executables without a shell.
- chromadb comes without its HTTP server and its role authorization (`chromadb/server`, `chromadb/app.py`, `chromadb/auth/simple_rbac_authz`); Open WebUI opens the database in its own process, and the advisories of chromadb, which have no fixed release, concern that server.
- Every Python package the build installs is checked against a hash: upstream's lock with its hashes, and the raised packages of `security-overrides.txt` with the hashes `npm run lock:security` writes; an archive of `security-downloads.txt` is checked against its SHA-512 in the repository. npm checks the packages of the frontend against the integrity values of the registry in the lock it writes at the build. `tests/audit.py` accepts only the advisories a `SECURITY-WORKAROUND:` marker names.
- `docker inspect` and the stack show only the path of the key of LiteLLM; the key stands in the process environment of the server, under the name of the chat, of the embeddings and of the speech input, which processes of the same uid read.

## 9. Architecture Decisions

### 9.1 Base Path

Open WebUI serves at the root of port 8080; the cluster publishes it as port 8092. A base path such as `/open-webui` is not built, because it cannot be made reliable. Measured at v0.13.5, the frontend names about 300 root-absolute paths in about 110 files (`goto('/…')` in 167 lines of 76 files, `href="/…"` in 66 lines of 37 files, route paths in template literals in 296 lines of 110 files, `location.href`, `history.replaceState`, the Socket.IO path, the Pyodide worker, `app.html`, `pathname` comparisons), SvelteKit has no `kit.paths.base`, the backend mounts every route at the root and sets its cookies for `/`, and the database stores root-relative URLs. Upstream closed the pull request #12002 for a base path unmerged with «This will NOT be added for the foreseeable future» (2025-03-24) and the issue #34641 from a prefixed setup as not planned (2026-11-18). The fork `Warfront1/open-webui-rootpath` rewrites the source with regular expressions, needs an update per release, carries no licence, and still leaves plain TypeScript modules and the cookie of the second factor outside the prefix.

### 9.2 Environment Settings

`ENABLE_PERSISTENT_CONFIG=false` instead of `RESET_CONFIG_ON_START=true`: both apply a changed key or address at the next start and both lose admin panel changes at a restart; only the first keeps the key out of `webui.db`. With upstream's `ENABLE_PERSISTENT_CONFIG=true` in the end-to-end stack, the key stood in `webui.db-wal`, and the new container kept calling the first address with the first key.

### 9.3 Node.js 26

`mwaeckerlin/nodejs-build` carries Node.js 26.13.1, upstream's `package.json` allows up to 22 and its `.npmrc` sets `engine-strict`. `--force`, as upstream's own Dockerfile runs `npm ci --force`, passes the check, and the build of v0.13.5 succeeded in 2 minutes 13 seconds, measured on 2026-11-26, with a heap limit of 6GB instead of upstream's 12GB.

### 9.4 Header Variables

The image leaves `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` and `WEBUI_AUTH_TRUSTED_NAME_HEADER` empty, as upstream does; [docker-compose.yml](docker-compose.yml) sets them. An image started without a proxy in front then keeps its sign-in page instead of signing in whoever sends the header.

### 9.5 Embeddings and Speech

The local embedding model, the leaderboard model and local Whisper required PyTorch, sentence-transformers, faster-whisper, ctranslate2 and onnxruntime. These packages made the image 3.78GB and required glibc; the image without them is 1.87GB. LiteLLM supplies chat, embeddings and transcriptions under one key. Local engines, local reranking and leaderboard topic weighting are unavailable; optional Apache Tika with Tesseract recognises text in PDF images. The README describes those configuration changes.

Version 1.0.0 used vectors with 384 values. Switching to a LiteLLM model with different dimensions requires reindexing the knowledge bases, memories and chat attachments. `start.py --reindex` takes no argument. It reads the accounts and every user's files through the database models and chooses the oldest account, by `created_at`, that has the role `admin` and an active `auth` record. The upstream reindex endpoints require an administrator and cover every user, so the choice changes only whose token authorises the requests, and the oldest one keeps it the same between runs. Without any account and without files, memories or knowledge bases there is nothing to embed and the command exits 0; without an active administrator it exits 1 with the cause. It creates a session token for the chosen administrator with a 6h lifetime, calls the upstream reindex endpoints and updates each file's indexed content. The token uses the account's session stamp and the server's secret key. Each file update uses `/api/v1/files/{id}/data/content/update`, the same endpoint as «Save» for a file's indexed text. Browser sign-in settings do not affect this operation. Reading the database includes files the administrator's API listing hides when `BYPASS_ADMIN_ACCESS_CONTROL=false`.

The command checks the reindex responses and knowledge-search counts, then queries each knowledge collection for the vectors of its successfully embedded text files. Missing vectors and failed queries make it fail. Queries return at most 100000 chunks; a full result establishes collection presence without proving completeness for individual files. File failures remain failures, and the command continues checking the other files and collections.

### 9.6 Alpine and musl

Without PyTorch, onnxruntime and ctranslate2 nothing ties the backend to glibc. `bin/lock-without.py` removes them from upstream's lock file, with `av`, `accelerate`, `colbert-ai`, `rapidocr`, `opencv-python-headless` and `playwright`, with every package the lock lists only for them; opencv and onnxruntime publish neither a wheel for musl nor a source archive, and Open WebUI imports `av` only through faster-whisper. Of the rest, measured on PyPI for v0.13.5 on CPython 3.12, chromadb, google-re2, sentencepiece, oracledb, brotlicffi and google-crc32c publish no wheel for musl and build from source. Alpine's Python 3.14 lies outside upstream's `requires-python`, so the virtual environment takes the CPython 3.12 for musl that uv installs, and `mwaeckerlin/python` serves as the pattern of the runtime closure, not as the base. musl gives a thread 128kB of stack where glibc gives 8MB; a chromadb query in a worker thread of Open WebUI ended the process with a segmentation fault on that stack, so `bin/thread-stack.pth` sets the stack of every thread Python starts to `PYTHON_THREAD_STACK_SIZE`, 8MB by default. The CPython of uv for aarch64 musl names the clang option `--rtlib=compiler-rt` in its compiler flags, which the g++ of Alpine refuses; the build removes it from the flags the packages read, so google-re2 compiles on arm64.

## 10. Quality Requirements

| Scenario | Measure | Test |
| --- | --- | --- |
| The container starts on a network without internet access | state `healthy`, page served, chat answered | `tests/run-e2e.sh` |
| A user signs in through the header | token, role, no sign-in without the header | `tests/e2e/check_open_webui.py`, `tests/e2e/browser/test_chat.py` |
| The key changes | the next start sends the new key to the new address, for the chat, the embeddings and the speech | `tests/e2e/check_open_webui.py` › restarted |
| A document answers a question | the answer cites the nearest document, embedded by LiteLLM | `tests/e2e/browser/test_documents.py` |
| LiteLLM fails | a message on the page, the page keeps working | `tests/e2e/browser/test_errors.py` |
| An attacker gets code execution | no shell, no package manager, uid 100 | `tests/image-contract.sh` |

## 11. Risks and Technical Debt

- 11.1 A new release can change the build: the build stops when a check fails (the source layout, the heap flag of the build script, the Python version of upstream's Dockerfile, a left-out package the lock no longer lists, a package without a wheel for musl that does not build, a generated list of variables without `OPENAI_API_BASE_URL`, `OPENAI_API_KEY` or `WEBUI_SECRET_KEY`), and the pipeline runs the whole test suite before it publishes.
- 11.2 A library may load a shared library with `ctypes` instead of linking it; the runtime closure follows only what `ldd` shows, so such a library is missing until a test reaches its feature.
- 11.3 With `BYPASS_MODEL_ACCESS_CONTROL=false`, upstream's default and the image's, a user of the role `user` sees no model until an administrator grants it; the stack of the cluster decides the switch.
- 11.4 A new release that starts to import a left-out package at the start fails the start; the end-to-end test catches it before the image is published.
- 11.5 On the internal network of the end-to-end stack, the lookup of the name of a stopped LiteLLM failed after 5 seconds on musl («Try again») and within 0.1 seconds on the glibc of 1.0.0 («Temporary failure in name resolution»), measured on 2026-11-30; 5 seconds is the default timeout of the musl resolver. The model list of the page arrives that much later, and a message sent before it arrives is dropped without a message, by upstream's page in both releases.

## 12. Glossary

| Term | Meaning |
| --- | --- |
| Trusted header | a request header that the reverse proxy sets after its own login, and Open WebUI takes as the identity of the user |
| forwardAuth | the Traefik middleware that asks Authentik before it forwards a request |
| LiteLLM | the OpenAI-compatible proxy in front of the language, embedding and speech models of the cluster |
| Runtime closure | the shared libraries and data files the final stage copies from the build stage |
| Reindex | the action of Admin Panel, Settings, Documents that embeds every knowledge base, the knowledge search and the memories anew with the current embedding model |
