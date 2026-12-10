# Open WebUI

[mwaeckerlin/open-webui] runs [Open WebUI] with LiteLLM for chat, document embeddings and speech transcription. Ask questions about attached documents, dictate messages and sign in through Authentik.

LiteLLM supplies the models, so the WebUI container needs no local model or internet connection. Its key comes from a Docker secret. The image disables update checks, community sharing and library telemetry; the [offline operation](#offline-operation) section describes the bundled resources and the remaining local startup probe.

![Document answers](doc/screenshots/documents.png)

The native browser capture shows a document question and its sources in the isolated test stack. The demonstration chat model supplies the answer; LiteLLM serves the embeddings used to find the source.

Each build takes the latest release of Open WebUI. The image carries no PyTorch and no local model; it is built on [mwaeckerlin/python-build] with Alpine and musl and ships on [mwaeckerlin/scratch] without a shell or package manager, at 1.87GB instead of the 3.78GB of version 1.0.0 (`docker image inspect` on amd64, 2026-11-30).

All features are listed in [FEATURES.md](FEATURES.md), all tests in [TESTS.md](TESTS.md), the design in [ARCHITECTURE.md](ARCHITECTURE.md).

- [Use](#use) covers chat, document questions and speech input.
- [Administration](#administration) covers installation, configuration, access, upgrades and operation.
- [Development](#development) covers builds and tests.

## Use

A user opens the address of the service. Authentik asks for his login, and Open WebUI signs him in from the headers Authentik adds, without a page of its own. The first user becomes administrator, so the operator signs in first; every later one starts with the role `user`. A user of the role `user` sees a model of LiteLLM only after an administrator granted him access to it, or when the operator sets `BYPASS_MODEL_ACCESS_CONTROL=true`.

### Chat

Choose an available model, enter a message in the chat input and send it. If the model list is empty, an administrator must grant access to a model or enable the deployment's shared model access. Chat history is stored in the service's data volume.

### Documents

Attach the files to the message and wait until their processing indicators finish before sending a question. Open the sources below the answer to inspect the retrieved documents. Plain-text files and PDFs with a text layer work with the image's document readers. Scanned PDFs require the administrator to enable [OCR](#ocr).

### Speech input

Use the microphone control, record the message and confirm the recording. LiteLLM transcribes it into the chat input. Review or edit the text, then send it as a message.

![Speech input](doc/screenshots/speech.png)

The native browser capture shows a transcript produced through LiteLLM in the isolated test stack.

## Administration

### Installation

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

### Configuration

The image sets the variables below; every other setting of Open WebUI is an environment variable as well, listed in the upstream [configuration reference].

| Variable | Default | Description |
| --- | --- | --- |
| `OPENAI_API_BASE_URL` | `http://litellm:4000/v1` | Address of LiteLLM |
| `OPENAI_API_KEY_FILE` | *(empty)* | File with the key of LiteLLM, a Docker secret |
| `ENABLE_OLLAMA_API` | `false` | Ollama stays off; LiteLLM is the only backend |
| `RAG_EMBEDDING_ENGINE` | `openai` | Documents are embedded through the OpenAI API of LiteLLM; upstream's default, the empty local engine, needs PyTorch, which the image leaves out |
| `RAG_EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model LiteLLM offers, see [LiteLLM](#litellm) |
| `RAG_OPENAI_API_BASE_URL` | the value of `OPENAI_API_BASE_URL` | Address for the embeddings, upstream's default |
| `RAG_OPENAI_API_KEY_FILE` | *(empty)*, the key of `OPENAI_API_KEY_FILE` applies | File with another key for the embeddings, a Docker secret |
| `AUDIO_STT_ENGINE` | `openai` | Speech input is transcribed through the OpenAI API of LiteLLM; upstream's default, the empty local engine, needs faster-whisper, which the image leaves out |
| `AUDIO_STT_MODEL` | `whisper-1` | Speech model LiteLLM offers, see [LiteLLM](#litellm) |
| `AUDIO_STT_OPENAI_API_BASE_URL` | the value of `OPENAI_API_BASE_URL` | Address for the speech input, upstream's default |
| `AUDIO_STT_OPENAI_API_KEY_FILE` | *(empty)*, the key of `OPENAI_API_KEY_FILE` applies | File with another key for the speech input, a Docker secret |
| `RAG_TOKENIZER_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Tokenizer of the text splitter «Token (Transformers)», part of the image; the default splitter counts characters |
| `WEBUI_AUTH` | `true` | Every request needs a signed-in user |
| `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` | *(empty)* | Header with the e-mail address of the signed-in user: `X-authentik-email` for Authentik, set in the compose file |
| `WEBUI_AUTH_TRUSTED_NAME_HEADER` | *(empty)* | Header with his name: `X-authentik-name` for Authentik, set in the compose file |
| `ENABLE_SIGNUP` | `false` | The sign-up with a password stays closed; the header still creates every new user |
| `DEFAULT_USER_ROLE` | `user` | Role of a new user; upstream's default `pending` would make every new user wait for an administrator |
| `BYPASS_MODEL_ACCESS_CONTROL` | `false` | `true` shows every model of LiteLLM to every user; with `false` a user of the role `user` sees a model only after an administrator granted him access |
| `ENABLE_PERSISTENT_CONFIG` | `false` | Open WebUI takes its settings from the environment at every start, see [Settings at startup](#settings-at-startup) |
| `WEBUI_SECRET_KEY_FILE` | *(empty)* | File with the key that signs the sessions, a Docker secret; without it the start generates one into `/data/.webui_secret_key` once and reuses it |
| `WEBUI_URL` | *(empty)* | Public address of the service, such as `https://ai.example.com:8092`, for links Open WebUI builds itself |
| `WEBUI_AUTH_SIGNOUT_REDIRECT_URL` | *(empty)* | Page after the sign-out, such as the sign-out of Authentik; without it the page signs the user in again from the header |
| `CORS_ALLOW_ORIGIN` | `*` | Upstream's default, see [Security](#security) |
| `FORWARDED_ALLOW_IPS` | `*` | Addresses whose `X-Forwarded-*` headers uvicorn trusts, see [Security](#security) |
| `UVICORN_WORKERS` | `1` | Number of uvicorn workers |
| `UVICORN_WS_PER_MESSAGE_DEFLATE` | `true` | Compression of the websocket messages |
| `PYTHON_THREAD_STACK_SIZE` | `8388608` | Stack of every thread Python starts, in bytes; musl gives a thread 128kB, and the vector database chromadb stops the process with a segmentation fault on that stack; a value that is no number of at least 32768 stops the start |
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

### LiteLLM

Open WebUI sends three kinds of requests to LiteLLM, all to the address in `OPENAI_API_BASE_URL` and with the key in `OPENAI_API_KEY_FILE`: the chat to `/v1/chat/completions` with the model the user chooses, the documents and the questions about them to `/v1/embeddings` with the model in `RAG_EMBEDDING_MODEL`, and the speech input to `/v1/audio/transcriptions` with the model in `AUDIO_STT_MODEL`. The start gives the embeddings and the speech input the address and the key of the chat; `RAG_OPENAI_API_BASE_URL`, `RAG_OPENAI_API_KEY_FILE`, `AUDIO_STT_OPENAI_API_BASE_URL` and `AUDIO_STT_OPENAI_API_KEY_FILE` name others. LiteLLM therefore offers, beside the chat models, an embedding model under the name `text-embedding-3-small` and a speech model under the name `whisper-1`, or the variables name the models it offers:

```yaml
model_list:
  - model_name: text-embedding-3-small
    litellm_params:
      model: openai/text-embedding-3-small
      api_key: os.environ/OPENAI_API_KEY
    model_info:
      mode: embedding
  - model_name: whisper-1
    litellm_params:
      model: openai/whisper-1
      api_key: os.environ/OPENAI_API_KEY
    model_info:
      mode: audio_transcription
```

A model of another provider, or one served in the cluster, takes the same `model_name` with its own `litellm_params`; the end-to-end test serves all-MiniLM-L6-v2 with llama.cpp and whisper tiny.en with whisper.cpp that way, see [tests/e2e/litellm/config.yaml](tests/e2e/litellm/config.yaml). LiteLLM lists these models in `/v1/models` as well, so they appear in the model list of the chat; an administrator hides them in Admin Panel, Settings, Models.

A request LiteLLM cannot answer ends in a message on the page. An embedding model it does not offer shows the status 400 and the address `<RAG_OPENAI_API_BASE_URL>/embeddings` when a document is attached. A speech model it does not offer shows the answer of LiteLLM, which names the model, when a recording is confirmed. While LiteLLM does not answer, an attached document shows «Cannot connect to host» with its address, a recording shows «Error transcribing chunk: Open WebUI: Server Connection Error», and a message sent shows «Model '' was not found». The log of Open WebUI names the address of LiteLLM for each of them.

### Keys from files

For every variable `NAME_FILE` whose `NAME` is a variable Open WebUI reads, the start reads the file and sets `NAME` for Open WebUI alone; the file variable itself is removed. `docker inspect` and the compose stack show only the path of the key; the key itself stands in the process environment of the server. The build lists the variables Open WebUI reads from its source into `/opt/open-webui/variables.txt` and stops when it cannot. Every other `NAME_FILE` stays as it is: `AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE` or `SSL_CERT_FILE` for the libraries, `LDAP_CA_CERT_FILE` for Open WebUI, which reads it as a path. A variable set both ways stops the start with an error that names it, and so does a file that is missing, empty or no UTF-8 text.

The generated session key is written to a temporary file in `/data` and linked to `.webui_secret_key`, so a second container starting on the same volume reads either nothing or the whole key; an existing key file is limited to its owner, mode 600.

### Settings at startup

Open WebUI writes the key, the address of LiteLLM and every other setting into its database `webui.db` at the first start, and by default the database wins at every later start, so a changed secret or address in the environment would have no effect. The image sets `ENABLE_PERSISTENT_CONFIG=false`: Open WebUI then reads every setting from the environment and writes none into the database, so the key of LiteLLM never lands in the volume, and a changed secret or address takes effect at the next start. A setting changed in the admin panel applies until the container restarts; a setting that should last belongs in the environment.

Upstream's alternative `RESET_CONFIG_ON_START=true` deletes every stored setting at each start and writes the environment into the database again: the key then lies in `webui.db`, and the admin panel changes are lost at the restart all the same.

The same reset of the settings reopened the sign-up with a password after every new start: Open WebUI closes it in memory after the first user, and with `ENABLE_PERSISTENT_CONFIG=false` the start took upstream's `ENABLE_SIGNUP=true` from the environment again, as the end-to-end test measured. The image therefore sets `ENABLE_SIGNUP=false`.

### Volume

- `/data` holds the whole state: the database `webui.db` with users and chats, uploads, the vector database of the knowledge bases, the cache of generated images and audio, and the key `.webui_secret_key` that signs the sessions. Persist it; a new container on the same volume keeps every user, chat and session.

The container runs as `somebody` of [mwaeckerlin/scratch], uid 100, gid 1000, member of the group `shared-access` (gid 500), the same numbers as in version 1.0.0 on `mwaeckerlin/ubuntu-scratch`; the volume must be writable for it. The compose file runs it as `100:1000` with `group_add: ["500"]`, because a numeric user gets no supplementary group of the image (measured: without it the process lacks group 500, so a `/data` owned by `100:500` with group write would not be writable through the group), without any capability, with `no-new-privileges` and with an init process. `docker stack deploy` of Docker Swarm ignores `security_opt`, so in a Swarm stack `no-new-privileges` is not set. The tokenizers lie outside the volume, in `/opt/open-webui/models`, so a volume never hides them.

### OCR

The text of a scanned PDF document lies in its images. Open WebUI reads it through Apache Tika, upstream's content extraction engine `tika`; the image `apache/tika:latest-full` carries Tesseract and exists for amd64 and arm64. [docker-compose.yml](docker-compose.yml) has the service `tika` in the profile `tika`, off by default:

```bash
export COMPOSE_PROFILES=tika CONTENT_EXTRACTION_ENGINE=tika PDF_EXTRACT_IMAGES=true
npm start
```

| Variable | Default | Description |
| --- | --- | --- |
| `CONTENT_EXTRACTION_ENGINE` | *(empty)* | `tika` sends every document that is no plain text to Tika; empty reads them in the container |
| `PDF_EXTRACT_IMAGES` | `false` | `true` has Tika recognise the text in the images of PDF documents |
| `TIKA_SERVER_URL` | `http://tika:9998` | Address of Tika, set in the compose file |
| `TIKA_SERVER_VERSION` | `4` | Version of the Tika API, set in the compose file; `apache/tika:latest-full` is Tika 4.2.0, measured on 2026-11-29 |

With `CONTENT_EXTRACTION_ENGINE=tika`, Tika also reads Office documents, EPUB and ODT, in place of the readers in the container. An administrator switches the engine in Admin Panel, Settings, Documents as well. `PDF_EXTRACT_IMAGES=true` without `CONTENT_EXTRACTION_ENGINE=tika` stops the start with a message that names both variables, because the image holds no local text recognition.

`apache/tika:latest-full` is the one foreign image the compose file runs in production: no image of the family carries Tika, see [CONTRIBUTING.md](CONTRIBUTING.md).

### Local models

The image leaves out PyTorch, sentence-transformers, faster-whisper with ctranslate2, onnxruntime, opencv and the models of version 1.0.0; LiteLLM embeds and transcribes instead. What upstream runs with these packages is therefore not there:

- The local engines of Admin Panel, Settings, Documents and Audio: the empty embedding engine, the local Whisper of the speech input and the text to speech «Transformers»; an administrator who chooses one of them gets an error, and the engine `openai` brings LiteLLM back.
- Reranking with a local model, also ColBERT; `RAG_RERANKING_ENGINE=external` sends the reranking to `RAG_EXTERNAL_RERANKER_URL` instead.
- The local text recognition in the images of PDF documents, RapidOCR on onnxruntime and opencv; neither publishes a package for musl. The text recognition goes through Apache Tika with Tesseract instead, see [OCR](#ocr). The text of a PDF document is read as before.
- The weighting of the leaderboard by topic in Admin Panel, Evaluations: the leaderboard lists the ratings without weighting them by topic, also for a search, because upstream computes that weighting only with the local model `TaylorAI/bge-micro-v2`.
- The Playwright web loader, `WEB_LOADER_ENGINE=playwright`, as in version 1.0.0: it would download its browser at start.

A setting that only the local models served stops the start with a message that names the variable, its value and what to set instead: an empty `RAG_EMBEDDING_ENGINE` or `AUDIO_STT_ENGINE`, and `PDF_EXTRACT_IMAGES=true` without Tika. `AUXILIARY_EMBEDDING_MODEL`, `WHISPER_MODEL` and `WHISPER_MODEL_DIR` have no effect any more; the start names each one still set in a warning. The [Upgrade](#upgrade) lists them.

### Traefik and Authentik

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

### Security

Open WebUI trusts the headers of every request that reaches port 8080. Whoever reaches that port directly sends `X-authentik-email` with the address of the administrator and is signed in as administrator. An administrator can add tools and functions in Python, which Open WebUI runs: that is code execution as uid 100 inside the container, and that code reads the key of LiteLLM from the process environment. The compose file publishes port 8092 on every address of the host; set `BIND_ADDRESS`, or close the port in the firewall, so that only Traefik reaches the service.

Upstream accepts a sign-up with a password while no user exists, whatever `ENABLE_SIGNUP` says, so whoever reaches the port before the first sign-in through Authentik becomes administrator; sign in right after the first start.

`FORWARDED_ALLOW_IPS=*` is upstream's default: uvicorn takes the client address and the scheme from the `X-Forwarded-*` headers of every request. Behind Traefik that is the address Traefik reports; a client that reaches port 8080 directly forges them, and the access log then shows the address and the scheme he invented. Set `FORWARDED_ALLOW_IPS` to the address of Traefik where it is fixed.

`CORS_ALLOW_ORIGIN` is `*` in upstream's `config.py`, and `main.py` passes it to the CORS middleware with `allow_credentials=True`, so a page of any other site may send requests with credentials and read the answers. The cookie `token` is `SameSite=Lax` by upstream's default (`WEBUI_SESSION_COOKIE_SAME_SITE`), so a browser does not send it on such requests, and the token in the local storage of the page stays out of reach of other sites. Set `CORS_ALLOW_ORIGIN` to the public address, such as `https://ai.example.com:8092`, to allow that origin alone.

#### Security workarounds

This section is the register of the workarounds. Each one has a `SECURITY-WORKAROUND:` marker in [security-overrides.in](security-overrides.in) with its advisories, the version, the fixing condition, the condition of its removal and its review date; `tests/docs-contract.sh` turns red once a review date has passed, and `tests/audit.py` (`npm run test:audit`) turns red when `npm audit --omit=dev` of the frontend or OSV for the Python packages of the image finds an advisory that no marker starting with `kept` names; an advisory whose fix a marker raises turns it red as well, as when a pin is lost. The Python packages are pinned with the hashes of every distribution in [security-overrides.txt](security-overrides.txt), which `npm run lock:security` writes from `security-overrides.in`; the build installs them with `--require-hashes` and stops when one no longer fits the others (`uv pip check`). The npm packages stand in [security-overrides.json](security-overrides.json), each at one version, so the lock npm writes carries the integrity of that version; xlsx comes from SheetJS's own address, which names its version. [security-downloads.txt](security-downloads.txt) lists every file the build downloads outside a registry with its SHA-256 or SHA-512, which the build checks: xlsx, and the files of the tokenizer of `RAG_TOKENIZER_MODEL` at one revision of the Hub. tiktoken checks the SHA-256 it carries for its encoding.

The audit does not cover the Alpine packages the image carries, ffmpeg, pandoc and the musl libraries they need, nor the CPython 3.12 for musl that uv installs: neither the image nor `tests/audit.py` keeps a list of their versions that an advisory database could be asked for. The release archive of Open WebUI comes from GitHub over HTTPS without a hash in the repository, because each build takes the latest release. The frontend build runs upstream's `scripts/prepare-pyodide.js`, which fetches the Python packages of the code interpreter in the browser from cdn.jsdelivr.net and PyPI; no hash of this repository checks them either.

| Package | Advisories | In the image | Until |
| --- | --- | --- | --- |
| @sveltejs/kit (frontend build) | GHSA-mw6w-2fmv-pvw3, GHSA-rqp5-r3wg-vg35 | 2.70.4, fixed | upstream asks for 2.70.4 |
| @sveltejs/kit (frontend build) | GHSA-pfhg-q3qv-9q6r, GHSA-27mw-82g8-phjj, GHSA-3r8g-jcqq-3p5j, GHSA-6cf5-gc4q-fm3x | 2.70.4, not fixed: fixed in SvelteKit 3, which needs vite 8 and TypeScript 6; not reachable, the image carries only the client runtime of SvelteKit in the static build, and upstream's source uses no form actions, remote functions or prerendering | upstream moves to SvelteKit 3.1.1 |
| vite (frontend build) | GHSA-4w7w-66w2-5vf9, GHSA-9jrq-w75r-8gcw, GHSA-rq7h-c2jc-7f22, GHSA-fx2h-pf6j-xcff, GHSA-v6wh-96g9-6wx3, GHSA-698v-4r3x-3vcv, GHSA-r825-w8mm-5pxw, GHSA-587h-7wmj-h5pm | 5.4.21, not fixed: fixed in vite 6.4.4, which stops upstream's build; not reachable, the development server of vite never runs, and the image carries no vite and no launch-editor | upstream asks for vite 6.4.4 |
| cookie, cross-spawn, dompurify, esbuild, i18next, katex, sharp, tar, ws (frontend) | GHSA-pxg6-pf52-xh8x, GHSA-ghv9-86vm-4v8m, GHSA-qm7q-q8h9-jg8q, GHSA-hrxw-jjj6-2g2j, GHSA-37g9-w4hg-h9qr, GHSA-25mm-r35j-6hgm, GHSA-67mh-4wv8-2f99, GHSA-6jcc-5g8w-32mx, GHSA-238p-pmpm-9mq7, GHSA-f88m-g3jw-g9cj, GHSA-rgj7-g3m4-5g8c, GHSA-wq5f-xc86-pv6w | fixed versions | upstream or its dependencies ask for them |
| glob under @rollup/plugin-commonjs (frontend) | GHSA-c6wh-w8c3-cv3g | removed: no glob 8 is fixed, and @rollup/plugin-commonjs 28.0.0 or later needs no glob | upstream no longer brings @rollup/plugin-commonjs below 28.0.0 |
| xlsx (frontend) | GHSA-4r6h-8v6p-xvw6, GHSA-5pgg-2g8v-p4x9 | 0.20.3 from cdn.sheetjs.com, fixed | upstream takes xlsx from there |
| chromadb | GHSA-f4j7-r4q5-qw2c, GHSA-36p7-vc44-83pf, GHSA-2wm9-hf6c-p5cr, GHSA-xph7-9rjv-w5fr | 1.5.9, no fixed version; not reachable, server modules not in the image: the build removes `chromadb/server`, `chromadb/app.py` and `chromadb/auth/simple_rbac_authz`, and Open WebUI opens the database in its own process | a fixed chromadb exists |
| filelock | GHSA-567q-5qvw-pf92 and 12 more | 4.3.2, fixed | upstream's lock pins filelock 4.2.1 |
| anthropic, authlib, black, cryptography, fsspec, joserfc, OpenTelemetry, pyarrow, pyjwt, pypdf, transformers | see the markers | fixed versions | upstream's lock pins them |

All markers carry the review date 2026-12-29.

### Upgrade

Every build takes the latest release of Open WebUI at build time, and the published image follows each release within the hourly check of the workflow. Open WebUI migrates its database at the start; back up `/data` before a new image starts. The release in the image is the version that `/api/version` answers.

Version 1.0.1 embeds the documents through LiteLLM instead of the local model all-MiniLM-L6-v2 of version 1.0.0. The users, chats, files and knowledge bases stay on the volume, the uid and gid stay 100 and 1000, but the vectors of the knowledge bases and of the files attached to chats come from the old model, 384 values each, and do not match the model of LiteLLM, 1536 values for `text-embedding-3-small`: until the reindex below, a question finds nothing in them. The upgrade:

1. Back up `/data`.
2. Give LiteLLM the embedding model and the speech model, see [LiteLLM](#litellm).
3. Replace the settings of the local models of version 1.0.0; the start stops for the last two rows and warns for the variables of the second and third row:

   | Setting of 1.0.0 | In 1.0.1 |
   | --- | --- |
   | build argument `RAG_EMBEDDING_MODEL` | gone; LiteLLM offers the embedding model, see [LiteLLM](#litellm) |
   | build argument `AUXILIARY_EMBEDDING_MODEL`, variable `AUXILIARY_EMBEDDING_MODEL` | gone; the leaderboard ranks without a model of its own, see [Local Models](#local-models); remove the variable |
   | build argument `WHISPER_MODEL`, variables `WHISPER_MODEL` and `WHISPER_MODEL_DIR` | gone; `AUDIO_STT_MODEL` names the speech model of LiteLLM, `whisper-1` by default; remove the variables |
   | variable `RAG_EMBEDDING_MODEL` | names the embedding model LiteLLM offers, `text-embedding-3-small` by default; a name such as `sentence-transformers/all-MiniLM-L6-v2` works only when LiteLLM offers a model of that name |
   | variables `RAG_EMBEDDING_ENGINE` and `AUDIO_STT_ENGINE` empty, the local engines | `openai`, the default of the image |
   | variable `PDF_EXTRACT_IMAGES=true` | needs `CONTENT_EXTRACTION_ENGINE=tika`, see [OCR](#ocr) |

4. Start version 1.0.1 on the volume.
5. Embed everything anew through LiteLLM in the running container. Replace the quoted placeholder with its name:

   ```bash
   docker exec '<container>' /opt/open-webui/venv/bin/python /opt/open-webui/bin/start.py --reindex
   ```

   The command takes no e-mail address; with one it stops and says to remove it. It runs as the oldest active administrator account of the Open WebUI database and names that account's e-mail address in its output. It reads that account and every user's files directly from the database, including files hidden from the administrator by `BYPASS_ADMIN_ACCESS_CONTROL=false`. It creates no account and requires no sign-in through a browser, trusted header or password form. A session token signed inside the container authorises its requests for 6h; the token stays in the process and appears in no output. A database without any account, file, memory or knowledge base has nothing to embed, and the command exits with status 0. Without an active administrator it exits with status 1 and names the cause: files, memories or knowledge bases without any account need one sign-in, which makes the first account an administrator; accounts without an administrator need the role `admin` for one account in the table `user` of the database; administrators that are all deactivated need `active` set to true for one of them in the table `auth`.

   The command runs the three actions under Admin Panel, Settings, Documents, «Reindex Knowledge and Memory Vectors», then embeds every file again from its stored text. This includes chat attachments that «Reindex» alone leaves with their old vectors. It checks the knowledge reindex response and the knowledge-search counts, because upstream can return true after a partial failure. After updating the files, it searches each knowledge base containing successfully embedded text for the vectors of those files. Missing collections, missing file vectors and failed searches produce a diagnostic. Each search returns at most 100000 chunks; at that limit the check establishes that the collection has vectors and makes no claim that every file is present.

   The summary counts embedded files, files without text and failed files. A failed file, incomplete knowledge-search result or failed collection check makes the command exit with status 1; a timeout or lost connection also fails it. Correct the reported cause, then repeat the command to embed the files again. The end-to-end test upgrades `mwaeckerlin/open-webui:1.0.0-20261127` to an embedding model with 768 values and includes a role user's chat attachment.

Coming from upstream's image, whose data lies in `/app/backend/data` and whose secret key lies in `/app/backend/.webui_secret_key` outside its volume: copy the content of the old data directory into the volume `/data`, give it to uid 100, and copy the old key into `/data/.webui_secret_key` or every user signs in again. Settings made in the admin panel of the old image are not read any more, because `ENABLE_PERSISTENT_CONFIG=false`; set them in the environment.

### Offline operation

Chat, embeddings and speech input use LiteLLM; OCR additionally requires the optional Tika service. The tokenizer of `sentence-transformers/all-MiniLM-L6-v2` for the text splitter «Token (Transformers)» and the tokenizer `cl100k_base` are part of the image, as are Pyodide and its packages for the code interpreter in the browser, ffmpeg for speech input and pandoc, which writes the EPUB, ODT and DOCX fixtures of the end-to-end test.

The end-to-end test starts the image on a network without internet access, with LiteLLM and its model servers on the same network, signs in, chats, attaches documents and records speech in the page and through the API; it asserts that the page requests nothing from another host and that the log of the container names no failed request to the outside. The one connection attempt at start goes to the Ollama ports 11434 and 12434 on `localhost`, which Open WebUI probes even with `ENABLE_OLLAMA_API=false`, with a timeout of one second.

### Base path

The image serves at the root of its port and not below a path such as `/open-webui`; the cluster gives it a port of its own, 8092. Open WebUI cannot be made to work reliably below a base path; the figures were measured at release v0.13.5:

- The frontend names about 300 root-absolute paths in about 110 files: `goto('/…')` in 167 lines of 76 files, `href="/…"` in 66 lines of 37 files, route paths in template literals in 296 lines of 110 files, plus `location.href`, `history.replaceState`, the path of the Socket.IO connection, the Pyodide worker, the static links of `app.html` and comparisons of `pathname` with root paths. SvelteKit has no base path configured.
- The backend mounts its routes at the root, sets its cookies for `/` and the cookie of the second factor for `/api/v1/auths/mfa`, and stores root-relative URLs such as `/user.png` in the database.
- Upstream refuses the feature: pull request [#12002] with a base path in 89 files was closed unmerged on 2025-03-24 with «This will NOT be added for the foreseeable future», and issue [#34641] from a setup below a prefix was closed as not planned on 2026-11-18.
- The fork `Warfront1/open-webui-rootpath` rewrites the source with regular expressions and needs an update for every release, 14 since v0.11.0; it has no licence, and its v0.13.5 still leaves plain TypeScript modules, a fallback of the sign-in page and the cookie of the second factor outside the prefix.

## Development

```bash
npm test
```

`npm test` builds the current image as `open-webui-test:<owner>`, where `<owner>` is the hash of the checkout path. The build, image check, audit and E2E runner share the checkout's stack lock. They check that private image without retagging the production image. Upgrade checks use the previous release as a reference and retain its image. `OPEN_WEBUI_TAG` still selects the production tag for `npm run build` and `npm start`, with `latest` as the default.

The runner executes the documentation, Compose, ownership, unprivileged-helper, unit, image, dependency-audit and E2E groups. A failed group does not stop later groups. Image-dependent groups require the source fingerprint of the private image to match the current files; a failed build or changed source makes the run fail. [TESTS.md](TESTS.md) describes the group options, cleanup checks and audit report validation. The audit checks the resolved frontend dependencies and the Python distributions installed in the image. `AUDIT_OSV_MAX_PAGES` limits OSV requests per distribution query to 1000 by default; it requires a positive whole number, and reaching the limit with pages still pending fails the audit.

The [E2E stack](tests/e2e) runs without internet access behind LiteLLM, with llama.cpp for embeddings, whisper.cpp for speech and a stand-in for the chat model. It checks sign-in with and without the trusted header, closed sign-up, hidden models for a role user, chat, documents and speech with the key from a file secret, the data volume and container hardening. A new container checks a changed key and service address. Upgrade cases start with data from the previous release and run `start.py --reindex` with an embedding model of different dimensions. They cover trusted-header authentication and OpenID Connect alone. The OpenID Connect-only container disables password sign-in and the login form and has no trusted header.

Chromium checks chat, an answer citing its document, the EPUB, OpenDocument Text, reStructuredText and Word documents and speech input. It also checks the messages for a missing embedding model, failed speech transcription and unavailable LiteLLM. The model servers build for amd64 and arm64. The reusable workflow of [mwaeckerlin/scratch](https://github.com/mwaeckerlin/scratch#publishing-on-docker-hub) publishes the image for `linux/amd64` and `linux/arm64`.

The build arguments:

| Argument | Default | Description |
| --- | --- | --- |
| `FRONTEND_BUILD_HEAP_MB` | `6144` | Heap limit of the frontend build, which upstream sets to 12GB |
| `RAG_TOKENIZER_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Tokenizer of the text splitter «Token (Transformers)», baked into the image; another model needs its files at one revision in `security-downloads.txt` |
| `TIKTOKEN_ENCODING_NAME` | `cl100k_base` | Tokenizer of the text splitter «Token (Tiktoken)» |
| `LEFT_OUT_PACKAGES` | `sentence-transformers faster-whisper onnxruntime accelerate colbert-ai av rapidocr opencv-python-headless playwright` | Packages of upstream's lock file the image leaves out, together with every package the lock lists only for them |

The backend installs upstream's `backend/requirements.lock` with its hashes, without the left-out packages, into the CPython of the version upstream's own image runs, 3.12 at v0.13.5, as uv provides it for musl; Alpine's Python is 3.14, and upstream's `pyproject.toml` asks for 3.11 or 3.12. The packages that publish no wheel for musl build from their source in the build stage: chromadb with Rust and protoc, google-re2 with re2 and abseil, sentencepiece with cmake, oracledb, brotlicffi and google-crc32c.

The frontend builds on [mwaeckerlin/nodejs-build] with Node.js 26, although upstream's `package.json` allows Node.js up to 22: `--force` passes the engine check as upstream's own image does with `npm ci --force`, and the build of v0.13.5 succeeded in 2 minutes 13 seconds with the heap limit of 6GB. The install is `npm install --force`, because the raised packages of `security-overrides.json` change upstream's lock.

`npm run lock:security` builds the target `security-lock` of the Dockerfile, which pins the packages of `security-overrides.in` with the hashes of PyPI for the Python of upstream's image, and writes the result over `security-overrides.txt`.

## Licence

The MIT licence in [LICENSE](LICENSE) covers the files of this repository. Open WebUI itself is under the [Open WebUI licence], which forbids changing its branding for deployments above 50 users in 30 days; the image changes no branding. The tokenizer of all-MiniLM-L6-v2 keeps its licence, Apache-2.0; the models of the end-to-end test keep theirs (all-MiniLM-L6-v2 Apache-2.0, whisper MIT), and the speech sample `tests/e2e/fixtures/jfk.wav` of whisper.cpp is a recording of a public speech of 1961 in the public domain.

[mwaeckerlin/open-webui]: https://hub.docker.com/r/mwaeckerlin/open-webui "get the image from docker hub"
[Open WebUI]: https://github.com/open-webui/open-webui
[configuration reference]: https://docs.openwebui.com/reference/env-configuration
[Open WebUI licence]: https://github.com/open-webui/open-webui/blob/main/LICENSE
[#12002]: https://github.com/open-webui/open-webui/pull/12002
[#34641]: https://github.com/open-webui/open-webui/issues/34641
[mwaeckerlin/python-build]: https://github.com/mwaeckerlin/python-build
[mwaeckerlin/scratch]: https://github.com/mwaeckerlin/scratch
[mwaeckerlin/nodejs-build]: https://github.com/mwaeckerlin/nodejs-build
