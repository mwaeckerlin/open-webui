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

Attach the files to the message and wait until their processing indicators finish before sending a question. Open the sources below the answer to inspect the retrieved documents. Plain-text files and PDFs with a text layer work with the image's document readers. Scanned PDFs require the administrator to enable [OCR](#ocr). Where the operator switched on the [per-user homes](#per-user-homes), the attached files and the files Open WebUI generates land in the folder `ai/open-webui` of the user's home, which the file servers show him as well, and no other user reaches them, administrators included. What a user sends to a model, a document he has embedded, a recording he has transcribed and a text he has spoken reach the provider an administrator connects in the Admin Panel, see [Limitations](#per-user-homes).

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
| `BYPASS_MODEL_ACCESS_CONTROL` | `false` | `true` shows every model of LiteLLM to every user, and every model of the workspace of every user as well; with `false` a user of the role `user` sees a model only after an administrator granted him access |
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

### Per-user homes

With `OPEN_WEBUI_HOMES`, every file a user uploads and every file Open WebUI generates for him and stores as a file, such as a generated image, lands in `<OPEN_WEBUI_HOMES>/<user>/<OPEN_WEBUI_HOME_SUBDIR>`, the home the file servers show him as well. `<user>` is the value of the claim that `OAUTH_SUB_CLAIM` names, `preferred_username` for the user name of Authentik; Open WebUI stores it with the account at the sign-in through OpenID Connect. A user changes the name of his profile, never this value. Without `OPEN_WEBUI_HOMES` the image behaves as before, with every file in `/data`.

```yaml
services:
  open-webui:
    user: "100:500"
    secrets:
      - open_webui_oidc_secret
    environment:
      OPEN_WEBUI_HOMES: /home
      ENABLE_PASSWORD_AUTH: "false"
      OAUTH_SUB_CLAIM: preferred_username
      OAUTH_USERNAME_CLAIM: preferred_username
      OAUTH_MERGE_ACCOUNTS_BY_EMAIL: "true"
      ENABLE_OAUTH_SIGNUP: "true"
      OAUTH_CLIENT_ID: open-webui
      OAUTH_CLIENT_SECRET_FILE: /run/secrets/open_webui_oidc_secret
      OAUTH_CODE_CHALLENGE_METHOD: S256
      OPENID_PROVIDER_URL: https://<authentik>/application/o/<application>/.well-known/openid-configuration
      OPENID_REDIRECT_URI: https://<address of Open WebUI>/oauth/oidc/login/callback
    volumes:
      - data:/data
      - /srv/ceph/home:/home
```

| Variable | Default | Description |
| --- | --- | --- |
| `OPEN_WEBUI_HOMES` | *(empty)* | Absolute path the homes are mounted at, such as `/home`; empty keeps every file in `/data`. Below `/home` the image holds only the empty folders `somebody` and `coder` of the accounts of its base image, which a mount on `/home` hides; Open WebUI reads and writes nothing there, because `HOME` is `/data` and the models and their caches lie below `/opt/open-webui/models` |
| `OPEN_WEBUI_HOME_SUBDIR` | `ai/open-webui` | Folder below each home for the files of Open WebUI: a relative path whose every part is a letter or digit followed by letters, digits and `. _ @ + -` |
| `OPEN_WEBUI_UMASK` | *(empty)*, `0007` with `OPEN_WEBUI_HOMES` | umask of the server, an octal mask of at most `0777`; `0007` leaves every new file and folder readable and writable for its group and closed to others; it applies without the homes as well |
| `OAUTH_SUB_CLAIM` | *(empty)*, required with `OPEN_WEBUI_HOMES` | Upstream's variable: the claim that names the account and, with the homes, the home; `preferred_username` for Authentik |
| `ENABLE_ADMIN_CHAT_ACCESS` | upstream's `true`, `false` with `OPEN_WEBUI_HOMES` | Upstream's variable: an administrator reads the chats of every user; with the homes, `true` stops the start unless `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true` |
| `ENABLE_ADMIN_EXPORT` | upstream's `true`, `false` with `OPEN_WEBUI_HOMES` | Upstream's variable: an administrator exports the database and the chats of every user; with the homes, `true` stops the start unless `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true` |
| `BYPASS_ADMIN_ACCESS_CONTROL` | upstream's `true`, `false` with `OPEN_WEBUI_HOMES` | Upstream's variable: an administrator lists the files, knowledge bases and models of every user; with the homes, `true` stops the start unless `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true` |
| `WEBHOOK_URL` | upstream's *(empty)* | Upstream's variable: Open WebUI stores it as a webhook without `targets`, which receives every event of every user, the answers of their chats and their memories among them; with the homes, a value stops the start unless `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true` |
| `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS` | `false` | `true` lets the three variables above be `true` and `WEBHOOK_URL` be set with the homes, and a stored webhook receives the events upstream sends it, those of other users included; the routes of the webhooks still accept only the administrator's own account as `targets`, see the trade-offs below |
| `BYPASS_MODEL_ACCESS_CONTROL` | upstream's `false`, always `false` with `OPEN_WEBUI_HOMES` | Upstream's variable: `true` lets every user chat with every model, the models of the workspace of other users with their system prompt and knowledge included. With the homes, Open WebUI sets it to `false`, and the start prints a warning when it is `true`. Every user, administrators included, lists and chats with every model of the connections that has no record; a model with a record follows its access grants |
| `ENABLE_PASSWORD_AUTH` | upstream's `true` | Upstream's variable: with the homes the start stops unless it is `false` or `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` is set |
| `STORAGE_PROVIDER` | upstream's `local` | With `OPEN_WEBUI_HOMES` only `local`; `s3`, `gcs` and `azure` keep the files outside the homes and stop the start |
| `OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE` | `false` | `true` lets administrators add Python functions and tools, install runtimes, install Open Terminal on the host and add, upload and configure the pipelines of a pipelines server with the homes, see the trade-offs below |
| `ENABLE_FUNCTIONS`, `ENABLE_TOOLS` | upstream's `true`, `false` with `OPEN_WEBUI_HOMES` | Upstream's variables: Open WebUI loads the Python functions and tools administrators add; with the homes, `true` stops the start unless `OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true` |
| `ENABLE_RUNTIMES` | upstream's `true`, `false` with `OPEN_WEBUI_HOMES` | Upstream's variable: an administrator installs Ollama or llama.cpp on the host of Open WebUI and runs them there; with the homes, `true` stops the start unless `OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true` |
| `SAML_IDP_METADATA_URL` | upstream's *(empty)* | Upstream's variable: the sign-in through SAML, which merges an account by its e-mail address; with the homes, a value stops the start |
| `ENABLE_SCIM`, `SCIM_ENABLED` | upstream's `false` | Upstream's variables: SCIM lets whoever holds `SCIM_TOKEN` create and change accounts with their e-mail addresses and subjects; with the homes, `true` stops the start unless `OPEN_WEBUI_HOMES_ALLOW_SCIM=true` |
| `OPEN_WEBUI_HOMES_ALLOW_SCIM` | `false` | `true` lets SCIM be on with the homes; only Authentik may then hold `SCIM_TOKEN` |
| `ENABLE_RETRIEVAL_UNSCOPED_COLLECTIONS`, `BYPASS_RETRIEVAL_ACCESS_CONTROL` | upstream's `false` | Upstream's variables: `true` lets every user search the vectors of the files of others and stops the start with the homes |
| `OPEN_WEBUI_HOMES_BODY_LIMIT` | `104857600` | Bytes of a request body Open WebUI reads at most to check the access of an administrator; a larger body of an administrator to such a route gets 413 |
| `OPEN_WEBUI_HOMES_RESPONSE_LIMIT` | `104857600` | Bytes of an answer Open WebUI holds back at most: of a recording and a speech until the files are in the home, and of the settings until the client secrets are removed; a larger answer gets 502 and keeps nothing |

A setting of the operator wins over the defaults the homes give, `BYPASS_MODEL_ACCESS_CONTROL` excepted, which the homes always set to `false`. The start stops with a message that names the variable and what to set when `OPEN_WEBUI_HOMES` is no absolute path or no directory in the container, when `OPEN_WEBUI_HOME_SUBDIR`, `OPEN_WEBUI_UMASK`, `OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE`, `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS`, `OPEN_WEBUI_HOMES_ALLOW_SCIM`, `OPEN_WEBUI_HOMES_BODY_LIMIT` or `OPEN_WEBUI_HOMES_RESPONSE_LIMIT` is invalid, when `STORAGE_PROVIDER` is not `local`, when `OAUTH_SUB_CLAIM` is not set, when `ENABLE_RETRIEVAL_UNSCOPED_COLLECTIONS` or `BYPASS_RETRIEVAL_ACCESS_CONTROL` is `true`, when `ENABLE_FUNCTIONS`, `ENABLE_TOOLS` or `ENABLE_RUNTIMES` is `true` without `OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true`, when `SAML_IDP_METADATA_URL` is set, when `ENABLE_ADMIN_CHAT_ACCESS`, `ENABLE_ADMIN_EXPORT` or `BYPASS_ADMIN_ACCESS_CONTROL` is `true` or `WEBHOOK_URL` is set without `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true`, when `ENABLE_SCIM`, or `SCIM_ENABLED` without `ENABLE_SCIM`, is `true` without `OPEN_WEBUI_HOMES_ALLOW_SCIM=true`, and when `ENABLE_PASSWORD_AUTH` is not `false` and `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` is not set.

**The home.** The administrator of the homes creates each home; Open WebUI creates the folder of `OPEN_WEBUI_HOME_SUBDIR` in it and never the home itself. The upload of a user without a home is refused with the message that Open WebUI creates no home and that the administrator of the homes creates it. Open WebUI opens every folder below the homes without following a symbolic link: an upload into a home or folder that is a link is refused, and a stored file that leads out of its home through a link is not opened. A user name that is not a letter or digit followed by letters, digits and `. _ @ + -`, or that is `.` or `..`, is refused. A new folder and a new file take the group of the home through its setgid bit, and the umask `0007` gives that group read and write.

**The container.** It runs as `100:500`: uid 100 keeps `/data` its own, and group 500 is the group the homes grant access to, owned by `100:1000` with mode 2770 and an ACL for group 500. The end-to-end test gives its homes the owner `1000:500` and mode 2770 without an ACL, so the container reaches them through group 500 alone.

**Access.** An administrator reaches the file or knowledge base of another user, by its id or by a search of its vectors, only where a user of the role `user` reaches it: through a knowledge base, a shared chat, a channel or a note the owner shared, or a knowledge base the owner granted him. Otherwise he gets 404 for the file and 403 for the search, the knowledge base, and for adding the file of another user to a knowledge base of his own; the three upstream variables above keep the chats, the export and the lists of other users from him. The same holds wherever upstream lets an administrator past its check by his role: processing a file again (404) or in a batch into a collection (403), a file or image attached to a chat completion by its id, which the model does not receive, a file attached to a folder or a note (403), an upload into a knowledge base of another user (403), the notes, files, knowledge bases and calendars the builtin tools of a chat read, and the files, images and knowledge bases a model of the workspace names. An administrator reaches a note, a folder or a channel of another user, by its id, in his lists, in the live editor of a note and through a chat, only as far as the owner shared it with him: through its access settings, or as a member of a group or direct-message channel. Otherwise its routes answer 404, and the live editor sends him nothing of the note. What the owner shared with him he reads and changes as a user of the role `user` with that grant does, so a note shared for reading stays unchanged. A grant to a group reaches every member of the group, also one an administrator adds to it later. In a channel he owns, the routes pass to upstream unchanged, so an administrator keeps upstream's moderation there. A chat of an administrator that names a folder of another user, or a channel he may not write into, answers 404 before upstream reads the folder, so neither the system prompt of the folder nor its files reach the model. Open WebUI checks every account a request names, as upstream finds it: the token of the `Authorization` header of the scheme `Bearer`, the cookie `token`, the key of the header `x-api-key` and the machine of a tunnel; when any of them is an administrator, the request is checked as his. In a knowledge base he may change, an administrator deletes only his own files, as a user of the role `user` does: removing, resetting or cleaning it up keeps the file of another user and its record. Three upstream routes of the administrator delete what belongs to all users and answer 403 with the homes: `POST /api/v1/retrieval/reset/uploads` empties the upload directory of `/data`, `DELETE /api/v1/files/all` deletes the record of every file of every user, so no owner could open his files any more, and `POST /api/v1/retrieval/reset/db` deletes the knowledge bases of every user with the vector database. Deleting an account (`DELETE /api/v1/users/<id>`) stays as upstream built it: it deletes the data of the user in Open WebUI, the account, its chats, its memberships and its grants among them, and keeps its files and their records. The files in his home stay. When the same person signs in again later, Open WebUI creates a new account of the role `user`, which does not own the records of the earlier files, so Open WebUI no longer shows them to him; the files themselves stay in his home, where the file servers show them.

**Administration.** With the homes, Open WebUI treats an administrator as a user of the role `user` on every route of a user, so a route a new release adds gives him nothing of another user either. He keeps the role `admin` on the routes of the Admin Panel, which upstream gives administrators alone: the users and their roles, the groups, the settings, the connections, the documents, the audio, the leaderboard of the evaluations and the overview of a model, and the records of the models with their access. The leaderboard (`GET /api/v1/evaluations/leaderboard`) ranks the models by every evaluation and shows only the tags of his own evaluations; the overview of a model (`GET /api/v1/analytics/models/<id>/overview`) shows only the tags of his own chats. He keeps it as well for what is his own: his notes, folders, channels, prompts, calendars, evaluations, knowledge bases and models, a standard channel and a prompt he creates, a model of a connection he stores or imports, the statistics of his own chats, the use of the instance and the model lists of each connection. Upstream's permissions of a user are all his, the temporary chat it enforces and the models it hides excepted, and so are the connections of the tools, images, videos and machines, and the models of a connection without a record. The end-to-end test pins each of these functions. The routes of a user, the tools they run among them, the tools of the MCP server of Open WebUI (`POST /api/v1/mcp`) and of an artifact as well, the events of the Socket.IO server and the runs in the background, an automation, a timer and a message queued for a subagent, treat an administrator as a user of the role `user` also where they read his account again from the database; the routes of the Admin Panel read every account as it is. The viewer of the vector database in Admin Panel, Settings, Documents (`GET /api/v1/retrieval/vector/collections` and each collection below it) shows the text of the files and knowledge bases of every user and answers 403. Installing Open Terminal on the host of Open WebUI (`POST /api/v1/machines/local`), or importing a machine there with the configuration (`machines.connections` with `local`), runs programs there that reach every home and answers 403 unless `OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true`; without it no stored setting starts a machine on the host either. A setting that names a file by its address, such as the picture of a tool server at `POST /api/v1/configs/connectors`, `POST /api/v1/configs/tool_servers` or in an import of the configuration, names only files of the administrator's own and answers 403 otherwise, also where JSON escapes its slashes, because upstream lets every user read a file named there. A webhook (`POST /api/events/webhooks`, `PUT /api/events/webhooks/<id>`, and `events.webhooks` in an import of the configuration) receives the events of the users its `targets` name, and upstream sends a webhook without `targets` every event, the answers of the chats and the memories of every user among them. With the homes, the `targets` of a webhook an administrator sets name only his own account, or are an empty list, which receives only the events that concern no user; a webhook without `targets`, for a group or for another user answers 403, and so does the webhook of the settings (`webhook_url` in an import of the configuration), which receives every event. A webhook stored before the homes, such as the one Open WebUI created from `WEBHOOK_URL`, receives an event only when its `targets` are an empty list, or name administrators alone and every user the event concerns is among them; a webhook without `targets` or for a group receives none. Upstream stores no creator with a webhook, so a webhook one administrator stored before the homes for another administrator keeps sending the events of the other administrator to the address the first one chose. A channel webhook (`POST /api/v1/channels/webhooks/<id>/<token>`) posts into its channel as the account that created it, and upstream lets the webhook of a user post only while he manages the channel, which upstream allows only the owner of the channel, while the webhook of an administrator posts into every channel. With the homes the webhook of an administrator posts only into a channel he manages, as the webhook of a user does, so a webhook an administrator created before the homes in the channel of another user answers 401 and posts nothing. An Open Terminal orchestrator of Admin Panel, Settings, Machines runs an instance for each user, and upstream lets whoever may change the machine reach the instance of another user, through the header `x-machine-user-id` of `/api/v1/machines/<id>/…`, its websockets and a chat of the other user he may not write into. With the homes these requests answer 403, also for an administrator. His own instance, the settings of the machine and a chat another user shared with him for writing stay as upstream built them. Over the Socket.IO server an administrator keeps the live editor of his own notes and canvases and the rooms of his own channels, also where the permissions of a user switch notes, canvases or channels off. The preview of another account (`GET /api/v1/users/<id>/preview`), which lists the names of his models, knowledge bases and tools, answers 403; the preview of his own account stays. The list of all teams (`GET /api/v1/teams/all`) names only the teams he is a member of. Compared with upstream an administrator loses: the teams of other users, which he no longer manages or lists; the preview of other accounts; an app, which he reaches only with a grant like a user; the limits of the automations, which apply to him as to a user; the tags of the evaluations and chats of other users in the leaderboard and in the overview of a model; a webhook for the events of other users; a channel webhook in a channel he does not manage; and the instances of other users on an Open Terminal orchestrator. Each user reaches only what is his own, and an administrator grants himself an app and the limits of the automations in the Admin Panel. With `BYPASS_MODEL_ACCESS_CONTROL=true` every user loses as well a model of a connection that Open WebUI stored without a grant, such as a model of LiteLLM an administrator edited in Admin Panel, Models: upstream showed it to every user, and with the homes it follows its access grants, which name nobody. An administrator grants access to it in Admin Panel, Models. On these routes upstream passes him to a pipeline, a function and a connection with the role `user`.

**Models and accounts.** An administrator reaches a model of the workspace of another user, by its id, through its history, its switch, an update, its access, its deletion or an import, only as far as the owner granted it to him; otherwise its routes answer 404 and the import 403. `GET /api/v1/models/all` lists his own models and the records of the models of the connections, which have no base model. Deleting the models of all users (`DELETE /api/v1/models/delete/all`) and their sync (`POST /api/v1/models/sync`, which deletes every model it does not name) answer 403; an administrator imports models instead. The list of the users, one user and the answers of an update, an archive and a restore of one (`GET /api/v1/users/`, `GET /api/v1/users/<id>`, `POST /api/v1/users/<id>/update`, `/archive`, `/restore`) carry the settings and the info of the administrator's own account alone: the settings of another user hold his personal system prompt and his direct connections with their keys. Every user, administrators included, lists and chats with every model of the connections that Open WebUI has not stored, measured with a model the stand-in of the end-to-end test lists and Open WebUI has not stored; upstream 0.14 refuses such a model to every user unless `BYPASS_MODEL_ACCESS_CONTROL=true`, which with the homes stays `false`. A model of the workspace of another user stays his, also when the deployment sets `BYPASS_MODEL_ACCESS_CONTROL=true`: another user neither lists it nor chats with it, so its system prompt reaches no model in his chat.

**Prompts, evaluations, calendars and automations.** An administrator reaches a prompt, a calendar with its events or an automation of another user, by its id or in his lists, only as far as the owner shared it with him, as a user of the role `user` does; otherwise the routes of the prompt and of the calendar answer 404. He puts no automation into a folder or a channel of another user. An evaluation of an answer, whose snapshot holds the chat, is its author's alone: its routes answer 404 to everybody else, and the export, the list and the deletion of the evaluations of all users answer 403. A chat in the form of Anthropic (`/api/message`, `/api/v1/messages`) that names a folder of another user answers 404 like a chat completion. An administrator deletes the vectors of a file only from a knowledge base he may change, and gets 403 otherwise. The builtin tools of a chat that read or change notes, files, knowledge bases, chats, memories, calendars, automations, channels, tasks, folders, canvases and artifacts give an administrator what they give a user of the role `user`, and nothing of another user.

**Canvases and artifacts.** An administrator reaches a canvas or an artifact of another user, by its id, in his lists, through the page of the artifact and over the Socket.IO server, only as far as the owner shared it with him, as a user of the role `user` does; otherwise its routes refuse him. When the owner takes the access away, every administrator without access leaves its live room, as every user does, also with `WEBSOCKET_MANAGER=redis`. The tools `manage_canvas` and `manage_artifact` give him nothing of another user in a chat, on the MCP server of Open WebUI or in an artifact. The files and the picture of an artifact land in the home of its owner, also when another user with write access changes it.

**Identity.** With the homes the identity provider manages the sign-in of every user. An administrator gets no API key and no token of the identity provider of another user, sets no other e-mail address and no password for him, and adds no account through `POST /api/v1/auths/add`; each answers 403. He changes the role or the name of another user with the unchanged e-mail address, as the form of the administration sends it. He sets no other e-mail address for his own account either (403), and changes its name with the unchanged address. The settings of the sign-in through OpenID Connect come only from the deployment, from the environment of the container and the client in Authentik: an administrator cannot change them in Open WebUI, because saving them at `POST /api/v1/auths/admin/config/oauth`, also on the settings page, and an import of the configuration with a key `oauth` or `oauth.*` answer 403. The sign-in through LDAP answers 403 for everybody at `POST /api/v1/auths/ldap`, and so do its settings at `POST /api/v1/auths/admin/config/ldap`, `POST /api/v1/auths/admin/config/ldap/server` and in an import of the configuration, because upstream signs an LDAP user in to the account with his e-mail address. An account that signed in through OpenID Connect keeps its subject: when another person of the identity provider with the same e-mail address signs in, the merge by e-mail does not hand him the account, and his sign-in fails. The merge adopts only an account without a subject, such as one of the trusted header. An account made before the homes through OpenID Connect without `OAUTH_SUB_CLAIM` carries the claim `sub` of Authentik as its subject, the hashed user id by default: its user signs in to it, because the ID token of his sign-in carries that claim `sub`. The account keeps its id, chats and settings and takes his user name as its subject, so its home is `<OPEN_WEBUI_HOMES>/<user name>/<OPEN_WEBUI_HOME_SUBDIR>`, as for a new account. Every account keeps the claim `sub` of the sign-in that created or bound it beside its subject, in `oauth.oidc.idp_sub` of the table `user`, and an account without one keeps the claim of its next sign-in. A later sign-in under the same user name with another claim `sub` fails, and the account stays as it was: a new person in Authentik who gets the user name of a deleted one does not take over the account, chats and files of the earlier person. A sign-in without a claim `sub` gets no account that keeps one. When the person whose claim `sub` an account keeps signs in under another user name, the sign-in fails with a message that names the earlier and the new user name, and the account stays. The token exchange of upstream (`ENABLE_OAUTH_TOKEN_EXCHANGE=true`, off by default) checks the same: it takes the claim `sub` from the user info the identity provider answers for the token, and refuses a token whose user info carries none for an account that keeps one. When another sign-in changes the subject of the account while one sign-in binds it, or other sign-ins change its subjects ten times, that sign-in fails and the user signs in again: the sign-in in the browser ends on the sign-in page of Open WebUI with the message, and the token exchange and the confirmation of a sign-in answer 409. The start stops when the application serves the token exchange of upstream at another path than `POST /api/v1/auths/oauth/<provider>/token/exchange`, the path at which the homes check it. The log of Open WebUI names the account and both subjects of each refused sign-in. An account with a subject of OpenID Connect is bound to no other provider either: a sign-in through Google, Microsoft or another provider of upstream with its e-mail address fails. The sign-in through SAML (`SAML_IDP_METADATA_URL`) merges an account by its e-mail address alone, so with the homes it stops the start. The password sign-in would let an administrator sign in with a password he set for another user, so the start stops unless `ENABLE_PASSWORD_AUTH=false` or `WEBUI_AUTH_TRUSTED_EMAIL_HEADER` is set. An administrator can still revoke the sessions (`POST /api/v1/users/<id>/sessions/revoke`) and delete the API key (`DELETE /api/v1/users/<id>/api_key`) of another user, as upstream allows: the user signs in again or creates a new key, and the administrator gets neither the session nor the key. The settings an administrator reads at `GET /api/v1/configs/export`, `GET /api/v1/configs/namespace/<name>` and `GET /api/v1/auths/admin/config/oauth`, and the answer of `POST /api/v1/configs/import`, carry no client secret of the sign-in: neither `oauth.client_secret` of OpenID Connect nor `oauth.google.client_secret`, `oauth.microsoft.client_secret`, `oauth.github.client_secret` or `oauth.feishu.client_secret`, and the form of the sign-in no `OAUTH_CLIENT_SECRET`. The secret stays in the file of the operator: saving the form of the sign-in answers 403 also with an empty or no secret, so it never replaces the secret of `OAUTH_CLIENT_SECRET_FILE`. The keys of the connections to the models and to the tool servers stay in these answers, as upstream shows them to administrators. SCIM lets whoever holds `SCIM_TOKEN` create and change accounts with their e-mail addresses and subjects, so with the homes it stays off unless `OPEN_WEBUI_HOMES_ALLOW_SCIM=true`, and then only Authentik may hold the token. The user search (`GET /api/v1/users/search`) lists the names and e-mail addresses of all accounts to every user: it is the user directory from which a user picks the people he shares with.

**Speech recordings.** A recording a user dictates lands with its conversions and its transcript in `<home>/<OPEN_WEBUI_HOME_SUBDIR>/audio/transcriptions` and stays there, as upstream keeps it. Nothing of it lands in `/data/cache/audio/transcriptions`, which upstream's route `/cache/…` serves to every user, so no other user, administrators included, finds it by name or id. A recording of a user without a home answers 400 «Transcription failed.» and is stored nowhere. The answer reaches the user only once the recording is in his home; when the home takes no file, because it is full or write-protected, the recording answers 500 with the file and the cause.

**Generated speech.** The speech Open WebUI generates from a text, and the request it was made from, land in `<home>/<OPEN_WEBUI_HOME_SUBDIR>/audio/speech` under the name upstream derives from the text and the settings, and stay there as upstream keeps them. Nothing of it lands in `/data/cache/audio/speech`, so no other user, administrators included, gets it by its name. A speech for a user without a home answers 403 and is stored nowhere, and a link in place of a stored speech is refused.

**The files in `/data`.** The image never moves, copies, changes or deletes a file that lies in `/data/uploads`; its owner keeps opening it. A file the administrator of the homes moves into `<home>/<OPEN_WEBUI_HOME_SUBDIR>` under the same name, `<id>_<name>`, is found there once its old path is gone. Deleting a file in a home deletes it there; deleting a file of `/data` deletes its record and keeps the file. Deleting all files answers 403 and keeps every record and every file.

**From the trusted header to OpenID Connect.** With `OAUTH_MERGE_ACCOUNTS_BY_EMAIL=true`, the first sign-in through OpenID Connect with the e-mail address of an account created by the trusted header joins that account: its id, role, chats and files stay. `ENABLE_OAUTH_SIGNUP=true` creates the account of a new user with `DEFAULT_USER_ROLE`, `user`. Upstream makes only the first account of an empty database administrator (`backend/open_webui/utils/oauth.py` of 0.14.0, the role after the insert and `get_user_role`); a later new user becomes administrator only through an administrator. An account that never signed in through OpenID Connect has no home: its upload is refused with the message to sign in through OpenID Connect, and its files in `/data` stay readable. `start.py --reindex` reaches the files of every user with its token, which carries a claim the guard of the administrators lets pass, signed with the secret key of the server.

**Trade-offs.** Merging by e-mail hands an existing account without a subject, such as one of the trusted header, to whoever the identity provider names with its e-mail address, so it is safe only while Authentik is the only provider and controls the e-mail addresses of its users. The home follows the user name of Authentik, so Authentik must not let a user change his user name: with another name and the same e-mail address his sign-in fails, because his account keeps the subject of his first name, and with another address he gets a new account with another home. A free name taken by another person gets no sign-in to the account of the earlier person; after an administrator deleted that account, the new person gets a new account with the home of that name and the files the earlier person left in it. An account the homes of 1.0.17 to 1.0.19 created carries no claim `sub` yet and keeps the one of its next sign-in under its user name: when Authentik gave that user name to another person before, that person binds the account. The claim `sub` protects an account only while the subject mode of the provider in Authentik gives every person a claim no later person gets: the hashed user id (the default), the user id or the UUID. With the user name or the e-mail address as the claim `sub`, a new person with the user name of a deleted one carries the same claim and signs in to the account of the earlier person. When the claim `sub` of the users changes, such as after a change of that subject mode, every user gets 403 with the message about the same user name; the administrator of the database removes `idp_sub` from `oauth.oidc` of an account in the table `user`, and its next sign-in binds it again. Authentik must not let a user change his e-mail address either: the merge by e-mail adopts an account without a subject by its address, and the trusted header of the deployment before the homes names the account by it. Python functions and tools that an administrator adds run in the process of Open WebUI as uid 100 with group 500 and so read every home, past every check above. With the homes, Open WebUI therefore loads none of them by default and refuses to add one with 400. The runtimes of `ENABLE_RUNTIMES` and Open Terminal on the host run programs an administrator chooses on the host of Open WebUI, with the same reach, so with the homes they are off as well. A pipelines server is an OpenAI connection of the Admin Panel whose server lists pipelines. A filter pipeline there receives the whole chat with the id, the e-mail address, the name and the role of the user before and after the model answers: one whose `pipelines` name `*` for every chat with every model of every connection, the others for the models they name. With the homes, Open WebUI therefore sends no chat to a filter of a pipelines server, and skips the steps before and after the answer of a pipeline that is itself a model, which still answers through its connection; adding, uploading and configuring a pipeline (`POST /api/v1/pipelines/add`, `POST /api/v1/pipelines/upload`, `POST /api/v1/pipelines/<id>/valves/update`) answers 403. `OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true` loads and accepts all of them again; the administrator role is then reserved for those who may read every home. In the same way `OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true` accepts `ENABLE_ADMIN_CHAT_ACCESS`, `ENABLE_ADMIN_EXPORT` and `BYPASS_ADMIN_ACCESS_CONTROL` set to `true`, which give administrators the chats, the export and the lists of every user as upstream does, and `WEBHOOK_URL`, whose webhook receives the events of every user. Open WebUI reads the body of a request of an administrator to the routes that name files or collections in it before upstream does, up to `OPEN_WEBUI_HOMES_BODY_LIMIT`, which bounds the memory a request takes. In the same way it holds back the answer of a recording, a speech and the settings up to `OPEN_WEBUI_HOMES_RESPONSE_LIMIT`; a larger answer gets 502, and its recording or speech stays out of the home.

**Limitations.** The database with the chats and the vectors of the documents stay in `/data`. Open WebUI opens the folders from a home to a file one by one without following a link, and the file itself as well. It deletes a file in the last of these folders. For a read, upstream gets a link in a private folder of the process, below the temporary folder, to the file Open WebUI opened, so a folder replaced by a link after the check leads to no file out of the home; Open WebUI keeps the file open while the request that received it runs, and afterwards for 300 seconds after it last handed it out, at most 128 files at a time, except files handed out less than 60 seconds ago; with the homes, the start raises the soft limit of open files to the hard limit and removes the private folders an earlier server left, also those from before a restart of the container, and keeps those of a server that still runs. Upstream writes a recording, its transcript and a new speech into a private folder of the request, and Open WebUI copies them into the home before the answer reaches the client, so a link placed in the home meanwhile is replaced and never written through. The transcript of an uploaded recording, its conversion `<name>_converted.mp3` and the text Datalab Marker reads from a document are copied beside the file in the same way, the text of Datalab Marker into `marker_output`; the text Datalab Marker reads from a file outside the homes and outside `/data/uploads` goes to a private folder of the process, which is removed after the read. The end-to-end test calls every builtin tool that reads or changes the data of a user through a chat with native tool calling, as an administrator and as a user of the role `user`, on the objects of another user. `generate_image`, `generate_video` and `kb_exec` are checked with unit tests only: the test stack has no engine for images or videos, and `ENABLE_KB_EXEC` is off. The connections an administrator sets in the Admin Panel receive the content of every user: the models of `/openai/config/update` and `/ollama/config/update` every message, the embedding engine every document, the speech recognition every recording, the speech synthesis every text, and a tool server every call; an administrator who points one of them at a server of his own reads what the users send there. The routes of `get_current_user` and of `get_human_user`, such as `GET /api/v1/auths/`, and the websockets of the tether and the realtime audio keep the role `admin` of an administrator; among them Open WebUI checks only the routes the paragraphs above name, and a route of these that a new release adds reaches the content of other users as upstream builds it. A route of `get_admin_user` that a new release adds stops the start, with its method and path, until the homes know it as a function of the Admin Panel or check it. The logs of a managed machine and of a runtime (`GET /api/v1/machines/managed/<id>/logs`, `GET /api/v1/runtimes/<id>/logs`) stay with the administrator as logs of the operator; they can carry the request paths of other users. The list of the models at `GET /ollama/v1/models` keeps upstream's filter, which lists a user of the role `user` only the models Open WebUI has stored; the model selector of a chat uses `GET /api/models`, which lists every model of the connections without a record. The tests write the subjects of an account into SQLite only; no test writes them into PostgreSQL. The end-to-end test signs in through Keycloak with `OAUTH_SUB_CLAIM=preferred_username`; Authentik fills `preferred_username` of its scope `profile` with the user name (`goauthentik.io/providers/oauth2/scope-profile` of its blueprint `providers-oauth2.yaml`), and no test signs in through Authentik.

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

Since Open WebUI 0.14.2 the token a sign-in returns to a client outside the browser lasts 15 minutes (`ACCESS_TOKEN_MAX_AGE`), and the browser gets only the cookies of its session, which it renews until `BROWSER_SESSION_MAX_AGE`, 4 weeks by default. A script that calls the API uses an API key instead of the token of a sign-in.

### Security

Open WebUI trusts the headers of every request that reaches port 8080. Whoever reaches that port directly sends `X-authentik-email` with the address of the administrator and is signed in as administrator. An administrator can add tools and functions in Python, which Open WebUI runs: that is code execution as uid 100 inside the container, and that code reads the key of LiteLLM from the process environment. The compose file publishes port 8092 on every address of the host; set `BIND_ADDRESS`, or close the port in the firewall, so that only Traefik reaches the service.

Upstream accepts a sign-up with a password while no user exists, whatever `ENABLE_SIGNUP` says, so whoever reaches the port before the first sign-in through Authentik becomes administrator; sign in right after the first start.

`FORWARDED_ALLOW_IPS=*` is upstream's default: uvicorn takes the client address and the scheme from the `X-Forwarded-*` headers of every request. Behind Traefik that is the address Traefik reports; a client that reaches port 8080 directly forges them, and the access log then shows the address and the scheme he invented. Set `FORWARDED_ALLOW_IPS` to the address of Traefik where it is fixed.

`CORS_ALLOW_ORIGIN` is `*` in upstream's `config.py`. Since Open WebUI 0.14.3, `main.py` then passes `allow_credentials=False` to the CORS middleware, so the browser shows a page of another site no answer to a request with credentials. The cookie `token` follows `WEBUI_AUTH_COOKIE_SAME_SITE`, whose default is the value of `WEBUI_SESSION_COOKIE_SAME_SITE`, `lax` by upstream's default, so a browser does not send it on such requests either; since Open WebUI 0.14.2 the page keeps the session in that cookie alone and no token in its local storage. Set `CORS_ALLOW_ORIGIN` to the public address, such as `https://ai.example.com:8092`, to allow that origin alone; `main.py` allows credentials for any value other than `*`.

#### Security workarounds

This section is the register of the workarounds. Each one has a `SECURITY-WORKAROUND:` marker in [security-overrides.in](security-overrides.in) with its advisories, the version, the fixing condition, the condition of its removal and its review date; `tests/docs-contract.sh` turns red once a review date has passed, and `tests/audit.py` (`npm run test:audit`) turns red when `npm audit --omit=dev` of the frontend or OSV for the Python packages of the image finds an advisory that no marker starting with `kept` names; an advisory whose fix a marker raises turns it red as well, as when a pin is lost. The Python packages are pinned with the hashes of every distribution in [security-overrides.txt](security-overrides.txt), which `npm run lock:security` writes from `security-overrides.in`; the build installs them with `--require-hashes` and stops when one no longer fits the others (`uv pip check`). The npm packages stand in [security-overrides.json](security-overrides.json), each at one version, so the lock npm writes carries the integrity of that version; xlsx comes from SheetJS's own address, which names its version. [security-downloads.txt](security-downloads.txt) lists every file the build downloads outside a registry with its SHA-256 or SHA-512, which the build checks: xlsx, and the files of the tokenizer of `RAG_TOKENIZER_MODEL` at one revision of the Hub. tiktoken checks the SHA-256 it carries for its encoding.

The audit does not cover the Alpine packages the image carries, ffmpeg, pandoc and the musl libraries they need, nor the CPython 3.12 for musl that uv installs: neither the image nor `tests/audit.py` keeps a list of their versions that an advisory database could be asked for. The release archive of Open WebUI comes from GitHub over HTTPS without a hash in the repository, because each build takes the latest release. The frontend build runs upstream's `scripts/prepare-pyodide.js`, which fetches the Python packages of the code interpreter in the browser from cdn.jsdelivr.net and PyPI; no hash of this repository checks them either.

| Package | Advisories | In the image | Until |
| --- | --- | --- | --- |
| @sveltejs/kit (frontend build) | GHSA-mw6w-2fmv-pvw3, GHSA-rqp5-r3wg-vg35 | 2.70.4, fixed | upstream asks for 2.70.4 |
| @sveltejs/kit (frontend build) | GHSA-pfhg-q3qv-9q6r, GHSA-27mw-82g8-phjj, GHSA-3r8g-jcqq-3p5j, GHSA-6cf5-gc4q-fm3x | 2.70.4, not fixed: fixed in SvelteKit 3, which needs vite 8 and TypeScript 6; not reachable, the image carries only the client runtime of SvelteKit in the static build, and upstream's source uses no form actions, remote functions or prerendering | upstream moves to SvelteKit 3.1.1 |
| vite (frontend build) | GHSA-4w7w-66w2-5vf9, GHSA-9jrq-w75r-8gcw, GHSA-rq7h-c2jc-7f22, GHSA-fx2h-pf6j-xcff, GHSA-v6wh-96g9-6wx3, GHSA-698v-4r3x-3vcv, GHSA-r825-w8mm-5pxw, GHSA-587h-7wmj-h5pm, GHSA-p4f5-76q4-ffq7 | 5.4.21, not fixed: fixed in vite 6.4.4 and 6.4.6, which stop upstream's build; not reachable, the development server of vite never runs, and the image carries no vite and no launch-editor | upstream asks for vite 6.4.6 |
| cookie, cross-spawn, dompurify, esbuild, i18next, katex, sharp, tar, ws (frontend) | GHSA-pxg6-pf52-xh8x, GHSA-ghv9-86vm-4v8m, GHSA-qm7q-q8h9-jg8q, GHSA-hrxw-jjj6-2g2j, GHSA-37g9-w4hg-h9qr, GHSA-25mm-r35j-6hgm, GHSA-67mh-4wv8-2f99, GHSA-6jcc-5g8w-32mx, GHSA-238p-pmpm-9mq7, GHSA-f88m-g3jw-g9cj, GHSA-rgj7-g3m4-5g8c, GHSA-wq5f-xc86-pv6w | fixed versions | upstream or its dependencies ask for them |
| glob under @rollup/plugin-commonjs (frontend) | GHSA-c6wh-w8c3-cv3g | removed: no glob 8 is fixed, and @rollup/plugin-commonjs 28.0.0 or later needs no glob | upstream no longer brings @rollup/plugin-commonjs below 28.0.0 |
| xlsx (frontend) | GHSA-4r6h-8v6p-xvw6, GHSA-5pgg-2g8v-p4x9 | 0.20.3 from cdn.sheetjs.com, fixed | upstream takes xlsx from there |
| chromadb | GHSA-f4j7-r4q5-qw2c, GHSA-36p7-vc44-83pf, GHSA-2wm9-hf6c-p5cr, GHSA-xph7-9rjv-w5fr | 1.5.9, no fixed version; not reachable, server modules not in the image: the build removes `chromadb/server`, `chromadb/app.py` and `chromadb/auth/simple_rbac_authz`, and Open WebUI opens the database in its own process | a fixed chromadb exists |
| orjson | GHSA-8w9h-qcf8-jg86, GHSA-xx49-6mph-j9xm, GHSA-x24x-6cph-g679 | 3.11.9, no fixed version; reachable only on one path, without effect there: Open WebUI imports it nowhere; in the image only the HTTP client of chromadb, which Open WebUI opens only with `CHROMA_HTTP_HOST`, the clients of Qdrant and Elasticsearch, which it loads only with `VECTOR_DB` set to them, and `ORJSONResponse` of FastAPI, which it uses nowhere, import it, and the build removes the server of chromadb. The one path is an external knowledge connection of the provider Qdrant, which an administrator sets at any time. There the Qdrant client calls only `orjson.loads`, with the bytes of each answer of the server the administrator names: GHSA-xx49-6mph-j9xm needs a released `memoryview` from the caller, and GHSA-x24x-6cph-g679 concerns `orjson.dumps` of nested arrays. GHSA-8w9h-qcf8-jg86 lets a key whose hash collides with another key put its value into the field of the other key, in the same or a later answer of a Qdrant server; Open WebUI takes only the text, the metadata, the id and the score of these answers, which that server chooses anyway, and decides who reads the connection from its stored settings before the query. Production stores no such connection: its table `config` has no row, measured read-only by coder on 2026-12-17 | a fixed orjson exists |
| filelock | GHSA-567q-5qvw-pf92 and 12 more | 4.3.2, fixed | upstream's lock pins filelock 4.2.1 |
| anthropic, cryptography, fsspec, pyarrow, transformers | see the markers | fixed versions; datasets 5.0.1 or later, because datasets 4.0.0 of upstream's lock asks for fsspec 2025.3.0 or earlier, and pyarrow 24.0.0 or later, which datasets 5.2.0 asks for | upstream's lock pins them |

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

   The command takes no e-mail address; with one it stops and says to remove it. It runs as the oldest active administrator account of the Open WebUI database and names that account's e-mail address in its output. It reads that account and every user's files directly from the database, including files hidden from the administrator by `BYPASS_ADMIN_ACCESS_CONTROL=false`. It creates no account and requires no sign-in through a browser, trusted header or password form. A session token signed inside the container authorises its requests for 6h; the token stays in the process and appears in no output. A database without any account, file, memory or knowledge base has nothing to embed, and the command exits with status 0. Without an active administrator it exits with status 1 and names the cause: files, memories or knowledge bases without any account need one sign-in, which makes the first account an administrator; accounts without an administrator need the role `admin` for one account in the table `user` of the database; administrators that are all archived need `archived_at` set to null for one of them in the table `user`.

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

The runner executes the documentation, Compose, ownership, unprivileged-helper, unit, image, dependency-audit and E2E groups. A failed group does not stop later groups. Image-dependent groups require the source fingerprint of the private image to match the current files; a failed build or changed source makes the run fail. [TESTS.md](TESTS.md) describes the group options, cleanup checks and audit report validation. The audit checks the resolved frontend dependencies and the Python distributions installed in the image. `AUDIT_OSV_MAX_PAGES` limits OSV requests per distribution query to 1000 by default; it requires a positive whole number, and reaching the limit with pages still pending fails the audit. The build of the image under test, the build of the frontend for the audit and the builds and pulls of the end-to-end runners run again when a registry answers with a status 5xx: `PULL_ATTEMPTS` bounds the attempts, 4 by default, and `PULL_RETRY_DELAY` sets the seconds of the first wait, 15 by default, which grows with each attempt; each must be a positive whole number. Every other failure of a build or a pull ends the run at once.

The [E2E stack](tests/e2e) runs without internet access behind LiteLLM, with llama.cpp for embeddings, whisper.cpp for speech and a stand-in for the chat model. It checks sign-in with and without the trusted header, closed sign-up, hidden models for a role user, chat, documents and speech with the key from a file secret, the data volume and container hardening. A new container checks a changed key and service address. Upgrade cases start with data from the previous release and run `start.py --reindex` with an embedding model of different dimensions. They cover trusted-header authentication and OpenID Connect alone. The OpenID Connect-only container disables password sign-in and the login form and has no trusted header.

Chromium checks chat, an answer citing its document, the EPUB, OpenDocument Text, reStructuredText and Word documents and speech input. It also checks the messages for a missing embedding model, failed speech transcription and unavailable LiteLLM. The model servers build for amd64 and arm64. The reusable workflow of [mwaeckerlin/scratch](https://github.com/mwaeckerlin/scratch#publishing-on-docker-hub) publishes the image for `linux/amd64` and `linux/arm64`.

The build arguments:

| Argument | Default | Description |
| --- | --- | --- |
| `FRONTEND_BUILD_HEAP_MB` | `6144` | Heap limit of the frontend build, which upstream sets to 12GB |
| `RAG_TOKENIZER_MODEL` | `sentence-transformers/all-MiniLM-L6-v2` | Tokenizer of the text splitter «Token (Transformers)», baked into the image; another model needs its files at one revision in `security-downloads.txt` |
| `TIKTOKEN_ENCODING_NAME` | `cl100k_base` | Tokenizer of the text splitter «Token (Tiktoken)» |
| `LEFT_OUT_PACKAGES` | `sentence-transformers faster-whisper onnxruntime accelerate av rapidocr opencv-python-headless playwright` | Packages of upstream's lock file the image leaves out, together with every package the lock lists only for them |

The backend installs upstream's `backend/requirements.lock` with its hashes, without the left-out packages, into the CPython of the version upstream's own image runs, 3.12 at v0.13.5, as uv provides it for musl; Alpine's Python is 3.14, and upstream's `pyproject.toml` asks for 3.11 or 3.12. The packages that publish no wheel for musl build from their source in the build stage: chromadb with Rust and protoc, google-re2 with re2 and abseil, sentencepiece with cmake, oracledb and google-crc32c. Upstream's lock names brotlicffi only for a Python other than CPython, so the image carries Brotli, the module of CPython, without brotlicffi.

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
