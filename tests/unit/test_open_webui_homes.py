"""bin/open_webui_homes.py: the settings of the homes, the files of a user in
his home without a link out of it, the files of the data directory, and the
storage of Open WebUI replaced before the application imports it, and the
guard of the routes that reach the files of other users."""
import asyncio
import collections
import copy
import errno
import importlib.util
import inspect
import io
import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[2] / "bin"
spec = importlib.util.spec_from_file_location("open_webui_homes", BIN / "open_webui_homes.py")
homes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(homes)

ALICE_FILE = "0f8fad5b-d9cb-469f-a165-70867728950e_harbour.md"
BOB_FILE = "7c9e6679-7425-40de-944b-e07fc1f90ae7_river.md"
# the claim `sub` of Authentik in its default form, the hashed user id
HASHED = "4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a"
OTHER_HASHED = "ef2d127de37b942baad06145e54b0c619a1f22327b2ebbcfbec78f5564afe39d"
# the fields of upstream's user and file models the guard reads
Account = collections.namedtuple("Account", "id role")
File = collections.namedtuple("File", "id user_id")


class Model:
    """The fields of upstream's pydantic UserModel the homes read, with its model_copy."""

    def __init__(self, id, role, email=None):
        self.id, self.role, self.email = id, role, email

    def model_copy(self, update):
        return Model(**{"id": self.id, "role": self.role, "email": self.email, **update})


class Records:
    """The column oauth of upstream's table user as homes.Records reads and
    replaces it, as text, written only while it still holds the text read; each
    function of interleave runs before one replace, as the write of another
    sign-in that comes between the read and the write. writes holds the account
    of each write."""

    def __init__(self, accounts):
        self.accounts, self.writes, self.interleave = accounts, [], []

    @staticmethod
    def text(account):
        return None if account.oauth is None else json.dumps(account.oauth, sort_keys=True)

    async def read(self, id):
        account = self.accounts.get(id)
        return (False, None) if account is None else (True, self.text(account))

    async def replace(self, id, text, oauth):
        if self.interleave:
            self.interleave.pop(0)()
        account = self.accounts[id]
        if self.text(account) != text:
            return False
        account.oauth = oauth
        self.writes.append(id)
        return True


def function_with(parameter, synchronous=False):
    """A function of upstream that takes the account in parameter and returns it."""
    namespace = {}
    exec(f"{'' if synchronous else 'async '}def target(request=None, {parameter}=None, db=None):\n"
         f"    '''Return the account.'''\n    return {parameter}\n", namespace)
    return namespace["target"]


class Directory(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = pathlib.Path(directory.name)


class Names(unittest.TestCase):
    def test_a_name_of_the_identity_provider_is_a_home(self):
        for name in ("alice", "Bob", "a.b", "x@y.z", "A1+b-c_d", "7"):
            self.assertTrue(homes.valid_name(name), name)

    def test_a_name_that_could_leave_the_homes_is_none(self):
        for name in ("", ".", "..", ".hidden", "-a", "_a", "a/b", "a b", "ä", "a\0b", None, 7):
            self.assertFalse(homes.valid_name(name), repr(name))

    def test_the_subdirectory_is_a_relative_path_of_names(self):
        self.assertTrue(homes.valid_subdirectory("ai/open-webui"))
        self.assertTrue(homes.valid_subdirectory("files"))
        for subdirectory in ("", "/ai", "ai/../x", "ai//x", "ai/.", "ai/", None):
            self.assertFalse(homes.valid_subdirectory(subdirectory), repr(subdirectory))


class Settings(Directory):
    def valid(self, **changes):
        environment = {homes.HOMES: str(self.path), "OAUTH_SUB_CLAIM": "preferred_username",
                       "ENABLE_PASSWORD_AUTH": "false"}
        environment.update(changes)
        return {name: value for name, value in environment.items() if value is not None}

    def test_without_the_homes_nothing_is_required(self):
        self.assertEqual(homes.problems({}), [])
        self.assertEqual(homes.problems({"STORAGE_PROVIDER": "s3"}), [])

    def test_the_settings_of_the_homes_start(self):
        self.assertEqual(homes.problems(self.valid()), [])
        self.assertEqual(homes.problems(self.valid(**{homes.SUBDIRECTORY: "files", "STORAGE_PROVIDER": "local"})), [])

    def test_a_path_that_is_not_absolute_stops_the_start(self):
        found = homes.problems(self.valid(**{homes.HOMES: "homes"}))
        self.assertEqual(len(found), 1)
        self.assertIn("OPEN_WEBUI_HOMES=homes is no absolute path", found[0])

    def test_homes_that_are_not_mounted_stop_the_start(self):
        missing = str(self.path / "absent")
        found = homes.problems(self.valid(**{homes.HOMES: missing}))
        self.assertEqual(found, [f"OPEN_WEBUI_HOMES={missing} is no directory in the container; mount the homes there"])

    def test_a_subdirectory_that_could_leave_the_home_stops_the_start(self):
        found = homes.problems(self.valid(**{homes.SUBDIRECTORY: "../ai"}))
        self.assertEqual(len(found), 1)
        self.assertIn("OPEN_WEBUI_HOME_SUBDIR=../ai", found[0])
        self.assertIn("ai/open-webui by default", found[0])

    def test_a_storage_outside_the_homes_stops_the_start(self):
        found = homes.problems(self.valid(STORAGE_PROVIDER="s3"))
        self.assertEqual(len(found), 1)
        self.assertIn("STORAGE_PROVIDER=s3 keeps the files outside the homes", found[0])

    def test_without_the_claim_of_the_name_the_start_stops_and_names_it(self):
        found = homes.problems(self.valid(OAUTH_SUB_CLAIM=None))
        self.assertEqual(len(found), 1)
        self.assertIn("set OAUTH_SUB_CLAIM=preferred_username", found[0])

    def test_every_problem_is_named_at_once(self):
        found = homes.problems({homes.HOMES: "homes", homes.SUBDIRECTORY: "/x", "STORAGE_PROVIDER": "gcs",
                                homes.UMASK: "9"})
        self.assertEqual(len(found), 6)

    def test_a_umask_that_is_no_octal_mask_stops_the_start_with_or_without_the_homes(self):
        for value in ("8", "0800", "abc", "07777", "-7", "0o007"):
            with self.subTest(value=value):
                found = homes.problems({homes.UMASK: value})
                self.assertEqual(len(found), 1)
                self.assertIn(f"OPEN_WEBUI_UMASK={value} is no octal mask", found[0])
        for value in ("0007", "027", "7", "0"):
            self.assertEqual(homes.problems({homes.UMASK: value}), [], value)

    def test_with_the_homes_administrators_reach_no_content_of_others_and_files_stay_in_the_group(self):
        environment = homes.defaults(self.valid())
        for name in ("ENABLE_ADMIN_CHAT_ACCESS", "ENABLE_ADMIN_EXPORT", "BYPASS_ADMIN_ACCESS_CONTROL"):
            self.assertEqual(environment[name], "false", name)
        self.assertEqual(environment[homes.UMASK], "0007")

    def test_a_setting_of_the_operator_wins_over_the_defaults_of_the_homes(self):
        environment = homes.defaults(self.valid(**{homes.UMASK: "0027"}))
        self.assertEqual(environment[homes.UMASK], "0027")
        # an administrator setting of upstream set to true stops the start without the switch
        for name in ("ENABLE_ADMIN_CHAT_ACCESS", "ENABLE_ADMIN_EXPORT", "BYPASS_ADMIN_ACCESS_CONTROL"):
            with self.subTest(name=name):
                found = homes.problems(homes.defaults(self.valid(**{name: "true"})))
                self.assertEqual(len(found), 1)
                self.assertIn(f"{name}=true gives administrators content of other users", found[0])
                self.assertIn("OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true", found[0])
                environment = homes.defaults(self.valid(**{name: "true", homes.ALLOW_ADMIN_ACCESS: "true"}))
                self.assertEqual((environment[name], homes.problems(environment)), ("true", []))

    def test_the_webhook_of_every_event_stops_the_start_without_the_access_of_administrators(self):
        found = homes.problems(homes.defaults(self.valid(**{homes.WEBHOOK_URL: "https://hook.e2e.test/"})))
        self.assertEqual(len(found), 1)
        self.assertIn("WEBHOOK_URL=https://hook.e2e.test/ sends every event of every user", found[0])
        self.assertIn("OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true", found[0])
        allowed = self.valid(**{homes.WEBHOOK_URL: "https://hook.e2e.test/", homes.ALLOW_ADMIN_ACCESS: "true"})
        self.assertEqual(homes.problems(homes.defaults(allowed)), [])
        self.assertEqual(homes.problems(homes.defaults(self.valid(**{homes.WEBHOOK_URL: ""}))), [])
        # without the homes upstream's webhook stays
        self.assertEqual(homes.problems({homes.WEBHOOK_URL: "https://hook.e2e.test/"}), [])

    def test_a_switch_of_the_administrator_access_that_is_neither_true_nor_false_stops_the_start(self):
        found = homes.problems(self.valid(**{homes.ALLOW_ADMIN_ACCESS: "yes"}))
        self.assertEqual(len(found), 1)
        self.assertIn("OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=yes is neither true nor false", found[0])

    def test_the_password_sign_in_stops_the_start_unless_the_trusted_header_signs_in(self):
        for value in (None, "true", "True"):
            with self.subTest(value=value):
                found = homes.problems(self.valid(ENABLE_PASSWORD_AUTH=value))
                self.assertEqual(len(found), 1)
                self.assertIn("lets an administrator sign in as another user", found[0])
                self.assertIn("set ENABLE_PASSWORD_AUTH=false", found[0])
        self.assertEqual(homes.problems(self.valid(ENABLE_PASSWORD_AUTH=None,
                                                   WEBUI_AUTH_TRUSTED_EMAIL_HEADER="X-authentik-email")), [])
        self.assertEqual(homes.problems({"ENABLE_PASSWORD_AUTH": "true"}), [])

    def test_without_the_homes_the_defaults_of_upstream_stay(self):
        self.assertEqual(homes.defaults({"A": "b"}), {"A": "b"})
        self.assertEqual(homes.defaults({homes.MODEL_BYPASS: "true"}), {homes.MODEL_BYPASS: "true"})
        self.assertEqual(homes.without_effect({homes.MODEL_BYPASS: "true"}), [])

    def test_with_the_homes_the_bypass_of_the_models_is_off_whatever_the_operator_sets(self):
        for value in (None, "false", "true", "True"):
            with self.subTest(value=value):
                environment = self.valid(**({homes.MODEL_BYPASS: value} if value else {}))
                warnings = homes.without_effect(environment)
                self.assertEqual(homes.defaults(environment)[homes.MODEL_BYPASS], "false")
                self.assertEqual(len(warnings), 1 if value in ("true", "True") else 0)
        self.assertIn(f"{homes.MODEL_BYPASS}=true has no effect with OPEN_WEBUI_HOMES",
                      homes.without_effect(self.valid(**{homes.MODEL_BYPASS: "true"}))[0])

    def test_with_the_homes_the_python_code_of_administrators_is_switched_off(self):
        environment = homes.defaults(self.valid())
        self.assertEqual((environment["ENABLE_FUNCTIONS"], environment["ENABLE_TOOLS"], environment["ENABLE_RUNTIMES"]),
                         ("false", "false", "false"))
        self.assertEqual(homes.problems(environment), [])

    def test_the_operator_allows_the_python_code_of_administrators_explicitly(self):
        environment = homes.defaults(self.valid(**{homes.ALLOW_ADMIN_CODE: "true"}))
        for name in ("ENABLE_FUNCTIONS", "ENABLE_TOOLS", "ENABLE_RUNTIMES"):
            self.assertNotIn(name, environment)
        self.assertEqual(homes.problems(environment), [])
        self.assertEqual(homes.problems(self.valid(ENABLE_FUNCTIONS="true", **{homes.ALLOW_ADMIN_CODE: "True"})), [])
        self.assertEqual(homes.problems(self.valid(ENABLE_RUNTIMES="true", **{homes.ALLOW_ADMIN_CODE: "true"})), [])

    def test_python_code_switched_on_without_the_permission_stops_the_start(self):
        for name, effect in (("ENABLE_FUNCTIONS", "runs Python code"), ("ENABLE_TOOLS", "runs Python code"),
                             ("ENABLE_RUNTIMES", "installs and runs programs that administrators choose on the host")):
            with self.subTest(name=name):
                found = homes.problems(homes.defaults(self.valid(**{name: "true"})))
                self.assertEqual(len(found), 1)
                self.assertIn(f"{name}=true {effect}", found[0])
                self.assertIn("OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true", found[0])

    def test_a_sign_in_through_saml_stops_the_start(self):
        found = homes.problems(self.valid(SAML_IDP_METADATA_URL="https://idp.e2e.test/metadata"))
        self.assertEqual(len(found), 1)
        self.assertIn("SAML_IDP_METADATA_URL=https://idp.e2e.test/metadata adds a sign-in through SAML", found[0])
        self.assertEqual(homes.problems(self.valid(SAML_IDP_METADATA_URL="")), [])

    def test_a_permission_for_python_code_that_is_neither_true_nor_false_stops_the_start(self):
        found = homes.problems(self.valid(**{homes.ALLOW_ADMIN_CODE: "yes"}))
        self.assertEqual(len(found), 1)
        self.assertIn("OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=yes is neither true nor false", found[0])

    def test_a_search_of_the_vectors_of_other_users_stops_the_start(self):
        for name in ("ENABLE_RETRIEVAL_UNSCOPED_COLLECTIONS", "BYPASS_RETRIEVAL_ACCESS_CONTROL"):
            with self.subTest(name=name):
                found = homes.problems(self.valid(**{name: "True"}))
                self.assertEqual(len(found), 1)
                self.assertIn(f"{name}=True lets every user search the vectors", found[0])
                self.assertEqual(homes.problems(self.valid(**{name: "false"})), [])
                self.assertEqual(homes.problems({name: "true"}), [])

    def test_a_body_or_answer_limit_that_is_no_number_of_bytes_stops_the_start(self):
        for name in ("OPEN_WEBUI_HOMES_BODY_LIMIT", "OPEN_WEBUI_HOMES_RESPONSE_LIMIT"):
            for value in ("0", "-1", "1e6", "many"):
                with self.subTest(name=name, value=value):
                    found = homes.problems(self.valid(**{name: value}))
                    self.assertEqual(len(found), 1)
                    self.assertIn(f"{name}={value} is no number of bytes above 0; set such a number, "
                                  "104857600 by default", found[0])
            self.assertEqual(homes.problems(self.valid(**{name: "1048576"})), [])

    def test_scim_stops_the_start_unless_the_operator_allows_it(self):
        for settings in ({"ENABLE_SCIM": "true"}, {"SCIM_ENABLED": "true"}, {"ENABLE_SCIM": "True"}):
            with self.subTest(settings=settings):
                name, value = next(iter(settings.items()))
                found = homes.problems(self.valid(**settings))
                self.assertEqual(len(found), 1)
                self.assertIn(f"{name}={value} lets whoever holds SCIM_TOKEN create and change accounts", found[0])
                self.assertIn("set OPEN_WEBUI_HOMES_ALLOW_SCIM=true when only Authentik holds the token", found[0])
                self.assertEqual(homes.problems(self.valid(**settings, OPEN_WEBUI_HOMES_ALLOW_SCIM="true")), [])
        # upstream reads SCIM_ENABLED only when ENABLE_SCIM is not set
        self.assertEqual(homes.problems(self.valid(ENABLE_SCIM="false", SCIM_ENABLED="true")), [])
        self.assertEqual(homes.problems({"ENABLE_SCIM": "true"}), [])
        found = homes.problems(self.valid(OPEN_WEBUI_HOMES_ALLOW_SCIM="yes"))
        self.assertEqual(found, ["OPEN_WEBUI_HOMES_ALLOW_SCIM=yes is neither true nor false; set false, the default, "
                                 "or true"])

    def test_the_soft_limit_of_open_files_rises_to_the_hard_limit_and_an_unlimited_one_stays(self):
        def limited(soft, hard):
            fake = types.SimpleNamespace(RLIMIT_NOFILE=7, RLIM_INFINITY=-1, set=[])
            fake.getrlimit = lambda which: (soft, hard)
            fake.setrlimit = lambda which, limits: fake.set.append((which, limits))
            with mock.patch.dict(sys.modules, {"resource": fake}):
                return homes.raise_open_file_limit(), fake.set
        self.assertEqual(limited(1024, 524288), ((1024, 524288), [(7, (524288, 524288))]))
        self.assertEqual(limited(524288, 524288), ((524288, 524288), []))
        self.assertEqual(limited(1024, -1), ((1024, 1024), []))


class Store(Directory):
    """Homes alice and bob below a root, as the administrator of the homes
    creates them, and the upload directory of the data directory beside."""

    def setUp(self):
        super().setUp()
        mask = os.umask(0o007)
        self.addCleanup(os.umask, mask)
        self.root = self.path / "homes"
        for name in ("alice", "bob"):
            (self.root / name).mkdir(parents=True)
            os.chmod(self.root / name, 0o2770)
        self.legacy = self.path / "data" / "uploads"
        self.legacy.mkdir(parents=True)
        self.accounts = {"u-alice": "alice", "u-bob": "bob", "u-carol": "carol", "u-dave": "dave", "u-dot": ".."}
        self.files = {ALICE_FILE[:36]: "alice", BOB_FILE[:36]: "bob"}
        self.store = homes.Homes(str(self.root), "ai/open-webui", str(self.legacy), self.name_of, self.owner_of)

    def name_of(self, user_id):
        if user_id not in self.accounts:
            raise homes.no_name(f"the account {user_id}")
        return self.accounts[user_id]

    def owner_of(self, file_id):
        if file_id not in self.files:
            raise homes.Refused(errno.ENOENT, f"no file {file_id} is stored")
        return self.files[file_id]

    def refused(self, code, call, *arguments):
        with self.assertRaises(homes.Refused) as refusal:
            call(*arguments)
        self.assertEqual(refusal.exception.errno, code)
        return refusal.exception.strerror

    def listing(self, directory):
        return sorted(str(path.relative_to(directory)) for path in pathlib.Path(directory).rglob("*"))


class Write(Store):
    def test_the_file_lands_in_the_subdirectory_of_the_home_of_its_owner(self):
        path = self.store.write("u-alice", ALICE_FILE, b"harbour")
        self.assertEqual(path, str(self.root / "alice" / "ai" / "open-webui" / ALICE_FILE))
        self.assertEqual(pathlib.Path(path).read_bytes(), b"harbour")
        self.assertEqual(self.listing(self.root / "bob"), [])
        self.assertEqual(self.listing(self.legacy), [])

    def test_the_subdirectory_and_the_file_keep_the_group_of_the_home_and_follow_the_umask(self):
        path = pathlib.Path(self.store.write("u-alice", ALICE_FILE, b"harbour"))
        for directory in (self.root / "alice" / "ai", self.root / "alice" / "ai" / "open-webui"):
            mode = os.stat(directory).st_mode
            self.assertEqual(stat.S_IMODE(mode) & 0o777, 0o770, directory)
            self.assertTrue(mode & stat.S_ISGID, directory)
            self.assertEqual(os.stat(directory).st_gid, os.stat(self.root / "alice").st_gid)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o660)

    def test_an_existing_subdirectory_is_used(self):
        self.store.write("u-bob", BOB_FILE, b"river")
        second = "1b4e28ba-2fa1-11d2-883f-0016d3cca427_lake.md"
        self.assertEqual(pathlib.Path(self.store.write("u-bob", second, b"lake")).read_bytes(), b"lake")

    def test_a_missing_home_is_refused_and_not_created(self):
        text = self.refused(errno.ENOENT, self.store.write, "u-dave", ALICE_FILE, b"x")
        self.assertIn("Open WebUI creates no home", text)
        self.assertFalse((self.root / "dave").exists())

    def test_a_home_that_is_a_link_to_another_home_is_refused(self):
        (self.root / "carol").symlink_to(self.root / "alice")
        text = self.refused(errno.ELOOP, self.store.write, "u-carol", ALICE_FILE, b"x")
        self.assertIn("symbolic link", text)
        self.assertEqual(self.listing(self.root / "alice"), [])

    def test_a_part_of_the_subdirectory_that_is_a_link_out_of_the_home_is_refused(self):
        (self.root / "bob" / "ai").symlink_to(self.root / "alice")
        self.refused(errno.ELOOP, self.store.write, "u-bob", BOB_FILE, b"x")
        self.assertEqual(self.listing(self.root / "alice"), [])

    def test_a_subdirectory_that_is_a_file_is_refused(self):
        (self.root / "bob" / "ai").mkdir()
        (self.root / "bob" / "ai" / "open-webui").write_bytes(b"")
        self.refused(errno.ELOOP, self.store.write, "u-bob", BOB_FILE, b"x")

    def test_a_file_name_with_a_path_is_refused(self):
        for filename in ("", ".", "..", "../x", "a/b", "a\0b"):
            with self.subTest(filename=filename):
                self.refused(errno.EINVAL, self.store.write, "u-alice", filename, b"x")
        self.assertEqual(self.listing(self.root / "alice"), [])

    def test_a_name_of_the_identity_provider_that_is_no_home_is_refused(self):
        text = self.refused(errno.EINVAL, self.store.write, "u-dot", ALICE_FILE, b"x")
        self.assertIn("no valid name of a home", text)

    def test_an_account_without_an_openid_connect_name_is_refused(self):
        text = self.refused(errno.EACCES, self.store.write, "u-header", ALICE_FILE, b"x")
        self.assertIn("sign in through OpenID Connect", text)

    def test_a_write_that_fails_leaves_no_partial_file(self):
        with self.assertRaises(TypeError):
            self.store.write("u-alice", ALICE_FILE, "no bytes")
        self.assertEqual(self.listing(self.root / "alice"), ["ai", "ai/open-webui"])


class Resolve(Store):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.store.opened.retire, float("inf"))
        self.store.opened.lifetime = 60

    def handed(self, resolved, filename):
        """The path upstream opens: a link outside the homes, under the name of
        the file, to the descriptor of the file opened in its home."""
        self.assertEqual(os.path.basename(resolved), filename)
        self.assertFalse(homes.below(resolved, str(self.root)))
        self.assertTrue(os.readlink(resolved).startswith(f"/proc/{os.getpid()}/fd/"))
        return pathlib.Path(resolved).read_bytes()

    def test_a_file_in_a_home_is_opened_there(self):
        path = self.store.write("u-alice", ALICE_FILE, b"harbour")
        self.assertEqual(self.handed(self.store.resolve(path), ALICE_FILE), b"harbour")

    def test_a_directory_replaced_by_a_link_after_the_file_was_handed_out_still_gives_the_file(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        decoy = self.root / "alice" / "decoy"
        decoy.mkdir()
        (decoy / BOB_FILE).write_bytes(b"of alice")
        resolved = self.store.resolve(path)
        directory = self.root / "bob" / "ai" / "open-webui"
        directory.rename(self.root / "bob" / "ai" / "moved")
        directory.symlink_to(decoy)
        self.assertEqual(pathlib.Path(resolved).read_bytes(), b"river")

    def test_a_directory_replaced_by_a_link_between_the_walk_and_the_open_of_the_file_gives_the_file(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        decoy = self.root / "alice" / "decoy"
        decoy.mkdir()
        (decoy / BOB_FILE).write_bytes(b"of alice")
        directory = self.root / "bob" / "ai" / "open-webui"
        original = os.open

        def swapping(name, flags, *arguments, dir_fd=None, **keywords):
            if dir_fd is not None and name == BOB_FILE and not directory.is_symlink():
                directory.rename(self.root / "bob" / "ai" / "moved")
                directory.symlink_to(decoy)
            return original(name, flags, *arguments, dir_fd=dir_fd, **keywords)
        with mock.patch.object(os, "open", swapping):
            resolved = self.store.resolve(path)
        self.assertTrue(directory.is_symlink())
        self.assertEqual(pathlib.Path(resolved).read_bytes(), b"river")

    def test_more_files_than_the_cap_close_the_oldest_and_keep_one_just_handed_out(self):
        now = [1000.0]
        opened = self.store.opened
        opened.lifetime = 10 ** 6
        opened.cap, opened.margin, opened.clock = 3, 60, lambda: now[0]
        paths = []
        # seven files, each handed out 100 seconds after the one before
        with self.assertLogs("open_webui_homes", "WARNING") as logged:
            for index in range(7):
                filename = f"{index:08d}-0000-0000-0000-000000000000_f.md"
                paths.append(self.store.resolve(self.store.write("u-bob", filename, f"file {index}".encode())))
                now[0] += 100
        self.assertIn("the cap is 3; the file handed out longest ago that no request holds is closed",
                      logged.output[0])
        self.assertEqual([os.path.lexists(path) for path in paths], [False, False, False, False, True, True, True])
        self.assertEqual([pathlib.Path(path).read_bytes() for path in paths[4:]], [b"file 4", b"file 5", b"file 6"])
        self.assertEqual(len(opened.entries), 3)

    def test_a_file_handed_out_just_before_the_cap_is_reached_stays_open_beyond_it(self):
        now = [1000.0]
        opened = self.store.opened
        opened.lifetime = 10 ** 6
        opened.cap, opened.margin, opened.clock = 1, 60, lambda: now[0]
        first = self.store.resolve(self.store.write("u-bob", BOB_FILE, b"river"))
        now[0] += 1
        with self.assertLogs("open_webui_homes", "WARNING") as logged:
            second = self.store.resolve(self.store.write("u-alice", ALICE_FILE, b"harbour"))
        self.assertIn("stays open", logged.output[0])
        self.assertEqual((pathlib.Path(first).read_bytes(), pathlib.Path(second).read_bytes()), (b"river", b"harbour"))

    def test_what_upstream_writes_beside_a_file_is_kept_in_its_folder_without_following_a_link(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        target = self.store.write("u-alice", ALICE_FILE, b"harbour")
        folder = self.root / "bob" / "ai" / "open-webui"
        holding = homes.Handed()
        handed = homes.HANDED.set(holding)
        try:
            resolved = pathlib.Path(self.store.resolve(path))
            # the transcript and the conversion upstream writes beside an audio file it transcribes
            resolved.with_suffix(".json").write_bytes(b"{\"text\": \"river\"}")
            resolved.with_name(resolved.stem + "_converted.mp3").write_bytes(b"converted")
            (folder / (BOB_FILE[:-3] + ".json")).symlink_to(target)
        finally:
            homes.HANDED.reset(handed)
            for opened, entry in holding.release():
                opened.collect(entry)
        self.assertEqual(((folder / (BOB_FILE[:-3] + ".json")).read_bytes(),
                          (folder / (BOB_FILE[:-3] + "_converted.mp3")).read_bytes()),
                         (b"{\"text\": \"river\"}", b"converted"))
        self.assertFalse((folder / (BOB_FILE[:-3] + ".json")).is_symlink())
        self.assertEqual(pathlib.Path(target).read_bytes(), b"harbour")
        # a file written after the end of the request is kept when the file is closed
        resolved.with_suffix(".txt").write_bytes(b"later")
        self.store.opened.retire(float("inf"))
        self.assertEqual((folder / (BOB_FILE[:-3] + ".txt")).read_bytes(), b"later")

    def test_the_text_datalab_marker_reads_from_a_file_of_a_home_lands_in_that_home(self):
        path = self.store.write("u-bob", BOB_FILE[:-3] + ".pdf", b"%PDF")
        output = homes.MarkerOutput(self.store.opened, self.legacy)
        seen = []

        def load(self):
            directory = os.path.join(output, "marker_output")
            os.makedirs(directory, exist_ok=True)
            name = os.path.splitext(os.path.basename(self.file_path))[0] + ".md"
            pathlib.Path(directory, name).write_text("# river")
            seen.append(pathlib.Path(directory, name).read_text())
            return directory

        class Loader:
            def __init__(self, file_path):
                self.file_path = file_path
        Loader.load = homes.marking(load, output)
        holding = homes.Handed()
        handed = homes.HANDED.set(holding)
        try:
            written = Loader(self.store.resolve(path)).load()
        finally:
            homes.HANDED.reset(handed)
            for opened, entry in holding.release():
                opened.collect(entry)
        self.assertFalse(homes.below(written, str(self.root)))
        kept = self.root / "bob" / "ai" / "open-webui" / "marker_output" / (BOB_FILE[:-3] + ".md")
        self.assertEqual(kept.read_text(), "# river")
        self.assertFalse((self.legacy / "marker_output").exists())
        # a file of the data directory keeps upstream's folder
        legacy = self.legacy / (ALICE_FILE[:-3] + ".pdf")
        legacy.write_bytes(b"%PDF")
        self.assertEqual(Loader(str(legacy)).load(), os.path.join(self.legacy, "marker_output"))
        self.assertEqual(os.fspath(output), str(self.legacy))
        # any other file, a temporary file of upstream, gets a private folder that is removed after the read
        elsewhere = self.path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "x.pdf").write_bytes(b"%PDF")
        written = Loader(str(elsewhere / "x.pdf")).load()
        self.assertTrue(os.path.basename(os.path.dirname(written)).startswith(homes.PRIVATE_PREFIX + "staging-"))
        self.assertFalse(os.path.exists(written))
        self.assertEqual(seen[-1], "# river")
        self.assertEqual(sorted(os.listdir(self.legacy / "marker_output")), [ALICE_FILE[:-3] + ".md"])

    def test_the_private_folders_an_earlier_server_left_are_removed_and_nothing_else(self):
        temporary, processes = self.path / "tmp", self.path / "proc"
        temporary.mkdir()
        # process 7 runs since tick 12345, process 9 ended; the name of the
        # program holds a space and a parenthesis
        (processes / "7").mkdir(parents=True)
        (processes / "7" / "stat").write_text("7 (uv (icorn) S " + "0 " * 18 + "12345 0 0\n")
        for name in ("open-webui-homes-9-12345-abc", "open-webui-homes-staging-9-12345-def",
                     "open-webui-homes-7-999-pqr", "open-webui-homes-7-12345-ghi",
                     "open-webui-homes-staging-7-12345-jkl", "open-webui-homes-mno"):
            (temporary / name / "1").mkdir(parents=True)
        (temporary / "open-webui-homes-9-12345-file").write_text("a file")
        (temporary / "open-webui-homes-9-12345-link").symlink_to(self.root)
        (temporary / "other").mkdir()
        # process 7 with another start time is an earlier process with the same id
        self.assertEqual(homes.remove_leftovers(str(temporary), str(processes)),
                         ["open-webui-homes-7-999-pqr", "open-webui-homes-9-12345-abc",
                          "open-webui-homes-staging-9-12345-def"])
        self.assertEqual(sorted(os.listdir(temporary)),
                         ["open-webui-homes-7-12345-ghi", "open-webui-homes-9-12345-file",
                          "open-webui-homes-9-12345-link", "open-webui-homes-mno",
                          "open-webui-homes-staging-7-12345-jkl", "other"])
        self.assertEqual(self.listing(self.root), ["alice", "bob"])

    def test_a_private_folder_with_the_id_and_start_of_this_process_is_left_over_from_before_a_restart(self):
        # after a restart of the container the server gets the same id; it
        # removes the leftovers before it makes a folder of its own
        temporary = self.path / "tmp"
        temporary.mkdir()
        start = homes.started(os.getpid())
        self.assertTrue(start)
        name = f"open-webui-homes-{os.getpid()}-{start}-abc"
        (temporary / name).mkdir()
        self.assertEqual(homes.remove_leftovers(str(temporary)), [name])
        self.assertEqual(os.listdir(temporary), [])

    def test_the_private_folders_of_a_running_server_carry_its_id_and_start_and_stay_for_another_start(self):
        temporary = self.path / "tmp"
        temporary.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(temporary)):
            folder, staging = homes.Opened().private(), homes.Staging(self.store, None).root
        start = homes.started(os.getpid())
        for path, prefix in ((folder, "open-webui-homes-"), (staging, "open-webui-homes-staging-")):
            self.assertTrue(os.path.basename(path).startswith(f"{prefix}{os.getpid()}-{start}-"), path)
        # a second start in the same container, another process, keeps them
        program = ("import importlib.util, sys; spec = importlib.util.spec_from_file_location('h', sys.argv[1]); "
                   "module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module); "
                   "print(module.remove_leftovers(sys.argv[2]))")
        result = subprocess.run([sys.executable, "-c", program, homes.__file__, str(temporary)],
                                capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), "[]")
        self.assertEqual(sorted(os.listdir(temporary)), sorted([os.path.basename(folder), os.path.basename(staging)]))

    def test_the_same_file_handed_out_twice_keeps_one_descriptor(self):
        path = self.store.write("u-alice", ALICE_FILE, b"harbour")
        self.assertEqual(self.store.resolve(path), self.store.resolve(path))
        self.assertEqual(len(self.store.opened.entries), 1)

    def test_a_file_handed_out_longer_ago_than_its_lifetime_is_closed_and_its_link_removed(self):
        first = self.store.resolve(self.store.write("u-alice", ALICE_FILE, b"harbour"))
        self.store.opened.lifetime = -1
        second = self.store.resolve(self.store.write("u-bob", BOB_FILE, b"river"))
        self.assertFalse(os.path.lexists(first))
        self.assertEqual(self.handed(second, BOB_FILE), b"river")

    def test_a_missing_file_in_a_home_gives_a_path_without_a_file_outside_the_homes(self):
        missing = self.store.resolve(str(self.root / "alice" / "ai" / "open-webui" / ALICE_FILE))
        self.assertEqual(os.path.basename(missing), ALICE_FILE)
        self.assertFalse(os.path.lexists(missing))
        self.assertFalse(homes.below(missing, str(self.root)))

    def test_a_named_pipe_in_a_home_is_refused_without_waiting_for_a_writer(self):
        pipe = self.root / "alice" / "pipe"
        os.mkfifo(pipe)
        self.assertIn("no regular file", self.refused(errno.EINVAL, self.store.resolve, str(pipe)))

    def test_a_home_itself_is_no_file_to_open(self):
        self.refused(errno.EISDIR, self.store.resolve, str(self.root / "alice"))

    def test_a_link_in_a_home_to_the_file_of_another_home_is_refused(self):
        target = self.store.write("u-bob", BOB_FILE, b"river")
        link = self.root / "alice" / "ai" / "open-webui" / ALICE_FILE
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        text = self.refused(errno.ELOOP, self.store.resolve, str(link))
        self.assertIn("symbolic link", text)

    def test_a_link_in_a_home_to_a_file_of_the_system_is_refused(self):
        link = self.root / "alice" / "passwd"
        link.symlink_to("/etc/passwd")
        self.refused(errno.ELOOP, self.store.resolve, str(link))

    def test_a_home_replaced_by_a_link_after_the_upload_is_refused(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        os.rename(self.root / "bob", self.path / "bob-elsewhere")
        (self.root / "bob").symlink_to(self.path / "bob-elsewhere")
        self.refused(errno.ELOOP, self.store.resolve, path)

    def test_a_file_of_the_data_directory_stays_where_it_is(self):
        legacy = self.legacy / ALICE_FILE
        legacy.write_bytes(b"harbour")
        self.assertEqual(self.store.resolve(str(legacy)), str(legacy))
        self.assertEqual(legacy.read_bytes(), b"harbour")

    def test_a_file_moved_from_the_data_directory_is_found_in_the_home_of_its_owner(self):
        moved = self.root / "alice" / "ai" / "open-webui" / ALICE_FILE
        moved.parent.mkdir(parents=True)
        moved.write_bytes(b"harbour")
        self.assertEqual(self.handed(self.store.resolve(str(self.legacy / ALICE_FILE)), ALICE_FILE), b"harbour")

    def test_a_moved_file_is_looked_up_only_in_the_home_of_its_owner(self):
        elsewhere = self.root / "bob" / "ai" / "open-webui" / ALICE_FILE
        elsewhere.parent.mkdir(parents=True)
        elsewhere.write_bytes(b"harbour")
        missing = str(self.legacy / ALICE_FILE)
        with self.assertLogs("open_webui_homes", "WARNING"):
            self.assertEqual(self.store.resolve(missing), missing)

    def test_a_missing_file_whose_owner_has_no_home_stays_missing_with_a_warning(self):
        self.files[ALICE_FILE[:36]] = "dave"
        missing = str(self.legacy / ALICE_FILE)
        with self.assertLogs("open_webui_homes", "WARNING") as logged:
            self.assertEqual(self.store.resolve(missing), missing)
        self.assertIn("not found in its owner's home", logged.output[0])

    def test_a_missing_file_of_an_account_without_an_openid_connect_name_stays_missing(self):
        def header_account(file_id):
            raise homes.no_name("the account u-header")
        store = homes.Homes(str(self.root), "ai/open-webui", str(self.legacy), self.name_of, header_account)
        missing = str(self.legacy / ALICE_FILE)
        with self.assertLogs("open_webui_homes", "WARNING"):
            self.assertEqual(store.resolve(missing), missing)

    def test_a_missing_file_with_a_name_that_is_no_file_id_stays_missing(self):
        missing = str(self.legacy / "harbour.md")
        self.assertEqual(self.store.resolve(missing), missing)

    def test_a_moved_file_that_is_a_link_out_of_the_home_is_refused(self):
        target = self.store.write("u-bob", BOB_FILE, b"river")
        moved = self.root / "alice" / "ai" / "open-webui" / ALICE_FILE
        moved.parent.mkdir(parents=True)
        moved.symlink_to(target)
        missing = str(self.legacy / ALICE_FILE)
        with self.assertLogs("open_webui_homes", "WARNING"):
            self.assertEqual(self.store.resolve(missing), missing)

    def test_a_path_outside_the_homes_and_the_data_directory_is_left_to_upstream(self):
        self.assertEqual(self.store.resolve("/elsewhere/file"), "/elsewhere/file")


class Remove(Store):
    def test_a_file_in_a_home_is_deleted(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        self.store.remove(path)
        self.assertFalse(os.path.lexists(path))

    def test_a_file_of_the_data_directory_stays(self):
        legacy = self.legacy / ALICE_FILE
        legacy.write_bytes(b"harbour")
        with self.assertLogs("open_webui_homes", "INFO") as logged:
            self.store.remove(str(legacy))
        self.assertEqual(legacy.read_bytes(), b"harbour")
        self.assertIn("stays", logged.output[0])

    def test_a_link_in_a_home_to_another_home_deletes_nothing(self):
        target = self.store.write("u-bob", BOB_FILE, b"river")
        link = self.root / "alice" / "link"
        link.symlink_to(target)
        self.refused(errno.ELOOP, self.store.remove, str(link))
        self.assertEqual(pathlib.Path(target).read_bytes(), b"river")

    def test_a_file_already_gone_is_no_error(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        os.unlink(path)
        with self.assertLogs("open_webui_homes", "WARNING"):
            self.store.remove(path)

    def test_a_directory_replaced_by_a_link_out_of_the_home_after_the_upload_deletes_nothing(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        decoy = self.root / "alice" / "decoy"
        decoy.mkdir()
        (decoy / BOB_FILE).write_bytes(b"of alice")
        directory = self.root / "bob" / "ai" / "open-webui"
        directory.rename(self.root / "bob" / "ai" / "moved")
        directory.symlink_to(decoy)
        self.refused(errno.ELOOP, self.store.remove, path)
        self.assertEqual((decoy / BOB_FILE).read_bytes(), b"of alice")
        self.assertEqual((self.root / "bob" / "ai" / "moved" / BOB_FILE).read_bytes(), b"river")

    def test_a_link_inside_the_home_to_a_file_of_the_same_home_deletes_neither(self):
        target = self.store.write("u-bob", BOB_FILE, b"river")
        link = self.root / "bob" / "ai" / "open-webui" / ALICE_FILE
        link.symlink_to(target)
        self.refused(errno.ELOOP, self.store.remove, str(link))
        self.assertTrue(link.is_symlink())
        self.assertEqual(pathlib.Path(target).read_bytes(), b"river")

    def test_a_home_itself_is_no_file_to_delete(self):
        self.refused(errno.EISDIR, self.store.remove, str(self.root / "bob"))
        self.assertTrue((self.root / "bob").is_dir())


class Recordings(Store):
    """The cache directory upstream's transcription route joins audio/transcriptions to."""

    def directory_of(self, account, files=None, swap=None):
        """The folder upstream's transcription route writes into, made as the route
        makes it, with files written there by path as upstream writes them; swap
        runs before the guard keeps them at the end of the request."""
        speaking, staged = homes.SPEAKER.set(account), homes.STAGED.set([])
        try:
            directory = os.path.join(homes.Recordings(self.store), "audio", "transcriptions")
            os.makedirs(directory, exist_ok=True)
            for filename, contents in (files or {}).items():
                with open(os.path.join(directory, filename), "wb") as written:
                    written.write(contents)
            if swap:
                swap()
            return directory
        finally:
            for staging in homes.STAGED.get():
                staging.keep()
            homes.STAGED.reset(staged)
            homes.SPEAKER.reset(speaking)

    def test_a_recording_lands_below_the_subdirectory_of_the_home_of_the_account(self):
        directory = self.directory_of(Account("u-bob", "user"), {"r1.wav": b"spoken", "r1.json": b"{}"})
        kept = self.root / "bob" / "ai" / "open-webui" / "audio" / "transcriptions"
        self.assertFalse(homes.below(directory, str(self.root)))
        self.assertFalse(os.path.exists(directory))
        self.assertEqual(((kept / "r1.wav").read_bytes(), (kept / "r1.json").read_bytes()), (b"spoken", b"{}"))
        self.assertEqual(stat.S_IMODE(os.stat(kept / "r1.wav").st_mode), 0o660)
        self.assertEqual(self.listing(self.root / "alice"), [])

    def test_a_link_placed_in_the_home_while_upstream_writes_leaves_its_target_unchanged(self):
        target = self.store.write("u-alice", ALICE_FILE, b"harbour")
        kept = self.root / "bob" / "ai" / "open-webui" / "audio" / "transcriptions"

        def place_links():
            for filename in ("r1.wav", "r1.json"):
                (kept / filename).symlink_to(target)
        self.directory_of(Account("u-bob", "user"), {"r1.wav": b"spoken", "r1.json": b"{}"}, place_links)
        self.assertEqual(pathlib.Path(target).read_bytes(), b"harbour")
        for filename, contents in (("r1.wav", b"spoken"), ("r1.json", b"{}")):
            self.assertFalse((kept / filename).is_symlink(), filename)
            self.assertEqual((kept / filename).read_bytes(), contents)

    def test_a_recording_outside_a_request_of_the_guard_is_refused(self):
        speaking = homes.SPEAKER.set(Account("u-bob", "user"))
        try:
            self.refused(errno.EACCES, os.fspath, homes.Recordings(self.store))
        finally:
            homes.SPEAKER.reset(speaking)

    def test_a_recording_without_an_account_is_refused_and_lands_nowhere(self):
        self.refused(errno.EACCES, self.directory_of, None)
        self.assertEqual(self.listing(self.root), ["alice", "bob"])

    def test_a_recording_of_an_account_without_a_home_is_refused_and_creates_none(self):
        self.refused(errno.ENOENT, self.directory_of, Account("u-dave", "user"))
        self.assertFalse((self.root / "dave").exists())

    def test_a_directory_of_the_recordings_that_is_a_link_out_of_the_home_is_refused(self):
        (self.root / "bob" / "ai" / "open-webui").mkdir(parents=True)
        (self.root / "alice" / "audio").mkdir()
        os.symlink(self.root / "alice" / "audio", self.root / "bob" / "ai" / "open-webui" / "audio")
        self.refused(errno.ELOOP, self.directory_of, Account("u-bob", "user"))
        self.assertEqual(self.listing(self.root / "alice"), ["audio"])

    def test_a_directory_of_the_recordings_replaced_by_a_link_while_it_is_checked_is_refused(self):
        (self.root / "alice" / "audio" / "transcriptions").mkdir(parents=True)
        audio = self.root / "bob" / "ai" / "open-webui" / "audio"
        original = os.fstat

        def swapping(descriptor):
            found = original(descriptor)
            if not audio.is_symlink():
                audio.rename(audio.with_name("kept"))
                audio.symlink_to(self.root / "alice" / "audio")
            return found
        with mock.patch.object(os, "fstat", swapping):
            text = self.refused(errno.ELOOP, self.directory_of, Account("u-bob", "user"))
        self.assertIn("changed while Open WebUI checked it", text)


class AccountName(unittest.TestCase):
    def test_the_subject_of_the_provider_oidc_is_the_name(self):
        self.assertEqual(homes.account_name({"oidc": {"sub": "alice"}}), "alice")
        self.assertEqual(homes.account_name(json.dumps({"oidc": {"sub": "bob"}, "google": {"sub": "x"}})), "bob")

    def test_an_account_without_an_openid_connect_name_has_none(self):
        for oauth in (None, {}, {"google": {"sub": "x"}}, {"oidc": {}}, {"oidc": {"sub": 7}}, {"oidc": "alice"},
                      "not json", "[]", []):
            self.assertIsNone(homes.account_name(oauth), repr(oauth))


class Routes(unittest.TestCase):
    def test_the_routes_of_a_file_name_its_id(self):
        self.assertEqual(homes.file_of("/api/v1/files/abc"), "abc")
        self.assertEqual(homes.file_of("/api/v1/files/abc/content"), "abc")
        self.assertEqual(homes.file_of("/api/v1/files/abc/data/content/update"), "abc")

    def test_the_routes_of_all_files_name_none(self):
        for path in ("/api/v1/files/", "/api/v1/files/search", "/api/v1/files/all", "/api/v1/files/user",
                     "/api/v1/files/count", "/api/v1/filesabc", "/api/v1/knowledge/abc"):
            self.assertIsNone(homes.file_of(path), path)

    def test_a_retrieval_query_names_its_collections(self):
        self.assertEqual(homes.collections_of(b'{"collection_name": "file-1", "query": "q"}'), ["file-1"])
        self.assertEqual(homes.collections_of(b'{"collection_names": ["a", "b"]}'), ["a", "b"])
        self.assertEqual(homes.collections_of(b'{"collection_names": ["a", 7]}'), ["a"])
        self.assertEqual(homes.collections_of(b'{"query": "q"}'), [])

    def test_a_body_that_is_no_query_names_none(self):
        for body in (b"not json", b"[]", b'{"collection_names": "a"}', b'"text"'):
            self.assertIsNone(homes.collections_of(body), body)

    def test_the_routes_of_a_knowledge_base_name_its_id_and_the_rest(self):
        self.assertEqual(homes.knowledge_of("/api/v1/knowledge/k1"), ("k1", ""))
        self.assertEqual(homes.knowledge_of("/api/v1/knowledge/k1/reset"), ("k1", "/reset"))
        self.assertEqual(homes.knowledge_of("/api/v1/knowledge/k1/dirs/d1/delete"), ("k1", "/dirs/d1/delete"))

    def test_the_routes_of_all_knowledge_bases_name_none(self):
        for path in ("/api/v1/knowledge/", "/api/v1/knowledge/search", "/api/v1/knowledge/search/files",
                     "/api/v1/knowledge/create", "/api/v1/knowledge/reindex", "/api/v1/knowledge/metadata/reindex",
                     "/api/v1/knowledge/external/connections", "/api/v1/files/k1"):
            self.assertIsNone(homes.knowledge_of(path), path)

    def test_a_body_that_adds_files_to_a_knowledge_base_names_them(self):
        self.assertEqual(homes.file_ids_of(b'{"file_id": "f1"}'), ["f1"])
        self.assertEqual(homes.file_ids_of(b'[{"file_id": "f1"}, {"file_id": "f2", "directory_id": null}]'),
                         ["f1", "f2"])
        for body in (b"not json", b"{}", b'{"file_id": 7}', b"[1]", b'"f1"'):
            self.assertEqual(homes.file_ids_of(body), [], body)

    def test_a_batch_to_process_names_its_files(self):
        self.assertEqual(homes.batch_file_ids_of(b'{"files": [{"id": "f1"}, {"id": "f2"}], "collection_name": "k"}'),
                         ["f1", "f2"])
        for body in (b"not json", b"[]", b"{}", b'{"files": "f1"}', b'{"files": [{"id": 7}, "f1"]}'):
            self.assertEqual(homes.batch_file_ids_of(body), [], body)

    def test_the_routes_of_one_calendar_name_its_id(self):
        for path in ("/api/v1/calendars/c1", "/api/v1/calendars/c1/update", "/api/v1/calendars/c1/access/update",
                     "/api/v1/calendars/c1/delete", "/api/v1/calendars/c1/publish"):
            self.assertEqual(homes.resource_of("GET", path), ("calendars", "c1"), path)

    def test_the_lists_events_and_published_calendars_name_no_calendar(self):
        for path in ("/api/v1/calendars/", "/api/v1/calendars/create", "/api/v1/calendars/subscribe",
                     "/api/v1/calendars/caldav/connect", "/api/v1/calendars/events",
                     "/api/v1/calendars/events/e1/update", "/api/v1/calendars/c1/publish/t1.ics"):
            self.assertIsNone(homes.resource_of("GET", path), path)


class Actor(unittest.TestCase):
    """Upstream's delete of the files of a knowledge base, as the guard wraps it."""

    def setUp(self):
        self.deleted = []

        async def delete(file, db):
            self.deleted.append(file.id)
            return True
        self.delete = homes.keep_files_of_others(delete)

    def run_as(self, actor, file):
        async def run():
            acting = homes.ACTOR.set(actor)
            try:
                return await self.delete(file, None)
            finally:
                homes.ACTOR.reset(acting)
        return asyncio.run(run())

    def test_an_administrator_deletes_his_own_file(self):
        self.assertTrue(self.run_as(Account("u-alice", "admin"), File("f-alice", "u-alice")))
        self.assertEqual(self.deleted, ["f-alice"])

    def test_an_administrator_keeps_the_file_of_another_user(self):
        with self.assertLogs("open_webui_homes", "WARNING"):
            self.assertFalse(self.run_as(Account("u-alice", "admin"), File("f-bob", "u-bob")))
        self.assertEqual(self.deleted, [])

    def test_a_request_without_an_administrator_keeps_upstreams_delete(self):
        self.assertTrue(self.run_as(None, File("f-bob", "u-bob")))
        self.assertEqual(self.deleted, ["f-bob"])


class Demoted(unittest.TestCase):
    """The functions of upstream that give an administrator the files of others, wrapped."""

    def call(self, function, *arguments, reindex=False, **keywords):
        async def run():
            reindexing = homes.REINDEX.set(reindex)
            try:
                result = function(*arguments, **keywords)
                return await result if inspect.isawaitable(result) else result
            finally:
                homes.REINDEX.reset(reindexing)
        return asyncio.run(run())

    def test_an_administrator_reaches_the_function_as_a_user_of_the_role_user(self):
        wrapped = homes.demoted(function_with("user"), "user")
        for arguments, keywords in ((("request", Model("u-alice", "admin")), {}),
                                    (("request",), {"user": Model("u-alice", "admin")})):
            account = self.call(wrapped, *arguments, **keywords)
            self.assertEqual((account.id, account.role), ("u-alice", "user"))

    def test_the_account_of_a_builtin_tool_is_a_dictionary(self):
        wrapped = homes.demoted(function_with("__user__"), "__user__")
        account = self.call(wrapped, __user__={"id": "u-alice", "role": "admin", "name": "Alice"})
        self.assertEqual(account, {"id": "u-alice", "role": "user", "name": "Alice"})

    def test_a_user_of_the_role_user_and_a_call_without_an_account_stay_unchanged(self):
        wrapped = homes.demoted(function_with("user"), "user")
        bob = Model("u-bob", "user")
        self.assertIs(self.call(wrapped, user=bob), bob)
        self.assertIsNone(self.call(wrapped, "request"))
        self.assertIsNone(self.call(wrapped, user=None))

    def test_the_request_of_the_reindex_keeps_the_administrator(self):
        wrapped = homes.demoted(function_with("user"), "user")
        alice = Model("u-alice", "admin")
        self.assertIs(self.call(wrapped, user=alice, reindex=True), alice)

    def test_a_synchronous_function_is_wrapped_as_well(self):
        wrapped = homes.demoted(function_with("user", synchronous=True), "user")
        self.assertEqual(self.call(wrapped, user=Model("u-alice", "admin")).role, "user")

    def test_the_tool_specification_reads_the_same_signature_name_and_description(self):
        original = function_with("__user__")
        wrapped = homes.demoted(original, "__user__")
        self.assertEqual(inspect.signature(wrapped), inspect.signature(original))
        self.assertEqual((wrapped.__name__, wrapped.__doc__), (original.__name__, original.__doc__))
        self.assertTrue(inspect.iscoroutinefunction(wrapped))

    def test_a_function_without_the_parameter_stops_the_start(self):
        with self.assertRaises(SystemExit) as stop:
            homes.demoted(function_with("account"), "user")
        self.assertIn("takes no user", str(stop.exception))

    def test_a_condition_keeps_the_administrator_where_the_arguments_name_no_content_of_others(self):
        original = function_with("user")
        when = homes.DEMOTED_WHEN[("open_webui.utils.comments", "comment_resource")]
        wrapped = homes.demoted(lambda resource_type, resource_id, user, db: original(user=user), "user", when)
        alice = Model("u-alice", "admin")
        self.assertEqual(self.call(wrapped, "note", "n-bob", alice, None).role, "user")
        self.assertIs(self.call(wrapped, "model", "m-1", alice, None), alice)

    def test_the_socket_server_resolves_an_administrator_as_a_user(self):
        async def by_token(token, *, via_cookie=False):
            return {"t-alice": Model("u-alice", "admin"), "t-bob": Model("u-bob", "user")}.get(token)
        wrapped = homes.as_user_by_token(by_token)
        self.assertEqual(self.call(wrapped, "t-alice").role, "user")
        self.assertEqual(self.call(wrapped, "t-alice", via_cookie=True).role, "user")
        self.assertEqual(self.call(wrapped, "t-bob").role, "user")
        self.assertIsNone(self.call(wrapped, "t-none"))

    def test_the_override_of_the_verified_user_demotes_where_the_guard_says_so(self):
        fastapi = type(sys)("fastapi")
        fastapi.Depends = lambda dependency: dependency
        with mock.patch.dict(sys.modules, {"fastapi": fastapi}):
            verified = homes.verified_user(lambda user: user, object())
        alice = Model("u-alice", "admin")
        self.assertIs(self.call(verified, alice), alice)

        async def demoting():
            flag = homes.DEMOTE.set(True)
            try:
                return await verified(alice)
            finally:
                homes.DEMOTE.reset(flag)
        self.assertEqual(asyncio.run(demoting()).role, "user")

    def test_every_module_that_imported_the_function_calls_the_wrapper(self):
        original = function_with("user")
        defining, importing, other = (type(sys)(name) for name in ("defining", "importing", "other"))
        defining.index_file = importing.index_file = importing.renamed = original
        other.index_file = function_with("user")
        modules = {"defining": defining, "importing": importing, "other": other, "empty": None}
        homes.replace_everywhere(modules, [(original, homes.demoted(original, "user"))])
        for function in (defining.index_file, importing.index_file, importing.renamed):
            self.assertTrue(function.open_webui_homes_demoted)
        self.assertFalse(hasattr(other.index_file, "open_webui_homes_demoted"))


class Promoted(unittest.TestCase):
    """The functions of upstream that give the demoted administrator what he
    configures and his permissions, wrapped."""

    def call(self, function, *arguments, acting="u-alice", **keywords):
        async def run():
            administrator = homes.ADMINISTRATOR.set(acting)
            try:
                result = function(*arguments, **keywords)
                return await result if inspect.isawaitable(result) else result
            finally:
                homes.ADMINISTRATOR.reset(administrator)
        return asyncio.run(run())

    def test_a_connection_sees_the_demoted_administrator_as_administrator(self):
        wrapped = homes.promoted(function_with("user"), "user")
        self.assertEqual(self.call(wrapped, user=Model("u-alice", "user")).role, "admin")
        self.assertEqual(self.call(wrapped, "request", Model("u-alice", "user")).role, "admin")
        self.assertEqual(self.call(wrapped, user={"id": "u-alice", "role": "user"}), {"id": "u-alice", "role": "admin"})
        self.assertTrue(wrapped.open_webui_homes_promoted)

    def test_a_user_and_a_call_outside_a_request_of_an_administrator_stay_unchanged(self):
        wrapped = homes.promoted(function_with("user", synchronous=True), "user")
        bob = Model("u-bob", "user")
        self.assertIs(self.call(wrapped, user=bob), bob)
        alice = Model("u-alice", "user")
        self.assertIs(self.call(wrapped, user=alice, acting=None), alice)
        self.assertIsNone(self.call(wrapped, user=None))

    def test_a_function_without_the_account_stops_the_start(self):
        with self.assertRaises(SystemExit) as stop:
            homes.promoted(function_with("account"), "user")
        self.assertIn("takes no user", str(stop.exception))

    def test_the_demoted_administrator_holds_every_permission_and_keeps_every_limit(self):
        async def has_permission(user_id, permission_key, default_permissions={}, db=None):
            return False

        async def get_permissions(user_id, default_permissions, db=None):
            return {"workspace": {"models": False, "models_hidden": True},
                    "chat": {"file_upload": False, "temporary": True, "temporary_enforced": True},
                    "automations": {"max_count": 3}}
        allowed, permissions = homes.permitting(has_permission), homes.permitting(get_permissions)
        self.assertTrue(self.call(allowed, "u-alice", "workspace.models"))
        self.assertFalse(self.call(allowed, "u-bob", "workspace.models"))
        self.assertFalse(self.call(allowed, user_id="u-alice", permission_key="x", acting=None))
        # a switch that takes something away is never upstream's for an administrator
        self.assertFalse(self.call(allowed, "u-alice", "chat.temporary_enforced"))
        self.assertEqual(self.call(permissions, "u-alice", {}),
                         {"workspace": {"models": True, "models_hidden": False},
                          "chat": {"file_upload": True, "temporary": True, "temporary_enforced": False},
                          "automations": {"max_count": 3}})
        self.assertEqual(self.call(permissions, "u-bob", {})["workspace"], {"models": False, "models_hidden": True})

    def test_a_permission_check_that_is_no_coroutine_of_an_account_id_stops_the_start(self):
        def synchronous(user_id, permission_key):
            return False

        async def without_id(user, permission_key):
            return False
        for function in (synchronous, without_id):
            with self.subTest(function=function.__name__):
                with self.assertRaises(SystemExit) as stop:
                    homes.permitting(function)
                self.assertIn("would lose his permissions", str(stop.exception))

    def recorded(self):
        """upstream's table of the models, as open_webui.models.models, with the
        records of the models of the workspace of bob and alice."""
        package = types.SimpleNamespace(__path__=[])

        async def get_models_by_ids(ids, db=None):
            return [types.SimpleNamespace(id=model_id) for model_id in ids if model_id in ("m-bob", "m-alice")]
        table = types.SimpleNamespace(Models=types.SimpleNamespace(get_models_by_ids=get_models_by_ids))
        return mock.patch.dict(sys.modules, {"open_webui": package, "open_webui.models": package,
                                             "open_webui.models.models": table})

    def test_every_user_uses_a_model_without_a_record_and_a_model_with_one_by_its_grants(self):
        async def has_base_model_access(user_id, model_info, *, user_role=None, user_group_ids=None, db=None):
            return user_role == "admin"

        async def check_model_access(user, model_info, bypass_filter=False):
            raise PermissionError("Model not found")

        async def check_chat_model(user, model, model_info=None, db=None):
            raise PermissionError("Model not found")
        base = homes.without_record("open_webui.utils.access_control", "has_base_model_access",
                                    has_base_model_access)
        for user_id, acting in (("u-alice", "u-alice"), ("u-bob", None)):
            self.assertTrue(self.call(base, user_id, None, user_role="user", acting=acting))
        check = homes.without_record("open_webui.utils.access_control", "check_model_access", check_model_access)
        for user, acting in ((Model("u-alice", "user"), "u-alice"), (Model("u-bob", "user"), None)):
            self.assertIsNone(self.call(check, user, None, acting=acting))
        with self.assertRaises(PermissionError):
            self.call(check, Model("u-bob", "user"), object(), acting=None)
        chat = homes.without_record("open_webui.utils.models", "check_model_access", check_chat_model)
        bob = Model("u-bob", "user")
        with self.recorded():
            self.assertIsNone(self.call(chat, bob, {"id": "m-connection"}, acting=None))
            # a model with a record, given or read from the table, and a model of the
            # connection of another user stay upstream's
            for model, info in (({"id": "m-alice"}, None), ({"id": "m-alice"}, types.SimpleNamespace(id="m-alice")),
                                ({"id": "m-connection", "owner_id": "u-carol"}, None)):
                with self.subTest(model=model, info=info), self.assertRaises(PermissionError):
                    self.call(chat, bob, model, info, acting=None)

    def test_every_list_of_the_models_carries_the_models_without_a_record(self):
        async def get_filtered_models(models, user, db=None):
            # upstream's filter for a user: only a model with a record of his own
            items = models if isinstance(models, list) else models.get("data", models.get("models", []))
            return [item for item in items if (item.get("info") or {}).get("user_id") == user.id
                    or item.get("id", item.get("model")) == "m-alice"]
        bob = Model("u-bob", "user")
        listed = homes.without_record("open_webui.utils.models", "get_filtered_models", get_filtered_models)
        models = [{"id": "m-connection"}, {"id": "m-bob", "info": {"id": "m-bob", "user_id": "u-bob"}},
                  {"id": "m-alice", "info": {"id": "m-alice", "user_id": "u-alice"}},
                  {"id": "m-router", "info": {"name": "without a record"}}]
        self.assertEqual([model["id"] for model in self.call(listed, models, bob, acting=None)],
                         ["m-connection", "m-bob", "m-alice", "m-router"])
        frank = Model("u-frank", "user")
        self.assertEqual([model["id"] for model in self.call(listed, models, frank, acting=None)],
                         ["m-connection", "m-alice", "m-router"])
        for module, container, key in (("open_webui.routers.openai", "data", "id"),
                                       ("open_webui.routers.ollama", "models", "model")):
            with self.subTest(module=module), self.recorded():
                listed = homes.without_record(module, "get_filtered_models", get_filtered_models)
                models = {container: [{key: "m-connection"}, {key: "m-bob"}, {key: "m-alice"}]}
                self.assertEqual([model[key] for model in self.call(listed, models, frank, acting=None)],
                                 ["m-connection", "m-alice"])

    def test_a_model_check_without_its_parameters_stops_the_start(self):
        async def no_role(user_id, model_info):
            return True

        async def no_model(user):
            return None

        def synchronous(models, user, db=None):
            return models
        for module, name, function in (("open_webui.utils.access_control", "has_base_model_access", no_role),
                                       ("open_webui.utils.access_control", "check_model_access", no_model),
                                       ("open_webui.utils.models", "check_model_access", no_model),
                                       ("open_webui.utils.models", "get_filtered_models", synchronous)):
            with self.subTest(module=module, name=name):
                with self.assertRaises(SystemExit) as stop:
                    homes.without_record(module, name, function)
                self.assertIn("a user would lose the models of the connections", str(stop.exception))


class OwnData(unittest.TestCase):
    """The leaderboard and the overview of a model with the tags of the
    administrator alone, and the Open Terminal instances of other users."""

    def own(self, function, *arguments, own="u-alice"):
        async def run():
            token = homes.OWN.set(own)
            try:
                return await function(*arguments)
            finally:
                homes.OWN.reset(token)
        return asyncio.run(run())

    def test_the_leaderboard_carries_the_tags_of_the_administrator_alone_and_ranks_every_evaluation(self):
        def Feedback(id, data):
            return types.SimpleNamespace(id=id, data=data)
        evaluations = [Feedback("e-alice", {"model_id": "m", "rating": 1, "tags": ["lighthouse"]}),
                       Feedback("e-bob", {"model_id": "m", "rating": -1, "tags": ["harbour"]})]

        async def get_feedbacks_for_leaderboard(db=None):
            return list(evaluations)

        async def get_all_feedback_ids(db=None):
            return [types.SimpleNamespace(id="e-alice", user_id="u-alice"),
                    types.SimpleNamespace(id="e-bob", user_id="u-bob")]
        feedbacks = types.SimpleNamespace(get_all_feedback_ids=get_all_feedback_ids)
        wrapped = homes.own_tags(get_feedbacks_for_leaderboard, feedbacks)
        self.assertEqual([(item.id, item.data) for item in self.own(wrapped)],
                         [("e-alice", {"model_id": "m", "rating": 1, "tags": ["lighthouse"]}),
                          ("e-bob", {"model_id": "m", "rating": -1})])
        self.assertEqual(self.own(wrapped, own=None), evaluations)
        # upstream's evaluation of the leaderboard is a pydantic model, changed by model_copy
        copied = mock.Mock(data={"tags": ["harbour"], "rating": 1})
        homes.without_tags(copied)
        copied.model_copy.assert_called_once_with(update={"data": {"rating": 1}})

    def test_the_overview_of_a_model_counts_the_chats_of_the_administrator_alone(self):
        async def get_chat_ids_by_model_id(model_id, start_date=None, end_date=None, skip=0, limit=50, db=None):
            return ["c-alice", "c-bob", "c-gone"]

        async def get_owner_ids_by_chat_ids(chat_ids, db=None):
            return {"c-alice": "u-alice", "c-bob": "u-bob"}
        wrapped = homes.own_chats(get_chat_ids_by_model_id,
                                  types.SimpleNamespace(get_owner_ids_by_chat_ids=get_owner_ids_by_chat_ids))
        self.assertEqual(self.own(wrapped, "m"), ["c-alice"])
        self.assertEqual(self.own(wrapped, "m", own=None), ["c-alice", "c-bob", "c-gone"])

    def test_nobody_reaches_the_open_terminal_instance_of_another_user(self):
        async def has_machine_write_access(user, machine_id):
            return True
        refused = homes.no_instance_of_others(has_machine_write_access)
        self.assertFalse(asyncio.run(refused(Model("u-alice", "admin"), "template:c:t")))
        self.assertIs(refused.__wrapped__, has_machine_write_access)
        with self.assertRaises(SystemExit) as stop:
            homes.no_instance_of_others(lambda user, machine_id: True)
        self.assertIn("would reach the Open Terminal instances of other users", str(stop.exception))


class ReadableAsUser(unittest.TestCase):
    """upstream's get_item_access of the Socket.IO server, whose check of a note,
    a canvas or an artifact lets every administrator read it: refresh_access
    and join_room ask the check as for a user of the role user."""

    def setUp(self):
        ItemAccess = collections.namedtuple("ItemAccess", "rooms can_read event", defaults=(None,))
        self.access = {"u-bob", "u-carol"}
        test = self

        async def get_item_access(room):
            if room == "note:gone":
                return None

            async def can_read(user):
                return user.role == "admin" or user.id in test.access
            return ItemAccess([room, f"doc_{room}"], can_read)
        self.upstream = get_item_access
        self.wrapped = homes.readable_as_user(get_item_access)

    def readable(self, account, room="note:n-bob"):
        async def read():
            access = await self.wrapped(room)
            return await access.can_read(account)
        return asyncio.run(read())

    def readable_upstream(self, account):
        async def read():
            return await (await self.upstream("note:n-bob")).can_read(account)
        return asyncio.run(read())

    def test_an_administrator_without_access_cannot_read_the_note_of_another_user(self):
        self.assertTrue(self.readable_upstream(Model("u-alice", "admin")))
        self.assertFalse(self.readable(Model("u-alice", "admin")))

    def test_an_administrator_with_access_and_the_owner_read_it(self):
        self.assertTrue(self.readable(Model("u-carol", "admin")))
        self.assertTrue(self.readable(Model("u-bob", "user")))
        self.assertFalse(self.readable(Model("u-frank", "user")))

    def test_the_rooms_and_the_event_stay_as_upstream_returns_them(self):
        access = asyncio.run(self.wrapped("canvas:c1"))
        self.assertEqual((access.rooms, access.event), (["canvas:c1", "doc_canvas:c1"], None))

    def test_an_item_upstream_does_not_find_stays_none(self):
        self.assertIsNone(asyncio.run(self.wrapped("note:gone")))

    def test_the_wrapper_is_marked_and_keeps_upstream(self):
        self.assertTrue(self.wrapped.open_webui_homes_demoted)
        self.assertIs(self.wrapped.__wrapped__, self.upstream)


class Backend(Store):
    """A stand-in for the storage of the package open_webui and for the
    middleware of starlette, which the host has not installed."""

    def setUp(self):
        super().setUp()
        backend = tempfile.TemporaryDirectory()
        self.addCleanup(backend.cleanup)
        base = self.backend = pathlib.Path(backend.name)
        for directory in ("open_webui", "open_webui/storage", "open_webui/utils", "open_webui/utils/access_control",
                          "open_webui/models", "open_webui/routers", "open_webui/retrieval",
                          "starlette", "fastapi", "fastapi/security"):
            (base / directory).mkdir(parents=True)
            (base / directory / "__init__.py").write_text("")
        (base / "open_webui" / "constants.py").write_text(
            "class ERROR_MESSAGES:\n    EMPTY_CONTENT = 'The content provided is empty.'\n"
            "    NOT_FOUND = 'We could not find what you were looking for :/'\n"
            "    ACCESS_PROHIBITED = 'You do not have permission to access this resource.'\n")
        # the accounts, tokens and files of the requests the guard checks: a
        # token is signed when it is a key of SIGNED; RESOLVED keeps each token
        # with whether the guard said it came from the cookie
        (base / "open_webui" / "utils" / "auth.py").write_text(
            "SIGNED, ACCOUNTS, RESOLVED = {}, {}, []\n"
            "def decode_token(token):\n    return SIGNED.get(token)\n"
            "async def get_verified_user_by_token(token, *, via_cookie=False):\n"
            "    RESOLVED.append((token, via_cookie))\n"
            "    claims = SIGNED.get(token)\n    return ACCOUNTS.get(claims.get('id')) if claims else None\n")
        (base / "open_webui" / "models" / "users.py").write_text(
            "from open_webui.utils import auth\n"
            "class Users:\n    keys, active = {}, []\n"
            "    @staticmethod\n    async def get_user_by_api_key(key):\n        return Users.keys.get(key)\n"
            "    @staticmethod\n    async def get_user_by_id(id):\n        return auth.ACCOUNTS.get(id)\n"
            "    @staticmethod\n    async def update_last_active_by_id(id):\n        Users.active.append(id)\n")
        (base / "open_webui" / "models" / "files.py").write_text(
            "class Files:\n    owners = {}\n"
            "    @staticmethod\n    async def get_owner_ids_by_file_ids(ids):\n"
            "        return {id: Files.owners[id] for id in ids if id in Files.owners}\n")
        (base / "open_webui" / "utils" / "access_control" / "files.py").write_text(
            "async def has_access_to_file(file_id, access_type, user):\n    return False\n")
        # the notes, folders, channels and chats of the requests: a resource is
        # (id, owner, type), a grant (user, id, permission), as upstream's models
        # and access checks answer for a user of the role user
        for kind, function in (("notes", "get_note_by_id"), ("folders", "get_folder_by_id")):
            (base / "open_webui" / "models" / f"{kind}.py").write_text(
                f"class {kind.capitalize()}:\n    items = {{}}\n"
                f"    @staticmethod\n    async def {function}(id, db=None):\n"
                f"        return {kind.capitalize()}.items.get(id)\n")
        (base / "open_webui" / "models" / "channels.py").write_text(
            "class Channels:\n    items, members = {}, set()\n"
            "    @staticmethod\n    async def get_channel_by_id(id, db=None):\n        return Channels.items.get(id)\n"
            "    @staticmethod\n    async def is_user_channel_member(channel_id, user_id, db=None):\n"
            "        return (user_id, channel_id) in Channels.members\n")
        (base / "open_webui" / "models" / "chats.py").write_text(
            "class Chats:\n    folders = {}\n"
            "    @staticmethod\n    async def get_chat_folder_id(chat_id, user_id, db=None):\n"
            "        return Chats.folders.get((chat_id, user_id))\n")
        (base / "open_webui" / "utils" / "access_control" / "grants.py").write_text("GRANTS = set()\n")
        # the prompts and evaluations, their grants as upstream's AccessGrants answers,
        # and the collections of the vectors a user may change
        for module, kind, function in (("prompts", "prompts", "get_prompt_by_id"),
                                       ("feedbacks", "feedbacks", "get_feedback_by_id"),
                                       ("calendar", "calendars", "get_calendar_by_id"),
                                       ("models", "models", "get_model_by_id"),
                                       ("knowledge", "knowledges", "get_knowledge_by_id")):
            (base / "open_webui" / "models" / f"{module}.py").write_text(
                f"class {kind.capitalize()}:\n    items = {{}}\n"
                f"    @staticmethod\n    async def {function}(id, db=None):\n"
                f"        return {kind.capitalize()}.items.get(id)\n")
        (base / "open_webui" / "models" / "access_grants.py").write_text(
            "from open_webui.utils.access_control.grants import GRANTS\n"
            "class AccessGrants:\n"
            "    @staticmethod\n"
            "    async def has_access(user_id, resource_type, resource_id, permission='read', user_group_ids=None,\n"
            "                         db=None):\n"
            "        return (user_id, resource_id, permission) in GRANTS\n")
        (base / "open_webui" / "retrieval" / "utils.py").write_text(
            "from open_webui.utils.access_control.grants import GRANTS\n"
            "async def has_access_to_collection(collection_name, user, access_type):\n"
            "    return (user.id, collection_name, access_type) in GRANTS\n")
        for kind, function, extra in (("notes", "has_note_access", "permission='read', db=None"),
                                      ("folders", "has_folder_access", "permission, db")):
            (base / "open_webui" / "utils" / "access_control" / f"{kind}.py").write_text(
                "from open_webui.utils.access_control.grants import GRANTS\n"
                f"async def {function}(user_id, resource, {extra}):\n"
                "    return resource.user_id == user_id or (user_id, resource.id, permission) in GRANTS\n")
        (base / "open_webui" / "routers" / "channels.py").write_text(
            "from open_webui.utils.access_control.grants import GRANTS\n"
            "async def channel_has_access(user_id, channel, permission='read', strict=True, db=None):\n"
            "    return (user_id, channel.id, permission) in GRANTS\n")
        (base / "fastapi" / "__init__.py").write_text(
            "class HTTPException(Exception):\n"
            "    def __init__(self, status_code, detail=None):\n"
            "        self.status_code, self.detail = status_code, detail\n"
            "def Depends(dependency):\n    return dependency\n")
        # fastapi.security.utils.get_authorization_scheme_param of FastAPI, as it stands there
        (base / "fastapi" / "security" / "utils.py").write_text(
            "def get_authorization_scheme_param(authorization_header_value):\n"
            "    if not authorization_header_value:\n        return '', ''\n"
            "    scheme, _, param = authorization_header_value.partition(' ')\n    return scheme, param\n")
        (base / "starlette" / "requests.py").write_text(
            "from http.cookies import SimpleCookie\n"
            "class Headers(dict):\n"
            "    def get(self, name, default=None):\n        return super().get(name.lower(), default)\n"
            "class Request:\n"
            "    def __init__(self, scope, receive=None):\n"
            "        self.scope = scope\n"
            "        self.headers = Headers((key.decode().lower(), value.decode())\n"
            "                               for key, value in scope.get('headers', []))\n"
            "        self.cookies = {name: morsel.value for name, morsel in\n"
            "                        SimpleCookie(self.headers.get('cookie') or '').items()}\n"
            "        self.state = scope['state']\n")
        (base / "open_webui" / "storage" / "provider.py").write_text(
            "import abc\n"
            "class StorageProvider(abc.ABC):\n"
            "    @abc.abstractmethod\n    def upload_file(self, file, filename, tags): ...\n"
            "    @abc.abstractmethod\n    def get_file(self, file_path): ...\n"
            "    @abc.abstractmethod\n    def delete_file(self, file_path): ...\n"
            "    @abc.abstractmethod\n    def delete_all_files(self): ...\n"
            "class LocalStorageProvider(StorageProvider):\n"
            "    def upload_file(self, file, filename, tags): ...\n"
            "    def get_file(self, file_path): ...\n"
            "    def delete_file(self, file_path): ...\n"
            "    def delete_all_files(self): ...\n"
            "Storage = LocalStorageProvider()\n")
        (base / "starlette" / "middleware.py").write_text(
            "class Middleware:\n    def __init__(self, cls):\n        self.cls = cls\n")
        (base / "starlette" / "responses.py").write_text(
            "import json\n"
            "class JSONResponse:\n"
            "    def __init__(self, content, status_code):\n"
            "        self.content, self.status_code = content, status_code\n"
            "    async def __call__(self, scope, receive, send):\n"
            "        await send({'type': 'http.response.start', 'status': self.status_code})\n"
            "        await send({'type': 'http.response.body', 'body': json.dumps(self.content).encode()})\n")
        sys.path.insert(0, backend.name)
        self.addCleanup(sys.path.remove, backend.name)
        self.addCleanup(lambda: [sys.modules.pop(name) for name in list(sys.modules)
                                 if name.split(".")[0] in ("open_webui", "starlette", "fastapi")])
        self.provider = homes.storage_provider(self.store)

    def test_an_upload_lands_in_the_home_of_the_account_of_its_tags(self):
        tags = {"OpenWebUI-User-Id": "u-alice", "OpenWebUI-User-Email": "alice@e2e.test"}
        size, path = self.provider.upload_file(io.BytesIO(b"harbour"), ALICE_FILE, tags)
        self.assertEqual((size, path), (7, str(self.root / "alice" / "ai" / "open-webui" / ALICE_FILE)))
        self.assertEqual(pathlib.Path(self.provider.get_file(path)).read_bytes(), b"harbour")

    def test_a_file_of_an_artifact_lands_in_the_home_of_the_owner_of_the_artifact_whoever_edits_it(self):
        # upstream stores the files and the picture of an artifact without tags
        stored = {"a-bob": types.SimpleNamespace(id="a-bob", user_id="u-bob")}

        class Artifacts:
            @staticmethod
            async def get_artifact_by_id(id, db=None):
                return stored.get(id)
        provider = self.provider

        async def apply_operations(artifact_id, files, operations, request, user, metadata):
            return provider.upload_file(io.BytesIO(b"page"), f"artifact_{artifact_id}_{BOB_FILE}", {})

        async def set_artifact_preview(artifact, version_id, data):
            return provider.upload_file(io.BytesIO(data), f"artifact_{artifact.id}_{ALICE_FILE}", {})
        operations = homes.uploading_for_owner(apply_operations, Artifacts, homes.operations_owner)
        preview = homes.uploading_for_owner(set_artifact_preview, Artifacts, homes.preview_owner)
        alice = types.SimpleNamespace(id="u-alice", role="admin")
        folder = self.root / "bob" / "ai" / "open-webui"
        # alice edits bob's artifact, which she was given; its files stay in bob's home
        self.assertEqual(asyncio.run(operations("a-bob", [], [], None, alice, {})),
                         (4, str(folder / f"artifact_a-bob_{BOB_FILE}")))
        self.assertEqual(asyncio.run(preview(stored["a-bob"], "v1", b"png")),
                         (3, str(folder / f"artifact_a-bob_{ALICE_FILE}")))
        # a new artifact is the account's that creates it
        self.assertEqual(asyncio.run(operations("a-new", [], [], None, alice, {})),
                         (4, str(self.root / "alice" / "ai" / "open-webui" / f"artifact_a-new_{BOB_FILE}")))
        # outside these functions an upload without tags names no account
        with self.assertRaises(homes.Refused):
            self.provider.upload_file(io.BytesIO(b"x"), ALICE_FILE, {})

    def test_an_empty_upload_is_refused_as_upstream_refuses_it(self):
        with self.assertRaises(ValueError) as refusal:
            self.provider.upload_file(io.BytesIO(b""), ALICE_FILE, {"OpenWebUI-User-Id": "u-alice"})
        self.assertEqual(str(refusal.exception), "The content provided is empty.")

    def test_an_upload_without_an_account_is_refused(self):
        with self.assertRaises(homes.Refused):
            self.provider.upload_file(io.BytesIO(b"x"), ALICE_FILE, {})
        self.assertEqual(self.listing(self.root), ["alice", "bob"])

    def test_deleting_all_files_keeps_every_file(self):
        path = self.store.write("u-bob", BOB_FILE, b"river")
        (self.legacy / ALICE_FILE).write_bytes(b"harbour")
        with self.assertLogs("open_webui_homes", "INFO"):
            self.provider.delete_all_files()
        self.assertTrue(os.path.exists(path))
        self.assertTrue((self.legacy / ALICE_FILE).exists())

    def test_the_storage_of_upstream_is_replaced_before_the_application_imports_it(self):
        import open_webui.storage.provider as provider
        before = provider.Storage
        upstream = homes.install({homes.HOMES: str(self.root)}, str(self.legacy))
        self.assertIs(upstream, before)
        self.assertEqual(type(provider.Storage).__name__, "HomesStorageProvider")
        self.assertIsNot(provider.Storage, before)

    def modules(self, storage):
        """The modules of upstream the guard reads: files with its storage, knowledge with its
        delete, audio with its cache directory, the authentication with its
        dependencies, the Socket.IO server and the notes with what the guard
        wraps there, and every module with a function the homes wrap."""
        modules = {name: type(sys)(name) for name in {module for module, _, _ in homes.DEMOTED}
                   | set(homes.GUARDED_MODULES) | {"open_webui.models.auths", "open_webui.utils.oauth"}}
        modules["open_webui.routers.files"].Storage = storage

        async def delete_file_resource(file, db):
            return True
        modules["open_webui.routers.knowledge"].delete_file_resource = delete_file_resource
        modules["open_webui.routers.audio"].CACHE_DIR = self.path / "data" / "cache"
        modules["open_webui.routers.audio"].SPEECH_CACHE_DIR = self.path / "data" / "cache" / "audio" / "speech"
        modules["open_webui.routers.openai"].CACHE_DIR = self.path / "data" / "cache"
        marker = modules["open_webui.retrieval.loaders.datalab_marker"]
        marker.UPLOAD_DIR = self.legacy
        marker.DatalabMarkerLoader = type("DatalabMarkerLoader", (), {"load": lambda self: []})
        for name in ("get_verified_user", "get_admin_user", "get_current_user"):
            setattr(modules["open_webui.utils.auth"], name, function_with("user", synchronous=True))
        modules["open_webui.utils.auth"].decode_token = lambda token: None
        # upstream's host of the machines on the computer of Open WebUI
        modules[homes.LOCAL_HOST].MachineError = type("MachineError", (Exception,), {})
        modules[homes.LOCAL_HOST].LocalHost = type("LocalHost", (), {})
        # upstream's artifacts: the functions that store their files and serve their page
        artifacts = modules["open_webui.utils.artifacts"]

        async def apply_operations(artifact_id, files, operations, request, user, metadata):
            return files

        async def set_artifact_preview(artifact, version_id, data):
            return None

        async def get_artifact_page(token, path):
            return path

        async def has_artifact_access(user_id, artifact, permission="read", db=None):
            return False
        for function in (apply_operations, set_artifact_preview, get_artifact_page):
            setattr(artifacts, function.__name__, function)
        artifacts.Artifacts = types.SimpleNamespace(get_artifact_by_id=None)
        modules["open_webui.utils.access_control.artifacts"].has_artifact_access = has_artifact_access

        # the runs in the background, each with the parameter that names its account
        async def _execute_automation(app, automation, variables, trigger):
            return automation

        async def execute_due_timer(app, timer_id, claim_id=None):
            return timer_id

        async def process_pending_internal_messages(source_request, parent_chat_id, user_id, run, reply_id=None):
            return user_id
        for module, function in (("open_webui.utils.automations", _execute_automation),
                                 ("open_webui.utils.timers", execute_due_timer),
                                 ("open_webui.utils.subagents", process_pending_internal_messages)):
            setattr(modules[module], function.__name__, function)
        for name in homes.SOCKET_NAMES:
            setattr(modules["open_webui.socket.main"], name, function_with("user"))

        # the access of the Socket.IO server to the item of a room, and the
        # resolution of a token with where it came from
        async def get_item_access(room):
            return None

        async def get_verified_user_by_token(token, *, via_cookie=False):
            return None
        modules["open_webui.socket.main"].get_item_access = get_item_access
        modules["open_webui.socket.main"].ItemAccess = collections.namedtuple("ItemAccess", "rooms can_read event")
        modules["open_webui.utils.auth"].get_verified_user_by_token = get_verified_user_by_token

        # upstream's Socket.IO server, with its sessions and the handlers of its events
        async def get_session(sid):
            return {"user": {"id": sid}}

        async def connect(sid, environ, auth=None):
            return sid
        modules["open_webui.socket.main"].sio = types.SimpleNamespace(get_session=get_session,
                                                                      handlers={"/": {"connect": connect}})
        for module, name, parameter in homes.DEMOTED + homes.PROMOTED:
            setattr(modules[module], name, function_with(parameter))
        # upstream's permissions: no switch for anybody, and a limit that is no switch
        access_control = modules["open_webui.utils.access_control"]

        async def has_permission(user_id, permission_key, default_permissions={}, db=None):
            return False

        async def get_permissions(user_id, default_permissions, db=None):
            return {"workspace": {"models": False, "knowledge": False}, "chat": {"file_upload": False},
                    "automations": {"max_count": 3}}

        # a model without a record is an administrator's, and the base models of a
        # chain without a record as well
        async def has_base_model_access(user_id, model_info, *, user_role=None, user_group_ids=None, db=None):
            return user_role == "admin"

        async def check_model_access(user, model_info, bypass_filter=False):
            if model_info is None and user.role != "admin":
                raise PermissionError("Model not found")
        for function in (has_permission, get_permissions, has_base_model_access, check_model_access):
            setattr(access_control, function.__name__, function)

        # the check of a model of a chat, and the lists of the models of /api/models and of the routers
        # of the connections, one function of upstream in each module
        async def check_chat_model(user, model, model_info=None, db=None):
            return user
        modules["open_webui.utils.models"].check_model_access = check_chat_model

        def filtering():
            async def get_filtered_models(models, user, db=None):
                return models
            return get_filtered_models
        for module in ("open_webui.utils.models", "open_webui.routers.openai", "open_webui.routers.ollama"):
            modules[module].get_filtered_models = filtering()

        # the check that lets whoever may change a machine reach the instances of other users on it
        async def has_machine_write_access(user, machine_id):
            return True
        modules["open_webui.utils.machines"].has_machine_write_access = has_machine_write_access

        # the evaluations of the leaderboard, the chats of a model, and their owners
        async def get_feedbacks_for_leaderboard(db=None):
            return []

        async def get_all_feedback_ids(db=None):
            return []

        async def get_chat_ids_by_model_id(model_id, start_date=None, end_date=None, skip=0, limit=50, db=None):
            return []

        async def get_owner_ids_by_chat_ids(chat_ids, db=None):
            return {}
        modules["open_webui.models.feedbacks"].Feedbacks = types.SimpleNamespace(
            get_feedbacks_for_leaderboard=get_feedbacks_for_leaderboard, get_all_feedback_ids=get_all_feedback_ids)
        modules["open_webui.models.chat_messages"].ChatMessages = types.SimpleNamespace(
            get_chat_ids_by_model_id=get_chat_ids_by_model_id)
        modules["open_webui.models.chats"].Chats = types.SimpleNamespace(
            get_owner_ids_by_chat_ids=get_owner_ids_by_chat_ids)

        # upstream's match of a webhook to an event, as events.py builds it, and the teams of an account
        async def event_webhook_matches(webhook, event):
            targets = webhook.get("targets")
            return targets is None or bool({target["id"] for target in targets} & event_user_ids(event)) \
                or not targets and not event_user_ids(event)

        def event_user_ids(event):
            return set(event.user_ids)
        modules["open_webui.events"].event_webhook_matches = event_webhook_matches
        modules["open_webui.events"].event_user_ids = event_user_ids

        # upstream's lookup of the creator of a webhook in routers/channels.py, and its route
        async def get_verified_user_by_id(user_id):
            return {"u-alice": types.SimpleNamespace(id="u-alice", role="admin"),
                    "u-bob": types.SimpleNamespace(id="u-bob", role="user")}.get(user_id)

        async def post_webhook_message(request, webhook_id, token, form_data, db=None):
            return webhook_id
        modules["open_webui.routers.channels"].get_verified_user_by_id = get_verified_user_by_id
        modules["open_webui.routers.channels"].post_webhook_message = post_webhook_message

        async def get_team_ids_by_member_id(user_id, db=None):
            return {"team-alice"} if user_id == "u-alice" else set()
        modules["open_webui.models.teams"].Teams = types.SimpleNamespace(
            get_team_ids_by_member_id=get_team_ids_by_member_id)

        # upstream's filters of a pipelines server, which record the payload they
        # receive; a caller imports a filter by its name, as utils/chat.py does
        self.filtered = []
        modules.setdefault("open_webui.utils.chat", type(sys)("open_webui.utils.chat"))

        def pipeline_filter(name):
            async def process(request, payload, user, models):
                self.filtered.append((name, payload))
                return {**payload, "filtered": name}
            return process
        for name in homes.PIPELINE_FILTERS:
            process = pipeline_filter(name)
            setattr(modules["open_webui.routers.pipelines"], name, process)
            setattr(modules["open_webui.utils.chat"], name, process)

        async def comment_resource(resource_type=None, resource_id=None, user=None, db=None):
            return user
        modules["open_webui.utils.comments"].comment_resource = comment_resource
        # upstream's Users, an instance of UsersTable, with the accounts and their subjects
        accounts = {}

        async def get_user_by_id(id, db=None):
            return accounts.get(id)

        # upstream keeps every other key of the provider beside the subject (models/users.py)
        async def update_user_oauth_by_id(id, provider, sub, db=None):
            oauth = dict(accounts[id].oauth or {})
            oauth[provider] = {**(oauth.get(provider) or {}), "sub": str(sub)}
            accounts[id].oauth = oauth
            return accounts[id]

        async def get_user_by_oauth_sub(provider, sub, db=None):
            return next((account for account in accounts.values()
                         if str(homes.subject_of(account.oauth, provider)) == str(sub)), None)
        modules["open_webui.models.users"].Users = types.SimpleNamespace(
            accounts=accounts, get_user_by_id=get_user_by_id, update_user_oauth_by_id=update_user_oauth_by_id,
            get_user_by_oauth_sub=get_user_by_oauth_sub)

        # upstream's Auths, which inserts a new account with the subjects of its sign-in
        async def insert_new_auth(email, password, name, profile_image_url="/user.png", role="pending", oauth=None,
                                  db=None):
            accounts[f"u-{name}"] = types.SimpleNamespace(id=f"u-{name}", email=email, oauth=oauth)
            return accounts[f"u-{name}"]
        modules["open_webui.models.auths"].Auths = types.SimpleNamespace(insert_new_auth=insert_new_auth)

        # upstream's OAuthManager: the callback takes the token of the identity
        # provider, whose ID token carries the claims of the request, and then
        # runs the step of the request, as upstream looks up, binds or creates
        # the account; the client of a provider answers the user info of an
        # access token with the claims in userinfo
        class Client:
            def __init__(self, claims):
                self.claims, self.name = claims, "oidc-client"

            async def userinfo(self, token=None):
                return self.claims

        class OAuthManager:
            userinfo = None

            async def _get_oidc_token(self, request, provider):
                return {"userinfo": request["claims"]} if request["claims"] is not None else {}

            async def handle_callback(self, request, provider, response, db=None):
                await self._get_oidc_token(request, provider)
                return await request["step"]()

            def get_client(self, provider_name):
                return Client(self.userinfo)
        modules["open_webui.utils.oauth"].OAuthManager = OAuthManager

        # upstream's token exchange, which the router of routers/auths.py serves at
        # POST /api/v1/auths/oauth/{provider}/token/exchange
        async def token_exchange(request, response, provider, form_data, db=None):
            return provider
        modules.setdefault("open_webui.routers.auths", type(sys)("open_webui.routers.auths"))
        modules["open_webui.routers.auths"].token_exchange = token_exchange
        return modules

    def app(self, modules, *paths):
        """An application of FastAPI with the routes of paths, each resolving the account
        through get_verified_user of modules, the route of upstream's token exchange
        last, and the middleware of upstream."""
        dependency = modules["open_webui.utils.auth"].get_verified_user
        routes = [types.SimpleNamespace(path=path, dependant=types.SimpleNamespace(dependencies=[
            types.SimpleNamespace(call=object(), dependencies=[types.SimpleNamespace(call=dependency,
                                                                                     dependencies=[])])]))
                  for path in paths or ("/api/v1/notes/{id}", "/api/v1/folders/", "/api/v1/channels/{id}",
                                        "/api/v1/prompts/id/{prompt_id}", "/api/v1/evaluations/feedback/{id}",
                                        "/api/v1/calendars/{calendar_id}", "/api/v1/models/model")]
        exchange = modules["open_webui.routers.auths"].token_exchange
        routes.append(types.SimpleNamespace(path="/api/v1/auths/oauth/{provider}/token/exchange", methods={"POST"},
                                            endpoint=exchange,
                                            dependant=types.SimpleNamespace(call=exchange, dependencies=[])))
        return type("App", (), {"user_middleware": [], "dependency_overrides": {}, "routes": routes})()

    def test_every_function_that_gives_an_administrator_the_files_of_others_is_wrapped(self):
        modules = self.modules(self.provider)
        middleware = modules["open_webui.utils.middleware"] = type(sys)("open_webui.utils.middleware")
        middleware.get_sources_from_items = modules["open_webui.retrieval.utils"].get_sources_from_items
        homes.guard(self.app(modules), object(), modules)
        self.assertGreaterEqual(len(homes.DEMOTED), 23)
        for module, name, parameter in homes.DEMOTED:
            with self.subTest(function=f"{module}.{name}"):
                function = getattr(modules[module], name)
                self.assertTrue(function.open_webui_homes_demoted)
                note = {"resource_type": "note"} if name == "comment_resource" else {}
                account = asyncio.run(function(**note, **{parameter: Model("u-alice", "admin")}))
                self.assertEqual((account.id, account.role), ("u-alice", "user"))
        self.assertIs(middleware.get_sources_from_items, modules["open_webui.retrieval.utils"].get_sources_from_items)

    def stopped(self, modules, upstream=None, app=None):
        """The text the start stops with; the application stays unchanged."""
        app = app or self.app(modules)
        with self.assertRaises(SystemExit) as stop:
            homes.guard(app, upstream or object(), modules)
        self.assertEqual((app.user_middleware, app.dependency_overrides), ([], {}))
        return str(stop.exception)

    def test_without_a_function_the_homes_wrap_the_start_stops(self):
        modules = self.modules(self.provider)
        del modules["open_webui.routers.retrieval"].index_file
        self.assertIn("open_webui.routers.retrieval has no index_file", self.stopped(modules))

    def test_a_module_that_took_the_storage_of_upstream_stops_the_start(self):
        upstream = object()
        self.assertIn("open_webui.routers.files took upstream's storage",
                      self.stopped(self.modules(upstream), upstream))

    def test_a_module_that_loads_its_attributes_on_access_stays_unloaded(self):
        """transformers loads a submodule on the first access to a name it lacks, and the
        submodule needs torch, which the image leaves out: the search for upstream's
        storage reads only what each module holds itself."""
        class Lazy(type(sys)):
            def __getattr__(self, name):
                raise ModuleNotFoundError("No module named 'torch'")
        modules = self.modules(self.provider)
        modules["transformers"] = Lazy("transformers")
        app = self.app(modules)
        homes.guard(app, object(), modules)
        self.assertIs(app.user_middleware[-1].cls, homes.Guard)

    def test_the_routes_of_an_included_router_are_checked_as_fastapi_0_163_keeps_them(self):
        """FastAPI from 0.163 keeps each included router as one entry of app.routes, and
        fastapi.routing.iter_route_contexts yields its routes with their full paths."""
        (self.backend / "fastapi" / "routing.py").write_text(
            "def iter_route_contexts(routes):\n"
            "    for route in routes:\n"
            "        yield from getattr(route, 'included', [route])\n")
        modules = self.modules(self.provider)
        app = self.app(modules)
        app.routes = [types.SimpleNamespace(path="", included=app.routes)]
        homes.guard(app, object(), modules)
        self.assertIs(app.user_middleware[-1].cls, homes.Guard)
        app = self.app(modules)
        app.routes[0].dependant.dependencies = []
        app.routes = [types.SimpleNamespace(path="", included=app.routes)]
        self.assertIn("the route /api/v1/notes/{id} takes the account without get_verified_user",
                      self.stopped(modules, app=app))

    def test_the_guard_is_the_innermost_middleware(self):
        modules = self.modules(self.provider)
        app = self.app(modules)
        app.user_middleware.append("upstream")
        homes.guard(app, object(), modules)
        self.assertEqual(app.user_middleware[0], "upstream")
        self.assertIs(app.user_middleware[-1].cls, homes.Guard)

    def test_the_delete_of_the_files_of_a_knowledge_base_keeps_the_files_of_others(self):
        modules = self.modules(self.provider)
        upstream = modules["open_webui.routers.knowledge"].delete_file_resource
        homes.guard(self.app(modules), object(), modules)
        wrapped = modules["open_webui.routers.knowledge"].delete_file_resource
        self.assertIsNot(wrapped, upstream)
        self.assertEqual(wrapped.__qualname__, "keep_files_of_others.<locals>.guarded")

    def test_a_sign_in_takes_over_no_account_that_carries_another_subject(self):
        modules = self.modules(self.provider)
        homes.guard(self.app(modules), object(), modules)
        users = modules["open_webui.models.users"].Users
        users.accounts.update({
            "u-carol": types.SimpleNamespace(id="u-carol", oauth={"oidc": {"sub": "carol"}}),
            "u-frank": types.SimpleNamespace(id="u-frank", oauth=None),
            "u-legacy": types.SimpleNamespace(id="u-legacy", oauth={"oidc": {"sub": 123}}),
        })
        with self.assertLogs("open_webui_homes", "WARNING"):
            with self.assertRaises(Exception) as refusal:
                asyncio.run(users.update_user_oauth_by_id("u-carol", "oidc", "mallory", db=None))
        self.assertEqual(refusal.exception.status_code, 403)
        self.assertEqual(users.accounts["u-carol"].oauth, {"oidc": {"sub": "carol"}})
        # the merge by e-mail adopts an account without a subject, as the one of the trusted header
        self.assertEqual(asyncio.run(users.update_user_oauth_by_id("u-frank", "oidc", "frank")).oauth,
                         {"oidc": {"sub": "frank"}})
        # upstream repairs a subject stored as a number, and the same subject again changes nothing
        for account, sub in (("u-legacy", "123"), ("u-carol", "carol")):
            self.assertEqual(asyncio.run(users.update_user_oauth_by_id(account, "oidc", sub)).oauth["oidc"]["sub"],
                             sub)
        # an account with a subject of OpenID Connect is bound to no other provider
        for provider in ("google", "saml"):
            with self.subTest(provider=provider), self.assertLogs("open_webui_homes", "WARNING"):
                with self.assertRaises(Exception) as refusal:
                    asyncio.run(users.update_user_oauth_by_id("u-carol", provider, "carol"))
                self.assertEqual(refusal.exception.status_code, 403)
        self.assertEqual(users.accounts["u-carol"].oauth, {"oidc": {"sub": "carol"}})
        # an account without one keeps upstream's binding to another provider
        users.accounts["u-grace"] = types.SimpleNamespace(id="u-grace", oauth=None)
        for _ in range(2):
            self.assertEqual(asyncio.run(users.update_user_oauth_by_id("u-grace", "google", "g1")).oauth,
                             {"google": {"sub": "g1"}})

    def signed_in(self, manager, claims, step):
        """The step of upstream's OAuth callback whose ID token carries claims, None for a token without one."""
        return asyncio.run(manager.handle_callback({"claims": claims, "step": step}, "oidc", None))

    def guarded_sign_in(self):
        """Upstream's accounts and OAuth callback, as the guard installs them;
        self.records holds the column oauth of the accounts."""
        modules = self.modules(self.provider)
        homes.guard(self.app(modules), object(), modules)
        users = modules["open_webui.models.users"].Users
        self.records = Records(users.accounts)
        patcher = mock.patch.object(homes, "Records", lambda: self.records, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        return users, modules["open_webui.models.auths"].Auths, modules["open_webui.utils.oauth"].OAuthManager()

    def exchanged(self, manager, userinfo, step, method="POST", path="/api/v1/auths/oauth/oidc/token/exchange"):
        """What step answers in upstream's token exchange behind the guard, after
        the client of the provider fetched the user info of the access token,
        whose claims are userinfo."""
        manager.userinfo = userinfo
        outcome = []

        async def application(scope, receive, send):
            await manager.get_client("oidc").userinfo(token={"access_token": "token", "token_type": "Bearer"})
            outcome.append(await step())

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            pass
        scope = {"type": "http", "method": method, "path": path, "state": types.SimpleNamespace(),
                 "query_string": b"", "headers": []}
        asyncio.run(homes.Guard(application)(scope, receive, send))
        return outcome[0]

    def test_a_sign_in_whose_claim_sub_is_the_subject_of_the_account_takes_the_user_name(self):
        """The account made before the homes carries the claim `sub` of the identity
        provider as its subject; the merge by e-mail binds it to the user name when
        the ID token of that sign-in carries that claim `sub`."""
        users, _, manager = self.guarded_sign_in()
        users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", oauth={"oidc": {"sub": HASHED}})
        with self.assertLogs("open_webui_homes", "INFO") as logged:
            account = self.signed_in(manager, {"sub": HASHED, "preferred_username": "marc"},
                                     lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marc", db=None))
        self.assertEqual(account.oauth, {"oidc": {"sub": "marc", "idp_sub": HASHED}})
        self.assertIs(users.accounts["u-marc"], account)
        # the subject and the claim in one write
        self.assertEqual(self.records.writes, ["u-marc"])
        self.assertTrue(any("u-marc" in line and HASHED in line and "marc" in line for line in logged.output),
                        logged.output)
        # the next sign-in finds it by the user name and keeps it as it is
        self.assertIs(self.signed_in(manager, {"sub": HASHED}, lambda: users.get_user_by_oauth_sub("oidc", "marc")),
                      account)
        self.assertEqual(account.oauth, {"oidc": {"sub": "marc", "idp_sub": HASHED}})

    def test_a_sign_in_without_the_claim_sub_of_the_account_keeps_its_subject(self):
        users, _, manager = self.guarded_sign_in()
        stored = {"oidc": {"sub": HASHED}}
        users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", oauth=copy.deepcopy(stored))
        for claims in ({"sub": OTHER_HASHED}, {"preferred_username": "marc"}, None):
            with self.subTest(claims=claims), self.assertLogs("open_webui_homes", "WARNING") as logged:
                with self.assertRaises(Exception) as refusal:
                    self.signed_in(manager, claims, lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marc"))
                self.assertEqual((refusal.exception.status_code, refusal.exception.detail),
                                 (403, homes.REBIND_REFUSED))
                self.assertTrue(any("u-marc" in line and HASHED in line and "marc" in line
                                    for line in logged.output), logged.output)
                self.assertEqual(users.accounts["u-marc"].oauth, stored)
        # outside a sign-in no claim proves the subject
        with self.assertLogs("open_webui_homes", "WARNING"), self.assertRaises(Exception) as refusal:
            asyncio.run(users.update_user_oauth_by_id("u-marc", "oidc", "marc"))
        self.assertEqual(refusal.exception.status_code, 403)
        self.assertEqual(users.accounts["u-marc"].oauth, stored)

    def test_the_account_of_a_user_name_refuses_a_sign_in_with_another_claim_sub(self):
        """A new person of the identity provider who gets the user name of a deleted
        one gets no sign-in to the account of that name."""
        users, _, manager = self.guarded_sign_in()
        stored = {"oidc": {"sub": "heidi", "idp_sub": HASHED}}
        users.accounts["u-heidi"] = types.SimpleNamespace(id="u-heidi", oauth=copy.deepcopy(stored))
        for claims, detail in (({"sub": OTHER_HASHED}, "NAME_REUSED"), ({}, "SUB_MISSING"), (None, "SUB_MISSING")):
            with self.subTest(claims=claims), self.assertLogs("open_webui_homes", "WARNING") as logged:
                with self.assertRaises(Exception) as refusal:
                    self.signed_in(manager, claims, lambda: users.get_user_by_oauth_sub("oidc", "heidi", db=None))
                self.assertEqual((refusal.exception.status_code, refusal.exception.detail),
                                 (403, getattr(homes, detail)))
                self.assertTrue(any("u-heidi" in line and HASHED in line and "heidi" in line
                                    for line in logged.output), logged.output)
                self.assertEqual(users.accounts["u-heidi"].oauth, stored)
        self.assertIs(self.signed_in(manager, {"sub": HASHED}, lambda: users.get_user_by_oauth_sub("oidc", "heidi")),
                      users.accounts["u-heidi"])
        # a lookup outside the callback, such as the back-channel logout, and another provider stay upstream's
        self.assertIs(asyncio.run(users.get_user_by_oauth_sub("oidc", "heidi")), users.accounts["u-heidi"])
        self.assertIsNone(self.signed_in(manager, {"sub": OTHER_HASHED},
                                         lambda: users.get_user_by_oauth_sub("google", "heidi")))
        self.assertEqual(users.accounts["u-heidi"].oauth, stored)

    def test_the_migrated_account_signs_in_by_its_claim_sub_and_refuses_another(self):
        """The account as the migration leaves it, stored in that form: the sign-in
        whose claim `sub` is the one it keeps reaches it and changes nothing, a
        sign-in with another claim `sub` is refused."""
        users, _, manager = self.guarded_sign_in()
        stored = {"oidc": {"sub": "marc", "idp_sub": HASHED}}
        users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", oauth=copy.deepcopy(stored))
        claims = {"sub": HASHED, "preferred_username": "marc"}
        self.assertIs(self.signed_in(manager, claims, lambda: users.get_user_by_oauth_sub("oidc", "marc", db=None)),
                      users.accounts["u-marc"])
        # upstream's repair of the subject after the lookup binds it to the same subject
        self.assertIs(self.signed_in(manager, claims, lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marc")),
                      users.accounts["u-marc"])
        self.assertEqual(users.accounts["u-marc"].oauth, stored)
        self.assertEqual(self.records.writes, [])
        with self.assertLogs("open_webui_homes", "WARNING") as logged, self.assertRaises(Exception) as refusal:
            self.signed_in(manager, {"sub": OTHER_HASHED, "preferred_username": "marc"},
                           lambda: users.get_user_by_oauth_sub("oidc", "marc", db=None))
        self.assertEqual((refusal.exception.status_code, refusal.exception.detail), (403, homes.NAME_REUSED))
        self.assertTrue(any("u-marc" in line and HASHED in line and OTHER_HASHED in line for line in logged.output),
                        logged.output)
        self.assertEqual(users.accounts["u-marc"].oauth, stored)

    def test_an_account_without_the_claim_sub_keeps_the_one_of_its_next_sign_in(self):
        """The homes before 1.0.20 stored the subject alone; the next sign-in that
        finds the account by it keeps its claim `sub` beside it, and one through
        the merge by e-mail as well."""
        users, _, manager = self.guarded_sign_in()
        users.accounts["u-heidi"] = types.SimpleNamespace(id="u-heidi", oauth={"oidc": {"sub": "heidi"},
                                                                               "google": {"sub": "g1"}})
        users.accounts["u-frank"] = types.SimpleNamespace(id="u-frank", oauth=None)
        self.assertIs(self.signed_in(manager, {"sub": HASHED}, lambda: users.get_user_by_oauth_sub("oidc", "heidi")),
                      users.accounts["u-heidi"])
        self.assertEqual(users.accounts["u-heidi"].oauth, {"oidc": {"sub": "heidi", "idp_sub": HASHED},
                                                           "google": {"sub": "g1"}})
        self.assertEqual(self.records.writes, ["u-heidi"])
        # the account of the trusted header, adopted by the merge by e-mail
        self.assertEqual(self.signed_in(manager, {"sub": OTHER_HASHED},
                                        lambda: users.update_user_oauth_by_id("u-frank", "oidc", "frank")).oauth,
                         {"oidc": {"sub": "frank", "idp_sub": OTHER_HASHED}})
        # outside the callback nothing is kept
        users.accounts["u-dave"] = types.SimpleNamespace(id="u-dave", oauth={"oidc": {"sub": "dave"}})
        asyncio.run(users.get_user_by_oauth_sub("oidc", "dave"))
        self.assertEqual(users.accounts["u-dave"].oauth, {"oidc": {"sub": "dave"}})

    def test_a_new_account_keeps_the_claim_sub_of_its_sign_in(self):
        users, auths, manager = self.guarded_sign_in()
        account = self.signed_in(manager, {"sub": HASHED}, lambda: auths.insert_new_auth(
            email="ivan@e2e.test", password="x", name="ivan", role="user", oauth={"oidc": {"sub": "ivan"}}, db=None))
        self.assertEqual(account.oauth, {"oidc": {"sub": "ivan", "idp_sub": HASHED}})
        # an account another way creates keeps upstream's subjects
        for claims, oauth in (({"sub": HASHED}, None), ({"sub": HASHED}, {"google": {"sub": "g1"}}), ({}, None)):
            with self.subTest(claims=claims, oauth=oauth):
                created = self.signed_in(manager, claims, lambda: auths.insert_new_auth(
                    email="judy@e2e.test", password="x", name="judy", oauth=copy.deepcopy(oauth)))
                self.assertEqual(created.oauth, oauth)
        created = asyncio.run(auths.insert_new_auth(email="kim@e2e.test", password="x", name="kim",
                                                    oauth={"oidc": {"sub": "kim"}}))
        self.assertEqual(created.oauth, {"oidc": {"sub": "kim"}})

    def test_a_person_under_another_user_name_gets_a_refusal_that_names_both(self):
        """The person whose claim `sub` the account keeps signs in under another user
        name with the same e-mail address: the home follows the user name, so the
        account stays, and the refusal names the user name before and now."""
        users, _, manager = self.guarded_sign_in()
        stored = {"oidc": {"sub": "marc", "idp_sub": HASHED}}
        users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", oauth=copy.deepcopy(stored))
        with self.assertLogs("open_webui_homes", "WARNING") as logged, self.assertRaises(Exception) as refusal:
            self.signed_in(manager, {"sub": HASHED, "preferred_username": "marcus"},
                           lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marcus", db=None))
        self.assertNotEqual(refusal.exception.detail, homes.REBIND_REFUSED)
        self.assertIn("signed in as marc and signs in as marcus now", refusal.exception.detail)
        self.assertEqual((refusal.exception.status_code, refusal.exception.detail),
                         (403, homes.renamed("marc", "marcus")))
        self.assertTrue(any("u-marc" in line and HASHED in line and "marcus" in line for line in logged.output),
                        logged.output)
        self.assertEqual((users.accounts["u-marc"].oauth, self.records.writes), (stored, []))

    def test_of_two_sign_ins_with_different_claims_only_the_first_binds_the_account(self):
        """Two sign-ins read the account without a claim `sub`; the other one writes
        its claim between the read and the write of this one, which is refused and
        writes nothing. A write of anything else in between is kept, and the sign-in
        writes its claim on the record it reads again."""
        users, _, manager = self.guarded_sign_in()
        account = users.accounts["u-ann"] = types.SimpleNamespace(id="u-ann", oauth={"oidc": {"sub": "ann"}})
        first = {"oidc": {"sub": "ann", "idp_sub": OTHER_HASHED}}
        self.records.interleave = [lambda: setattr(account, "oauth", copy.deepcopy(first))]
        with self.assertLogs("open_webui_homes", "WARNING") as logged, self.assertRaises(Exception) as refusal:
            self.signed_in(manager, {"sub": HASHED}, lambda: users.get_user_by_oauth_sub("oidc", "ann", db=None))
        self.assertEqual((refusal.exception.status_code, refusal.exception.detail), (403, homes.NAME_REUSED))
        self.assertTrue(any("u-ann" in line and HASHED in line and OTHER_HASHED in line for line in logged.output),
                        logged.output)
        self.assertEqual((account.oauth, self.records.writes), (first, []))
        # the migration writes the subject and the claim only on the record it read
        marc = users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", oauth={"oidc": {"sub": HASHED}})
        bound = {"oidc": {"sub": HASHED, "idp_sub": OTHER_HASHED}}
        self.records.interleave = [lambda: setattr(marc, "oauth", copy.deepcopy(bound))]
        with self.assertLogs("open_webui_homes", "WARNING"), self.assertRaises(Exception) as refusal:
            self.signed_in(manager, {"sub": HASHED},
                           lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marc", db=None))
        self.assertEqual((refusal.exception.status_code, refusal.exception.detail), (403, homes.NAME_REUSED))
        self.assertEqual((marc.oauth, self.records.writes), (bound, []))
        # another key written in between stays
        bea = users.accounts["u-bea"] = types.SimpleNamespace(id="u-bea", oauth={"oidc": {"sub": "bea"}})
        self.records.interleave = [lambda: setattr(bea, "oauth", {"oidc": {"sub": "bea"}, "google": {"sub": "g1"}})]
        self.assertIs(self.signed_in(manager, {"sub": HASHED}, lambda: users.get_user_by_oauth_sub("oidc", "bea")), bea)
        self.assertEqual((bea.oauth, self.records.writes),
                         ({"oidc": {"sub": "bea", "idp_sub": HASHED}, "google": {"sub": "g1"}}, ["u-bea"]))

    def test_a_sign_in_that_other_writes_always_come_before_gives_up(self):
        users, _, manager = self.guarded_sign_in()
        account = users.accounts["u-cid"] = types.SimpleNamespace(id="u-cid", oauth={"oidc": {"sub": "cid"}})

        def write(number):
            return lambda: setattr(account, "oauth", {"oidc": {"sub": "cid"}, "other": {"sub": str(number)}})
        self.records.interleave = [write(number) for number in range(50)]
        with self.assertLogs("open_webui_homes", "WARNING") as logged, self.assertRaises(Exception) as refusal:
            self.signed_in(manager, {"sub": HASHED}, lambda: users.get_user_by_oauth_sub("oidc", "cid"))
        self.assertEqual((refusal.exception.status_code, refusal.exception.detail), (409, homes.CLAIM_CONTENDED))
        self.assertTrue(any("u-cid" in line and HASHED in line for line in logged.output), logged.output)
        # one read and one write that another write came before, for each attempt
        self.assertEqual((len(self.records.interleave), self.records.writes), (50 - homes.CLAIM_ATTEMPTS, []))
        self.assertNotIn(homes.IDP_SUBJECT, account.oauth["oidc"])

    def test_a_sign_in_writes_no_subject_over_one_another_write_stored_meanwhile(self):
        """The migration and the merge by e-mail replace the subject they read; when
        another write stores another subject before theirs, they write nothing and
        the user signs in again."""
        users, _, manager = self.guarded_sign_in()
        marc = users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", oauth={"oidc": {"sub": HASHED}})
        taken = {"oidc": {"sub": "mallory"}}
        self.records.interleave = [lambda: setattr(marc, "oauth", copy.deepcopy(taken))]
        with self.assertLogs("open_webui_homes", "WARNING") as logged, self.assertRaises(Exception) as refusal:
            self.signed_in(manager, {"sub": HASHED},
                           lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marc", db=None))
        self.assertEqual((getattr(refusal.exception, "status_code", None), getattr(refusal.exception, "detail", None)),
                         (409, getattr(homes, "CLAIM_CONTENDED", None)))
        self.assertTrue(any("u-marc" in line and HASHED in line and "mallory" in line for line in logged.output),
                        logged.output)
        self.assertEqual((marc.oauth, self.records.writes), (taken, []))
        # the merge by e-mail of an account without a subject
        frank = users.accounts["u-frank"] = types.SimpleNamespace(id="u-frank", oauth=None)
        self.records.interleave = [lambda: setattr(frank, "oauth", copy.deepcopy(taken))]
        with self.assertLogs("open_webui_homes", "WARNING"), self.assertRaises(Exception) as refusal:
            self.signed_in(manager, {"sub": HASHED},
                           lambda: users.update_user_oauth_by_id("u-frank", "oidc", "frank", db=None))
        self.assertEqual((getattr(refusal.exception, "status_code", None), getattr(refusal.exception, "detail", None)),
                         (409, getattr(homes, "CLAIM_CONTENDED", None)))
        self.assertEqual((frank.oauth, self.records.writes), (taken, []))

    def test_an_administrator_whose_account_binds_in_a_demoted_request_keeps_his_role(self):
        """The guard sees an administrator as a user of the role user on /oauth/ and
        /api/; the account the binding answers upstream is read as the database holds
        it, so the sign-in of an administrator keeps the role admin."""
        users, _, manager = self.guarded_sign_in()
        users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", role="admin", oauth={"oidc": {"sub": HASHED}})
        for variable, value in ((homes.DEMOTE, True), (homes.ACTING, "u-marc")):
            token = variable.set(value)
            self.addCleanup(variable.reset, token)
        with self.assertLogs("open_webui_homes", "INFO"):
            account = self.signed_in(manager, {"sub": HASHED},
                                     lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marc", db=None))
        self.assertEqual((account.role, account.oauth), ("admin", {"oidc": {"sub": "marc", "idp_sub": HASHED}}))
        # the lookup the guard installs still reads him as a user there
        self.assertEqual(asyncio.run(users.get_user_by_id("u-marc")).role, "user")

    def test_the_token_exchange_signs_in_only_with_the_claim_sub_the_account_keeps(self):
        """Upstream's token exchange finds the account by the subject of the user
        info of the access token; the claim `sub` of that user info decides as in
        the callback."""
        users, _, manager = self.guarded_sign_in()
        stored = {"oidc": {"sub": "heidi", "idp_sub": HASHED}}
        heidi = users.accounts["u-heidi"] = types.SimpleNamespace(id="u-heidi", oauth=copy.deepcopy(stored))

        def lookup():
            return users.get_user_by_oauth_sub("oidc", "heidi", db=None)
        self.assertIs(self.exchanged(manager, {"sub": HASHED, "preferred_username": "heidi"}, lookup), heidi)
        for userinfo, detail in (({"sub": OTHER_HASHED, "preferred_username": "heidi"}, "NAME_REUSED"),
                                 ({"preferred_username": "heidi"}, "SUB_MISSING")):
            with self.subTest(userinfo=userinfo), self.assertLogs("open_webui_homes", "WARNING") as logged:
                with self.assertRaises(Exception) as refusal:
                    self.exchanged(manager, userinfo, lookup)
                self.assertEqual((refusal.exception.status_code, refusal.exception.detail),
                                 (403, getattr(homes, detail)))
                self.assertTrue(any("u-heidi" in line and HASHED in line for line in logged.output), logged.output)
        self.assertEqual((heidi.oauth, self.records.writes), (stored, []))
        # another route is no sign-in, and the lookup stays upstream's
        self.assertIs(self.exchanged(manager, {"sub": OTHER_HASHED}, lookup, path="/api/v1/auths/oauth/oidc/token"),
                      heidi)
        self.assertIs(self.exchanged(manager, {"sub": OTHER_HASHED}, lookup, method="GET"), heidi)
        # an account without the claim keeps the one of its exchange, and the account
        # of the claim `sub` takes the user name, as in the callback
        users.accounts["u-ida"] = types.SimpleNamespace(id="u-ida", oauth={"oidc": {"sub": "ida"}})
        self.exchanged(manager, {"sub": OTHER_HASHED}, lambda: users.get_user_by_oauth_sub("oidc", "ida"))
        self.assertEqual(users.accounts["u-ida"].oauth, {"oidc": {"sub": "ida", "idp_sub": OTHER_HASHED}})
        users.accounts["u-marc"] = types.SimpleNamespace(id="u-marc", oauth={"oidc": {"sub": HASHED}})
        with self.assertLogs("open_webui_homes", "INFO"):
            self.exchanged(manager, {"sub": HASHED},
                           lambda: users.update_user_oauth_by_id("u-marc", "oidc", "marc", db=None))
        self.assertEqual(users.accounts["u-marc"].oauth, {"oidc": {"sub": "marc", "idp_sub": HASHED}})

    def test_without_the_binding_of_an_account_to_its_subject_the_start_stops(self):
        for module, owner, name in (("open_webui.models.users", "Users", "update_user_oauth_by_id"),
                                    ("open_webui.models.users", "Users", "get_user_by_id"),
                                    ("open_webui.models.users", "Users", "get_user_by_oauth_sub"),
                                    ("open_webui.models.auths", "Auths", "insert_new_auth")):
            with self.subTest(name=name):
                modules = self.modules(self.provider)
                delattr(getattr(modules[module], owner), name)
                self.assertIn("a sign-in could take over the account of another user", self.stopped(modules))
        for name in ("handle_callback", "_get_oidc_token"):
            with self.subTest(name=name):
                modules = self.modules(self.provider)
                delattr(modules["open_webui.utils.oauth"].OAuthManager, name)
                self.assertIn("a sign-in could take over the account of another user", self.stopped(modules))
        # a function that is no coroutine would hand the wrapper no awaitable
        for module, owner, name in (("open_webui.models.users", "Users", "get_user_by_oauth_sub"),
                                    ("open_webui.models.auths", "Auths", "insert_new_auth"),
                                    ("open_webui.utils.oauth", "OAuthManager", "handle_callback"),
                                    ("open_webui.utils.oauth", "OAuthManager", "_get_oidc_token")):
            with self.subTest(name=name, synchronous=True):
                modules = self.modules(self.provider)
                setattr(getattr(modules[module], owner), name, lambda *args, **kwargs: None)
                self.assertIn(f"no coroutine {module}.{owner}.{name}; a sign-in could take over the account of "
                              "another user", self.stopped(modules))
        # the client of the token exchange is answered, not awaited
        async def get_client(self, provider_name):
            return None
        for client in ("absent", None, get_client):
            with self.subTest(get_client=client):
                modules = self.modules(self.provider)
                manager = modules["open_webui.utils.oauth"].OAuthManager
                if client == "absent":
                    delattr(manager, "get_client")
                else:
                    manager.get_client = client
                self.assertIn("OAuthManager.get_client is no function that answers the client; a token exchange "
                              "could take over the account of another user", self.stopped(modules))

    def test_without_the_route_of_the_token_exchange_the_start_stops(self):
        """The guard knows the token exchange by its path alone; a release that moves
        the route, or serves another function there, would leave the claim `sub` of
        an exchange unchecked."""
        def other(request=None):
            return None
        missing = ("no route POST /api/v1/auths/oauth/{provider}/token/exchange of "
                   "open_webui.routers.auths.token_exchange")
        serves = "the application serves open_webui.routers.auths.token_exchange at "
        for change, stop in (("absent", missing), ("endpoint", missing), ("module", missing),
                             ("GET", serves + "GET /api/v1/auths/oauth/{provider}/token/exchange, where"),
                             ("path", serves + "POST /api/v1/auths/oauth/{provider}/exchange, where"),
                             ("second path", serves + "POST /api/v1/oauth/{provider}/token/exchange, where")):
            with self.subTest(change=change):
                modules = self.modules(self.provider)
                app = self.app(modules)
                route = app.routes[-1]
                if change == "absent":
                    app.routes.remove(route)
                elif change == "GET":
                    route.methods = {"GET"}
                elif change == "path":
                    route.path = "/api/v1/auths/oauth/{provider}/exchange"
                elif change == "second path":
                    # upstream keeps an older path of a route beside the newer one, as
                    # /oauth/{provider}/callback beside the callback of today
                    app.routes.append(types.SimpleNamespace(**{**vars(route),
                                                               "path": "/api/v1/oauth/{provider}/token/exchange"}))
                elif change == "endpoint":
                    route.endpoint = route.dependant.call = other
                else:
                    del modules["open_webui.routers.auths"].token_exchange
                self.assertIn(stop, self.stopped(modules, app=app))
        # the route as FastAPI from 0.163 yields it from an included router, by its dependant alone
        (self.backend / "fastapi" / "routing.py").write_text(
            "def iter_route_contexts(routes):\n"
            "    for route in routes:\n"
            "        yield from getattr(route, 'included', [route])\n")
        modules = self.modules(self.provider)
        app = self.app(modules)
        del app.routes[-1].endpoint
        app.routes = [types.SimpleNamespace(path="", included=app.routes)]
        homes.guard(app, object(), modules)
        self.assertIs(app.user_middleware[-1].cls, homes.Guard)

    def test_without_the_delete_of_the_files_of_a_knowledge_base_the_start_stops(self):
        modules = self.modules(self.provider)
        del modules["open_webui.routers.knowledge"].delete_file_resource
        self.assertIn("could delete the files of other users", self.stopped(modules))

    def test_the_recordings_the_notes_folders_channels_and_sockets_are_guarded(self):
        modules = self.modules(self.provider)
        socket = modules["open_webui.socket.main"]
        item_access, by_token = socket.get_item_access, socket.get_verified_user_by_token
        importing = modules["open_webui.utils.middleware"] = type(sys)("open_webui.utils.middleware")
        importing.get_item_access = item_access
        auth = modules["open_webui.utils.auth"]
        verified = auth.get_verified_user
        marker = modules["open_webui.retrieval.loaders.datalab_marker"]
        load = marker.DatalabMarkerLoader.load
        artifacts = modules["open_webui.utils.artifacts"]
        originals = {name: getattr(artifacts, name) for name in homes.ARTIFACT_NAMES[:3]}
        background = {name: getattr(modules[module], name) for module, name, _ in homes.BACKGROUND}
        users = modules["open_webui.models.users"].Users
        lookup = users.get_user_by_id
        connect = modules["open_webui.socket.main"].sio.handlers["/"]["connect"]
        app = self.app(modules)
        homes.guard(app, object(), modules)
        for name, original in originals.items():
            self.assertIs(getattr(artifacts, name).__wrapped__, original, name)
        for module, name, _ in homes.BACKGROUND:
            self.assertIs(getattr(modules[module], name).__wrapped__, background[name], name)
        self.assertIs(users.get_user_by_id.__wrapped__, lookup)
        self.assertIs(modules["open_webui.socket.main"].sio.handlers["/"]["connect"].__wrapped__, connect)
        self.assertIsInstance(modules["open_webui.routers.audio"].CACHE_DIR, homes.Recordings)
        self.assertIs(modules["open_webui.routers.audio"].CACHE_DIR.homes, self.store)
        speeches = modules["open_webui.routers.audio"].SPEECH_CACHE_DIR
        self.assertIsInstance(speeches, homes.Speeches)
        self.assertIs(speeches.homes, self.store)
        self.assertIs(modules["open_webui.routers.openai"].CACHE_DIR / "audio" / "speech", speeches)
        self.assertIsInstance(marker.UPLOAD_DIR, homes.MarkerOutput)
        self.assertEqual(os.fspath(marker.UPLOAD_DIR), str(self.legacy))
        self.assertIs(marker.DatalabMarkerLoader.load.__wrapped__, load)
        self.assertTrue(socket.get_verified_user_by_token.open_webui_homes_demoted)
        self.assertIs(socket.get_verified_user_by_token.__wrapped__, by_token)
        self.assertIs(auth.get_verified_user, verified)
        for module in (socket, importing):
            self.assertTrue(module.get_item_access.open_webui_homes_demoted)
            self.assertIs(module.get_item_access.__wrapped__, item_access)
        self.assertEqual(list(app.dependency_overrides), [auth.get_verified_user, auth.get_admin_user])
        for dependency in (auth.get_verified_user, auth.get_admin_user):
            self.assertTrue(app.dependency_overrides[dependency].open_webui_homes_demoted)
        # without the permission for code no machine runs on the host of Open WebUI
        self.assertTrue(modules[homes.LOCAL_HOST].LocalHost.open_webui_homes_demoted)

    def test_without_what_the_guard_wraps_for_the_recordings_notes_and_sockets_the_start_stops(self):
        for module, name in (("open_webui.routers.audio", "CACHE_DIR"),
                             ("open_webui.routers.audio", "SPEECH_CACHE_DIR"),
                             ("open_webui.routers.openai", "CACHE_DIR"),
                             ("open_webui.retrieval.loaders.datalab_marker", "UPLOAD_DIR"),
                             ("open_webui.retrieval.loaders.datalab_marker", "DatalabMarkerLoader"),
                             *(("open_webui.utils.artifacts", name) for name in homes.ARTIFACT_NAMES),
                             ("open_webui.utils.access_control.artifacts", "has_artifact_access"),
                             ("open_webui.utils.auth", "get_verified_user"),
                             ("open_webui.utils.auth", "get_admin_user"),
                             ("open_webui.utils.auth", "decode_token"),
                             ("open_webui.utils.auth", "get_verified_user_by_token"),
                             (homes.LOCAL_HOST, "LocalHost"), (homes.LOCAL_HOST, "MachineError"),
                             *((module, name) for module, name, _ in homes.BACKGROUND),
                             *(("open_webui.socket.main", name) for name in homes.SOCKET_NAMES)):
            with self.subTest(name=f"{module}.{name}"):
                modules = self.modules(self.provider)
                app = self.app(modules)
                delattr(modules[module], name)
                self.assertIn(f"{module} has no {name}", self.stopped(modules, app=app))

    def test_a_socket_server_whose_check_of_a_room_changed_stops_the_start(self):
        # 0.14.1 had no get_item_access; a check that takes more than the room
        # would not be the one refresh_access and join_room call
        async def two(room, user):
            return None

        def synchronous(room):
            return None
        for changed in (two, synchronous):
            with self.subTest(changed=changed.__name__):
                modules = self.modules(self.provider)
                modules["open_webui.socket.main"].get_item_access = changed
                self.assertIn("would keep the rooms of a note, a canvas or an artifact of another user",
                              self.stopped(modules))

    def test_a_socket_server_whose_access_of_a_room_changed_its_type_stops_the_start(self):
        # readable_as_user replaces can_read with _replace; refresh_access would evict nobody without them
        without_field = collections.namedtuple("ItemAccess", "rooms check event")

        class WithoutReplace:
            _fields = ("rooms", "can_read", "event")
        for changed in (without_field, WithoutReplace):
            with self.subTest(changed=changed.__name__):
                modules = self.modules(self.provider)
                modules["open_webui.socket.main"].ItemAccess = changed
                self.assertIn("a user whose access the owner took away would stay in the rooms",
                              self.stopped(modules))

    def test_a_resolution_of_a_token_without_via_cookie_stops_the_start(self):
        # 0.14.1 took (token, redis=None); the guard would resolve a cookie as a Bearer token
        async def old(token, redis=None):
            return None
        modules = self.modules(self.provider)
        modules["open_webui.utils.auth"].get_verified_user_by_token = old
        self.assertIn("takes no via_cookie", self.stopped(modules))

    def test_a_route_of_the_notes_folders_or_channels_without_get_verified_user_stops_the_start(self):
        modules = self.modules(self.provider)
        app = self.app(modules)
        app.routes.append(types.SimpleNamespace(path="/api/v1/folders/{id}/view", dependant=types.SimpleNamespace(
            dependencies=[types.SimpleNamespace(call=object(), dependencies=[])])))
        with self.assertRaises(SystemExit) as stop:
            homes.guard(app, object(), modules)
        self.assertIn("the route /api/v1/folders/{id}/view takes the account without get_verified_user",
                      str(stop.exception))
        self.assertEqual((app.user_middleware, app.dependency_overrides), ([], {}))
        self.assertIn("no routes of the notes, folders and channels",
                      self.stopped(modules, app=self.app(modules, "/api/v1/chats/{id}")))
        self.assertIn("no routes of the calendars, feedback, prompts", self.stopped(modules, app=self.app(
            modules, "/api/v1/notes/{id}", "/api/v1/folders/", "/api/v1/channels/{id}")))

    def test_the_routes_of_a_webhook_take_no_account(self):
        modules = self.modules(self.provider)
        app = self.app(modules)
        for path in homes.WITHOUT_ACCOUNT:
            app.routes.append(types.SimpleNamespace(path=path, dependant=types.SimpleNamespace(dependencies=[])))
        homes.guard(app, object(), modules)
        # the overrides of get_verified_user and get_admin_user
        self.assertEqual(len(app.dependency_overrides), 2)

    def admin_route(self, modules, method, path):
        """A route of upstream at path that resolves get_admin_user, through another dependency."""
        admin = modules["open_webui.utils.auth"].get_admin_user
        return types.SimpleNamespace(path=path, methods={method}, dependant=types.SimpleNamespace(dependencies=[
            types.SimpleNamespace(call=object(), dependencies=[types.SimpleNamespace(call=admin, dependencies=[])])]))

    def test_a_route_of_get_admin_user_the_homes_do_not_know_stops_the_start(self):
        modules = self.modules(self.provider)
        known = [("GET", "/api/v1/configs/models"), ("POST", "/api/events/webhooks"), ("POST", "/api/v1/auths/add"),
                 ("POST", "/api/v1/machines/local"), ("GET", "/api/v1/retrieval/vector/collections/{name}"),
                 ("GET", "/api/v1/analytics/sessions/{chat_id}/trace")]
        app = self.app(modules)
        app.routes += [self.admin_route(modules, method, path) for method, path in known]
        homes.guard(app, object(), modules)
        self.assertIs(app.user_middleware[-1].cls, homes.Guard)
        for method, path in (("GET", "/api/v1/analytics/everything"), ("PUT", "/api/v1/configs/models")):
            with self.subTest(path=path):
                app = self.app(modules)
                app.routes.append(self.admin_route(modules, method, path))
                self.assertIn(f"the routes {method} {path} of get_admin_user are neither a function of the Admin "
                              "Panel", self.stopped(modules, app=app))

    def test_the_known_routes_of_get_admin_user_are_each_known_once(self):
        both = homes.ADMIN_PANEL_ROUTES & homes.GUARDED_ADMIN_ROUTES
        self.assertEqual(both, set())
        refused = {route for route in homes.ADMIN_PANEL_ROUTES | homes.GUARDED_ADMIN_ROUTES
                   if route in homes.REFUSED or route in homes.CODE_REFUSED
                   or any(route[0] == method and pattern.fullmatch(route[1])
                          for method, pattern in homes.CODE_REFUSED_ROUTES)}
        self.assertEqual(refused, set())
        for method, path in homes.ADMIN_PANEL_ROUTES | homes.GUARDED_ADMIN_ROUTES:
            self.assertIn(method, ("GET", "POST", "PUT", "PATCH", "DELETE"), path)
            self.assertTrue(path.startswith(homes.API_PREFIXES), path)

    def test_the_instances_the_leaderboard_and_the_overview_of_a_model_are_guarded(self):
        modules = self.modules(self.provider)
        machines = modules["open_webui.utils.machines"]
        importing = modules["open_webui.routers.machines"] = type(sys)("open_webui.routers.machines")
        importing.has_machine_write_access = write = machines.has_machine_write_access
        feedbacks = modules["open_webui.models.feedbacks"].Feedbacks
        messages = modules["open_webui.models.chat_messages"].ChatMessages
        leaderboard, chat_ids = feedbacks.get_feedbacks_for_leaderboard, messages.get_chat_ids_by_model_id
        homes.guard(self.app(modules), object(), modules)
        for module in (machines, importing):
            self.assertIs(module.has_machine_write_access.__wrapped__, write)
        self.assertIs(feedbacks.get_feedbacks_for_leaderboard.__wrapped__, leaderboard)
        self.assertIs(messages.get_chat_ids_by_model_id.__wrapped__, chat_ids)
        for module, owner, name in (("open_webui.utils.machines", None, "has_machine_write_access"),
                                    ("open_webui.models.feedbacks", "Feedbacks", "get_feedbacks_for_leaderboard"),
                                    ("open_webui.models.chat_messages", "ChatMessages", "get_chat_ids_by_model_id"),
                                    ("open_webui.models.chats", "Chats", "get_owner_ids_by_chat_ids")):
            with self.subTest(name=name):
                modules = self.modules(self.provider)
                delattr(getattr(modules[module], owner) if owner else modules[module], name)
                text = self.stopped(modules)
                self.assertIn(f"{module} has no {name}" if not owner else f"{name} is no coroutine", text)

    def test_a_stored_webhook_receives_only_the_events_of_its_administrators(self):
        modules = self.modules(self.provider)
        events = modules["open_webui.events"]
        upstream = events.event_webhook_matches
        modules["open_webui.models.users"].Users.accounts.update(
            {"u-alice": types.SimpleNamespace(id="u-alice", role="admin"),
             "u-bob": types.SimpleNamespace(id="u-bob", role="user")})
        homes.guard(self.app(modules), object(), modules)
        self.assertIs(events.event_webhook_matches.__wrapped__, upstream)

        def event(*user_ids):
            return types.SimpleNamespace(user_ids=user_ids)
        alice, bob = [{"type": "user", "id": "u-alice"}], [{"type": "user", "id": "u-bob"}]
        # stored before the homes: without targets, for a group, for a user and for the administrator
        for name, targets, happened, delivered in (
                ("every user, an event of bob", None, event("u-bob"), False),
                ("every user, an event of nobody", None, event(), False),
                ("a group", [{"type": "group", "id": "g-1"}], event("u-bob"), False),
                ("bob, an event of bob", bob, event("u-bob"), False),
                ("alice and bob, an event of bob", alice + bob, event("u-bob"), False),
                ("alice, an event of alice and bob", alice, event("u-alice", "u-bob"), False),
                ("alice, an event of alice", alice, event("u-alice"), True),
                ("alice, an event of nobody", alice, event(), False),
                ("no user, an event of nobody", [], event(), True),
                ("no user, an event of alice", [], event("u-alice"), False)):
            with self.subTest(name=name):
                self.assertEqual(asyncio.run(events.event_webhook_matches({"targets": targets}, happened)), delivered)
        # an administrator the event acts for, whom the homes demote, still receives his own events
        homes.DEMOTE.set(True)
        homes.ACTING.set("u-alice")
        try:
            self.assertTrue(asyncio.run(events.event_webhook_matches({"targets": alice}, event("u-alice"))))
        finally:
            homes.DEMOTE.set(False)
            homes.ACTING.set(None)

    def test_with_the_access_of_administrators_allowed_a_webhook_keeps_upstreams_events(self):
        modules = self.modules(self.provider)
        upstream = modules["open_webui.events"].event_webhook_matches
        with mock.patch.dict(os.environ, {homes.ALLOW_ADMIN_ACCESS: "true"}):
            homes.guard(self.app(modules), object(), modules)
        self.assertIs(modules["open_webui.events"].event_webhook_matches, upstream)

    def test_the_route_of_a_webhook_reads_an_administrator_as_its_creator_with_the_role_user(self):
        modules = self.modules(self.provider)
        channels = modules["open_webui.routers.channels"]
        upstream = channels.get_verified_user_by_id
        # routers/channels.py imports the lookup by name from utils/auth.py, whose
        # other callers keep upstream's function
        modules["open_webui.utils.auth"].get_verified_user_by_id = upstream
        homes.guard(self.app(modules), object(), modules)
        self.assertIs(channels.get_verified_user_by_id.__wrapped__, upstream)
        self.assertIs(modules["open_webui.utils.auth"].get_verified_user_by_id, upstream)

        async def creator(user_id):
            account = await channels.get_verified_user_by_id(user_id)
            return account, homes.ADMINISTRATOR.get()
        # upstream's check of the manager then applies to him, and he keeps his permissions
        alice, administrator = asyncio.run(creator("u-alice"))
        self.assertEqual((alice.id, alice.role, administrator), ("u-alice", "user", "u-alice"))
        bob, administrator = asyncio.run(creator("u-bob"))
        self.assertEqual((bob.id, bob.role, administrator), ("u-bob", "user", None))
        self.assertEqual(asyncio.run(creator("u-nobody")), (None, None))

    def test_with_the_access_of_administrators_allowed_the_webhook_of_an_administrator_keeps_upstreams_check(self):
        modules = self.modules(self.provider)
        upstream = modules["open_webui.routers.channels"].get_verified_user_by_id
        with mock.patch.dict(os.environ, {homes.ALLOW_ADMIN_ACCESS: "true"}):
            homes.guard(self.app(modules), object(), modules)
        self.assertIs(modules["open_webui.routers.channels"].get_verified_user_by_id, upstream)

    def test_without_the_lookup_of_the_creator_of_a_webhook_the_start_stops(self):
        for name, value, text in (
                ("get_verified_user_by_id", None, "open_webui.routers.channels has no get_verified_user_by_id"),
                ("post_webhook_message", None, "open_webui.routers.channels has no post_webhook_message"),
                ("get_verified_user_by_id", lambda user_id: None, "is no coroutine that takes the user_id")):
            with self.subTest(name=name, replaced=value is not None):
                modules = self.modules(self.provider)
                if value is None:
                    delattr(modules["open_webui.routers.channels"], name)
                else:
                    setattr(modules["open_webui.routers.channels"], name, value)
                self.assertIn(text, self.stopped(modules))

    def test_a_filter_of_a_pipelines_server_receives_a_chat_only_with_the_permission_for_code(self):
        payload = {"model": "stand-in", "messages": [{"role": "user", "content": "of bob"}]}
        for allowed, expected in (("false", []), ("true", list(homes.PIPELINE_FILTERS))):
            with self.subTest(allowed=allowed):
                modules = self.modules(self.provider)
                with mock.patch.dict(os.environ, {homes.ALLOW_ADMIN_CODE: allowed}):
                    homes.guard(self.app(modules), object(), modules)
                for module in ("open_webui.routers.pipelines", "open_webui.utils.chat"):
                    for name in homes.PIPELINE_FILTERS:
                        answer = asyncio.run(getattr(modules[module], name)(None, payload, object(), {}))
                        self.assertEqual(answer, payload if allowed == "false" else {**payload, "filtered": name})
                self.assertEqual([name for name, _ in self.filtered], expected * 2)

    def test_a_filter_of_a_pipelines_server_with_another_signature_stops_the_start(self):
        modules = self.modules(self.provider)

        async def process(request, form_data, user, models):
            return form_data
        modules["open_webui.routers.pipelines"].process_pipeline_inlet_filter = process
        self.assertIn("open_webui.routers.pipelines.process_pipeline_inlet_filter is no coroutine that takes request, "
                      "payload, user, models",
                      self.stopped(modules))

    def test_without_the_match_of_a_webhook_or_the_teams_of_an_account_the_start_stops(self):
        for module, owner, name, text in (
                ("open_webui.events", None, "event_webhook_matches", "open_webui.events has no event_webhook_matches"),
                ("open_webui.models.teams", "Teams", "get_team_ids_by_member_id",
                 "Teams.get_team_ids_by_member_id is no coroutine")):
            with self.subTest(name=name):
                modules = self.modules(self.provider)
                delattr(getattr(modules[module], owner) if owner else modules[module], name)
                self.assertIn(text, self.stopped(modules))

    def request(self, method, path, headers=(), chunks=(b"",), state=None, work=None, reply=None, observe=None,
                query=b""):
        """The status the guard answers, and whether upstream's application was reached.
        self.seen holds what upstream's application received: the body and whether
        the request counted as the reindex; self.acting the administrator the
        guard demoted. work runs in upstream's application, which then answers
        200 with the bytes of reply in two parts; self.observed holds what
        observe returned when the client received each message."""
        reached, sent, pending = [], [], list(chunks)
        self.seen, self.flags, self.observed, self.acting, self.sent = [], [], [], [], sent

        async def application(scope, receive, send):
            reached.append(scope["path"])
            body, more = b"", True
            while more:
                message = await receive()
                body += message.get("body", b"")
                more = message.get("more_body", False)
            self.seen.append((body, homes.REINDEX.get()))
            speaker = homes.SPEAKER.get()
            self.flags.append((homes.DEMOTE.get(), speaker.id if speaker else None))
            self.acting.append(homes.ADMINISTRATOR.get())
            if work:
                work()
            if reply is not None:
                await send({"type": "http.response.start", "status": 200,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(reply)).encode())]})
                await send({"type": "http.response.body", "body": reply[:1], "more_body": True})
                await send({"type": "http.response.body", "body": reply[1:], "more_body": False})

        async def receive():
            if not pending:
                return {"type": "http.disconnect"}
            return {"type": "http.request", "body": pending.pop(0), "more_body": bool(pending)}

        async def send(message):
            sent.append(message)
            if observe:
                self.observed.append(observe())
        scope = {"type": "http", "method": method, "path": path, "state": state or types.SimpleNamespace(),
                 "query_string": query,
                 "headers": [(name.lower().encode(), value.encode()) for name, value in headers]}
        asyncio.run(homes.Guard(application)(scope, receive, send))
        status = next((message["status"] for message in sent if message["type"] == "http.response.start"), None)
        return status, bool(reached), b"".join(message.get("body", b"") for message in sent)

    def test_the_routes_that_delete_what_belongs_to_all_users_answer_403(self):
        refused = {("POST", "/api/v1/retrieval/reset/uploads"), ("DELETE", "/api/v1/files/all"),
                   ("POST", "/api/v1/retrieval/reset/db"), ("DELETE", "/api/v1/evaluations/feedbacks/all"),
                   ("GET", "/api/v1/evaluations/feedbacks/all/export"), ("GET", "/api/v1/evaluations/feedbacks/list"),
                   ("POST", "/api/v1/auths/add"), ("POST", "/api/v1/auths/signup"),
                   ("POST", "/api/v1/auths/admin/config/oauth"), ("POST", "/api/v1/auths/admin/config/ldap"),
                   ("POST", "/api/v1/auths/admin/config/ldap/server"), ("POST", "/api/v1/auths/ldap"),
                   ("DELETE", "/api/v1/models/delete/all"), ("POST", "/api/v1/models/sync"),
                   ("GET", "/api/v1/retrieval/vector/collections")}
        self.assertEqual(set(homes.REFUSED), refused)
        # the viewer of the vector database refuses each collection as well
        below = {("GET", "/api/v1/retrieval/vector/collections/file-f-bob"),
                 ("GET", "/api/v1/retrieval/vector/collections/file-f-bob/chunks")}
        for method, path in sorted(refused | below):
            status, reached, body = self.request(method, path)
            self.assertEqual((status, reached), (403, False), path)
            self.assertIn(b"OPEN_WEBUI_HOMES", body)

    def test_the_installation_of_open_terminal_on_the_host_answers_403_without_the_permission_for_code(self):
        self.assertEqual(self.request("POST", "/api/v1/machines/local")[:2], (403, False))
        with mock.patch.dict(os.environ, {homes.ALLOW_ADMIN_CODE: "true"}):
            self.assertEqual(self.request("POST", "/api/v1/machines/local")[:2], (None, True))

    def test_a_route_that_names_no_file_or_knowledge_base_passes_unchanged(self):
        for method, path in (("GET", "/api/v1/files/all"), ("GET", "/api/v1/files/"), ("POST", "/api/v1/chats/new"),
                             ("GET", "/api/v1/knowledge/search")):
            self.assertEqual(self.request(method, path)[:2], (None, True), path)

    def length(self):
        """The Content-Length the guard sent with its answer."""
        start = next(message for message in self.sent if message["type"] == "http.response.start")
        return int(dict(start["headers"])[b"content-length"])

    def sign_ins(self):
        """alice the administrator, bob a user of the role user, their tokens, the API key of
        alice, and a file of each."""
        from open_webui.models.files import Files
        from open_webui.models.users import Users
        from open_webui.utils import auth
        auth.ACCOUNTS.update({"u-alice": Model("u-alice", "admin", "alice@e2e.test"),
                              "u-bob": Model("u-bob", "user", "bob@e2e.test")})
        auth.SIGNED.update({"jwt-alice": {"id": "u-alice"}, "jwt-bob": {"id": "u-bob"},
                            "jwt-reindex": {"id": "u-alice", homes.REINDEX_CLAIM: True}})
        Users.keys["sk-alice"] = auth.ACCOUNTS["u-alice"]
        Files.owners.update({"f-alice": "u-alice", "f-bob": "u-bob"})
        return Users

    def read(self, file_id, *headers, state=None):
        return self.request("GET", f"/api/v1/files/{file_id}/content", headers, state=state)[:2]

    def test_an_authorization_of_the_scheme_bearer_alone_names_a_token(self):
        self.assertEqual(homes.bearer_of("Bearer t1"), "t1")
        self.assertEqual(homes.bearer_of("bearer t1"), "t1")
        for header in (None, "", "Basic dXNlcg==", "Bearer", "Bearer ", "t1"):
            self.assertIsNone(homes.bearer_of(header), header)

    def test_an_administrator_with_his_cookie_and_another_scheme_reaches_no_file_of_others(self):
        self.sign_ins()
        self.assertEqual(self.read("f-bob", ("Cookie", "token=jwt-alice"), ("Authorization", "Basic eDp4")),
                         (404, False))

    def test_an_administrator_reaches_his_own_file(self):
        self.sign_ins()
        self.assertEqual(self.read("f-alice", ("Authorization", "Bearer jwt-alice")), (None, True))

    def test_the_token_of_an_administrator_without_the_reindex_claim_reaches_no_file_of_others(self):
        self.sign_ins()
        self.assertEqual(self.read("f-bob", ("Authorization", "Bearer jwt-alice")), (404, False))

    def test_a_reindex_token_with_a_wrong_signature_beside_the_cookie_of_an_administrator_reaches_nothing(self):
        self.sign_ins()
        self.assertEqual(self.read("f-bob", ("Authorization", "Bearer forged-reindex"),
                                   ("Cookie", "token=jwt-alice")), (404, False))

    def test_the_signed_reindex_token_reaches_every_file_and_marks_the_request(self):
        self.sign_ins()
        self.assertEqual(self.read("f-bob", ("Authorization", "Bearer jwt-reindex")), (None, True))
        self.assertEqual(self.seen, [(b"", True)])
        self.assertEqual(self.request("GET", "/api/v1/chats/", (("Authorization", "Bearer jwt-alice"),))[:2],
                         (None, True))
        self.assertEqual(self.seen, [(b"", False)])

    def test_a_user_of_the_role_user_is_left_to_upstream(self):
        self.sign_ins()
        self.assertEqual(self.read("f-alice", ("Authorization", "Bearer jwt-bob")), (None, True))

    def test_the_cookie_of_an_administrator_beside_the_token_of_a_user_counts(self):
        self.sign_ins()
        self.assertEqual(self.read("f-bob", ("Authorization", "Bearer jwt-bob"), ("Cookie", "token=jwt-alice")),
                         (404, False))

    def test_each_token_is_resolved_with_where_it_came_from_as_upstream_resolves_it(self):
        from open_webui.utils import auth
        self.sign_ins()
        auth.RESOLVED.clear()
        self.read("f-bob", ("Authorization", "Bearer jwt-bob"), ("Cookie", "token=jwt-alice"))
        self.assertEqual(sorted(set(auth.RESOLVED)), [("jwt-alice", True), ("jwt-bob", False)])

    def test_an_api_key_of_an_administrator_is_checked_without_marking_him_active(self):
        users = self.sign_ins()
        self.assertEqual(self.read("f-bob", ("Authorization", "Bearer sk-alice")), (404, False))
        self.assertEqual(users.active, [])

    def test_the_token_upstream_takes_from_the_header_x_api_key_counts(self):
        self.sign_ins()
        state = types.SimpleNamespace(token=types.SimpleNamespace(credentials="sk-alice"))
        self.assertEqual(self.read("f-bob", state=state), (404, False))

    def test_the_machine_of_a_tunnel_counts(self):
        self.sign_ins()
        self.assertEqual(self.read("f-bob", state=types.SimpleNamespace(tunnel={"user_id": "u-alice"})), (404, False))

    def batch(self, *file_ids, chunks=None):
        body = json.dumps({"files": [{"id": file_id} for file_id in file_ids], "collection_name": "k"}).encode()
        return self.request("POST", homes.BATCH, (("Authorization", "Bearer jwt-alice"),),
                            (body[:10], body[10:]) if chunks is None else chunks), body

    def test_a_batch_of_an_administrator_with_a_file_of_another_user_is_refused(self):
        self.sign_ins()
        (status, reached, _), _ = self.batch("f-alice", "f-bob")
        self.assertEqual((status, reached), (403, False))

    def test_a_batch_of_his_own_files_reaches_upstream_with_the_whole_body(self):
        self.sign_ins()
        (status, reached, _), body = self.batch("f-alice", "f-unknown")
        self.assertEqual((status, reached), (None, True))
        self.assertEqual(self.seen, [(body, False)])

    def test_a_body_larger_than_the_limit_answers_413(self):
        self.sign_ins()
        with mock.patch.dict(os.environ, {homes.BODY_LIMIT: "16"}):
            status, reached, answer = self.request("POST", homes.BATCH, (("Authorization", "Bearer jwt-alice"),
                                                                         ("Content-Length", "17")), (b"x" * 17,))
            self.assertEqual((status, reached), (413, False))
            self.assertIn(b"OPEN_WEBUI_HOMES_BODY_LIMIT=16", answer)
            self.assertEqual(self.batch("f-alice", chunks=(b"x" * 10, b"x" * 10))[0][:2], (413, False))
            self.assertEqual(self.batch("f-alice", chunks=(b"{}",))[0][:2], (None, True))

    def test_a_client_that_leaves_while_sending_reaches_nothing(self):
        self.sign_ins()
        self.assertEqual(self.batch("f-alice", chunks=())[0][:2], (None, False))

    def transcribe(self, *headers, state=None):
        status, reached, _ = self.request("POST", homes.TRANSCRIPTIONS, headers, state=state)
        return status, reached, self.flags

    def test_a_recording_is_made_for_the_account_upstream_acts_for(self):
        self.sign_ins()
        self.assertEqual(self.transcribe(("Authorization", "Bearer jwt-bob")), (None, True, [(False, "u-bob")]))
        # the cookie of the administrator demotes the request; upstream acts for bob, whom it leaves unchanged
        self.assertEqual(self.transcribe(("Authorization", "Bearer jwt-bob"), ("Cookie", "token=jwt-alice")),
                         (None, True, [(True, "u-bob")]))
        self.assertEqual(self.transcribe(("Cookie", "token=jwt-alice")), (None, True, [(True, "u-alice")]))
        self.assertEqual(self.transcribe(state=types.SimpleNamespace(tunnel={"user_id": "u-bob"})),
                         (None, True, [(False, "u-bob")]))

    def test_what_upstream_writes_for_a_recording_and_a_speech_lands_in_the_home_at_the_end_of_the_request(self):
        self.sign_ins()
        written = []

        def write(parts, filename):
            def work():
                directory = os.path.join(homes.Recordings(self.store), *parts)
                os.makedirs(directory, exist_ok=True)
                with open(os.path.join(directory, filename), "wb") as stream:
                    stream.write(filename.encode())
                written.append(directory)
                self.assertFalse(os.path.exists(self.root / "bob" / "ai" / "open-webui" / os.path.join(*parts)
                                                / filename))
            return work
        for path, parts, filename in ((homes.TRANSCRIPTIONS, homes.RECORDINGS, "r1.wav"),
                                      (homes.SPEECH[0], homes.SPEECHES, "s1.mp3")):
            with self.subTest(path=path):
                status, reached, _ = self.request("POST", path, (("Authorization", "Bearer jwt-bob"),),
                                                  work=write(parts, filename))
                self.assertEqual((status, reached), (None, True))
                kept = self.root / "bob" / "ai" / "open-webui" / os.path.join(*parts) / filename
                self.assertEqual(kept.read_bytes(), filename.encode())
                self.assertFalse(os.path.exists(written[-1]))
        self.assertEqual(self.listing(self.root / "alice"), [])

    def record(self, filename="r1.wav"):
        """What upstream's transcription route writes: a recording in audio/transcriptions."""
        def work():
            directory = os.path.join(homes.Recordings(self.store), *homes.RECORDINGS)
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, filename), "wb") as stream:
                stream.write(b"spoken")
        return work

    def test_the_answer_of_a_recording_reaches_the_client_only_once_the_recording_is_in_the_home(self):
        self.sign_ins()
        kept = self.root / "bob" / "ai" / "open-webui" / "audio" / "transcriptions" / "r1.wav"
        status, reached, body = self.request("POST", homes.TRANSCRIPTIONS, (("Authorization", "Bearer jwt-bob"),),
                                             work=self.record(), reply=b"{\"text\": \"spoken\"}",
                                             observe=kept.is_file)
        self.assertEqual((status, reached, body), (200, True, b"{\"text\": \"spoken\"}"))
        self.assertEqual(self.observed, [True, True, True])
        self.assertEqual(kept.read_bytes(), b"spoken")

    def test_a_recording_that_cannot_be_kept_in_the_home_answers_500_with_the_cause(self):
        self.sign_ins()
        folder = self.root / "bob" / "ai" / "open-webui" / "audio" / "transcriptions"
        folder.mkdir(parents=True)
        os.chmod(folder, 0o550)
        self.addCleanup(os.chmod, folder, 0o2770)
        with self.assertLogs("open_webui_homes", "WARNING"):
            status, reached, body = self.request("POST", homes.TRANSCRIPTIONS, (("Authorization", "Bearer jwt-bob"),),
                                                 work=self.record(), reply=b"{\"text\": \"spoken\"}")
        self.assertEqual((status, reached), (500, True))
        detail = json.loads(body)["detail"]
        self.assertIn(f"Open WebUI could not keep r1.wav in {os.path.realpath(folder)}: Permission denied", detail)
        self.assertNotIn(b"spoken", body)
        self.assertEqual(os.listdir(folder), [])

    def test_a_recording_whose_request_fails_or_is_cancelled_keeps_nothing_and_leaves_no_staging(self):
        self.sign_ins()
        folder = self.root / "bob" / "ai" / "open-webui" / "audio" / "transcriptions"
        for failure in (RuntimeError("upstream failed"), asyncio.CancelledError()):
            with self.subTest(failure=type(failure).__name__):
                staged = []

                def work():
                    self.record()()
                    staged.extend(staging.root for staging in homes.STAGED.get())
                    raise failure
                with self.assertRaises(type(failure)):
                    self.request("POST", homes.TRANSCRIPTIONS, (("Authorization", "Bearer jwt-bob"),), work=work)
                self.assertEqual(os.listdir(folder), [])
                self.assertTrue(staged)
                self.assertFalse(any(os.path.exists(root) for root in staged))

    def test_a_file_a_request_holds_stays_open_until_the_request_ended_however_it_ends(self):
        self.sign_ins()
        opened = self.store.opened
        self.addCleanup(opened.retire, float("inf"))
        path = self.store.write("u-bob", BOB_FILE, b"river")
        for failure in (None, RuntimeError("upstream failed"), asyncio.CancelledError()):
            with self.subTest(failure=type(failure).__name__):
                held = []

                def work():
                    resolved = self.store.resolve(path)
                    entry = next(iter(opened.entries.values()))
                    held.append(entry.held)
                    # longer than the lifetime and beyond the cap: the request still reads its file
                    opened.lifetime, opened.cap, opened.margin, opened.logged = -1, 0, -1, None
                    opened.retire(float("inf"))
                    opened.limit(opened.clock())
                    held.append(pathlib.Path(resolved).read_bytes())
                    if failure:
                        raise failure
                try:
                    with self.assertLogs("open_webui_homes", "WARNING"):
                        if failure:
                            with self.assertRaises(type(failure)):
                                self.request("GET", "/api/v1/files/", work=work)
                        else:
                            self.request("GET", "/api/v1/files/", work=work)
                finally:
                    opened.lifetime, opened.cap, opened.margin = 60, homes.OPENED_CAP, homes.OPENED_MARGIN
                self.assertEqual(held, [1, b"river"])
                self.assertEqual([entry.held for entry in opened.entries.values()], [0])
                opened.retire(float("inf"))
                self.assertEqual(opened.entries, {})

    def test_the_settings_an_administrator_reads_carry_no_client_secret_of_the_sign_in(self):
        self.sign_ins()
        stored = {"oauth.client_id": "open-webui", "oauth.client_secret": "s3cret",
                  "oauth.google.client_secret": "g00gle", "ui.title": "Open WebUI"}
        for method, path, body in (("GET", "/api/v1/configs/export", b""),
                                   ("GET", "/api/v1/configs/namespace/oauth", b""),
                                   ("POST", homes.CONFIG_IMPORT, json.dumps({"config": {"ui.title": "x"}}).encode())):
            with self.subTest(path=path):
                status, reached, answer = self.request(method, path, (("Authorization", "Bearer jwt-alice"),),
                                                       (body,), reply=json.dumps(stored).encode())
                self.assertEqual((status, reached), (200, True))
                self.assertEqual(json.loads(answer), {"oauth.client_id": "open-webui", "ui.title": "Open WebUI"})
        # an import that empties or names the client secret changes nothing
        for config in ({"oauth.client_secret": ""}, {"oauth.client_secret": "other"}):
            status, reached, _ = self.request("POST", homes.CONFIG_IMPORT, (("Authorization", "Bearer jwt-alice"),),
                                              (json.dumps({"config": config}).encode(),))
            self.assertEqual((status, reached), (403, False))

    def test_the_form_of_the_sign_in_carries_no_client_secret_and_saving_it_keeps_the_secret(self):
        self.sign_ins()
        form = {"OAUTH_CLIENT_ID": "open-webui", "OAUTH_CLIENT_SECRET": "s3cret", "GOOGLE_CLIENT_SECRET": "g00gle",
                "OAUTH_SCOPES": "openid email profile", "ENABLE_OAUTH_PERSISTENT_CONFIG": False}
        status, reached, answer = self.request("GET", homes.OAUTH_CONFIG, (("Authorization", "Bearer jwt-alice"),),
                                               reply=json.dumps(form).encode())
        self.assertEqual((status, reached), (200, True))
        self.assertEqual(json.loads(answer), {"OAUTH_CLIENT_ID": "open-webui", "OAUTH_SCOPES": "openid email profile",
                                              "ENABLE_OAUTH_PERSISTENT_CONFIG": False})
        # an answer that is no object, or no JSON, passes unchanged
        for reply in (b"[1, 2]", b"not json"):
            status, _, answer = self.request("GET", homes.CONFIG_EXPORT, (("Authorization", "Bearer jwt-alice"),),
                                             reply=reply)
            self.assertEqual((status, answer), (200, reply))
        # a save of the form, with the secret empty, left out or another, never reaches upstream's store
        for saved in ({**form, "OAUTH_CLIENT_SECRET": ""}, {"OAUTH_CLIENT_ID": "open-webui"},
                      {**form, "OAUTH_CLIENT_SECRET": "other"}):
            status, reached, _ = self.request("POST", homes.OAUTH_CONFIG, (("Authorization", "Bearer jwt-alice"),),
                                              (json.dumps(saved).encode(),))
            self.assertEqual((status, reached), (403, False))

    def test_an_answer_larger_than_the_limit_answers_502_and_keeps_nothing(self):
        self.sign_ins()
        folder = self.root / "bob" / "ai" / "open-webui" / "audio" / "transcriptions"
        with mock.patch.dict(os.environ, {homes.RESPONSE_LIMIT: "16"}):
            for method, path, work in (("GET", "/api/v1/configs/export", None),
                                       ("POST", homes.TRANSCRIPTIONS, self.record())):
                with self.subTest(path=path):
                    status, reached, answer = self.request(method, path, (("Authorization", "Bearer jwt-bob"),),
                                                           work=work, reply=b"\"" + b"x" * 15 + b"\"")
                    self.assertEqual((status, reached), (502, True))
                    self.assertIn(b"OPEN_WEBUI_HOMES_RESPONSE_LIMIT=16", answer)
                    self.assertNotIn(b"xxx", answer)
            self.assertFalse(folder.exists() and os.listdir(folder))
            status, _, answer = self.request("GET", "/api/v1/configs/export", (("Authorization", "Bearer jwt-bob"),),
                                             reply=b"{\"ui.title\": 1}")
            self.assertEqual((status, answer), (200, b"{\"ui.title\": 1}"))

    def test_a_recording_whose_first_token_names_no_account_has_none(self):
        self.sign_ins()
        self.assertEqual(self.transcribe(("Authorization", "Bearer forged"), ("Cookie", "token=jwt-alice")),
                         (None, True, [(True, None)]))
        self.assertEqual(self.transcribe(), (None, True, [(False, None)]))

    Resource = collections.namedtuple("Resource", "id user_id type", defaults=(None,))

    def contents(self):
        """A note, folder and channel of bob and of alice, a group channel of bob, and
        the grants bob gave alice on his shared ones."""
        from open_webui.models.channels import Channels
        from open_webui.models.folders import Folders
        from open_webui.models.notes import Notes
        from open_webui.utils.access_control.grants import GRANTS
        self.sign_ins()
        for kind, items in (("n", Notes.items), ("d", Folders.items), ("c", Channels.items)):
            for owner in ("alice", "bob", "shared"):
                items[f"{kind}-{owner}"] = self.Resource(f"{kind}-{owner}", "u-alice" if owner == "alice" else "u-bob")
            GRANTS.add(("u-alice", f"{kind}-shared", "read"))
        for name in ("g-bob", "g-shared"):
            Channels.items[name] = self.Resource(name, "u-bob", "group")
        Channels.members.add(("u-alice", "g-shared"))

    def as_alice(self, method, path, body=b""):
        status, reached, _ = self.request(method, path, (("Authorization", "Bearer jwt-alice"),), (body,))
        return status, reached, self.flags

    def test_an_administrator_reaches_no_note_folder_or_channel_of_another_user(self):
        self.contents()
        for kind, prefix in (("notes", "n"), ("folders", "d"), ("channels", "c"), ("channels", "g")):
            for method, rest in (("GET", ""), ("POST", "/update"), ("DELETE", "/delete")):
                with self.subTest(path=f"{method} /api/v1/{kind}/{prefix}-bob{rest}"):
                    self.assertEqual(self.as_alice(method, f"/api/v1/{kind}/{prefix}-bob{rest}"), (404, False, []))

    def test_an_administrator_reaches_what_the_owner_shared_with_him_as_a_user(self):
        self.contents()
        for kind, prefix in (("notes", "n"), ("folders", "d"), ("channels", "c"), ("channels", "g")):
            with self.subTest(kind=kind, prefix=prefix):
                self.assertEqual(self.as_alice("GET", f"/api/v1/{kind}/{prefix}-shared"), (None, True, [(True, None)]))

    def test_an_administrator_keeps_his_own_notes_folders_and_channels(self):
        self.contents()
        for kind, prefix in (("notes", "n"), ("folders", "d"), ("channels", "c")):
            self.assertEqual(self.as_alice("DELETE", f"/api/v1/{kind}/{prefix}-alice/delete"),
                             (None, True, [(False, None)]))

    def test_the_lists_of_an_administrator_are_those_of_a_user(self):
        self.contents()
        for method, path in (("GET", "/api/v1/notes/"), ("GET", "/api/v1/notes/search"), ("GET", "/api/v1/folders/"),
                             ("POST", "/api/v1/folders/"), ("GET", "/api/v1/channels/list"),
                             ("GET", "/api/v1/notes/n-missing")):
            self.assertEqual(self.as_alice(method, path), (None, True, [(True, None)]), path)

    def test_an_administrator_creates_a_standard_channel_of_his_own_as_administrator(self):
        self.contents()
        self.assertEqual(self.as_alice("POST", "/api/v1/channels/create"), (None, True, [(False, None)]))

    def test_a_user_of_the_role_user_is_left_to_upstream_on_notes_folders_and_channels(self):
        self.contents()
        status, reached, _ = self.request("GET", "/api/v1/notes/n-alice", (("Authorization", "Bearer jwt-bob"),))
        self.assertEqual((status, reached, self.flags), (None, True, [(False, None)]))

    def chat(self, **form):
        body = json.dumps({"model": "m", "messages": [], **form}).encode()
        return self.as_alice("POST", "/api/chat/completions", body), body

    def test_a_chat_of_an_administrator_in_a_folder_of_another_user_answers_404(self):
        from open_webui.models.chats import Chats
        self.contents()
        Chats.folders[("chat-alice", "u-alice")] = "d-bob"
        for form in ({"folder_id": "d-bob"}, {"chat_id": "chat-alice"}, {"chat_id": "channel:c-bob"},
                     {"chat_id": "channel:g-bob"}, {"folder_id": "d-alice", "chat_id": "chat-alice"}):
            with self.subTest(form=form):
                self.assertEqual(self.chat(**form)[0], (404, False, []))

    def test_a_chat_of_an_administrator_in_his_own_or_a_shared_folder_reaches_upstream_whole(self):
        from open_webui.models.chats import Chats
        from open_webui.utils.access_control.grants import GRANTS
        self.contents()
        GRANTS.add(("u-alice", "c-shared", "write"))
        Chats.folders[("chat-alice", "u-alice")] = "d-shared"
        for form in ({}, {"folder_id": "d-alice"}, {"folder_id": "d-shared"}, {"chat_id": "chat-alice"},
                     {"chat_id": "channel:c-alice"}, {"chat_id": "channel:c-shared"},
                     {"chat_id": "channel:g-shared"}, {"folder_id": "d-missing"}):
            with self.subTest(form=form):
                answer, body = self.chat(**form)
                self.assertEqual(answer, (None, True, [(True, None)]))
                self.assertEqual(self.seen, [(body, False)])

    def test_a_channel_of_another_user_shared_only_for_reading_takes_no_reply_of_the_administrator(self):
        self.contents()
        self.assertEqual(self.chat(chat_id="channel:c-shared")[0], (404, False, []))

    def test_a_chat_of_the_form_of_anthropic_in_a_folder_of_another_user_answers_404(self):
        self.contents()
        for path in ("/api/message", "/api/v1/messages"):
            with self.subTest(path=path):
                body = json.dumps({"model": "m", "messages": [], "folder_id": "d-bob"}).encode()
                self.assertEqual(self.as_alice("POST", path, body), (404, False, []))
                body = json.dumps({"model": "m", "messages": [], "folder_id": "d-alice"}).encode()
                self.assertEqual(self.as_alice("POST", path, body), (None, True, [(True, None)]))

    def test_speech_is_made_for_the_account_upstream_acts_for(self):
        self.sign_ins()
        for path in homes.SPEECH:
            with self.subTest(path=path):
                status, reached, _ = self.request("POST", path, (("Authorization", "Bearer jwt-bob"),
                                                                 ("Cookie", "token=jwt-alice")))
                self.assertEqual((status, reached, self.flags), (None, True, [(True, "u-bob")]))

    def prompts_and_feedback(self):
        """A prompt of bob, of alice and one bob shares with alice for reading; an evaluation of each."""
        from open_webui.models.feedbacks import Feedbacks
        from open_webui.models.prompts import Prompts
        from open_webui.utils.access_control.grants import GRANTS
        self.contents()
        for owner in ("alice", "bob", "shared"):
            Prompts.items[f"p-{owner}"] = self.Resource(f"p-{owner}", "u-alice" if owner == "alice" else "u-bob")
        GRANTS.add(("u-alice", "p-shared", "read"))
        for owner in ("alice", "bob"):
            Feedbacks.items[f"e-{owner}"] = self.Resource(f"e-{owner}", f"u-{owner}")

    def test_an_administrator_reaches_no_prompt_of_another_user_and_the_shared_one_as_a_user(self):
        self.prompts_and_feedback()
        for method, rest in (("GET", ""), ("POST", "/update"), ("POST", "/access/update"),
                             ("DELETE", "/delete")):
            with self.subTest(method=method, rest=rest):
                self.assertEqual(self.as_alice(method, f"/api/v1/prompts/id/p-bob{rest}"), (404, False, []))
        self.assertEqual(self.as_alice("GET", "/api/v1/prompts/id/p-shared"), (None, True, [(True, None)]))
        self.assertEqual(self.as_alice("DELETE", "/api/v1/prompts/id/p-alice/delete"), (None, True, [(False, None)]))
        for path in ("/api/v1/prompts/", "/api/v1/prompts/list", "/api/v1/prompts/tags"):
            self.assertEqual(self.as_alice("GET", path), (None, True, [(True, None)]), path)
        self.assertEqual(self.as_alice("POST", "/api/v1/prompts/create"), (None, True, [(False, None)]))

    def test_an_evaluation_is_its_authors_alone(self):
        self.prompts_and_feedback()
        for method in ("GET", "POST", "DELETE"):
            with self.subTest(method=method):
                self.assertEqual(self.as_alice(method, "/api/v1/evaluations/feedback/e-bob"), (404, False, []))
                self.assertEqual(self.as_alice(method, "/api/v1/evaluations/feedback/e-alice"),
                                 (None, True, [(False, None)]))

    def test_an_administrator_reaches_no_calendar_of_another_user_and_the_shared_one_as_a_user(self):
        from open_webui.models.calendar import Calendars
        from open_webui.utils.access_control.grants import GRANTS
        self.contents()
        for owner in ("alice", "bob", "shared"):
            Calendars.items[f"k-{owner}"] = self.Resource(f"k-{owner}", "u-alice" if owner == "alice" else "u-bob")
        GRANTS.add(("u-alice", "k-shared", "read"))
        for method, rest in (("GET", ""), ("POST", "/update"), ("POST", "/access/update"),
                             ("DELETE", "/delete")):
            with self.subTest(method=method, rest=rest):
                self.assertEqual(self.as_alice(method, f"/api/v1/calendars/k-bob{rest}"), (404, False, []))
        self.assertEqual(self.as_alice("GET", "/api/v1/calendars/k-shared"), (None, True, [(True, None)]))
        self.assertEqual(self.as_alice("DELETE", "/api/v1/calendars/k-alice/delete"), (None, True, [(False, None)]))
        for path in ("/api/v1/calendars/", "/api/v1/calendars/events/e-bob"):
            self.assertEqual(self.as_alice("GET", path), (None, True, [(True, None)]), path)

    def identity(self, method, path, body=b"", token="jwt-alice"):
        status, reached, answer = self.request(method, path, (("Authorization", f"Bearer {token}"),), (body,))
        return status, reached

    def test_an_administrator_takes_over_no_identity_of_another_user(self):
        self.sign_ins()
        for method, rest in (("POST", "api_key/rotate"), ("GET", "oauth/sessions")):
            with self.subTest(rest=rest):
                self.assertEqual(self.identity(method, f"/api/v1/users/u-bob/{rest}"), (403, False))
                self.assertEqual(self.identity(method, f"/api/v1/users/u-alice/{rest}"), (None, True))
        for form in ({"email": "alice@e2e.test"}, {"password": "known"}, {"email": None, "password": "known"},
                     {"name": "Bob", "email": "bob@other.test", "role": "user"}, {"email": 7}):
            with self.subTest(form=form):
                self.assertEqual(self.identity("POST", "/api/v1/users/u-bob/update", json.dumps(form).encode()),
                                 (403, False))
        # the form of the administration sends the unchanged address and an empty password with a new role
        for form in ({"name": "Bob", "role": "user", "profile_image_url": "/user.png"},
                     {"name": "Bob", "role": "pending", "email": "Bob@e2e.test", "password": ""}):
            with self.subTest(form=form):
                body = json.dumps(form).encode()
                self.assertEqual(self.identity("POST", "/api/v1/users/u-bob/update", body), (None, True))
                self.assertEqual(self.seen, [(body, False)])
        email = json.dumps({"email": "new@e2e.test"}).encode()
        self.assertEqual(self.identity("POST", "/api/v1/users/u-alice/update", email, token="jwt-bob"), (None, True))

    def test_an_administrator_changes_no_e_mail_address_of_his_own_account(self):
        self.sign_ins()
        for form in ({"email": "new@e2e.test"}, {"name": "Alice", "role": "admin", "email": "bob@e2e.test"}):
            with self.subTest(form=form):
                status, reached, answer = self.request("POST", "/api/v1/users/u-alice/update",
                                                       (("Authorization", "Bearer jwt-alice"),),
                                                       (json.dumps(form).encode(),))
                self.assertEqual((status, reached), (403, False))
                self.assertIn(b"the administrator's own included", answer)
        for form in ({"name": "Alice Home", "role": "admin", "email": "ALICE@e2e.test", "password": ""},
                     {"name": "Alice Home", "role": "admin", "profile_image_url": "/user.png"}):
            with self.subTest(form=form):
                body = json.dumps(form).encode()
                self.assertEqual(self.identity("POST", "/api/v1/users/u-alice/update", body), (None, True))
                self.assertEqual(self.seen, [(body, False)])

    def test_the_sign_in_through_ldap_is_switched_off_for_everybody(self):
        self.sign_ins()
        for path in (homes.LDAP_CONFIG, homes.LDAP_CONFIG + "/server", "/api/v1/auths/ldap"):
            for token in ("jwt-alice", "jwt-bob", None):
                with self.subTest(path=path, token=token):
                    headers = (("Authorization", f"Bearer {token}"),) if token else ()
                    status, reached, answer = self.request("POST", path, headers, (b"{}",))
                    self.assertEqual((status, reached), (403, False))
                    self.assertIn(b"LDAP", answer)
        self.assertEqual(self.identity("GET", homes.LDAP_CONFIG), (None, True))

    def test_an_import_of_the_configuration_sets_no_sign_in_through_openid_connect_or_ldap(self):
        self.sign_ins()
        for config in ({"oauth.providers.oidc.sub_claim": "email"}, {"oauth": {"merge_accounts_by_email": True}},
                       {"ldap.enable": True}, {"ldap": {"server": {"host": "ldap.e2e.test"}}}):
            with self.subTest(config=config):
                body = json.dumps({"config": config}).encode()
                self.assertEqual(self.identity("POST", homes.CONFIG_IMPORT, body), (403, False))
        body = json.dumps({"config": {"ldapish.setting": True}}).encode()
        self.assertEqual(self.identity("POST", homes.CONFIG_IMPORT, body), (None, True))
        body = json.dumps({"config": {"ui.default_locale": "de-CH"}}).encode()
        self.assertEqual(self.identity("POST", homes.CONFIG_IMPORT, body), (None, True))
        self.assertEqual(self.seen, [(body, False)])

    def test_an_administrator_deletes_vectors_only_from_a_collection_he_may_change(self):
        from open_webui.utils.access_control.grants import GRANTS
        self.sign_ins()
        GRANTS.update({("u-alice", "k-alice", "write"), ("u-alice", "k-read", "read")})
        for name in ("k-bob", "k-read", None):
            with self.subTest(name=name):
                body = json.dumps({"collection_name": name, "file_id": "f-bob"}).encode()
                self.assertEqual(self.identity("POST", homes.RETRIEVAL_DELETE, body), (403, False))
        body = json.dumps({"collection_name": "k-alice", "file_id": "f-alice"}).encode()
        self.assertEqual(self.identity("POST", homes.RETRIEVAL_DELETE, body), (None, True))

    def test_an_administrator_is_a_user_of_the_role_user_on_every_route_but_those_of_the_administration(self):
        self.sign_ins()
        for method, path in (("GET", "/api/v1/chats/"), ("GET", "/api/v1/knowledge/"), ("GET", "/api/v1/tools/"),
                             ("GET", "/api/models"), ("POST", "/openai/chat/completions"), ("POST", "/ollama/api/chat"),
                             ("GET", "/oauth/clients/c1/authorize"), ("GET", "/cache/image/generations/x.png"),
                             ("GET", "/api/v1/users/user/settings"), ("POST", "/api/v1/teams/create")):
            with self.subTest(path=path):
                self.assertEqual(self.as_alice(method, path), (None, True, [(True, None)]))
                self.assertEqual(self.acting, ["u-alice"])
        for method, path in (("POST", "/api/v1/models/create"), ("GET", "/api/v1/groups/"), ("GET", "/api/usage"),
                             ("GET", "/api/v1/chats/stats/export"), ("GET", "/api/v1/chats/stats/export/c1"),
                             ("GET", "/openai/models"), ("GET", "/openai/models/0"), ("GET", "/ollama/api/tags/1"),
                             ("GET", "/ollama/v1/models"), ("POST", "/api/v1/channels/create"),
                             ("POST", "/api/v1/prompts/create")):
            with self.subTest(path=path):
                self.assertEqual(self.as_alice(method, path), (None, True, [(False, None)]))
                self.assertEqual(self.acting, ["u-alice"])

    def test_a_user_the_reindex_and_a_page_outside_the_api_keep_upstreams_account(self):
        self.sign_ins()
        for token, path in (("jwt-bob", "/api/v1/chats/"), ("jwt-reindex", "/api/v1/chats/"),
                            ("jwt-alice", "/"), ("jwt-alice", "/static/favicon.png"), ("jwt-alice", "/apiary")):
            with self.subTest(token=token, path=path):
                status, reached, _ = self.request("GET", path, (("Authorization", f"Bearer {token}"),))
                self.assertEqual((status, reached, self.flags, self.acting), (None, True, [(False, None)], [None]))

    ModelRecord = collections.namedtuple("ModelRecord", "id user_id base_model_id")

    def models(self):
        """A model of the workspace of bob, of alice, one bob shares with alice for
        reading and one for writing, and the record alice keeps of a model of a
        connection, which has no base model."""
        from open_webui.models.models import Models
        from open_webui.utils.access_control.grants import GRANTS
        self.sign_ins()
        for id, owner, base in (("m-bob", "u-bob", "stand-in"), ("m-alice", "u-alice", "stand-in"),
                                ("m-shared", "u-bob", "stand-in"), ("m-written", "u-bob", "stand-in"),
                                ("m-base", "u-alice", None), ("m-base-bob", "u-bob", None)):
            Models.items[id] = self.ModelRecord(id, owner, base)
        GRANTS.update({("u-alice", "m-shared", "read"), ("u-alice", "m-written", "read"),
                       ("u-alice", "m-written", "write")})

    def model(self, method, path, id=None, body=None, token="jwt-alice"):
        """A request to a route of one model: the id in the query, or the body."""
        status, reached, _ = self.request(method, path, (("Authorization", f"Bearer {token}"),),
                                          (json.dumps(body).encode() if body is not None else b"",),
                                          query=f"id={id}".encode() if id else b"")
        return status, reached, self.flags

    def test_an_administrator_reaches_no_model_of_the_workspace_of_another_user(self):
        self.models()
        for method, path in (("GET", "/api/v1/models/model"), ("POST", "/api/v1/models/model/toggle"),
                             ("GET", "/api/v1/models/model/profile/image"), ("GET", "/api/v1/models/model/history"),
                             ("GET", "/api/v1/models/model/history/h1"),
                             ("POST", "/api/v1/models/model/update/version")):
            with self.subTest(path=path):
                self.assertEqual(self.model(method, path, "m-bob"), (404, False, []))
        for path in sorted(homes.MODEL_BODY_ROUTES):
            with self.subTest(path=path):
                self.assertEqual(self.model("POST", path, body={"id": "m-bob", "params": {}}), (404, False, []))
                self.assertEqual(self.model("POST", path, body={"id": "m-shared"}), (404, False, []))

    def test_an_administrator_reaches_a_shared_model_as_a_user_and_his_own_and_the_configured_as_administrator(self):
        self.models()
        self.assertEqual(self.model("GET", "/api/v1/models/model", "m-shared"), (None, True, [(True, None)]))
        body = {"id": "m-written", "params": {"system": "changed"}}
        self.assertEqual(self.model("POST", "/api/v1/models/model/update", body=body), (None, True, [(True, None)]))
        self.assertEqual(self.seen, [(json.dumps(body).encode(), False)])
        for id in ("m-alice", "m-base", "m-base-bob", "stand-in-unstored"):
            with self.subTest(id=id):
                self.assertEqual(self.model("GET", "/api/v1/models/model", id), (None, True, [(False, None)]))
                self.assertEqual(self.model("POST", "/api/v1/models/model/delete", body={"id": id}),
                                 (None, True, [(False, None)]))
        # a route without an id reaches upstream with the administrator as a user, and upstream answers it
        self.assertEqual(self.model("GET", "/api/v1/models/model"), (None, True, [(True, None)]))
        self.assertEqual(self.model("GET", "/api/v1/models/model", "m-alice", token="jwt-bob"),
                         (None, True, [(False, None)]))

    def test_an_import_of_an_administrator_overwrites_no_model_of_another_user(self):
        self.models()
        for models in ([{"id": "m-bob"}], [{"id": "m-alice"}, {"id": "m-shared"}]):
            with self.subTest(models=models):
                self.assertEqual(self.model("POST", homes.MODEL_IMPORT, body={"models": models}), (403, False, []))
        body = {"models": [{"id": "m-alice"}, {"id": "m-new"}, {"id": "m-base-bob"}, {"id": "m-written"}, "x"]}
        self.assertEqual(self.model("POST", homes.MODEL_IMPORT, body=body), (None, True, [(False, None)]))
        self.assertEqual(self.seen, [(json.dumps(body).encode(), False)])

    def test_an_administrator_reads_the_preview_of_his_own_account_alone(self):
        self.sign_ins()
        alice = (("Authorization", "Bearer jwt-alice"),)
        self.assertEqual(self.request("GET", "/api/v1/users/u-bob/preview", alice)[:2], (403, False))
        self.assertEqual(self.request("GET", "/api/v1/users/u-alice/preview", alice)[:2], (None, True))

    def test_an_administrator_lists_the_teams_he_is_a_member_of_alone(self):
        self.sign_ins()
        (self.backend / "open_webui" / "models" / "teams.py").write_text(
            "class Teams:\n"
            "    @staticmethod\n"
            "    async def get_team_ids_by_member_id(user_id, db=None):\n"
            "        return {'team-alice'} if user_id == 'u-alice' else set()\n")
        teams = [{"id": "team-alice", "name": "Of alice"}, {"id": "team-bob", "name": "Of bob"}]
        status, reached, answer = self.request("GET", homes.TEAMS, (("Authorization", "Bearer jwt-alice"),),
                                               reply=json.dumps(teams).encode())
        self.assertEqual((status, reached), (200, True))
        self.assertEqual(json.loads(answer), [teams[0]])
        self.assertEqual(self.length(), len(answer))

    def test_a_pipeline_is_added_uploaded_and_configured_only_with_the_permission_for_code(self):
        self.sign_ins()
        alice = (("Authorization", "Bearer jwt-alice"),)
        for path in ("/api/v1/pipelines/upload", "/api/v1/pipelines/add", "/api/v1/pipelines/p-1/valves/update"):
            with self.subTest(path=path):
                status, reached, text = self.request("POST", path, alice)
                self.assertEqual((status, reached), (403, False))
                self.assertIn(b"OPEN_WEBUI_HOMES_ALLOW_ADMIN_CODE=true", text)
                with mock.patch.dict(os.environ, {homes.ALLOW_ADMIN_CODE: "true"}):
                    self.assertEqual(self.request("POST", path, alice)[:2], (None, True))
        # reading a pipeline and its valves stays
        self.assertEqual(self.request("GET", "/api/v1/pipelines/p-1/valves", alice)[:2], (None, True))

    def test_the_list_of_the_records_of_all_models_holds_his_own_and_the_configured_models(self):
        self.sign_ins()
        records = [{"id": "m-alice", "user_id": "u-alice", "base_model_id": "stand-in"},
                   {"id": "m-bob", "user_id": "u-bob", "base_model_id": "stand-in", "params": {"system": "bob-only"}},
                   {"id": "m-base", "user_id": "u-bob", "base_model_id": None}]
        status, reached, answer = self.request("GET", homes.MODEL_RECORDS, (("Authorization", "Bearer jwt-alice"),),
                                               reply=json.dumps(records).encode())
        self.assertEqual((status, reached), (200, True))
        self.assertEqual(json.loads(answer), [records[0], records[2]])
        self.assertEqual(self.length(), len(answer))

    def test_the_accounts_an_administrator_reads_carry_the_settings_and_the_info_of_his_own_alone(self):
        self.sign_ins()
        alice = {"id": "u-alice", "name": "Alice", "settings": {"ui": {"system": "alice-own"}}, "info": {"a": 1}}
        bob = {"id": "u-bob", "name": "Bob", "settings": {"ui": {"system": "bob-only"}}, "info": {"b": 2}}
        for method, path, form, reply, expected in (
                ("GET", "/api/v1/users/", b"", {"users": [alice, bob], "total": 2},
                 {"users": [alice, {"id": "u-bob", "name": "Bob"}], "total": 2}),
                ("GET", "/api/v1/users", b"", [alice, bob], [alice, {"id": "u-bob", "name": "Bob"}]),
                ("GET", "/api/v1/users/u-bob", b"", bob, {"id": "u-bob", "name": "Bob"}),
                ("POST", "/api/v1/users/u-bob/update", json.dumps({"name": "Bob", "role": "user"}).encode(), bob,
                 {"id": "u-bob", "name": "Bob"}),
                ("POST", "/api/v1/users/u-bob/archive", b"", bob, {"id": "u-bob", "name": "Bob"}),
                ("POST", "/api/v1/users/u-bob/restore", b"", bob, {"id": "u-bob", "name": "Bob"}),
                ("GET", "/api/v1/users/u-alice", b"", alice, alice)):
            with self.subTest(method=method, path=path):
                status, reached, answer = self.request(method, path, (("Authorization", "Bearer jwt-alice"),),
                                                       (form,), reply=json.dumps(reply).encode())
                self.assertEqual((status, reached, json.loads(answer)), (200, True, expected))
                self.assertEqual(self.length(), len(answer))
        status, _, answer = self.request("GET", "/api/v1/users/u-bob", (("Authorization", "Bearer jwt-bob"),),
                                         reply=json.dumps(bob).encode())
        self.assertEqual((status, json.loads(answer)), (200, bob))

    def test_an_administrator_reaches_his_own_knowledge_base_as_administrator_and_a_shared_one_as_a_user(self):
        from open_webui.models.knowledge import Knowledges
        from open_webui.utils.access_control.grants import GRANTS
        self.sign_ins()
        for owner in ("alice", "bob", "shared"):
            Knowledges.items[f"k-{owner}"] = self.Resource(f"k-{owner}", "u-alice" if owner == "alice" else "u-bob")
        GRANTS.add(("u-alice", "k-shared", "read"))
        self.assertEqual(self.as_alice("GET", "/api/v1/knowledge/k-alice"), (None, True, [(False, None)]))
        self.assertEqual(self.as_alice("GET", "/api/v1/knowledge/k-shared"), (None, True, [(True, None)]))
        self.assertEqual(self.as_alice("GET", "/api/v1/knowledge/k-missing"), (None, True, [(True, None)]))
        for method, path in (("GET", "/api/v1/knowledge/k-bob"), ("POST", "/api/v1/knowledge/k-shared/update")):
            with self.subTest(path=path):
                self.assertEqual(self.as_alice(method, path), (403, False, []))

    def test_upstreams_permissions_connections_and_models_of_a_connection_keep_the_administrator(self):
        modules = self.modules(self.provider)
        homes.guard(self.app(modules), object(), modules)
        for module, name, *_ in homes.PROMOTED + homes.PERMISSIONS + homes.MODELS_WITHOUT_RECORD:
            with self.subTest(function=f"{module}.{name}"):
                self.assertTrue(getattr(modules[module], name).open_webui_homes_promoted)

    def test_without_a_function_that_keeps_the_administrator_the_start_stops(self):
        for module, name, *_ in homes.PROMOTED + homes.PERMISSIONS + homes.MODELS_WITHOUT_RECORD:
            with self.subTest(function=f"{module}.{name}"):
                modules = self.modules(self.provider)
                delattr(modules[module], name)
                self.assertIn(f"{module} has no {name}; an administrator would lose", self.stopped(modules))

    def test_a_route_of_get_verified_user_outside_the_api_or_no_route_of_the_models_stops_the_start(self):
        modules = self.modules(self.provider)
        app = self.app(modules)
        app.routes.append(types.SimpleNamespace(path="/static/{path}", dependant=app.routes[0].dependant))
        self.assertIn("the routes /static/{path} take the account through get_verified_user outside",
                      self.stopped(modules, app=app))
        self.assertIn("no routes of the models of the workspace", self.stopped(modules, app=self.app(
            modules, "/api/v1/notes/{id}", "/api/v1/folders/", "/api/v1/channels/{id}", "/api/v1/prompts/id/{id}",
            "/api/v1/evaluations/feedback/{id}", "/api/v1/calendars/{calendar_id}")))

    def test_a_setting_of_an_administrator_names_no_file_of_another_user_as_a_picture(self):
        self.sign_ins()
        alice = (("Authorization", "Bearer jwt-alice"),)
        for path in sorted(homes.CONFIG_FILES):
            with self.subTest(path=path):
                foreign = json.dumps({"TOOL_SERVER_CONNECTIONS": [{"info": {
                    "profile_image_url": "/api/v1/files/f-bob/content"}}]}).encode()
                # JSON names the same address with slashes escaped as \/ and as their Unicode escape
                for named in (foreign, foreign.replace(b"/", b"\\/"), foreign.replace(b"/", b"\\u002f")):
                    status, reached, body = self.request("POST", path, alice, (named,))
                    self.assertEqual((status, reached), (403, False), named)
                    self.assertIn(b"OPEN_WEBUI_HOMES", body)
                own = foreign.replace(b"f-bob", b"f-alice")
                self.assertEqual(self.request("POST", path, alice, (own,), reply=b"{}")[:2], (200, True))
        # a user of the role user is left to upstream, which refuses him the settings
        foreign = b'{"url": "/api/v1/files/f-alice/content"}'
        self.assertEqual(self.request("POST", "/api/v1/configs/connectors", (("Authorization", "Bearer jwt-bob"),),
                                      (foreign,))[:2], (None, True))

    def test_a_change_of_the_access_to_a_canvas_or_an_artifact_lets_the_administrators_without_access_leave(self):
        self.sign_ins()
        for kind in ("canvases", "artifacts"):
            for token, reply, expected in (("jwt-bob", b"{}", [mock.call(kind, "r1")]),
                                           ("jwt-alice", b"{}", [mock.call(kind, "r1")]),
                                           ("jwt-bob", None, [])):
                with self.subTest(kind=kind, token=token, reply=reply), \
                        mock.patch.object(homes, "evict_from_room", mock.AsyncMock()) as evict:
                    self.request("POST", f"/api/v1/{kind}/r1/access/update", (("Authorization", f"Bearer {token}"),),
                                 reply=reply)
                    self.assertEqual(evict.call_args_list, expected)

    def test_every_request_the_guard_demotes_reads_the_account_of_the_administrator_as_a_user(self):
        self.sign_ins()
        acting = []
        for method, path, body in (("POST", "/api/chat/completions", (b"{}",)), ("POST", "/api/v1/mcp", (b"{}",)),
                                   ("POST", "/api/v1/artifacts/r1/call", (b"{}",)),
                                   ("GET", "/api/v1/users/u-alice", ()), ("GET", "/api/v1/groups/", ())):
            self.request(method, path, (("Authorization", "Bearer jwt-alice"),), body,
                         work=lambda: acting.append(homes.ACTING.get()))
        self.request("POST", "/api/v1/mcp", (("Authorization", "Bearer jwt-bob"),), (b"{}",),
                     work=lambda: acting.append(homes.ACTING.get()))
        # the route of the users resolves get_admin_user, whose override clears ACTING inside FastAPI
        self.assertEqual(acting, ["u-alice", "u-alice", "u-alice", "u-alice", None, None])

    def test_the_change_of_a_machine_on_the_host_by_an_import_of_the_settings_is_refused(self):
        self.sign_ins()
        local = (b'{"config": {"machines.connections": [{"id": "x", "url": "local://x", "local": {}}]}}',)
        remote = (b'{"config": {"machines.connections": [{"id": "x", "ssh": {"host": "h"}}]}}',)
        alice = (("Authorization", "Bearer jwt-alice"),)
        status, reached, text = self.request("POST", "/api/v1/configs/import", alice, local)
        self.assertEqual((status, reached), (403, False))
        self.assertIn(homes.ALLOW_ADMIN_CODE.encode(), text)
        self.assertEqual(self.request("POST", "/api/v1/configs/import", alice, remote)[:2], (None, True))
        with mock.patch.dict(os.environ, {homes.ALLOW_ADMIN_CODE: "true"}):
            self.assertEqual(self.request("POST", "/api/v1/configs/import", alice, local)[:2], (None, True))

    def test_a_webhook_of_an_administrator_receives_only_his_own_events(self):
        self.sign_ins()
        # upstream's webhooks as they are stored: one of every user, one of alice alone
        (self.backend / "open_webui" / "events.py").write_text(
            "async def get_event_webhooks():\n"
            "    return [{'id': 'w-all', 'targets': None}, {'id': 'w-alice', 'targets': [{'type': 'user', "
            "'id': 'u-alice'}]}]\n")
        alice, bob = (("Authorization", "Bearer jwt-alice"),), (("Authorization", "Bearer jwt-bob"),)
        own = '[{"type": "user", "id": "u-alice"}]'
        for method, path, body, allowed in (
                ("POST", "/api/events/webhooks", '{"url": "", "events": ["*"]}', False),
                ("POST", "/api/events/webhooks", '{"url": "", "targets": null}', False),
                ("POST", "/api/events/webhooks", '{"url": "", "targets": [{"type": "group", "id": "g-1"}]}', False),
                ("POST", "/api/events/webhooks", '{"url": "", "targets": [{"type": "user", "id": "u-bob"}]}', False),
                ("POST", "/api/events/webhooks", '{"url": "", "targets": [{"type": "user", "id": "u-alice"}, '
                                                 '{"type": "user", "id": "u-bob"}]}', False),
                ("POST", "/api/events/webhooks", f'{{"url": "", "targets": {own}}}', True),
                ("POST", "/api/events/webhooks", '{"url": "", "targets": [{"type": " user ", "id": "u-alice "}]}',
                 True),
                ("POST", "/api/events/webhooks", '{"url": "", "targets": []}', True),
                ("PUT", "/api/events/webhooks/w-alice", '{"url": "https://x.e2e.test/"}', True),
                ("PUT", "/api/events/webhooks/w-all", '{"url": "https://x.e2e.test/"}', False),
                ("PUT", "/api/events/webhooks/w-all", f'{{"targets": {own}}}', True),
                ("PUT", "/api/events/webhooks/w-alice", '{"targets": null}', False),
                ("PUT", "/api/events/webhooks/w-missing", '{"url": "https://x.e2e.test/"}', True),
                # a body that is no form passes on to upstream, which answers 422
                ("POST", "/api/events/webhooks", "[]", True)):
            with self.subTest(method=method, body=body):
                status, reached, text = self.request(method, path, alice, (body.encode(),))
                self.assertEqual((status, reached), (None, True) if allowed else (403, False))
                if not allowed:
                    self.assertIn(b"OPEN_WEBUI_HOMES", text)
        # a user of the role user is left to upstream, which refuses him the webhooks
        self.assertEqual(self.request("POST", "/api/events/webhooks", bob, (b'{"url": ""}',))[:2], (None, True))

    def test_an_import_of_the_settings_sets_no_webhook_for_the_events_of_other_users(self):
        self.sign_ins()
        alice = (("Authorization", "Bearer jwt-alice"),)
        for config, allowed in (({"webhook_url": "http://x.e2e.test/hook"}, False),
                                ({"events.webhooks": [{"id": "w", "url": "", "events": ["*"]}]}, False),
                                ({"events.webhooks": [{"id": "w", "targets": None}]}, False),
                                ({"events.webhooks": [{"id": "w", "targets": [{"type": "group", "id": "g"}]}]}, False),
                                ({"webhook_url": ""}, True), ({"webhook_url": None}, True),
                                ({"events.webhooks": []}, True),
                                ({"events.webhooks": [{"id": "w", "targets": [{"type": "user", "id": "u-alice"}]}]},
                                 True),
                                ({"ui.default_models": "m"}, True)):
            with self.subTest(config=config):
                body = json.dumps({"config": config}).encode()
                status, reached, _ = self.request("POST", "/api/v1/configs/import", alice, (body,))
                self.assertEqual((status, reached), (None, True) if allowed else (403, False))

    def test_the_leaderboard_and_the_overview_of_a_model_read_the_tags_of_the_administrator_alone(self):
        self.sign_ins()
        own = []
        for method, path, token in (("GET", "/api/v1/evaluations/leaderboard", "jwt-alice"),
                                    ("GET", "/api/v1/analytics/models/m/x/overview", "jwt-alice"),
                                    ("GET", "/api/v1/evaluations/leaderboard", "jwt-bob"),
                                    ("GET", "/api/v1/evaluations/leaderboard/m/history", "jwt-alice")):
            self.request(method, path, (("Authorization", f"Bearer {token}"),),
                         work=lambda: own.append(homes.OWN.get()))
        self.assertEqual(own, ["u-alice", "u-alice", None, None])


class Reloaded(unittest.TestCase):
    """The account a tool, an event of the Socket.IO server or a run in the
    background reads again, the page of an artifact, and the administrators who
    leave the room of a canvas or an artifact."""

    def setUp(self):
        self.accounts = {"u-alice": Model("u-alice", "admin"), "u-bob": Model("u-bob", "user"),
                         "u-carol": Model("u-carol", "admin")}

        async def get_user_by_id(id, db=None):
            return self.accounts.get(id)
        self.lookup = homes.demoting_lookup(get_user_by_id)

    def read(self, user_id, demote=False, acting=None, administrator=None):
        async def run():
            flags = homes.DEMOTE.set(demote), homes.ACTING.set(acting), homes.ADMINISTRATOR.set(administrator)
            try:
                account = await self.lookup(user_id)
                return account.role, homes.ADMINISTRATOR.get()
            finally:
                homes.ADMINISTRATOR.reset(flags[2])
                homes.ACTING.reset(flags[1])
                homes.DEMOTE.reset(flags[0])
        return asyncio.run(run())

    def test_the_administrator_an_event_a_run_or_a_tool_acts_for_is_read_as_a_user(self):
        self.assertEqual(self.read("u-alice", True, "u-alice"), ("user", "u-alice"))
        self.assertEqual(self.read("u-alice", True, "u-alice", "u-alice"), ("user", "u-alice"))

    def test_every_other_reading_of_an_account_stays_unchanged(self):
        # the Admin Panel reads the administrator's own account with its role
        self.assertEqual(self.read("u-alice", True, None, "u-alice"), ("admin", "u-alice"))
        self.assertEqual(self.read("u-alice", False, "u-alice"), ("admin", None))
        self.assertEqual(self.read("u-carol", True, "u-alice"), ("admin", None))
        self.assertEqual(self.read("u-bob", True, "u-bob"), ("user", None))

    def test_an_event_of_the_socket_server_acts_for_the_account_of_its_session(self):
        # the session holds the account as the token resolved it for the Socket.IO server, a user
        sessions = {"s-alice": {"user": {"id": "u-alice", "role": "user"}},
                    "s-bob": {"user": {"id": "u-bob", "role": "user"}}, "s-empty": {}}

        async def get_session(sid):
            return sessions[sid]
        server = types.SimpleNamespace(get_session=get_session)
        users = types.SimpleNamespace(get_user_by_id=self.lookup)
        seen = []

        async def handler(sid, data=None):
            seen.append((homes.DEMOTE.get(), homes.ACTING.get(), homes.ADMINISTRATOR.get()))
            return data
        event = homes.socket_event(handler, server, users)
        self.assertEqual(asyncio.run(event("s-alice", "x")), "x")
        for sid in ("s-bob", "s-empty", "s-gone"):
            asyncio.run(event(sid))
        # the administrator keeps his permissions through ADMINISTRATOR, as over HTTP
        self.assertEqual(seen, [(True, "u-alice", "u-alice"), (True, "u-bob", None), (False, None, None),
                                (False, None, None)])
        handlers = {"/": {"artifact:join": handler, "sync": lambda sid: sid}}
        homes.socket_events(types.SimpleNamespace(get_session=get_session, handlers=handlers), users)
        self.assertIs(handlers["/"]["artifact:join"].__wrapped__, handler)
        self.assertEqual(handlers["/"]["sync"]("s"), "s")

    def test_the_administrator_keeps_his_permissions_in_an_event_of_the_socket_server(self):
        """upstream's live editor of a note asks has_permission for the account of the
        session, whose role is user: the administrator gets every permission for
        his own account, as over HTTP, and another user keeps his own."""
        async def get_session(sid):
            return {"user": {"id": {"s-alice": "u-alice", "s-bob": "u-bob"}[sid], "role": "user"}}

        async def has_permission(user_id, permission_key, default_permissions={}, db=None):
            return False
        permitted = homes.permitting(has_permission)

        async def join_note(sid, data=None):
            session = await get_session(sid)
            return await permitted(session["user"]["id"], "features.notes")
        event = homes.socket_event(join_note, types.SimpleNamespace(get_session=get_session),
                                   types.SimpleNamespace(get_user_by_id=self.lookup))
        self.assertEqual((asyncio.run(event("s-alice")), asyncio.run(event("s-bob"))), (True, False))

    def test_the_connect_without_a_session_keeps_the_permissions_of_the_administrator_of_the_token(self):
        async def get_session(sid):
            raise KeyError(sid)

        async def by_token(token, *, via_cookie=False):
            return {"t-alice": Model("u-alice", "admin"), "t-bob": Model("u-bob", "user")}.get(token)
        verified = homes.as_user_by_token(by_token)
        seen = []

        async def connect(sid, environ, auth):
            account = await verified(auth["token"])
            seen.append((account.role, homes.ADMINISTRATOR.get()))
        event = homes.socket_event(connect, types.SimpleNamespace(get_session=get_session),
                                   types.SimpleNamespace(get_user_by_id=self.lookup))
        for token in ("t-alice", "t-bob"):
            asyncio.run(event("s-new", {}, {"token": token}))
        self.assertEqual(seen, [("user", "u-alice"), ("user", None)])
        self.assertIsNone(homes.ADMINISTRATOR.get())

    def test_a_run_in_the_background_acts_for_the_account_it_belongs_to(self):
        seen = []

        async def _execute_automation(app, automation, variables, trigger):
            seen.append((homes.DEMOTE.get(), homes.ACTING.get(), await self.lookup(automation.user_id)))
        run = homes.acting_for(_execute_automation, homes.automation_owner)
        asyncio.run(run(None, types.SimpleNamespace(user_id="u-alice"), {}, "manual"))
        self.assertEqual(seen[0][:2], (True, "u-alice"))
        self.assertEqual(seen[0][2].role, "user")
        asyncio.run(run(None, types.SimpleNamespace(user_id=None), {}, "manual"))
        self.assertEqual(seen[1][:2], (False, None))

    def test_a_run_in_the_background_that_is_missing_stops_the_start(self):
        async def present(*args, **kwargs):
            return None
        modules = {module: types.SimpleNamespace(**{name: present}) for module, name, _ in homes.BACKGROUND}
        self.assertEqual(len(homes.background_runs(modules)), 3)
        for module, name, _ in homes.BACKGROUND:
            with self.subTest(function=name):
                missing = {**modules, module: types.SimpleNamespace(**{name: lambda: None})}
                with self.assertRaises(SystemExit) as stop:
                    homes.background_runs(missing)
                self.assertIn(f"{module} has no {name} as a coroutine", str(stop.exception))

    def test_an_administrator_opens_the_page_of_another_users_artifact_only_with_access(self):
        artifacts = {"a-bob": types.SimpleNamespace(id="a-bob", user_id="u-bob"),
                     "a-alice": types.SimpleNamespace(id="a-alice", user_id="u-alice")}
        grants = {("u-carol", "a-bob")}

        async def get_artifact_by_id(id, db=None):
            return artifacts.get(id)

        async def has_artifact_access(user_id, artifact, permission="read", db=None):
            return (user_id, artifact.id) in grants

        async def get_artifact_page(token, path):
            return "page"
        tokens = {f"t-{user}-{artifact}": {"typ": "artifact_view", "user": f"u-{user}", "artifact": f"a-{artifact}"}
                  for user in ("alice", "bob", "carol") for artifact in ("alice", "bob")}

        class HTTPException(Exception):
            def __init__(self, status_code, detail=None):
                super().__init__(detail)
                self.status_code = status_code
        with mock.patch.dict(sys.modules, {"fastapi": types.SimpleNamespace(HTTPException=HTTPException)}):
            page = homes.artifact_page(get_artifact_page, types.SimpleNamespace(get_artifact_by_id=get_artifact_by_id),
                                       types.SimpleNamespace(get_user_by_id=self.lookup), has_artifact_access,
                                       tokens.get)
        with self.assertRaises(Exception) as refusal:
            asyncio.run(page("t-alice-bob", "index.html"))
        self.assertEqual(refusal.exception.status_code, 404)
        for token in ("t-alice-alice", "t-carol-bob", "t-bob-bob", "t-bob-alice", "expired"):
            with self.subTest(token=token):
                self.assertEqual(asyncio.run(page(token, "index.html")), "page")

    def test_the_administrators_without_access_leave_the_room_and_the_owner_and_users_stay(self):
        canvas = types.SimpleNamespace(id="c1", user_id="u-bob")
        left = []

        async def get_canvas_by_id(id, db=None):
            return canvas if id == "c1" else None

        async def has_canvas_access(user_id, found, permission="read", db=None):
            return user_id == "u-carol"

        rooms = []

        async def get_session_pool_batches(room=None):
            # with Redis upstream narrows a room only for notes and chats, so the guard reads every session
            rooms.append(room)
            yield [("s1", {"id": "u-alice"}), ("s2", {"id": "u-bob"}), ("s3", {"id": "u-carol"}), ("s4", None)]

        async def leave_room_for_users(room, user_ids):
            left.append((room, sorted(user_ids)))

        async def get_users_by_user_ids(user_ids, db=None):
            return [self.accounts[user_id] for user_id in user_ids if user_id in self.accounts]

        def module(name, **attributes):
            found = type(sys)(name)
            vars(found).update(attributes)
            return found
        fakes = {"open_webui": module("open_webui"),
                 "open_webui.models": module("open_webui.models"),
                 "open_webui.models.users": module("open_webui.models.users", Users=types.SimpleNamespace(
                     get_users_by_user_ids=get_users_by_user_ids)),
                 "open_webui.models.canvases": module("open_webui.models.canvases", Canvases=types.SimpleNamespace(
                     get_canvas_by_id=get_canvas_by_id)),
                 "open_webui.socket": module("open_webui.socket"),
                 "open_webui.socket.main": module("open_webui.socket.main",
                                                  get_session_pool_batches=get_session_pool_batches,
                                                  leave_room_for_users=leave_room_for_users),
                 "open_webui.utils": module("open_webui.utils"),
                 "open_webui.utils.access_control": module("open_webui.utils.access_control"),
                 "open_webui.utils.access_control.canvases": module("open_webui.utils.access_control.canvases",
                                                                    has_canvas_access=has_canvas_access)}
        with mock.patch.dict(sys.modules, fakes):
            asyncio.run(homes.evict_from_room("canvases", "c1"))
            asyncio.run(homes.evict_from_room("canvases", "c-gone"))
        self.assertEqual(left, [("doc_canvas:c1", ["u-alice"])])
        self.assertEqual(rooms, [None])

    def test_a_route_of_get_admin_user_reads_every_account_as_it_is(self):
        fastapi = type(sys)("fastapi")
        fastapi.Depends = lambda dependency: dependency
        admin, user = Model("u-alice", "admin"), Model("u-bob", "user")

        def get_admin_user(user):
            if user.role != "admin":
                raise PermissionError("401")
            return user
        with mock.patch.dict(sys.modules, {"fastapi": fastapi}):
            administrator = homes.administrator_route(get_admin_user, None)

        async def route(account):
            homes.ACTING.set("u-alice")
            checked = await administrator(user=account)
            # FastAPI awaits the dependency in the task of the route, which then reads the account
            return checked, homes.ACTING.get(), await self.lookup("u-alice")
        demoting = homes.DEMOTE.set(True)
        try:
            checked, acting, read = asyncio.run(route(admin))
            self.assertEqual((checked, acting, read.role), (admin, None, "admin"))
            with self.assertRaises(PermissionError):
                asyncio.run(route(user))
        finally:
            homes.DEMOTE.reset(demoting)

    def test_without_the_permission_for_code_no_machine_runs_on_the_host(self):
        class MachineError(Exception):
            pass

        class LocalHost:
            def __init__(self):
                self.started = True
        refused = homes.refused_local_host(LocalHost, MachineError)
        with self.assertRaises(MachineError) as raised:
            refused()
        self.assertIn(homes.ALLOW_ADMIN_CODE, str(raised.exception))
        self.assertTrue(issubclass(refused, LocalHost))
        self.assertEqual(refused.__name__, "LocalHost")


class Speeches(Store):
    """The SPEECH_CACHE_DIR of upstream's speech route, and the CACHE_DIR of its
    OpenAI router, which joins audio/speech to it."""

    def setUp(self):
        super().setUp()
        fastapi = types.ModuleType("fastapi")

        class HTTPException(Exception):
            def __init__(self, status_code, detail=None):
                super().__init__(detail)
                self.status_code, self.detail = status_code, detail
        fastapi.HTTPException = HTTPException
        patched = mock.patch.dict(sys.modules, {"fastapi": fastapi})
        patched.start()
        self.addCleanup(patched.stop)
        self.speeches = homes.Speeches(self.store)

    def spoken(self, account, call, swap=None):
        """The result of call in a request of the speech route; swap runs before
        the guard keeps what upstream wrote at the end of the request."""
        speaking, staged = homes.SPEAKER.set(account), homes.STAGED.set([])
        try:
            result = call()
            if swap:
                swap()
            return result
        finally:
            for staging in homes.STAGED.get():
                staging.keep()
            homes.STAGED.reset(staged)
            homes.SPEAKER.reset(speaking)

    def forbidden(self, account, call):
        with self.assertRaises(Exception) as refusal:
            self.spoken(account, call)
        self.assertEqual(refusal.exception.status_code, 403)
        return refusal.exception.detail

    def synthesised(self, swap=None):
        """A new speech as upstream's speech route writes it: the speech, its .mime
        and its .json by the paths of SPEECH_CACHE_DIR."""
        def write():
            paths = []
            for filename, contents in (("hash.mp3", b"spoken"), ("hash.json", b"{}")):
                path = self.speeches.joinpath(filename)
                if filename.endswith(".mp3"):
                    path.with_suffix(".mime").write_bytes(b"audio/mpeg")
                path.write_bytes(contents)
                paths.append(path)
            return paths
        return self.spoken(Account("u-bob", "user"), write, swap)

    def test_speech_lands_below_the_subdirectory_of_the_home_of_the_account(self):
        paths = self.synthesised()
        directory = self.root / "bob" / "ai" / "open-webui" / "audio" / "speech"
        self.assertFalse(any(homes.below(str(path), str(self.root)) for path in paths))
        self.assertEqual([(directory / name).read_bytes() for name in ("hash.mp3", "hash.mime", "hash.json")],
                         [b"spoken", b"audio/mpeg", b"{}"])
        self.assertEqual(self.listing(self.root / "alice"), [])

    def test_a_link_placed_in_the_home_while_upstream_writes_the_speech_leaves_its_target_unchanged(self):
        target = self.store.write("u-alice", ALICE_FILE, b"harbour")
        directory = self.root / "bob" / "ai" / "open-webui" / "audio" / "speech"

        def place_links():
            for filename in ("hash.mp3", "hash.mime", "hash.json"):
                (directory / filename).symlink_to(target)
        self.synthesised(place_links)
        self.assertEqual(pathlib.Path(target).read_bytes(), b"harbour")
        self.assertEqual([(directory / name).read_bytes() for name in ("hash.mp3", "hash.mime", "hash.json")],
                         [b"spoken", b"audio/mpeg", b"{}"])
        self.assertFalse(any((directory / name).is_symlink() for name in ("hash.mp3", "hash.mime", "hash.json")))

    def test_existing_speech_is_handed_out_opened_with_its_mime_file_beside_it(self):
        self.addCleanup(self.store.opened.retire, float("inf"))
        directory = self.root / "bob" / "ai" / "open-webui" / "audio" / "speech"
        directory.mkdir(parents=True)
        (directory / "hash.mp3").write_bytes(b"spoken")
        (directory / "hash.mime").write_bytes(b"audio/mpeg")
        path = self.spoken(Account("u-bob", "user"), lambda: self.speeches.joinpath("hash.mp3"))
        self.assertFalse(homes.below(str(path), str(self.root)))
        decoy = self.root / "alice" / "speech"
        decoy.mkdir()
        (decoy / "hash.mp3").write_bytes(b"of alice")
        directory.rename(directory.with_name("moved"))
        directory.symlink_to(decoy)
        self.assertEqual((path.read_bytes(), path.with_suffix(".mime").read_bytes()), (b"spoken", b"audio/mpeg"))

    def test_the_openai_router_reaches_the_speech_of_the_account_through_its_cache_directory(self):
        cache = homes.SpeechCache(self.speeches)
        speeches = cache / "audio" / "speech"
        self.assertIs(speeches, self.speeches)
        self.spoken(Account("u-bob", "user"), lambda: speeches.mkdir(parents=True, exist_ok=True))
        self.assertTrue((self.root / "bob" / "ai" / "open-webui" / "audio" / "speech").is_dir())
        self.assertIn("keeps only speech", self.forbidden(Account("u-bob", "user"), lambda: cache / "image"))

    def test_a_link_another_user_places_under_the_hash_of_a_text_is_refused(self):
        target = self.store.write("u-alice", ALICE_FILE, b"harbour")
        directory = self.root / "bob" / "ai" / "open-webui" / "audio" / "speech"
        directory.mkdir(parents=True)
        (directory / "hash.mp3").symlink_to(target)
        detail = self.forbidden(Account("u-bob", "user"), lambda: self.speeches / "hash.mp3")
        self.assertIn("symbolic link", detail)

    def test_speech_without_an_account_or_without_a_home_is_refused_and_creates_none(self):
        self.forbidden(None, lambda: self.speeches.joinpath("hash.mp3"))
        self.forbidden(Account("u-dave", "user"), lambda: self.speeches.joinpath("hash.mp3"))
        self.assertEqual(self.listing(self.root), ["alice", "bob"])

    def test_a_directory_of_the_speech_that_is_a_link_out_of_the_home_is_refused(self):
        (self.root / "bob" / "ai" / "open-webui").mkdir(parents=True)
        (self.root / "alice" / "audio" / "speech").mkdir(parents=True)
        os.symlink(self.root / "alice" / "audio", self.root / "bob" / "ai" / "open-webui" / "audio")
        self.forbidden(Account("u-bob", "user"), lambda: self.speeches.joinpath("hash.mp3"))
        self.assertEqual(self.listing(self.root / "alice"), ["audio", "audio/speech"])


if __name__ == "__main__":
    unittest.main()
