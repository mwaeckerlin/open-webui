# Architecture of the Open WebUI Image

| Entry | Value |
| --- | --- |
| Reader | Operators who deploy the image, developers who change it |
| Subject | The image `mwaeckerlin/open-webui`, its start, its volume and its test stack |
| Basis | `Dockerfile`, `bin/start.py`, `docker-compose.yml`, `tests/`, Open WebUI release v0.13.5, [README.md](README.md), [FEATURES.md](FEATURES.md), [TESTS.md](TESTS.md) |
| Date | 2026-11-26 |

## 1. Introduction and Goals

The image runs Open WebUI as the chat interface of a coder cluster: Authentik signs the users in, LiteLLM answers every model request, and the container needs nothing from the internet.

### 1.1 Requirements Overview

A user opens the address of the service, Authentik asks for his login, and the chat of Open WebUI appears without a sign-in page of its own; the first user is administrator, every later one has the role `user`. He chooses a model of LiteLLM and chats; a user of the role `user` chats once an administrator granted him the model, or when the stack sets `BYPASS_MODEL_ACCESS_CONTROL=true`. Every feature is described in [FEATURES.md](FEATURES.md) (F1 to F11).

![open-webui user story](open-webui-user-story.svg)

<details>
<summary>PlantUML source</summary>

```plantuml
@startuml open-webui-user-story
hide empty description
state "Login of Authentik" as login
state "Sign-in page /auth" as auth
state "Chat" as chat
state "Answer" as answer
[*] --> login : user opens https://<host>:8092/
login --> auth : user signed in, Traefik adds\nX-authentik-email and X-authentik-name
auth --> chat : the page signs in from the headers,\nfirst user admin, later ones user
chat --> answer : user chooses a model of LiteLLM\nand sends a message
answer --> chat : next message
chat --> auth : sign-out, without\nWEBUI_AUTH_SIGNOUT_REDIRECT_URL
@enduml
```

</details>

### 1.2 Quality Goals

| Goal | What it means | Feature |
| --- | --- | --- |
| Secret keys | the key of LiteLLM stands not in the container configuration and not in the database | F3 |
| Configuration from the environment | a changed key or address applies at the next start | F4 |
| Offline | start, page and chat work without internet access, nothing reports to a third party | F7 |
| No privileges | uid 100, no shell, no package manager | F8 |
| Current | each build takes the latest release of Open WebUI | F10 |

### 1.3 Stakeholders

| Role | Expectation |
| --- | --- |
| User | signs in once at Authentik and chats |
| Operator | deploys the image with environment variables and secrets, behind Traefik with Authentik |
| Developer | changes the image and its tests, and finds every test in [TESTS.md](TESTS.md) |

## 2. Architecture Constraints

- The build stages come from `mwaeckerlin/ubuntu-very-base` and `mwaeckerlin/nodejs-build`, the runtime from `mwaeckerlin/ubuntu-scratch`; the Alpine bases cannot carry the glibc wheels of PyTorch, onnxruntime and ctranslate2.
- No version of Open WebUI stands in the Dockerfile: the build reads the latest release from the redirect of `github.com/open-webui/open-webui/releases/latest`.
- Python is the CPython 3.12 that uv manages, since upstream's `pyproject.toml` asks for 3.11 or 3.12 and Ubuntu ships another one.
- The packages come from upstream's `backend/requirements.lock` with its hashes, PyTorch for the CPU from the PyTorch index with the constraint of upstream's Dockerfile.
- Open WebUI serves at the root of its port; a base path is not built (section 9.1).

## 3. Context and Scope

### 3.1 Business Context

![open-webui context](open-webui-context.svg)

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
image --> litellm : OpenAI API, /v1/models,\n/v1/chat/completions, Bearer key
@enduml
```

</details>

### 3.2 Technical Context

| Partner | Interface | Direction |
| --- | --- | --- |
| Traefik with Authentik | HTTP and Socket.IO on port 8080 at the root path; the forwardAuth middleware replaces `X-authentik-email` and `X-authentik-name` | in |
| LiteLLM | `OPENAI_API_BASE_URL`, by default `http://litellm:4000/v1`, with `Authorization: Bearer <key>` from `OPENAI_API_KEY_FILE` | out |
| Docker | the health check `start.py --health`, the volume `/data`, the secrets under `/run/secrets` | in |

## 4. Solution Strategy

- The image runs upstream's backend and frontend unchanged; what differs from upstream's image lies in the Dockerfile, the environment and the start `bin/start.py`, which replaces upstream's `start.sh` and execs uvicorn without a shell.
- Every setting comes from the environment: `ENABLE_PERSISTENT_CONFIG=false` makes Open WebUI read every setting from it at each start and write none into its database.
- Every secret comes from a file: the start reads `NAME_FILE` into `NAME` where `NAME` is a variable Open WebUI reads; the build lists those variables from the source.
- The models are downloaded at build time into `/opt/open-webui/models`, outside the volume, and every switch of Open WebUI and its libraries that would download or report is off.

## 5. Building Block View

### 5.1 Whitebox Image

![open-webui building blocks](open-webui-building-blocks.svg)

<details>
<summary>PlantUML source</summary>

```plantuml
@startuml open-webui-building-blocks
package "mwaeckerlin" {
  component "bin/start.py" as start
  storage "volume /data" as volume
  folder "/opt/open-webui/models" as models
}
package "Open WebUI" {
  component "backend open_webui.main:app\non uvicorn" as backend
  component "frontend /app/build" as frontend
}
start -right-> volume : .webui_secret_key
start -down-> backend : exec
backend -up-> volume : webui.db, uploads,\nvector_db, cache
backend -up-> models : models
backend -right-> frontend : serves
@enduml
```

</details>

| Block | Content |
| --- | --- |
| `bin/start.py` | reads `NAME_FILE` into `NAME` for every `NAME` in `/opt/open-webui/variables.txt`, generates `$DATA_DIR/.webui_secret_key` through a temporary file and a hard link or reads it and limits it to mode 600, and execs `python -m uvicorn open_webui.main:app --host 0.0.0.0 --port 8080` with `FORWARDED_ALLOW_IPS`, `UVICORN_WORKERS` and `UVICORN_WS_PER_MESSAGE_DEFLATE` as upstream's `start.sh`; `--health` checks `/health` without a proxy, `--list-variables` writes `variables.txt` at build time and stops the build when the source reads none of `OPENAI_API_BASE_URL`, `OPENAI_API_KEY` and `WEBUI_SECRET_KEY` |
| `bin/collect-runtime.py` | build stage only: collects the shared libraries of every binary below `/opt/open-webui`, of ffmpeg and of pandoc into the directory the final stage copies |
| `/app/backend` | upstream's backend; `open_webui/static` belongs to `somebody`, because Open WebUI copies the static files of the frontend into it at every start |
| `/app/build` | upstream's frontend in the full variant, with Pyodide and its wheels, without source maps |
| `/opt/open-webui` | CPython, the virtual environment without Playwright and so without its web loader, the models, the start and the list of variables |

### 5.2 Build Stages

| Stage | Base | Result |
| --- | --- | --- |
| `source` | `mwaeckerlin/ubuntu-very-base` | the archive of the latest release tag in `/src`, the PyTorch requirement of upstream's Dockerfile in `/manifests/torch.txt` |
| `frontend` | `mwaeckerlin/nodejs-build` | `npm ci --force` on `package.json`, `package-lock.json` and `.npmrc` alone, then `npm run build` with the heap limit `FRONTEND_BUILD_HEAP_MB` |
| `backend` | `mwaeckerlin/ubuntu-very-base` | the virtual environment, PyTorch on `torch.txt` alone, the lock file on `requirements.lock` alone, the models, the runtime closure |
| `open-webui` | `mwaeckerlin/ubuntu-scratch` | the image |

The package caches are BuildKit cache mounts, the one of npm with uid 101 and gid 1001 of `coder`, the one of uv with uid 0 of the root build stage. A release that leaves the lock files unchanged reuses the installed packages.

## 6. Runtime View

### 6.1 Start

The start reads the secrets, takes the session key from the volume or creates it there with mode 0600, and becomes uvicorn. Open WebUI migrates `webui.db`, copies the static files, loads the embedding model from `/opt/open-webui/models` and asks LiteLLM for its models; the health check turns `healthy` when `/health` answers `{"status": true}`.

### 6.2 Sign-in

The page `/auth` reads `features.auth_trusted_header` from `/api/config` and calls `/api/v1/auths/signin` at once. The backend reads the e-mail from `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` (400 without it), creates a missing user with `DEFAULT_USER_ROLE`, the first one as admin, and answers with a token and the cookie `token`; `ENABLE_SIGNUP` does not apply to this path. Every later request with a token and a header of another e-mail is refused with 401. The sign-up with a password, `/api/v1/auths/signup`, answers 403 once a user exists, because the image sets `ENABLE_SIGNUP=false`; with upstream's default the end-to-end test measured 200 and a new user after every new start, since Open WebUI closes the sign-up after the first user only in memory when `ENABLE_PERSISTENT_CONFIG=false`. Before the first user exists, Open WebUI accepts the sign-up regardless of `ENABLE_SIGNUP`, so the operator signs in first.

### 6.3 Chat

The page sends the message to `/api/chat/completions`; Open WebUI calls `<OPENAI_API_BASE_URL>/chat/completions` with the key and streams the answer back over Socket.IO. Title and follow-up suggestions are further requests to the same backend.

## 7. Deployment View

The cluster runs the image as one service with the volume `/data`, the secret `open_webui_litellm_key`, the environment and the hardening of [docker-compose.yml](docker-compose.yml) (`user: "100:1000"`, `group_add: ["500"]`, `cap_drop: [ALL]`, `no-new-privileges`, `init: true`), on a network it shares with Traefik and LiteLLM only. Traefik routes the port 8092 of the host to port 8080 of the service, behind the forwardAuth middleware of Authentik with `X-authentik-email` and `X-authentik-name` in `authResponseHeaders`. One uvicorn worker is the default; with `ENABLE_PERSISTENT_CONFIG=false` a change in the admin panel reaches only the worker that took it.

## 8. Cross-cutting Concepts

### 8.1 Settings

The image sets `ENABLE_PERSISTENT_CONFIG=false`. In Open WebUI v0.13.5, `Config.configure(enable_persistent=False)` (`backend/open_webui/config.py`) makes `Config.get`, `get_many`, `get_namespace` and `get_all` return the defaults built from the environment, `Config.upsert` write a change into those defaults in memory only, and `seed_defaults` skip every key; nothing reaches the table `config`. A change in the admin panel thus applies until the next start. `RESET_CONFIG_ON_START=true` (`backend/open_webui/env.py`, `main.py` at start) deletes every row of the table `config` before `seed_registered_defaults` writes the environment into it again; the key then lies in the database.

### 8.2 Offline and Telemetry

| Call of Open WebUI or a library | Switch of the image |
| --- | --- |
| download of the embedding model at start | model baked in, `OFFLINE_MODE=true`, `RAG_EMBEDDING_MODEL_AUTO_UPDATE=false`, `HF_HUB_OFFLINE=1` |
| model of the leaderboard, whisper, tiktoken at first use | baked in, `HF_HUB_OFFLINE=1`, `TIKTOKEN_CACHE_DIR` |
| release check at `api.github.com` | `ENABLE_VERSION_UPDATE_CHECK=false`, also implied by `OFFLINE_MODE` |
| `pip install` of tool requirements | `ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS=false` |
| sharing to openwebui.com | `ENABLE_COMMUNITY_SHARING=false` |
| telemetry of chromadb | off in Open WebUI's client, and `ANONYMIZED_TELEMETRY=false` |
| analytics of libraries | `SCARF_NO_ANALYTICS=true`, `DO_NOT_TRACK=true`, `HF_HUB_DISABLE_TELEMETRY=1` |
| Pyodide packages from jsdelivr in the browser | frontend built in the full variant, wheels bundled |
| Playwright browser download | Playwright removed |
| probe of the Ollama ports 11434 and 12434 at start | none; it stays on `localhost` and times out after one second |

### 8.3 Security

- Port 8080 trusts the headers of every request. Whoever reaches it directly sends `X-authentik-email` with the address of the administrator and is signed in as administrator; an administrator adds tools and functions in Python, which Open WebUI runs, so that is code execution as uid 100 in the container and a read of the key of LiteLLM from the process environment. The compose file publishes port 8092 on every address of the host: `BIND_ADDRESS` or the firewall must make sure that only Traefik reaches the service.
- `FORWARDED_ALLOW_IPS=*` lets a client that reaches port 8080 directly forge `X-Forwarded-For` and `X-Forwarded-Proto`; upstream's `CORS_ALLOW_ORIGIN=*` with `allow_credentials=True` lets any site send credentialed requests, against which the `SameSite=Lax` cookie `token` holds; README names both settings.
- The image carries no shell, busybox, perl or package manager; ffmpeg, ffprobe and pandoc are executables without a shell.
- `docker inspect` and the stack show only the path of the key of LiteLLM; the key stands in the process environment of the server, which processes of the same uid read.

## 9. Architecture Decisions

### 9.1 No Base Path

Open WebUI serves at the root of port 8080; the cluster publishes it as port 8092. A base path such as `/open-webui` is not built, because it cannot be made reliable. Measured at v0.13.5, the frontend names about 300 root-absolute paths in about 110 files (`goto('/…')` in 167 lines of 76 files, `href="/…"` in 66 lines of 37 files, route paths in template literals in 296 lines of 110 files, `location.href`, `history.replaceState`, the Socket.IO path, the Pyodide worker, `app.html`, `pathname` comparisons), SvelteKit has no `kit.paths.base`, the backend mounts every route at the root and sets its cookies for `/`, and the database stores root-relative URLs. Upstream closed the pull request #12002 for a base path unmerged with «This will NOT be added for the foreseeable future» (2025-03-24) and the issue #34641 from a prefixed setup as not planned (2026-11-18). The fork `Warfront1/open-webui-rootpath` rewrites the source with regular expressions, needs an update per release, carries no licence, and still leaves plain TypeScript modules and the cookie of the second factor outside the prefix.

### 9.2 Settings From the Environment

`ENABLE_PERSISTENT_CONFIG=false` instead of `RESET_CONFIG_ON_START=true`: both apply a changed key or address at the next start and both lose admin panel changes at a restart; only the first keeps the key out of `webui.db`. With upstream's `ENABLE_PERSISTENT_CONFIG=true` in the end-to-end stack, the key stood in `webui.db-wal`, and the new container kept calling the first address with the first key.

### 9.3 Frontend on Node.js 26

`mwaeckerlin/nodejs-build` carries Node.js 26.13.1, upstream's `package.json` allows up to 22 and its `.npmrc` sets `engine-strict`. `npm ci --force`, as upstream's own Dockerfile runs it, passes the check, and the build of v0.13.5 succeeded in 2 minutes 13 seconds, measured on 2026-11-26, with a heap limit of 6GB instead of upstream's 12GB.

### 9.4 Header Variables in the Compose File

The image leaves `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` and `WEBUI_AUTH_TRUSTED_NAME_HEADER` empty, as upstream does; [docker-compose.yml](docker-compose.yml) sets them. An image started without a proxy in front then keeps its sign-in page instead of signing in whoever sends the header.

## 10. Quality Requirements

| Scenario | Measure | Test |
| --- | --- | --- |
| The container starts on a network without internet access | state `healthy`, page served, chat answered | `tests/run-e2e.sh` |
| A user signs in through the header | token, role, no sign-in without the header | `tests/e2e/check_open_webui.py`, `tests/e2e/browser/test_chat.py` |
| The key changes | the next start sends the new key | `tests/e2e/check_open_webui.py` › restarted |
| An attacker gets code execution | no shell, no package manager, uid 100 | `tests/image-contract.sh` |

## 11. Risks and Technical Debt

- 11.1 A new release can change the build: the build stops when a check fails (the source layout, the heap flag of the build script, the PyTorch line of upstream's Dockerfile, a generated list of variables without `OPENAI_API_BASE_URL`, `OPENAI_API_KEY` or `WEBUI_SECRET_KEY`), and the pipeline runs the whole test suite before it publishes.
- 11.2 A library may load a shared library with `ctypes` instead of linking it; the runtime closure follows only what `ldd` shows, so such a library is missing until a test reaches its feature.
- 11.3 With `BYPASS_MODEL_ACCESS_CONTROL=false`, upstream's default and the image's, a user of the role `user` sees no model until an administrator grants it; the stack of the cluster decides the switch.

## 12. Glossary

| Term | Meaning |
| --- | --- |
| Trusted header | a request header that the reverse proxy sets after its own login, and Open WebUI takes as the identity of the user |
| forwardAuth | the Traefik middleware that asks Authentik before it forwards a request |
| LiteLLM | the OpenAI-compatible proxy in front of the language models of the cluster |
| Runtime closure | the shared libraries and data files the final stage copies from the build stage |
