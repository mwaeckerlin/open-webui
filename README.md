# Open WebUI Docker Image

[mwaeckerlin/open-webui] runs [Open WebUI], the chat interface for language models, with LiteLLM as its only model backend. Users sign in through the trusted header of Authentik, the key of LiteLLM comes as a Docker secret, and every model the container needs is part of the image, so it starts and chats without internet access and reports nothing to anybody.

Each build takes the latest release of Open WebUI. The image is built on [mwaeckerlin/ubuntu-very-base] and ships on [mwaeckerlin/ubuntu-scratch] without a shell or package manager: PyTorch, onnxruntime and ctranslate2, which the local embedding and speech models need, exist for glibc only, so the Alpine bases of the family cannot carry them.

All features are listed in [FEATURES.md](FEATURES.md), all tests in [TESTS.md](TESTS.md), the design in [ARCHITECTURE.md](ARCHITECTURE.md).

## Usage

A user opens the address of the service. Authentik asks for his login, and Open WebUI signs him in from the headers Authentik adds, without a page of its own. The first user becomes administrator, so the operator signs in first; every later one starts with the role `user`. A user of the role `user` sees a model of LiteLLM only after an administrator granted him access to it, or when the operator sets `BYPASS_MODEL_ACCESS_CONTROL=true`.

## Administration

With Docker Compose, [docker-compose.yml](docker-compose.yml) reads the key of LiteLLM from the environment variable `OPEN_WEBUI_LITELLM_KEY` of the shell that starts it and hands it to the container as the secret file `/run/secrets/open_webui_litellm_key`:

```bash
export OPEN_WEBUI_LITELLM_KEY='<key of LiteLLM>'
npm start
```

In a Docker Swarm, the secret is created once and the stack file names it as external:

```bash
printf '%s' "$OPEN_WEBUI_LITELLM_KEY" | docker secret create open_webui_litellm_key -
```

```yaml
secrets:
  open_webui_litellm_key:
    external: true
```

- **Port:** Open WebUI listens on port 8080 at the root path. The compose file publishes it as port 8092 on every address of the host, or on the address `BIND_ADDRESS` names.
- **Health:** `http://<service>:8080/health`; the image checks it itself.

### Environment Variables

The image sets the variables below; every other setting of Open WebUI is an environment variable as well, listed in the upstream [configuration reference].

| Variable | Default | Description |
| --- | --- | --- |
| `OPENAI_API_BASE_URL` | `http://litellm:4000/v1` | Address of LiteLLM |
| `OPENAI_API_KEY_FILE` | *(empty)* | File with the key of LiteLLM, a Docker secret |
| `ENABLE_OLLAMA_API` | `false` | Ollama stays off; LiteLLM is the only backend |
| `WEBUI_AUTH` | `true` | Every request needs a signed-in user |
| `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` | *(empty)* | Header with the e-mail address of the signed-in user: `X-authentik-email` for Authentik, set in the compose file |
| `WEBUI_AUTH_TRUSTED_NAME_HEADER` | *(empty)* | Header with his name: `X-authentik-name` for Authentik, set in the compose file |
| `ENABLE_SIGNUP` | `false` | The sign-up with a password stays closed; the header still creates every new user |
| `DEFAULT_USER_ROLE` | `user` | Role of a new user; upstream's default `pending` would make every new user wait for an administrator |
| `BYPASS_MODEL_ACCESS_CONTROL` | `false` | `true` shows every model of LiteLLM to every user; with `false` a user of the role `user` sees a model only after an administrator granted him access |
| `ENABLE_PERSISTENT_CONFIG` | `false` | Open WebUI takes its settings from the environment at every start, see [Settings at Start](#settings-at-start) |
| `WEBUI_SECRET_KEY_FILE` | *(empty)* | File with the key that signs the sessions, a Docker secret; without it the start generates one into `/data/.webui_secret_key` once and reuses it |
| `WEBUI_URL` | *(empty)* | Public address of the service, such as `https://ai.example.com:8092`, for links Open WebUI builds itself |
| `WEBUI_AUTH_SIGNOUT_REDIRECT_URL` | *(empty)* | Page after the sign-out, such as the sign-out of Authentik; without it the page signs the user in again from the header |
| `CORS_ALLOW_ORIGIN` | `*` | Upstream's default, see [Security](#security) |
| `FORWARDED_ALLOW_IPS` | `*` | Addresses whose `X-Forwarded-*` headers uvicorn trusts, see [Security](#security) |
| `UVICORN_WORKERS` | `1` | Number of uvicorn workers |
| `UVICORN_WS_PER_MESSAGE_DEFLATE` | `true` | Compression of the websocket messages |
| `DATA_DIR` | `/data` | The volume; fixed |
| `HOME` | `/data` | Home of the user, for the caches of the libraries; fixed |
| `FRONTEND_BUILD_DIR` | `/app/build` | The pages of Open WebUI in the image; fixed |

`ENABLE_PASSWORD_AUTH` stays `true` as upstream sets it: Open WebUI refuses the sign-in through the header when it is `false`.

These variables keep the container offline and silent; each one is read by Open WebUI or by the library named:

| Variable | Default | Effect |
| --- | --- | --- |
| `OFFLINE_MODE` | `true` | Open WebUI downloads no model and asks for no update |
| `RAG_EMBEDDING_MODEL_AUTO_UPDATE` | `false` | no download of a newer embedding model |
| `ENABLE_VERSION_UPDATE_CHECK` | `false` | no request to the releases of GitHub |
| `ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS` | `false` | no `pip install` for tools and functions |
| `ENABLE_COMMUNITY_SHARING` | `false` | no sharing to openwebui.com |
| `SCARF_NO_ANALYTICS`, `DO_NOT_TRACK` | `true` | no analytics of the libraries |
| `ANONYMIZED_TELEMETRY` | `false` | no telemetry of chromadb |
| `HF_HUB_DISABLE_TELEMETRY`, `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE` | `1` | no request of the Hugging Face libraries |

### Keys From Files

For every variable `NAME_FILE` whose `NAME` is a variable Open WebUI reads, the start reads the file and sets `NAME` for Open WebUI alone; the file variable itself is removed. `docker inspect` and the compose stack show only the path of the key; the key itself stands in the process environment of the server. The build lists the variables Open WebUI reads from its source into `/opt/open-webui/variables.txt` and stops when it cannot. Every other `NAME_FILE` stays as it is: `AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE` or `SSL_CERT_FILE` for the libraries, `LDAP_CA_CERT_FILE` for Open WebUI, which reads it as a path. A variable set both ways stops the start with an error that names it, and so does a file that is missing, empty or no UTF-8 text.

The generated session key is written to a temporary file in `/data` and linked to `.webui_secret_key`, so a second container starting on the same volume reads either nothing or the whole key; an existing key file is limited to its owner, mode 600.

### Settings at Start

Open WebUI writes the key, the address of LiteLLM and every other setting into its database `webui.db` at the first start, and by default the database wins at every later start, so a changed secret or address in the environment would have no effect. The image sets `ENABLE_PERSISTENT_CONFIG=false`: Open WebUI then reads every setting from the environment and writes none into the database, so the key of LiteLLM never lands in the volume, and a changed secret or address takes effect at the next start. A setting changed in the admin panel applies until the container restarts; a setting that should last belongs in the environment.

Upstream's alternative `RESET_CONFIG_ON_START=true` deletes every stored setting at each start and writes the environment into the database again: the key then lies in `webui.db`, and the admin panel changes are lost at the restart all the same.

The same reset of the settings reopened the sign-up with a password after every new start: Open WebUI closes it in memory after the first user, and with `ENABLE_PERSISTENT_CONFIG=false` the start took upstream's `ENABLE_SIGNUP=true` from the environment again, as the end-to-end test measured. The image therefore sets `ENABLE_SIGNUP=false`.

### Volume

- `/data` holds the whole state: the database `webui.db` with users and chats, uploads, the vector database of the knowledge bases, the cache of generated images and audio, and the key `.webui_secret_key` that signs the sessions. Persist it; a new container on the same volume keeps every user, chat and session.

The container runs as `somebody` of [mwaeckerlin/ubuntu-scratch], uid 100, gid 1000, member of the group `shared-access` (gid 500); the volume must be writable for it. The compose file runs it as `100:1000` with `group_add: ["500"]`, because a numeric user gets no supplementary group of the image (measured: without it the process lacks group 500, so a `/data` owned by `100:500` with group write would not be writable through the group), without any capability, with `no-new-privileges` and with an init process. `docker stack deploy` of Docker Swarm ignores `security_opt`, so in a Swarm stack `no-new-privileges` is not set. The models lie outside the volume, in `/opt/open-webui/models`, so a volume never hides them.

### Behind Traefik and Authentik

The forwardAuth middleware of Authentik must list both headers in `authResponseHeaders`, so Traefik replaces a header the client sends itself:

```yaml
http:
  middlewares:
    authentik:
      forwardAuth:
        address: http://authentik-server:9000/outpost.goauthentik.io/auth/traefik
        authResponseHeaders:
          - X-authentik-email
          - X-authentik-name
```

Authentik's own example adds `trustForwardHeader: true`; that is only right for a Traefik that no client on the internet reaches directly, because Traefik then passes the `X-Forwarded-*` headers of the client on to Authentik.

A request with a session token and a header that names another user is refused with 401.

## Security

Open WebUI trusts the headers of every request that reaches port 8080. Whoever reaches that port directly sends `X-authentik-email` with the address of the administrator and is signed in as administrator. An administrator can add tools and functions in Python, which Open WebUI runs: that is code execution as uid 100 inside the container, and that code reads the key of LiteLLM from the process environment. The compose file publishes port 8092 on every address of the host; set `BIND_ADDRESS`, or close the port in the firewall, so that only Traefik reaches the service.

Upstream accepts a sign-up with a password while no user exists, whatever `ENABLE_SIGNUP` says, so whoever reaches the port before the first sign-in through Authentik becomes administrator; sign in right after the first start.

`FORWARDED_ALLOW_IPS=*` is upstream's default: uvicorn takes the client address and the scheme from the `X-Forwarded-*` headers of every request. Behind Traefik that is the address Traefik reports; a client that reaches port 8080 directly forges them, and the access log then shows the address and the scheme he invented. Set `FORWARDED_ALLOW_IPS` to the address of Traefik where it is fixed.

`CORS_ALLOW_ORIGIN` is `*` in upstream's `config.py`, and `main.py` passes it to the CORS middleware with `allow_credentials=True`, so a page of any other site may send requests with credentials and read the answers. The cookie `token` is `SameSite=Lax` by upstream's default (`WEBUI_SESSION_COOKIE_SAME_SITE`), so a browser does not send it on such requests, and the token in the local storage of the page stays out of reach of other sites. Set `CORS_ALLOW_ORIGIN` to the public address, such as `https://ai.example.com:8092`, to allow that origin alone.

## Upgrade

Every build takes the latest release of Open WebUI at build time, and the published image follows each release within the hourly check of the workflow. Open WebUI migrates its database at the start; back up `/data` before a new image starts. The release in the image is the version that `/api/version` answers.

Coming from upstream's image, whose data lies in `/app/backend/data` and whose secret key lies in `/app/backend/.webui_secret_key` outside its volume: copy the content of the old data directory into the volume `/data`, give it to uid 100, and copy the old key into `/data/.webui_secret_key` or every user signs in again. Settings made in the admin panel of the old image are not read any more, because `ENABLE_PERSISTENT_CONFIG=false`; set them in the environment.

## Offline Operation

The embedding model `sentence-transformers/all-MiniLM-L6-v2`, the model `TaylorAI/bge-micro-v2` of the leaderboard, the speech model whisper `base` and the tokenizer `cl100k_base` are part of the image, as are Pyodide and its packages for the code interpreter in the browser, ffmpeg for speech input and pandoc for rst, epub and odt documents. The Playwright web loader is removed: it would download its browser at start, so `WEB_LOADER_ENGINE=playwright` does not work in this image.

The end-to-end test starts the image on a network without internet access, signs in, and chats in the page and through the API; it asserts that the page requests nothing from another host and that the log of the container names no failed request to the outside. The one connection attempt at start goes to the Ollama ports 11434 and 12434 on `localhost`, which Open WebUI probes even with `ENABLE_OLLAMA_API=false`, with a timeout of one second.

## Base Path

The image serves at the root of its port and not below a path such as `/open-webui`; the cluster gives it a port of its own, 8092. Open WebUI cannot be made to work reliably below a base path; the figures were measured at release v0.13.5:

- The frontend names about 300 root-absolute paths in about 110 files: `goto('/…')` in 167 lines of 76 files, `href="/…"` in 66 lines of 37 files, route paths in template literals in 296 lines of 110 files, plus `location.href`, `history.replaceState`, the path of the Socket.IO connection, the Pyodide worker, the static links of `app.html` and comparisons of `pathname` with root paths. SvelteKit has no base path configured.
- The backend mounts its routes at the root, sets its cookies for `/` and the cookie of the second factor for `/api/v1/auths/mfa`, and stores root-relative URLs such as `/user.png` in the database.
- Upstream refuses the feature: pull request [#12002] with a base path in 89 files was closed unmerged on 2025-03-24 with «This will NOT be added for the foreseeable future», and issue [#34641] from a setup below a prefix was closed as not planned on 2026-11-18.
- The fork `Warfront1/open-webui-rootpath` rewrites the source with regular expressions and needs an update for every release, 14 since v0.11.0; it has no licence, and its v0.13.5 still leaves plain TypeScript modules, a fallback of the sign-in page and the cookie of the second factor outside the prefix.

## Development

```bash
npm test
```

`npm test` builds the image and runs the docs contract, the compose contract, the unit tests of the start, the image contract, and the end-to-end test in [tests/e2e](tests/e2e), under a compose project named after the path of the checkout: the image on a network without internet access with a stand-in for LiteLLM, the sign-in with and without the header, the closed sign-up, the hidden models of a role user, the chat with the key from the file secret, the data volume, the hardened container, a new container with another key and another address, and the chat in Chromium. The image is published for `linux/amd64` and `linux/arm64` by the reusable workflow of [mwaeckerlin/scratch](https://github.com/mwaeckerlin/scratch#publishing-on-docker-hub).

The build arguments:

| Argument | Default | Description |
| --- | --- | --- |
| `FRONTEND_BUILD_HEAP_MB` | `6144` | Heap limit of the frontend build, which upstream sets to 12GB |
| `RAG_EMBEDDING_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Embedding model baked into the image |
| `AUXILIARY_EMBEDDING_MODEL` | `TaylorAI/bge-micro-v2` | Model of the leaderboard |
| `WHISPER_MODEL` | `base` | Speech model |
| `TIKTOKEN_ENCODING_NAME` | `cl100k_base` | Tokenizer |

The frontend builds on [mwaeckerlin/nodejs-build] with Node.js 26, although upstream's `package.json` allows Node.js up to 22: `npm ci --force` passes the engine check as upstream's own image does, and the build of v0.13.5 succeeded in 2 minutes 13 seconds with the heap limit of 6GB.

## Licence

The MIT licence in [LICENSE](LICENSE) covers the files of this repository. Open WebUI itself is under the [Open WebUI licence], which forbids changing its branding for deployments above 50 users in 30 days; the image changes no branding. The models keep their own licences (all-MiniLM-L6-v2 Apache-2.0, bge-micro-v2 MIT, whisper MIT).

[mwaeckerlin/open-webui]: https://hub.docker.com/r/mwaeckerlin/open-webui "get the image from docker hub"
[Open WebUI]: https://github.com/open-webui/open-webui
[configuration reference]: https://docs.openwebui.com/reference/env-configuration
[Open WebUI licence]: https://github.com/open-webui/open-webui/blob/main/LICENSE
[#12002]: https://github.com/open-webui/open-webui/pull/12002
[#34641]: https://github.com/open-webui/open-webui/issues/34641
[mwaeckerlin/ubuntu-very-base]: https://github.com/mwaeckerlin/ubuntu-very-base
[mwaeckerlin/ubuntu-scratch]: https://github.com/mwaeckerlin/ubuntu-scratch
[mwaeckerlin/nodejs-build]: https://github.com/mwaeckerlin/nodejs-build
