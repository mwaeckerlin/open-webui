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

Without WEBUI_SECRET_KEY, the start generates one into
$DATA_DIR/.webui_secret_key once and reuses it at every later start, so a new
container keeps every session valid. Then the process becomes uvicorn, with
no shell in between.

    start.py                             start Open WebUI
    start.py --health                    exit 0 when Open WebUI answers /health
    start.py --list-variables SRC OUT    write the variables the Python source
                                         below SRC reads into OUT, for the build
"""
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

SUFFIX = "_FILE"
PORT = "8080"
BACKEND_DIRECTORY = "/app/backend"
VARIABLES = "/opt/open-webui/variables.txt"
KEY_FILE_NAME = ".webui_secret_key"
# variables the image depends on; a list without them was not read from the source
REQUIRED_VARIABLES = ("OPENAI_API_BASE_URL", "OPENAI_API_KEY", "WEBUI_SECRET_KEY")
SOURCE_VARIABLE = re.compile(r"""(?:getenv|environ\.get|environ\[)\(?\s*['"]([A-Z][A-Z0-9_]*)['"]""")
# a stored key that another start is writing at the same moment
KEY_READ_ATTEMPTS = 10
KEY_READ_PAUSE = 0.2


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
    """The uvicorn command line of upstream's start.sh, on the fixed port."""
    return [
        sys.executable, "-m", "uvicorn", "open_webui.main:app",
        "--host", "0.0.0.0",
        "--port", PORT,
        "--forwarded-allow-ips", environment.get("FORWARDED_ALLOW_IPS") or "*",
        "--workers", environment.get("UVICORN_WORKERS") or "1",
        "--ws-per-message-deflate", environment.get("UVICORN_WS_PER_MESSAGE_DEFLATE") or "true",
        *arguments,
    ]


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
    environment = secret_key(secrets_from_files(dict(os.environ), known_variables()))
    os.chdir(BACKEND_DIRECTORY)
    program = command(environment, arguments)
    os.execve(program[0], program, environment)


if __name__ == "__main__":
    sys.exit(main())
