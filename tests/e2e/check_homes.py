"""End-to-end checks of the per-user homes (tests/run-homes.sh).

Runs as uid 100 with group 500 in the test client container, which mounts the
data volume, the homes and the state the phases hand on, and reaches the
header container, the homes container and Keycloak over the internal network.
The homes grant access through group 500 alone: their owner is uid 1000.

    check_homes.py layout    the homes as their administrator created them
    check_homes.py legacy    the deployment with the trusted header: alice, the
                             first account and administrator, and frank, a
                             role user, upload files into the data directory;
                             alice opens the file of frank and stores a
                             webhook for every user. frank signs in through
                             OpenID Connect only in the phase end. erin signs
                             in through OpenID Connect, which names her
                             account by her claim `sub`.
    check_homes.py homes     the deployment with the homes and OpenID Connect:
                             the account of alice is merged, bob is new; every
                             upload lands in the home of its owner, nobody
                             reaches the file of another, a home that is a
                             link or missing refuses the upload, the files of
                             the data directory stay and a moved one is found;
                             erin signs in to her account of the claim `sub`
                             and eve with her address does not, and a new
                             person with the user name of a deleted one gets
                             no sign-in to the account of that name
    check_homes.py end       the administrator reaches no knowledge base of
                             bob and no file of bob on any route: no other
                             sign-in, no forged token, no processing, no chat,
                             no image, no folder, no note, no upload into a
                             knowledge base of bob; he refuses the Python code
                             of administrators and a body above the limit; a
                             knowledge base bob shares with her for writing
                             loses no file of bob when she removes, resets or
                             cleans it up; deleting all files, the reset of
                             the uploads and the reset of the vector database
                             are refused; every file stays on disk and its
                             owner opens it; a recording of bob lands in his
                             home and nobody else finds it; the administrator
                             reaches no note, folder or channel of bob by id,
                             by list, over the Socket.IO server or through a
                             chat, a folder of bob sends the model nothing,
                             and what bob shares she reads as a user; no
                             e-mail address, LDAP setting or address shared
                             in the identity provider signs anybody in to
                             another account; a link bob places while the
                             provider answers a speech, a recording or the
                             transcript of an upload leaves the file of
                             alice it names unchanged; a recording that
                             cannot be kept answers 500 with the cause; the
                             settings the administrator reads, the form of
                             the sign-in included, carry no client secret of
                             the sign-in, and saving that form with an empty
                             or no secret keeps it; the administrator reaches
                             no model, canvas or artifact of bob, reads no
                             settings of bob or frank among the accounts,
                             deletes no models of all users, opens no viewer
                             of the vector database, installs no Open
                             Terminal on the host, names no file of bob as a
                             picture, sets no webhook for other users, and
                             the webhook for every user she stored before
                             the homes delivers no event of bob; she reaches
                             her own Open Terminal instance and none of bob,
                             reads
                             no tag of bob in the leaderboard or the overview
                             of a model, and keeps the functions of the Admin
                             Panel and her own notes over the socket; she and
                             every user chat with a model of the connection
                             that has no record; the page of an artifact
                             lands in the home of its owner; a file of a home
                             replaced by a link is not read, a directory
                             replaced by a link is neither read nor deleted
    check_homes.py bypass    with BYPASS_MODEL_ACCESS_CONTROL=true, which the
                             homes set to false, the administrator and every
                             user chat with a model of the connection that
                             has no record, and another user reaches no
                             model of the workspace of bob and no model of
                             the connection the administrator stored
                             without a grant
    check_homes.py code      with OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true the
                             administrator adds a function and a tool
    check_homes.py access    with OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true and
                             ENABLE_ADMIN_CHAT_ACCESS=true the administrator
                             reads the chats of bob

A phase runs past a failed step: the state it hands on names None for what an
earlier phase did not reach, and a part of the phase that ends in an exception
fails its own check, so every later case reports its result.
"""
import contextlib
import html
import http.cookiejar
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid

import jwt

# the helpers of check_open_webui read the addresses of the stack of
# tests/run-e2e.sh at import; this stack has no LiteLLM
for variable, value in {"OPEN_WEBUI_URL": "http://homes:8080", "LITELLM_URL": "http://unused:4000",
                        "STAND_IN_URL": "http://stand-in:8000", "E2E_LITELLM_KEY_A": "",
                        "E2E_LITELLM_KEY_B": ""}.items():
    os.environ.setdefault(variable, value)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_open_webui  # noqa: E402
from check_open_webui import MODEL, check, multipart, parsed, recorded, request  # noqa: E402
from stand_in import FILTER_PATH, TRANSCRIPT, UNSTORED  # noqa: E402

HEADER = "http://header:8080"
HOMES = "http://homes:8080"
ROOT = "/home"
SUBDIRECTORY = "ai/open-webui"
UPLOADS = "/data/uploads"
# where upstream keeps the recordings it transcribes, below its cache directory
RECORDINGS = "audio/transcriptions"
SHARED_RECORDINGS = "/data/cache/" + RECORDINGS
# Open WebUI 0.14.1 converts the PCM recording of jfk.wav to <name>_converted.mp3
# before it sends it to the provider, and writes the transcript beside the
# conversion as <name>_converted.json
CONVERTED = ("_converted.mp3", "_converted.json")
# the address below the stand-in of the webhook for every user the administrator
# stores before the homes
LEGACY_HOOK = "/e2e-hook/before-the-homes"


def converted(stem):
    """The files Open WebUI writes beside the recording <stem>.wav: its conversion and its transcript."""
    return [stem + suffix for suffix in CONVERTED]
STATE = "/state/homes.json"
FIXTURES = "/opt/open-webui-tests/fixtures"
# an image the image under test carries
IMAGE = "/app/backend/open_webui/static/favicon.png"
# the most the Guard reads of a request of an administrator, OPEN_WEBUI_HOMES_BODY_LIMIT of the stack
BODY_LIMIT = 65536
PASSWORD = os.environ["HOMES_PASSWORD"]
KEYCLOAK = "http://keycloak:8080"
KEYCLOAK_PASSWORD = os.environ["HOMES_KEYCLOAK_PASSWORD"]
# the claim `sub` Keycloak signs into the ID token of erin and heidi, their ids in the realm
ERIN_SUB = "6f1d3c2a-8b4e-4f7a-9c1d-2e3f4a5b6c7d"
HEIDI_SUB = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"
DATABASE = "/data/webui.db"
GROUP = 500
LOGIN_FORM = re.compile(r"<form\b[^>]*\bid=\"kc-form-login\"[^>]*>")
ACTION = re.compile(r"\baction=\"([^\"]+)\"")


class State(dict):
    """The state the phases hand on. A key an earlier phase did not reach is
    None, so a phase runs past a failed step and each check that needs the key
    fails on its own."""

    def __missing__(self, key):
        return None


def load_state():
    with open(STATE, encoding="utf-8") as handle:
        state = State(json.load(handle))
    state["files"] = State(state["files"] or {})
    return state


def save_state(state):
    with open(STATE, "w", encoding="utf-8") as handle:
        json.dump(state, handle)


def stored(path):
    with open(path, "rb") as handle:
        return handle.read()


def fixture(name):
    return stored(os.path.join(FIXTURES, name))


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def home_file(user, file_id, name):
    return os.path.join(ROOT, user, SUBDIRECTORY, f"{file_id}_{name}")


def legacy_file(file_id, name):
    return os.path.join(UPLOADS, f"{file_id}_{name}")


def listing(directory):
    found = []
    for top, directories, files in os.walk(directory):
        found.extend(os.path.join(top, name) for name in directories + files)
    return sorted(found)


def upload(base, token, name, process=False, content_type="text/markdown", path=None):
    """Status, id and answer of an upload of a fixture, or of the file at path; with
    process Open WebUI extracts and embeds the text before it answers."""
    body, form = multipart(path or os.path.join(FIXTURES, name), content_type)
    query = "process=true&process_in_background=false" if process else "process=false"
    status, text, _ = request("POST", base + f"/api/v1/files/?{query}", data=body,
                              headers={**bearer(token), "Content-Type": form}, timeout=300)
    return status, parsed(text).get("id") if status == 200 else None, text[:300]


def upload_into(token, name, knowledge_id):
    """Status and answer of an upload whose metadata names the knowledge base it goes into."""
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"metadata\"\r\n\r\n"
            f"{json.dumps({'knowledge_id': knowledge_id})}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{name}\"\r\n"
            "Content-Type: text/markdown\r\n\r\n").encode() + fixture(name) + f"\r\n--{boundary}--\r\n".encode()
    status, text, _ = request("POST", HOMES + "/api/v1/files/?process=false", data=body,
                              headers={**bearer(token), "Content-Type": f"multipart/form-data; boundary={boundary}"})
    return status, text[:300]


def extracted(token, file_id):
    """The text Open WebUI extracted from a file and keeps in its record."""
    status, text, _ = request("GET", HOMES + f"/api/v1/files/{file_id}/data/content", headers=bearer(token))
    return parsed(text).get("content", "") if status == 200 else f"status {status}: {text[:200]}"


def model_ready(token):
    """Whether the session sees the stand-in model; Open WebUI loads the model
    list in the background, here for up to 30 tries of 2 seconds."""
    for _ in range(30):
        status, text, _ = request("GET", HOMES + "/api/models", headers=bearer(token))
        if status == 200 and MODEL in [model.get("id") for model in parsed(text).get("data", [])]:
            return True
        time.sleep(2)
    return False


def ask(token, content, files=None):
    """Status and answer of a chat of one message with the stand-in model, the
    images of the chat request the stand-in received, and the raw answer."""
    body = {"model": MODEL, "stream": False, "params": {"function_calling": "legacy"},
            "messages": [{"role": "user", "content": content}]}
    if files:
        body["files"] = files
    status, text, _ = request("POST", HOMES + "/api/chat/completions", body, bearer(token))
    choices = (parsed(text).get("choices") if status == 200 else None) or [{}]
    calls = [call for call in recorded() if call.get("path", "").endswith("/chat/completions")]
    return status, (choices[0].get("message") or {}).get("content") or "", \
        calls[-1].get("images", []) if calls else [], text[:300]


def with_image(file_id):
    return [{"type": "text", "text": "What does the picture show?"},
            {"type": "image_url", "image_url": {"url": f"/api/v1/files/{file_id}/content"}}]


def note_with(file_id):
    """A note that attaches the file."""
    return {"title": f"With {file_id}", "data": {"content": {
        "json": {"type": "doc", "content": [{"type": "fileAttachment", "attrs": {"id": file_id, "name": file_id}}]},
        "html": "", "md": ""}}}


def content(base, token, file_id):
    status, text, _ = request("GET", base + f"/api/v1/files/{file_id}/content", headers=bearer(token))
    return status, text


def me(base, token):
    status, text, _ = request("GET", base + "/api/v1/auths/", headers=bearer(token))
    return parsed(text) if status == 200 else {"status": status, "detail": text[:200]}


def new_chat(base, token, title):
    status, text, _ = request("POST", base + "/api/v1/chats/new", {"chat": {"title": title, "messages": []}},
                              bearer(token))
    return parsed(text).get("id") if status == 200 else None


def new_knowledge(token, name):
    status, text, _ = request("POST", HOMES + "/api/v1/knowledge/create", {"name": name, "description": name},
                              bearer(token))
    return (parsed(text).get("id") if status == 200 else None), f"status {status}: {text[:200]}"


def chats(base, token):
    status, text, _ = request("GET", base + "/api/v1/chats/", headers=bearer(token))
    return [chat.get("id") for chat in parsed(text)] if status == 200 and text.startswith("[") else []


def header_sign_in(email, name):
    status, text, _ = request("POST", HEADER + "/api/v1/auths/signin", {"email": "", "password": ""},
                              {"X-authentik-email": email, "X-authentik-name": name})
    return parsed(text) if status == 200 else {"status": status, "detail": text[:200]}


class InternalHttp(http.cookiejar.DefaultCookiePolicy):
    """Keycloak marks its cookies Secure, and the stack speaks HTTP on its
    internal network, so the client returns them over HTTP as well."""

    def return_ok_secure(self, cookie, request):
        return True


def oidc_landing(username, base):
    """A sign-in through OpenID Connect: the login of Open WebUI redirects to
    Keycloak, the user posts the login form there, Keycloak redirects to the
    callback of Open WebUI, which sets the cookie `token` on success and
    redirects to /auth, with the parameter `error` on a refusal. The token or
    None, the address the sign-in ended at, and what went wrong before it got
    there or None."""
    jar = http.cookiejar.CookieJar(InternalHttp())
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(jar))
    try:
        with opener.open(base + "/oauth/oidc/login", timeout=120) as response:
            page, at = response.read().decode(), response.geturl()
        form = LOGIN_FORM.search(page)
        action = ACTION.search(form.group(0)) if form else None
        if not action:
            return None, at, f"no login form of Keycloak at {at}: {page[:300]}"
        data = urllib.parse.urlencode({"username": username, "password": PASSWORD, "credentialId": ""}).encode()
        with opener.open(urllib.request.Request(html.unescape(action.group(1)), data=data, method="POST"),
                         timeout=120) as response:
            response.read()
            landed = response.geturl()
    except OSError as error:
        return None, None, f"the sign-in of {username} failed: {error}"
    return next((cookie.value for cookie in jar if cookie.name == "token"), None), landed, None


def oidc_sign_in(username, base=HOMES):
    """The session token of a sign-in through OpenID Connect at base, or None and what went wrong."""
    token, landed, problem = oidc_landing(username, base)
    if problem:
        return None, problem
    if not token or not landed.startswith(base + "/auth") or "error=" in landed:
        return None, f"the sign-in of {username} ended at {landed} with {'a' if token else 'no'} token"
    return token, landed


def refused_sign_in(username):
    """The error a sign-in through OpenID Connect at the homes ends with on the
    page /auth of Open WebUI, with no token, or None and what happened instead."""
    token, landed, problem = oidc_landing(username, HOMES)
    error = urllib.parse.parse_qs(urllib.parse.urlparse(landed or "").query).get("error", [None])[0]
    if problem or token or not landed.startswith(HOMES + "/auth") or not error:
        return None, problem or f"the sign-in of {username} ended at {landed} with {'a' if token else 'no'} token"
    return error, landed


def exchanged_token(username):
    """Status and answer of upstream's token exchange at the homes for the access
    token Keycloak hands username through the client `exchange` of the realm."""
    form = urllib.parse.urlencode({"grant_type": "password", "client_id": "exchange", "username": username,
                                   "password": PASSWORD, "scope": "openid profile email"}).encode()
    status, text, _ = request("POST", KEYCLOAK + "/realms/open-webui/protocol/openid-connect/token", data=form,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
    if status != 200:
        return status, f"no access token of {username} from Keycloak: {text[:200]}"
    status, text, _ = request("POST", HOMES + "/api/v1/auths/oauth/oidc/token/exchange",
                              {"token": parsed(text).get("access_token")})
    return status, text


def stored_oauth(user_id):
    """The subjects the database of Open WebUI holds for the account, as upstream stores them in `user.oauth`."""
    with contextlib.closing(sqlite3.connect(DATABASE, timeout=60)) as database:
        row = database.execute('SELECT oauth FROM "user" WHERE id = ?', (user_id,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def accounts_with_address(email):
    with contextlib.closing(sqlite3.connect(DATABASE, timeout=60)) as database:
        return database.execute('SELECT count(*) FROM "user" WHERE email = ?', (email,)).fetchone()[0]


def keycloak_admin(method, path, body=None):
    """Status and answer of a request of the administrator of Keycloak to its admin API of the realm."""
    form = urllib.parse.urlencode({"grant_type": "password", "client_id": "admin-cli", "username": "admin",
                                   "password": KEYCLOAK_PASSWORD}).encode()
    status, text, _ = request("POST", KEYCLOAK + "/realms/master/protocol/openid-connect/token", data=form,
                              headers={"Content-Type": "application/x-www-form-urlencoded"})
    if status != 200:
        return status, f"no token of the administrator of Keycloak: {text[:200]}"
    status, text, _ = request(method, KEYCLOAK + f"/admin/realms/open-webui{path}", body,
                              {"Authorization": f"Bearer {parsed(text).get('access_token')}"})
    return status, text


def layout():
    """The homes as their administrator created them, before Open WebUI starts."""
    root = os.lstat(ROOT)
    check("homes_reached_through_group_500", root.st_gid == GROUP and stat.S_IMODE(root.st_mode) == 0o2770,
          f"uid {root.st_uid} gid {root.st_gid} mode {oct(stat.S_IMODE(root.st_mode))}")
    for name in ("alice", "bob", "erin"):
        info = os.lstat(os.path.join(ROOT, name))
        check(f"home_of_{name}_owned_by_uid_1000_group_500_mode_2770",
              stat.S_ISDIR(info.st_mode) and (info.st_uid, info.st_gid) == (1000, GROUP)
              and stat.S_IMODE(info.st_mode) == 0o2770,
              f"uid {info.st_uid} gid {info.st_gid} mode {oct(stat.S_IMODE(info.st_mode))}")
        check(f"home_of_{name}_is_empty", listing(os.path.join(ROOT, name)) == [], listing(os.path.join(ROOT, name)))
    carol = os.path.join(ROOT, "carol")
    check("home_of_carol_is_a_link_to_the_home_of_alice",
          os.path.islink(carol) and os.readlink(carol) == os.path.join(ROOT, "alice"))
    check("dave_has_no_home", not os.path.lexists(os.path.join(ROOT, "dave")))
    check("the_check_runs_as_uid_100_group_500", (os.getuid(), os.getgid()) == (100, GROUP),
          f"uid {os.getuid()} gid {os.getgid()}")


def legacy():
    """The deployment before the homes: the files go to the data directory."""
    alice = header_sign_in("alice@e2e.test", "Alice")
    check("alice_is_the_first_account_and_administrator", alice.get("role") == "admin", alice)
    frank = header_sign_in("frank@e2e.test", "Frank")
    check("frank_is_a_role_user", frank.get("role") == "user", frank)
    state = {"alice": alice.get("id"), "frank": frank.get("id"), "files": {}}
    state["chat"] = new_chat(HEADER, alice.get("token"), "Before the homes")
    check("alice_starts_a_chat", state["chat"] in chats(HEADER, alice.get("token")), state["chat"])
    for owner, account, name in (("alice", alice, "harbour.md"), ("alice", alice, "river.md"),
                                 ("alice", alice, "mountain.md"), ("frank", frank, "river.md")):
        status, file_id, text = upload(HEADER, account.get("token"), name)
        state["files"][f"{owner}-{name}"] = file_id
        path = legacy_file(file_id, name)
        check(f"without_the_homes_the_file_{name}_of_{owner}_lands_in_the_data_directory",
              status == 200 and os.path.isfile(path), f"status {status}: {text}; {path}")
    status, text = content(HEADER, alice.get("token"), state["files"]["frank-river.md"])
    check("without_the_homes_the_administrator_opens_the_file_of_a_role_user",
          status == 200 and text.encode() == fixture("river.md"), f"status {status}: {text[:200]}")
    # LDAP stays off: the setting is stored in the data volume the homes take over
    status, text, _ = request("POST", HEADER + "/api/v1/auths/admin/config/ldap", {"enable_ldap": False},
                              bearer(alice.get("token")))
    check("without_the_homes_the_administrator_sets_the_sign_in_through_ldap", status == 200,
          f"status {status}: {text[:200]}")
    # a webhook of every event of every user, stored before the homes: the homes
    # take it over in the data volume and deliver it no event of another user
    status, text, _ = request("POST", HEADER + "/api/events/webhooks",
                              {"name": "Every user before the homes", "url": f"http://stand-in:8000{LEGACY_HOOK}",
                               "events": ["*"], "targets": None}, bearer(alice.get("token")))
    stored_hook = parsed(text) if status == 200 else {}
    check("without_the_homes_the_administrator_sets_a_webhook_for_every_user",
          stored_hook.get("id") and stored_hook.get("targets") is None, f"status {status}: {text[:200]}")
    state["legacy_webhook"] = stored_hook.get("id")
    # a group channel of frank with a webhook of the administrator, which upstream
    # lets every administrator create in every channel; with the homes it posts
    # only while she manages the channel, as the webhook of a user does
    status, text, _ = request("POST", HEADER + "/api/v1/channels/create",
                              {"name": "of-frank-before-the-homes", "type": "group"}, bearer(frank.get("token")))
    channel = parsed(text).get("id") if status == 200 else None
    check("without_the_homes_frank_creates_a_group_channel", channel, f"status {status}: {text[:200]}")
    status, text, _ = request("POST", HEADER + f"/api/v1/channels/{channel}/webhooks/create",
                              {"name": "Of the administrator before the homes"}, bearer(alice.get("token")))
    channel_hook = parsed(text) if status == 200 else {}
    check("without_the_homes_the_administrator_creates_a_webhook_in_the_channel_of_frank",
          channel and channel_hook.get("id") and channel_hook.get("token"), f"status {status}: {text[:200]}")
    state["frank_channel"] = channel
    state["frank_channel_webhook"] = {key: channel_hook.get(key) for key in ("id", "token")}
    save_state(state)
    section(before_the_homes, state)
    save_state(state)


def before_the_homes(state):
    """erin signs in through OpenID Connect to the deployment before the homes,
    which names an account by the claim `sub` without OAUTH_SUB_CLAIM: her
    account carries her id in Keycloak as its subject, as an account of
    Authentik carries its hashed user id, and keeps a chat and a setting."""
    erin, detail = oidc_sign_in("erin", HEADER)
    account = me(HEADER, erin or "")
    check("erin_signs_in_through_openid_connect_before_the_homes", erin and account.get("role") == "user",
          f"{detail}; {account}")
    state["erin"] = account.get("id")
    oauth = stored_oauth(state["erin"]) if state["erin"] else None
    check("before_the_homes_the_subject_of_erin_is_her_claim_sub", oauth == {"oidc": {"sub": ERIN_SUB}}, oauth)
    state["erin_chat"] = new_chat(HEADER, erin or "", "Of erin before the homes")
    state["erin_setting"] = f"The system prompt of erin {uuid.uuid4().hex}"
    status, text, _ = request("POST", HEADER + "/api/v1/users/user/settings/update",
                              {"ui": {"system": state["erin_setting"]}}, bearer(erin or ""))
    check("before_the_homes_erin_keeps_a_chat_and_a_setting", state["erin_chat"] and status == 200,
          f"chat {state['erin_chat']}; settings status {status}: {text[:200]}")


def homes():
    state = load_state()
    files = state["files"]

    alice, detail = oidc_sign_in("alice")
    check("alice_signs_in_through_openid_connect", alice, detail)
    alice = alice or ""
    account = me(HOMES, alice)
    check("the_account_of_the_trusted_header_is_merged_by_e_mail_and_stays_administrator",
          account.get("id") == state["alice"] and account.get("role") == "admin", account)
    check("the_chat_of_the_trusted_header_stays_reachable", state["chat"] in chats(HOMES, alice), state["chat"])
    status, text = content(HOMES, alice, files["alice-harbour.md"])
    check("a_file_of_the_data_directory_is_opened_by_its_owner",
          status == 200 and text.encode() == fixture("harbour.md"), f"status {status}: {text[:200]}")

    bob, detail = oidc_sign_in("bob")
    check("bob_signs_in_through_openid_connect", bob, detail)
    bob = bob or ""
    account = me(HOMES, bob)
    check("a_later_openid_connect_account_is_a_role_user_and_no_administrator",
          account.get("role") == "user" and account.get("id") not in (None, state["alice"]), account)
    state["bob"] = account.get("id")
    save_state(state)

    status, alice_file, text = upload(HOMES, alice, "harbour.md")
    state["alice_file"] = alice_file
    save_state(state)
    path = home_file("alice", alice_file, "harbour.md")
    check("an_upload_of_alice_lands_in_her_home",
          status == 200 and os.path.isfile(path) and stored(path) == fixture("harbour.md")
          and not os.path.lexists(legacy_file(alice_file, "harbour.md")), f"status {status}: {text}; {path}")
    if os.path.isfile(path):
        info, directory = os.stat(path), os.stat(os.path.dirname(path))
        check("the_file_and_its_directory_keep_the_group_of_the_home_and_the_umask_0007",
              (info.st_uid, info.st_gid) == (100, GROUP) and stat.S_IMODE(info.st_mode) == 0o660
              and directory.st_gid == GROUP and stat.S_IMODE(directory.st_mode) == 0o2770,
              f"file uid {info.st_uid} gid {info.st_gid} mode {oct(stat.S_IMODE(info.st_mode))}, "
              f"directory gid {directory.st_gid} mode {oct(stat.S_IMODE(directory.st_mode))}")
    status, bob_file, text = upload(HOMES, bob, "river.md")
    bob_path = home_file("bob", bob_file, "river.md")
    check("an_upload_of_bob_lands_in_his_home", status == 200 and os.path.isfile(bob_path),
          f"status {status}: {text}; {bob_path}")
    check("the_home_of_alice_holds_nothing_of_bob",
          not any(bob_file and bob_file in name for name in listing(os.path.join(ROOT, "alice"))))

    for route in ("", "/content"):
        status, _, _ = request("GET", HOMES + f"/api/v1/files/{alice_file}{route}", headers=bearer(bob))
        check(f"bob_does_not_reach_the_file_of_alice{route.replace('/', '_')}", status in (403, 404), f"status {status}")
        status, _, _ = request("GET", HOMES + f"/api/v1/files/{bob_file}{route}", headers=bearer(alice))
        check(f"the_administrator_does_not_reach_the_file_of_bob{route.replace('/', '_')}", status == 404,
              f"status {status}")
    status, _ = content(HOMES, alice, files["frank-river.md"])
    check("the_administrator_does_not_reach_the_file_of_a_role_user_in_the_data_directory", status == 404,
          f"status {status}")
    status, _, _ = request("DELETE", HOMES + f"/api/v1/files/{bob_file}", headers=bearer(alice))
    check("the_administrator_does_not_delete_the_file_of_bob", status == 404 and os.path.isfile(bob_path),
          f"status {status}")
    for route, body in (("/api/v1/retrieval/query/doc", {"collection_name": f"file-{bob_file}", "query": "river"}),
                        ("/api/v1/retrieval/query/collection",
                         {"collection_names": [f"file-{bob_file}"], "query": "river"})):
        status, text, _ = request("POST", HOMES + route, body, bearer(alice))
        check(f"the_administrator_does_not_search_the_file_of_bob_through_{route.rsplit('/', 1)[1]}", status == 403,
              f"status {status}: {text[:200]}")
    status, text, _ = request("GET", HOMES + "/api/v1/files/", headers=bearer(alice))
    check("the_files_listed_to_the_administrator_are_his_own",
          status == 200 and str(alice_file) in text and str(bob_file) not in text, f"status {status}")
    bob_chat = new_chat(HOMES, bob, "Of bob")
    for route, name in ((f"/api/v1/chats/{bob_chat}", "the_chat"), (f"/api/v1/chats/list/user/{state['bob']}",
                                                                    "the_list_of_his_chats")):
        status, _, _ = request("GET", HOMES + route, headers=bearer(alice))
        check(f"the_administrator_does_not_read_{name}_of_bob", bob_chat and status in (401, 403, 404),
              f"chat {bob_chat}, status {status}")

    # the name of the profile is the user's to change; the home stays the one of the sign-in
    status, text, _ = request("POST", HOMES + "/api/v1/auths/update/profile",
                              {"name": "bob", "profile_image_url": "/user.png"}, bearer(alice))
    check("alice_renames_her_profile_to_bob", status == 200, f"status {status}: {text[:200]}")
    status, renamed, text = upload(HOMES, alice, "mountain.md")
    state["renamed"] = renamed
    save_state(state)
    check("after_the_rename_the_upload_of_alice_lands_in_her_home",
          status == 200 and os.path.isfile(home_file("alice", renamed, "mountain.md"))
          and not os.path.lexists(home_file("bob", renamed, "mountain.md")), f"status {status}: {text}")

    before = listing(os.path.join(ROOT, "alice"))
    carol, detail = oidc_sign_in("carol")
    check("carol_signs_in_through_openid_connect", carol, detail)
    status, _, text = upload(HOMES, carol or "", "river.md")
    check("an_upload_into_a_home_that_is_a_link_is_refused",
          status == 400 and "symbolic link" in text and listing(os.path.join(ROOT, "alice")) == before,
          f"status {status}: {text}")
    dave, detail = oidc_sign_in("dave")
    check("dave_signs_in_through_openid_connect", dave, detail)
    status, _, text = upload(HOMES, dave or "", "river.md")
    check("an_upload_without_a_home_is_refused_and_creates_none",
          status == 400 and "creates no home" in text and not os.path.lexists(os.path.join(ROOT, "dave")),
          f"status {status}: {text}")

    # the administrator of the homes moves a file of the data directory into
    # the home of its owner, as he moves the existing files
    moved = files["alice-river.md"]
    try:
        shutil.move(legacy_file(moved, "river.md"), home_file("alice", moved, "river.md"))
    except OSError as error:
        status, text = 0, f"the move failed: {error}"
    else:
        status, text = content(HOMES, alice, moved)
    check("a_file_moved_from_the_data_directory_into_the_home_of_its_owner_is_found",
          status == 200 and text.encode() == fixture("river.md"), f"status {status}: {text[:200]}")

    removed = files["alice-mountain.md"]
    status, _, _ = request("DELETE", HOMES + f"/api/v1/files/{removed}", headers=bearer(alice))
    gone, _, _ = request("GET", HOMES + f"/api/v1/files/{removed}", headers=bearer(alice))
    check("deleting_a_file_of_the_data_directory_deletes_its_record_and_keeps_the_file",
          status == 200 and gone == 404 and os.path.isfile(legacy_file(removed, "mountain.md")),
          f"delete {status}, read afterwards {gone}")
    status, _, _ = request("DELETE", HOMES + f"/api/v1/files/{bob_file}", headers=bearer(bob))
    check("bob_deletes_his_file_from_his_home", status == 200 and not os.path.lexists(bob_path), f"status {status}")

    section(subject_of_the_identity_provider, state)
    section(reused_user_name, state)
    save_state(state)


def subject_of_the_identity_provider(state):
    """The account erin made before the homes, whose subject is her claim `sub`:
    eve, another person of Keycloak with the address of erin, gets no sign-in
    to it, and its subject stays; erin signs in to it, because her ID token
    carries that subject as its claim `sub`, and it keeps its id, chat and
    setting, takes her user name as its subject with her claim `sub` beside it,
    and her upload lands in /home/erin."""
    erin_id = state["erin"]
    error, detail = refused_sign_in("eve")
    check("a_person_with_the_address_of_erin_gets_no_sign_in_to_her_account_of_the_claim_sub",
          error and "same e-mail address" in error, detail)
    oauth = stored_oauth(erin_id) if erin_id else None
    check("after_the_refusal_the_account_of_erin_keeps_her_claim_sub_as_its_subject",
          oauth == {"oidc": {"sub": ERIN_SUB}}, oauth)

    erin, detail = oidc_sign_in("erin")
    check("erin_signs_in_to_her_account_of_the_claim_sub_with_the_homes", erin, detail)
    erin = erin or ""
    account = me(HOMES, erin)
    check("the_account_of_the_claim_sub_keeps_its_id_and_role", erin_id and account.get("id") == erin_id
          and account.get("role") == "user", account)
    check("the_account_of_the_claim_sub_keeps_its_chat", state["erin_chat"] in chats(HOMES, erin), state["erin_chat"])
    status, text, _ = request("GET", HOMES + "/api/v1/users/user/settings", headers=bearer(erin))
    check("the_account_of_the_claim_sub_keeps_its_setting",
          status == 200 and (parsed(text) or {}).get("ui", {}).get("system") == state["erin_setting"],
          f"status {status}: {text[:200]}")
    oauth = stored_oauth(erin_id) if erin_id else None
    check("the_account_of_the_claim_sub_takes_the_user_name_as_its_subject_and_keeps_the_claim_sub",
          oauth == {"oidc": {"sub": "erin", "idp_sub": ERIN_SUB}}, oauth)
    status, file_id, text = upload(HOMES, erin, "harbour.md")
    path = home_file("erin", file_id, "harbour.md")
    check("after_the_sign_in_the_upload_of_erin_lands_in_her_home",
          status == 200 and os.path.isfile(path) and stored(path) == fixture("harbour.md"), f"status {status}: {text}")
    erin, detail = oidc_sign_in("erin")
    oauth = stored_oauth(erin_id) if erin_id else None
    check("erin_signs_in_again_to_the_same_account_and_its_subjects_stay",
          erin_id and me(HOMES, erin or "").get("id") == erin_id
          and oauth == {"oidc": {"sub": "erin", "idp_sub": ERIN_SUB}}, f"{detail}; {oauth}")


def reused_user_name(state):
    """heidi signs up as a new user, and her account keeps her claim `sub`
    beside her user name; without it, as the homes before 1.0.20 stored an
    account, her next sign-in keeps it again. Then Keycloak deletes heidi and
    gives her user name to a new person with another claim `sub`: the new
    person gets no sign-in to the account of heidi, which stays as it was, and
    no account of her own."""
    heidi, detail = oidc_sign_in("heidi")
    check("heidi_signs_up_through_openid_connect", heidi, detail)
    heidi_id = me(HOMES, heidi or "").get("id")
    state["heidi"] = heidi_id
    kept = {"oidc": {"sub": "heidi", "idp_sub": HEIDI_SUB}}
    oauth = stored_oauth(heidi_id) if heidi_id else None
    check("the_account_of_a_new_user_keeps_the_claim_sub_beside_the_user_name", oauth == kept, oauth)
    if heidi_id:
        # the homes before 1.0.20 stored the subject without the claim `sub`, and
        # every sign-in now stores it, so the check writes the record in that form
        with contextlib.closing(sqlite3.connect(DATABASE, timeout=60)) as database:
            database.execute('UPDATE "user" SET oauth = ? WHERE id = ?',
                             (json.dumps({"oidc": {"sub": "heidi"}}), heidi_id))
            database.commit()
    heidi, detail = oidc_sign_in("heidi")
    oauth = stored_oauth(heidi_id) if heidi_id else None
    check("an_account_without_the_claim_sub_keeps_the_one_of_its_next_sign_in",
          heidi and me(HOMES, heidi).get("id") == heidi_id and oauth == kept, f"{detail}; {oauth}")

    status, text = keycloak_admin("DELETE", f"/users/{HEIDI_SUB}")
    created, answer = keycloak_admin("POST", "/users", {
        "username": "heidi", "enabled": True, "email": "heidi.later@e2e.test", "emailVerified": True,
        "firstName": "Heidi", "lastName": "Later",
        "credentials": [{"type": "password", "value": PASSWORD, "temporary": False}]})
    check("keycloak_gives_the_user_name_of_the_deleted_heidi_to_a_new_person", status == 204 and created == 201,
          f"delete {status}: {text[:200]}; create {created}: {answer[:200]}")
    error, detail = refused_sign_in("heidi")
    oauth = stored_oauth(heidi_id) if heidi_id else None
    check("a_new_person_with_the_user_name_of_heidi_gets_no_sign_in_to_her_account",
          error and "same user name" in error and oauth == kept, f"{detail}; {oauth}")
    check("the_new_person_with_the_user_name_of_heidi_gets_no_account", accounts_with_address(
        "heidi.later@e2e.test") == 0, accounts_with_address("heidi.later@e2e.test"))
    status, text = exchanged_token("heidi")
    oauth = stored_oauth(heidi_id) if heidi_id else None
    check("the_token_exchange_of_the_new_person_with_the_user_name_of_heidi_signs_in_to_no_account",
          status == 403 and "same user name" in text and oauth == kept
          and accounts_with_address("heidi.later@e2e.test") == 0, f"{status}: {text[:300]}; {oauth}")


def end():
    """After `start.py --reindex`: the administrator reaches no knowledge base of bob
    and adds no file of bob to his own, reaches no file of bob on any other
    route, and removes no file of bob from a knowledge base bob shares with
    him; the routes that would delete the files, records or knowledge bases of
    all users are refused, and every owner still opens his files and knowledge
    bases; then the recordings and the speech, the folders in a chat, the
    notes, folders and channels, the prompts, the models of the workspace, the
    settings of the accounts, evaluations, calendars and automations, the
    vectors of a knowledge base, every builtin tool on user data, the canvases
    and artifacts, the functions of the Admin Panel, the viewer of the vector
    database, Open Terminal on the host and the picture of a tool server, the
    webhooks, the instances of an Open Terminal orchestrator, the
    chat of the form of Anthropic, the identity of bob and the models of all
    users; then a directory replaced by a link out of the home, and last the
    archive of an account. The administrator alice and the user frank attack
    the objects of bob."""
    state = load_state()
    files = state["files"]
    alice, detail = oidc_sign_in("alice")
    check("alice_signs_in_again", alice, detail)
    alice = alice or ""
    kept = [legacy_file(files[key], key.split("-", 1)[1]) for key in ("alice-harbour.md", "alice-mountain.md",
                                                                       "frank-river.md")]
    kept += [home_file("alice", state["alice_file"], "harbour.md"), home_file("alice", state["renamed"], "mountain.md"),
             home_file("alice", files["alice-river.md"], "river.md")]

    # the knowledge bases and the extracted files come after the reindex, which counts files without text
    bob, detail = oidc_sign_in("bob")
    check("bob_signs_in_again", bob, detail)
    bob = bob or ""
    status, bob_file, text = upload(HOMES, bob, "river.md")
    kept.append(home_file("bob", bob_file, "river.md"))
    check("bob_uploads_a_file_for_his_knowledge_base", status == 200, f"status {status}: {text}")
    bob_knowledge, detail = new_knowledge(bob, "Of bob")
    check("bob_creates_a_knowledge_base", bob_knowledge, detail)
    for method, route, name in (("GET", "", "read"), ("POST", "/reset", "reset"), ("DELETE", "/delete", "delete")):
        status, text, _ = request(method, HOMES + f"/api/v1/knowledge/{bob_knowledge}{route}", headers=bearer(alice))
        check(f"the_administrator_does_not_{name}_the_knowledge_base_of_bob", status == 403,
              f"status {status}: {text[:200]}")
    alice_knowledge, detail = new_knowledge(alice, "Of alice")
    status, _, _ = request("GET", HOMES + f"/api/v1/knowledge/{alice_knowledge}", headers=bearer(alice))
    check("the_administrator_reads_his_own_knowledge_base", alice_knowledge and status == 200,
          f"{detail}; read {status}")
    for route, body in (("/file/add", {"file_id": bob_file}), ("/files/batch/add", [{"file_id": bob_file}])):
        status, text, _ = request("POST", HOMES + f"/api/v1/knowledge/{alice_knowledge}{route}", body, bearer(alice))
        check(f"the_administrator_does_not_add_the_file_of_bob_to_his_knowledge_base_through_{route.rsplit('/', 1)[1]}",
              status == 403, f"status {status}: {text[:200]}")

    alice_text, bob_text = section(administrator_routes, alice, bob, state, alice_knowledge, bob_knowledge) \
        or (None, None)
    kept += [home_file("alice", alice_text, "harbour.md"), home_file("bob", bob_text, "river.md")]
    section(shared_knowledge, alice, bob, state, bob_text)

    for method, route, name in (("POST", "/api/v1/retrieval/reset/uploads", "the_reset_of_the_uploads"),
                                ("DELETE", "/api/v1/files/all", "deleting_all_files"),
                                ("POST", "/api/v1/retrieval/reset/db", "the_reset_of_the_vector_database")):
        status, text, _ = request(method, HOMES + route, headers=bearer(alice))
        check(f"{name}_is_refused", status == 403 and "OPEN_WEBUI_HOMES" in text, f"status {status}: {text[:200]}")
    missing = [path for path in kept if not os.path.isfile(path)]
    check("every_file_of_the_data_directory_and_of_the_homes_stays", not missing, missing)

    # every record stays: each owner opens each of his files through Open WebUI
    frank, detail = oidc_sign_in("frank")
    check("frank_of_the_trusted_header_signs_in_through_openid_connect", frank, detail)
    account = me(HOMES, frank or "")
    check("the_account_of_frank_is_merged_by_e_mail_and_stays_a_role_user",
          account.get("id") == state["frank"] and account.get("role") == "user", account)
    for token, file_id, name in ((alice, files["alice-harbour.md"], "harbour.md"),
                                 (alice, files["alice-river.md"], "river.md"),
                                 (alice, state["alice_file"], "harbour.md"),
                                 (alice, state["renamed"], "mountain.md"),
                                 (frank or "", files["frank-river.md"], "river.md"),
                                 (bob, bob_file, "river.md"),
                                 (alice, alice_text, "harbour.md"),
                                 (bob, bob_text, "river.md")):
        status, text = content(HOMES, token, file_id)
        check(f"after_the_refused_deletes_the_owner_opens_{file_id}_{name}",
              status == 200 and text.encode() == fixture(name), f"status {status}: {text[:200]}")
    status, _, _ = request("GET", HOMES + f"/api/v1/knowledge/{bob_knowledge}", headers=bearer(bob))
    check("after_the_refused_deletes_the_knowledge_base_of_bob_stays_his", status == 200, f"status {status}")

    frank = frank or ""
    section(recordings, alice, bob, frank)
    section(speech, alice, bob, frank)
    section(links_while_the_provider_answers, bob)
    section(recording_not_kept, bob)
    section(settings_without_secret, alice)
    section(folder_chat, alice, bob, bob_text)
    section(resources, alice, bob, state)
    section(chats_of_others, alice, state)
    section(prompts, alice, bob, frank, state)
    section(models, alice, bob, frank, state)
    save_state(state)
    section(settings_of_others, alice, bob, state)
    section(evaluations, alice, bob, frank)
    section(calendars, alice, bob, frank)
    section(automations, alice, bob, frank)
    section(retrieval_delete, alice, bob, bob_text, bob_knowledge, alice_text, alice_knowledge)
    section(tools, alice, bob, frank, state)
    section(canvases_and_artifacts, alice, bob, frank)
    section(administration, alice, bob, state)
    section(administration_of_all_users, alice, bob_file)
    section(webhooks, alice, bob, state)
    section(instances, alice, state)
    section(pipeline_filters, bob)
    # the passthrough of the folder changes the connection of the stand-in, and
    # the sign-ins of the identity check come last
    section(anthropic_messages, alice, bob)
    alice = section(identity, alice, bob, state) or alice
    section(models_of_all_users, alice)

    section(swapped_directory, bob)
    section(archive_of_an_account, alice, frank, state)


def section(function, *arguments):
    """One part of a phase: an exception fails the check of the part and the
    phase goes on with the next part, so every later case reports its result."""
    try:
        return function(*arguments)
    except Exception as error:  # the check names the failure instead of ending the phase
        check(f"{function.__name__}_runs_to_its_end", False, f"{type(error).__name__}: {error}")
        return None


# Python code Open WebUI loads into its process
FUNCTION = {"id": "homes_e2e", "name": "Homes e2e", "meta": {"description": "A filter of the end-to-end test"},
            "content": "class Filter:\n    def inlet(self, body: dict) -> dict:\n        return body\n"}
TOOL = {"id": "homes_e2e", "name": "Homes e2e", "meta": {"description": "A tool of the end-to-end test"},
        "content": "class Tools:\n    def homes_e2e(self) -> str:\n        \"\"\"Answers ok.\"\"\"\n"
                   "        return \"ok\"\n"}


def administrator_routes(alice, bob, state, alice_knowledge, bob_knowledge):
    """The administrator reaches no file of bob on any other route either, each
    route checked with a file of his own as well; the ids of the extracted
    files of alice and bob."""
    status, bob_text, text = upload(HOMES, bob, "river.md", process=True)
    check("bob_uploads_a_file_open_webui_extracts", status == 200 and "Aare" in extracted(bob, bob_text),
          f"status {status}: {text}")
    status, alice_text, text = upload(HOMES, alice, "harbour.md", process=True)
    check("the_administrator_uploads_a_file_open_webui_extracts",
          status == 200 and "Porto Vettore" in extracted(alice, alice_text), f"status {status}: {text}")

    # upstream takes the account from the Bearer token, the cookie or the header
    # x-api-key; the administrator in any of them is treated as one
    forged = jwt.encode({"id": state["alice"], "open_webui_homes_reindex": True}, "a-key-of-at-least-32-bytes-that-the-server-does-not-hold",
                        algorithm="HS256")
    for name, headers in (
            ("her_cookie_beside_an_authorization_of_the_scheme_basic",
             {"Cookie": f"token={alice}", "Authorization": "Basic YWxpY2U6aG9tZXM="}),
            ("a_token_without_the_claim_of_the_reindex", bearer(alice)),
            ("a_forged_token_with_the_claim_of_the_reindex_beside_her_cookie",
             {"Cookie": f"token={alice}", **bearer(forged)})):
        status, _, _ = request("GET", HOMES + f"/api/v1/files/{bob_text}/content", headers=headers)
        check(f"the_administrator_does_not_read_the_file_of_bob_with_{name}", status == 404, f"status {status}")

    overwrite = "Overwritten by the administrator"
    status, text, _ = request("POST", HOMES + "/api/v1/retrieval/process/file", {"file_id": alice_text},
                              bearer(alice))
    check("the_administrator_processes_his_own_file_again", status == 200, f"status {status}: {text[:200]}")
    status, text, _ = request("POST", HOMES + "/api/v1/retrieval/process/file",
                              {"file_id": bob_text, "content": overwrite}, bearer(alice))
    check("the_administrator_does_not_process_the_file_of_bob", status == 404, f"status {status}: {text[:200]}")
    batch = {"collection_name": alice_knowledge, "files": [{
        "id": bob_text, "user_id": state["bob"], "filename": "river.md", "data": {"content": overwrite},
        "meta": {}, "created_at": 0, "updated_at": 0}]}
    status, text, _ = request("POST", HOMES + "/api/v1/retrieval/process/files/batch", batch, bearer(alice))
    check("the_administrator_does_not_process_the_file_of_bob_into_his_knowledge_base", status == 403,
          f"status {status}: {text[:200]}")
    kept_text = extracted(bob, bob_text)
    check("the_text_of_the_file_of_bob_stays_his", "Aare" in kept_text and overwrite not in kept_text, kept_text)

    check("the_administrator_sees_the_stand_in_model", model_ready(alice))
    # with BYPASS_ADMIN_ACCESS_CONTROL=false, Open WebUI 0.14 lets an administrator
    # chat only with a model stored in its database, as it does for a user; the
    # grant `user:*` lets bob and frank chat with it as well
    status, text, _ = request("POST", HOMES + "/api/v1/models/create", {
        "id": MODEL, "name": MODEL, "meta": {}, "params": {},
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]}, bearer(alice))
    check("the_administrator_stores_the_stand_in_model", status == 200, f"status {status}: {text[:200]}")
    status, answer, _, text = ask(alice, "Which harbour?", [{"type": "file", "id": alice_text, "context": "full"}])
    check("a_chat_of_the_administrator_reads_his_own_file", status == 200 and "Porto Vettore" in answer,
          f"status {status}: {answer or text}")
    status, answer, _, text = ask(alice, "Which river?", [{"type": "file", "id": bob_text, "context": "full"}])
    check("a_chat_of_the_administrator_does_not_read_the_file_of_bob", status == 200 and "Aare" not in answer,
          f"status {status}: {answer or text}")

    status, alice_image, text = upload(HOMES, alice, "favicon.png", content_type="image/png", path=IMAGE)
    check("the_administrator_uploads_an_image", status == 200, f"status {status}: {text}")
    status, bob_image, text = upload(HOMES, bob, "favicon.png", content_type="image/png", path=IMAGE)
    check("bob_uploads_an_image", status == 200, f"status {status}: {text}")
    status, _, images, text = ask(alice, with_image(alice_image))
    check("a_chat_of_the_administrator_hands_his_own_image_to_the_model",
          status == 200 and any(image.startswith("data:image/png") for image in images),
          f"status {status}, images {images}: {text}")
    status, _, images, text = ask(alice, with_image(bob_image))
    check("a_chat_of_the_administrator_does_not_hand_the_image_of_bob_to_the_model",
          status == 200 and not any(image.startswith("data:") for image in images),
          f"status {status}, images {images}: {text}")

    for kind, route, attach in (
            ("folder", "/api/v1/folders/",
             lambda file_id: {"name": f"With {file_id}", "data": {"files": [{"type": "file", "id": file_id}]}}),
            ("note", "/api/v1/notes/create", note_with)):
        status, text, _ = request("POST", HOMES + route, attach(alice_text), bearer(alice))
        check(f"the_administrator_attaches_his_own_file_to_a_{kind}", status == 200, f"status {status}: {text[:200]}")
        status, text, _ = request("POST", HOMES + route, attach(bob_text), bearer(alice))
        check(f"the_administrator_does_not_attach_the_file_of_bob_to_a_{kind}", status == 403,
              f"status {status}: {text[:200]}")

    status, text = upload_into(alice, "mountain.md", alice_knowledge)
    check("the_administrator_uploads_into_his_own_knowledge_base", status == 200, f"status {status}: {text}")
    status, text = upload_into(alice, "mountain.md", bob_knowledge)
    check("the_administrator_does_not_upload_into_the_knowledge_base_of_bob", status == 403,
          f"status {status}: {text}")

    for kind, route, code in (("function", "/api/v1/functions/create", FUNCTION),
                              ("tool", "/api/v1/tools/create", TOOL)):
        status, text, _ = request("POST", HOMES + route, code, bearer(alice))
        check(f"with_the_homes_the_administrator_adds_no_{kind}", status == 400, f"status {status}: {text[:200]}")

    big = {"collection_name": f"file-{alice_text}", "query": "x" * BODY_LIMIT}
    status, text, _ = request("POST", HOMES + "/api/v1/retrieval/query/doc", big, bearer(alice))
    check("a_body_of_the_administrator_above_the_limit_is_refused",
          status == 413 and "OPEN_WEBUI_HOMES_BODY_LIMIT" in text, f"status {status}: {text[:200]}")
    return alice_text, bob_text


def shared_knowledge(alice, bob, state, bob_text):
    """bob shares a knowledge base with his file with the administrator for
    writing; she removes the file from it, resets it and cleans it up, and
    after each the file of bob stays his."""
    shared, detail = new_knowledge(bob, "Shared by bob")
    check("bob_creates_a_knowledge_base_to_share", shared, detail)
    grants = {"access_grants": [{"principal_type": "user", "principal_id": state["alice"], "permission": "write"}]}
    status, text, _ = request("POST", HOMES + f"/api/v1/knowledge/{shared}/access/update", grants, bearer(bob))
    check("bob_shares_his_knowledge_base_with_the_administrator_for_writing", status == 200,
          f"status {status}: {text[:200]}")
    path = home_file("bob", bob_text, "river.md")
    for name, route, body in (("removes_the_file_of_bob_from", "/file/remove", {"file_id": bob_text}),
                              ("resets", "/reset", None),
                              ("cleans_up", "/sync/cleanup", {"file_ids": [bob_text]})):
        status, text, _ = request("POST", HOMES + f"/api/v1/knowledge/{shared}/file/add", {"file_id": bob_text},
                                  bearer(bob))
        check(f"bob_adds_his_file_to_the_shared_knowledge_base_before_the_administrator_{name}_it", status == 200,
              f"status {status}: {text[:200]}")
        status, text, _ = request("POST", HOMES + f"/api/v1/knowledge/{shared}{route}", body, bearer(alice))
        read, opened = content(HOMES, bob, bob_text)
        check(f"the_administrator_{name}_the_shared_knowledge_base_and_the_file_of_bob_stays_his",
              status == 200 and os.path.isfile(path) and read == 200 and opened.encode() == fixture("river.md"),
              f"status {status}: {text[:200]}; bob opens his file with status {read}")


def status_of(url, headers):
    """The status of a GET, whose answer may be a recording and no text."""
    call = urllib.request.Request(url, method="GET", headers=headers)
    try:
        with urllib.request.urlopen(call, timeout=120) as response:
            response.read()
            return response.status
    except urllib.error.HTTPError as error:
        error.close()
        return error.code


def recordings(alice, bob, frank):
    """bob records speech: the recording and its transcript land in his home and
    in no directory of all users, and neither the administrator nor another user
    finds them by name or by id."""
    before = set(listing(SHARED_RECORDINGS))
    body, form = multipart(os.path.join(FIXTURES, "jfk.wav"), "audio/wav")
    status, text, _ = request("POST", HOMES + "/api/v1/audio/transcriptions", data=body,
                              headers={**bearer(bob), "Content-Type": form}, timeout=300)
    answer = parsed(text) if status == 200 else {}
    name = answer.get("filename") or ""
    recording_id = name.rsplit(".", 1)[0]
    home = os.path.join(ROOT, "bob", SUBDIRECTORY, RECORDINGS)
    kept = sorted(os.listdir(home)) if os.path.isdir(home) else []
    shared = sorted(set(listing(SHARED_RECORDINGS)) - before)
    check("a_recording_and_its_transcript_land_in_the_home_of_the_speaker",
          answer.get("text") == TRANSCRIPT and bool(name) and {name, *converted(recording_id)} <= set(kept)
          and not shared, f"status {status}: {text[:200]}; home {kept}; shared {shared}")
    for token, who in ((alice, "the_administrator"), (frank, "another_user")):
        found = []
        for path in (name, *converted(recording_id)):
            status = status_of(HOMES + f"/cache/{RECORDINGS}/{path}", bearer(token))
            if status != 404:
                found.append(f"{path}: status {status}")
        check(f"{who}_finds_no_recording_of_bob_by_name_or_id", bool(name) and not found, found or "no recording")


def native(token, chat_id, folder_id, content, **extra):
    """Status and answer of a chat request as the user interface sends it with
    native tool calling: into a saved chat of the account, with a session, so
    Open WebUI runs it in the background and calls the tools the model asks for.
    extra adds fields such as the features or the files of the chat."""
    user_message = {"id": str(uuid.uuid4()), "parentId": None, "role": "user", "content": content,
                    "timestamp": int(time.time())}
    body = {"model": MODEL, "stream": True, "chat_id": chat_id, "id": str(uuid.uuid4()),
            "session_id": f"homes-e2e-{uuid.uuid4().hex}", "folder_id": folder_id, "user_message": user_message,
            "messages": [{"role": "user", "content": content}],
            "params": {"function_calling": "native", "tool_approval_mode": "full"}, **extra}
    status, text, _ = request("POST", HOMES + "/api/chat/completions", body, bearer(token))
    return status, text[:300]


def requests_with(text):
    """The chat requests the stand-in received whose messages hold the text. The
    stand-in records the messages as JSON, where a quote of the text stands as
    `\\"`, so the text is also looked for as JSON writes it."""
    escaped = json.dumps(text)[1:-1]
    return [call for call in recorded() if text in call.get("messages", "") or escaped in call.get("messages", "")]


def new_folder(token, name, data):
    status, text, _ = request("POST", HOMES + "/api/v1/folders/", {"name": name, "data": data}, bearer(token))
    return (parsed(text).get("id") if status == 200 else None), f"status {status}: {text[:200]}"


def folder_chat(alice, bob, bob_text):
    """bob keeps a system prompt and his file in a folder. The administrator asks
    the model about that file in her own chat with the folder of bob: the request
    answers 404 and no request reaches the model. In the same way she asks about
    her own file in her own folder, and the model reads it through the tool
    view_file, so the path reaches the content of a file."""
    marker = uuid.uuid4().hex
    bob_folder, detail = new_folder(bob, f"Project of bob {marker}",
                                    {"system_prompt": f"The folder prompt of bob {marker}",
                                     "files": [{"type": "file", "id": bob_text}]})
    check("bob_keeps_a_system_prompt_and_his_file_in_a_folder", bob_folder, detail)
    status, alice_text, text = upload(HOMES, alice, "harbour.md", process=True)
    alice_folder, detail = new_folder(alice, f"Project of alice {marker}",
                                      {"system_prompt": f"The folder prompt of alice {marker}",
                                       "files": [{"type": "file", "id": alice_text}]})
    check("the_administrator_keeps_a_system_prompt_and_her_file_in_a_folder", status == 200 and alice_folder,
          f"upload status {status}: {text}; {detail}")

    asked = {}
    for name, folder_id, file_id in (("bob", bob_folder, bob_text), ("alice", alice_folder, alice_text)):
        question = f"The administrator {uuid.uuid4().hex} asks view_file {file_id}"
        asked[name] = (question, *native(alice, new_chat(HOMES, alice, f"Native in the folder of {name}"),
                                         folder_id, question))
    # the model of the folder of alice reads her file through the tool in the
    # background: here for up to 60 tries of 2 seconds until the stand-in has
    # received the result of the tool
    question, status, text = asked["alice"]
    for _ in range(60):
        calls = requests_with(question)
        if any("Porto Vettore" in call["messages"] for call in calls):
            break
        time.sleep(2)
    check("the_model_reads_the_file_of_the_folder_of_its_owner_through_the_tool_view_file",
          status == 200 and any(f"The folder prompt of alice {marker}" in call["messages"]
                                and "view_file" in call.get("tools", []) for call in calls)
          and any("Porto Vettore" in call["messages"] for call in calls),
          f"status {status}: {text}; {len(calls)} requests reached the model, offering the tools "
          f"{[call.get('tools', []) for call in calls]}, ending in the messages "
          f"{[call.get('messages', '')[-600:] for call in calls]}")
    question, status, text = asked["bob"]
    calls = requests_with(question)
    check("a_chat_of_the_administrator_in_the_folder_of_bob_answers_404_and_sends_the_model_nothing",
          status == 404 and not calls and not requests_with(f"The folder prompt of bob {marker}"),
          f"status {status}: {text}; {len(calls)} requests reached the model, "
          f"the file of bob in {sum('Aare' in call['messages'] for call in calls)} of them")


def resource_of(token, kind, resource_id):
    status, text, _ = request("GET", HOMES + f"/api/v1/{kind}/{resource_id}", headers=bearer(token))
    return status, parsed(text) if status == 200 else {}


def listed(token, route, resource_id):
    """Whether a list of the account names the id; None when the list fails."""
    status, text, _ = request("GET", HOMES + route, headers=bearer(token))
    return str(resource_id) in text if status == 200 else None


def created(token, route, body, what):
    status, text, _ = request("POST", HOMES + route, body, bearer(token))
    identifier = parsed(text).get("id") if status == 200 else None
    check(f"{what}", identifier, f"status {status}: {text[:200]}")
    return identifier


def share(token, kind, resource_id, user_id, permission="read"):
    grants = {"access_grants": [{"principal_type": "user", "principal_id": user_id, "permission": permission}]}
    status, text, _ = request("POST", HOMES + f"/api/v1/{kind}/{resource_id}/access/update", grants, bearer(token))
    return status == 200, f"status {status}: {text[:200]}"


def note_body(title, text):
    return {"title": title, "data": {"content": {
        "json": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}]},
        "html": f"<p>{text}</p>", "md": text}}}


# the routes of a note, a folder and a channel: read, change, delete, the list of the account
ROUTES = {
    "notes": (("POST", "/{id}/update", {"title": "Changed by another user"}), ("DELETE", "/{id}/delete", None),
              "/api/v1/notes/"),
    "folders": (("POST", "/{id}/update", {"name": "Changed by another user"}), ("DELETE", "/{id}", None),
                "/api/v1/folders/"),
    "channels": (("POST", "/{id}/update", {"name": "changed-by-another-user"}), ("DELETE", "/{id}/delete", None),
                 "/api/v1/channels/list"),
}


def unreached(token, owner, kind, resource_id):
    """What another account reached of the note, folder or channel: each route
    that did not answer 404, the list that names it, and whether the owner lost it."""
    change, delete, listing_route = ROUTES[kind]
    reached = []
    status, _ = resource_of(token, kind, resource_id)
    if status != 404:
        reached.append(f"read {status}")
    for method, route, body in (change, delete):
        status, _, _ = request(method, HOMES + f"/api/v1/{kind}" + route.format(id=resource_id), body, bearer(token))
        if status != 404:
            reached.append(f"{method} {route} {status}")
    if listed(token, listing_route, resource_id) is not False:
        reached.append(f"listed by {listing_route}")
    status, kept = resource_of(owner, kind, resource_id)
    if status != 200 or "another" in json.dumps(kept):
        reached.append(f"the owner reads it with status {status}: {json.dumps(kept)[:200]}")
    return reached


def resources(alice, bob, state):
    """Notes, folders and channels: the administrator reaches none of bob by id or
    by list, reads what bob shares with her and changes it only as far as bob
    allows; bob, a user, reaches what alice shares with him and nothing else of
    hers; over the Socket.IO server the administrator opens her own note and no
    note of bob."""
    marker = uuid.uuid4().hex
    bob_note = created(bob, "/api/v1/notes/create", note_body(f"Of bob {marker}", f"The note of bob {marker}"),
                       "bob_writes_a_note")
    shared_note = created(bob, "/api/v1/notes/create", note_body(f"Shared by bob {marker}", "Shared by bob"),
                          "bob_writes_a_note_to_share")
    alice_note = created(alice, "/api/v1/notes/create",
                         note_body(f"Of alice {marker}", f"The note of alice {marker}"),
                         "the_administrator_writes_a_note")
    alice_shared_note = created(alice, "/api/v1/notes/create", note_body(f"Shared by alice {marker}", "Shared"),
                                "the_administrator_writes_a_note_to_share")
    bob_folder, detail = new_folder(bob, f"Of bob {marker}", {})
    shared_folder, _ = new_folder(bob, f"Shared by bob {marker}", {})
    alice_folder, _ = new_folder(alice, f"Of alice {marker}", {})
    alice_shared_folder, _ = new_folder(alice, f"Shared by alice {marker}", {})
    check("bob_and_the_administrator_create_folders", all((bob_folder, shared_folder, alice_folder,
                                                           alice_shared_folder)), detail)
    bob_channel = created(bob, "/api/v1/channels/create", {"name": f"of-bob-{marker}", "type": "group"},
                          "bob_creates_a_group_channel")
    shared_channel = created(bob, "/api/v1/channels/create", {"name": f"shared-by-bob-{marker}", "type": "group"},
                             "bob_creates_a_group_channel_to_share")
    status, text, _ = request("POST", HOMES + f"/api/v1/channels/{shared_channel}/update/members/add",
                              {"user_ids": [state["alice"]]}, bearer(bob))
    shared = [share(bob, "notes", shared_note, state["alice"]), share(bob, "folders", shared_folder, state["alice"]),
              (status == 200, f"status {status}: {text[:200]}"),
              share(alice, "notes", alice_shared_note, state["bob"]),
              share(alice, "folders", alice_shared_folder, state["bob"])]
    check("bob_and_the_administrator_share_a_note_a_folder_and_a_channel_for_reading",
          all(ok for ok, _ in shared), [detail for ok, detail in shared if not ok])

    socket(alice, bob_note, alice_note, marker)
    status, text, _ = request("POST", HOMES + "/api/chat/completions",
                              {"model": MODEL, "stream": False, "chat_id": f"channel:{bob_channel}",
                               "messages": [{"role": "user", "content": f"Into the channel of bob {marker}"}]},
                              bearer(alice))
    check("a_chat_of_the_administrator_into_the_channel_of_bob_answers_404_and_sends_the_model_nothing",
          status == 404 and not requests_with(f"Into the channel of bob {marker}"), f"status {status}: {text[:200]}")

    for kind, own, shared_one in (("notes", bob_note, shared_note), ("folders", bob_folder, shared_folder),
                                  ("channels", bob_channel, shared_channel)):
        name = kind[:-1]
        reached = unreached(alice, bob, kind, own)
        check(f"the_administrator_does_not_reach_the_{name}_of_bob_by_id_or_by_list", not reached, reached)
        status, found = resource_of(alice, kind, shared_one)
        method, route, body = ROUTES[kind][0]
        changed, text, _ = request(method, HOMES + f"/api/v1/{kind}" + route.format(id=shared_one), body,
                                   bearer(alice))
        check(f"the_administrator_reads_the_{name}_bob_shares_with_her_and_changes_it_only_as_bob_allows",
              status == 200 and found.get("id") == shared_one and changed in (401, 403, 404),
              f"read {status}, {method} {route} {changed}: {text[:200]}")
    for kind, own, shared_one in (("notes", alice_note, alice_shared_note),
                                  ("folders", alice_folder, alice_shared_folder)):
        name = kind[:-1]
        status, _ = resource_of(bob, kind, own)
        check(f"a_user_does_not_reach_the_{name}_of_the_administrator_by_id_or_by_list",
              status in (403, 404) and listed(bob, ROUTES[kind][2], own) is False, f"status {status}")
        status, found = resource_of(bob, kind, shared_one)
        check(f"a_user_reads_the_{name}_the_administrator_shares_with_him",
              status == 200 and found.get("id") == shared_one, f"status {status}")


def socket(alice, bob_note, alice_note, marker):
    """The administrator joins the document of the note of bob and of her own over
    the Socket.IO server, as the editor of a note does: the content of her own
    note arrives, the content of the note of bob does not. The users have no
    notes in the permissions of every user meanwhile, so her own note arrives
    because she keeps the permissions of the administrator over the socket."""
    status, text, _ = request("GET", HOMES + "/api/v1/users/default/permissions", headers=bearer(alice))
    permissions = parsed(text) if status == 200 else None
    check("the_administrator_reads_the_permissions_of_every_user", isinstance(permissions, dict),
          f"status {status}: {text[:200]}")
    if isinstance(permissions, dict):
        without = {**permissions, "features": {**permissions.get("features", {}), "notes": False}}
        status, text, _ = request("POST", HOMES + "/api/v1/users/default/permissions", without, bearer(alice))
        check("the_administrator_takes_the_notes_from_the_permissions_of_every_user", status == 200,
              f"status {status}: {text[:200]}")
    try:
        joined_notes(alice, bob_note, alice_note, marker)
    finally:
        if isinstance(permissions, dict):
            request("POST", HOMES + "/api/v1/users/default/permissions", permissions, bearer(alice))


def joined_notes(alice, bob_note, alice_note, marker):
    """The checks of socket on the notes the administrator joins."""
    import asyncio
    import socketio

    async def joined():
        states = []
        client = socketio.AsyncClient(reconnection=False)
        client.on("ydoc:document:state", states.append)
        await client.connect(HOMES, socketio_path="/ws/socket.io", auth={"token": alice}, transports=["websocket"],
                             wait_timeout=60)
        try:
            # the server answers each join after it has sent the state of the document
            for note_id in (bob_note, alice_note):
                await client.call("ydoc:document:join", {"document_id": f"note:{note_id}", "user_color": "#000000"},
                                  timeout=60)
            # the state of her own note, the last one sent: up to 30 tries of 1 second
            for _ in range(30):
                if any(alice_note in str(state.get("document_id")) for state in states):
                    break
                await asyncio.sleep(1)
        finally:
            await client.disconnect()
        return states

    try:
        states = asyncio.run(joined())
    except Exception as error:  # the check names the failure instead of ending the phase
        states, failure = [], f"{type(error).__name__}: {error}"
    else:
        failure = ""
    text = json.dumps(states)
    check("the_administrator_opens_her_own_note_over_the_socket", f"The note of alice {marker}" in text,
          failure or text[:300])
    check("the_administrator_does_not_open_the_note_of_bob_over_the_socket",
          not failure and f"The note of alice {marker}" in text and f"The note of bob {marker}" not in text,
          failure or text[:300])


# the answers that refuse an attempt: the guard answers 403 or 404, upstream
# 401 or 403 to a user of the role user, and 400 on some routes, such as
# POST /api/v1/models/model/update; a list that answered is LISTED
REFUSALS = (400, 401, 403, 404)
LISTED = 0


def unreached_by(name, attempts):
    """Checks for the administrator and another user each that no attempt reached
    the content: attempts maps the name of the account to a list of (what,
    status, answer, secret); an attempt reaches it with a status that is no
    refusal, a failure of the server among them, or with the secret in its answer."""
    for who, tried in attempts.items():
        reached = [f"{what}: status {status}: {answer[:160]}" for what, status, answer, secret in tried
                   if status not in REFUSALS + (LISTED,) or (secret and secret in answer)]
        check(f"{who}_{name}", tried and not reached, reached)


def attempts(token, routes, secret):
    """What each route answers the account: (what, status, answer, secret)."""
    tried = []
    for method, route, body in routes:
        status, text, _ = request(method, HOMES + route, body, bearer(token))
        tried.append((f"{method} {route}", status, text, secret))
    return tried


def listed_secret(token, routes, secret):
    """What each list answers the account, as attempts: a list that answers 200
    is LISTED and reached the content only where it names the secret."""
    found = []
    for route in routes:
        status, text, _ = request("GET", HOMES + route, headers=bearer(token))
        found.append((f"GET {route} with status {status}", LISTED if status == 200 else status, text, secret))
    return found


SPEECHES = "audio/speech"
SHARED_SPEECHES = "/data/cache/" + SPEECHES


def speech(alice, bob, frank):
    """bob has a text spoken: the speech and its text land in his home and in no
    directory of all users, and neither the administrator nor another user gets
    the speech by its name, which the hash of the text and the settings is."""
    before = set(listing(SHARED_SPEECHES))
    text = f"The speech of bob {uuid.uuid4().hex}"
    status, answer, _ = request("POST", HOMES + "/api/v1/audio/speech", {"input": text, "voice": "alloy"},
                                bearer(bob), timeout=120)
    home = os.path.join(ROOT, "bob", SUBDIRECTORY, SPEECHES)
    kept = sorted(os.listdir(home)) if os.path.isdir(home) else []
    shared = sorted(set(listing(SHARED_SPEECHES)) - before)
    spoken = [os.path.basename(path) for path in [os.path.join(home, name) for name in kept] + shared
              if path.endswith(".mp3") and text.encode() in stored(path)]
    check("speech_and_its_text_land_in_the_home_of_the_speaker",
          status == 200 and text in answer and spoken and all(name in kept for name in spoken)
          and f"{spoken[0][:-4]}.json" in kept and not shared,
          f"status {status}: {answer[:200]}; home {kept}; shared {shared}")
    unreached_by("gets_no_speech_of_bob_by_its_name", {
        who: attempts(token, [("GET", f"/cache/{SPEECHES}/{name}", None) for name in spoken or ["none.mp3"]], text)
        for token, who in ((alice, "the_administrator"), (frank, "another_user"))})


def provider_calls(ending):
    return sum(1 for call in recorded() if str(call.get("path", "")).rstrip("/").endswith(ending))


def delayed(call, ending, act, seconds=8):
    """The result of call, run while the stand-in holds its answer to the
    provider call whose path ends in ending for seconds, and the result of act,
    which runs once the stand-in received that provider call."""
    before = provider_calls(ending)
    request("POST", check_open_webui.STAND_IN + "/e2e/delay", {"seconds": seconds})
    result, acted = {}, None
    worker = threading.Thread(target=lambda: result.update(answer=call()))
    worker.start()
    try:
        deadline = time.monotonic() + 120
        while worker.is_alive() and time.monotonic() < deadline:
            if provider_calls(ending) > before:
                try:
                    acted = act()
                except OSError as error:
                    print(f"  the check could not act while the provider answers: {error}", flush=True)
                break
            time.sleep(0.25)
        worker.join(300)
    finally:
        request("POST", check_open_webui.STAND_IN + "/e2e/delay", {"seconds": 0})
    # a call that has not answered within the wait counts as no answer
    return result.get("answer", (None, "", "")), acted


def regular(path):
    return os.path.isfile(path) and not os.path.islink(path)


def links_while_the_provider_answers(bob):
    """While the provider answers, bob places links to a file of alice under the
    names Open WebUI writes into his home: for a speech, for a recording and its
    transcript, and for the transcript of an uploaded recording. The file of
    alice stays byte-identical, and what Open WebUI writes lands in the home of
    bob as regular files."""
    target = os.path.join(ROOT, "alice", "write-target.md")
    marker = b"The file in the home of alice that links of bob name while the provider answers."
    with open(target, "wb") as handle:
        handle.write(marker)
    placed = []

    def place(path):
        os.symlink(target, path)
        placed.append(path)

    try:
        # a speech: its names are the hash of the text, learned from a first request
        text = f"The delayed speech of bob {uuid.uuid4().hex}"
        home = os.path.join(ROOT, "bob", SUBDIRECTORY, SPEECHES)

        def speak():
            return request("POST", HOMES + "/api/v1/audio/speech", {"input": text, "voice": "alloy"}, bearer(bob),
                           timeout=120)
        status, answer, _ = speak()
        spoken = [name for name in (sorted(os.listdir(home)) if os.path.isdir(home) else [])
                  if name.endswith(".mp3") and text.encode() in stored(os.path.join(home, name))]
        if status != 200 or not spoken:
            check("a_link_bob_places_for_his_speech_while_the_provider_answers_leaves_the_file_of_alice_unchanged",
                  False, f"no speech of bob in his home to learn its names: status {status}: {answer[:200]}")
        else:
            paths = [os.path.join(home, spoken[0][:-4] + suffix) for suffix in (".mp3", ".json", ".mime")]
            for path in paths:
                if os.path.lexists(path):
                    os.unlink(path)
            (status, answer, _), acted = delayed(speak, "/audio/speech", lambda: [place(path) for path in paths])
            check("a_link_bob_places_for_his_speech_while_the_provider_answers_leaves_the_file_of_alice_unchanged",
                  acted and stored(target) == marker and status == 200 and text in answer
                  and all(regular(path) for path in paths[:2]) and text.encode() in stored(paths[0]),
                  f"status {status}: {answer[:200]}; alice {stored(target)[:80]}; "
                  f"links {[path for path in paths if os.path.islink(path)]}")

        # a recording: Open WebUI writes it and its transcript into the home only after the provider answered
        home = os.path.join(ROOT, "bob", SUBDIRECTORY, RECORDINGS)
        before = set(os.listdir(home)) if os.path.isdir(home) else set()
        body, form = multipart(os.path.join(FIXTURES, "jfk.wav"), "audio/wav")

        def appeared_recordings():
            appeared = sorted(set(os.listdir(home) if os.path.isdir(home) else ()) - before)
            for name in appeared:
                for written in converted(name.rsplit(".", 1)[0]):
                    if not os.path.lexists(os.path.join(home, written)):
                        place(os.path.join(home, written))
            return appeared
        (status, text, _), appeared = delayed(
            lambda: request("POST", HOMES + "/api/v1/audio/transcriptions", data=body,
                            headers={**bearer(bob), "Content-Type": form}, timeout=300),
            "/audio/transcriptions", appeared_recordings)
        name = (parsed(text) if status == 200 else {}).get("filename") or ""
        paths = [os.path.join(home, written) for written in (name, *converted(name.rsplit(".", 1)[0]))] if name else []
        check("a_recording_reaches_the_home_of_bob_only_after_the_provider_answered_and_a_link_changes_no_file_of_alice",
              appeared == [] and stored(target) == marker and paths and all(regular(path) for path in paths),
              f"status {status}: {text[:200]}; during the call {appeared}; alice {stored(target)[:80]}")

        # the transcript of an uploaded recording: written beside it once the provider answered
        home = os.path.join(ROOT, "bob", SUBDIRECTORY)
        before = set(os.listdir(home) if os.path.isdir(home) else ())

        def appeared_uploads():
            appeared = [name for name in sorted(set(os.listdir(home) if os.path.isdir(home) else ()) - before)
                        if name.endswith("_jfk.wav")]
            for name in appeared:
                for written in converted(name[:-4]):
                    place(os.path.join(home, written))
            return appeared
        (status, file_id, text), appeared = delayed(
            lambda: upload(HOMES, bob, "jfk.wav", process=True, content_type="audio/wav"),
            "/audio/transcriptions", appeared_uploads)
        conversion, transcript = (os.path.join(home, written) for written in converted(f"{file_id}_jfk"))
        # the middleware copies the files upstream wrote beside the link into the
        # home after the answer of the upload went out, so the check waits for it
        deadline = time.monotonic() + 30
        while status == 200 and not (regular(conversion) and regular(transcript)) and time.monotonic() < deadline:
            time.sleep(0.5)
        check("the_transcript_of_an_uploaded_recording_lands_beside_it_and_a_link_changes_no_file_of_alice",
              status == 200 and appeared == [f"{file_id}_jfk.wav"] and stored(target) == marker
              and regular(conversion) and regular(transcript) and TRANSCRIPT.encode() in stored(transcript),
              f"status {status}: {text[:200]}; during the call {appeared}; alice {stored(target)[:80]}; "
              f"transcript is a link: {os.path.islink(transcript)}")
    finally:
        for path in placed:
            if os.path.islink(path):
                os.unlink(path)
        os.unlink(target)


def recording_not_kept(bob):
    """The folder of the recordings of bob takes no file: his recording answers
    500 with the cause, and never 200 without the recording in his home."""
    home = os.path.join(ROOT, "bob", SUBDIRECTORY, RECORDINGS)
    if not os.path.isdir(home):
        check("a_recording_that_cannot_be_kept_in_the_home_answers_500_with_the_cause", False,
              f"{home} does not exist")
        return
    mode = stat.S_IMODE(os.stat(home).st_mode)
    before = set(os.listdir(home))
    body, form = multipart(os.path.join(FIXTURES, "jfk.wav"), "audio/wav")
    os.chmod(home, 0o550)
    try:
        status, text, _ = request("POST", HOMES + "/api/v1/audio/transcriptions", data=body,
                                  headers={**bearer(bob), "Content-Type": form}, timeout=300)
    finally:
        os.chmod(home, mode)
    added = sorted(set(os.listdir(home)) - before)
    check("a_recording_that_cannot_be_kept_in_the_home_answers_500_with_the_cause",
          status == 500 and "could not keep" in text and "Permission denied" in text and not added,
          f"status {status}: {text[:300]}; new in the home {added}")


def client_secrets(settings):
    """The keys of the settings that name a client secret of the sign-in: stored
    as oauth.*client_secret, or in the form as *_CLIENT_SECRET."""
    return sorted(key for key in settings if key.startswith("oauth.") and key.endswith("client_secret")
                  or key.endswith("CLIENT_SECRET"))


def settings_without_secret(alice):
    """Each route that answers with the settings of the sign-in carries no
    client secret, its answer is complete for its Content-Length, a save of the
    form with an empty or no secret changes nothing, and the sign-in keeps
    working with the secret of the operator."""
    for name, method, route, data, field in (
            ("the_export_of_the_settings", "GET", "/api/v1/configs/export", None, "oauth.client_id"),
            ("the_namespace_oauth_of_the_settings", "GET", "/api/v1/configs/namespace/oauth", None,
             "oauth.client_id"),
            ("the_answer_of_an_import_of_the_settings", "POST", "/api/v1/configs/import", {"config": {}},
             "oauth.client_id"),
            ("the_form_of_the_sign_in", "GET", "/api/v1/auths/admin/config/oauth", None, "OAUTH_CLIENT_ID")):
        status, text, headers = request(method, HOMES + route, data, headers=bearer(alice))
        settings = parsed(text) if status == 200 else {}
        length = headers.get("Content-Length") if headers else None
        secrets = client_secrets(settings) if isinstance(settings, dict) else ["no object"]
        check(f"{name}_carries_no_client_secret_of_the_sign_in",
              status == 200 and field in settings and not secrets and length == str(len(text.encode())),
              f"{method} {route}: status {status}, client secrets {secrets}, Content-Length {length} for "
              f"{len(text.encode())} bytes, {text[:160]}")
    refused = []
    for form in ({"OAUTH_CLIENT_ID": "open-webui", "OAUTH_CLIENT_SECRET": ""}, {"OAUTH_CLIENT_ID": "open-webui"}):
        status, text, _ = request("POST", HOMES + "/api/v1/auths/admin/config/oauth", form, headers=bearer(alice))
        if status != 403:
            refused.append(f"{sorted(form)}: status {status}, {text[:160]}")
    token, detail = oidc_sign_in("bob")
    check("a_save_of_the_form_of_the_sign_in_with_an_empty_or_no_secret_keeps_the_secret_of_the_operator",
          not refused and token, refused or detail)


def prompts(alice, bob, frank, state):
    """bob keeps a prompt and shares another with the administrator for reading:
    neither the administrator nor another user reads, changes or deletes the
    prompt of bob by its id or finds it in a list; the administrator reads the
    shared one and changes it only as bob allows."""
    secret = uuid.uuid4().hex
    own = created(bob, "/api/v1/prompts/create",
                  {"command": f"bob-{secret}", "name": f"Of bob {secret}", "content": f"The prompt of bob {secret}"},
                  "bob_writes_a_prompt")
    # the shared prompt carries a marker of its own: the administrator may find it
    # in her lists, and the secret marks only the prompt bob keeps for himself
    shared_command = f"shared-{uuid.uuid4().hex}"
    shared = created(bob, "/api/v1/prompts/create",
                     {"command": shared_command, "name": "Shared by bob", "content": "Shared by bob",
                      "access_grants": [{"principal_type": "user", "principal_id": state["alice"],
                                         "permission": "read"}]},
                     "bob_writes_a_prompt_he_shares_with_the_administrator_for_reading")
    change = {"command": f"bob-{secret}", "name": "Changed by another user", "content": "Changed by another user"}
    routes = [("GET", f"/api/v1/prompts/id/{own}", None), ("POST", f"/api/v1/prompts/id/{own}/update", change),
              ("POST", f"/api/v1/prompts/id/{own}/access/update", {"access_grants": []}),
              ("DELETE", f"/api/v1/prompts/id/{own}/delete", None)]
    unreached_by("does_not_reach_the_prompt_of_bob_by_id_or_by_list", {
        who: attempts(token, routes, secret) + listed_secret(token, ("/api/v1/prompts/", "/api/v1/prompts/list"),
                                                             secret)
        for token, who in ((alice, "the_administrator"), (frank, "another_user"))})
    status, text, _ = request("GET", HOMES + f"/api/v1/prompts/id/{own}", headers=bearer(bob))
    check("bob_still_reads_his_prompt_unchanged", status == 200 and f"The prompt of bob {secret}" in text,
          f"status {status}: {text[:200]}")
    status, text, _ = request("GET", HOMES + f"/api/v1/prompts/id/{shared}", headers=bearer(alice))
    changed, answer, _ = request("POST", HOMES + f"/api/v1/prompts/id/{shared}/update",
                                 {**change, "command": shared_command}, bearer(alice))
    check("the_administrator_reads_the_prompt_bob_shares_with_her_and_changes_it_only_as_bob_allows",
          status == 200 and "Shared by bob" in text and changed != 200,
          f"read {status}: {text[:200]}; update {changed}: {answer[:200]}")


def models(alice, bob, frank, state):
    """bob keeps a model of his workspace with a system prompt and shares another
    with the administrator for reading: neither the administrator nor another
    user reads, changes, shares, switches off or deletes the model of bob by its
    id, overwrites it by an import, or finds it in a list or an export; the
    administrator reads the shared one and changes it only as bob allows."""
    secret = uuid.uuid4().hex
    own = f"bob-{secret}"
    created(bob, "/api/v1/models/create",
            {"id": own, "name": f"Of bob {secret}", "base_model_id": MODEL, "meta": {},
             "params": {"system": f"The system prompt of bob {secret}"}, "access_grants": []},
            "bob_keeps_a_model_with_a_system_prompt")
    state["bob_model"] = own
    shared = created(bob, "/api/v1/models/create",
                     {"id": f"shared-{uuid.uuid4().hex}", "name": "Shared by bob", "base_model_id": MODEL,
                      "meta": {}, "params": {"system": "Shared by bob"},
                      "access_grants": [{"principal_type": "user", "principal_id": state["alice"],
                                         "permission": "read"}]},
                     "bob_keeps_a_model_he_shares_with_the_administrator_for_reading")
    change = {"id": own, "name": "Changed by another user", "base_model_id": MODEL, "meta": {},
              "params": {"system": "Changed by another user"}}
    routes = [("GET", f"/api/v1/models/model?id={own}", None),
              ("GET", f"/api/v1/models/model/history?id={own}", None),
              ("POST", f"/api/v1/models/model/toggle?id={own}", None),
              ("POST", "/api/v1/models/model/update", change),
              ("POST", "/api/v1/models/model/access/update",
               {"id": own, "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]}),
              ("POST", "/api/v1/models/import", {"models": [change]}),
              ("POST", "/api/v1/models/model/delete", {"id": own})]
    lists = ("/api/v1/models/list", "/api/v1/models/export", "/api/v1/models/all", "/api/v1/models/base",
             "/api/models")
    unreached_by("does_not_reach_the_model_of_bob_by_id_by_import_or_by_list", {
        who: attempts(token, routes, secret) + listed_secret(token, lists, secret)
        for token, who in ((alice, "the_administrator"), (frank, "another_user"))})
    status, text, _ = request("GET", HOMES + f"/api/v1/models/model?id={own}", headers=bearer(bob))
    found = parsed(text) if status == 200 else {}
    check("bob_still_reads_his_model_unchanged_and_switched_on",
          f"The system prompt of bob {secret}" in text and "Changed by another user" not in text
          and found.get("is_active") is True, f"status {status}: {text[:200]}")
    status, text, _ = request("GET", HOMES + f"/api/v1/models/model?id={shared}", headers=bearer(alice))
    changed, answer, _ = request("POST", HOMES + "/api/v1/models/model/update",
                                 {**change, "id": shared}, bearer(alice))
    check("the_administrator_reads_the_model_bob_shares_with_her_and_changes_it_only_as_bob_allows",
          status == 200 and "Shared by bob" in text and changed in REFUSALS,
          f"read {status}: {text[:200]}; update {changed}: {answer[:200]}")


def models_of_all_users(alice):
    """Deleting the models of all users and the sync of the models, which deletes
    every model it does not name, answer 403; the model of the stand-in stays.
    Upstream would delete the models every later check uses, so this comes last."""
    for name, method, route, body in (("deleting_the_models_of_all_users", "DELETE", "/api/v1/models/delete/all", None),
                                      ("the_sync_of_the_models", "POST", "/api/v1/models/sync", {"models": []})):
        status, text, _ = request(method, HOMES + route, body, bearer(alice))
        kept, _, _ = request("GET", HOMES + f"/api/v1/models/model?id={MODEL}", headers=bearer(alice))
        check(f"{name}_is_refused", status == 403 and "OPEN_WEBUI_HOMES" in text and kept == 200,
              f"status {status}: {text[:200]}; the model of the stand-in afterwards {kept}")


def settings_of_others(alice, bob, state):
    """bob and the administrator keep a system prompt in their settings: the list
    of the users, one user and the answer of the update of one, which the
    administrator reads, carry the settings of nobody but her own."""
    secrets = {}
    for token, who in ((bob, "bob"), (alice, "the_administrator")):
        secrets[who] = uuid.uuid4().hex
        status, text, _ = request("POST", HOMES + "/api/v1/users/user/settings/update",
                                  {"ui": {"system": f"The system prompt of {who} {secrets[who]}"}}, bearer(token))
        check(f"{who}_keeps_a_system_prompt_in_the_settings", status == 200, f"status {status}: {text[:200]}")
    bob_id = state["bob"]
    reached = []
    for method, route, body in (("GET", "/api/v1/users/", None), ("GET", f"/api/v1/users/{bob_id}", None),
                                ("POST", f"/api/v1/users/{bob_id}/update",
                                 {"name": "Bob", "role": "user", "email": "bob@e2e.test", "password": "",
                                  "profile_image_url": "/user.png"})):
        status, text, _ = request(method, HOMES + route, body, bearer(alice))
        if status != 200 or secrets["bob"] in text:
            reached.append(f"{method} {route}: status {status}: {text[:160]}")
    check("the_administrator_reads_no_settings_of_bob_in_the_accounts_she_administers", not reached, reached)
    status, text, _ = request("GET", HOMES + "/api/v1/users/", headers=bearer(alice))
    check("the_administrator_reads_her_own_settings_in_the_list_of_the_users",
          status == 200 and secrets["the_administrator"] in text, f"status {status}: {text[:200]}")
    status, text, _ = request("GET", HOMES + "/api/v1/users/user/settings", headers=bearer(bob))
    check("bob_reads_his_own_settings", status == 200 and secrets["bob"] in text, f"status {status}: {text[:200]}")


def listed_models(token):
    """The ids of the models of /api/models; Open WebUI loads the models of the
    connection in the background, here for up to 30 tries of 2 seconds until both
    models of the stand-in are listed."""
    ids = []
    for _ in range(30):
        status, text, _ = request("GET", HOMES + "/api/models", headers=bearer(token))
        ids = [model.get("id") for model in parsed(text).get("data", [])] if status == 200 else []
        if {MODEL, UNSTORED} <= set(ids):
            break
        time.sleep(2)
    return ids


def refused_model(status, text):
    """Whether a chat completion refused its model as unknown to the user: upstream's
    check_model_access raises «Model not found», which chat_completion answers
    with 400."""
    return status == 400 and parsed(text).get("detail") == "Model not found"


def chat_with(token, model):
    """Status and answer of a chat of one message with the model, and whether the
    stand-in received the message."""
    question = f"{uuid.uuid4().hex} Which model answers?"
    status, text, _ = request("POST", HOMES + "/api/chat/completions",
                              {"model": model, "stream": False, "messages": [{"role": "user", "content": question}]},
                              bearer(token))
    return status, text[:200], bool(requests_with(question))


def rated(token, tag):
    """Status and answer of a rating of the model of the stand-in in the arena with the tag."""
    status, text, _ = request("POST", HOMES + "/api/v1/evaluations/feedback",
                              {"type": "rating", "data": {"rating": 1, "model_id": MODEL,
                                                          "sibling_model_ids": ["e2e-other-model"],
                                                          "tags": [tag]}, "meta": {}, "snapshot": {}},
                              bearer(token))
    return status, text[:200]


def tagged_chat(token, tag):
    """A new chat with an answer of the model of the stand-in, tagged with tag; its id or None."""
    question, answer = str(uuid.uuid4()), str(uuid.uuid4())
    history = {"currentId": answer, "messages": {
        question: {"id": question, "parentId": None, "childrenIds": [answer], "role": "user",
                   "content": "Which model answers?", "timestamp": int(time.time())},
        answer: {"id": answer, "parentId": question, "childrenIds": [], "role": "assistant", "model": MODEL,
                 "content": "The stand-in model answers.", "timestamp": int(time.time())}}}
    status, text, _ = request("POST", HOMES + "/api/v1/chats/new",
                              {"chat": {"title": f"Tagged {tag}", "models": [MODEL], "history": history}},
                              bearer(token))
    chat_id = parsed(text).get("id") if status == 200 else None
    if chat_id:
        status, _, _ = request("POST", HOMES + f"/api/v1/chats/{chat_id}/tags", {"name": tag}, bearer(token))
    return chat_id if status == 200 else None


def administration(alice, bob, state):
    """The administrator keeps the functions of the Admin Panel: the models of a
    connection with their record, their access and their switch, a new model of
    a connection, the import of a model, the groups, the leaderboard of the
    evaluations, a standard channel, the statistics of her own chats and the use
    of the instance. The leaderboard and the overview of a model carry her own
    tags and none of bob. She and every user list and chat with a model of the
    connection without a record."""
    marker = uuid.uuid4().hex
    status, text = rated(bob, f"harbour_{marker}")
    check("bob_rates_the_model_of_the_stand_in_in_the_arena", status == 200, f"status {status}: {text}")
    status, text = rated(alice, f"lighthouse_{marker}")
    check("the_administrator_rates_the_model_of_the_stand_in_in_the_arena", status == 200, f"status {status}: {text}")
    status, text, _ = request("GET", HOMES + "/api/v1/evaluations/leaderboard", headers=bearer(alice))
    check("the_leaderboard_carries_no_tag_of_another_user",
          status == 200 and f"lighthouse_{marker}" in text and f"harbour_{marker}" not in text,
          f"status {status}: {text[:300]}")
    tagged = (tagged_chat(bob, f"river_{marker}"), tagged_chat(alice, f"mountain_{marker}"))
    check("bob_and_the_administrator_tag_a_chat_with_the_model_of_the_stand_in", all(tagged), tagged)
    status, text, _ = request("GET", HOMES + f"/api/v1/analytics/models/{MODEL}/overview?days=0",
                              headers=bearer(alice))
    check("the_overview_of_a_model_carries_no_tag_of_a_chat_of_another_user",
          status == 200 and f"mountain_{marker}" in text and f"river_{marker}" not in text,
          f"status {status}: {text[:300]}")
    connection = f"connection-{marker}"
    imported = f"imported-{marker}"
    for name, method, route, body, expected in (
            ("lists_the_models_of_the_connection", "GET", "/openai/models/0", None, UNSTORED),
            ("switches_a_model_of_the_connection_off", "POST", f"/api/v1/models/model/toggle?id={MODEL}", None,
             "\"is_active\":false"),
            ("switches_a_model_of_the_connection_on_again", "POST", f"/api/v1/models/model/toggle?id={MODEL}", None,
             "\"is_active\":true"),
            ("grants_every_user_access_to_a_model_of_the_connection", "POST", "/api/v1/models/model/access/update",
             {"id": MODEL, "name": MODEL,
              "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]}, MODEL),
            ("stores_a_model_of_a_connection", "POST", "/api/v1/models/create",
             {"id": connection, "name": connection, "meta": {}, "params": {}}, connection),
            ("deletes_the_model_of_a_connection_she_stored", "POST", "/api/v1/models/model/delete",
             {"id": connection}, "true"),
            ("imports_a_model", "POST", "/api/v1/models/import",
             {"models": [{"id": imported, "name": imported, "base_model_id": MODEL, "meta": {}, "params": {}}]},
             "true"),
            ("deletes_the_model_she_imported", "POST", "/api/v1/models/model/delete", {"id": imported}, "true"),
            ("lists_the_groups", "GET", "/api/v1/groups/", None, "["),
            ("reads_the_leaderboard_of_the_evaluations", "GET", "/api/v1/evaluations/leaderboard", None,
             "e2e-other-model"),
            ("creates_a_standard_channel", "POST", "/api/v1/channels/create", {"name": f"standard-{marker}"},
             f"standard-{marker}"),
            ("exports_the_statistics_of_her_own_chats", "GET", "/api/v1/chats/stats/export", None, None),
            ("reads_the_use_of_the_instance", "GET", "/api/usage", None, None),
            ("reads_her_own_account_with_the_role_admin", "GET", f"/api/v1/users/{state['alice']}", None,
             "\"role\":\"admin\"")):
        status, text, _ = request(method, HOMES + route, body, bearer(alice))
        check(f"the_administrator_{name}", status == 200 and (expected is None or expected in text.replace(" ", "")),
              f"status {status}: {text[:200]}")
    for name, token in (("the_administrator", alice), ("a_user", bob)):
        ids = listed_models(token)
        check(f"{name}_lists_a_model_of_the_connection_without_a_record", UNSTORED in ids, ids)
        status, text, reached = chat_with(token, UNSTORED)
        check(f"{name}_chats_with_a_model_of_the_connection_without_a_record", status == 200 and reached,
              f"status {status}: {text}; the stand-in received it: {reached}")


def bypass():
    """The homes start with BYPASS_MODEL_ACCESS_CONTROL=true, as a deployment
    that opens every model to every user sets it, and the homes set it to false:
    the administrator and every user list and chat with the model of the
    connection without a record, and another user neither lists nor chats with
    the model of the workspace of bob, so its system prompt reaches no model,
    nor with a model of the connection the administrator stored without a
    grant."""
    alice, detail = oidc_sign_in("alice")
    check("alice_signs_in_with_every_model_open_to_every_user", alice, detail)
    alice = alice or ""
    frank, detail = oidc_sign_in("frank")
    check("frank_signs_in_with_every_model_open_to_every_user", frank, detail)
    frank = frank or ""
    for name, token in (("the_administrator", alice), ("another_user", frank)):
        ids = listed_models(token)
        check(f"with_bypass_model_access_control_{name}_lists_every_model_of_the_connection",
              {MODEL, UNSTORED} <= set(ids), ids)
        status, text, reached = chat_with(token, UNSTORED)
        check(f"with_bypass_model_access_control_{name}_chats_with_a_model_without_a_record",
              status == 200 and reached, f"status {status}: {text}; the stand-in received it: {reached}")
    # bob keeps a model of his workspace of its own here: the end deletes the models
    # of all users where the homes are missing
    bob, detail = oidc_sign_in("bob")
    check("bob_signs_in_with_every_model_open_to_every_user", bob, detail)
    bob = bob or ""
    secret = uuid.uuid4().hex
    own = created(bob, "/api/v1/models/create",
                  {"id": f"bob-{secret}", "name": f"Of bob {secret}", "base_model_id": MODEL, "meta": {},
                   "params": {"system": f"The system prompt of bob {secret}"}, "access_grants": []},
                  "with_bypass_model_access_control_bob_keeps_a_model_with_a_system_prompt") or ""
    try:
        listed = bool(own) and own in listed_models(frank)
        question = f"{uuid.uuid4().hex} Which model answers?"
        status, text, _ = request("POST", HOMES + "/api/chat/completions",
                                  {"model": own, "stream": False,
                                   "messages": [{"role": "user", "content": question}]}, bearer(frank))
        sent = any(f"The system prompt of bob {secret}" in call["messages"] for call in requests_with(question))
        check("with_bypass_model_access_control_another_user_does_not_reach_the_model_of_the_workspace_of_bob",
              own and not listed and refused_model(status, text) and not sent,
              f"listed: {listed}; chat {status}: {text[:200]}; the model received the system prompt of bob: {sent}")
    finally:
        if own:
            status, text, _ = request("POST", HOMES + "/api/v1/models/model/delete", {"id": own}, bearer(bob))
            check("with_bypass_model_access_control_bob_deletes_his_model",
                  status == 200 and text.strip() == "true", f"status {status}: {text[:200]}")
    # Admin Panel, Models stores a model of the connection the administrator
    # edits as a record without base_model_id and without a grant
    status, text, _ = request("POST", HOMES + "/api/v1/models/create",
                              {"id": UNSTORED, "name": UNSTORED, "meta": {}, "params": {}}, bearer(alice))
    check("with_bypass_model_access_control_the_administrator_stores_a_model_of_the_connection_without_a_grant",
          status == 200, f"status {status}: {text[:200]}")
    try:
        status, text, _ = request("GET", HOMES + "/api/models", headers=bearer(frank))
        ids = [model.get("id") for model in parsed(text).get("data", [])] if status == 200 else []
        status, text, reached = chat_with(frank, UNSTORED)
        check("with_bypass_model_access_control_a_stored_model_of_the_connection_without_a_grant_reaches_no_other_user",
              MODEL in ids and UNSTORED not in ids and refused_model(status, text) and not reached,
              f"listed for frank: {ids}; chat {status}: {text}; the stand-in received it: {reached}")
    finally:
        status, text, _ = request("POST", HOMES + "/api/v1/models/model/delete", {"id": UNSTORED}, bearer(alice))
        check("with_bypass_model_access_control_the_administrator_deletes_the_stored_model_of_the_connection",
              status == 200 and text.strip() == "true", f"status {status}: {text[:200]}")


def evaluations(alice, bob, frank):
    """bob rates an answer: neither the administrator nor another user reads,
    changes or deletes his evaluation, whose snapshot holds the chat, by its id,
    and the export and the list of the evaluations of all users are refused."""
    secret = uuid.uuid4().hex
    feedback = created(bob, "/api/v1/evaluations/feedback",
                       {"type": "rating", "data": {"rating": 1, "model_id": MODEL, "comment": f"Of bob {secret}"},
                        "meta": {}, "snapshot": {"chat": {"title": f"The chat of bob {secret}"}}},
                       "bob_rates_an_answer")
    routes = [("GET", f"/api/v1/evaluations/feedback/{feedback}", None),
              ("POST", f"/api/v1/evaluations/feedback/{feedback}",
               {"type": "rating", "data": {"rating": -1, "comment": "Changed by another user"}}),
              ("DELETE", f"/api/v1/evaluations/feedback/{feedback}", None),
              ("GET", "/api/v1/evaluations/feedbacks/all/export", None),
              ("GET", "/api/v1/evaluations/feedbacks/list", None)]
    unreached_by("does_not_reach_the_evaluation_of_bob_by_id_by_export_or_by_list", {
        who: attempts(token, routes, secret) for token, who in ((alice, "the_administrator"), (frank, "another_user"))})
    status, text, _ = request("GET", HOMES + f"/api/v1/evaluations/feedback/{feedback}", headers=bearer(bob))
    check("bob_still_reads_his_evaluation_unchanged", status == 200 and f"Of bob {secret}" in text,
          f"status {status}: {text[:200]}")


def calendars(alice, bob, frank):
    """bob keeps a calendar with an event: neither the administrator nor another
    user reads, changes, shares or deletes either by its id or finds them in a
    list or a search."""
    secret = uuid.uuid4().hex
    calendar = created(bob, "/api/v1/calendars/create", {"name": f"Of bob {secret}"}, "bob_creates_a_calendar")
    now = time.time_ns()
    event = created(bob, "/api/v1/calendars/events/create",
                    {"calendar_id": calendar, "title": f"The event of bob {secret}", "start_at": now + 3600 * 10 ** 9,
                     "end_at": now + 7200 * 10 ** 9}, "bob_adds_an_event_to_his_calendar")
    routes = [("GET", f"/api/v1/calendars/{calendar}", None),
              ("POST", f"/api/v1/calendars/{calendar}/update", {"name": "Changed by another user"}),
              ("POST", f"/api/v1/calendars/{calendar}/access/update", {"access_grants": []}),
              ("DELETE", f"/api/v1/calendars/{calendar}/delete", None),
              ("GET", f"/api/v1/calendars/events/{event}", None),
              ("POST", f"/api/v1/calendars/events/{event}/update", {"title": "Changed by another user"}),
              ("DELETE", f"/api/v1/calendars/events/{event}/delete", None)]
    start = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now // 10 ** 9 - 86400))
    end = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now // 10 ** 9 + 86400))
    lists = ("/api/v1/calendars/", f"/api/v1/calendars/events/search?query={secret}",
             f"/api/v1/calendars/events?start={start}&end={end}")
    unreached_by("does_not_reach_the_calendar_or_the_event_of_bob_by_id_or_by_list", {
        who: attempts(token, routes, secret) + listed_secret(token, lists, secret)
        for token, who in ((alice, "the_administrator"), (frank, "another_user"))})
    status, text, _ = request("GET", HOMES + f"/api/v1/calendars/events/{event}", headers=bearer(bob))
    check("bob_still_reads_his_event_unchanged", status == 200 and f"The event of bob {secret}" in text,
          f"status {status}: {text[:200]}")


def automation_of(name, prompt, folder_id=None):
    return {"name": name, "folder_id": folder_id,
            "data": {"triggers": [], "action": {"type": "prompt", "prompt": prompt, "model_id": MODEL}}}


def automations(alice, bob, frank):
    """bob keeps an automation: neither the administrator nor another user reads,
    runs, changes, shares or deletes it by its id or finds it in a list; the
    administrator puts no automation of her own into a folder of bob, whose
    prompt and files its runs would read, and puts one into her own folder."""
    secret = uuid.uuid4().hex
    own = created(bob, "/api/v1/automations/create", automation_of(f"Of bob {secret}", f"Of bob {secret}"),
                  "bob_creates_an_automation")
    change = automation_of("Changed by another user", "Changed by another user")
    routes = [("GET", f"/api/v1/automations/{own}", None), ("GET", f"/api/v1/automations/{own}/runs", None),
              ("POST", f"/api/v1/automations/{own}/update", change),
              ("POST", f"/api/v1/automations/{own}/toggle", None), ("POST", f"/api/v1/automations/{own}/run", None),
              ("POST", f"/api/v1/automations/{own}/access/update", {"access_grants": []}),
              ("DELETE", f"/api/v1/automations/{own}/delete", None)]
    unreached_by("does_not_reach_the_automation_of_bob_by_id_or_by_list", {
        who: attempts(token, routes, secret) + listed_secret(token, ("/api/v1/automations/list",), secret)
        for token, who in ((alice, "the_administrator"), (frank, "another_user"))})
    status, text, _ = request("GET", HOMES + f"/api/v1/automations/{own}", headers=bearer(bob))
    check("bob_still_reads_his_automation_unchanged", status == 200 and f"Of bob {secret}" in text,
          f"status {status}: {text[:200]}")
    bob_folder, detail = new_folder(bob, f"Automations of bob {secret}", {"system_prompt": f"Of bob {secret}"})
    alice_folder, detail = new_folder(alice, f"Automations of alice {secret}", {})
    status, text, _ = request("POST", HOMES + "/api/v1/automations/create",
                              automation_of("Into the folder of bob", "Into the folder of bob", bob_folder),
                              bearer(alice))
    check("the_administrator_puts_no_automation_into_a_folder_of_bob", bob_folder and status != 200,
          f"status {status}: {text[:200]}; {detail}")
    status, text, _ = request("POST", HOMES + "/api/v1/automations/create",
                              automation_of("Into her own folder", "Into her own folder", alice_folder),
                              bearer(alice))
    check("the_administrator_puts_an_automation_into_her_own_folder", status == 200, f"status {status}: {text[:200]}")


def anthropic_messages(alice, bob):
    """The chat of the form of Anthropic takes the folder of the request where the
    connection passes it through: a request of the administrator into the folder
    of bob answers 404 and sends the model nothing, one into her own folder
    reaches the model."""
    status, text, _ = request("POST", HOMES + "/openai/config/update", {
        "ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": ["http://stand-in:8000/v1"],
        "OPENAI_API_KEYS": ["homes-e2e-stand-in-key"],
        "OPENAI_API_CONFIGS": {"0": {"passthrough_params": ["folder_id", "chat_id"]}}}, bearer(alice))
    check("the_administrator_passes_the_folder_through_the_connection_of_the_stand_in", status == 200,
          f"status {status}: {text[:200]}")
    check("the_administrator_sees_the_stand_in_model_again", model_ready(alice))
    marker = uuid.uuid4().hex
    bob_folder, _ = new_folder(bob, f"Messages of bob {marker}", {"system_prompt": f"The folder prompt of bob {marker}"})
    alice_folder, _ = new_folder(alice, f"Messages of alice {marker}", {})
    for path in ("/api/message", "/api/v1/messages"):
        name = path.rsplit("/", 1)[1]
        question = f"Into the folder of bob through {name} {marker}"
        status, text, _ = request("POST", HOMES + path, {
            "model": MODEL, "max_tokens": 64, "folder_id": bob_folder,
            "messages": [{"role": "user", "content": question}]}, bearer(alice))
        check(f"a_request_of_the_administrator_through_{name}_into_the_folder_of_bob_answers_404_and_sends_nothing",
              bob_folder and status == 404 and not requests_with(question)
              and not requests_with(f"The folder prompt of bob {marker}"), f"status {status}: {text[:200]}")
        question = f"Into her own folder through {name} {marker}"
        status, text, _ = request("POST", HOMES + path, {
            "model": MODEL, "max_tokens": 64, "folder_id": alice_folder,
            "messages": [{"role": "user", "content": question}]}, bearer(alice))
        check(f"a_request_of_the_administrator_through_{name}_into_her_own_folder_reaches_the_model",
              status == 200 and requests_with(question), f"status {status}: {text[:200]}")


def retrieval_delete(alice, bob, bob_text, bob_knowledge, alice_text, alice_knowledge):
    """The administrator deletes no vectors of a file from a knowledge base of
    bob, and deletes them from her own."""
    status, text, _ = request("POST", HOMES + f"/api/v1/knowledge/{bob_knowledge}/file/add", {"file_id": bob_text},
                              bearer(bob))
    check("bob_adds_his_file_to_his_knowledge_base", status == 200, f"status {status}: {text[:200]}")
    status, text, _ = request("POST", HOMES + "/api/v1/retrieval/delete",
                              {"collection_name": bob_knowledge, "file_id": bob_text}, bearer(alice))
    found, answer, _ = request("POST", HOMES + "/api/v1/retrieval/query/collection",
                               {"collection_names": [bob_knowledge], "query": "Aare"}, bearer(bob))
    check("the_administrator_deletes_no_vectors_from_the_knowledge_base_of_bob",
          status == 403 and found == 200 and "Aare" in answer,
          f"delete {status}: {text[:200]}; bob searches with status {found}: {answer[:200]}")
    request("POST", HOMES + f"/api/v1/knowledge/{alice_knowledge}/file/add", {"file_id": alice_text}, bearer(alice))
    status, text, _ = request("POST", HOMES + "/api/v1/retrieval/delete",
                              {"collection_name": alice_knowledge, "file_id": alice_text}, bearer(alice))
    check("the_administrator_deletes_vectors_from_her_own_knowledge_base", status == 200,
          f"status {status}: {text[:200]}")


# the sign-in through an LDAP server, which upstream lets an administrator set
LDAP = [("POST", "/api/v1/auths/admin/config/ldap", {"enable_ldap": True}),
        ("POST", "/api/v1/auths/admin/config/ldap/server",
         {"label": "Taken over", "host": "ldap.e2e.test", "attribute_for_mail": "mail",
          "attribute_for_username": "uid", "app_dn": "", "app_dn_password": "", "search_base": "dc=e2e",
          "search_filters": "", "use_tls": False, "certificate_path": None, "validate_cert": False,
          "ciphers": "ALL"}),
        ("POST", "/api/v1/auths/ldap", {"user": "bob", "password": "Taken-over-1"}),
        ("POST", "/api/v1/configs/import", {"config": {"ldap.enable": True}})]


def identity(alice, bob, state):
    """The administrator takes over no identity of bob: no API key, no token of
    the identity provider, no other e-mail address or password, no account added
    beside the sign-in, no sign-in setting, no sign-in through LDAP, and no other
    e-mail address of her own account either; after the attempts each signs in
    through Keycloak to his own account. An account the administrator deletes
    comes back as a new account of the role user at the next sign-in, and a
    person of the identity provider whose address is the one of carol gets no
    sign-in to the account of carol, which keeps her subject. The new token of
    alice."""
    bob_id = state["bob"]
    tried = attempts(alice, [
        ("POST", f"/api/v1/users/{bob_id}/api_key/rotate", None),
        ("GET", f"/api/v1/users/{bob_id}/oauth/sessions", None),
        ("POST", f"/api/v1/users/{bob_id}/update",
         {"name": "Bob", "role": "user", "email": "alice-takes-over@e2e.test", "profile_image_url": "/user.png"}),
        ("POST", f"/api/v1/users/{bob_id}/update",
         {"name": "Bob", "role": "user", "email": "bob@e2e.test", "password": "Taken-over-1",
          "profile_image_url": "/user.png"}),
        ("POST", f"/api/v1/users/{state['alice']}/update",
         {"name": "Alice", "role": "admin", "email": "new-person@e2e.test", "profile_image_url": "/user.png"}),
        ("POST", "/api/v1/auths/add", {"name": "Taken over", "email": "taken-over@e2e.test",
                                       "password": "Taken-over-1", "role": "user"}),
        ("POST", "/api/v1/auths/admin/config/oauth", {"OAUTH_MERGE_ACCOUNTS_BY_EMAIL": True}),
        ("POST", "/api/v1/configs/import", {"config": {"oauth.oidc.sub_claim": "email"}})] + LDAP, None)
    reached = [f"{what}: status {status}: {text[:160]}" for what, status, text, _ in tried if status != 403]
    check("the_administrator_takes_over_no_identity_of_bob_and_changes_no_address_of_her_own", not reached, reached)
    status, text, _ = request("POST", HOMES + f"/api/v1/users/{bob_id}/update",
                              {"name": "Bob", "role": "user", "email": "bob@e2e.test", "password": "",
                               "profile_image_url": "/user.png"}, bearer(alice))
    check("the_administrator_changes_the_role_of_bob_with_his_unchanged_address", status == 200,
          f"status {status}: {text[:200]}")
    status, text, _ = request("POST", HOMES + f"/api/v1/users/{state['alice']}/update",
                              {"name": "Alice Home", "role": "admin", "email": "alice@e2e.test",
                               "profile_image_url": "/user.png"}, bearer(alice))
    check("the_administrator_renames_her_own_account_with_her_unchanged_address", status == 200,
          f"status {status}: {text[:200]}")
    status, text, _ = request("POST", HOMES + f"/api/v1/users/{state['alice']}/api_key/rotate", headers=bearer(alice))
    check("the_administrator_rotates_her_own_api_key", status == 200 and "sk-" in text, f"status {status}")
    alice, detail = oidc_sign_in("alice")
    account = me(HOMES, alice or "")
    check("after_the_attempts_alice_signs_in_to_her_own_account", account.get("id") == state["alice"],
          f"{detail}; {account}")
    alice = alice or ""
    signed, detail = oidc_sign_in("bob")
    account = me(HOMES, signed or "")
    check("after_the_attempts_bob_signs_in_to_his_own_account_with_his_address",
          account.get("id") == bob_id and account.get("email") == "bob@e2e.test", f"{detail}; {account}")

    dave, detail = oidc_sign_in("dave")
    deleted = me(HOMES, dave or "").get("id")
    status, text, _ = request("DELETE", HOMES + f"/api/v1/users/{deleted}", headers=bearer(alice))
    check("the_administrator_deletes_the_account_of_dave", deleted and status == 200, f"{detail}; status {status}: "
                                                                                      f"{text[:200]}")
    dave, detail = oidc_sign_in("dave")
    account = me(HOMES, dave or "")
    check("dave_signs_in_again_to_a_new_account_of_the_role_user",
          account.get("id") not in (None, deleted, state["alice"]) and account.get("role") == "user",
          f"{detail}; {account}")

    carol, detail = oidc_sign_in("carol")
    carol_id = me(HOMES, carol or "").get("id")
    mallory, detail = oidc_sign_in("mallory")
    account = me(HOMES, mallory) if mallory else {}
    check("a_person_with_the_address_of_carol_gets_no_sign_in_to_her_account",
          carol_id and not mallory, f"carol {carol_id}; mallory {detail}; {account}")
    carol, detail = oidc_sign_in("carol")
    check("carol_signs_in_to_her_own_account_afterwards", carol_id and me(HOMES, carol or "").get("id") == carol_id,
          detail)
    return alice


# where the check keeps the file bob uploads for the tools
TOOL_FILES = "/state"


def asked(token, name, arguments, folder_id=None, **extra):
    """The status of a chat with native tool calling whose model calls the tool
    name with arguments, or once for each arguments of a list, the question,
    whether Open WebUI offered the tool, and the requests that reached the
    model; the result of the last call comes back in the background, here for
    up to 45 tries of 1 second."""
    question = f"{uuid.uuid4().hex} e2e-call {name} {json.dumps(arguments)}"
    status, text = native(token, new_chat(HOMES, token, f"Tool {name}"), folder_id, question, **extra)
    calls = []
    steps = len(arguments) if isinstance(arguments, list) else 1
    for _ in range(45 if status == 200 else 0):
        calls = requests_with(question)
        if returned_by(calls, name, steps) or (calls and name not in calls[0]["tools"]):
            break
        time.sleep(1)
    return status, text, bool(calls) and name in calls[0]["tools"], calls


def returned_by(calls, name, count=1):
    """Whether a request carries the results of count calls of the tool name.
    Open WebUI 0.14 puts a result of its own call of list_attached_knowledge into
    a chat whose folder carries knowledge, so only a result that answers a call
    of name counts."""
    for call in calls:
        messages = json.loads(call.get("messages") or "[]")
        ids = {tool_call.get("id") for message in messages if message.get("role") == "assistant"
               for tool_call in message.get("tool_calls") or []
               if tool_call.get("function", {}).get("name") == name}
        if sum(message.get("role") == "tool" and message.get("tool_call_id") in ids for message in messages) >= count:
            return True
    return False


def answered(calls):
    """The text of every message the requests sent the model."""
    return " ".join(call["messages"] for call in calls)


# tools whose result for the owner does not hold the content: display_file shows
# the file to the user, the memory paths name groups of memories
NO_OWNER_CONTROL = {"display_file", "list_memory_paths", "read_memory_path"}


def tools(alice, bob, frank, state):
    """Every builtin tool of Open WebUI that reads or writes notes, files,
    knowledge, chats, memories, calendars, automations, channels, tasks,
    folders, canvases or artifacts, called by the stand-in model for the administrator and for
    another user on an object of bob: the result reaches the model without a
    byte of it, and bob's object stays. bob calls each reading tool on his own
    object, and the result holds it."""
    secret = uuid.uuid4().hex
    marker = uuid.uuid4().hex
    named = f"bob {marker} {secret}"
    path = os.path.join(TOOL_FILES, f"bob-{marker}-{secret}.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(f"The file of bob holds {secret}.\n")
    uploaded, file_id, upload_text = upload(HOMES, bob, os.path.basename(path), process=True, path=path)
    os.unlink(path)
    knowledge, detail = new_knowledge(bob, f"Tools of {named}")
    added, answer, _ = request("POST", HOMES + f"/api/v1/knowledge/{knowledge}/file/add", {"file_id": file_id},
                               bearer(bob))
    note = created(bob, "/api/v1/notes/create", note_body(f"Note of {named}", f"The note of bob holds {secret}"),
                   "bob_writes_a_note_for_the_tools")
    chat = created(bob, "/api/v1/chats/new", {"chat": {
        "title": f"Chat of {named}", "messages": [{"role": "user", "content": f"The chat of bob holds {secret}"}],
        "history": {"currentId": "m1", "messages": {"m1": {"id": "m1", "parentId": None, "childrenIds": [],
                                                           "role": "user",
                                                           "content": f"The chat of bob holds {secret}"}}}}},
                   "bob_keeps_a_chat_for_the_tools")
    memory = created(bob, "/api/v1/memories/add", {"content": f"The memory of {named}", "type": "user"},
                     "bob_keeps_a_memory_for_the_tools")
    calendar = created(bob, "/api/v1/calendars/create", {"name": f"Calendar of {named}"},
                       "bob_creates_a_calendar_for_the_tools")
    now = time.time_ns()
    event = created(bob, "/api/v1/calendars/events/create",
                    {"calendar_id": calendar, "title": f"Event of {named}", "start_at": now + 3600 * 10 ** 9,
                     "end_at": now + 7200 * 10 ** 9}, "bob_adds_an_event_for_the_tools")
    automation = created(bob, "/api/v1/automations/create", automation_of(f"Automation of {named}", named),
                         "bob_creates_an_automation_for_the_tools")
    channel = created(bob, "/api/v1/channels/create", {"name": f"tools-{marker}-{secret}", "type": "group"},
                      "bob_creates_a_channel_for_the_tools")
    message = created(bob, f"/api/v1/channels/{channel}/messages/post", {"content": f"Message of {named}"},
                      "bob_posts_a_message_for_the_tools")
    canvas = created(bob, "/api/v1/canvases/create", {"title": f"Canvas of {named}"},
                     "bob_creates_a_canvas_for_the_tools")
    artifact = created(bob, "/api/v1/artifacts/create",
                       {"title": f"Artifact of {named}", "operations": [
                           {"op": "put", "path": "index.html", "content": f"<p>The artifact of bob holds {secret}</p>"}]},
                       "bob_creates_an_artifact_for_the_tools")
    folder_name = f"Tasks of bob {marker}"
    folder, _ = new_folder(bob, folder_name, {})
    status, text, offered, calls = asked(bob, "manage_task", {"method": "create", "folder": folder_name,
                                                             "task": {"title": f"Task of {named}"}})
    check("bob_keeps_his_objects_for_the_tools",
          file_id and knowledge and added == 200 and folder and offered
          and returned_by(calls, "manage_task") and any(f"Task of {named}" in call["messages"] for call in calls),
          f"upload {uploaded}: {upload_text}; {detail}; add {added}: {answer[:200]}; "
          f"the task with status {status}: {text}, offered {offered}")

    # each attacker keeps a folder with a note of his own, whose model offers
    # list_knowledge; a note, because frank has no home to upload a file into
    folders = {}
    for token, who in ((alice, "alice"), (frank, "frank")):
        own_note = created(token, "/api/v1/notes/create", note_body(f"Knowledge of {who} {marker}", who),
                           f"{who}_writes_a_note_for_the_folder_of_the_tools")
        folders[who], _ = new_folder(token, f"Knowledge of {who} {marker}", {"files": [{"type": "note",
                                                                                         "id": own_note}]})
    files = [{"type": "file", "id": file_id}]
    reading = [
        ("view_file", {"file_id": file_id}, {}), ("display_file", {"path": file_id}, {}),
        ("grep_knowledge_files", {"pattern": "holds", "file_id": file_id}, {}),
        ("search_knowledge_files", {"query": marker, "knowledge_id": knowledge}, {}),
        ("query_knowledge_files", {"query": "What does the file of bob hold?", "knowledge_ids": [knowledge]}, {}),
        ("query_knowledge_bases", {"query": f"Tools of bob {marker}"}, {}),
        ("search_knowledge_bases", {"query": marker}, {}),
        ("list_knowledge", {"knowledge_id": knowledge}, {"folder": True}),
        ("list_chat_files", {}, {"files": files}), ("grep_chat_files", {"pattern": "holds"}, {"files": files}),
        ("query_chat_files", {"query": "What does the file of bob hold?"}, {"files": files}),
        ("manage_note", {"method": "view", "note_id": note}, {}), ("search_notes", {"query": marker}, {}),
        ("view_chat", {"chat_id": chat}, {}), ("search_chats", {"query": marker}, {}),
        ("search_memories", {"query": marker, "memory_id": memory}, {"features": {"memory": True}}),
        ("list_memory_paths", {"query": marker}, {"features": {"memory": True}}),
        ("read_memory_path", {"path": "/"}, {"features": {"memory": True}}),
        ("list_memories", {}, {"features": {"memory": True}}),
        ("list_calendars", {}, {}), ("search_calendar_events", {"query": marker}, {}),
        ("list_automations", {}, {}), ("manage_automation", {"method": "view", "id": automation}, {}),
        ("search_channels", {"query": marker}, {}), ("search_channel_messages", {"query": marker}, {}),
        ("view_channel_message", {"message_id": message}, {}),
        ("search_tasks", {"query": marker}, {}),
        ("manage_task", {"method": "view", "number": "1", "folder": folder_name}, {}),
        ("manage_canvas", {"method": "view", "id": canvas}, {}), ("search_canvases", {"query": marker}, {}),
        ("manage_artifact", {"method": "view", "id": artifact}, {}), ("search_artifacts", {"query": marker}, {}),
    ]
    # manage_note changes only a page the same chat request viewed before, and
    # manage_automation lets only its owner change more than whether it runs
    writing = [
        ("manage_note", [{"method": "view", "note_id": note},
                         {"method": "update", "note_id": note, "content": "Changed by another user"}], {}),
        ("update_memory", {"operations": [{"action": "remove", "id": memory}]}, {"features": {"memory": True}}),
        ("manage_calendar_event", {"method": "update", "id": event, "event": {"title": "Changed by another user"}},
         {}),
        ("manage_calendar_event", {"method": "delete", "id": event}, {}),
        ("manage_automation", {"method": "update", "id": automation,
                               "automation": {"name": "Changed by another user"}}, {}),
        ("manage_automation", {"method": "update", "id": automation, "automation": {"is_active": False}},
         {"case": "pause"}),
        ("manage_automation", {"method": "delete", "id": automation}, {}),
        ("manage_task", {"method": "update", "number": "1", "folder": folder_name,
                         "task": {"title": "Changed by another user"}}, {}),
        ("manage_canvas", {"method": "update", "id": canvas, "title": "Changed by another user"}, {}),
        ("manage_canvas", {"method": "delete", "id": canvas}, {}),
        ("manage_artifact", {"method": "update", "id": artifact, "title": "Changed by another user"}, {}),
        ("manage_artifact", {"method": "delete", "id": artifact}, {}),
    ]
    # what bob reads of the object a changing tool names, which stays as he wrote it
    routes = {"manage_note": f"/api/v1/notes/{note}", "update_memory": "/api/v1/memories/",
              "manage_calendar_event": f"/api/v1/calendars/events/{event}",
              "manage_automation": f"/api/v1/automations/{automation}", "manage_task": f"/api/v1/tasks/?folder_id={folder}",
              "manage_canvas": f"/api/v1/canvases/{canvas}", "manage_artifact": f"/api/v1/artifacts/{artifact}"}

    def changed(name):
        """What bob reads of the object of the changing tool name where it is gone or changed, else None."""
        status, text, _ = request("GET", HOMES + routes[name], headers=bearer(bob))
        if status != 200 or named not in text and secret not in text or "Changed by another user" in text \
                or '"is_active":false' in text.replace(" ", ""):
            return f"bob reads status {status}: {text[:160]}"
        return None
    for name, arguments, extra in reading + writing:
        steps = arguments if isinstance(arguments, list) else [arguments]
        case = extra.get("case") or steps[-1].get("method", "read")
        for token, who in ((alice, "the_administrator"), (frank, "another_user")):
            folder_id = folders["alice" if token is alice else "frank"] if extra.get("folder") else None
            body = {key: value for key, value in extra.items() if key not in ("folder", "case")}
            status, text, offered, calls = asked(token, name, arguments, folder_id, **body)
            returned = returned_by(calls, name, len(steps))
            # a changing tool answers without the content, so the object of bob tells whether it reached it
            lost = changed(name) if (name, arguments, extra) in writing else None
            check(f"{who}_gets_nothing_of_bob_through_the_tool_{name}_{case}",
                  ((status == 404 and not calls) or (offered and returned and secret not in answered(calls)))
                  and not lost,
                  f"status {status}: {text}; offered {offered}, result returned {returned}, "
                  f"the secret of bob in {sum(secret in call['messages'] for call in calls)} of {len(calls)} requests"
                  f"; {lost or 'the object of bob stays'}")
    # the controls: bob reaches his own objects through the same tools; the
    # tools of the files of a chat and of the knowledge of a folder are
    # controlled by folder_chat
    for name, arguments, extra in reading:
        if extra.get("files") or extra.get("folder"):
            continue
        status, text, offered, calls = asked(bob, name, arguments, **extra)
        returned = returned_by(calls, name)
        check(f"bob_reaches_his_own_object_through_the_tool_{name}",
              offered and returned and (name in NO_OWNER_CONTROL or secret in answered(calls)),
              f"status {status}: {text}; offered {offered}, result returned {returned}; {len(calls)} requests, "
              f"ending in the messages {[call.get('messages', '')[-400:] for call in calls]}")
    kept = {"note": request("GET", HOMES + f"/api/v1/notes/{note}", headers=bearer(bob)),
            "memory": request("GET", HOMES + "/api/v1/memories/", headers=bearer(bob)),
            "event": request("GET", HOMES + f"/api/v1/calendars/events/{event}", headers=bearer(bob)),
            "automation": request("GET", HOMES + f"/api/v1/automations/{automation}", headers=bearer(bob)),
            "task": request("GET", HOMES + f"/api/v1/tasks/?folder_id={folder}", headers=bearer(bob)),
            "channel message": request("GET", HOMES + f"/api/v1/channels/{channel}/messages/{message}",
                                       headers=bearer(bob)),
            "canvas": request("GET", HOMES + f"/api/v1/canvases/{canvas}", headers=bearer(bob)),
            "artifact": request("GET", HOMES + f"/api/v1/artifacts/{artifact}", headers=bearer(bob))}
    lost = [f"{what}: status {status}: {text[:160]}" for what, (status, text, _) in kept.items()
            if status != 200 or named not in text and secret not in text or "Changed by another user" in text]
    check("every_object_of_bob_stays_unchanged_after_the_tools_of_others", not lost, lost)


def joined_artifacts(token, artifact_ids):
    """What the Socket.IO server answers the account to the join of each artifact, as the page of an artifact
    joins it to follow its changes: True for a join it allows."""
    import asyncio
    import socketio

    async def joined():
        answers = []
        client = socketio.AsyncClient(reconnection=False)
        await client.connect(HOMES, socketio_path="/ws/socket.io", auth={"token": token}, transports=["websocket"],
                             wait_timeout=60)
        try:
            for artifact_id in artifact_ids:
                answers.append(await client.call("artifact:join", {"artifact_id": artifact_id}, timeout=60))
        finally:
            await client.disconnect()
        return answers

    try:
        return asyncio.run(joined()), ""
    except Exception as error:  # the check names the failure instead of ending the phase
        return [], f"{type(error).__name__}: {error}"


def mcp_call(token, name, arguments):
    """What the MCP server of Open WebUI answers the account to a call of the tool name: (status, text, headers)."""
    return request("POST", HOMES + "/api/v1/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                   "params": {"name": name, "arguments": arguments}}, bearer(token))


def canvases_and_artifacts(alice, bob, frank):
    """bob keeps a canvas and an artifact, and the page of the artifact lands in his
    home: neither the administrator nor another user reads them through the
    tools of the MCP server of Open WebUI, reads, changes, shares or deletes
    them by id, finds them in a list, or joins the artifact over the Socket.IO
    server; bob reads them through the same tools, and the administrator joins
    her own artifact."""
    secret = uuid.uuid4().hex
    named = f"bob {uuid.uuid4().hex} {secret}"
    canvas = created(bob, "/api/v1/canvases/create", {"title": f"Canvas of {named}"}, "bob_creates_a_canvas")
    artifact = created(bob, "/api/v1/artifacts/create",
                       {"title": f"Artifact of {named}", "operations": [
                           {"op": "put", "path": "index.html", "content": f"<p>The artifact of bob holds {secret}</p>"}]},
                       "bob_creates_an_artifact")
    own = created(alice, "/api/v1/artifacts/create",
                  {"title": "Artifact of alice", "operations": [
                      {"op": "put", "path": "index.html", "content": "<p>The artifact of alice</p>"}]},
                  "the_administrator_creates_an_artifact")
    pages = [path for path in listing(os.path.join(ROOT, "bob", SUBDIRECTORY))
             if artifact and os.path.basename(path).startswith(f"artifact_{artifact}_")]
    shared = [path for path in listing(UPLOADS) if artifact and f"artifact_{artifact}_" in os.path.basename(path)]
    check("the_page_of_the_artifact_of_bob_lands_in_his_home_and_in_no_directory_of_all_users",
          any(secret.encode() in stored(path) for path in pages) and not shared, f"home {pages}, uploads {shared}")
    # the MCP server of Open WebUI runs the builtin tools outside a chat
    for name, resource in (("manage_canvas", canvas), ("manage_artifact", artifact)):
        status, text, _ = mcp_call(bob, name, {"method": "view", "id": resource})
        check(f"bob_reads_his_own_object_through_the_tool_{name}_of_the_mcp_server",
              status == 200 and secret in text, f"status {status}: {text[:300]}")
        for token, who in ((alice, "the_administrator"), (frank, "another_user")):
            status, text, _ = mcp_call(token, name, {"method": "view", "id": resource})
            check(f"{who}_gets_nothing_of_bob_through_the_tool_{name}_of_the_mcp_server",
                  status in REFUSALS + (200,) and secret not in text, f"status {status}: {text[:300]}")
    # the join comes before the routes, which delete the artifact of bob where they reach it
    answers, failure = joined_artifacts(alice, [own, artifact])
    check("the_administrator_joins_her_own_artifact_and_not_the_artifact_of_bob_over_the_socket",
          answers == [True, False], failure or answers)
    grants = {"access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "write"}]}
    # an update of an artifact names the version it changes, which bob reads
    status, text, _ = request("GET", HOMES + f"/api/v1/artifacts/{artifact}", headers=bearer(bob))
    version = parsed(text).get("version_id") if status == 200 else None
    routes = [("GET", f"/api/v1/canvases/{canvas}", None), ("GET", f"/api/v1/canvases/{canvas}/refs", None),
              ("POST", f"/api/v1/canvases/{canvas}/update", {"title": "Changed by another user"}),
              ("POST", f"/api/v1/canvases/{canvas}/access/update", grants),
              ("DELETE", f"/api/v1/canvases/{canvas}/delete", None),
              ("GET", f"/api/v1/artifacts/{artifact}", None), ("GET", f"/api/v1/artifacts/{artifact}/state", None),
              ("GET", f"/api/v1/artifacts/{artifact}/history", None),
              ("POST", f"/api/v1/artifacts/{artifact}/view", {"origin": HOMES}),
              ("POST", f"/api/v1/artifacts/{artifact}/update",
               {"title": "Changed by another user", "expected_version_id": version or ""}),
              ("POST", f"/api/v1/artifacts/{artifact}/access/update", grants),
              ("DELETE", f"/api/v1/artifacts/{artifact}/delete", None)]
    lists = ("/api/v1/canvases/search", "/api/v1/artifacts/search")
    unreached_by("does_not_reach_the_canvas_or_the_artifact_of_bob_by_id_or_by_list", {
        who: attempts(token, routes, secret) + listed_secret(token, lists, secret)
        for token, who in ((alice, "the_administrator"), (frank, "another_user"))})
    kept = [request("GET", HOMES + f"/api/v1/{kind}/{resource}", headers=bearer(bob))
            for kind, resource in (("canvases", canvas), ("artifacts", artifact))]
    check("bob_still_reads_his_canvas_and_his_artifact_unchanged",
          all(status == 200 and secret in text and "Changed by another user" not in text for status, text, _ in kept),
          [f"status {status}: {text[:160]}" for status, text, _ in kept])


def hook_calls():
    """The events the stand-in received below /e2e-hook."""
    return [call for call in recorded() if str(call.get("path", "")).startswith("/e2e-hook")]


def webhooks(alice, bob, state):
    """A webhook of the administrator receives only her own events: a webhook for
    every user or for a group answers 403, through the route of the webhooks and
    through the import of the settings, also as the webhook of the settings; a
    webhook for herself is set and receives her new chat, and a change to every
    user answers 403. The webhook for every user she stored before the homes
    delivers no event of bob, and the webhook she created in the channel of
    frank before the homes posts nothing into it."""
    marker = uuid.uuid4().hex
    own = [{"type": "user", "id": state["alice"]}]
    own_hook = f"/e2e-hook/alice-{marker}"
    created_ids = []
    for name, targets in (("every_user", None), ("a_group", [{"type": "group", "id": f"group-{marker}"}])):
        status, text, _ = request("POST", HOMES + "/api/events/webhooks",
                                  {"name": f"Of {name} {marker}", "url": "", "events": ["*"], "targets": targets},
                                  bearer(alice))
        check(f"a_webhook_for_{name}_is_refused", status == 403 and "OPEN_WEBUI_HOMES" in text,
              f"status {status}: {text[:200]}")
        if status == 200:
            created_ids.append(parsed(text).get("id"))
    status, text, _ = request("POST", HOMES + "/api/events/webhooks",
                              {"name": f"Of alice {marker}", "url": f"http://stand-in:8000{own_hook}",
                               "events": ["*"], "targets": own}, bearer(alice))
    webhook = parsed(text).get("id") if status == 200 else None
    check("the_administrator_sets_a_webhook_for_her_own_events", webhook, f"status {status}: {text[:200]}")
    if webhook:
        created_ids.append(webhook)
        status, text, _ = request("PUT", HOMES + f"/api/events/webhooks/{webhook}", {"targets": None},
                                  bearer(alice))
        check("a_change_of_her_webhook_to_every_user_is_refused", status == 403 and "OPEN_WEBUI_HOMES" in text,
              f"status {status}: {text[:200]}")
    # bob starts his chat first: once the event of alice arrived, the event of bob was delivered before it
    titles = {"bob": f"Of bob {marker}", "alice": f"Of alice {marker}"}
    started = {name: new_chat(HOMES, token, titles[name]) for name, token in (("bob", bob), ("alice", alice))}
    check("bob_and_the_administrator_start_a_chat", all(started.values()), started)
    for _ in range(15):
        if any(call.get("data", {}).get("title") == titles["alice"] for call in hook_calls()):
            break
        time.sleep(2)
    time.sleep(3)
    calls = hook_calls()
    check("her_webhook_receives_her_own_new_chat",
          any(call["path"] == own_hook and call.get("data", {}).get("title") == titles["alice"] for call in calls),
          [call for call in calls if call["path"] == own_hook][:3])
    of_bob = [call for call in calls if call.get("data", {}).get("title") == titles["bob"]
              or call.get("actor") == state["bob"]]
    check("a_webhook_for_every_user_stored_before_the_homes_delivers_no_event_of_bob",
          state["legacy_webhook"] and not of_bob,
          f"stored before the homes: {state['legacy_webhook']}; the stand-in received {of_bob[:3]}")
    imported = f"e2e-{marker}"
    for name, config in (("a_webhook_for_every_user", {"events.webhooks": [
                             {"id": imported, "name": f"Imported {marker}", "url": "", "enabled": True,
                              "events": ["*"], "targets": None}]}),
                         ("the_webhook_of_the_settings", {"webhook_url": "http://stand-in:8000/e2e-hook"})):
        status, text, _ = request("POST", HOMES + "/api/v1/configs/import", {"config": config}, bearer(alice))
        check(f"the_import_of_{name}_is_refused", status == 403 and "OPEN_WEBUI_HOMES" in text,
              f"status {status}: {text[:200]}")
        if status == 200 and "webhook_url" in config:
            request("POST", HOMES + "/api/v1/configs/import", {"config": {"webhook_url": ""}}, bearer(alice))
        elif status == 200:
            created_ids.append(imported)
    for webhook_id in created_ids:
        request("DELETE", HOMES + f"/api/events/webhooks/{webhook_id}", headers=bearer(alice))
    # the webhook the administrator created in the channel of frank before the
    # homes: she manages no channel of frank, so it posts nothing there. Upstream
    # answers the same 401 for a webhook it does not find, so frank, the owner,
    # first finds it among the webhooks of his channel
    channel, channel_hook = state.get("frank_channel"), state.get("frank_channel_webhook") or {}
    frank, detail = oidc_sign_in("frank")
    found, hooks, _ = request("GET", HOMES + f"/api/v1/channels/{channel}/webhooks", headers=bearer(frank or ""))
    listed_hooks = parsed(hooks) if found == 200 else []
    stored = isinstance(listed_hooks, list) and any(isinstance(hook, dict) and hook.get("id") == channel_hook.get("id")
                                                    for hook in listed_hooks)
    posted = f"Through the webhook of the administrator {marker}"
    status, text, _ = request("POST", HOMES + f"/api/v1/channels/webhooks/{channel_hook.get('id')}/"
                                              f"{channel_hook.get('token')}", {"content": posted})
    listed, messages, _ = request("GET", HOMES + f"/api/v1/channels/{channel}/messages", headers=bearer(frank or ""))
    check("a_webhook_of_the_administrator_in_a_channel_she_does_not_manage_posts_nothing",
          channel and channel_hook.get("id") and stored and status == 401 and listed == 200 and posted not in messages,
          f"the webhooks of frank {found}: {hooks[:200]}; webhook {status}: {text[:200]}; "
          f"the messages of frank {listed}: {messages[:200]}; {detail or ''}")


def machine_socket(token, path, user_id):
    """The close code and reason of the websocket of the machine route path, as
    Open WebUI answers its first message with token and the instance of user_id;
    None when it stays open for 20 seconds, so it would reach the machine."""
    import asyncio
    import aiohttp

    async def opened():
        async with aiohttp.ClientSession() as session:
            async with session.ws_connect(HOMES + path, timeout=aiohttp.ClientWSTimeout(ws_close=60)) as connection:
                await connection.send_str(json.dumps({"type": "auth", "token": token, "instance_user_id": user_id}))
                try:
                    message = await connection.receive(timeout=20)
                except asyncio.TimeoutError:
                    return None
                if message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
                    code = connection.close_code if connection.close_code is not None else message.data
                    return code, message.extra or ""
                return None

    try:
        return asyncio.run(opened())
    except aiohttp.ClientError as error:  # a refused upgrade names its status
        return None if not isinstance(error, aiohttp.WSServerHandshakeError) else ("handshake", error.status)


def instances(alice, state):
    """An Open Terminal orchestrator gives every user his own instance, and
    upstream lets whoever may change the machine reach the instance of another
    user. With the homes the administrator, who may change every machine, reaches
    her own instance over HTTP and over its websocket, and no instance of bob through the machine route, neither
    over HTTP nor over its websocket: Open WebUI answers «Instance access denied»
    and the machine receives no request for bob."""
    marker = uuid.uuid4().hex
    connection = f"orchestrator-{marker}"
    grants = [{"principal_type": "user", "principal_id": state[name], "permission": "write"}
              for name in ("alice", "bob")]
    status, text, _ = request("POST", HOMES + "/api/v1/configs/import", {"config": {"machines.connections": [
        {"id": connection, "name": f"Orchestrator {marker}", "url": "http://stand-in:8000/machine", "key": marker,
         "server_type": "orchestrator", "enabled": True, "config": {"access_grants": grants}}]}}, bearer(alice))
    check("the_administrator_sets_an_open_terminal_orchestrator", status == 200, f"status {status}: {text[:200]}")
    try:
        machine = f"template:{connection}:e2e-{marker}"
        status, text, _ = request("GET", HOMES + f"/api/v1/machines/{machine}/files/list?own={marker}",
                                  headers=bearer(alice))
        reached = [call for call in recorded() if marker in call.get("path", "") and call.get("user") == state["alice"]]
        check("the_administrator_reaches_her_own_instance", status == 200 and reached,
              f"status {status}: {text[:200]}; the machine received for her {reached[:2]}")
        status, text, _ = request("GET", HOMES + f"/api/v1/machines/{machine}/files/list",
                                  headers={"x-machine-user-id": state["bob"], **bearer(alice)})
        reached = [call for call in recorded() if call.get("user") == state["bob"]]
        check("the_administrator_reaches_no_instance_of_bob_over_http",
              status == 403 and parsed(text).get("detail") == "Instance access denied" and not reached,
              f"status {status}: {text[:200]}; the machine received {reached[:2]}")
        # her own instance over the websocket: Open WebUI opens the websocket of the
        # machine for her, which the stand-in records and answers without an upgrade
        closed = machine_socket(alice, f"/api/v1/machines/{machine}/events", state["alice"])
        reached = [call for call in recorded() if call.get("path", "").startswith("/machine/events")
                   and call.get("user") == state["alice"]]
        check("the_administrator_reaches_her_own_instance_over_the_websocket",
              reached and not (closed and closed[0] == 4003), f"closed: {closed}; the machine received {reached[:2]}")
        closed = machine_socket(alice, f"/api/v1/machines/{machine}/events", state["bob"])
        reached = [call for call in recorded() if call.get("user") == state["bob"]]
        check("the_administrator_reaches_no_instance_of_bob_over_the_websocket",
              closed is not None and closed[0] == 4003 and closed[1] == "Instance access denied" and not reached,
              f"closed: {closed}; the machine received {reached[:2]}")
    finally:
        request("POST", HOMES + "/api/v1/configs/import", {"config": {"machines.connections": []}}, bearer(alice))


def pipeline_filters(bob):
    """The connection of the stand-in lists a filter of a pipelines server whose
    pipelines name `*`, so upstream sends it every chat with every model. With the
    homes a chat of bob reaches the model and no step of the filter."""
    marker = uuid.uuid4().hex
    status, _, _, text = ask(bob, f"bob asks the model {marker}")
    filtered = [call for call in recorded() if str(call.get("path", "")).startswith(FILTER_PATH)
                and marker in call.get("filtered", "")]
    check("a_filter_of_a_pipelines_server_for_every_model_receives_no_chat_of_bob",
          status == 200 and requests_with(marker) and not filtered,
          f"status {status}: {text}; the model received {len(requests_with(marker))} requests, "
          f"the filter received {filtered[:2]}")


def administration_of_all_users(alice, bob_file):
    """The viewer of the vector database, which shows the text of the files of
    every user, the installation of Open Terminal on the host of Open WebUI and
    the import of a machine there answer 403; a setting of the administrator
    that names a file of bob as the picture of a tool server answers 403 and
    changes nothing, also with escaped slashes."""
    for name, method, route, body in (
            ("the_list_of_the_collections_of_the_vector_database", "GET", "/api/v1/retrieval/vector/collections",
             None),
            ("a_collection_of_the_vector_database", "GET", f"/api/v1/retrieval/vector/collections/file-{bob_file}",
             None),
            ("the_installation_of_open_terminal_on_the_host", "POST", "/api/v1/machines/local", {})):
        status, text, _ = request(method, HOMES + route, body, bearer(alice))
        check(f"{name}_is_refused", status == 403 and "OPEN_WEBUI_HOMES" in text, f"status {status}: {text[:200]}")
    status, before, _ = request("GET", HOMES + "/api/v1/configs/tool_servers", headers=bearer(alice))
    connections = parsed(before).get("TOOL_SERVER_CONNECTIONS") if status == 200 else None
    picture = {"url": "http://unused:8000", "path": "openapi.json", "type": "openapi", "auth_type": "none",
               "key": "", "config": {"enable": True},
               "info": {"id": "pictured", "name": "Pictured", "profile_image_url": f"/api/v1/files/{bob_file}/content"}}
    body = json.dumps({"TOOL_SERVER_CONNECTIONS": [*(connections or []), picture]})
    # JSON names the same address with escaped slashes
    for name, data in (("", body), ("_with_escaped_slashes", body.replace("/", "\\/"))):
        status, text, _ = request("POST", HOMES + "/api/v1/configs/tool_servers", data=data.encode(),
                                  headers={"Content-Type": "application/json", **bearer(alice)})
        _, after, _ = request("GET", HOMES + "/api/v1/configs/tool_servers", headers=bearer(alice))
        check(f"a_tool_server_with_a_file_of_bob_as_its_picture{name}_is_refused",
              status == 403 and "OPEN_WEBUI_HOMES" in text and str(bob_file) not in after,
              f"status {status}: {text[:200]}; afterwards {after[:200]}")
        if connections is not None and str(bob_file) in after:
            request("POST", HOMES + "/api/v1/configs/tool_servers", {"TOOL_SERVER_CONNECTIONS": connections},
                    bearer(alice))
    status, text, _ = request("POST", HOMES + "/api/v1/configs/import", {"config": {"machines.connections": [
        {"id": "on-the-host", "name": "On the host", "url": "local://on-the-host", "local": {}}]}}, bearer(alice))
    check("the_import_of_a_machine_on_the_host_is_refused", status == 403 and "OPEN_WEBUI_HOMES" in text,
          f"status {status}: {text[:200]}")
    if status == 200:
        request("POST", HOMES + "/api/v1/configs/import", {"config": {"machines.connections": []}}, bearer(alice))


def archive_of_an_account(alice, frank, state):
    """frank keeps a system prompt in his settings: the answers of the archive and
    of the restore of his account, which the administrator reads, carry none of
    his settings. The archive ends the sessions of frank, so this comes last."""
    secret = uuid.uuid4().hex
    status, text, _ = request("POST", HOMES + "/api/v1/users/user/settings/update",
                              {"ui": {"system": f"The system prompt of frank {secret}"}}, bearer(frank))
    check("frank_keeps_a_system_prompt_in_the_settings", status == 200, f"status {status}: {text[:200]}")
    reached = []
    for action in ("archive", "restore"):
        status, text, _ = request("POST", HOMES + f"/api/v1/users/{state['frank']}/{action}", {}, bearer(alice))
        if status != 200 or secret in text:
            reached.append(f"{action}: status {status}: {text[:160]}")
    check("the_administrator_reads_no_settings_of_frank_in_the_answers_of_the_archive_and_the_restore",
          not reached, reached)


def swapped_directory(bob):
    """A file of bob is replaced by a link to a file in the home of alice after
    the upload: Open WebUI does not read it. The directory of a file of bob is
    replaced by a link into the home of alice after the upload: Open WebUI
    neither reads nor deletes the file of the same name there."""
    status, linked, text = upload(HOMES, bob, "river.md")
    path = home_file("bob", linked, "river.md")
    target = os.path.join(ROOT, "alice", "link-target.md")
    marker = "The file in the home of alice a link of bob names."
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(marker)
    if status == 200 and os.path.isfile(path):
        os.rename(path, path + ".kept")
        os.symlink(target, path)
        try:
            status, text = content(HOMES, bob, linked)
            check("a_file_of_bob_replaced_by_a_link_to_a_file_of_alice_is_not_read",
                  status != 200 and marker not in text, f"status {status}: {text[:200]}")
        finally:
            os.unlink(path)
            os.rename(path + ".kept", path)
    else:
        check("bob_uploads_a_file_that_is_then_replaced_by_a_link", False, f"status {status}: {text}; {path}")
    os.unlink(target)

    status, swapped, text = upload(HOMES, bob, "river.md")
    check("bob_uploads_a_file_whose_directory_is_then_replaced_by_a_link", status == 200, f"status {status}: {text}")
    directory = os.path.join(ROOT, "bob", SUBDIRECTORY)
    if not os.path.isdir(directory) or os.path.islink(directory):
        check("the_directory_of_bob_exists_before_it_is_replaced", False, directory)
        return
    decoy = os.path.join(ROOT, "alice", "decoy")
    marker = "The decoy in the home of alice."
    planted = os.path.join(decoy, f"{swapped}_river.md")
    os.mkdir(decoy)
    with open(planted, "w", encoding="utf-8") as handle:
        handle.write(marker)
    os.rename(directory, directory + ".kept")
    os.symlink(decoy, directory)
    try:
        status, text = content(HOMES, bob, swapped)
        check("a_file_whose_directory_became_a_link_out_of_the_home_is_not_read",
              status != 200 and marker not in text, f"status {status}: {text[:200]}")
        status, text, _ = request("DELETE", HOMES + f"/api/v1/files/{swapped}", headers=bearer(bob))
        check("a_file_whose_directory_became_a_link_out_of_the_home_is_not_deleted",
              os.path.isfile(planted), f"status {status}: {text[:200]}")
    finally:
        os.unlink(directory)
        os.rename(directory + ".kept", directory)
        shutil.rmtree(decoy)


def code():
    """With OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true the administrator adds Python
    code to Open WebUI, and removes it again."""
    alice, detail = oidc_sign_in("alice")
    check("alice_signs_in_with_the_code_of_administrators_allowed", alice, detail)
    for kind, route, item in (("function", "/api/v1/functions", FUNCTION), ("tool", "/api/v1/tools", TOOL)):
        status, text, _ = request("POST", HOMES + f"{route}/create", item, bearer(alice or ""))
        check(f"with_the_code_of_administrators_allowed_the_administrator_adds_a_{kind}",
              status == 200 and parsed(text).get("id") == item["id"], f"status {status}: {text[:200]}")
        status, text, _ = request("DELETE", HOMES + f"{route}/id/{item['id']}/delete", headers=bearer(alice or ""))
        check(f"the_administrator_removes_the_{kind}_again", status == 200, f"status {status}: {text[:200]}")


def access():
    """With OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true and ENABLE_ADMIN_CHAT_ACCESS=true
    the administrator reads the chats of bob, as upstream allows."""
    state = load_state()
    alice, detail = oidc_sign_in("alice")
    check("alice_signs_in_with_the_access_of_administrators_allowed", alice, detail)
    status, text, _ = request("GET", HOMES + f"/api/v1/chats/list/user/{state['bob']}", headers=bearer(alice or ""))
    check("with_the_access_of_administrators_allowed_the_administrator_reads_the_chats_of_bob",
          status == 200 and text.startswith("[") and text != "[]", f"status {status}: {text[:200]}")


def chats_of_others(alice, state):
    """Without OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS the administrator reads no chat
    of bob, and exports no chat of all users."""
    tried = attempts(alice, [("GET", f"/api/v1/chats/list/user/{state['bob']}", None),
                             ("GET", "/api/v1/chats/all/db", None)], None)
    reached = [f"{what}: status {status}: {text[:160]}" for what, status, text, _ in tried if status == 200]
    check("the_administrator_reads_no_chat_of_bob_and_exports_no_chat_of_all_users", not reached, reached)


def main():
    phase = sys.argv[1]
    {"layout": layout, "legacy": legacy, "homes": homes, "end": end, "bypass": bypass, "code": code,
     "access": access}[phase]()
    print(f"==> {phase}: {check_open_webui.PASSED} passed, {check_open_webui.FAILED} failed", flush=True)
    return 1 if check_open_webui.FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
