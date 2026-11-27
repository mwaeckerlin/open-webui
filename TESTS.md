# Tests

Register of all tests, sorted by the [FEATURES.md](FEATURES.md) number each test covers. `npm test` runs `tests/run-all.sh`: it builds the image and runs the groups `docs`, `compose`, `unit`, `image` and `e2e` in this order, locally and in the pipeline. A red group does not stop the groups after it. `tests/run-all.sh --list` prints the groups, `--from <group> --to <group>` runs a range, such as the rest of an interrupted run; `--from docs` tests the image built last. The guard `tests/docs-contract.sh` fails when a feature has no test entry here or a test carries a skip marker.

## End-to-end frontend

`npm run test:e2e` runs `tests/run-e2e.sh`, which starts the built image in `tests/e2e/docker-compose.yml`, with the hardening of `docker-compose.yml`, on a network without internet access (`internal: true`), under a compose project and container names derived from the path of the checkout. The stand-in for LiteLLM `tests/e2e/stand_in.py` is the outermost foreign boundary: it answers `/v1/models` and `/v1/chat/completions` and records the path, host and `Authorization` header of every request. The first container runs with the image default `BYPASS_MODEL_ACCESS_CONTROL=false`; the second one, on the same volume, with the second key, the address `stand-in-b` and `BYPASS_MODEL_ACCESS_CONTROL=true`, as a deployment sets it that shows every model to every user, so that the role user in Chromium can chat. The script writes the log of open-webui to `build/e2e-open-webui.log` and the pictures of Chromium to `build/screenshots/`.

- **F1, F2, F7** `tests/e2e/browser/test_chat.py` › test_header_sign_in_and_chat (in the second container): Chromium with the headers `X-authentik-email` and `X-authentik-name` opens the page, which leaves `/auth` without a form; the user is `browser@e2e.test` with the decoded name and the role `user`; a message typed into the chat and sent shows the answer of the stand-in; no request of the page goes to another host.

## End-to-end backend

`tests/e2e/check_open_webui.py` runs in a client container on the same network, phase by phase, from `tests/run-e2e.sh`; prerequisite of every phase is the state `healthy` of open-webui, of `restarted` the phase `first`.

- **F1** `tests/e2e/check_open_webui.py` › first: models_from_the_openai_connection, chat_answered_by_the_backend (the answer of the stand-in through `/api/chat/completions` with the session token).
- **F2** `tests/e2e/check_open_webui.py` › first: signin_without_header_refused (400, no token, no cookie), api_without_session_refused (401), signin_with_header_first_user_is_admin (token, cookie, name decoded from the header), session_of_the_header_user, session_with_another_header_user_refused (401), signin_with_header_new_user_gets_role_user, models_hidden_from_role_user_by_default, signup_refused (403, no user created).
- **F2** `tests/e2e/check_open_webui.py` › restarted: models_visible_to_role_user_with_bypass, signup_refused_after_a_new_start (403, no user created; with upstream's `ENABLE_SIGNUP` it answered 200 and created a user of the role `user`), header_signin_still_creates_new_users.
- **F3** `tests/e2e/check_open_webui.py` › first: backend_receives_the_key_of_the_file_secret (every request at the stand-in carries `Bearer <key a>`); database: litellm_key_not_stored_in_the_data_volume (no file below `/data` contains either key).
- **F3** `tests/run-e2e.sh` › litellm_key_only_as_path_in_the_container_configuration: `docker inspect` shows `OPENAI_API_KEY_FILE=/run/secrets/litellm_key_a` and neither key.
- **F4** `tests/e2e/check_open_webui.py` › restarted: models_from_the_changed_url, chat_answered_after_the_restart, changed_key_and_url_take_effect_at_the_next_start (every request to `stand-in-b` carries `Bearer <key b>`, every earlier one `Bearer <key a>`).
- **F5** `tests/e2e/check_open_webui.py` › database: secret_key_generated_into_the_data_volume_owner_only (mode 0600); restarted: session_survives_a_new_container (the token of `first` is valid in the new container).
- **F6** `tests/e2e/check_open_webui.py` › restarted: session_survives_a_new_container, the user of `first` read from the volume by the new container.
- **F7** `tests/run-e2e.sh` › open-webui_becomes_healthy_without_internet, log_names_no_failed_request_to_the_outside (no line of the log of both containers names a failed name resolution or connection); `tests/e2e/check_open_webui.py` › first: page_served, chat_answered_by_the_backend on the network without internet access.
- **F8** `tests/run-e2e.sh` › runs_as_uid_100_gid_1000_group_500_without_capabilities (uid, gid, supplementary group 500, `CapEff` 0 and `NoNewPrivs` 1 of a process in the running container; without `group_add` the group was missing), ffmpeg_converts_in_the_hardened_container (ffmpeg writes an mp3 there).
- **F9** `tests/run-e2e.sh` › open-webui_becomes_healthy_without_internet, open-webui_becomes_healthy_again_on_the_same_volume: the state `healthy` through the image's own health check, under `init: true`; `tests/e2e/check_open_webui.py` › first: health_answers.
- **F11** `tests/e2e/check_open_webui.py` › first: page_served at the root of port 8080.

## Image and compose contract

`npm run test:image` runs `tests/image-contract.sh` on the built image, without network; `npm run test:compose` runs `tests/compose-contract.sh` on `docker-compose.yml`, `README.md`, `package.json` and `.github/workflows/docker.yml`.

- **F2** `tests/compose-contract.sh` › trusted_headers_of_authentik: the compose file sets `WEBUI_AUTH_TRUSTED_EMAIL_HEADER=X-authentik-email` and `WEBUI_AUTH_TRUSTED_NAME_HEADER=X-authentik-name`.
- **F2, F3** `tests/image-contract.sh` › start_and_variable_list_without_build_helper: `/opt/open-webui/bin` holds `start.py` alone, the list of the variables of Open WebUI holds more than 100 names with `OPENAI_API_KEY` and `WEBUI_SECRET_KEY`, `WEBUI_AUTH` is `true` and `ENABLE_SIGNUP` is `false`.
- **F3** `tests/compose-contract.sh` › litellm_key_from_secret_file: `OPENAI_API_KEY_FILE` names a Docker secret of the service, `OPENAI_API_KEY` is not set.
- **F6** `tests/compose-contract.sh` › data_volume_on_data_dir: the named volume sits on `/data`, the `VOLUME` and the `DATA_DIR` of the Dockerfile.
- **F6** `tests/image-contract.sh` › state_in_the_volume_data_writable_for_somebody: the image declares the volume `/data` only, `DATA_DIR` is `/data`, owned and writable by uid 100.
- **F7** `tests/image-contract.sh` › models_baked_in_outside_the_volume: the embedding model, the model of the leaderboard, whisper and the tokenizer lie in the image outside `/data`.
- **F8** `tests/image-contract.sh` › no_sh, no_sh_usr, no_bash, no_bash_usr, no_dash, no_busybox, no_perl, no_apt, no_dpkg, runs_as_somebody_uid_100_gid_1000_with_shared_access, ffmpeg_ffprobe_pandoc_run (each tool exits 0 with the libraries of the image), native_modules_import (torch, sentence_transformers, faster_whisper, chromadb, cv2, onnxruntime, av, soundfile, pydub, pypandoc and unstructured import).
- **F8** `tests/compose-contract.sh` › hardened_user_group_capabilities_privileges_init: `user: "100:1000"`, `group_add: ["500"]`, `cap_drop: [ALL]`, `security_opt: [no-new-privileges:true]`, `init: true`.
- **F9** `tests/image-contract.sh` › healthcheck_by_the_launcher.
- **F10** `tests/compose-contract.sh` › builds_mwaeckerlin_open_webui, deploy_pushes_every_built_image, workflow_calls_shared_build.
- **F10** `tests/workflow-contract.sh` of `mwaeckerlin/scratch` — the reusable workflow selects exactly the images a repository publishes; this repository calls it from `.github/workflows/docker.yml`.
- **F11** `tests/compose-contract.sh` › compose_renders, compose_renders_without_warning, port_8092_on_every_address_by_default, port_on_bind_address, docker-compose.yml_ports_bind_address, README.md_ports_bind_address, selftest_fixed_address_detected.

## Unit backend

`npm run test:unit` runs `tests/unit` with the Python test runner, warnings as errors.

- **F3** `tests/unit/test_start.py` › SecretsFromFiles: file becomes the variable, every file variable of Open WebUI is read, library and path variables stay untouched beside a secret (`AWS_SHARED_CREDENTIALS_FILE`, `AWS_CONFIG_FILE`, `AWS_WEB_IDENTITY_TOKEN_FILE`, `SSL_CERT_FILE`, `LDAP_CA_CERT_FILE`), both sources for one key stop the start, missing file stops the start and names it, empty file stops the start, a file that is no UTF-8 stops the start and names it, empty file variable is ignored; ListVariables: the variables of the source are listed and read back, a source without the required variables stops the build and names them.
- **F5** `tests/unit/test_start.py` › SecretKey: generated once into the data directory owner only, reused at the next start, a key another start linked first wins, an empty file that fills shortly after is read, a wider mode of a stored key is tightened, a given key wins and nothing is written, the deprecated JWT key wins as upstream, an empty stored key stops the start, a stored key that is no UTF-8 stops the start and names it, a read-only data directory stops the start and names it, a file system without hard links stops the start and names it.
- **F9** `tests/unit/test_start.py` › Health: healthy when the status is true, healthy past a proxy of the environment, unhealthy when the status is false, unhealthy on an error status, unhealthy without an answer.
- **F11** `tests/unit/test_start.py` › Command: upstream defaults on the fixed port, the variables of upstream's start script apply.
