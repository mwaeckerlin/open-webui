#!/usr/bin/env python3
"""Start Open WebUI with its secrets read from files.

For every variable NAME_FILE that is set, where NAME is a variable Open WebUI
itself reads, the content of that file becomes NAME and NAME_FILE is removed,
so a key reaches the container as a Docker secret and never stands in the
container configuration:

    OPENAI_API_KEY_FILE=/run/secrets/open_webui_litellm_key

The variables Open WebUI reads are listed at build time from its source into
VARIABLES. A NAME_FILE whose NAME is not in that list stays as it is, such as
LDAP_CA_CERT_FILE, which Open WebUI reads as a path, or
AWS_SHARED_CREDENTIALS_FILE, which a library reads. A NAME that is set as well
as NAME_FILE stops the start: two sources for one key leave it open which one
is in use.

Open WebUI reads the address and the key of the embeddings and of the speech
input apart from those of the chat, and its defaults for them point to
api.openai.com unless the chat does too. The start gives every one of them
that is not set the address in OPENAI_API_BASE_URL and the key in
OPENAI_API_KEY, so LiteLLM answers all three with one secret.

A setting that cannot work in this image stops the start with the variable,
its value and what to set instead: a local embedding or speech engine, a
local embedding model, the text in the images of PDF documents without Tika,
a setting of the local models of version 1.0.0, or a thread stack that
Python refuses.

Without WEBUI_SECRET_KEY, the start generates one into
$DATA_DIR/.webui_secret_key once and reuses it at every later start, so a new
container keeps every session valid. Then the process becomes uvicorn, with
no shell in between.

With OPEN_WEBUI_HOMES, the files of every user go to his home
(open_webui_homes): the start checks those settings, switches off the
access of administrators to the content of other users unless the operator
sets it, sets the umask of OPEN_WEBUI_UMASK, 0007 by default, raises the soft
limit of open files to the hard limit, removes the private folders an earlier
server left in the temporary folder, and uvicorn serves open_webui_homes_app. OPEN_WEBUI_UMASK applies without the homes too.

    start.py                             start Open WebUI
    start.py --health                    exit 0 when Open WebUI answers /health
    start.py --list-variables SRC OUT    write the variables the Python source
                                         below SRC reads into OUT, for the build
    start.py --reindex                   in the running container: embed every
                                         knowledge base, memory and file again,
                                         as the oldest active administrator,
                                         with every sign-in mode of Open WebUI
"""
import collections
import datetime
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request

BIN_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
if BIN_DIRECTORY not in sys.path:
    sys.path.insert(0, BIN_DIRECTORY)
import open_webui_homes  # noqa: E402

SUFFIX = "_FILE"
PORT = "8080"
BACKEND_DIRECTORY = "/app/backend"
VARIABLES = "/opt/open-webui/variables.txt"
KEY_FILE_NAME = ".webui_secret_key"
# variables the image depends on; a list without them was not read from the source
REQUIRED_VARIABLES = ("OPENAI_API_BASE_URL", "OPENAI_API_KEY", "WEBUI_SECRET_KEY")
SOURCE_VARIABLE = re.compile(r"""(?:getenv|environ\.get|environ\[)\(?\s*['"]([A-Z][A-Z0-9_]*)['"]""")
# the settings of the embeddings and of the speech input, and the setting of
# the chat each one takes when it is not set
LITELLM_SETTINGS = {
    "RAG_OPENAI_API_BASE_URL": "OPENAI_API_BASE_URL",
    "RAG_OPENAI_API_KEY": "OPENAI_API_KEY",
    "AUDIO_STT_OPENAI_API_BASE_URL": "OPENAI_API_BASE_URL",
    "AUDIO_STT_OPENAI_API_KEY": "OPENAI_API_KEY",
}
# a stored key that another start is writing at the same moment
KEY_READ_ATTEMPTS = 10
KEY_READ_PAUSE = 0.2
# the smallest stack Python accepts for a thread (threading.stack_size)
MINIMUM_THREAD_STACK = 32768
DEFAULT_THREAD_STACK = 8388608
# settings of version 1.0.0 that served its local models, which this image no
# longer carries, and what takes their place; they have no effect any more
WITHOUT_EFFECT = {
    "AUXILIARY_EMBEDDING_MODEL": "the leaderboard ranks without a model of its own; remove it",
    "WHISPER_MODEL": "set AUDIO_STT_MODEL to a speech model LiteLLM offers, whisper-1 by default, and remove it",
    "WHISPER_MODEL_DIR": "the image holds no speech model; remove it",
}
# the three calls of «Reindex» in Admin Panel, Settings, Documents
# validity of the token of the reindex, which stays in this process
TOKEN_VALIDITY = datetime.timedelta(hours=6)
REINDEX_CALLS = ("/api/v1/knowledge/reindex", "/api/v1/knowledge/metadata/reindex", "/api/v1/memories/reindex")
# the check of the vectors of a knowledge base: a search of its collection that
# returns up to that many chunks; a collection with more is checked for vectors alone
VERIFY_QUERY = "reindex"
VERIFY_RESULTS = 100000


def read_text(path, what):
    """The stripped content of a file, or a stop that names the file."""
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError as error:
        raise SystemExit(f"start: {what} {path} cannot be read: {error.strerror}")
    except UnicodeDecodeError:
        raise SystemExit(f"start: {what} {path} is no UTF-8 text")


def source_variables(directory):
    """Every environment variable the Python source below directory reads."""
    found = set()
    for top, _, files in os.walk(directory):
        for name in files:
            if name.endswith(".py"):
                with open(os.path.join(top, name), encoding="utf-8") as handle:
                    found.update(SOURCE_VARIABLE.findall(handle.read()))
    missing = [name for name in REQUIRED_VARIABLES if name not in found]
    if missing:
        raise SystemExit(f"start: the source below {directory} reads no {', '.join(missing)}; "
                         "the list of the variables of Open WebUI cannot be generated")
    return found


def list_variables(directory, output):
    variables = sorted(source_variables(directory))
    with open(output, "w", encoding="utf-8") as handle:
        handle.write("\n".join(variables) + "\n")
    print(f"start: {len(variables)} variables of Open WebUI listed in {output}", flush=True)
    return 0


def known_variables(path=VARIABLES):
    return set(read_text(path, "the list of variables").split())


def secrets_from_files(environment, variables):
    """Replace every NAME_FILE whose NAME Open WebUI reads by the content of its file."""
    names = sorted(key for key in environment if key.endswith(SUFFIX) and key[: -len(SUFFIX)] in variables)
    for name in names:
        if name in variables:
            continue
        target = name[: -len(SUFFIX)]
        path = environment.pop(name)
        if not path:
            continue
        if environment.get(target):
            raise SystemExit(f"start: {target} and {name} are both set; set one of them")
        value = read_text(path, f"{name} names")
        if not value:
            raise SystemExit(f"start: {name} names {path}, which is empty")
        environment[target] = value
    return environment


def litellm_for_documents_and_speech(environment):
    """The address and the key of the chat for the embeddings and the speech input that have none."""
    for name, source in LITELLM_SETTINGS.items():
        if not environment.get(name) and environment.get(source):
            environment[name] = environment[source]
    return environment


def unusable_settings(environment):
    """Every setting whose value cannot work in this image, each with the
    variable, its value and what to set instead."""
    problems = []
    stack = environment.get("PYTHON_THREAD_STACK_SIZE", "")
    if stack and not (stack.isdigit() and int(stack) >= MINIMUM_THREAD_STACK):
        problems.append(f"PYTHON_THREAD_STACK_SIZE={stack} is no number of bytes of at least {MINIMUM_THREAD_STACK}; "
                        f"set such a number, {DEFAULT_THREAD_STACK} by default, or remove it")
    if environment.get("RAG_EMBEDDING_ENGINE") == "":
        problems.append("RAG_EMBEDDING_ENGINE is empty, the local embedding engine, which this image does not carry; "
                        "set RAG_EMBEDDING_ENGINE=openai for LiteLLM")
    if environment.get("AUDIO_STT_ENGINE") == "":
        problems.append("AUDIO_STT_ENGINE is empty, the local Whisper, which this image does not carry; "
                        "set AUDIO_STT_ENGINE=openai for LiteLLM")
    if environment.get("PDF_EXTRACT_IMAGES", "").lower() == "true" and not environment.get("CONTENT_EXTRACTION_ENGINE"):
        problems.append("PDF_EXTRACT_IMAGES=true reads the text in the images of PDF documents with a local model, "
                        "which this image does not carry; set CONTENT_EXTRACTION_ENGINE=tika with TIKA_SERVER_URL, "
                        "or PDF_EXTRACT_IMAGES=false")
    problems.extend(open_webui_homes.problems(environment))
    return problems


def settings_without_effect(environment):
    """Every setting of the local models of version 1.0.0 that is still set."""
    return [f"{name}={environment[name]} has no effect in this image: {instead}"
            for name, instead in WITHOUT_EFFECT.items() if environment.get(name)]


def check_settings(environment):
    """Stop for a setting that cannot work, warn for one without effect."""
    for warning in settings_without_effect(environment):
        print(f"start: warning: {warning}", file=sys.stderr, flush=True)
    problems = unusable_settings(environment)
    if problems:
        raise SystemExit("start: " + "\nstart: ".join(problems))
    return environment


def stored_key(path):
    """The key in path, waiting while another start is still writing it."""
    for attempt in range(KEY_READ_ATTEMPTS):
        key = read_text(path, "the secret key")
        if key:
            return key
        if attempt + 1 < KEY_READ_ATTEMPTS:
            time.sleep(KEY_READ_PAUSE)
    raise SystemExit(f"start: the secret key {path} is empty; remove it to generate a new one, "
                     "which signs every user out")


def secret_key(environment):
    """Generate WEBUI_SECRET_KEY into the data directory once, and reuse it.

    The key is written to a temporary file and linked to its name, so a
    concurrent start reads either nothing or the whole key.
    """
    if environment.get("WEBUI_SECRET_KEY") or environment.get("WEBUI_JWT_SECRET_KEY"):
        return environment
    directory = environment.get("DATA_DIR") or "/data"
    path = os.path.join(directory, KEY_FILE_NAME)
    if os.path.exists(path):
        key = stored_key(path)
    else:
        key = secrets.token_urlsafe(32)
        try:
            descriptor, temporary = tempfile.mkstemp(prefix=KEY_FILE_NAME + ".", dir=directory)
        except OSError as error:
            raise SystemExit(f"start: the secret key {path} cannot be created as uid {os.getuid()}: {error.strerror}")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(key + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(temporary, path)
            except FileExistsError:
                key = stored_key(path)
            except OSError as error:
                raise SystemExit(f"start: the secret key {path} cannot be created: {error.strerror}")
        finally:
            os.unlink(temporary)
    try:
        if stat.S_IMODE(os.stat(path).st_mode) & 0o077:
            os.chmod(path, 0o600)
    except OSError as error:
        raise SystemExit(f"start: the secret key {path} cannot be limited to its owner: {error.strerror}")
    environment["WEBUI_SECRET_KEY"] = key
    return environment


def command(environment, arguments=()):
    """The uvicorn command line of upstream's start.sh, on the fixed port; with
    the homes it serves the application of open_webui_homes_app."""
    application = ["open_webui.main:app"]
    if environment.get(open_webui_homes.HOMES):
        application = ["open_webui_homes_app:app", "--app-dir", BIN_DIRECTORY]
    return [
        sys.executable, "-m", "uvicorn", *application,
        "--host", "0.0.0.0",
        "--port", PORT,
        "--forwarded-allow-ips", environment.get("FORWARDED_ALLOW_IPS") or "*",
        "--workers", environment.get("UVICORN_WORKERS") or "1",
        "--ws-per-message-deflate", environment.get("UVICORN_WS_PER_MESSAGE_DEFLATE") or "true",
        *arguments,
    ]


class Refused(Exception):
    """An answer of Open WebUI with an error status."""


def call(base, method, path, headers, body=None, timeout=3600):
    """The JSON answer of Open WebUI at base, without a proxy."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(base + path, data=data, method=method,
                                     headers={**headers, **({"Content-Type": "application/json"} if data else {})})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read().decode(errors="replace")[:300]
        error.close()
        raise Refused(f"{method} {path} answered {error.code}: {detail}")


Records = collections.namedtuple("Records", "administrator accounts administrators files memories token knowledge")


def stored_records(backend=BACKEND_DIRECTORY):
    """What the reindex reads through the models of Open WebUI from its
    database, whatever BYPASS_ADMIN_ACCESS_CONTROL says: the e-mail address of
    the oldest active administrator, None without one, the number of accounts
    and of administrators, the id of every stored file of every user, the
    number of memories of all users, the session token of that administrator,
    signed by the function Open WebUI issues its own tokens with, from the
    secret key of the server, and every knowledge base as (id, name, ids of its
    files), as «Reindex» of Open WebUI reads them. Every administrator may run
    «Reindex» and it covers every user, so the oldest one keeps the choice the
    same from one run to the next."""
    import asyncio
    if backend not in sys.path:
        sys.path.insert(0, backend)
    from open_webui.models.auths import Auths
    from open_webui.models.files import Files
    from open_webui.models.knowledge import Knowledges
    from open_webui.models.memories import Memories
    from open_webui.models.users import Users
    from open_webui.utils.auth import create_token

    async def read():
        accounts = (await Users.get_users())["users"]
        administrators = sorted((user for user in accounts if user.role == "admin"),
                                key=lambda user: (user.created_at, user.id))
        files = [file.id for file in await Files.get_files()]
        memories = len(await Memories.get_memories() or [])
        knowledge = [(base.id, base.name, [file.id for file in await Knowledges.get_files_by_id(base.id)])
                     for base in await Knowledges.get_knowledge_bases()]
        for user in administrators:
            auth = await Auths.get_auth_by_id(user.id)
            # Open WebUI 0.14.1 marks an account that may not sign in by archived_at
            if auth is not None and user.archived_at is None:
                claims = {"id": user.id, "typ": "automation", "session_stamp": auth.session_stamp}
                # with the homes, the guard passes this token to the files of every user
                if os.environ.get(open_webui_homes.HOMES):
                    claims[open_webui_homes.REINDEX_CLAIM] = True
                token = create_token(claims, expires_delta=TOKEN_VALIDITY)
                return Records(user.email, len(accounts), len(administrators), files, memories, token, knowledge)
        return Records(None, len(accounts), len(administrators), files, memories, None, knowledge)

    return asyncio.run(read())


def unfinished(path, answer):
    """What a call of «Reindex» answered that says it did not finish, or an empty text."""
    if path == REINDEX_CALLS[0] and answer is not True:
        return f"{path} answered {json.dumps(answer)} instead of true"
    if path == REINDEX_CALLS[1]:
        total, success = (answer.get("total"), answer.get("success")) if isinstance(answer, dict) else (None, None)
        if not isinstance(total, int) or not isinstance(success, int):
            return f"{path} answered {json.dumps(answer)} instead of the counts total and success"
        if success < total:
            return (f"the knowledge search holds {success} of {total} knowledge bases; "
                    "the log of Open WebUI names the others with «Failed to embed knowledge base»")
    return ""


def missing_vectors(base, headers, identifier, name, expected):
    """What the collection of a knowledge base lacks of the vectors of the
    files in it that have text, as texts; an empty list when it holds them."""
    label = f"knowledge base {name} ({identifier})"
    try:
        answer = call(base, "POST", "/api/v1/retrieval/query/doc", headers,
                      {"collection_name": identifier, "query": VERIFY_QUERY, "k": VERIFY_RESULTS, "hybrid": False})
    except (Refused, OSError, ValueError) as error:
        return [f"{label} cannot be checked: {error}"]
    chunks = ((answer or {}).get("metadatas") or [[]])[0] if isinstance(answer, dict) else []
    if not chunks:
        return [f"{label} holds no vectors; files with text in it: {len(expected)}"]
    if len(chunks) >= VERIFY_RESULTS:
        return []
    found = {chunk.get("file_id") for chunk in chunks if isinstance(chunk, dict)}
    absent = [file_id for file_id in expected if file_id not in found]
    return [f"{label} lacks the vectors of file {', file '.join(absent)}"] if absent else []


def without_administrator(records):
    """Why the reindex cannot run without an active administrator, and what the
    operator does about it; an empty text when there is nothing to embed."""
    if not records.accounts:
        if not (records.files or records.memories or records.knowledge):
            return ""
        return (f"start: Open WebUI holds {len(records.files)} files, {len(records.knowledge)} knowledge bases and "
                f"{records.memories} memories but no account, and the reindex needs an active administrator; "
                "sign in once, which makes the first account an administrator, and run --reindex again")
    if not records.administrators:
        return (f"start: none of the {records.accounts} accounts of Open WebUI is an administrator, and the reindex "
                "needs an active one; set the column role of one account in the table user of the database to admin "
                "and run --reindex again")
    return (f"start: none of the {records.administrators} administrators of Open WebUI is active, and the reindex "
            "needs an active one; set the column archived_at of one of them in the table user of the database to "
            "null and run --reindex again")


def reindex(base=f"http://127.0.0.1:{PORT}", records=stored_records):
    """Embed every stored document again with the embedding model of now.

    The token is that of the oldest active administrator in the database, so
    the reindex creates no account, and it needs no sign-in mode of Open
    WebUI: its token comes from the database and the secret key. Without any
    account, file, memory or knowledge base there is nothing to embed. The
    three calls of «Reindex» in Admin Panel, Settings, Documents rebuild the
    knowledge bases, their metadata and the memories; every file of every
    user, the files attached to chats among them, is then embedded again from
    its stored text, as «Save» of its indexed text in the page does. «Reindex»
    answers true whatever failed in it, so the counts of the knowledge search
    are read and the collection of every knowledge base is searched for the
    vectors of its files. A file that fails, a knowledge base that is not
    embedded or lacks vectors is named, the others go on, and the exit is 1; a
    second run embeds everything again."""
    stored = records()
    if stored.administrator is None:
        problem = without_administrator(stored)
        if problem:
            raise SystemExit(problem)
        print("start: Open WebUI holds no account, no file, no memory and no knowledge base; there is nothing to embed",
              flush=True)
        return 0
    print(f"start: the reindex runs as the administrator {stored.administrator}", flush=True)
    files, knowledge = stored.files, stored.knowledge
    headers = {"Authorization": f"Bearer {stored.token}"}
    problems = []
    try:
        for path in REINDEX_CALLS:
            problem = unfinished(path, call(base, "POST", path, headers))
            print(f"start: {path} {'incomplete' if problem else 'done'}", flush=True)
            if problem:
                problems.append(problem)
    except (Refused, OSError, ValueError) as error:
        raise SystemExit(f"start: the reindex at {base} stopped, run it again: {error}")
    embedded, empty, failed, with_vectors = 0, 0, [], set()
    for identifier in files:
        try:
            content = call(base, "GET", f"/api/v1/files/{identifier}/data/content", headers).get("content") or ""
            if not content.strip():
                empty += 1
                continue
            call(base, "POST", f"/api/v1/files/{identifier}/data/content/update", headers, {"content": content})
            embedded += 1
            with_vectors.add(identifier)
        except (Refused, OSError, ValueError, AttributeError) as error:
            failed.append(f"file {identifier}: {error}")
    print(f"start: {embedded} of {len(files)} files embedded again, {empty} without text, {len(failed)} failed",
          flush=True)
    for failure in failed:
        print(f"start: {failure}", flush=True)
    # «Reindex» answers true whatever failed in it, and the files above go into
    # their own collections, so the collection of every knowledge base is read back
    for identifier, name, members in knowledge:
        expected = [member for member in members if member in with_vectors]
        if expected:
            problems.extend(missing_vectors(base, headers, identifier, name, expected))
    for problem in problems:
        print(f"start: {problem}", flush=True)
    if failed or problems:
        print("start: run --reindex again; it embeds every file anew", flush=True)
    return 1 if failed or problems else 0


def health(url=f"http://127.0.0.1:{PORT}/health", timeout=5):
    """0 when Open WebUI answers its health endpoint with status true; no proxy."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as response:
            return 0 if response.status == 200 and json.load(response).get("status") is True else 1
    except urllib.error.HTTPError as error:
        error.close()
        return 1
    except (OSError, ValueError):
        return 1


def main():
    arguments = sys.argv[1:]
    if arguments == ["--health"]:
        return health()
    if arguments[:1] == ["--list-variables"] and len(arguments) == 3:
        return list_variables(arguments[1], arguments[2])
    if arguments[:1] == ["--reindex"]:
        if len(arguments) > 1:
            raise SystemExit(f"start: --reindex takes no argument any more, it runs as the oldest active "
                             f"administrator; remove {' '.join(arguments[1:])} from the command")
        # the settings of the server for the models of Open WebUI: its secrets,
        # a DATABASE_URL_FILE among them, and the session key it stored, which
        # Open WebUI requires at import
        os.environ.update(secret_key(secrets_from_files(dict(os.environ), known_variables())))
        return reindex()
    for warning in open_webui_homes.without_effect(os.environ):
        print(f"start: warning: {warning}", file=sys.stderr, flush=True)
    environment = check_settings(open_webui_homes.defaults(dict(os.environ)))
    environment = secret_key(litellm_for_documents_and_speech(secrets_from_files(environment, known_variables())))
    umask = environment.get(open_webui_homes.UMASK)
    if umask:
        os.umask(int(umask, 8))
    if environment.get(open_webui_homes.HOMES):
        open_webui_homes.raise_open_file_limit()
        removed = open_webui_homes.remove_leftovers()
        if removed:
            print(f"start: removed {len(removed)} private folders an earlier server left in the temporary folder: "
                  f"{', '.join(removed)}", flush=True)
    os.chdir(BACKEND_DIRECTORY)
    program = command(environment, arguments)
    os.execve(program[0], program, environment)


if __name__ == "__main__":
    sys.exit(main())
