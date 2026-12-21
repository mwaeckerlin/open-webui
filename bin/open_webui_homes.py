"""Per-user homes for the uploads and generated files of Open WebUI.

With OPEN_WEBUI_HOMES set, every file a user uploads and every file Open WebUI
generates for him lands in OPEN_WEBUI_HOMES/<user>/OPEN_WEBUI_HOME_SUBDIR. The
user is the OpenID Connect claim that OAUTH_SUB_CLAIM names, which upstream
stores as the subject of the provider `oidc`; the user cannot change it, unlike
his name. Open WebUI creates the subdirectory, never the home itself, opens
every directory and file below the homes without following a symbolic link,
and hands upstream the file it opened, through `Opened`, for a read.

The files already in the data directory stay where they are and stay readable
for their owners; nothing here moves, copies, changes or deletes them. A file
of the data directory that is no longer there is looked up under its name in
the subdirectory of its owner's home.

A recording a user dictates is kept with its transcript in his home as well,
in audio/transcriptions below the subdirectory, and the speech generated for
him in audio/speech. Upstream writes them into a private `Staging` of the
request, and the guard copies them into the home at its end with
`Homes.store`, which replaces a link and never writes through it.

start.py checks the settings with `problems` and starts uvicorn with
open_webui_homes_app, which installs `storage_provider` in place of upstream's
storage, `Guard` in front of the routes of the files, knowledge bases, notes,
folders, channels, prompts, evaluations, calendars, chats and the identity of
the users, which also refuses upstream's routes that delete or hand out what
belongs to all users and the sign-in through LDAP, keeps the subject an
account signed in with and the claim `sub` of the identity provider beside it,
in a sign-in and in the token exchange, and the functions of upstream that let an administrator
reach the content of others, the automations and calendars among them,
wrapped so they treat him as a user of the role user. This module itself imports nothing of Open WebUI, so
start.py and the tests load it without the backend.
"""
import asyncio
import atexit
import collections
import contextvars
import copy
import errno
import functools
import inspect
import json
import logging
import os
import pathlib
import re
import shutil
import stat
import tempfile
import threading
import time
import urllib.parse
import uuid

HOMES = "OPEN_WEBUI_HOMES"
SUBDIRECTORY = "OPEN_WEBUI_HOME_SUBDIR"
DEFAULT_SUBDIRECTORY = "ai/open-webui"
UMASK = "OPEN_WEBUI_UMASK"
DEFAULT_UMASK = "0007"
# the name upstream registers OpenID Connect under, the key of user.oauth
PROVIDER = "oidc"
# a claim only `start.py --reindex` signs into its token, with the secret key of the server
REINDEX_CLAIM = "open_webui_homes_reindex"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@+-]*\Z")
# the settings of upstream that give an administrator the content of other
# users, with what each gives him
ADMINISTRATOR_DEFAULTS = {
    "ENABLE_ADMIN_CHAT_ACCESS": "false",
    "ENABLE_ADMIN_EXPORT": "false",
    "BYPASS_ADMIN_ACCESS_CONTROL": "false",
}
# the switch an operator sets to accept that one of ADMINISTRATOR_DEFAULTS is true
ALLOW_ADMIN_ACCESS = "OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS"
# Python code in Open WebUI runs in its process, which reaches every home
ALLOW_ADMIN_CODE = "OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE"
CODE_SETTINGS = {"ENABLE_FUNCTIONS": "runs Python code that administrators add to Open WebUI in its process",
                 "ENABLE_TOOLS": "runs Python code that administrators add to Open WebUI in its process",
                 "ENABLE_RUNTIMES": "installs and runs programs that administrators choose on the host of Open WebUI"}
# SCIM lets whoever holds SCIM_TOKEN create and change accounts with their e-mail
# addresses and subjects; upstream reads ENABLE_SCIM, and SCIM_ENABLED before it
ALLOW_SCIM = "OPEN_WEBUI_HOMES_ALLOW_SCIM"
SCIM_SETTINGS = ("ENABLE_SCIM", "SCIM_ENABLED")
# the folders of a process below the temporary folder, `open-webui-homes-<pid>-<start>-…`
# for `Opened` and `open-webui-homes-staging-<pid>-<start>-…` for `Staging`, where
# <start> is the start time of the process, field 22 of /proc/<pid>/stat
PRIVATE_PREFIX = "open-webui-homes-"
PRIVATE_NAME = re.compile(re.escape(PRIVATE_PREFIX) + r"(?:staging-)?(?P<pid>[0-9]+)-(?P<start>[0-9]+)-")
# the settings of upstream that let every user search the vectors of others
OPEN_COLLECTIONS = ("ENABLE_RETRIEVAL_UNSCOPED_COLLECTIONS", "BYPASS_RETRIEVAL_ACCESS_CONTROL")
# upstream's switch that skips every check of the models, so every user chats with
# the models of the workspace of other users, with their system prompts and knowledge
MODEL_BYPASS = "BYPASS_MODEL_ACCESS_CONTROL"
BODY_LIMIT = "OPEN_WEBUI_HOMES_BODY_LIMIT"
DEFAULT_BODY_LIMIT = "104857600"
# the bytes of an answer of upstream the middleware holds back at most: a
# recording, a speech and the stored settings
RESPONSE_LIMIT = "OPEN_WEBUI_HOMES_RESPONSE_LIMIT"
DEFAULT_RESPONSE_LIMIT = "104857600"
LIMITS = ((BODY_LIMIT, DEFAULT_BODY_LIMIT), (RESPONSE_LIMIT, DEFAULT_RESPONSE_LIMIT))
# the tags upstream hands its storage with every upload (routers/files.py)
USER_TAG = "OpenWebUI-User-Id"
# the names upstream gives a stored file: <id>_<name>, <id>.<extension> or <id>
FILE_ID = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[_.]|\Z)")
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
# O_NONBLOCK: a named pipe a user placed in his home does not stop the open
READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
# the seconds a file of a home stays open for upstream after the storage last handed it out
OPENED_LIFETIME = 300
# the most files of the homes that stay open beyond OPENED_MARGIN, of a soft limit of 1024 descriptors
OPENED_CAP = 128
# the seconds within which upstream opens a file it was handed; a file handed out more recently stays open
OPENED_MARGIN = 60
# the seconds between two log lines about the cap
OPENED_LOG_INTERVAL = 60
# what opening a directory without following a link answers for a link or a file
LINK_OR_FILE = {errno.ELOOP, errno.ENOTDIR}

log = logging.getLogger("open_webui_homes")


class Refused(OSError):
    """A file Open WebUI does not store or open below the homes. Upstream shows
    the text of an OSError of the storage on the page."""

    def __init__(self, code, text):
        super().__init__(code, text)


def valid_name(name):
    """A home name: a letter or digit, then letters, digits and . _ @ + -."""
    return isinstance(name, str) and NAME.match(name) is not None


def valid_subdirectory(subdirectory):
    """A relative path whose every part is a valid name."""
    return isinstance(subdirectory, str) and all(valid_name(part) for part in subdirectory.split("/"))


def problems(environment):
    """Every setting of the homes and of the umask that cannot work, each with what to set instead."""
    found = []
    umask = environment.get(UMASK, "")
    if umask and not re.fullmatch(r"0?[0-7]{1,3}", umask):
        found.append(f"{UMASK}={umask} is no octal mask of at most 0777; set such a mask, {DEFAULT_UMASK} by default")
    homes = environment.get(HOMES, "")
    if not homes:
        return found
    if not os.path.isabs(homes):
        found.append(f"{HOMES}={homes} is no absolute path; set the path the homes are mounted at, such as /home")
    elif not os.path.isdir(homes):
        found.append(f"{HOMES}={homes} is no directory in the container; mount the homes there")
    subdirectory = environment.get(SUBDIRECTORY, DEFAULT_SUBDIRECTORY)
    if not valid_subdirectory(subdirectory):
        found.append(f"{SUBDIRECTORY}={subdirectory} is no relative path of names of letters, digits and . _ @ + -; "
                     f"set such a path, {DEFAULT_SUBDIRECTORY} by default")
    storage = environment.get("STORAGE_PROVIDER") or "local"
    if storage != "local":
        found.append(f"STORAGE_PROVIDER={storage} keeps the files outside the homes; "
                     f"remove it or set STORAGE_PROVIDER=local together with {HOMES}")
    if not environment.get("OAUTH_SUB_CLAIM"):
        found.append(f"{HOMES} takes the name of a home from the OpenID Connect claim in OAUTH_SUB_CLAIM, "
                     "which is not set; set OAUTH_SUB_CLAIM=preferred_username")
    allow = environment.get(ALLOW_ADMIN_CODE, "")
    if allow.lower() not in ("", "true", "false"):
        found.append(f"{ALLOW_ADMIN_CODE}={allow} is neither true nor false; set false, the default, or true")
    elif allow.lower() != "true":
        found.extend(f"{name}={environment[name]} {effect}, which reaches every home; remove {name}, or set "
                     f"{ALLOW_ADMIN_CODE}=true to accept that"
                     for name, effect in CODE_SETTINGS.items() if environment.get(name, "").lower() == "true")
    if environment.get("SAML_IDP_METADATA_URL"):
        found.append(f"SAML_IDP_METADATA_URL={environment['SAML_IDP_METADATA_URL']} adds a sign-in through SAML, "
                     "which takes over an account by its e-mail address without the subject that names its home; "
                     f"remove SAML_IDP_METADATA_URL together with {HOMES}")
    access = environment.get(ALLOW_ADMIN_ACCESS, "")
    if access.lower() not in ("", "true", "false"):
        found.append(f"{ALLOW_ADMIN_ACCESS}={access} is neither true nor false; set false, the default, or true")
    elif access.lower() != "true":
        found.extend(f"{name}={environment[name]} gives administrators content of other users; remove {name}, "
                     f"or set {ALLOW_ADMIN_ACCESS}=true to accept that"
                     for name in ADMINISTRATOR_DEFAULTS if environment.get(name, "").lower() == "true")
        if environment.get(WEBHOOK_URL):
            found.append(f"{WEBHOOK_URL}={environment[WEBHOOK_URL]} sends every event of every user, the answers of "
                         "their chats and their memories among them, to that address; remove "
                         f"{WEBHOOK_URL}, or set {ALLOW_ADMIN_ACCESS}=true to accept that")
    scim =environment.get(ALLOW_SCIM, "")
    if scim.lower() not in ("", "true", "false"):
        found.append(f"{ALLOW_SCIM}={scim} is neither true nor false; set false, the default, or true")
    elif scim.lower() != "true":
        # upstream reads SCIM_ENABLED only when ENABLE_SCIM is not set
        name = next((name for name in SCIM_SETTINGS if name in environment), None)
        if name and environment[name].lower() == "true":
            found.append(f"{name}={environment[name]} lets whoever holds SCIM_TOKEN create and change accounts "
                         "with their e-mail addresses and subjects, and so reach the files of other users; remove "
                         f"{name}, or set {ALLOW_SCIM}=true when only Authentik holds the token")
    if environment.get("ENABLE_PASSWORD_AUTH", "true").lower() != "false" \
            and not environment.get("WEBUI_AUTH_TRUSTED_EMAIL_HEADER"):
        found.append(f"ENABLE_PASSWORD_AUTH={environment.get('ENABLE_PASSWORD_AUTH', 'true')} lets an administrator "
                     "sign in as another user with a password he sets for him; set ENABLE_PASSWORD_AUTH=false "
                     f"together with {HOMES}, or sign in through WEBUI_AUTH_TRUSTED_EMAIL_HEADER")
    found.extend(f"{name}={environment[name]} lets every user search the vectors of the files of other users; "
                 f"remove {name} or set it to false together with {HOMES}"
                 for name in OPEN_COLLECTIONS if environment.get(name, "").lower() == "true")
    for name, default in LIMITS:
        limit = environment.get(name, "")
        if limit and not (limit.isdigit() and int(limit) > 0):
            found.append(f"{name}={limit} is no number of bytes above 0; set such a number, {default} by default")
    return found


def defaults(environment):
    """The settings of the homes that the operator left out, and
    BYPASS_MODEL_ACCESS_CONTROL=false whatever the operator set: the homes open
    every model without a record to every user themselves."""
    if environment.get(HOMES):
        for name, value in ADMINISTRATOR_DEFAULTS.items():
            environment.setdefault(name, value)
        environment.setdefault(UMASK, DEFAULT_UMASK)
        if environment.get(ALLOW_ADMIN_CODE, "").lower() != "true":
            for name in CODE_SETTINGS:
                environment.setdefault(name, "false")
        environment[MODEL_BYPASS] = "false"
    return environment


def without_effect(environment):
    """Every setting the homes override, with what applies instead."""
    if environment.get(HOMES) and environment.get(MODEL_BYPASS, "").lower() == "true":
        return [f"{MODEL_BYPASS}={environment[MODEL_BYPASS]} has no effect with {HOMES}: every user chats with "
                "every model without a record, a model of a connection, and a model with a record, a model of "
                "the workspace among them, follows its owner and its access grants"]
    return []


def raise_open_file_limit():
    """The soft limit of open files raised to the hard limit, which the server
    inherits: `Opened` keeps files of the homes open, and a container on Docker
    starts with a soft limit of 1024. Returns the limit before and after."""
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and soft != resource.RLIM_INFINITY and soft < hard:
        resource.setrlimit(resource.RLIMIT_NOFILE, (hard, hard))
        return soft, hard
    return soft, soft


def started(pid, processes="/proc"):
    """The start time of the process with this id, in clock ticks after the
    boot, field 22 of /proc/<pid>/stat; None when no such process runs. The
    name of the program, field 2, may hold spaces and parentheses, so the
    fields count from its last closing parenthesis."""
    try:
        with open(os.path.join(processes, str(pid), "stat")) as stream:
            fields = stream.read().rpartition(")")[2].split()
    except OSError:
        return None
    # fields[0] is field 3
    return fields[19] if len(fields) > 19 and fields[19].isdigit() else None


def private_folder(kind=""):
    """A new private folder of this process below the temporary folder, whose
    name carries the process id and its start time."""
    process = os.getpid()
    return tempfile.mkdtemp(prefix=f"{PRIVATE_PREFIX}{kind}{process}-{started(process) or 0}-")


def alive(pid, start, processes="/proc"):
    """Whether the process that made a private folder still runs: a process
    with its id and its start time, other than this one. After a restart of the
    container the server gets the same low id again, so the id alone would
    count its own earlier folders as alive; and this process has made no
    folder yet when it removes the leftovers."""
    return int(pid) != os.getpid() and started(pid, processes) == start


def remove_leftovers(directory=None, processes="/proc"):
    """The names of the private folders of an earlier server below the
    temporary folder, removed before the server starts: the links of `Opened`
    and the stagings a stopped server left, also one with the id of this
    process from before a restart of the container. Only directories of this
    uid count, and a folder whose process still runs, a second start in the
    same container beside a running server, stays."""
    directory = directory or tempfile.gettempdir()
    removed = []
    for name in sorted(os.listdir(directory)):
        found = PRIVATE_NAME.match(name)
        if not found or alive(found.group("pid"), found.group("start"), processes):
            continue
        path = os.path.join(directory, name)
        status = os.lstat(path)
        if stat.S_ISDIR(status.st_mode) and status.st_uid == os.getuid():
            shutil.rmtree(path, ignore_errors=True)
            removed.append(name)
    return removed


def below(path, directory):
    """Whether the absolute path lies below the directory, compared without resolving links."""
    return os.path.normpath(path).startswith(directory.rstrip(os.sep) + os.sep)


def same(checked, path):
    """Refuses a path that names another object than the one opened and checked
    without following a link: a part of it was replaced meanwhile."""
    try:
        named = os.stat(path)
    except FileNotFoundError:
        named = None
    if named is None or (named.st_dev, named.st_ino) != (checked.st_dev, checked.st_ino):
        raise Refused(errno.ELOOP, f"{path} changed while Open WebUI checked it; Open WebUI follows no link out "
                                   "of a home")


class Opened:
    """The files of the homes that upstream reads by their path.

    Each file is opened in its directory without following a link, and upstream
    gets the path of a link in a private directory of this process, under the
    name of the file, to the opened file, /proc/<process>/fd/<descriptor>. So
    upstream opens exactly the file that was checked, even when a directory on
    its path is replaced by a link afterwards. A file a request of the guard
    received stays open until that request ended, however long it runs. Beyond
    that, a file stays open for `lifetime` seconds after it was last handed
    out, and at most `cap` files stay open: beyond it the file handed out
    longest ago that no request holds is closed, once `margin` seconds passed
    since its hand-out, so upstream opened it. What upstream writes beside a
    file of a home, the transcript, the conversion of an audio file and the
    output of a document reader, `store` copies into the folder of that file at
    the end of the request and before the file is closed; the private
    directory goes with the process."""

    class Entry:
        """One opened file with its siblings: the time of its last hand-out, its
        folder of links, the descriptors, the names of the links, the home and
        parts of its folder, the files of upstream already copied, and the
        number of running requests that hold it."""

        def __init__(self, handed, folder, descriptors, names, home):
            self.handed, self.folder, self.descriptors, self.names, self.home = \
                handed, folder, descriptors, names, home
            self.stored = {}
            self.held = 0

    def __init__(self, lifetime=OPENED_LIFETIME, cap=OPENED_CAP, margin=OPENED_MARGIN, clock=time.monotonic):
        self.lifetime, self.cap, self.margin, self.clock = lifetime, cap, margin, clock
        self.lock = threading.Lock()
        self.process = None
        self.directory = None
        self.entries = collections.OrderedDict()
        self.count = 0
        self.logged = None
        # copies an open file into a folder of a home: store((name, parts), filename, descriptor)
        self.store = None

    def private(self):
        """The private directory of this process; a forked process makes its own
        and leaves the links of its parent alone."""
        if self.process != os.getpid():
            self.process = os.getpid()
            self.directory = private_folder()
            self.entries = collections.OrderedDict()
            atexit.register(self.remove, self.process, self.directory)
        return self.directory

    @staticmethod
    def remove(process, directory):
        if os.getpid() == process:
            shutil.rmtree(directory, ignore_errors=True)

    def missing(self, filename):
        """A path at which upstream finds no file and nobody can place one."""
        with self.lock:
            return os.path.join(self.private(), "missing", filename)

    @staticmethod
    def open(descriptor, filename, path):
        """The descriptor of the regular file filename in the directory
        descriptor, opened without following a link; None when there is none."""
        try:
            opened = os.open(filename, READ_FLAGS, dir_fd=descriptor)
        except FileNotFoundError:
            return None
        except OSError as error:
            if error.errno != errno.ELOOP:
                raise
            raise Refused(errno.ELOOP, f"{path} is a symbolic link; Open WebUI follows no link out of a home") \
                from None
        if not stat.S_ISREG(os.fstat(opened).st_mode):
            os.close(opened)
            raise Refused(errno.EINVAL, f"{path} is no regular file; Open WebUI opens only files in a home")
        return opened

    def link(self, descriptor, filename, path, siblings=(), home=None):
        """The path upstream opens for filename in the directory descriptor, and
        beside it the siblings that exist; None when filename does not exist.
        With home, (name, parts) of the directory, what upstream writes beside
        the link is copied there."""
        opened = self.open(descriptor, filename, path)
        if opened is None:
            return None
        files = [(filename, opened)]
        try:
            for sibling in siblings:
                other = self.open(descriptor, sibling, os.path.join(os.path.dirname(path), sibling))
                if other is not None:
                    files.append((sibling, other))
        except BaseException:
            for _, other in files:
                os.close(other)
            raise
        key = tuple((name, os.fstat(other).st_dev, os.fstat(other).st_ino) for name, other in files)
        with self.lock:
            private = self.private()
            now = self.clock()
            self.retire(now)
            entry = self.entries.get(key)
            if entry is not None:
                for _, other in files:
                    os.close(other)
                entry.handed = now
                self.entries.move_to_end(key)
            else:
                self.count += 1
                folder = os.path.join(private, str(self.count))
                os.mkdir(folder, 0o700)
                for name, other in files:
                    os.symlink(f"/proc/{self.process}/fd/{other}", os.path.join(folder, name))
                entry = self.Entry(now, folder, [other for _, other in files], {name for name, _ in files}, home)
                self.entries[key] = entry
            handed = HANDED.get()
            if handed is not None and home is not None:
                handed.hold(self, entry)
            self.limit(now)
        return os.path.join(entry.folder, filename)

    def limit(self, now):
        """Close the files handed out longest ago while more than `cap` are
        open, each only once no request holds it and `margin` seconds passed
        since its last hand-out."""
        while len(self.entries) > self.cap:
            key = next((key for key, entry in self.entries.items()
                        if not entry.held and now - entry.handed >= self.margin), None)
            if self.logged is None or now - self.logged >= OPENED_LOG_INTERVAL:
                self.logged = now
                log.warning("%d files of the homes are open, the cap is %d; %s", len(self.entries), self.cap,
                            f"each is held by a running request or was handed out less than {self.margin} seconds "
                            "ago and stays open" if key is None
                            else "the file handed out longest ago that no request holds is closed")
            if key is None:
                return
            self.close(key)

    def retire(self, now):
        """Close the files no request holds that were handed out last more than `lifetime` seconds ago."""
        for key, entry in list(self.entries.items()):
            if not entry.held and now - entry.handed > self.lifetime:
                self.close(key)

    def close(self, key):
        """Copy what upstream wrote beside the file into its home, then remove
        its links and close its descriptors."""
        entry = self.entries.pop(key)
        self.harvest(entry)
        shutil.rmtree(entry.folder, ignore_errors=True)
        for descriptor in entry.descriptors:
            os.close(descriptor)

    def release(self, entry):
        """A request that held the entry ended; its lifetime counts from now."""
        with self.lock:
            entry.held -= 1
            entry.handed = max(entry.handed, self.clock())

    def collect(self, entry):
        """Copy what upstream wrote beside a file handed out in a request into its home, at the end of the request."""
        with self.lock:
            if any(kept is entry for kept in self.entries.values()):
                self.harvest(entry)

    def folder_of(self, path):
        """The folder of links of the entry whose file of a home path names, or None."""
        folder = os.path.dirname(os.fspath(path))
        with self.lock:
            return next((entry.folder for entry in self.entries.values()
                         if entry.folder == folder and entry.home is not None), None)

    def harvest(self, entry):
        """Copy every regular file upstream wrote or changed in the folder of
        the entry, beside its links or in a folder it made there, into the same
        place in the folder of the home it came from."""
        if entry.home is None or self.store is None:
            return
        name, parts = entry.home
        for top, directories, files in os.walk(entry.folder):
            directories.sort()
            below = os.path.relpath(top, entry.folder)
            below = [] if below == os.curdir else below.split(os.sep)
            for filename in sorted(files):
                if not below and filename in entry.names:
                    continue
                path = os.path.join(top, filename)
                kept = os.path.join(*below, filename)
                try:
                    found = os.lstat(path)
                    if not stat.S_ISREG(found.st_mode) or entry.stored.get(kept) == (found.st_mtime_ns, found.st_size):
                        continue
                    descriptor = os.open(path, READ_FLAGS)
                    try:
                        self.store((name, list(parts) + below), filename, descriptor)
                    finally:
                        os.close(descriptor)
                    entry.stored[kept] = (found.st_mtime_ns, found.st_size)
                except OSError as error:
                    log.warning("Open WebUI could not keep %s, which it wrote beside a file of the home %s: %s",
                                kept, name, error)


class Homes:
    """The files of the users in their homes, and the files of the data directory.

    `names` turns the id of an account into the name of its home, `owners` the
    id of a stored file into the name of its owner's home; both refuse an
    account without an OpenID Connect name."""

    def __init__(self, root, subdirectory, legacy, names, owners):
        self.root = os.path.realpath(root)
        self.parts = subdirectory.split("/")
        self.legacy = os.path.realpath(legacy)
        self.names = names
        self.owners = owners
        self.opened = Opened()
        self.opened.store = lambda home, filename, source: self.store(*home, filename, source)

    def home(self, name):
        if not valid_name(name):
            raise Refused(errno.EINVAL, f"the user name {name!r} is no valid name of a home, which is a letter or a "
                                        "digit followed by letters, digits and . _ @ + -; ask the administrator of "
                                        "the identity provider to correct it")
        return os.path.join(self.root, name)

    def directory(self, name, create, parts=None):
        """A descriptor of the subdirectory of the home of name, or of the
        directory of parts below the home, opened part by part without
        following a symbolic link; with create its missing parts are made, the
        home itself never."""
        home = self.home(name)
        parts = self.parts if parts is None else parts
        root = os.open(self.root, DIRECTORY_FLAGS)
        try:
            descriptor = os.open(name, DIRECTORY_FLAGS, dir_fd=root)
        except FileNotFoundError:
            raise Refused(errno.ENOENT, f"the home {home} of {name} does not exist; Open WebUI creates no home, "
                                        "ask the administrator of the homes to create it") from None
        except OSError as error:
            if error.errno not in LINK_OR_FILE:
                raise
            raise Refused(errno.ELOOP, f"the home {home} of {name} is a symbolic link or no directory; "
                                       "Open WebUI follows no link out of a home") from None
        finally:
            os.close(root)
        path = home
        try:
            for part in parts:
                path = os.path.join(path, part)
                if create:
                    try:
                        os.mkdir(part, 0o777, dir_fd=descriptor)
                    except FileExistsError:
                        pass
                try:
                    opened = os.open(part, DIRECTORY_FLAGS, dir_fd=descriptor)
                except FileNotFoundError:
                    raise Refused(errno.ENOENT, f"{path} does not exist") from None
                except OSError as error:
                    if error.errno not in LINK_OR_FILE:
                        raise
                    raise Refused(errno.ELOOP, f"{path} is a symbolic link or no directory; "
                                               f"Open WebUI follows no link out of the home {home}") from None
                os.close(descriptor)
                descriptor = opened
        except BaseException:
            os.close(descriptor)
            raise
        return descriptor

    def write(self, user_id, filename, contents):
        """The path of contents written as filename into the home of the account."""
        if not filename or filename in (".", "..") or "/" in filename or "\0" in filename:
            raise Refused(errno.EINVAL, f"{filename!r} is no file name")
        name = self.names(user_id)
        descriptor = self.directory(name, create=True)
        try:
            handle = os.open(filename, FILE_FLAGS, 0o666, dir_fd=descriptor)
            try:
                with os.fdopen(handle, "wb") as stored:
                    stored.write(contents)
            except BaseException:
                os.unlink(filename, dir_fd=descriptor)
                raise
        finally:
            os.close(descriptor)
        return os.path.join(self.root, name, *self.parts, filename)

    def store(self, name, parts, filename, source):
        """The path of a copy of the open file source in the directory of parts
        below the home of name, under filename. The directories are opened or
        made without following a link, the copy is written under a new name of
        its own with O_CREAT | O_EXCL | O_NOFOLLOW and then renamed to filename
        in the same directory, which replaces a link of that name without
        following it."""
        if not filename or filename in (".", "..") or "/" in filename or "\0" in filename:
            raise Refused(errno.EINVAL, f"{filename!r} is no file name")
        descriptor = self.directory(name, create=True, parts=list(parts))
        temporary = f".open-webui-{uuid.uuid4().hex}.part"
        try:
            handle = os.open(temporary, FILE_FLAGS, 0o666, dir_fd=descriptor)
            try:
                with os.fdopen(handle, "wb") as target:
                    offset = 0
                    while True:
                        chunk = os.pread(source, 1048576, offset)
                        if not chunk:
                            break
                        target.write(chunk)
                        offset += len(chunk)
                os.rename(temporary, filename, src_dir_fd=descriptor, dst_dir_fd=descriptor)
            except BaseException:
                try:
                    os.unlink(temporary, dir_fd=descriptor)
                except FileNotFoundError:
                    pass
                raise
        finally:
            os.close(descriptor)
        return os.path.join(self.root, name, *parts, filename)

    def below_subdirectory(self, user_id, parts):
        """The path of the subdirectory of the home of the account, once the
        directories of parts below it exist; each is opened or made without
        following a link."""
        name = self.names(user_id)
        descriptor = self.directory(name, create=True, parts=self.parts + list(parts))
        path = os.path.join(self.root, name, *self.parts)
        try:
            same(os.fstat(descriptor), os.path.join(path, *parts))
        finally:
            os.close(descriptor)
        return path

    def inside(self, path):
        """The path upstream opens for a file below the homes: the directories
        from the home to the file are opened one by one without following a
        link, the file itself as well, and upstream gets the link of `Opened` to
        that file. A missing file gives a path at which upstream finds none."""
        relative = os.path.relpath(os.path.normpath(path), self.root).split(os.sep)
        if len(relative) < 2:
            raise Refused(errno.EISDIR, f"{path} is a home and no file in it")
        name, *parts, filename = relative
        try:
            descriptor = self.directory(name, create=False, parts=parts)
        except Refused as refused:
            if refused.errno == errno.ENOENT:
                return self.opened.missing(filename)
            raise
        try:
            linked = self.opened.link(descriptor, filename, path, home=(name, parts))
        finally:
            os.close(descriptor)
        return self.opened.missing(filename) if linked is None else linked

    def moved(self, path):
        """A file of the data directory that is no longer there, under its name in
        its owner's home; the path itself when it is not found there."""
        filename = os.path.basename(path)
        found = FILE_ID.match(filename)
        if not found:
            return path
        try:
            name = self.owners(found.group(1))
            candidate = os.path.join(self.home(name), *self.parts, filename)
            if os.path.lexists(candidate):
                return self.inside(candidate)
            log.warning("the file %s is missing and not found in its owner's home as %s", path, candidate)
        except Refused as refused:
            log.warning("the file %s is missing and not found in its owner's home: %s", path, refused.strerror)
        return path

    def resolve(self, path):
        """The path Open WebUI opens for a stored file."""
        if below(path, self.root):
            return self.inside(path)
        if below(path, self.legacy) and not os.path.lexists(path):
            return self.moved(path)
        return path

    def remove(self, path):
        """Delete a file in a home; a file elsewhere stays, only its database record goes.

        The directories from the home to the file are opened one by one without
        following a link, and the file is deleted in the last of them, so a
        directory replaced by a link meanwhile leads to no file out of the home."""
        if not below(path, self.root):
            log.info("the file %s lies outside the homes and stays; only its record is deleted", path)
            return
        relative = os.path.relpath(os.path.normpath(path), self.root).split(os.sep)
        if len(relative) < 2:
            raise Refused(errno.EISDIR, f"{path} is a home and no file in it; Open WebUI deletes no home")
        name, *parts, filename = relative
        try:
            descriptor = self.directory(name, create=False, parts=parts)
        except Refused as refused:
            if refused.errno != errno.ENOENT:
                raise
            log.warning("the file %s was already gone: %s", path, refused.strerror)
            return
        try:
            try:
                info = os.stat(filename, dir_fd=descriptor, follow_symlinks=False)
            except FileNotFoundError:
                log.warning("the file %s was already gone", path)
                return
            if stat.S_ISLNK(info.st_mode):
                raise Refused(errno.ELOOP, f"{path} is a symbolic link; Open WebUI follows no link out of the home "
                                           f"{self.home(name)} and deletes none")
            try:
                os.unlink(filename, dir_fd=descriptor)
            except FileNotFoundError:
                log.warning("the file %s was already gone", path)
        finally:
            os.close(descriptor)


def account_name(oauth):
    """The OpenID Connect name stored with an account, or None."""
    if isinstance(oauth, str):
        try:
            oauth = json.loads(oauth)
        except ValueError:
            return None
    provider = oauth.get(PROVIDER) if isinstance(oauth, dict) else None
    name = provider.get("sub") if isinstance(provider, dict) else None
    return name if isinstance(name, str) else None


def no_name(what):
    return Refused(errno.EACCES, f"{what} has no OpenID Connect sign-in, so it has no home; "
                                 "sign in through OpenID Connect and try again")


def names_from_database(user_id):
    """The name of the home of the account, read through the models of Open WebUI."""
    from open_webui.internal.db import get_db
    from open_webui.models.users import User
    with get_db() as db:
        oauth = db.query(User.oauth).filter(User.id == user_id).scalar()
    name = account_name(oauth)
    if name is None:
        raise no_name(f"the account {user_id}")
    return name


def owners_from_database(file_id):
    """The name of the home of the owner of a stored file."""
    from open_webui.internal.db import get_db
    from open_webui.models.files import File
    with get_db() as db:
        user_id = db.query(File.user_id).filter(File.id == file_id).scalar()
    if user_id is None:
        raise Refused(errno.ENOENT, f"no file {file_id} is stored")
    return names_from_database(user_id)


# the account whose home takes an upload that carries no tags: the owner of the
# artifact whose files or picture upstream stores
UPLOADER = contextvars.ContextVar("open_webui_homes_uploader", default=None)


def storage_provider(homes):
    """Upstream's storage, the local one, with every file of a user in his home.
    An upload names its account in the tags upstream gives it, or, for the
    files of an artifact, in UPLOADER."""
    from open_webui.constants import ERROR_MESSAGES
    from open_webui.storage.provider import StorageProvider

    class HomesStorageProvider(StorageProvider):
        def upload_file(self, file, filename, tags):
            contents = file.read()
            if not contents:
                raise ValueError(ERROR_MESSAGES.EMPTY_CONTENT)
            user_id = (tags or {}).get(USER_TAG) or UPLOADER.get()
            if not user_id:
                raise no_name("an upload without an account")
            # upstream stores the size of the file with its record
            return len(contents), homes.write(user_id, filename, contents)

        def get_file(self, file_path):
            return homes.resolve(file_path)

        def delete_file(self, file_path):
            homes.remove(file_path)

        def delete_all_files(self):
            log.info("deleting all files deletes their records; the files in the homes and in %s stay", homes.legacy)

    storage = HomesStorageProvider()
    storage.homes = homes
    return storage


# the account a request to TRANSCRIPTIONS or to one of SPEECH is made for, which the guard sets
SPEAKER = contextvars.ContextVar("open_webui_homes_speaker", default=None)
TRANSCRIPTIONS = "/api/v1/audio/transcriptions"
# the speech route of the audio router and the one of the OpenAI router
SPEECH = ("/api/v1/audio/speech", "/openai/audio/speech")
# the directories upstream's transcription route joins to its cache directory
RECORDINGS = ("audio", "transcriptions")
# the directories of the speech upstream's speech route keeps, below the subdirectory
SPEECHES = ("audio", "speech")


# the stagings of a request to TRANSCRIPTIONS or to one of SPEECH, which the guard keeps at its end
STAGED = contextvars.ContextVar("open_webui_homes_staged", default=None)
# the files of the homes handed out in a request, which it holds open and whose
# neighbours the guard keeps at its end: a `Handed`
HANDED = contextvars.ContextVar("open_webui_homes_handed", default=None)


class Handed:
    """The entries of `Opened` a request of the guard holds. `release` at the
    end of the request lets them go, also when the request failed, the client
    left or the task was cancelled; an entry handed out afterwards, in a task
    that outlives the request, is held by no request and closes by its lifetime."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entries = []
        self.released = False

    def hold(self, opened, entry):
        """Called by `Opened.link` under the lock of `opened`."""
        with self.lock:
            if not self.released:
                entry.held += 1
                self.entries.append((opened, entry))

    def release(self):
        """The entries the request held, each let go once."""
        with self.lock:
            self.released, entries, self.entries = True, self.entries, []
        for opened, entry in entries:
            opened.release(entry)
        return entries


class Staging:
    """The private folder upstream's transcription and speech routes write into
    in place of a home. Upstream writes there by path with `open`, `aiofiles`,
    `os.replace`, `soundfile` and `ffmpeg`, each of which follows a link, so no
    path of a home reaches such a writer. Before the answer reaches the client,
    `keep` copies every regular file upstream wrote below audio/transcriptions
    and audio/speech with `Homes.store` into the same folder below the
    subdirectory of the home of the account, and removes the private folder."""

    def __init__(self, homes, account):
        self.homes, self.account = homes, account
        self.root = private_folder("staging-")

    def folder(self, parts=()):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, 0o700, exist_ok=True)
        return path

    def keep(self):
        """Copies the files into the home; raises `Refused` with the file and
        the cause when one cannot be kept, after the files before it were."""
        try:
            name = self.homes.names(self.account.id)
            for parts in (RECORDINGS, SPEECHES):
                folder = os.path.join(self.root, *parts)
                for filename in sorted(os.listdir(folder)) if os.path.isdir(folder) else ():
                    path = os.path.join(folder, filename)
                    # a .tmp is the unfinished speech of upstream's realtime engine
                    if filename.endswith(".tmp") or not stat.S_ISREG(os.lstat(path).st_mode):
                        continue
                    target = os.path.join(self.homes.root, name, *self.homes.parts, *parts)
                    try:
                        descriptor = os.open(path, READ_FLAGS)
                        try:
                            self.homes.store(name, self.homes.parts + list(parts), filename, descriptor)
                        finally:
                            os.close(descriptor)
                    except OSError as error:
                        raise Refused(error.errno or errno.EIO,
                                      f"Open WebUI could not keep {filename} in {target}: "
                                      f"{error.strerror or error}; ask the administrator of the homes to make "
                                      "room there or to let Open WebUI write there") from None
        finally:
            self.discard()

    def discard(self):
        shutil.rmtree(self.root, ignore_errors=True)


def staging(homes, account):
    """The staging of the request, made at its first use."""
    staged = STAGED.get()
    if staged is None:
        raise Refused(errno.EACCES, "Open WebUI writes a recording or speech only in a request the guard checks")
    if not staged:
        staged.append(Staging(homes, account))
    return staged[0]


class Recordings(os.PathLike):
    """The cache directory of upstream's transcription route: the route keeps a
    recording, its transcript and its conversions in audio/transcriptions below
    it. Upstream writes them into the `Staging` of the request, once the folder
    below the subdirectory of the home of the account of the request is there,
    and the guard keeps them there at the end of the request."""

    def __init__(self, homes):
        self.homes = homes

    def __fspath__(self):
        account = SPEAKER.get()
        if account is None:
            raise no_name("a recording without an account")
        self.homes.below_subdirectory(account.id, RECORDINGS)
        return staging(self.homes, account).folder()


class Speeches(os.PathLike):
    """The SPEECH_CACHE_DIR of upstream's speech route: the route keeps the speech
    it synthesised under the hash of its text and settings, as <hash>.mp3 and
    <hash>.json, here in audio/speech below the subdirectory of the home of the
    account of the request, so no other account finds it by its hash. Upstream
    reads an existing speech through `Opened` and writes a new one into the
    `Staging` of the request, which the guard keeps in the home at its end."""

    def __init__(self, homes):
        self.homes = homes

    @staticmethod
    def account():
        account = SPEAKER.get()
        if account is None:
            raise no_name("speech without an account")
        return account

    def directory(self):
        """The folder of the staging upstream writes into, once audio/speech
        below the subdirectory of the home is there."""
        try:
            account = self.account()
            self.homes.below_subdirectory(account.id, SPEECHES)
            return pathlib.Path(staging(self.homes, account).folder(SPEECHES))
        except Refused as refusal:
            raise forbidden(refusal) from refusal

    def joinpath(self, filename):
        """The path of a file of the speech. An existing speech is opened in the
        home without following a link and handed to upstream through `Opened`,
        with the .mime file upstream reads beside it; a file of that name that
        is no regular file, a link among them, is refused, so a user who places
        a link under the hash of a text gets no file of another home. A missing
        speech and the .json of the request, which upstream only writes, are a
        path in the staging."""
        directory = self.directory()
        if filename.endswith(".json"):
            return directory / filename
        try:
            name = self.homes.names(self.account().id)
            parts = self.homes.parts + list(SPEECHES)
            descriptor = self.homes.directory(name, create=False, parts=parts)
            try:
                linked = self.homes.opened.link(descriptor, filename,
                                                os.path.join(self.homes.root, name, *parts, filename),
                                                siblings=(os.path.splitext(filename)[0] + ".mime",),
                                                home=(name, parts))
            finally:
                os.close(descriptor)
        except Refused as refusal:
            raise forbidden(refusal) from refusal
        return directory / filename if linked is None else pathlib.Path(linked)

    def __truediv__(self, filename):
        return self.joinpath(filename)

    def mkdir(self, *arguments, **keywords):
        """The directories exist once `directory` returns; upstream's OpenAI router asks for them."""
        self.directory()

    def __fspath__(self):
        return os.fspath(self.directory())


class SpeechCache:
    """CACHE_DIR of upstream's OpenAI router, whose speech route joins audio and
    speech to it: there it reaches the speech of the account in its home."""

    def __init__(self, speeches, parts=()):
        self.speeches = speeches
        self.parts = parts

    def __truediv__(self, part):
        parts = (*self.parts, part)
        if parts == SPEECHES:
            return self.speeches
        if parts == SPEECHES[:len(parts)]:
            return SpeechCache(self.speeches, parts)
        raise forbidden(Refused(errno.EACCES, f"with {HOMES} the OpenAI router keeps only speech in its cache, "
                                              f"no {'/'.join(parts)}"))


def forbidden(refusal):
    """The refusal as the answer 403 of the route, with its text."""
    from fastapi import HTTPException
    return HTTPException(status_code=403, detail=refusal.strerror or str(refusal))


# the routes below /api/v1/files/ that name no file
FILE_ROUTES = re.compile(r"/api/v1/files/(?P<id>[^/]+)(?:/.*)?\Z")
NO_FILE = {"search", "user", "count", "all"}
QUERY_ROUTES = {"/api/v1/retrieval/query/doc", "/api/v1/retrieval/query/collection"}
BATCH = "/api/v1/retrieval/process/files/batch"
# the routes below /api/v1/knowledge/ that name no knowledge base
KNOWLEDGE_ROUTES = re.compile(r"/api/v1/knowledge/(?P<id>[^/]+)(?P<rest>/.*)?\Z")
NO_KNOWLEDGE = {"search", "create", "reindex", "metadata", "external"}
KNOWLEDGE_FILE_ADDS = {"/file/add", "/files/batch/add"}
RESET_UPLOADS = "/api/v1/retrieval/reset/uploads"
OAUTH_CONFIG = "/api/v1/auths/admin/config/oauth"
LDAP_CONFIG = "/api/v1/auths/admin/config/ldap"
LDAP_REFUSED = (f"With {HOMES} every account comes from the sign-in through OpenID Connect; a sign-in through an "
                "LDAP server an administrator sets would sign him in to the account that has the e-mail address of "
                "another user.")
# the viewer of the vector database of Admin Panel, which shows the collections
# of every user with the text of their chunks
VECTOR_COLLECTIONS = "/api/v1/retrieval/vector/collections/"
VECTOR_REFUSED = (f"With {HOMES} the viewer of the vector database is switched off: it shows the text of the files "
                  "and knowledge bases of every user.")
# upstream's routes that delete or hand out what belongs to every user
REFUSED = {
    ("POST", RESET_UPLOADS): f"With {HOMES} the uploads of the data directory are kept; this reset is switched off. "
                             "A user deletes his own files.",
    ("DELETE", "/api/v1/files/all"): f"With {HOMES} deleting the files of all users is switched off: it would delete "
                                     "the record of every file, so no owner could open his files any more. "
                                     "A user deletes his own files.",
    ("POST", "/api/v1/retrieval/reset/db"): f"With {HOMES} the reset of the vector database is switched off: it "
                                            "would delete the knowledge bases of all users. A user deletes his own "
                                            "knowledge bases.",
    ("DELETE", "/api/v1/evaluations/feedbacks/all"): f"With {HOMES} deleting the evaluations of all users is switched "
                                                     "off. A user deletes his own evaluations.",
    ("GET", "/api/v1/evaluations/feedbacks/all/export"): f"With {HOMES} the export of the evaluations of all users is "
                                                         "switched off: each holds the chat it rates.",
    ("GET", "/api/v1/evaluations/feedbacks/list"): f"With {HOMES} the list of the evaluations of all users is "
                                                   "switched off: each holds the comment of its author.",
    ("POST", "/api/v1/auths/add"): f"With {HOMES} every account comes from the sign-in through OpenID Connect; an "
                                   "account added here would hand its token, and at the first sign-in of a person "
                                   "with its e-mail address that person's account, to the administrator.",
    ("POST", "/api/v1/auths/signup"): f"With {HOMES} every account comes from the sign-in through OpenID Connect.",
    ("POST", OAUTH_CONFIG): f"With {HOMES} the sign-in through OpenID Connect is set in the environment of the "
                            "container: a claim or a merge set here would sign an administrator in to the account "
                            "of another user.",
    ("POST", LDAP_CONFIG): LDAP_REFUSED,
    ("POST", LDAP_CONFIG + "/server"): LDAP_REFUSED,
    ("POST", "/api/v1/auths/ldap"): LDAP_REFUSED,
    ("DELETE", "/api/v1/models/delete/all"): f"With {HOMES} deleting the models of all users is switched off: it "
                                             "would delete the models of the workspace of every user. A user deletes "
                                             "his own models.",
    ("POST", "/api/v1/models/sync"): f"With {HOMES} the sync of the models is switched off: it would overwrite the "
                                     "models of the workspace of every user with the list it gets and delete every "
                                     "other one. An administrator imports models instead.",
    ("GET", VECTOR_COLLECTIONS.rstrip("/")): VECTOR_REFUSED,
}
# upstream's routes below a path that hand out what belongs to every user
REFUSED_BELOW = {("GET", VECTOR_COLLECTIONS): VECTOR_REFUSED}
# upstream's routes that install and run programs on the host of Open WebUI,
# which reaches every home; refused unless ALLOW_ADMIN_CODE is true
PIPELINES_REFUSED = (f"With {HOMES} adding, uploading and configuring a pipeline is switched off: Open WebUI sends "
                     "a pipeline the whole chat of every user, and it runs code an administrator chooses. Set "
                     f"{ALLOW_ADMIN_CODE}=true to accept that.")
CODE_REFUSED = {
    ("POST", "/api/v1/machines/local"): f"With {HOMES} the installation of Open Terminal on the host of Open WebUI "
                                        "is switched off: it runs programs there that reach every home. Set "
                                        f"{ALLOW_ADMIN_CODE}=true to accept that.",
    ("POST", "/api/v1/pipelines/upload"): PIPELINES_REFUSED,
    ("POST", "/api/v1/pipelines/add"): PIPELINES_REFUSED,
}
# the same for the routes whose path names a pipeline, by the method and a pattern
# of the path, which also matches upstream's template `{pipeline_id}`
CODE_REFUSED_ROUTES = {("POST", re.compile(r"/api/v1/pipelines/[^/]+/valves/update\Z")): PIPELINES_REFUSED}
# the routes through which an administrator would give himself the sign-in of
# another user: a new API key, the tokens of the identity provider, a password or
# an e-mail address, at whose next sign-in OpenID Connect merges the account
IDENTITY_ROUTES = re.compile(r"/api/v1/users/(?P<id>[^/]+)/(?P<rest>update|api_key/rotate|oauth/sessions)\Z")
IDENTITY_REFUSED = (f"With {HOMES} an administrator gets no API key, no token and no sign-in of another user, and "
                    "sets no e-mail address or password for him; the identity provider manages them.")
EMAIL_REFUSED = (f"With {HOMES} the e-mail address of every account comes from the identity provider, the "
                 "administrator's own included: the person whose address an account carries would sign in to that "
                 "account through OpenID Connect.")
# the answers of the administration that carry accounts with their settings and
# their info: the list of the users, one user, the update of one, and its
# archive and restore
USERS = "/api/v1/users/"
USER_ROUTES = re.compile(r"/api/v1/users/(?P<id>[^/]+)(?P<update>/update|/archive|/restore)?\Z")
# the routes of one model of the workspace: the id is the parameter `id` of the
# query, or the field `id` of the body
MODEL_QUERY_ROUTES = re.compile(r"/api/v1/models/model(?:/toggle|/profile/image|/update/version|/history(?:/[^/]+)?)?\Z")
MODEL_BODY_ROUTES = {"/api/v1/models/model/update", "/api/v1/models/model/access/update",
                     "/api/v1/models/model/delete"}
MODEL_IMPORT = "/api/v1/models/import"
# upstream's list of the records of all models, for the administrator
MODEL_RECORDS = "/api/v1/models/all"
CONFIG_IMPORT = "/api/v1/configs/import"
# the settings that name pictures by the address of a file, such as the
# picture of a tool server; upstream lets every user read a file named there
CONFIG_FILES = {"/api/v1/configs/connectors", "/api/v1/configs/tool_servers", CONFIG_IMPORT}
FILE_URL = re.compile(r"/api/v1/files/([^/\"'?#\s\\]+)")
FILE_URL_REFUSED = (f"With {HOMES} a setting names only files of the administrator's own: Open WebUI lets every user "
                    "read a file a setting names as a picture.")
# the setting of the machines, whose entry with `local` runs Open Terminal on the host of Open WebUI
MACHINES = "machines.connections"
LOCAL_MACHINE_REFUSED = (f"With {HOMES} a machine on the host of Open WebUI is switched off: Open Terminal would run "
                         f"programs there that reach every home. Set {ALLOW_ADMIN_CODE}=true to accept that.")
# the routes that answer with stored settings, the client secrets of the sign-in
# among them; GET OAUTH_CONFIG answers with the form of the sign-in
CONFIG_EXPORT = "/api/v1/configs/export"
CONFIG_NAMESPACE = "/api/v1/configs/namespace/"
RETRIEVAL_DELETE = "/api/v1/retrieval/delete"
# the webhooks of the events: one without targets receives every event, one with a
# group the events of its members, among them the answers of their chats and
# their memories; the settings an import of the configuration sets them with,
# of which upstream turns `webhook_url` into a webhook without targets at its start
WEBHOOKS = "/api/events/webhooks"
WEBHOOK = re.compile(r"/api/events/webhooks/(?P<id>[^/]+)\Z")
WEBHOOK_SETTINGS = ("events.webhooks", "webhook_url")
WEBHOOK_REFUSED = (f"With {HOMES} a webhook receives only the events of the administrator who sets it: set its "
                   "targets to his own account alone, [{\"type\": \"user\", \"id\": \"<his id>\"}], or to [] for "
                   "the events of no user; without targets, or with a group, it would receive the chats, memories "
                   "and other events of other users. The setting webhook_url is a webhook without targets.")
# the leaderboard of the evaluations and the overview of a model in the Admin
# Panel; their tags name what the chats of every user are about
LEADERBOARD = "/api/v1/evaluations/leaderboard"
MODEL_OVERVIEW = re.compile(r"/api/v1/analytics/models/.+/overview\Z")
# the administrator whose own tags alone the leaderboard and the overview of a model show
OWN = contextvars.ContextVar("open_webui_homes_own", default=None)
# the preview of an account in the Admin Panel, which names the knowledge bases,
# models and tools the account reaches, those of other users among them
USER_PREVIEW = re.compile(r"/api/v1/users/(?P<id>[^/]+)/preview\Z")
PREVIEW_REFUSED = (f"With {HOMES} the preview of another account is switched off: it names the knowledge bases, "
                   "models and tools of other users. An administrator reads the preview of his own account.")
# every team of the instance, which the homes answer with the teams of the administrator alone
TEAMS = "/api/v1/teams/all"
# the variable upstream turns into a webhook without targets at its start, which
# receives every event of every user
WEBHOOK_URL = "WEBHOOK_URL"
# the administrator a request into a knowledge base acts for, while upstream handles it
ACTOR = contextvars.ContextVar("open_webui_homes_actor", default=None)
# whether the request carries the token `start.py --reindex` signed; anything
# that runs outside such a request, a websocket among it, has False
REINDEX = contextvars.ContextVar("open_webui_homes_reindex", default=False)
# the functions of upstream that give an administrator the files, notes,
# knowledge bases, automations and calendars of other users, with the parameter
# that carries the account
DEMOTED = (
    ("open_webui.routers.retrieval", "index_file", "user"),
    ("open_webui.retrieval.utils", "filter_accessible_collections", "user"),
    ("open_webui.retrieval.utils", "get_sources_from_items", "user"),
    ("open_webui.utils.files", "get_image_base64_from_file_id", "user"),
    ("open_webui.utils.access_control.files", "has_access_to_note_files", "user"),
    ("open_webui.utils.access_control.files", "get_accessible_folder_files", "user"),
    ("open_webui.routers.files", "upload_file_handler", "user"),
    ("open_webui.routers.models", "_verify_image_access", "user"),
    ("open_webui.routers.models", "_verify_voice_avatar", "user"),
    ("open_webui.routers.models", "_verify_knowledge_file_access", "user"),
    ("open_webui.tools.builtin", "_has_read_access_to_file", "user"),
    *(("open_webui.tools.builtin", name, "__user__")
      for name in ("manage_note", "search_knowledge_files", "grep_knowledge_files", "view_file",
                   "list_knowledge", "query_knowledge_files", "list_calendars", "manage_calendar_event")),
    # a file an artifact copies, the notes and tasks a canvas names, the folder
    # of the memories of a chat and the panels of a folder on a machine
    ("open_webui.utils.artifacts", "read_source", "user"),
    ("open_webui.utils.canvases", "resolve_refs", "user"),
    ("open_webui.utils.memory", "get_memory_folder", "user"),
    ("open_webui.utils.machines", "require_folder_panels", "user"),
    ("open_webui.utils.tools", "get_attached_knowledge", "user"),
    ("open_webui.routers.chats", "get_chat_with_tag_access", "user"),
    ("open_webui.utils.comments", "comment_resource", "user"),
    # the files the image and video tools read as the input image
    ("open_webui.routers.files", "get_file_content_by_id", "user"),
    ("open_webui.routers.models", "_verify_version_dependencies", "user"),
    ("open_webui.tools.knowledge_fs", "kb_exec", "__user__"),
    # the automations, their runs and the chats of their runs
    ("open_webui.utils.access_control.automations", "has_automation_access", "user"),
    ("open_webui.utils.access_control.automations", "can_manage_automation", "user"),
    # the folder whose prompt and files the runs of an automation read, and the channel they write into
    ("open_webui.routers.automations", "check_automation_folder_access", "user"),
    ("open_webui.routers.automations", "check_automation_channel_access", "user"),
    ("open_webui.routers.calendar", "_check_calendar_access", "user"),
)
# the functions of DEMOTED that keep the administrator unless the arguments name
# the content of other users: a comment on a model he configures stays his, a
# comment on a note or a canvas is reached as a user reaches it
DEMOTED_WHEN = {
    ("open_webui.utils.comments", "comment_resource"):
        lambda arguments: arguments.get("resource_type") in ("note", "canvas"),
}


def file_of(path):
    """The id of the file a route of the files names, or None."""
    found = FILE_ROUTES.match(path)
    return found.group("id") if found and found.group("id") not in NO_FILE else None


def knowledge_of(path):
    """The id of the knowledge base a route of the knowledge bases names and the rest of
    the route, or None."""
    found = KNOWLEDGE_ROUTES.match(path)
    if not found or found.group("id") in NO_KNOWLEDGE:
        return None
    return found.group("id"), found.group("rest") or ""


def file_ids_of(body):
    """The files a body adds to a knowledge base: {"file_id": …} or a list of them."""
    try:
        forms = json.loads(body or b"null")
    except ValueError:
        return []
    forms = forms if isinstance(forms, list) else [forms]
    return [form["file_id"] for form in forms if isinstance(form, dict) and isinstance(form.get("file_id"), str)]


def batch_file_ids_of(body):
    """The files a batch of /process/files/batch names: {"files": [{"id": …}, …]}."""
    try:
        form = json.loads(body or b"null")
    except ValueError:
        return []
    files = form.get("files") if isinstance(form, dict) else None
    return [file["id"] for file in files or [] if isinstance(file, dict) and isinstance(file.get("id"), str)] \
        if isinstance(files, list) else []


def keep_files_of_others(delete):
    """Upstream's delete of a file of a knowledge base, which deletes the file of any
    user when an administrator acts; it keeps the file and its record of another user."""
    async def guarded(file, db):
        actor = ACTOR.get()
        if actor is not None and file.user_id != actor.id:
            log.warning("the file %s of the account %s stays; the administrator %s deletes only his own files",
                        file.id, file.user_id, actor.id)
            return False
        return await delete(file, db)
    return guarded


def as_user(account):
    """The account as upstream sees a user of the role user: an administrator
    keeps his id and loses the shortcut to the content of others, except in
    the request of `start.py --reindex`."""
    if REINDEX.get():
        return account
    if isinstance(account, dict):
        return {**account, "role": "user"} if account.get("role") == "admin" else account
    if getattr(account, "role", None) != "admin":
        return account
    if callable(getattr(account, "model_copy", None)):
        return account.model_copy(update={"role": "user"})
    demoted = copy.copy(account)
    demoted.role = "user"
    return demoted


def demoted(function, parameter, when=None):
    """Upstream's function, called with the account in parameter as a user of the
    role user; with when, only where when finds the arguments it is given."""
    signature = inspect.signature(function)
    if parameter not in signature.parameters:
        raise SystemExit(f"start: {function.__module__}.{function.__qualname__} takes no {parameter}; an "
                         "administrator could reach the content of other users through it")

    def arguments(args, kwargs):
        bound = signature.bind_partial(*args, **kwargs)
        if parameter in bound.arguments and (when is None or when(bound.arguments)):
            bound.arguments[parameter] = as_user(bound.arguments[parameter])
        return bound.args, bound.kwargs

    if inspect.iscoroutinefunction(function):
        @functools.wraps(function)
        async def wrapper(*args, **kwargs):
            args, kwargs = arguments(args, kwargs)
            return await function(*args, **kwargs)
    else:
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            args, kwargs = arguments(args, kwargs)
            return function(*args, **kwargs)
    wrapper.open_webui_homes_demoted = True
    return wrapper


def held(module, name):
    """The attribute name as module holds it itself, or None. A module that loads a
    submodule on the first access to a name it lacks, as transformers does, is not
    asked: the submodule can need a package the image leaves out, such as torch."""
    try:
        return vars(module).get(name)
    except TypeError:
        return None


def replace_everywhere(modules, replacements):
    """Every module attribute that is one of the originals, set to its replacement:
    `from x import f` copies f into each module that imports it."""
    by_identity = {id(original): (original, replacement) for original, replacement in replacements}
    for module in list(modules.values()):
        try:
            names = list(vars(module).items())
        except TypeError:
            continue
        for name, value in names:
            found = by_identity.get(id(value))
            if found and found[0] is value:
                setattr(module, name, found[1])


def demotions(modules):
    """The functions of DEMOTED with their wrappers, for every module that holds
    them; the start stops when one of them is missing."""
    replacements = []
    for module_name, name, parameter in DEMOTED:
        original = getattr(modules.get(module_name), name, None)
        if not callable(original):
            raise SystemExit(f"start: {module_name} has no {name}; an administrator could reach the content of "
                             "other users through it")
        if not getattr(original, "open_webui_homes_demoted", False):
            replacements.append((original, demoted(original, parameter, DEMOTED_WHEN.get((module_name, name)))))
    return replacements


# the id of the administrator the guard sees as a user of the role user in this
# request; upstream's permissions and its checks of what he configures see him
# as an administrator still
ADMINISTRATOR = contextvars.ContextVar("open_webui_homes_administrator", default=None)
# the functions of upstream that check a connection, which only an
# administrator configures, with the parameter that carries the account: the
# demoted administrator reaches them as an administrator. A model with a record
# is checked by its owner and its grants, whatever the role.
PROMOTED = (
    ("open_webui.utils.access_control", "has_connection_access", "user"),
    ("open_webui.utils.machines", "has_connection_write_access", "user"),
    ("open_webui.utils.models", "check_model_access", "user"),
    ("open_webui.utils.models", "get_filtered_models", "user"),
)
# the functions of upstream that read the permissions of an account by its id,
# which an administrator holds all of
PERMISSIONS = (("open_webui.utils.access_control", "has_permission"),
               ("open_webui.utils.access_control", "get_permissions"))
# the functions of upstream that let only an administrator list or use a model
# without a record, a model of a connection, with BYPASS_MODEL_ACCESS_CONTROL=false;
# with the homes every user lists and uses it, as the switch let him before
MODELS_WITHOUT_RECORD = (("open_webui.utils.access_control", "has_base_model_access"),
                         ("open_webui.utils.access_control", "check_model_access"),
                         ("open_webui.utils.models", "check_model_access"),
                         ("open_webui.utils.models", "get_filtered_models"),
                         ("open_webui.routers.openai", "get_filtered_models"),
                         ("open_webui.routers.ollama", "get_filtered_models"))
# the key of the id of a model in the lists of the routers of the connections
LISTED_MODEL_KEYS = {"open_webui.routers.openai": ("data", "id"), "open_webui.routers.ollama": ("models", "model")}


def administrator(account):
    """Whether the account, or the id, is the administrator the guard demoted in this request."""
    user_id = account if isinstance(account, str) else \
        account.get("id") if isinstance(account, dict) else getattr(account, "id", None)
    return user_id is not None and user_id == ADMINISTRATOR.get()


def as_administrator(account):
    """The account with the role admin, as upstream resolved it before the guard demoted it."""
    if isinstance(account, dict):
        return {**account, "role": "admin"}
    if callable(getattr(account, "model_copy", None)):
        return account.model_copy(update={"role": "admin"})
    promoted = copy.copy(account)
    promoted.role = "admin"
    return promoted


# the switches of upstream's permissions that take something away from a user,
# which upstream never applies to an administrator: the temporary chat it
# enforces, and the models of the workspace it hides
RESTRICTIONS = {"temporary_enforced", "models_hidden"}


def every_permission(permissions, key=None):
    """The permissions as an administrator holds them: every switch that grants on,
    every switch of RESTRICTIONS off; a limit that is no switch stays as it is."""
    if isinstance(permissions, bool):
        return key not in RESTRICTIONS
    if isinstance(permissions, dict):
        return {name: every_permission(value, name) for name, value in permissions.items()}
    return permissions


def wrapped(function, change):
    """function, called with its arguments as change returns them, a dict of the
    bound arguments; change returns a result to skip the call, else None."""
    signature = inspect.signature(function)

    def arguments(args, kwargs):
        bound = signature.bind_partial(*args, **kwargs)
        return bound, change(bound.arguments)

    if inspect.iscoroutinefunction(function):
        @functools.wraps(function)
        async def wrapper(*args, **kwargs):
            bound, skipped = arguments(args, kwargs)
            return skipped[0] if skipped else await function(*bound.args, **bound.kwargs)
    else:
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            bound, skipped = arguments(args, kwargs)
            return skipped[0] if skipped else function(*bound.args, **bound.kwargs)
    wrapper.open_webui_homes_promoted = True
    return wrapper


def promoted(function, parameter):
    """Upstream's function, called with the demoted administrator in parameter as
    an administrator."""
    if parameter not in inspect.signature(function).parameters:
        raise SystemExit(f"start: {function.__module__}.{function.__qualname__} takes no {parameter}; an "
                         "administrator would lose the connections he configures")

    def change(arguments):
        if administrator(arguments.get(parameter)):
            arguments[parameter] = as_administrator(arguments[parameter])
    return wrapped(function, change)


def permitting(function):
    """Upstream's has_permission or get_permissions, which give the demoted
    administrator every permission, as upstream gives one to an administrator."""
    signature = inspect.signature(function)
    if "user_id" not in signature.parameters or not inspect.iscoroutinefunction(function):
        raise SystemExit(f"start: {function.__module__}.{function.__qualname__} is no coroutine that takes "
                         "user_id; an administrator would lose his permissions")

    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        result = await function(*args, **kwargs)
        arguments = signature.bind_partial(*args, **kwargs).arguments
        if not administrator(arguments.get("user_id")):
            return result
        key = arguments.get("permission_key")
        return every_permission(result, key.rsplit(".", 1)[-1] if isinstance(key, str) else None)
    wrapper.open_webui_homes_promoted = True
    return wrapper


async def recorded(model_ids, db=None):
    """The ids among model_ids that have a record in upstream's table of the models."""
    from open_webui.models.models import Models
    ids = [model_id for model_id in model_ids if isinstance(model_id, str)]
    return {info.id for info in await Models.get_models_by_ids(ids, db=db)} if ids else set()


def without_record(module, name, function):
    """Upstream's function of MODELS_WITHOUT_RECORD, which lets every user list and
    use a model without a record, a model of a connection, as upstream lets an
    administrator; a model with a record stays checked by its owner and its grants."""
    parameters = set(inspect.signature(function).parameters)
    needed = {"has_base_model_access": {"user_role"},
              "check_model_access": {"user", "model", "model_info"} if module == "open_webui.utils.models"
              else {"user", "model_info"},
              "get_filtered_models": {"models", "user"}}[name]
    if not needed <= parameters or name != "has_base_model_access" and not inspect.iscoroutinefunction(function):
        raise SystemExit(f"start: {module}.{name} is no coroutine that takes {', '.join(sorted(needed))}; a user "
                         "would lose the models of the connections")
    if name == "has_base_model_access":
        def change(arguments):
            arguments["user_role"] = "admin"
        return wrapped(function, change)
    if name == "check_model_access" and module != "open_webui.utils.models":
        def change(arguments):
            if arguments.get("model_info") is None:
                return (None,)
        return wrapped(function, change)
    signature = inspect.signature(function)
    if name == "check_model_access":
        @functools.wraps(function)
        async def checked(*args, **kwargs):
            arguments = signature.bind_partial(*args, **kwargs).arguments
            model = arguments.get("model") or {}
            info = arguments.get("model_info")
            if model.get("owner_id") is None and not (getattr(info, "id", None) == model.get("id")
                                                      or await recorded([model.get("id")], arguments.get("db"))):
                return None
            return await function(*args, **kwargs)
        checked.open_webui_homes_promoted = True
        return checked
    container, key = LISTED_MODEL_KEYS.get(module, (None, "id"))

    @functools.wraps(function)
    async def listed(*args, **kwargs):
        arguments = signature.bind_partial(*args, **kwargs).arguments
        kept = await function(*args, **kwargs)
        models = arguments.get("models")
        items = models.get(container, []) if container else models
        if not isinstance(items, list) or not isinstance(kept, list):
            return kept
        if container:
            stored = await recorded([item.get(key) for item in items], arguments.get("db"))
            unstored = {item.get(key) for item in items if item.get(key) not in stored}
        else:
            # upstream's own mark of a model with a record: its info carries an id
            unstored = {item.get(key) for item in items if not (item.get("info") or {}).get("id")}
        ids = {item.get(key) for item in kept} | unstored
        return [item for item in items if item.get(key) in ids]
    listed.open_webui_homes_promoted = True
    return listed


def promotions(modules):
    """The functions of PROMOTED, PERMISSIONS and MODELS_WITHOUT_RECORD with their
    wrappers, for every module that holds them; a function named twice gets both
    wrappers. The start stops when one of them is missing."""
    wrappers = {}
    for module, name, parameter in PROMOTED:
        wrappers.setdefault((module, name), []).append(
            lambda original, parameter=parameter: promoted(original, parameter))
    for module, name in PERMISSIONS:
        wrappers.setdefault((module, name), []).append(permitting)
    for module, name in MODELS_WITHOUT_RECORD:
        wrappers.setdefault((module, name), []).append(
            lambda original, module=module, name=name: without_record(module, name, original))
    replacements = []
    for (module_name, name), wraps in wrappers.items():
        original = getattr(modules.get(module_name), name, None)
        if not callable(original):
            raise SystemExit(f"start: {module_name} has no {name}; an administrator would lose what he "
                             "configures when the homes see him as a user")
        if getattr(original, "open_webui_homes_promoted", False):
            continue
        replacement = original
        for wrap in wraps:
            replacement = wrap(replacement)
        replacements.append((original, replacement))
    return replacements


# whether upstream's routes see an administrator as a user of the role user: the
# guard sets it for every request of an administrator except on ADMIN_ROUTES and
# on his own content
DEMOTE = contextvars.ContextVar("open_webui_homes_demote", default=False)
# the account a request the guard demotes, an event of the Socket.IO server or a
# run in the background acts for, an automation, a timer or a queued message:
# where it is an administrator, the account upstream reads again from the
# database is a user of the role user there as well; a route of get_admin_user
# clears it, so the Admin Panel reads every account as it is
ACTING = contextvars.ContextVar("open_webui_homes_acting", default=None)
# the routes of the notes, folders and channels; a route without an id lists or creates
RESOURCES = re.compile(r"/api/v1/(?P<kind>notes|folders|channels)(?:/(?P<id>[^/]+))?(?P<rest>/.*)?\Z")
NO_RESOURCE = {
    "notes": {"search", "pinned", "tags", "create"},
    "folders": {"active", "shared"},
    "channels": {"list", "users", "create", "webhooks"},
}
# the routes of the prompts: /api/v1/prompts/id/<id>/… names one, the others list or create
PROMPTS = re.compile(r"/api/v1/prompts(?:/id/(?P<id>[^/]+)(?:/.*)?|/.*)?\Z")
# the routes of one evaluation of an answer, whose snapshot holds the chat
FEEDBACK = re.compile(r"/api/v1/evaluations/feedback/(?P<id>[^/]+)\Z")
# the routes of one calendar; its sharing and its deletion check the role of the
# administrator beside the access upstream's _check_calendar_access gives. The
# published calendar, /<id>/publish/<token>.ics, takes no account: its token is the credential
CALENDARS = re.compile(r"/api/v1/calendars/(?P<id>[^/]+)(?:/(?!publish/[^/]+\.ics\Z).*)?\Z")
NO_CALENDAR = {"create", "subscribe", "caldav", "events"}
# a standard channel is created by an administrator alone, and is his; a new
# prompt is his as well, and needs no permission of a user
OWN_RESOURCE_ROUTES = {("POST", "/api/v1/channels/create"), ("POST", "/api/v1/prompts/create")}
# the routes of get_verified_user on which an administrator stays administrator,
# because upstream gives them to administrators alone and they carry nothing of
# another user: a standard channel and a prompt of his own, a model of a
# connection with its settings and the import of models, which the guard checks
# model by model, the list of all groups the Admin Panel and the dialogs of the
# access show, the use of the instance, the statistics of his own chats, and the
# models of each connection of Admin Panel, Settings, Connections
ADMIN_ROUTES = OWN_RESOURCE_ROUTES | {("POST", "/api/v1/models/create"), ("POST", MODEL_IMPORT),
                                      ("GET", "/api/v1/groups/"), ("GET", "/api/usage"),
                                      ("GET", "/api/v1/chats/stats/export")}
ADMIN_GETS = re.compile(r"/api/v1/chats/stats/export/[^/]+|/ollama/(?:api/tags|api/version|v1/models)(?:/[0-9]+)?"
                        r"|/openai/models(?:/[0-9]+)?")
# the paths of every route of upstream that resolves get_verified_user; the guard
# looks for an administrator in each request to them, and the start stops when a
# route of get_verified_user lies elsewhere
API_PREFIXES = ("/api/", "/ollama/", "/openai/", "/oauth/", "/cache/")
# the routes of the channels that take no account: the image and the message of a webhook
WITHOUT_ACCOUNT = {"/api/v1/channels/webhooks/{webhook_id}/profile/image",
                   "/api/v1/channels/webhooks/{webhook_id}/{token}"}
# the chat completions of OpenAI's and of Anthropic's form; both take folder_id and chat_id
CHAT_COMPLETIONS = {"/api/chat/completions", "/api/v1/chat/completions", "/api/message", "/api/v1/messages"}


def resource_of(method, path):
    """The kind of a route of the notes, folders, channels, prompts, evaluations or
    calendars, and the id it names or None for a list; None for every other route,
    for a list of the calendars, and for a route of OWN_RESOURCE_ROUTES."""
    if (method, path) in OWN_RESOURCE_ROUTES:
        return None
    found = RESOURCES.match(path)
    if found:
        kind, resource_id = found.group("kind"), found.group("id")
        return kind, None if resource_id in NO_RESOURCE[kind] else resource_id
    found = PROMPTS.match(path)
    if found:
        return "prompts", found.group("id")
    found = FEEDBACK.match(path)
    if found:
        return "feedback", found.group("id")
    found = CALENDARS.match(path)
    if found and found.group("id") not in NO_CALENDAR:
        return "calendars", found.group("id")
    return None


def kept(method, path):
    """Whether the route keeps the administrator, ADMIN_ROUTES and ADMIN_GETS."""
    return (method, path) in ADMIN_ROUTES or method == "GET" and ADMIN_GETS.fullmatch(path) is not None


def user_answer(method, path):
    """Whether upstream answers the route with accounts and their settings: the
    list of the users, one user, and the update of one."""
    if method == "GET" and path in (USERS, USERS.rstrip("/")):
        return True
    found = USER_ROUTES.match(path)
    return found is not None and (method == "POST") == bool(found.group("update"))


def without_settings_of_others(answer, own):
    """The answer without the settings and the info of every account but own: they
    hold the personal system prompt and the direct connections with their keys."""
    if isinstance(answer, list):
        return [without_settings_of_others(item, own) for item in answer]
    if not isinstance(answer, dict):
        return answer
    other = "id" in answer and answer.get("id") != own
    return {key: without_settings_of_others(value, own) for key, value in answer.items()
            if not (other and key in ("settings", "info"))}


def model_of(method, path, query):
    """The id of the model of the workspace a route names in its query, or "" for a
    route that names it in its body, or None."""
    if MODEL_QUERY_ROUTES.match(path):
        values = urllib.parse.parse_qs(query).get("id")
        return values[0] if values else None
    return "" if method == "POST" and path in MODEL_BODY_ROUTES else None


def models_of(body):
    """The ids of the models an import names: {"models": [{"id": …}, …]}."""
    models = field_of(body, "models")
    return [model["id"] for model in models if isinstance(model, dict) and isinstance(model.get("id"), str)] \
        if isinstance(models, list) else []


def teams_of(teams, own):
    """The teams upstream lists for the administrator, without the teams he is no member of."""
    if not isinstance(teams, list):
        return teams
    return [team for team in teams if isinstance(team, dict) and team.get("id") in own]


def own_or_configured(records, own):
    """The records of the models upstream lists for the administrator, without the
    models of the workspace of other users: his own, and the records of the models
    of the connections, which have no base model."""
    if not isinstance(records, list):
        return records
    return [record for record in records if not isinstance(record, dict) or record.get("user_id") == own
            or not record.get("base_model_id")]


def chat_of(body):
    """The folder and the chat a chat completion names, each a string or None."""
    try:
        form = json.loads(body or b"null")
    except ValueError:
        return None, None
    if not isinstance(form, dict):
        return None, None
    folder_id, chat_id = form.get("folder_id"), form.get("chat_id")
    return (folder_id if isinstance(folder_id, str) and folder_id else None,
            chat_id if isinstance(chat_id, str) and chat_id else None)


def field_of(body, name):
    """The value of a field of a JSON object body, or None."""
    try:
        form = json.loads(body or b"null")
    except ValueError:
        return None
    return form.get(name) if isinstance(form, dict) else None


def secret(key):
    """Whether a key of the configuration names a client secret of the sign-in:
    as upstream stores it, `oauth.client_secret` and `oauth.<provider>.client_secret`,
    or as its form of the sign-in names it, `OAUTH_CLIENT_SECRET` and
    `<PROVIDER>_CLIENT_SECRET`."""
    return isinstance(key, str) and (key.startswith("oauth.") and key.endswith("client_secret")
                                     or key == "CLIENT_SECRET" or key.endswith("_CLIENT_SECRET"))


def without_client_secrets(configuration):
    """The configuration of an answer without the client secrets of the sign-in."""
    if not isinstance(configuration, dict):
        return configuration
    return {key: value for key, value in configuration.items() if not secret(key)}


def config_keys_of(body):
    """The keys of the settings an import of the configuration sets: {"config": {key: value}}."""
    config = field_of(body, "config")
    return [key for key in config if isinstance(key, str)] if isinstance(config, dict) else []


def strings_of(value):
    """Every string of a decoded JSON value, the keys of its objects among them."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from strings_of(key)
            yield from strings_of(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings_of(item)


def setting_file_ids(body):
    """The ids of the files a body of the settings names by their address, in the
    strings JSON decodes, so an escaped slash names a file as well, and in the
    raw body where it is no JSON."""
    try:
        texts = list(strings_of(json.loads(body or b"null")))
    except ValueError:
        texts = [(body or b"").decode("utf-8", "replace")]
    return {found for text in texts for found in FILE_URL.findall(text)}


def local_machines(body):
    """Whether an import of the settings sets a machine on the host of Open WebUI:
    an entry of MACHINES with `local`, which upstream installs and runs there."""
    config = field_of(body, "config")
    machines = config.get(MACHINES) if isinstance(config, dict) else None
    return isinstance(machines, list) and any(isinstance(machine, dict) and machine.get("local") is not None
                                              for machine in machines)


def own_targets(targets, own):
    """Whether the targets of a webhook name the account own alone, as upstream
    reads them, or nothing; None, the default, names every user."""
    return isinstance(targets, list) and all(
        isinstance(target, dict) and str(target.get("type") or "").strip() == "user"
        and str(target.get("id") or "").strip() == own for target in targets)


def own_webhooks(config, own):
    """Whether an import of the configuration sets only webhooks for the events of
    own: no webhook_url, and each webhook of `events.webhooks` with own targets."""
    if not isinstance(config, dict):
        return True
    if str(config.get(WEBHOOK_SETTINGS[1]) or "").strip():
        return False
    webhooks = config.get(WEBHOOK_SETTINGS[0])
    # upstream skips a value that is no list, and an entry that is no object
    return not isinstance(webhooks, list) or all(
        not isinstance(webhook, dict) or own_targets(webhook.get("targets"), own) for webhook in webhooks)


def without_tags(feedback):
    """An evaluation of the leaderboard without the tags of its data."""
    data = {key: value for key, value in (getattr(feedback, "data", None) or {}).items() if key != "tags"}
    if callable(getattr(feedback, "model_copy", None)):
        return feedback.model_copy(update={"data": data})
    changed = copy.copy(feedback)
    changed.data = data
    return changed


def own_tags(function, feedbacks):
    """upstream's Feedbacks.get_feedbacks_for_leaderboard: where OWN names the
    administrator, the evaluations of other users come without their tags, so the
    leaderboard shows and searches his own tags alone and still ranks the models
    by every evaluation."""
    @functools.wraps(function)
    async def wrapper(*arguments, **keywords):
        result = await function(*arguments, **keywords)
        own = OWN.get()
        if own is None:
            return result
        mine = {row.id for row in await feedbacks.get_all_feedback_ids() if row.user_id == own}
        return [feedback if feedback.id in mine else without_tags(feedback) for feedback in result]
    wrapper.open_webui_homes_demoted = True
    return wrapper


def own_chats(function, chats):
    """upstream's ChatMessages.get_chat_ids_by_model_id: where OWN names the
    administrator, the chats of his own alone, so the overview of a model counts
    the tags of his own chats."""
    @functools.wraps(function)
    async def wrapper(*arguments, **keywords):
        chat_ids = await function(*arguments, **keywords)
        own = OWN.get()
        if own is None or not chat_ids:
            return chat_ids
        owners = await chats.get_owner_ids_by_chat_ids(list(chat_ids))
        return [chat_id for chat_id in chat_ids if owners.get(chat_id) == own]
    wrapper.open_webui_homes_demoted = True
    return wrapper


def verified_user(upstream, current):
    """upstream's get_verified_user, for FastAPI's dependency_overrides: the
    account as upstream verifies it, as a user of the role user where the guard
    set DEMOTE."""
    from fastapi import Depends

    async def verified(user=Depends(current)):
        account = upstream(user)
        return as_user(account) if DEMOTE.get() else account
    verified.open_webui_homes_demoted = True
    return verified


def depends_on(dependant, dependency):
    """Whether a route of FastAPI resolves dependency, directly or through another one."""
    return any(sub.call is dependency or depends_on(sub, dependency) for sub in dependant.dependencies)


def routes_of(app):
    """The routes of app with their full paths and dependencies. FastAPI from 0.163
    keeps an included router as one entry of app.routes, and
    fastapi.routing.iter_route_contexts yields the routes inside it; an earlier
    FastAPI copies them into app.routes and has no such function."""
    routes = list(getattr(app, "routes", []))
    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:
        return routes
    return list(iter_route_contexts(routes))


def route_table(text):
    """The pairs (method, path) of the lines `METHOD path` of text."""
    return frozenset(tuple(line.split()) for line in text.splitlines() if line.strip())


# the routes of get_admin_user of upstream 0.14.1 and 0.14.2 that keep the administrator
# and carry no content of another user, in four tables: the settings of the
# instance and of its connections, which hold no chat, file or note of a user;
# the groups and the accounts with their names and roles; the reindex of every
# file, knowledge base and memory, the runs, and the counts of the analytics and
# the evaluations; and the routes upstream answers only where a setting of
# ADMINISTRATOR_DEFAULTS is true, which the start refuses without ALLOW_ADMIN_ACCESS
ADMIN_PANEL_ROUTES = route_table("""
GET /api/models/base
POST /api/models/unload
GET /api/events
GET /api/events/webhooks
DELETE /api/events/webhooks/{webhook_id}
POST /api/v1/apps/manifest/preview
POST /api/v1/apps
GET /api/v1/apps/{app_id}
PATCH /api/v1/apps/{app_id}
POST /api/v1/apps/{app_id}/connect
DELETE /api/v1/apps/{app_id}
GET /api/v1/audio/config
POST /api/v1/audio/config/update
GET /api/v1/auths/admin/config
POST /api/v1/auths/admin/config
GET /api/v1/auths/admin/config/ldap/server
GET /api/v1/auths/admin/config/ldap
GET /api/v1/chats/config
POST /api/v1/chats/config
POST /api/v1/configs/interface/visibility
GET /api/v1/configs/connections
POST /api/v1/configs/connections
GET /api/v1/configs/connections/catalog
GET /api/v1/configs/connectors/catalog
POST /api/v1/configs/connectors/auth
POST /api/v1/configs/oauth/clients/register
GET /api/v1/configs/connectors
GET /api/v1/configs/tool_servers
GET /api/v1/configs/machines
POST /api/v1/configs/machines
POST /api/v1/configs/machines/verify
POST /api/v1/configs/connectors/verify
POST /api/v1/configs/tool_servers/verify
GET /api/v1/configs/code_execution
POST /api/v1/configs/code_execution
GET /api/v1/configs/models
POST /api/v1/configs/models
GET /api/v1/configs/subagents
POST /api/v1/configs/subagents
GET /api/v1/configs/router_models
POST /api/v1/configs/router_models
POST /api/v1/configs/suggestions
POST /api/v1/configs/banners
GET /api/v1/functions/list
GET /api/v1/functions/export
POST /api/v1/functions/load/url
POST /api/v1/functions/sync
POST /api/v1/functions/create
GET /api/v1/functions/id/{id}
POST /api/v1/functions/id/{id}/toggle
POST /api/v1/functions/id/{id}/toggle/global
POST /api/v1/functions/id/{id}/update
DELETE /api/v1/functions/id/{id}/delete
GET /api/v1/functions/id/{id}/valves
GET /api/v1/functions/id/{id}/valves/spec
POST /api/v1/functions/id/{id}/valves/update
GET /api/v1/functions/id/{id}/history
GET /api/v1/functions/id/{id}/history/diff
GET /api/v1/functions/id/{id}/history/{history_id}
DELETE /api/v1/functions/id/{id}/history/{history_id}
POST /api/v1/functions/id/{id}/update/version
GET /api/v1/images/config
POST /api/v1/images/config/update
POST /api/v1/images/connections/verify
GET /api/v1/images/connections/models
GET /api/v1/knowledge/external/connections
POST /api/v1/knowledge/external/connections
GET /api/v1/knowledge/external/connections/{id}
PATCH /api/v1/knowledge/external/connections/{id}
DELETE /api/v1/knowledge/external/connections/{id}
POST /api/v1/knowledge/external/connections/{id}/test
POST /api/v1/knowledge/external/source/test
POST /api/v1/knowledge/external/connections/{id}/retrieve-test
POST /api/v1/knowledge/external/source/stores
POST /api/v1/knowledge/external/knowledge/create
POST /api/v1/knowledge/external/source/create
PATCH /api/v1/knowledge/external/source/{id}
POST /api/v1/machines/ssh/keypair
POST /api/v1/machines/ssh/probe
POST /api/v1/machines/ssh/authorize
POST /api/v1/machines/ssh
GET /api/v1/machines/local
POST /api/v1/machines/managed/{machine_id}/upgrade
POST /api/v1/machines/managed/{machine_id}/install
POST /api/v1/machines/managed/{machine_id}/configure
POST /api/v1/machines/managed/{machine_id}/restart
GET /api/v1/machines/managed/{machine_id}/logs
DELETE /api/v1/machines/managed/{machine_id}
GET /api/v1/models/base/tags
GET /api/v1/models/base
GET /api/v1/pipelines/list
DELETE /api/v1/pipelines/delete
GET /api/v1/pipelines/
GET /api/v1/pipelines/{pipeline_id}/valves
GET /api/v1/pipelines/{pipeline_id}/valves/spec
GET /api/v1/retrieval/embedding
POST /api/v1/retrieval/embedding/update
GET /api/v1/retrieval/config
POST /api/v1/retrieval/config/update
POST /api/v1/runtimes/probe
GET /api/v1/runtimes/
POST /api/v1/runtimes/
POST /api/v1/runtimes/{runtime_id}/enabled
POST /api/v1/runtimes/{runtime_id}/update
POST /api/v1/runtimes/{runtime_id}/restart
GET /api/v1/runtimes/{runtime_id}/logs
DELETE /api/v1/runtimes/{runtime_id}
GET /api/v1/runtimes/huggingface/search
GET /api/v1/runtimes/huggingface
GET /api/v1/runtimes/{runtime_id}/models
GET /api/v1/runtimes/{runtime_id}/models/{name}
POST /api/v1/runtimes/{runtime_id}/models
DELETE /api/v1/runtimes/{runtime_id}/models/pull
DELETE /api/v1/runtimes/{runtime_id}/models/{name}
POST /api/v1/skills/load/url
POST /api/v1/system_model/config/update
POST /api/v1/tools/load/url
GET /api/v1/users/default/permissions
POST /api/v1/users/default/permissions
GET /api/v1/users/default/permissions/defaults
GET /api/v1/videos/config
POST /api/v1/videos/config/update
POST /api/v1/videos/connections/verify
GET /api/v1/videos/connections/models
POST /ollama/verify
GET /ollama/config
POST /ollama/config/update
GET /ollama/api/ps
POST /ollama/api/unload
POST /ollama/api/pull
POST /ollama/api/pull/{url_idx}
DELETE /ollama/api/push
DELETE /ollama/api/push/{url_idx}
POST /ollama/api/create
POST /ollama/api/create/{url_idx}
POST /ollama/api/copy
POST /ollama/api/copy/{url_idx}
DELETE /ollama/api/delete
DELETE /ollama/api/delete/{url_idx}
POST /ollama/models/download
POST /ollama/models/download/{url_idx}
POST /ollama/models/upload
POST /ollama/models/upload/{url_idx}
GET /openai/config
POST /openai/config/update
GET /openai/models/{url_idx}/catalog
POST /openai/models/{url_idx}/download
GET /openai/models/{url_idx}/download/status/{job_id}
POST /openai/models/{url_idx}/load
POST /openai/models/{url_idx}/unload
GET /openai/models/{url_idx}/sse
DELETE /openai/models/{url_idx}
POST /openai/verify
""") | route_table("""
GET /api/v1/groups/id/{id}
POST /api/v1/groups/create
GET /api/v1/groups/id/{id}/export
POST /api/v1/groups/id/{id}/users
POST /api/v1/groups/id/{id}/update
POST /api/v1/groups/id/{id}/users/add
POST /api/v1/groups/id/{id}/users/remove
DELETE /api/v1/groups/id/{id}/delete
GET /api/v1/groups/id/{id}/preview
GET /api/v1/groups/id/{id}/members
POST /api/v1/users/{user_id}/sessions/revoke
DELETE /api/v1/users/{user_id}/api_key
DELETE /api/v1/users/{user_id}
GET /api/v1/users/{user_id}/groups
""") | route_table("""
POST /api/v1/knowledge/reindex
POST /api/v1/knowledge/metadata/reindex
POST /api/v1/memories/reindex
GET /api/v1/retrieval/reindex
POST /api/v1/retrieval/reindex
POST /api/v1/retrieval/reindex/stop
GET /api/v1/runs
POST /api/v1/runs/{run_id}/cancel
GET /api/v1/analytics/models
GET /api/v1/analytics/users
GET /api/v1/analytics/summary
GET /api/v1/analytics/daily
GET /api/v1/analytics/tokens
GET /api/v1/evaluations/leaderboard/{model_id:path}/history
GET /api/v1/evaluations/feedbacks/models
GET /api/v1/evaluations/feedbacks/all/ids
""") | route_table("""
GET /api/v1/chats/list/user/{user_id}
GET /api/v1/chats/all/db
GET /api/v1/utils/db/download
GET /api/v1/analytics/messages
GET /api/v1/analytics/models/{model_id:path}/chats
GET /api/v1/analytics/sessions
GET /api/v1/analytics/sessions/{chat_id}
GET /api/v1/analytics/sessions/{chat_id}/messages/{message_id}/events
GET /api/v1/analytics/sessions/{chat_id}/trace
""")
# the routes of get_admin_user whose body or answer routed checks: the webhooks,
# the import, the export and the namespaces of the settings, the settings of the
# tool servers with their pictures, the form of the sign-in, the leaderboard and
# the overview of a model, the export of a knowledge base, the deletion of a
# collection of vectors, the records of the models, the accounts with the preview
# of one, and the teams
GUARDED_ADMIN_ROUTES = route_table("""
GET /api/v1/users/{user_id}/preview
GET /api/v1/teams/all
POST /api/events/webhooks
PUT /api/events/webhooks/{webhook_id}
POST /api/v1/configs/import
GET /api/v1/configs/export
GET /api/v1/configs/namespace/{namespace}
POST /api/v1/configs/connectors
POST /api/v1/configs/tool_servers
GET /api/v1/auths/admin/config/oauth
GET /api/v1/evaluations/leaderboard
GET /api/v1/analytics/models/{model_id:path}/overview
GET /api/v1/knowledge/{id}/export
POST /api/v1/retrieval/delete
GET /api/v1/models/all
GET /api/v1/users/
GET /api/v1/users/all
GET /api/v1/users/{user_id}
GET /api/v1/users/{user_id}/oauth/sessions
POST /api/v1/users/{user_id}/api_key/rotate
POST /api/v1/users/{user_id}/update
POST /api/v1/users/{user_id}/archive
POST /api/v1/users/{user_id}/restore
""")


def admin_route_checked(method, path):
    """Whether the homes know a route of get_admin_user: a route of
    ADMIN_PANEL_ROUTES or of GUARDED_ADMIN_ROUTES, or one the guard refuses,
    whatever OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE says."""
    return (method, path) in ADMIN_PANEL_ROUTES | GUARDED_ADMIN_ROUTES or (method, path) in REFUSED \
        or (method, path) in CODE_REFUSED \
        or any(method == refused and pattern.fullmatch(path) for refused, pattern in CODE_REFUSED_ROUTES) \
        or any(method == refused and path.startswith(prefix) for refused, prefix in REFUSED_BELOW)


def demote_routes(app, auth, install=True):
    """Every route resolves the account of an administrator through the override of
    upstream's get_verified_user, which sees him as a user of the role user unless
    the guard keeps him. The start stops when a route of get_verified_user lies
    outside API_PREFIXES, where the guard looks for no administrator, when a route
    of the notes, folders, channels, prompts, evaluations and calendars takes the
    account another way, when the routes of these or of the models are missing,
    or when a route of get_admin_user is one admin_route_checked does not know.
    Without install it only checks."""
    every = routes_of(app)
    unknown = sorted({f"{method} {route.path}" for route in every if getattr(route, "dependant", None) is not None
                      and depends_on(route.dependant, auth.get_admin_user)
                      for method in getattr(route, "methods", None) or ()
                      if method != "HEAD" and not admin_route_checked(method, route.path)})
    if unknown:
        raise SystemExit(f"start: the routes {', '.join(unknown)} of get_admin_user are neither a function of the "
                         "Admin Panel the homes know nor checked by them; an administrator could reach the content "
                         "of other users there")
    outside = sorted({route.path for route in every if getattr(route, "dependant", None) is not None
                      and not str(route.path).startswith(API_PREFIXES)
                      and depends_on(route.dependant, auth.get_verified_user)})
    if outside:
        raise SystemExit(f"start: the routes {', '.join(outside)} take the account through get_verified_user "
                         f"outside {', '.join(API_PREFIXES)}; the homes would not see an administrator there")
    routes = [route for route in every
              if resource_of(None, getattr(route, "path", "") or "") is not None
              or any(getattr(route, "path", "") == f"/api/v1/{kind}" for kind in NO_RESOURCE)]
    kinds = {resource_of(None, route.path)[0] for route in routes if resource_of(None, route.path)}
    missing = sorted({"notes", "folders", "channels", "prompts", "feedback", "calendars"} - kinds)
    if not routes:
        raise SystemExit("start: the application has no routes of the notes, folders and channels; an "
                         "administrator could reach those of other users")
    if missing:
        raise SystemExit(f"start: the application has no routes of the {', '.join(missing)}; the homes check "
                         "the access of an administrator there")
    if not any(MODEL_QUERY_ROUTES.match(getattr(route, "path", "") or "") for route in every):
        raise SystemExit("start: the application has no routes of the models of the workspace; the homes check "
                         "the access of an administrator there")
    for route in routes:
        if route.path in WITHOUT_ACCOUNT:
            continue
        if not depends_on(route.dependant, auth.get_verified_user):
            raise SystemExit(f"start: the route {route.path} takes the account without get_verified_user; an "
                             "administrator could reach the notes, folders and channels of other users through it")
    if install:
        app.dependency_overrides[auth.get_verified_user] = verified_user(auth.get_verified_user,
                                                                         auth.get_current_user)
        app.dependency_overrides[auth.get_admin_user] = administrator_route(auth.get_admin_user,
                                                                            auth.get_current_user)


def administrator_route(upstream, current):
    """upstream's get_admin_user, for FastAPI's dependency_overrides: the
    account as upstream checks it, and ACTING cleared for the route, so the
    Admin Panel reads every account from the database as it is. FastAPI awaits
    an asynchronous dependency in the task of the route, so the cleared ACTING
    holds there."""
    from fastapi import Depends

    async def administrator(user=Depends(current)):
        account = upstream(user)
        ACTING.set(None)
        return account
    administrator.open_webui_homes_demoted = True
    return administrator


def as_user_by_token(function):
    """upstream's get_verified_user_by_token of the Socket.IO server: an
    administrator joins the notes of others only where a user of the role user
    joins them, and keeps his permissions through ADMINISTRATOR, also at the
    connect, which has no session yet."""
    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        account = await function(*args, **kwargs)
        if getattr(account, "role", None) == "admin" and ADMINISTRATOR.get() is None:
            ADMINISTRATOR.set(account.id)
        return as_user(account) if account is not None else account
    wrapper.open_webui_homes_demoted = True
    return wrapper


def readable_as_user(function):
    """upstream's get_item_access of the Socket.IO server, whose check lets every
    administrator read a note, a canvas or an artifact of another user: an
    administrator reads it only where a user of the role user does. refresh_access,
    which upstream calls when the owner changes the access or moves the item into
    another folder, reads the accounts from the database with their role, so an
    administrator without access leaves its rooms as well, and join_room lets
    him in only with access."""
    @functools.wraps(function)
    async def wrapper(room):
        access = await function(room)
        if access is None:
            return access
        can_read = access.can_read

        async def can_read_as_user(user):
            return await can_read(as_user(user))
        return access._replace(can_read=can_read_as_user)
    wrapper.open_webui_homes_demoted = True
    return wrapper


def demoting_lookup(lookup):
    """Upstream's Users.get_user_by_id. Where upstream sees the administrator as
    a user of the role user and ACTING names him, a request the guard demotes
    with the tools it runs, an event of the Socket.IO server or a run in the
    background, the account it reads again from the database is that user as
    well: a tool, an event or a run that reads the account again does not get
    the role admin back. The administrator keeps his connections and
    permissions through ADMINISTRATOR, which the lookup sets for an event or a
    run. A route of get_admin_user clears ACTING and reads accounts unchanged:
    the Admin Panel shows and changes the role of the administrator's own account."""
    @functools.wraps(lookup)
    async def wrapper(*args, **kwargs):
        account = await lookup(*args, **kwargs)
        if not DEMOTE.get() or REINDEX.get() or getattr(account, "role", None) != "admin":
            return account
        if account.id != ACTING.get():
            return account
        if ADMINISTRATOR.get() is None:
            ADMINISTRATOR.set(account.id)
        return as_user(account)
    wrapper.open_webui_homes_demoted = True
    wrapper.open_webui_homes_upstream = lookup
    return wrapper


def acting_for(function, account_of):
    """Upstream's function, called with DEMOTE set and ACTING the account
    account_of names in its bound arguments, for its whole run."""
    signature = inspect.signature(function)

    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        user_id = await account_of(signature.bind_partial(*args, **kwargs).arguments)
        if not user_id:
            return await function(*args, **kwargs)
        demoting, acting = DEMOTE.set(True), ACTING.set(user_id)
        administrator = ADMINISTRATOR.set(None)
        try:
            return await function(*args, **kwargs)
        finally:
            ADMINISTRATOR.reset(administrator)
            ACTING.reset(acting)
            DEMOTE.reset(demoting)
    wrapper.open_webui_homes_demoted = True
    return wrapper


async def automation_owner(arguments):
    return getattr(arguments.get("automation"), "user_id", None)


async def timer_owner(arguments):
    from open_webui.models.chats import Chats
    timer = await Chats.get_chat_by_id(arguments.get("timer_id"))
    return getattr(timer, "user_id", None)


async def message_owner(arguments):
    return arguments.get("user_id")


# the runs of upstream in the background, each with the account it acts for,
# which it reads again from the database
BACKGROUND = (("open_webui.utils.automations", "_execute_automation", automation_owner),
              ("open_webui.utils.timers", "execute_due_timer", timer_owner),
              ("open_webui.utils.subagents", "process_pending_internal_messages", message_owner))


def background_runs(modules):
    """The functions of BACKGROUND with their wrappers; the start stops when one of them is missing."""
    replacements = []
    for module_name, name, account_of in BACKGROUND:
        original = getattr(modules.get(module_name), name, None)
        if not inspect.iscoroutinefunction(original):
            raise SystemExit(f"start: {module_name} has no {name} as a coroutine; a run of an administrator in the "
                             "background would reach the content of other users")
        if not getattr(original, "open_webui_homes_demoted", False):
            replacements.append((original, acting_for(original, account_of)))
    return replacements


def socket_event(handler, server, users):
    """A handler of the Socket.IO server, run with DEMOTE set and ACTING the
    account of the session of the event: the account it reads again from the
    database is a user of the role user where it is the administrator. The
    session holds the account as the token resolved it for the Socket.IO server,
    as a user of the role user, so the role comes from the database, read before
    DEMOTE is set: an administrator gets ADMINISTRATOR and so his permissions, as
    over HTTP, and reaches the live editor of his own notes and canvases and the
    rooms of his own channels."""
    @functools.wraps(handler)
    async def wrapper(sid, *args, **kwargs):
        try:
            session = await server.get_session(sid)
        except Exception:  # no session yet, at the connect, or none any more
            session = None
        user = (session or {}).get("user") if isinstance(session, dict) else None
        user_id = user.get("id") if isinstance(user, dict) else None
        administrator = ADMINISTRATOR.set(None)
        try:
            if not user_id:
                return await handler(sid, *args, **kwargs)
            try:
                account = await users.get_user_by_id(user_id)
            except Exception:  # the event runs with the permissions of a user, as upstream's own lookup fails it
                log.exception("the account of the session %s was not read; its event runs as a user", sid)
                account = None
            if getattr(account, "role", None) == "admin":
                ADMINISTRATOR.set(user_id)
            demoting, acting = DEMOTE.set(True), ACTING.set(user_id)
            try:
                return await handler(sid, *args, **kwargs)
            finally:
                ACTING.reset(acting)
                DEMOTE.reset(demoting)
        finally:
            ADMINISTRATOR.reset(administrator)
    wrapper.open_webui_homes_demoted = True
    return wrapper


def socket_events(server, users):
    """Every handler of the namespace / of the Socket.IO server, as socket_event wraps it."""
    handlers = getattr(server, "handlers", {}).get("/") or {}
    for event, handler in list(handlers.items()):
        if inspect.iscoroutinefunction(handler) and not getattr(handler, "open_webui_homes_demoted", False):
            handlers[event] = socket_event(handler, server, users)


# the routes that change who may open a canvas or an artifact, with the room of
# its live changes and the access check of upstream; upstream lets every
# administrator stay in the room
EVICTIONS = re.compile(r"/api/v1/(?P<kind>canvases|artifacts)/(?P<id>[^/]+)/access/update\Z")


async def evict_from_room(kind, resource_id):
    """The administrators in the room of the canvas or artifact who have no
    access to it any more leave the room."""
    from open_webui.models.users import Users
    from open_webui.socket.main import get_session_pool_batches, leave_room_for_users
    if kind == "canvases":
        from open_webui.models.canvases import Canvases
        from open_webui.utils.access_control.canvases import has_canvas_access as has_access
        resource, room = await Canvases.get_canvas_by_id(resource_id), f"doc_canvas:{resource_id}"
    else:
        from open_webui.models.artifacts import Artifacts
        from open_webui.utils.access_control.artifacts import has_artifact_access as has_access
        resource, room = await Artifacts.get_artifact_by_id(resource_id), f"artifact:{resource_id}"
    if resource is None:
        return
    present = set()
    # every session: with Redis, upstream keeps the sessions of a room only for notes and chats
    async for batch in get_session_pool_batches():
        present.update(session["id"] for _, session in batch if isinstance(session, dict) and session.get("id"))
    present.discard(resource.user_id)
    users = await Users.get_users_by_user_ids(list(present)) if present else []
    evicted = [user.id for user in users if user.role == "admin" and not await has_access(user.id, resource, "read")]
    if evicted:
        await leave_room_for_users(room, evicted)


REBIND_REFUSED = (f"With {HOMES} an account that signed in through a provider keeps its subject there: the sign-in "
                  "of another person of the identity provider with the same e-mail address does not take it over. "
                  "Ask the administrator of the identity provider to give each person an address of his own.")
NAME_REUSED = (f"With {HOMES} an account belongs to the person of the identity provider who signed in to it: "
               "another person who now carries the same user name does not take it over. Ask the administrator "
               "of the identity provider to give each person a user name of his own.")
SUB_MISSING = (f"With {HOMES} Open WebUI signs in to an account only with the claim sub the identity provider gives "
               "the person, and the identity provider sent none for this sign-in. Ask the administrator of the "
               "identity provider to send the claim sub to Open WebUI.")
CLAIM_CONTENDED = (f"With {HOMES} other sign-ins changed the subjects of this account while this one kept its claim "
                   "sub; sign in again.")
# the key beside the subject in user.oauth[PROVIDER] that keeps the claim `sub` of
# the identity provider, which names the person whatever user name he carries
IDP_SUBJECT = "idp_sub"
# the claim `sub` of the sign-in that runs, under the key "sub": of the ID token in
# upstream's OAuth callback, of the user info in upstream's token exchange, which
# also sets "exchange"; None outside both
CLAIMS = contextvars.ContextVar("open_webui_homes_claims", default=None)
TOKEN_EXCHANGE = re.compile(r"/api/v1/auths/oauth/[^/]+/token/exchange")
# the writes of the subjects of one account that another sign-in may come before,
# after which the sign-in gives up instead of retrying for ever
CLAIM_ATTEMPTS = 10


def renamed(before, now):
    """The refusal of the person who signed in to the account of the user name
    before and now carries the user name now."""
    return (f"With {HOMES} the home of an account follows the user name: this person of the identity provider "
            f"signed in as {before} and signs in as {now} now, so Open WebUI does not move the account and its "
            f"files to {now}. Ask the administrator of the identity provider to give back the user name {before}.")


def subject_of(oauth, provider):
    """The subject stored with an account for the provider, or None."""
    found = oauth.get(provider) if isinstance(oauth, dict) else None
    return found.get("sub") if isinstance(found, dict) else None


def claim_of(oauth):
    """The claim `sub` of the identity provider kept with an account, or None."""
    found = oauth.get(PROVIDER) if isinstance(oauth, dict) else None
    kept = found.get(IDP_SUBJECT) if isinstance(found, dict) else None
    return str(kept) if kept is not None else None


def signing_in(function):
    """Upstream's OAuthManager.handle_callback, with CLAIMS set for its sign-in."""

    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        claims = CLAIMS.set({"sub": None})
        try:
            return await function(*args, **kwargs)
        finally:
            CLAIMS.reset(claims)
    wrapper.open_webui_homes_demoted = True
    return wrapper


def with_claims(function):
    """Upstream's OAuthManager._get_oidc_token, which keeps the claim `sub` of the
    ID token Authlib verified in CLAIMS, both in a sign-in and in the
    confirmation of a sign-in."""

    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        token = await function(*args, **kwargs)
        claims = CLAIMS.get()
        if claims is not None:
            identity = token.get("userinfo") if isinstance(token, dict) else None
            sub = identity.get("sub") if isinstance(identity, dict) else None
            claims["sub"] = str(sub) if sub not in (None, "") else None
        return token
    wrapper.open_webui_homes_demoted = True
    return wrapper


class ClaimingClient:
    """The client of the identity provider in upstream's token exchange, which
    keeps the claim `sub` of the user info the provider answers for the access
    token in CLAIMS."""

    def __init__(self, client):
        self.client = client

    def __getattr__(self, name):
        return getattr(self.client, name)

    async def userinfo(self, *args, **kwargs):
        identity = await self.client.userinfo(*args, **kwargs)
        sub = identity.get("sub") if isinstance(identity, dict) else None
        claims = CLAIMS.get()
        if claims is not None:
            claims["sub"] = str(sub) if sub not in (None, "") else None
        return identity


def exchanging(function):
    """Upstream's OAuthManager.get_client, which in the token exchange answers the
    client as a ClaimingClient."""

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        client = function(*args, **kwargs)
        claims = CLAIMS.get()
        return ClaimingClient(client) if client is not None and claims and claims.get("exchange") else client
    wrapper.open_webui_homes_demoted = True
    return wrapper


def claimed():
    """Whether a sign-in runs, upstream's OAuth callback or its token exchange, and
    the claim `sub` the identity provider gave it or None."""
    claims = CLAIMS.get()
    return claims is not None, (claims or {}).get("sub")


def refuse(detail, sub, claim, id, subject, kept):
    """The answer 403 with detail to the sign-in of the subject sub with the claim
    `sub` claim, logged with the account id, its subject and the claim it keeps."""
    log.warning("the sign-in of the subject %s of %s with the claim sub %s does not take over the account %s of the "
                "subject %s, which keeps the claim sub %s", sub, PROVIDER, claim, id, subject, kept)
    from fastapi import HTTPException
    raise HTTPException(403, detail=detail)


class Records:
    """The column oauth of the accounts in upstream's table user, read as the text
    the database holds and replaced only while it still holds that text, so of two
    sign-ins that read the same account only the first writes. Each read and write
    runs in a session of its own, so no record a session of upstream holds is
    written behind its back."""

    async def read(self, id):
        """Whether the account exists, and the text of its column oauth or None."""
        from sqlalchemy import Text, cast, select
        from open_webui.internal.db import get_async_db_context
        from open_webui.models.users import User
        async with get_async_db_context() as session:
            row = (await session.execute(select(User.id, cast(User.oauth, Text)).where(User.id == id))).first()
        return row is not None, row[1] if row is not None else None

    async def replace(self, id, text, oauth):
        """oauth written over the record that still holds text; False when another write came first."""
        from sqlalchemy import Text, cast, update
        from open_webui.internal.db import get_async_db_context
        from open_webui.models.users import User
        held = User.oauth.is_(None) if text is None else cast(User.oauth, Text) == text
        async with get_async_db_context() as session:
            result = await session.execute(update(User).where(User.id == id, held).values(oauth=oauth)
                                           .execution_options(synchronize_session=False))
            await session.commit()
        return result.rowcount == 1


def same_subject(one, other):
    """Whether two subjects are the same, a number and its text alike, None only for None."""
    return one is None and other is None or one is not None and other is not None and str(one) == str(other)


def contended():
    """The answer 409 to a sign-in whose account other writes changed meanwhile."""
    from fastapi import HTTPException
    raise HTTPException(409, detail=CLAIM_CONTENDED)


async def bind(id, claim, sub=None, subject=None):
    """The claim `sub` of the sign-in kept beside the subject of PROVIDER of the
    account, and the subject set to sub when given, in one write that happens only
    while the record still holds what was read: an account that keeps another
    claim, also one that another sign-in kept meanwhile, is refused with
    NAME_REUSED, and a subject sub replaces only the subject the caller read,
    which another write may have changed meanwhile. False for an account that does
    not exist."""
    records = Records()
    for _ in range(CLAIM_ATTEMPTS):
        found, text = await records.read(id)
        if not found:
            return False
        stored = json.loads(text) if text else None
        oauth = dict(stored) if isinstance(stored, dict) else {}
        entry = dict(oauth[PROVIDER]) if isinstance(oauth.get(PROVIDER), dict) else {}
        kept, now = entry.get(IDP_SUBJECT), entry.get("sub")
        if kept is not None and str(kept) != claim:
            refuse(NAME_REUSED, now if sub is None else sub, claim, id, now, kept)
        if kept is not None and (sub is None or same_subject(now, sub)):
            return True
        if sub is not None and not same_subject(now, subject):
            log.warning("the sign-in of the subject %s of %s with the claim sub %s does not bind the account %s: "
                        "its subject changed from %s to %s meanwhile", sub, PROVIDER, claim, id, subject, now)
            contended()
        if sub is not None:
            entry["sub"] = str(sub)
        entry[IDP_SUBJECT] = claim
        oauth[PROVIDER] = entry
        if await records.replace(id, text, oauth):
            return True
    log.warning("the sign-in with the claim sub %s did not keep it with the account %s: %d other writes came first",
                claim, id, CLAIM_ATTEMPTS)
    contended()


def keeping_subjects(function, users):
    """Upstream's Users.update_user_oauth_by_id, which refuses with the answer 403
    to bind an account that carries another subject of the provider to a new
    one: OAUTH_MERGE_ACCOUNTS_BY_EMAIL adopts only an account without one. In a
    sign-in, an account whose subject of PROVIDER is the claim `sub` the identity
    provider gave it, as an account made without OAUTH_SUB_CLAIM carries it,
    takes the new subject; the account keeps the claim `sub` of the sign-in that
    binds it, written with the subject by bind, and refuses a sign-in with
    another claim or none. The person whose claim it keeps under another user
    name gets a refusal that names both. An account with a subject of PROVIDER,
    whose home it names, is bound to no other provider, such as Google,
    Microsoft or SAML. Upstream signs in the account it found when the update
    returns nothing, so the refusal is an exception. A subject stored as a
    number and the same as text is no other subject. The account is read with
    upstream's Users.get_user_by_id, which the guard wraps to see an
    administrator as a user of the role user, so a bound administrator signs in
    with the role admin."""

    @functools.wraps(function)
    async def wrapper(id, provider, sub, *args, **kwargs):
        db = {"db": kwargs["db"]} if "db" in kwargs else {}
        lookup = getattr(users.get_user_by_id, "open_webui_homes_upstream", users.get_user_by_id)
        account = await lookup(id, **db)
        oauth = getattr(account, "oauth", None)
        existing = subject_of(oauth, provider)
        bound = provider != PROVIDER and subject_of(oauth, PROVIDER) is not None
        signing, claim = claimed()
        ours = signing and provider == PROVIDER
        kept = claim_of(oauth) if provider == PROVIDER else None
        other = existing is not None and str(existing) != str(sub)
        proven = ours and existing is not None and claim is not None and claim == str(existing)
        subject = subject_of(oauth, PROVIDER) if bound else existing
        if bound:
            refuse(REBIND_REFUSED, sub, claim, id, subject, kept)
        if ours and kept is not None and claim is None:
            refuse(SUB_MISSING, sub, claim, id, subject, kept)
        if ours and kept is not None and kept != claim:
            refuse(REBIND_REFUSED, sub, claim, id, subject, kept)
        if other and not proven:
            refuse(renamed(existing, sub) if ours and kept is not None else REBIND_REFUSED, sub, claim, id, subject,
                   kept)
        if not ours or claim is None or kept is not None and not other:
            return await function(id, provider, sub, *args, **kwargs)
        if other:
            log.info("the account %s of the subject %s of %s takes the subject %s: the claim sub of its sign-in is "
                     "its subject", id, existing, provider, sub)
        if not await bind(id, claim, sub, existing):
            return None
        return await lookup(id)
    wrapper.open_webui_homes_demoted = True
    return wrapper


def keeping_claims(function):
    """Upstream's Users.get_user_by_oauth_sub, which in a sign-in refuses with the
    answer 403 the account of a subject of PROVIDER that keeps another claim
    `sub` than the one the identity provider gave the sign-in, or keeps one and
    the sign-in has none, so a new person of the identity provider who gets the
    user name of a deleted one does not take over his account; an account that
    keeps none keeps the claim of the sign-in, written by bind. Every other
    lookup stays upstream's."""

    @functools.wraps(function)
    async def wrapper(provider, sub, *args, **kwargs):
        account = await function(provider, sub, *args, **kwargs)
        signing, claim = claimed()
        if account is None or not signing or provider != PROVIDER:
            return account
        kept = claim_of(getattr(account, "oauth", None))
        if kept is None:
            if claim is not None:
                await bind(account.id, claim)
            return account
        if claim is None:
            refuse(SUB_MISSING, sub, claim, account.id, sub, kept)
        if kept != claim:
            refuse(NAME_REUSED, sub, claim, account.id, sub, kept)
        return account
    wrapper.open_webui_homes_demoted = True
    return wrapper


def creating_with_claim(function):
    """Upstream's Auths.insert_new_auth, which in upstream's OAuth callback stores
    the claim `sub` of the sign-in beside the subject of PROVIDER of the new account."""

    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        signing, claim = claimed()
        oauth = kwargs.get("oauth")
        if signing and claim is not None and isinstance(oauth, dict) and isinstance(oauth.get(PROVIDER), dict):
            kwargs["oauth"] = {**oauth, PROVIDER: {**oauth[PROVIDER], IDP_SUBJECT: claim}}
        return await function(*args, **kwargs)
    wrapper.open_webui_homes_demoted = True
    return wrapper


def required(modules, module_name, *names):
    """The module, once it holds every name; the start stops otherwise."""
    module = modules.get(module_name)
    missing = [name for name in names if not hasattr(module, name)]
    if module is None or missing:
        raise SystemExit(f"start: {module_name} has no {', '.join(missing or names)}; an administrator could reach "
                         "the content of other users, or a recording could land outside its home")
    return module


def collections_of(body):
    """The collections a retrieval query names, or None for a body that is no such query."""
    try:
        query = json.loads(body or b"{}")
    except ValueError:
        return None
    if not isinstance(query, dict):
        return None
    names = query.get("collection_names") if "collection_names" in query else [query.get("collection_name")]
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else None


def bearer_of(authorization):
    """The token of an Authorization header of the scheme Bearer, as upstream's
    HTTPBearer reads it; None for every other scheme."""
    if not authorization:
        return None
    from fastapi.security.utils import get_authorization_scheme_param
    scheme, credentials = get_authorization_scheme_param(authorization)
    return credentials if scheme.lower() == "bearer" and credentials else None


class TooLarge(Exception):
    pass


class Guard:
    """ASGI middleware inside upstream's own: an administrator reaches every
    route of get_verified_user as a user of the role user, except ADMIN_ROUTES
    and his own content; he reaches the file, knowledge base, note, folder,
    channel, prompt, calendar or model of another user, by its id, by the
    collection of its vectors or through a chat, only where upstream lets a user
    of the role user reach it, through sharing, and deletes no file of another
    user through a knowledge base. The answers with accounts carry the settings
    of his own alone. Upstream's routes that delete the files, records, models
    or knowledge bases of all users are refused. A recording to transcribe and
    the speech synthesised for a text land in the home of the account of the
    request. A request without an administrator passes unchanged."""

    def __init__(self, app):
        self.app = app
        self.limit = int(os.environ.get(BODY_LIMIT) or DEFAULT_BODY_LIMIT)
        self.response_limit = int(os.environ.get(RESPONSE_LIMIT) or DEFAULT_RESPONSE_LIMIT)
        self.code = os.environ.get(ALLOW_ADMIN_CODE, "").lower() == "true"
        self.refused = {**REFUSED, **({} if self.code else CODE_REFUSED)}
        self.refused_routes = {} if self.code else CODE_REFUSED_ROUTES

    def refusal(self, method, path):
        """The text of the refusal of the route, or None for a route the guard does not refuse."""
        return self.refused.get((method, path)) or next(
            (text for (refused, prefix), text in REFUSED_BELOW.items() if method == refused and path.startswith(prefix)),
            None) or next(
            (text for (refused, pattern), text in self.refused_routes.items()
             if method == refused and pattern.fullmatch(path)), None)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        reindexing = REINDEX.set(self.reindex(scope))
        holding = Handed()
        handed = HANDED.set(holding)
        # upstream's token exchange is a sign-in with the claim `sub` of its user info
        exchange = scope.get("method") == "POST" and TOKEN_EXCHANGE.fullmatch(scope.get("path", ""))
        claims = CLAIMS.set({"sub": None, "exchange": True}) if exchange else None
        try:
            return await self.guarded(scope, receive, send)
        except TooLarge:
            return await self.answer(scope, receive, send, 413,
                                     f"The body of this request is larger than {BODY_LIMIT}={self.limit} bytes, "
                                     "the most Open WebUI reads to check the access of an administrator; send a "
                                     "smaller one, or ask the operator to raise the limit")
        finally:
            # released first, without waiting, so a failed, left or cancelled
            # request holds no file; the copy runs afterwards, and closing a
            # file copies as well
            released = holding.release()
            if claims is not None:
                CLAIMS.reset(claims)
            HANDED.reset(handed)
            REINDEX.reset(reindexing)
            for opened, entry in released:
                await asyncio.to_thread(opened.collect, entry)

    async def guarded(self, scope, receive, send):
        """An administrator, in any request to API_PREFIXES except that of the
        reindex, reaches upstream as a user of the role user, unless the route
        keeps him; then the checks of routed."""
        path, method = scope.get("path", ""), scope.get("method", "")
        refused = self.refusal(method, path)
        if refused:
            return await self.answer(scope, receive, send, 403, refused)
        user = None
        if not REINDEX.get() and path.startswith(API_PREFIXES):
            from starlette.requests import Request
            user = next((account for account in await self.accounts(Request(scope, receive))
                         if getattr(account, "role", None) == "admin"), None)
        if user is None:
            return await self.routed(scope, receive, send, None)
        demoted = not kept(method, path)
        demoting = DEMOTE.set(demoted)
        acting = ADMINISTRATOR.set(user.id)
        # the tools of a chat completion, of the MCP server of Open WebUI or of an
        # artifact read the account again; a route of get_admin_user resets it
        tools = ACTING.set(user.id if demoted else None)
        try:
            return await self.routed(scope, receive, send, user)
        finally:
            ACTING.reset(tools)
            ADMINISTRATOR.reset(acting)
            DEMOTE.reset(demoting)

    async def evicting(self, scope, receive, send, kind, resource_id):
        """Upstream's change of who may open a canvas or an artifact; afterwards
        every administrator without access to it leaves its room, as upstream
        lets every user without access leave it."""
        status = []

        async def sending(message):
            if message["type"] == "http.response.start":
                status.append(message.get("status"))
            await send(message)
        await self.app(scope, receive, sending)
        if status and status[0] == 200:
            try:
                await evict_from_room(kind, resource_id)
            except Exception:  # the answer is sent; the administrator keeps the room until he leaves it
                log.exception("the administrators without access did not leave the room of %s %s", kind, resource_id)

    async def undemoted(self, scope, receive, send):
        """Upstream's application with the administrator as administrator: his own content."""
        keeping = DEMOTE.set(False)
        try:
            return await self.app(scope, receive, send)
        finally:
            DEMOTE.reset(keeping)

    async def routed(self, scope, receive, send, user):
        """The checks of the routes: the recordings and the speech in the home of
        the account, the settings without the client secrets, and for the
        administrator user the content of other users by its id."""
        path, method = scope.get("path", ""), scope.get("method", "")
        if method == "POST" and (path == TRANSCRIPTIONS or path in SPEECH):
            return await self.staged(scope, receive, send)
        if method == "GET" and (path in (CONFIG_EXPORT, OAUTH_CONFIG) or path.startswith(CONFIG_NAMESPACE)):
            return await self.without_secrets(scope, receive, send)
        eviction = EVICTIONS.match(path) if method == "POST" else None
        if eviction:
            return await self.evicting(scope, receive, send, eviction.group("kind"), eviction.group("id"))
        if user is None:
            return await self.app(scope, receive, send)
        file_id = file_of(path)
        knowledge = knowledge_of(path)
        resource = resource_of(method, path)
        model_id = model_of(method, path, scope.get("query_string", b"").decode("latin-1"))
        identity = IDENTITY_ROUTES.match(path)
        chat = method == "POST" and path in CHAT_COMPLETIONS
        bodies = method == "POST" and path in QUERY_ROUTES | CONFIG_FILES | {BATCH, RETRIEVAL_DELETE, MODEL_IMPORT}
        from open_webui.constants import ERROR_MESSAGES
        access = "read" if method in ("GET", "HEAD") else "write"
        if identity:
            own = identity.group("id") == user.id
            if identity.group("rest") != "update":
                if own:
                    return await self.app(scope, receive, send)
                return await self.answer(scope, receive, send, 403, IDENTITY_REFUSED)
            body = await self.body(scope, receive)
            if body is None:
                return
            receive = self.replay(body, receive)
            if await self.changes_email(identity.group("id"), body):
                return await self.answer(scope, receive, send, 403, EMAIL_REFUSED)
            if not own and field_of(body, "password"):
                return await self.answer(scope, receive, send, 403, IDENTITY_REFUSED)
            return await self.rewritten(scope, receive, send, lambda answer: without_settings_of_others(answer, user.id))
        preview = USER_PREVIEW.fullmatch(path) if method == "GET" else None
        if preview and preview.group("id") != user.id:
            return await self.answer(scope, receive, send, 403, PREVIEW_REFUSED)
        if method == "GET" and path == TEAMS:
            from open_webui.models.teams import Teams
            own = set(await Teams.get_team_ids_by_member_id(user.id))
            return await self.rewritten(scope, receive, send, lambda answer: teams_of(answer, own))
        if user_answer(method, path):
            return await self.rewritten(scope, receive, send, lambda answer: without_settings_of_others(answer, user.id))
        if method == "GET" and path == MODEL_RECORDS:
            return await self.rewritten(scope, receive, send, lambda answer: own_or_configured(answer, user.id))
        if model_id is not None:
            if not model_id:
                body = await self.body(scope, receive)
                if body is None:
                    return
                receive = self.replay(body, receive)
                model_id = field_of(body, "id")
            found = await self.model(model_id) if isinstance(model_id, str) and model_id else None
            if found is None or not getattr(found, "base_model_id", None) or found.user_id == user.id:
                return await self.undemoted(scope, receive, send)
            if not await self.granted("models", user, found, access):
                return await self.answer(scope, receive, send, 404, ERROR_MESSAGES.NOT_FOUND)
            return await self.app(scope, receive, send)
        if resource:
            kind, resource_id = resource
            found = await self.resource(kind, resource_id) if resource_id else None
            if found is not None and found.user_id == user.id:
                return await self.undemoted(scope, receive, send)
            if found is not None and not await self.granted(kind, user, found):
                return await self.answer(scope, receive, send, 404, ERROR_MESSAGES.NOT_FOUND)
            return await self.app(scope, receive, send)
        if chat:
            body = await self.body(scope, receive)
            if body is None:
                return
            receive = self.replay(body, receive)
            if not await self.reaches_chat(user, body):
                return await self.answer(scope, receive, send, 404, ERROR_MESSAGES.NOT_FOUND)
            return await self.app(scope, receive, send)
        if file_id:
            if await self.reaches(user, file_id, access):
                return await self.app(scope, receive, send)
            return await self.answer(scope, receive, send, 404, ERROR_MESSAGES.NOT_FOUND)
        if knowledge:
            knowledge_id, rest = knowledge
            found = await self.knowledge_base(knowledge_id)
            if not await self.reaches_knowledge(user, found, knowledge_id, access):
                return await self.answer(scope, receive, send, 403, ERROR_MESSAGES.ACCESS_PROHIBITED)
            if method == "POST" and rest in KNOWLEDGE_FILE_ADDS:
                body = await self.body(scope, receive)
                if body is None:
                    return
                receive = self.replay(body, receive)
                for added in file_ids_of(body):
                    if not await self.reaches(user, added, "read"):
                        return await self.answer(scope, receive, send, 403, ERROR_MESSAGES.ACCESS_PROHIBITED)
            acting = ACTOR.set(user)
            try:
                if found is not None and found.user_id == user.id:
                    return await self.undemoted(scope, receive, send)
                return await self.app(scope, receive, send)
            finally:
                ACTOR.reset(acting)
        if method == "GET" and (path == LEADERBOARD or MODEL_OVERVIEW.fullmatch(path)):
            own = OWN.set(user.id)
            try:
                return await self.app(scope, receive, send)
            finally:
                OWN.reset(own)
        webhook = WEBHOOK.fullmatch(path) if method == "PUT" else None
        if webhook or method == "POST" and path == WEBHOOKS:
            body = await self.body(scope, receive)
            if body is None:
                return
            receive = self.replay(body, receive)
            if not await self.own_webhook(body, user.id, webhook.group("id") if webhook else None):
                return await self.answer(scope, receive, send, 403, WEBHOOK_REFUSED)
            return await self.app(scope, receive, send)
        if not bodies:
            return await self.app(scope, receive, send)
        body = await self.body(scope, receive)
        if body is None:
            return
        receive = self.replay(body, receive)
        if path in CONFIG_FILES:
            for file_id in setting_file_ids(body):
                if not await self.owns(user, file_id):
                    return await self.answer(scope, receive, send, 403, FILE_URL_REFUSED)
            if path == CONFIG_IMPORT and not self.code and local_machines(body):
                return await self.answer(scope, receive, send, 403, LOCAL_MACHINE_REFUSED)
            if path != CONFIG_IMPORT:
                return await self.app(scope, receive, send)
        if path == MODEL_IMPORT:
            for model_id in models_of(body):
                found = await self.model(model_id)
                if found is not None and getattr(found, "base_model_id", None) and found.user_id != user.id \
                        and not await self.granted("models", user, found, "write"):
                    return await self.answer(scope, receive, send, 403, ERROR_MESSAGES.ACCESS_PROHIBITED)
            return await self.app(scope, receive, send)
        if path == BATCH:
            for file_id in batch_file_ids_of(body):
                if not await self.owns(user, file_id):
                    return await self.answer(scope, receive, send, 403, ERROR_MESSAGES.ACCESS_PROHIBITED)
            return await self.app(scope, receive, send)
        if path == CONFIG_IMPORT:
            if not own_webhooks(field_of(body, "config"), user.id):
                return await self.answer(scope, receive, send, 403, WEBHOOK_REFUSED)
            for prefix, refusal in (("oauth", REFUSED[("POST", OAUTH_CONFIG)]), ("ldap", LDAP_REFUSED)):
                if any(key == prefix or key.startswith(prefix + ".") for key in config_keys_of(body)):
                    return await self.answer(scope, receive, send, 403, refusal)
            # upstream answers an import with the whole configuration
            return await self.without_secrets(scope, receive, send)
        if path == RETRIEVAL_DELETE:
            name = field_of(body, "collection_name")
            if not isinstance(name, str) or not await self.reaches_collections(user, [name], "write"):
                return await self.answer(scope, receive, send, 403, ERROR_MESSAGES.ACCESS_PROHIBITED)
            return await self.app(scope, receive, send)
        names = collections_of(body)
        if names and not await self.reaches_collections(user, names):
            return await self.answer(scope, receive, send, 403, ERROR_MESSAGES.ACCESS_PROHIBITED)
        return await self.app(scope, receive, send)

    @staticmethod
    def header(scope, name):
        """The value of a header of the request, or None."""
        wanted = name.lower().encode("latin-1")
        return next((value.decode("latin-1") for key, value in scope.get("headers") or [] if key.lower() == wanted),
                    None)

    @classmethod
    def reindex(cls, scope):
        """Whether the Bearer token of the request carries the claim `start.py --reindex`
        signs, with the secret key of the server."""
        token = bearer_of(cls.header(scope, "Authorization"))
        if not token:
            return False
        from open_webui.utils.auth import decode_token
        claims = decode_token(token)
        return isinstance(claims, dict) and claims.get(REINDEX_CLAIM) is True

    @staticmethod
    def tokens(request):
        """The tokens of a request in the order upstream reads them, each with
        whether it came from the cookie: the Bearer token, the cookie `token`
        and the token upstream's middleware takes from the header x-api-key.
        Upstream accepts a token of a browser session only from the cookie when
        ENABLE_BEARER_SESSIONS is false (`get_current_user` of utils/auth.py)."""
        state = getattr(request.state, "token", None)
        return [(token, cookie) for token, cookie in ((bearer_of(request.headers.get("Authorization")), False),
                                                      (request.cookies.get("token"), True),
                                                      (getattr(state, "credentials", None), False)) if token]

    @staticmethod
    async def resolve(token, cookie):
        """The account of a token as upstream resolves it, or None."""
        from open_webui.models.users import Users
        from open_webui.utils.auth import get_verified_user_by_token
        from fastapi import HTTPException
        try:
            if token.startswith("sk-"):
                return await Users.get_user_by_api_key(token)
            return await get_verified_user_by_token(token, via_cookie=cookie)
        except HTTPException as error:
            if error.status_code >= 500:
                raise
            return None

    async def accounts(self, request):
        """Every account the request names, each as upstream resolves it: the
        machine of its tunnel and every token of `tokens`. Upstream acts for the
        first of them; the guard checks every administrator among them."""
        from open_webui.models.users import Users
        found = []
        tunnel = getattr(request.state, "tunnel", None)
        if tunnel:
            found.append(await Users.get_user_by_id(tunnel.get("user_id")))
        for token, cookie in self.tokens(request):
            found.append(await self.resolve(token, cookie))
        return [account for account in found if account is not None]

    async def acting(self, request):
        """The account upstream acts for: the machine of the tunnel, else the first
        token; None when that token names no account."""
        from open_webui.models.users import Users
        tunnel = getattr(request.state, "tunnel", None)
        if tunnel:
            return await Users.get_user_by_id(tunnel.get("user_id"))
        tokens = self.tokens(request)
        return await self.resolve(*tokens[0]) if tokens else None

    @staticmethod
    async def changes_email(user_id, body):
        """Whether an update of the account sets another e-mail address; the form
        of the administration sends the unchanged address with every change of
        the name or the role."""
        from open_webui.models.users import Users
        email = field_of(body, "email")
        if email is None:
            return False
        account = await Users.get_user_by_id(user_id)
        current = getattr(account, "email", None)
        return not (isinstance(email, str) and isinstance(current, str) and email.lower() == current.lower())

    @staticmethod
    async def own_webhook(body, own, webhook_id):
        """Whether a new webhook, or the change of webhook_id, leaves it with targets
        of own alone: the targets of the body, or for a change without targets
        those the webhook has. A body upstream refuses as no form passes on."""
        try:
            form = json.loads(body or b"null")
        except ValueError:
            return True
        if not isinstance(form, dict):
            return True
        if "targets" in form:
            return own_targets(form["targets"], own)
        if webhook_id is None:
            return False
        from open_webui.events import get_event_webhooks
        existing = next((webhook for webhook in await get_event_webhooks() if webhook.get("id") == webhook_id), None)
        return existing is None or own_targets(existing.get("targets"), own)

    @staticmethod
    async def resource(kind, resource_id):
        """The note, folder, channel, prompt or evaluation of the id, or None."""
        if kind == "notes":
            from open_webui.models.notes import Notes
            return await Notes.get_note_by_id(resource_id)
        if kind == "folders":
            from open_webui.models.folders import Folders
            return await Folders.get_folder_by_id(resource_id)
        if kind == "prompts":
            from open_webui.models.prompts import Prompts
            return await Prompts.get_prompt_by_id(resource_id)
        if kind == "feedback":
            from open_webui.models.feedbacks import Feedbacks
            return await Feedbacks.get_feedback_by_id(resource_id)
        if kind == "calendars":
            from open_webui.models.calendar import Calendars
            return await Calendars.get_calendar_by_id(resource_id)
        from open_webui.models.channels import Channels
        return await Channels.get_channel_by_id(resource_id)

    @staticmethod
    async def granted(kind, user, found, permission="read"):
        """Whether the owner gave the user access to his note, folder, channel,
        prompt, calendar or model: a grant, the folder of the note, or the
        membership of a group or direct message channel, as upstream checks it for
        a user of the role user. An evaluation is its author's alone."""
        if kind == "feedback":
            return False
        if kind in ("prompts", "calendars", "models"):
            from open_webui.models.access_grants import AccessGrants
            return await AccessGrants.has_access(user_id=user.id, resource_type=kind.removesuffix("s"),
                                                 resource_id=found.id, permission=permission)
        if kind == "notes":
            from open_webui.utils.access_control.notes import has_note_access
            return await has_note_access(user.id, found, permission)
        if kind == "folders":
            from open_webui.utils.access_control.folders import has_folder_access
            return await has_folder_access(user.id, found, permission, None)
        if getattr(found, "type", None) in ("group", "dm"):
            from open_webui.models.channels import Channels
            return await Channels.is_user_channel_member(found.id, user.id)
        from open_webui.routers.channels import channel_has_access
        return await channel_has_access(user.id, found, permission)

    async def reaches_chat(self, user, body):
        """Whether the folders and the channel a chat completion names are the
        user's or granted to him: the folder of the request, the folder of the
        saved chat, and the channel a chat id `channel:<id>` writes into."""
        folder_id, chat_id = chat_of(body)
        folders = [folder_id] if folder_id else []
        if chat_id and chat_id.startswith("channel:"):
            channel = await self.resource("channels", chat_id.removeprefix("channel:"))
            if channel is not None and channel.user_id != user.id and \
                    not await self.granted("channels", user, channel, "write"):
                return False
        elif chat_id:
            from open_webui.models.chats import Chats
            saved = await Chats.get_chat_folder_id(chat_id, user.id)
            if saved:
                folders.append(saved)
        for folder_id in folders:
            folder = await self.resource("folders", folder_id)
            if folder is not None and folder.user_id != user.id and not await self.granted("folders", user, folder):
                return False
        return True

    @staticmethod
    async def owns(user, file_id):
        from open_webui.models.files import Files
        owner = (await Files.get_owner_ids_by_file_ids([file_id])).get(file_id)
        return owner is None or owner == user.id

    @staticmethod
    async def reaches(user, file_id, access):
        from open_webui.models.files import Files
        from open_webui.utils.access_control.files import has_access_to_file
        owner = (await Files.get_owner_ids_by_file_ids([file_id])).get(file_id)
        return owner is None or owner == user.id or await has_access_to_file(file_id, access, user)

    @staticmethod
    async def knowledge_base(knowledge_id):
        """The knowledge base of the id, or None."""
        from open_webui.models.knowledge import Knowledges
        return await Knowledges.get_knowledge_by_id(id=knowledge_id)

    @staticmethod
    async def model(model_id):
        """The record of the model of the id, or None for a model of a connection without one."""
        from open_webui.models.models import Models
        return await Models.get_model_by_id(model_id)

    @staticmethod
    async def reaches_knowledge(user, knowledge, knowledge_id, access):
        from open_webui.models.access_grants import AccessGrants
        return (knowledge is None or knowledge.user_id == user.id
                or await AccessGrants.has_access(user_id=user.id, resource_type="knowledge",
                                                 resource_id=knowledge_id, permission=access))

    @staticmethod
    async def reaches_collections(user, names, access="read"):
        from open_webui.retrieval.utils import has_access_to_collection
        for name in names:
            if not await has_access_to_collection(name, user, access):
                return False
        return True

    async def body(self, scope, receive):
        """The whole body of the request, at most self.limit bytes, or None when the client left."""
        length = self.header(scope, "Content-Length")
        if length and length.isdigit() and int(length) > self.limit:
            raise TooLarge()
        chunks, size, more = [], 0, True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.limit:
                raise TooLarge()
            chunks.append(chunk)
            more = message.get("more_body", False)
        return b"".join(chunks)

    @staticmethod
    def replay(body, receive):
        delivered = False

        async def again():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()
        return again

    async def holding(self, scope, receive):
        """The messages of upstream's answer, held back from the client; None
        when its body is larger than `OPEN_WEBUI_HOMES_RESPONSE_LIMIT`, whose
        rest upstream sends into nothing."""
        messages = []
        size = 0

        async def held(message):
            nonlocal messages, size
            size += len(message.get("body", b""))
            if size > self.response_limit:
                messages = None
            elif messages is not None:
                messages.append(message)
        await self.app(scope, receive, held)
        return messages

    async def too_large(self, scope, receive, send):
        await self.answer(scope, receive, send, 502,
                          f"The answer of this request is larger than {RESPONSE_LIMIT}={self.response_limit} bytes, "
                          "the most Open WebUI holds back to remove what it must not send or to keep a file in the "
                          "home first; ask the operator to raise the limit")

    async def staged(self, scope, receive, send):
        """A recording or a speech: upstream writes into the staging of the
        request, and its answer reaches the client only once the files are in
        the home; when one cannot be kept, the client gets 500 with the cause.
        A request that fails, is left or cancelled keeps nothing."""
        from starlette.requests import Request
        speaking = SPEAKER.set(await self.acting(Request(scope, receive)))
        staged = STAGED.set([])
        try:
            messages = await self.holding(scope, receive)
            if messages is None:
                return await self.too_large(scope, receive, send)
            try:
                for staging in STAGED.get():
                    await asyncio.to_thread(staging.keep)
            except Refused as refusal:
                log.warning("%s", refusal.strerror)
                return await self.answer(scope, receive, send, 500, refusal.strerror)
            for message in messages:
                await send(message)
        finally:
            for staging in STAGED.get():
                staging.discard()
            STAGED.reset(staged)
            SPEAKER.reset(speaking)

    async def without_secrets(self, scope, receive, send):
        """Upstream's answer with the stored settings or the form of the
        sign-in, without the client secrets of the sign-in; the client secret
        stays in the file of the operator and in the database."""
        return await self.rewritten(scope, receive, send, without_client_secrets)

    async def rewritten(self, scope, receive, send, change):
        """Upstream's answer, a JSON body as change returns it, with its new
        Content-Length; an answer that is no JSON passes as it is."""
        messages = await self.holding(scope, receive)
        if messages is None:
            return await self.too_large(scope, receive, send)
        start = next((message for message in messages if message["type"] == "http.response.start"), None)
        if start is None:
            return
        body = b"".join(message.get("body", b"") for message in messages if message["type"] == "http.response.body")
        try:
            body = json.dumps(change(json.loads(body))).encode()
        except ValueError:
            pass
        headers = [(name, value) for name, value in start.get("headers", []) if name.lower() != b"content-length"]
        await send({**start, "headers": headers + [(b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body, "more_body": False})

    @staticmethod
    async def answer(scope, receive, send, status, detail):
        from starlette.responses import JSONResponse
        await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)


def uploading_for_owner(function, artifacts, owner_of):
    """Upstream's apply_operations or set_artifact_preview of the artifacts,
    which store the files and the picture of an artifact without tags: they land
    in the home of the owner of the artifact, whoever edits it, so its files
    stay in one home and its delete stays there."""
    signature = inspect.signature(function)

    @functools.wraps(function)
    async def wrapper(*args, **kwargs):
        owner = await owner_of(artifacts, signature.bind_partial(*args, **kwargs).arguments)
        uploading = UPLOADER.set(owner)
        try:
            return await function(*args, **kwargs)
        finally:
            UPLOADER.reset(uploading)
    wrapper.open_webui_homes_demoted = True
    return wrapper


async def operations_owner(artifacts, arguments):
    """The owner of the artifact apply_operations stores files for: the stored
    artifact, or the account that creates it."""
    found = await artifacts.get_artifact_by_id(arguments.get("artifact_id"))
    user = arguments.get("user")
    return found.user_id if found is not None else getattr(user, "id", None)


async def preview_owner(artifacts, arguments):
    """The owner of the artifact set_artifact_preview stores a picture for."""
    return getattr(arguments.get("artifact"), "user_id", None)


def artifact_page(function, artifacts, users, has_artifact_access, decode_token):
    """Upstream's get_artifact_page, which serves the page of an artifact to any
    administrator whose token names it: an administrator reaches the page of
    another user's artifact only with access to it, as a user does."""
    from fastapi import HTTPException

    @functools.wraps(function)
    async def wrapper(token, path):
        data = decode_token(token)
        if isinstance(data, dict) and data.get("typ") == "artifact_view":
            user = await users.get_user_by_id(data.get("user"))
            artifact = await artifacts.get_artifact_by_id(data.get("artifact"))
            if getattr(user, "role", None) == "admin" and artifact is not None and artifact.user_id != user.id \
                    and not await has_artifact_access(user.id, artifact, "read"):
                raise HTTPException(404, "Not found")
        return await function(token, path)
    wrapper.open_webui_homes_demoted = True
    return wrapper


def refused_local_host(upstream, machine_error):
    """upstream's LocalHost, which runs the scripts of a machine on the host of
    Open WebUI: without ALLOW_ADMIN_CODE every use answers machine_error, which
    upstream's routes of the machines answer with its text, whatever stored
    setting names a machine there."""
    class RefusedLocalHost(upstream):
        def __init__(self, *arguments, **keywords):
            raise machine_error(LOCAL_MACHINE_REFUSED)
    RefusedLocalHost.__name__ = RefusedLocalHost.__qualname__ = upstream.__name__
    RefusedLocalHost.open_webui_homes_demoted = True
    return RefusedLocalHost


# the filters of a pipelines server: upstream sends every one whose pipelines
# name the model, or every model with ['*'], the whole chat with the id, the
# e-mail address, the name and the role of the user
PIPELINE_FILTERS = ("process_pipeline_inlet_filter", "process_pipeline_outlet_filter")
PIPELINE_FILTER_PARAMETERS = ["request", "payload", "user", "models"]


def without_pipeline_filters(function, name):
    """upstream's process_pipeline_inlet_filter or process_pipeline_outlet_filter,
    named name in open_webui.routers.pipelines: without ALLOW_ADMIN_CODE the
    payload passes unchanged and no filter of a pipelines server receives the chat."""
    if not inspect.iscoroutinefunction(function) \
            or list(inspect.signature(function).parameters) != PIPELINE_FILTER_PARAMETERS:
        raise SystemExit(f"start: open_webui.routers.pipelines.{name} is no coroutine that takes "
                         f"{', '.join(PIPELINE_FILTER_PARAMETERS)}; a filter of a pipelines server would receive "
                         "the chats of every user")

    @functools.wraps(function)
    async def passed(request, payload, user, models):
        return payload
    passed.open_webui_homes_demoted = True
    return passed


def own_events_only(function, user_ids_of, users):
    """upstream's event_webhook_matches, which sends a webhook without targets
    every event and one with a group the events of its members: also for a
    webhook stored before the homes, the webhook of WEBHOOK_URL among them, an
    event reaches only a webhook whose targets name accounts of administrators
    alone, and only when every user the event concerns is one of them; a webhook
    with the targets [] keeps upstream's events that concern no user."""
    if not inspect.iscoroutinefunction(function):
        raise SystemExit(f"start: {function.__module__}.{function.__qualname__} is no coroutine; a webhook stored "
                         "without targets would receive the events of every user")

    @functools.wraps(function)
    async def matches(webhook, event, *arguments, **keywords):
        targets = webhook.get("targets") if isinstance(webhook, dict) else None
        if not isinstance(targets, list):
            return False
        if targets:
            if not all(isinstance(target, dict) and target.get("type") == "user" for target in targets):
                return False
            named = {str(target.get("id")) for target in targets}
            concerned = user_ids_of(event)
            if not concerned or not concerned <= named:
                return False
            # the accounts as they are stored, whoever the event acts for
            demoting = DEMOTE.set(False)
            try:
                accounts = [await users.get_user_by_id(user_id) for user_id in named]
            finally:
                DEMOTE.reset(demoting)
            if not all(getattr(account, "role", None) == "admin" for account in accounts):
                return False
        return await function(webhook, event, *arguments, **keywords)
    matches.open_webui_homes_demoted = True
    return matches


def webhook_creator_as_user(function):
    """upstream's get_verified_user_by_id of routers/channels.py. The route of a
    webhook, which takes no account, reads its creator with it and lets the
    webhook post while he is a manager of the channel or an administrator: an
    administrator's webhook posts only while he is a manager, as a user's does.
    He keeps his permissions through ADMINISTRATOR, so the switch of the channels
    for users does not stop his webhook. The other callers in that module read
    the account of the request itself and test only whether it exists."""
    if not inspect.iscoroutinefunction(function) or "user_id" not in inspect.signature(function).parameters:
        raise SystemExit(f"start: {function.__module__}.{function.__qualname__} is no coroutine that takes the "
                         "user_id; the webhook of an administrator would post into a channel he no longer manages")

    @functools.wraps(function)
    async def creator(*arguments, **keywords):
        account = await function(*arguments, **keywords)
        if getattr(account, "role", None) != "admin":
            return account
        if ADMINISTRATOR.get() is None:
            ADMINISTRATOR.set(account.id)
        return as_user(account)
    creator.open_webui_homes_demoted = True
    return creator


def no_instance_of_others(function):
    """upstream's has_machine_write_access, which lets whoever may change a machine
    of Admin Panel, Settings, Machines reach the Open Terminal instance another
    user runs there, named by the header x-machine-user-id, by the instance of a
    websocket or by the chat of the other user: always false, so each user
    reaches his own instance and the instance of a chat shared with him for writing."""
    if not inspect.iscoroutinefunction(function):
        raise SystemExit(f"start: {function.__module__}.{function.__qualname__} is no coroutine; a user who may "
                         "change a machine would reach the Open Terminal instances of other users")

    @functools.wraps(function)
    async def refused(*arguments, **keywords):
        return False
    refused.open_webui_homes_demoted = True
    return refused


# the file a document reader of Datalab Marker reads in this thread, and the
# private folder its text goes to when the file lies neither in a home nor in
# upstream's upload directory
MARKED = contextvars.ContextVar("open_webui_homes_marked", default=None)


class MarkerOutput(os.PathLike):
    """UPLOAD_DIR of the reader of Datalab Marker, which writes the text it got
    to UPLOAD_DIR/marker_output/<name>: for a file of a home, the folder of
    links `Opened` handed it, which `Opened` copies into the home of the file;
    for a file of upstream's upload directory that directory; for any other
    file, a temporary file of upstream among them, a private folder that is
    removed after the read, so its text reaches no folder that other users'
    files share."""

    def __init__(self, opened, uploads):
        self.opened, self.uploads = opened, uploads

    def __fspath__(self):
        source, aside = MARKED.get() or (None, None)
        return (self.opened.folder_of(source) if source else None) or aside or os.fspath(self.uploads)

    def aside(self, source):
        """A private folder for the text of the file source, or None where the
        file lies in a home handed out or in upstream's upload directory."""
        if not source or self.opened.folder_of(source) or below(os.path.abspath(source), os.fspath(self.uploads)):
            return None
        return private_folder("staging-")


def marking(load, output):
    """`DatalabMarkerLoader.load`, which names its file to the `MarkerOutput`
    output while it reads it; the private folder of its text is removed afterwards."""
    @functools.wraps(load)
    def wrapper(self, *arguments, **keywords):
        source = getattr(self, "file_path", None)
        aside = output.aside(source)
        marked = MARKED.set((source, aside))
        try:
            return load(self, *arguments, **keywords)
        finally:
            MARKED.reset(marked)
            if aside:
                shutil.rmtree(aside, ignore_errors=True)
    return wrapper


def install(environment, legacy):
    """Upstream's storage replaced by the homes, before any module of Open WebUI imports it."""
    import open_webui.storage.provider as provider
    upstream = provider.Storage
    provider.Storage = storage_provider(Homes(environment[HOMES], environment.get(SUBDIRECTORY, DEFAULT_SUBDIRECTORY),
                                              legacy, names_from_database, owners_from_database))
    return upstream


# the modules `guard` reads beside those of DEMOTED, PROMOTED, PERMISSIONS and
# MODELS_WITHOUT_RECORD; open_webui_homes_app loads them all
# the module whose LocalHost runs the scripts of a machine, Open Terminal among
# them, on the host of Open WebUI
LOCAL_HOST = "open_webui.utils.machines.local"
GUARDED_MODULES = ("open_webui.routers.files", "open_webui.routers.knowledge", "open_webui.routers.audio",
                   "open_webui.routers.openai", "open_webui.routers.notes", "open_webui.socket.main",
                   "open_webui.utils.auth", "open_webui.models.users", "open_webui.retrieval.loaders.datalab_marker",
                   "open_webui.utils.artifacts", "open_webui.utils.access_control.artifacts",
                   "open_webui.models.chats", "open_webui.models.feedbacks", "open_webui.models.chat_messages",
                   "open_webui.events", "open_webui.models.teams", "open_webui.routers.pipelines",
                   "open_webui.routers.channels", "open_webui.models.auths", "open_webui.utils.oauth", LOCAL_HOST,
                   *sorted({module for module, *_ in PROMOTED + PERMISSIONS + MODELS_WITHOUT_RECORD + BACKGROUND}))
# the functions of upstream's artifacts the guard wraps, and the records they read
ARTIFACT_NAMES = ("apply_operations", "set_artifact_preview", "get_artifact_page", "Artifacts")
SOCKET_NAMES = ("get_verified_user_by_token", "get_item_access", "ItemAccess", "refresh_access", "join_room",
                "get_session_pool_batches", "leave_room_for_users")


def guard(app, upstream, modules):
    """The guard inside upstream's middleware, after every module took the storage of the
    homes; upstream's delete of the files of a knowledge base that keeps the files of
    others; the functions of DEMOTED, which treat an administrator as a user, and
    those of PROMOTED, PERMISSIONS and MODELS_WITHOUT_RECORD, which give him what he
    configures and his permissions; every route of get_verified_user, the
    events of the Socket.IO server and the runs in the background, which treat
    him as a user where the content is not his, also where they read his
    account again; the binding of an account to the subject of a provider,
    which keeps a subject once stored unless the claim `sub` of the sign-in is
    that subject, and keeps the claim `sub` of the sign-in with the account,
    which a later sign-in under the same subject must carry; the files of an artifact in the home of
    its owner and its page for those with access; the recordings of the
    transcription route and the speech of the speech route in the home of the
    account; the Open Terminal instances of other users, which nobody reaches
    through a machine he may change; the leaderboard and the overview of a
    model with the tags of the administrator's own alone; the webhooks,
    which receive the events of their administrators alone unless
    OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS is true; and the filters of a
    pipelines server, which receive no chat unless
    OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE is true. Every check that stops
    the start runs before the first change."""
    from starlette.middleware import Middleware
    early = sorted(name for name, module in modules.items() if held(module, "Storage") is upstream)
    if early:
        raise SystemExit(f"start: {', '.join(early)} took upstream's storage before the homes replaced it; "
                         "the files would not reach the homes")
    knowledge = modules.get("open_webui.routers.knowledge")
    if not callable(getattr(knowledge, "delete_file_resource", None)):
        raise SystemExit("start: open_webui.routers.knowledge has no delete_file_resource; an administrator could "
                         "delete the files of other users through a knowledge base")
    homes = getattr(getattr(modules.get("open_webui.routers.files"), "Storage", None), "homes", None)
    if homes is None:
        raise SystemExit("start: open_webui.routers.files has no storage of the homes; the recordings would not "
                         "reach the homes")
    audio = required(modules, "open_webui.routers.audio", "CACHE_DIR", "SPEECH_CACHE_DIR")
    marker = required(modules, "open_webui.retrieval.loaders.datalab_marker", "UPLOAD_DIR", "DatalabMarkerLoader")
    artifacts = required(modules, "open_webui.utils.artifacts", *ARTIFACT_NAMES)
    artifact_access = required(modules, "open_webui.utils.access_control.artifacts", "has_artifact_access")
    for name in ARTIFACT_NAMES[:3]:
        if not inspect.iscoroutinefunction(getattr(artifacts, name)):
            raise SystemExit(f"start: open_webui.utils.artifacts.{name} is no coroutine; the files of an artifact "
                             "would not reach the home of its owner, or an administrator would open the page of "
                             "another user's artifact")
    if not callable(getattr(marker.DatalabMarkerLoader, "load", None)):
        raise SystemExit("start: open_webui.retrieval.loaders.datalab_marker.DatalabMarkerLoader has no load; the "
                         "text Datalab Marker reads would not reach the home of its file")
    openai = required(modules, "open_webui.routers.openai", "CACHE_DIR")
    auth = required(modules, "open_webui.utils.auth", "get_verified_user", "get_admin_user", "get_current_user",
                    "decode_token", "get_verified_user_by_token")
    local = required(modules, LOCAL_HOST, "LocalHost", "MachineError")
    machines = required(modules, "open_webui.utils.machines", "has_machine_write_access")
    feedbacks = required(modules, "open_webui.models.feedbacks", "Feedbacks").Feedbacks
    messages = required(modules, "open_webui.models.chat_messages", "ChatMessages").ChatMessages
    chats = required(modules, "open_webui.models.chats", "Chats").Chats
    for owner, name in ((feedbacks, "get_feedbacks_for_leaderboard"), (feedbacks, "get_all_feedback_ids"),
                        (messages, "get_chat_ids_by_model_id"), (chats, "get_owner_ids_by_chat_ids")):
        if not inspect.iscoroutinefunction(getattr(owner, name, None)):
            raise SystemExit(f"start: {type(owner).__name__}.{name} is no coroutine; the leaderboard and the "
                             "overview of a model would show the administrator the tags of other users")
    events = required(modules, "open_webui.events", "event_webhook_matches", "event_user_ids")
    access = os.environ.get(ALLOW_ADMIN_ACCESS, "").lower() == "true"
    channels = required(modules, "open_webui.routers.channels", "get_verified_user_by_id", "post_webhook_message")
    creator = None if access or getattr(channels.get_verified_user_by_id, "open_webui_homes_demoted", False) \
        else webhook_creator_as_user(channels.get_verified_user_by_id)
    code = os.environ.get(ALLOW_ADMIN_CODE, "").lower() == "true"
    pipelines = required(modules, "open_webui.routers.pipelines", *PIPELINE_FILTERS)
    filters = [] if code else [
        (function, without_pipeline_filters(function, name))
        for name, function in ((name, getattr(pipelines, name)) for name in PIPELINE_FILTERS)
        if not getattr(function, "open_webui_homes_demoted", False)]
    teams = required(modules, "open_webui.models.teams", "Teams").Teams
    if not inspect.iscoroutinefunction(getattr(teams, "get_team_ids_by_member_id", None)):
        raise SystemExit("start: Teams.get_team_ids_by_member_id is no coroutine; the administrator would list the "
                         "teams of other users")
    socket = required(modules, "open_webui.socket.main", *SOCKET_NAMES)
    if not inspect.iscoroutinefunction(socket.get_item_access) \
            or list(inspect.signature(socket.get_item_access).parameters) != ["room"]:
        raise SystemExit("start: open_webui.socket.main.get_item_access is no coroutine that takes the room; an "
                         "administrator would keep the rooms of a note, a canvas or an artifact of another user")
    # readable_as_user replaces can_read with _replace; without both, join_room
    # would fail, but refresh_access would no longer evict anybody
    item_access = getattr(socket, "ItemAccess", None)
    if "can_read" not in (getattr(item_access, "_fields", None) or ()) \
            or not callable(getattr(item_access, "_replace", None)):
        raise SystemExit("start: open_webui.socket.main.ItemAccess has no field can_read or no _replace; a user "
                         "whose access the owner took away would stay in the rooms of a note, a canvas or an "
                         "artifact")
    if "via_cookie" not in inspect.signature(auth.get_verified_user_by_token).parameters:
        raise SystemExit("start: open_webui.utils.auth.get_verified_user_by_token takes no via_cookie; the guard "
                         "would not resolve the account of a request as upstream does")
    users = required(modules, "open_webui.models.users", "Users").Users
    auths = getattr(modules.get("open_webui.models.auths"), "Auths", None)
    manager = getattr(modules.get("open_webui.utils.oauth"), "OAuthManager", None)
    if not all(callable(getattr(users, name, None)) for name in ("update_user_oauth_by_id", "get_user_by_id")):
        raise SystemExit("start: open_webui.models.users.Users has no update_user_oauth_by_id or get_user_by_id; "
                         "a sign-in could take over the account of another user")
    missing = [f"{label}.{name}" for label, owner, name in (
        ("open_webui.models.users.Users", users, "get_user_by_oauth_sub"),
        ("open_webui.models.auths.Auths", auths, "insert_new_auth"),
        ("open_webui.utils.oauth.OAuthManager", manager, "handle_callback"),
        ("open_webui.utils.oauth.OAuthManager", manager, "_get_oidc_token"))
        if not inspect.iscoroutinefunction(getattr(owner, name, None))]
    if missing:
        raise SystemExit(f"start: Open WebUI has no coroutine {', '.join(missing)}; a sign-in could take over the "
                         "account of another user")
    get_client = getattr(manager, "get_client", None)
    if not callable(get_client) or inspect.iscoroutinefunction(get_client):
        raise SystemExit("start: open_webui.utils.oauth.OAuthManager.get_client is no function that answers the "
                         "client; a token exchange could take over the account of another user")
    # Guard knows the token exchange by TOKEN_EXCHANGE alone, so every route of
    # upstream's function must have that path, and one at least must exist
    exchange = getattr(modules.get("open_webui.routers.auths"), "token_exchange", None)
    serving = [route for route in routes_of(app) if exchange is not None and exchange in (
        getattr(route, "endpoint", None), getattr(getattr(route, "dependant", None), "call", None))]
    elsewhere = sorted({f"{method} {route.path}" for route in serving
                        for method in getattr(route, "methods", None) or ("every method",)
                        if method != "HEAD" and (method != "POST" or not TOKEN_EXCHANGE.fullmatch(str(route.path)))})
    if elsewhere:
        raise SystemExit(f"start: the application serves open_webui.routers.auths.token_exchange at "
                         f"{', '.join(elsewhere)}, where the homes do not check the claim sub of a token exchange; a "
                         "new person with the user name of a deleted one could take over his account there")
    if not any("POST" in (getattr(route, "methods", None) or ()) for route in serving):
        raise SystemExit("start: the application has no route POST /api/v1/auths/oauth/{provider}/token/exchange of "
                         "open_webui.routers.auths.token_exchange; the homes would not check the claim sub of a token "
                         "exchange, and a new person with the user name of a deleted one could take over his account")
    if not inspect.iscoroutinefunction(users.get_user_by_id):
        raise SystemExit("start: open_webui.models.users.Users.get_user_by_id is no coroutine; a tool, an event or "
                         "a run in the background would read an administrator again with the role admin")
    if not hasattr(socket, "sio") or not callable(getattr(socket.sio, "get_session", None)) \
            or not isinstance(getattr(socket.sio, "handlers", None), dict):
        raise SystemExit("start: open_webui.socket.main has no Socket.IO server with handlers and sessions; an "
                         "event of an administrator would reach the content of other users")
    demote_routes(app, auth, install=False)
    replacements = demotions(modules) + promotions(modules) + background_runs(modules)
    replace_everywhere(modules, replacements)
    knowledge.delete_file_resource = keep_files_of_others(knowledge.delete_file_resource)
    users.update_user_oauth_by_id = keeping_subjects(users.update_user_oauth_by_id, users)
    if not getattr(users.get_user_by_oauth_sub, "open_webui_homes_demoted", False):
        users.get_user_by_oauth_sub = keeping_claims(users.get_user_by_oauth_sub)
    if not getattr(auths.insert_new_auth, "open_webui_homes_demoted", False):
        auths.insert_new_auth = creating_with_claim(auths.insert_new_auth)
    for name, wrapping in (("handle_callback", signing_in), ("_get_oidc_token", with_claims),
                           ("get_client", exchanging)):
        if not getattr(getattr(manager, name), "open_webui_homes_demoted", False):
            setattr(manager, name, wrapping(getattr(manager, name)))
    if not getattr(users.get_user_by_id, "open_webui_homes_demoted", False):
        users.get_user_by_id = demoting_lookup(users.get_user_by_id)
    audio.CACHE_DIR = Recordings(homes)
    audio.SPEECH_CACHE_DIR = Speeches(homes)
    openai.CACHE_DIR = SpeechCache(audio.SPEECH_CACHE_DIR)
    output = MarkerOutput(homes.opened, marker.UPLOAD_DIR)
    marker.UPLOAD_DIR = output
    marker.DatalabMarkerLoader.load = marking(marker.DatalabMarkerLoader.load, output)
    decode_token = auth.decode_token
    replace_everywhere(modules, [
        (artifacts.apply_operations, uploading_for_owner(artifacts.apply_operations, artifacts.Artifacts,
                                                         operations_owner)),
        (artifacts.set_artifact_preview, uploading_for_owner(artifacts.set_artifact_preview, artifacts.Artifacts,
                                                             preview_owner)),
        (artifacts.get_artifact_page, artifact_page(artifacts.get_artifact_page, artifacts.Artifacts, users,
                                                    artifact_access.has_artifact_access, decode_token)),
    ])
    socket.get_verified_user_by_token = as_user_by_token(socket.get_verified_user_by_token)
    if not getattr(socket.get_item_access, "open_webui_homes_demoted", False):
        replace_everywhere(modules, [(socket.get_item_access, readable_as_user(socket.get_item_access))])
    socket_events(socket.sio, users)
    if not code:
        local.LocalHost = refused_local_host(local.LocalHost, local.MachineError)
    replace_everywhere(modules, filters)
    if not getattr(machines.has_machine_write_access, "open_webui_homes_demoted", False):
        replace_everywhere(modules, [(machines.has_machine_write_access,
                                      no_instance_of_others(machines.has_machine_write_access))])
    if creator is not None:
        channels.get_verified_user_by_id = creator
    if not access and not getattr(events.event_webhook_matches, "open_webui_homes_demoted", False):
        replace_everywhere(modules, [(events.event_webhook_matches,
                                      own_events_only(events.event_webhook_matches, events.event_user_ids, users))])
    if not getattr(feedbacks.get_feedbacks_for_leaderboard, "open_webui_homes_demoted", False):
        feedbacks.get_feedbacks_for_leaderboard = own_tags(feedbacks.get_feedbacks_for_leaderboard, feedbacks)
    if not getattr(messages.get_chat_ids_by_model_id, "open_webui_homes_demoted", False):
        messages.get_chat_ids_by_model_id = own_chats(messages.get_chat_ids_by_model_id, chats)
    demote_routes(app, auth)
    app.user_middleware.append(Middleware(Guard))
    return app
