"""End-to-end checks against the running open-webui image (tests/run-e2e.sh).

Runs in the test client container, which reaches open-webui and the stand-in
for LiteLLM over a network without internet access. The keys are test values
of the stack.

    check_open_webui.py first      page, health, sign-in with and without the
                                   trusted header, no model for a role user
                                   by default, no sign-up, chat with the key
                                   from the file secret; prints TOKEN <admin>
    check_open_webui.py database   no key in the data volume, the secret key
                                   stored there for the owner only
    check_open_webui.py restarted  after a restart with another key and URL
                                   and BYPASS_MODEL_ACCESS_CONTROL=true: the
                                   session of `first` is still valid, the role
                                   user sees the model, the sign-up stays
                                   closed, the header still creates users, the
                                   chat carries the new key to the new URL
"""
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ["OPEN_WEBUI_URL"].rstrip("/")
STAND_IN = os.environ["STAND_IN_URL"].rstrip("/")
KEY_A = os.environ["E2E_LITELLM_KEY_A"]
KEY_B = os.environ["E2E_LITELLM_KEY_B"]
EMAIL = "X-authentik-email"
NAME = "X-authentik-name"
ADMIN = "admin@e2e.test"
USER = "user@e2e.test"
NEWCOMER = "newcomer@e2e.test"
INTRUDER = "intruder@e2e.test"
MODEL = "stand-in-model"
ANSWER = "The stand-in model answers 4711."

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


def request(method, url, body=None, headers=None, timeout=120):
    """Status, body text and headers of one request; HTTP errors are answers."""
    data = json.dumps(body).encode() if body is not None else None
    call = urllib.request.Request(url, data=data, method=method,
                                  headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as response:
            return response.status, response.read().decode(), response.headers
    except urllib.error.HTTPError as error:
        text = error.read().decode()
        headers = error.headers
        error.close()
        return error.code, text, headers


def parsed(text):
    try:
        return json.loads(text)
    except ValueError:
        return {}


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

    calls = recorded()
    completions = [call for call in calls if call["path"].endswith("/chat/completions")]
    check("backend_receives_the_key_of_the_file_secret",
          completions and all(call["authorization"] == f"Bearer {KEY_A}" for call in calls)
          and all(call["host"] == "stand-in:8000" for call in calls),
          json.dumps(calls)[:500])
    print(f"TOKEN {token}", flush=True)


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

    calls = recorded()
    after = [call for call in calls if call["host"] == "stand-in-b:8000"]
    before = [call for call in calls if call["host"] == "stand-in:8000"]
    check("changed_key_and_url_take_effect_at_the_next_start",
          any(call["path"].endswith("/chat/completions") for call in after)
          and all(call["authorization"] == f"Bearer {KEY_B}" for call in after)
          and all(call["authorization"] == f"Bearer {KEY_A}" for call in before)
          and len(before) + len(after) == len(calls),
          json.dumps(calls)[:800])


def main():
    phase = sys.argv[1]
    {"first": first, "database": database, "restarted": restarted}[phase]()
    print(f"==> {phase}: {PASSED} passed, {FAILED} failed", flush=True)
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
