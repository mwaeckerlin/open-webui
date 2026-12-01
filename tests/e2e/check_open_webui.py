"""End-to-end checks against the running open-webui image (tests/run-e2e.sh).

Runs in the test client container, which reaches open-webui, LiteLLM and the
stand-in for the chat model over a network without internet access. The keys
are test values of the stack.

    check_open_webui.py upgrade-before  the previous release embeds a knowledge
                                        base and a chat file with its local
                                        model
    check_open_webui.py upgrade-after   this release on that volume: neither
                                        is found before the reindex
    check_open_webui.py upgrade-reindexed  after `start.py --reindex`: both are
                                        found through LiteLLM
    check_open_webui.py upgrade-oidc-only  the container of the reindex has no
                                        header and no password sign-in
    check_open_webui.py refused-arm     a knowledge base with a document that
                                        the stand-in is then armed to have
                                        LiteLLM refuse until the knowledge
                                        search is embedded
    check_open_webui.py refused-after-a-failed-reindex  the reindex met the
                                        refusals and the knowledge base lost
                                        its vectors
    check_open_webui.py refused-after-the-repeated-reindex  its vectors are
                                        back
    check_open_webui.py first           page, health, sign-in with and without
                                        the trusted header, no model for a role
                                        user by default, no sign-up, chat,
                                        embeddings and transcription through
                                        LiteLLM with the key from the file
                                        secret; prints TOKEN <admin>
    check_open_webui.py database        no key in the data volume, the secret
                                        key stored there for the owner only
    check_open_webui.py restarted       after a restart with another key and
                                        address and BYPASS_MODEL_ACCESS_CONTROL
                                        true: the session of `first` is still
                                        valid, the role user sees the model,
                                        the sign-up stays closed, the header
                                        still creates users, chat, embeddings
                                        and transcription reach LiteLLM at the
                                        new address with the new key
"""
import json
import os
import re
import socket
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

URL = os.environ["OPEN_WEBUI_URL"].rstrip("/")
LITELLM = os.environ["LITELLM_URL"].rstrip("/")
STAND_IN = os.environ["STAND_IN_URL"].rstrip("/")
KEY_A = os.environ["E2E_LITELLM_KEY_A"]
KEY_B = os.environ["E2E_LITELLM_KEY_B"]
FIXTURES = "/opt/open-webui-tests/fixtures"
EMAIL = "X-authentik-email"
NAME = "X-authentik-name"
ADMIN = "admin@e2e.test"
USER = "user@e2e.test"
NEWCOMER = "newcomer@e2e.test"
INTRUDER = "intruder@e2e.test"
MODEL = "stand-in-model"
EMBEDDING_MODEL = "text-embedding-3-small"
SPEECH_MODEL = "whisper-1"
ANSWER = "The stand-in model answers 4711."
# what LiteLLM sends to the stand-in, see tests/e2e/litellm/config.yaml
STAND_IN_KEY = "e2e-stand-in-key"
HARBOUR = "Porto Vettore"
QUESTION = "Where do the fishing boats leave from in the morning?"
MOUNTAIN = "Piz Lunghin"
MOUNTAIN_QUESTION = "Which is the highest mountain above the test town?"
RIVER = "Aare"
RIVER_QUESTION = "Which river flows through the test town?"
# the address the refused `start.py --reindex` of tests/run-e2e.sh names
UNKNOWN = "unknown@e2e.test"
# whisper writes «ask not» or «asked not» for the same sample, depending on the CPU
SPEECH = re.compile(r"\bask(ed)? not what your country can do for you\b")
KNOWLEDGE = "Upgrade check"
# the document of tests/e2e/fixtures/refused.md ends in the marker the stand-in has LiteLLM refuse
REFUSED_MARKER = "E2E-REFUSED-INPUT"
REFUSED_KNOWLEDGE = "Refused input"
LIGHTHOUSE = "Faro Rosso"
LIGHTHOUSE_QUESTION = "What is the lighthouse on the test coast called?"

PASSED = 0
FAILED = 0


def check(name, condition, detail=""):
    global PASSED, FAILED
    if condition:
        PASSED += 1
        print(f"  PASS  {name}", flush=True)
    else:
        FAILED += 1
        print(f"  FAIL  {name}: {detail}", flush=True)


def request(method, url, body=None, headers=None, timeout=120, data=None):
    """Status, body text and headers of one request; HTTP errors are answers."""
    if data is None and body is not None:
        data = json.dumps(body).encode()
        headers = {"Content-Type": "application/json", **(headers or {})}
    call = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as response:
            return response.status, response.read().decode(), response.headers
    except urllib.error.HTTPError as error:
        text = error.read().decode()
        headers = error.headers
        error.close()
        return error.code, text, headers


def multipart(path, content_type):
    """The body and content type of a form with the file of path as `file`."""
    boundary = uuid.uuid4().hex
    with open(path, "rb") as handle:
        content = handle.read()
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
            f"filename=\"{os.path.basename(path)}\"\r\nContent-Type: {content_type}\r\n\r\n").encode()
    body += content + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"


def parsed(text):
    try:
        return json.loads(text)
    except ValueError:
        return {}


def words(text):
    return " ".join(re.findall(r"[a-z]+", text.lower()))


def sign_in(email, name=None):
    headers = {EMAIL: email}
    if name:
        headers[NAME] = urllib.parse.quote(name)
    status, text, response = request("POST", URL + "/api/v1/auths/signin", {"email": "", "password": ""}, headers)
    return status, parsed(text), response


def session(token, email):
    return {"Authorization": f"Bearer {token}", EMAIL: email}


def recorded():
    status, text, _ = request("GET", STAND_IN + "/e2e/requests")
    return parsed(text) if status == 200 else []


def litellm_calls(kind, model, at_least=0):
    """The calls of a kind (embedding, transcription) LiteLLM answered for the
    model. LiteLLM reports a call after its answer, so a count below at_least
    is read again for up to 30 seconds."""
    for _ in range(30):
        count = sum(1 for call in recorded() if kind in call.get("litellm", "") and call.get("model") == model
                    and call.get("outcome") == "success")
        if count >= at_least:
            break
        time.sleep(1)
    return count


def models(token, email, attempts=30):
    """The model ids the session sees; the model list loads in the background."""
    ids = []
    for _ in range(attempts):
        status, text, _ = request("GET", URL + "/api/models", headers=session(token, email))
        ids = [model.get("id") for model in parsed(text).get("data", [])] if status == 200 else []
        if MODEL in ids:
            break
        time.sleep(2)
    return ids


def users(token):
    status, text, _ = request("GET", URL + "/api/v1/users/all", headers=session(token, ADMIN))
    return [user.get("email") for user in parsed(text).get("users", [])] if status == 200 else [f"status {status}"]


def signup(name, token):
    """The sign-up with a password, which a request past Authentik could use, is refused and creates nobody."""
    status, text, _ = request("POST", URL + "/api/v1/auths/signup",
                              {"name": "Intruder", "email": INTRUDER, "password": "E2e-Password-1234!"})
    known = users(token)
    check(name, status == 403 and "token" not in parsed(text) and INTRUDER not in known and ADMIN in known,
          f"status {status}: {text[:200]}; users {known}")


def chat(token, email):
    status, text, _ = request("POST", URL + "/api/chat/completions",
                              {"model": MODEL, "stream": False,
                               "messages": [{"role": "user", "content": "Which number?"}]},
                              headers=session(token, email))
    choices = parsed(text).get("choices") or [{}]
    return status, (choices[0].get("message") or {}).get("content", ""), text


def upload(token, name, content_type="text/markdown", email=ADMIN):
    """The stored file after Open WebUI extracted and embedded it, or the error answer."""
    body, form = multipart(os.path.join(FIXTURES, name), content_type)
    status, text, _ = request("POST", URL + "/api/v1/files/?process=true&process_in_background=false", data=body,
                              headers={**session(token, email), "Content-Type": form}, timeout=300)
    if status != 200:
        return {"status": status, "detail": text[:300]}
    status, text, _ = request("GET", URL + f"/api/v1/files/{parsed(text).get('id')}", headers=session(token, email))
    return parsed(text)


def query(token, collections, question=QUESTION, k=1):
    status, text, _ = request("POST", URL + "/api/v1/retrieval/query/collection",
                              {"collection_names": collections, "query": question, "k": k},
                              headers=session(token, ADMIN), timeout=300)
    answer = parsed(text) if status == 200 else None
    documents = (answer.get("documents") or [[]])[0] if isinstance(answer, dict) else []
    return status, " ".join(document or "" for document in documents), text


def knowledge_base(token, name, files):
    """A knowledge base with the uploaded files; its id, or an empty string."""
    status, text, _ = request("POST", URL + "/api/v1/knowledge/create", {"name": name, "description": name},
                              headers=session(token, ADMIN))
    identifier = parsed(text).get("id", "")
    for file in files:
        status, text, _ = request("POST", URL + f"/api/v1/knowledge/{identifier}/file/add", {"file_id": file},
                                  headers=session(token, ADMIN), timeout=300)
        if status != 200:
            print(f"        adding {file} to {name}: status {status}: {text[:300]}", flush=True)
            return ""
    return identifier


def transcribe(token):
    body, form = multipart(os.path.join(FIXTURES, "jfk.wav"), "audio/wav")
    status, text, _ = request("POST", URL + "/api/v1/audio/transcriptions", data=body,
                              headers={**session(token, ADMIN), "Content-Type": form}, timeout=300)
    return status, parsed(text).get("text", ""), text


def litellm(key, path="/v1/models", body=None):
    return request("POST" if body is not None else "GET", LITELLM + path, body,
                   headers={"Authorization": f"Bearer {key}"})


def documents_and_speech(token, key, phase):
    """Embeddings and transcription of Open WebUI reach LiteLLM with the key of the phase."""
    status, text, _ = litellm(key, "/v1/embeddings", {"model": EMBEDDING_MODEL, "input": ["fishing boats"]})
    vector = ((parsed(text).get("data") or [{}])[0]).get("embedding") or []
    check(f"litellm_embeds_with_the_real_model{phase}",
          status == 200 and len(vector) == 768 and any(value != 0 for value in vector),
          f"status {status}, {len(vector)} dimensions: {text[:200]}")

    before = litellm_calls("embedding", EMBEDDING_MODEL)
    files = {name: upload(token, name) for name in ("harbour.md", "mountain.md", "river.md")}
    states = {name: ((file.get("data") or {}).get("status"), (file.get("data") or {}).get("error")) for name, file in files.items()}
    embedded = litellm_calls("embedding", EMBEDDING_MODEL, before + len(files)) - before
    check(f"documents_embedded_through_litellm{phase}",
          all(state == "completed" for state, _ in states.values()) and embedded >= len(files),
          f"{embedded} embedding calls of LiteLLM, {json.dumps(states)[:500]}")

    identifier = knowledge_base(token, f"Subjects{phase}", [file.get("id") for file in files.values()])
    status, found, text = query(token, [identifier])
    check(f"retrieval_finds_the_document_of_the_question{phase}",
          status == 200 and HARBOUR in found and "Piz Lunghin" not in found and "Aare" not in found,
          f"status {status}: {text[:400]}")

    before = litellm_calls("transcription", SPEECH_MODEL)
    status, transcript, text = transcribe(token)
    transcribed = litellm_calls("transcription", SPEECH_MODEL, before + 1) - before
    check(f"speech_transcribed_through_litellm{phase}",
          status == 200 and SPEECH.search(words(transcript)) and transcribed == 1,
          f"{transcribed} transcription calls of LiteLLM, status {status}: {text[:300]}")


def query_file(token, identifier, question=MOUNTAIN_QUESTION, email=ADMIN):
    """The search in the collection of one file, as the chat does for a file attached to it."""
    status, text, _ = request("POST", URL + "/api/v1/retrieval/query/doc",
                              {"collection_name": f"file-{identifier}", "query": question, "k": 1},
                              headers=session(token, email), timeout=300)
    answer = parsed(text) if status == 200 else None
    documents = ((answer or {}).get("documents") or [[]])[0] if isinstance(answer, dict) else []
    return status, " ".join(document or "" for document in documents), text


def own_file(token, email, name):
    """The id of the file of that name in the files of the user of email."""
    status, text, _ = request("GET", URL + "/api/v1/files/?content=false", headers=session(token, email))
    files = (parsed(text) or {}).get("items", []) if status == 200 else []
    return next((item.get("id") for item in files if item.get("filename") == name), "")


def previous_release_files(token, user_token):
    """The knowledge base and the chat file of the administrator, and the chat
    file of the role user, as the previous release stored them."""
    status, text, _ = request("GET", URL + "/api/v1/knowledge/", headers=session(token, ADMIN))
    answer = parsed(text) if status == 200 else {}
    items = answer.get("items", answer) if isinstance(answer, dict) else answer
    knowledge = next((item.get("id") for item in items or [] if isinstance(item, dict) and item.get("name") == KNOWLEDGE), "")
    return knowledge, own_file(token, ADMIN, "mountain.md"), own_file(user_token, USER, "river.md")


def signed_in(email, name):
    status, answer, _ = sign_in(email, name)
    return answer.get("token", "") if isinstance(answer, dict) else ""


def upgrade_before():
    status, admin, _ = sign_in(ADMIN, "E2E Admin")
    token = admin.get("token", "")
    check("previous_release_signs_in_the_administrator", status == 200 and admin.get("role") == "admin",
          f"status {status}: {json.dumps(admin)[:300]}")
    file = upload(token, "harbour.md")
    identifier = knowledge_base(token, KNOWLEDGE, [file.get("id")])
    status, found, text = query(token, [identifier])
    check("previous_release_finds_the_document_with_its_local_model", status == 200 and HARBOUR in found,
          f"knowledge {identifier!r}, status {status}: {text[:400]}")
    # a file of a chat: stored and embedded into its own collection, in no knowledge base
    chat_file = upload(token, "mountain.md")
    status, found, text = query_file(token, chat_file.get("id"))
    check("previous_release_finds_the_chat_file_with_its_local_model", status == 200 and MOUNTAIN in found,
          f"file {chat_file.get('id')!r}, status {status}: {text[:400]}")
    # the chat file of a role user, which the file list of the administrator
    # leaves out with BYPASS_ADMIN_ACCESS_CONTROL=false
    user_token = signed_in(USER, "E2E User")
    user_file = upload(user_token, "river.md", email=USER)
    status, found, text = query_file(user_token, user_file.get("id"), RIVER_QUESTION, USER)
    check("previous_release_finds_the_chat_file_of_a_role_user", status == 200 and RIVER in found,
          f"file {user_file.get('id')!r}, status {status}: {text[:400]}")


def upgrade_after():
    """This release on the volume of the previous one, before the reindex: the
    vectors of the old model do not match the embedding model of LiteLLM."""
    token, user_token = signed_in(ADMIN, "E2E Admin"), signed_in(USER, "E2E User")
    knowledge, chat_file, user_file = previous_release_files(token, user_token)
    check("knowledge_base_and_chat_files_of_the_previous_release_kept", bool(knowledge and chat_file and user_file),
          f"knowledge {knowledge!r}, chat file {chat_file!r}, chat file of the role user {user_file!r}")
    status, found, text = query(token, [knowledge])
    print(f"        knowledge base before the reindex: status {status}: {text[:300]}", flush=True)
    check("knowledge_base_not_found_before_the_reindex", HARBOUR not in found, f"status {status}: {text[:400]}")
    status, found, text = query_file(token, chat_file)
    print(f"        chat file before the reindex: status {status}: {text[:300]}", flush=True)
    check("chat_file_not_found_before_the_reindex", MOUNTAIN not in found, f"status {status}: {text[:400]}")
    status, found, text = query_file(user_token, user_file, RIVER_QUESTION, USER)
    check("chat_file_of_the_role_user_not_found_before_the_reindex", RIVER not in found, f"status {status}: {text[:400]}")
    # the administrator's list of files leaves out the file of the role user
    files = request("GET", URL + "/api/v1/files/?content=false", headers=session(token, ADMIN))[1]
    check("administrator_lists_only_own_files", "river.md" not in files and "mountain.md" in files, files[:300])


def upgrade_reindexed():
    """After `start.py --reindex`: the knowledge base and both chat files are
    found with the vectors of LiteLLM, and the refused runs created nobody."""
    token, user_token = signed_in(ADMIN, "E2E Admin"), signed_in(USER, "E2E User")
    knowledge, chat_file, user_file = previous_release_files(token, user_token)
    status, found, text = query(token, [knowledge])
    check("reindexed_knowledge_base_found_through_litellm", status == 200 and HARBOUR in found,
          f"status {status}: {text[:400]}")
    status, found, text = query_file(token, chat_file)
    check("reindexed_chat_file_found_through_litellm", status == 200 and MOUNTAIN in found,
          f"status {status}: {text[:400]}")
    status, found, text = query_file(user_token, user_file, RIVER_QUESTION, USER)
    check("reindexed_chat_file_of_the_role_user_found_through_litellm", status == 200 and RIVER in found,
          f"status {status}: {text[:400]}")
    known = users(token)
    check("refused_reindex_created_no_account", UNKNOWN not in known and ADMIN in known and USER in known,
          f"users {known}")


def upgrade_oidc_only():
    """The container of the reindex without a trusted header and without the
    password sign-in and the login form: no sign-in works there, so the
    reindex cannot depend on one."""
    status, answer, _ = sign_in(ADMIN)
    check("oidc_only_header_sign_in_refused", status >= 400 and not answer.get("token"),
          f"status {status}: {json.dumps(answer)[:300]}")
    status, text, _ = request("POST", URL + "/api/v1/auths/signin", {"email": ADMIN, "password": "x"})
    check("oidc_only_password_sign_in_refused", status >= 400 and not parsed(text).get("token"),
          f"status {status}: {text[:300]}")


def refusals(body=None):
    """The state of the refusals of the stand-in, armed with body."""
    status, text, _ = request("POST" if body is not None else "GET", STAND_IN + "/e2e/refusals", body)
    return parsed(text) if status == 200 else {}


def lighthouse(token):
    """The text found in the knowledge base of the refused document."""
    identifier = next((item.get("id") for item in knowledge_bases(token) if item.get("name") == REFUSED_KNOWLEDGE), "")
    status, found, text = query(token, [identifier], LIGHTHOUSE_QUESTION)
    return status, found, text


def knowledge_bases(token):
    status, text, _ = request("GET", URL + "/api/v1/knowledge/", headers=session(token, ADMIN))
    answer = parsed(text) if status == 200 else {}
    return [item for item in (answer.get("items", answer) if isinstance(answer, dict) else answer) or []
            if isinstance(item, dict)]


def refused_arm():
    """A knowledge base with a document, embedded and found, and then the
    stand-in armed to have LiteLLM refuse every embedding of its text until the
    knowledge search embeds the name of the knowledge base: the reindex of Open
    WebUI of the knowledge bases meets the refusals, and the embedding of each
    file by the command comes after the knowledge search."""
    token = signed_in(ADMIN, "E2E Admin")
    file = upload(token, "refused.md")
    identifier = knowledge_base(token, REFUSED_KNOWLEDGE, [file.get("id")])
    status, found, text = lighthouse(token)
    check("refused_document_found_in_its_knowledge_base_before_the_reindex",
          bool(identifier) and status == 200 and LIGHTHOUSE in found, f"knowledge {identifier!r}, status {status}: {text[:300]}")
    armed = refusals({"marker": REFUSED_MARKER, "until": REFUSED_KNOWLEDGE})
    check("stand_in_armed_to_refuse_the_document_until_the_knowledge_search_is_embedded",
          armed.get("armed") is True and armed.get("refused") == 0, json.dumps(armed))


def refused_after_a_failed_reindex():
    """The knowledge base lost its vectors in the reindex, which is why the
    command failed."""
    token = signed_in(ADMIN, "E2E Admin")
    spent = refusals()
    check("reindex_met_the_refusals_and_reached_the_knowledge_search",
          spent.get("refused", 0) >= 1 and spent.get("armed") is False, json.dumps(spent))
    status, found, text = lighthouse(token)
    check("knowledge_base_without_vectors_after_the_failed_reindex", LIGHTHOUSE not in found, f"status {status}: {text[:300]}")


def refused_after_the_repeated_reindex():
    token = signed_in(ADMIN, "E2E Admin")
    status, found, text = lighthouse(token)
    check("knowledge_base_found_again_after_the_repeated_reindex", status == 200 and LIGHTHOUSE in found,
          f"status {status}: {text[:300]}")


def first():
    status, text, _ = request("GET", URL + "/")
    check("page_served", status == 200 and "<title>Open WebUI</title>" in text, f"status {status}: {text[:200]}")

    status, text, _ = request("GET", URL + "/health")
    check("health_answers", status == 200 and parsed(text).get("status") is True, f"status {status}: {text}")

    status, text, response = request("POST", URL + "/api/v1/auths/signin", {"email": "", "password": ""})
    check("signin_without_header_refused",
          status == 400 and "token" not in parsed(text) and "token=" not in (response.get("Set-Cookie") or ""),
          f"status {status}: {text[:200]}")

    status, text, _ = request("GET", URL + "/api/v1/auths/")
    check("api_without_session_refused", status == 401, f"status {status}: {text[:200]}")

    status, admin, response = sign_in(ADMIN, "E2E Admin")
    token = admin.get("token", "")
    check("signin_with_header_first_user_is_admin",
          status == 200 and token and admin.get("email") == ADMIN and admin.get("role") == "admin"
          and admin.get("name") == "E2E Admin" and "token=" in (response.get("Set-Cookie") or ""),
          f"status {status}: {json.dumps(admin)[:300]}")

    status, text, _ = request("GET", URL + "/api/v1/auths/", headers=session(token, ADMIN))
    check("session_of_the_header_user", status == 200 and parsed(text).get("email") == ADMIN,
          f"status {status}: {text[:200]}")

    status, text, _ = request("GET", URL + "/api/v1/auths/", headers=session(token, USER))
    check("session_with_another_header_user_refused", status == 401, f"status {status}: {text[:200]}")

    status, user, _ = sign_in(USER)
    check("signin_with_header_new_user_gets_role_user",
          status == 200 and user.get("email") == USER and user.get("role") == "user" and user.get("name") == USER,
          f"status {status}: {json.dumps(user)[:300]}")

    ids = models(token, ADMIN)
    check("models_from_the_openai_connection", MODEL in ids, f"models: {ids}")
    # the image default BYPASS_MODEL_ACCESS_CONTROL=false: no grant, no model
    ids = models(user.get("token", ""), USER, attempts=1) if MODEL in ids else ids
    check("models_hidden_from_role_user_by_default", user.get("token") and MODEL not in ids, f"models: {ids}")

    signup("signup_refused", token)

    status, content, text = chat(token, ADMIN)
    check("chat_answered_by_the_backend", status == 200 and content == ANSWER, f"status {status}: {text[:300]}")

    calls = [call for call in recorded() if call.get("path", "").endswith("/chat/completions")]
    check("chat_reaches_the_model_through_litellm",
          calls and all(call["authorization"] == f"Bearer {STAND_IN_KEY}" for call in calls),
          json.dumps(calls)[:500])
    status_wrong, _, _ = litellm("e2e-wrong-key")
    status_right, _, _ = litellm(KEY_A)
    # LiteLLM refuses an unknown key with 401, or with 400 as main-latest did on 2026-11-30
    check("litellm_accepts_the_key_of_the_file_secret_alone", status_wrong in (400, 401) and status_right == 200,
          f"wrong key {status_wrong}, key a {status_right}")

    documents_and_speech(token, KEY_A, "")
    leaderboard(token)
    print(f"TOKEN {token}", flush=True)


def leaderboard(token):
    """A rating of the arena reaches the leaderboard, with and without a topic search."""
    status, text, _ = request("POST", URL + "/api/v1/evaluations/feedback",
                              {"type": "rating", "data": {"rating": 1, "model_id": MODEL,
                                                          "sibling_model_ids": ["e2e-other-model"],
                                                          "tags": ["harbour"]}},
                              headers=session(token, ADMIN))
    check("rating_stored", status == 200, f"status {status}: {text[:200]}")
    for name, path in (("leaderboard_ranks_the_rated_models", "/api/v1/evaluations/leaderboard"),
                       ("leaderboard_answers_a_topic_search",
                        "/api/v1/evaluations/leaderboard?query=" + urllib.parse.quote("fishing boats"))):
        status, text, _ = request("GET", URL + path, headers=session(token, ADMIN))
        entries = {entry.get("model_id"): entry for entry in parsed(text).get("entries", [])} if status == 200 else {}
        winner = entries.get(MODEL, {})
        check(name, winner.get("won") == 1 and winner.get("rating", 0) > 1000
              and entries.get("e2e-other-model", {}).get("lost") == 1
              and winner.get("top_tags") == [{"tag": "harbour", "count": 1}],
              f"status {status}: {text[:300]}")


def database():
    found = []
    for top, _, files in os.walk("/data"):
        for name in files:
            path = os.path.join(top, name)
            with open(path, "rb") as handle:
                content = handle.read()
            if KEY_A.encode() in content or KEY_B.encode() in content:
                found.append(path)
    check("litellm_key_not_stored_in_the_data_volume", os.path.exists("/data/webui.db") and not found,
          f"the key stands in {found}")
    path = "/data/.webui_secret_key"
    mode = stat.S_IMODE(os.stat(path).st_mode) if os.path.exists(path) else None
    check("secret_key_generated_into_the_data_volume_owner_only", mode == 0o600, f"mode {mode}")


def restarted():
    token = os.environ["E2E_TOKEN"]
    status, text, _ = request("GET", URL + "/api/v1/auths/", headers=session(token, ADMIN))
    check("session_survives_a_new_container", status == 200 and parsed(text).get("email") == ADMIN,
          f"status {status}: {text[:200]}")

    ids = models(token, ADMIN)
    check("models_from_the_changed_url", MODEL in ids, f"models: {ids}")

    # this container runs with BYPASS_MODEL_ACCESS_CONTROL=true
    status, user, _ = sign_in(USER)
    ids = models(user.get("token", ""), USER)
    check("models_visible_to_role_user_with_bypass", status == 200 and MODEL in ids, f"models: {ids}")

    # the settings start from the environment again: the sign-up stays closed
    signup("signup_refused_after_a_new_start", token)
    status, newcomer, _ = sign_in(NEWCOMER)
    check("header_signin_still_creates_new_users",
          status == 200 and newcomer.get("role") == "user" and NEWCOMER in users(token),
          f"status {status}: {json.dumps(newcomer)[:300]}")

    status, content, text = chat(token, ADMIN)
    check("chat_answered_after_the_restart", status == 200 and content == ANSWER, f"status {status}: {text[:300]}")

    try:
        socket.getaddrinfo("litellm", 4000)
        gone = False
    except socket.gaierror:
        gone = True
    status_a, _, _ = litellm(KEY_A)
    status_b, _, _ = litellm(KEY_B)
    check("changed_key_and_url_take_effect_at_the_next_start",
          gone and status_a in (400, 401) and status_b == 200,
          f"first address gone {gone}, key a {status_a}, key b {status_b}")

    documents_and_speech(token, KEY_B, "_after_the_restart")


def main():
    phase = sys.argv[1]
    {"upgrade-before": upgrade_before, "upgrade-after": upgrade_after, "upgrade-reindexed": upgrade_reindexed,
     "upgrade-oidc-only": upgrade_oidc_only, "refused-arm": refused_arm,
     "refused-after-a-failed-reindex": refused_after_a_failed_reindex,
     "refused-after-the-repeated-reindex": refused_after_the_repeated_reindex,
     "first": first, "database": database, "restarted": restarted}[phase]()
    print(f"==> {phase}: {PASSED} passed, {FAILED} failed", flush=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
