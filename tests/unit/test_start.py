"""bin/start.py: secrets from files, the list of the variables of Open WebUI,
the settings that cannot work in the image, the secret key in the data
directory, the uvicorn command line, the reindex and the health check."""
import http.server
import importlib.util
import json
import os
import pathlib
import stat
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

START = pathlib.Path(__file__).resolve().parents[2] / "bin" / "start.py"
spec = importlib.util.spec_from_file_location("start", START)
start = importlib.util.module_from_spec(spec)
spec.loader.exec_module(start)

# variables of Open WebUI as the build lists them; LDAP_CA_CERT_FILE is one
# Open WebUI reads as a path itself
VARIABLES = {"OPENAI_API_KEY", "OPENAI_API_BASE_URL", "WEBUI_SECRET_KEY", "LDAP_CA_CERT_FILE", "ENABLE_AUDIT_LOGS",
             "ENABLE_AUDIT_LOGS_FILE"}


class Directory(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = pathlib.Path(self.directory.name)

    def secret(self, name, content):
        path = self.path / name
        path.write_bytes(content) if isinstance(content, bytes) else path.write_text(content, encoding="utf-8")
        return str(path)


class SecretsFromFiles(Directory):
    def test_file_becomes_the_variable(self):
        path = self.secret("key", "the-litellm-key\n")
        result = start.secrets_from_files({"OPENAI_API_KEY_FILE": path}, VARIABLES)
        self.assertEqual(result, {"OPENAI_API_KEY": "the-litellm-key"})

    def test_every_file_variable_of_open_webui_is_read(self):
        result = start.secrets_from_files({
            "OPENAI_API_KEY_FILE": self.secret("openai", "o"),
            "WEBUI_SECRET_KEY_FILE": self.secret("webui", "w"),
            "OPENAI_API_BASE_URL": "http://litellm:4000/v1",
        }, VARIABLES)
        self.assertEqual(result, {
            "OPENAI_API_KEY": "o",
            "WEBUI_SECRET_KEY": "w",
            "OPENAI_API_BASE_URL": "http://litellm:4000/v1",
        })

    def test_library_and_path_variables_stay_untouched_beside_a_secret(self):
        environment = {
            "AWS_SHARED_CREDENTIALS_FILE": "/run/secrets/aws",
            "AWS_CONFIG_FILE": "/run/secrets/aws-config",
            "AWS_WEB_IDENTITY_TOKEN_FILE": "/run/secrets/token",
            "SSL_CERT_FILE": "/etc/ssl/own.pem",
            "LDAP_CA_CERT_FILE": "/etc/ssl/ldap.pem",
            "ENABLE_AUDIT_LOGS_FILE": "true",
            "OPENAI_API_KEY_FILE": self.secret("openai", "o"),
        }
        result = start.secrets_from_files(dict(environment), VARIABLES)
        expected = {name: value for name, value in environment.items() if name != "OPENAI_API_KEY_FILE"}
        self.assertEqual(result, {**expected, "OPENAI_API_KEY": "o"})

    def test_both_sources_for_one_key_stop_the_start(self):
        path = self.secret("key", "file-key")
        with self.assertRaises(SystemExit) as stopped:
            start.secrets_from_files({"OPENAI_API_KEY_FILE": path, "OPENAI_API_KEY": "env-key"}, VARIABLES)
        self.assertIn("both set", str(stopped.exception))

    def test_missing_file_stops_the_start_and_names_it(self):
        with self.assertRaises(SystemExit) as stopped:
            start.secrets_from_files({"OPENAI_API_KEY_FILE": "/run/secrets/absent"}, VARIABLES)
        self.assertIn("/run/secrets/absent", str(stopped.exception))

    def test_empty_file_stops_the_start(self):
        with self.assertRaises(SystemExit) as stopped:
            start.secrets_from_files({"OPENAI_API_KEY_FILE": self.secret("empty", "\n")}, VARIABLES)
        self.assertIn("empty", str(stopped.exception))

    def test_a_file_that_is_no_utf8_stops_the_start_and_names_it(self):
        path = self.secret("binary", b"\xff\xfe\xfa")
        with self.assertRaises(SystemExit) as stopped:
            start.secrets_from_files({"OPENAI_API_KEY_FILE": path}, VARIABLES)
        self.assertIn(path, str(stopped.exception))
        self.assertIn("no UTF-8", str(stopped.exception))

    def test_empty_file_variable_is_ignored(self):
        self.assertEqual(start.secrets_from_files({"OPENAI_API_KEY_FILE": ""}, VARIABLES), {})


class ListVariables(Directory):
    def source(self, text):
        (self.path / "env.py").write_text(text, encoding="utf-8")
        return str(self.path)

    def test_the_variables_of_the_source_are_listed_and_read_back(self):
        directory = self.source("A = os.getenv('OPENAI_API_KEY', '')\nB = os.environ.get(\"OPENAI_API_BASE_URL\")\n"
                                "C = os.environ['WEBUI_SECRET_KEY']\nD = os.getenv('LDAP_CA_CERT_FILE')\n")
        output = self.path / "variables.txt"
        self.assertEqual(start.list_variables(directory, str(output)), 0)
        self.assertEqual(start.known_variables(str(output)),
                         {"OPENAI_API_KEY", "OPENAI_API_BASE_URL", "WEBUI_SECRET_KEY", "LDAP_CA_CERT_FILE"})

    def test_a_source_without_the_required_variables_stops_the_build_and_names_them(self):
        directory = self.source("A = os.getenv('OPENAI_API_KEY', '')\n")
        with self.assertRaises(SystemExit) as stopped:
            start.list_variables(directory, str(self.path / "variables.txt"))
        self.assertIn("OPENAI_API_BASE_URL, WEBUI_SECRET_KEY", str(stopped.exception))
        self.assertFalse((self.path / "variables.txt").exists())


class SecretKey(Directory):
    def stored(self):
        return self.path / start.KEY_FILE_NAME

    def test_generated_once_into_the_data_directory_owner_only(self):
        result = start.secret_key({"DATA_DIR": str(self.path)})
        self.assertEqual(self.stored().read_text(encoding="utf-8").strip(), result["WEBUI_SECRET_KEY"])
        self.assertGreaterEqual(len(result["WEBUI_SECRET_KEY"]), 32)
        self.assertEqual(stat.S_IMODE(self.stored().stat().st_mode), 0o600)
        self.assertEqual(sorted(path.name for path in self.path.iterdir()), [start.KEY_FILE_NAME])

    def test_reused_at_the_next_start(self):
        first = start.secret_key({"DATA_DIR": str(self.path)})["WEBUI_SECRET_KEY"]
        second = start.secret_key({"DATA_DIR": str(self.path)})["WEBUI_SECRET_KEY"]
        self.assertEqual(first, second)

    def test_a_key_another_start_linked_first_wins(self):
        link = os.link

        def concurrent(source, target):
            pathlib.Path(target).write_text("the-other-start\n", encoding="utf-8")
            return link(source, target)

        with mock.patch.object(start.os, "link", side_effect=concurrent):
            result = start.secret_key({"DATA_DIR": str(self.path)})
        self.assertEqual(result["WEBUI_SECRET_KEY"], "the-other-start")
        self.assertEqual(sorted(path.name for path in self.path.iterdir()), [start.KEY_FILE_NAME])

    def test_a_file_system_without_hard_links_stops_the_start_and_names_it(self):
        refused = OSError(1, "Operation not permitted")
        with mock.patch.object(start.os, "link", side_effect=refused):
            with self.assertRaises(SystemExit) as stopped:
                start.secret_key({"DATA_DIR": str(self.path)})
        self.assertEqual(str(stopped.exception),
                         f"start: the secret key {self.stored()} cannot be created: Operation not permitted")
        self.assertEqual(list(self.path.iterdir()), [])

    def test_an_empty_file_that_fills_shortly_after_is_read(self):
        self.stored().write_text("", encoding="utf-8")
        timer = threading.Timer(0.3, lambda: self.stored().write_text("written-late\n", encoding="utf-8"))
        timer.start()
        self.addCleanup(timer.cancel)
        self.assertEqual(start.secret_key({"DATA_DIR": str(self.path)})["WEBUI_SECRET_KEY"], "written-late")

    def test_a_wider_mode_of_a_stored_key_is_tightened(self):
        self.stored().write_text("stored\n", encoding="utf-8")
        self.stored().chmod(0o644)
        self.assertEqual(start.secret_key({"DATA_DIR": str(self.path)})["WEBUI_SECRET_KEY"], "stored")
        self.assertEqual(stat.S_IMODE(self.stored().stat().st_mode), 0o600)

    def test_a_given_key_wins_and_nothing_is_written(self):
        result = start.secret_key({"DATA_DIR": str(self.path), "WEBUI_SECRET_KEY": "given"})
        self.assertEqual(result["WEBUI_SECRET_KEY"], "given")
        self.assertFalse(self.stored().exists())

    def test_the_deprecated_jwt_key_wins_as_upstream(self):
        result = start.secret_key({"DATA_DIR": str(self.path), "WEBUI_JWT_SECRET_KEY": "jwt"})
        self.assertNotIn("WEBUI_SECRET_KEY", result)
        self.assertFalse(self.stored().exists())

    def test_an_empty_stored_key_stops_the_start(self):
        self.stored().write_text("\n", encoding="utf-8")
        with mock.patch.object(start, "KEY_READ_PAUSE", 0.01):
            with self.assertRaises(SystemExit) as stopped:
                start.secret_key({"DATA_DIR": str(self.path)})
        self.assertIn("is empty", str(stopped.exception))

    def test_a_stored_key_that_is_no_utf8_stops_the_start_and_names_it(self):
        self.stored().write_bytes(b"\xff\xfe")
        with self.assertRaises(SystemExit) as stopped:
            start.secret_key({"DATA_DIR": str(self.path)})
        self.assertIn(str(self.stored()), str(stopped.exception))

    def test_a_read_only_data_directory_stops_the_start_and_names_it(self):
        self.path.chmod(0o555)
        self.addCleanup(self.path.chmod, 0o755)
        with self.assertRaises(SystemExit) as stopped:
            start.secret_key({"DATA_DIR": str(self.path)})
        self.assertIn(str(self.stored()), str(stopped.exception))
        self.assertIn(f"uid {os.getuid()}", str(stopped.exception))


class LiteLLMForDocumentsAndSpeech(Directory):
    LITELLM = {"OPENAI_API_BASE_URL": "http://litellm:4000/v1", "OPENAI_API_KEY": "the-litellm-key"}

    def test_embeddings_and_speech_take_the_address_and_key_of_the_chat(self):
        result = start.litellm_for_documents_and_speech(dict(self.LITELLM))
        self.assertEqual(result, {**self.LITELLM,
                                  "RAG_OPENAI_API_BASE_URL": "http://litellm:4000/v1", "RAG_OPENAI_API_KEY": "the-litellm-key",
                                  "AUDIO_STT_OPENAI_API_BASE_URL": "http://litellm:4000/v1",
                                  "AUDIO_STT_OPENAI_API_KEY": "the-litellm-key"})

    def test_a_setting_of_the_operator_wins(self):
        result = start.litellm_for_documents_and_speech({**self.LITELLM, "RAG_OPENAI_API_BASE_URL": "http://other:4000/v1",
                                                         "AUDIO_STT_OPENAI_API_KEY": "the-speech-key"})
        self.assertEqual(result["RAG_OPENAI_API_BASE_URL"], "http://other:4000/v1")
        self.assertEqual(result["RAG_OPENAI_API_KEY"], "the-litellm-key")
        self.assertEqual(result["AUDIO_STT_OPENAI_API_KEY"], "the-speech-key")

    def test_a_key_file_of_the_operator_wins(self):
        environment = start.secrets_from_files({**self.LITELLM, "RAG_OPENAI_API_KEY_FILE": self.secret("rag", "the-rag-key")},
                                               VARIABLES | {"RAG_OPENAI_API_KEY"})
        result = start.litellm_for_documents_and_speech(environment)
        self.assertEqual(result["RAG_OPENAI_API_KEY"], "the-rag-key")
        self.assertEqual(result["AUDIO_STT_OPENAI_API_KEY"], "the-litellm-key")

    def test_nothing_is_set_without_a_setting_of_the_chat(self):
        self.assertEqual(start.litellm_for_documents_and_speech({}), {})


class Command(unittest.TestCase):
    def test_upstream_defaults_on_the_fixed_port(self):
        line = start.command({})
        self.assertEqual(line[1:4], ["-m", "uvicorn", "open_webui.main:app"])
        self.assertEqual(line[4:], ["--host", "0.0.0.0", "--port", "8080", "--forwarded-allow-ips", "*",
                                    "--workers", "1", "--ws-per-message-deflate", "true"])

    def test_the_variables_of_upstreams_start_script_apply(self):
        line = start.command({"FORWARDED_ALLOW_IPS": "10.0.0.0/8", "UVICORN_WORKERS": "2",
                              "UVICORN_WS_PER_MESSAGE_DEFLATE": "false"}, ["--log-level", "debug"])
        self.assertEqual(line[8:], ["--forwarded-allow-ips", "10.0.0.0/8", "--workers", "2",
                                    "--ws-per-message-deflate", "false", "--log-level", "debug"])

    def test_with_the_homes_uvicorn_serves_the_application_of_the_homes(self):
        line = start.command({"OPEN_WEBUI_HOMES": "/home"})
        self.assertEqual(line[1:6], ["-m", "uvicorn", "open_webui_homes_app:app", "--app-dir", str(START.parent)])
        self.assertTrue((START.parent / "open_webui_homes_app.py").is_file())
        self.assertEqual(line[6:], ["--host", "0.0.0.0", "--port", "8080", "--forwarded-allow-ips", "*",
                                    "--workers", "1", "--ws-per-message-deflate", "true"])


class Main(Directory):
    """The start up to the execution of uvicorn, which is replaced here."""

    def run_main(self, environment):
        environment = {"WEBUI_SECRET_KEY": "k", **environment}
        with mock.patch.dict(os.environ, environment, clear=True), mock.patch.object(sys, "argv", ["start.py"]), \
                mock.patch.object(start, "known_variables", return_value=VARIABLES), \
                mock.patch.object(start.os, "chdir"), mock.patch.object(start.os, "umask") as umask, \
                mock.patch.object(start.os, "execve") as execve, \
                mock.patch.object(start.open_webui_homes, "raise_open_file_limit") as raised, \
                mock.patch.object(start.open_webui_homes, "remove_leftovers", return_value=self.leftovers) as removed:
            start.main()
        program, line, started = execve.call_args.args
        self.raised, self.removed = raised, removed
        return line, started, umask

    leftovers = []

    def test_with_the_homes_the_private_folders_of_an_earlier_server_are_removed_and_named(self):
        self.leftovers = ["open-webui-homes-abc"]
        with mock.patch("builtins.print") as printed:
            self.run_main({"OPEN_WEBUI_HOMES": str(self.path), "OAUTH_SUB_CLAIM": "preferred_username",
                           "ENABLE_PASSWORD_AUTH": "false"})
        self.removed.assert_called_once_with()
        printed.assert_any_call("start: removed 1 private folders an earlier server left in the temporary folder: "
                                "open-webui-homes-abc", flush=True)
        self.run_main({})
        self.removed.assert_not_called()

    def test_with_the_homes_administrators_reach_no_content_of_others_and_the_umask_keeps_the_group(self):
        line, started, umask = self.run_main({"OPEN_WEBUI_HOMES": str(self.path),
                                              "OAUTH_SUB_CLAIM": "preferred_username",
                                              "ENABLE_PASSWORD_AUTH": "false"})
        self.assertIn("open_webui_homes_app:app", line)
        for name in ("ENABLE_ADMIN_CHAT_ACCESS", "ENABLE_ADMIN_EXPORT", "BYPASS_ADMIN_ACCESS_CONTROL"):
            self.assertEqual(started[name], "false", name)
        umask.assert_called_once_with(0o007)
        self.raised.assert_called_once_with()

    def test_an_operator_setting_wins_over_the_defaults_of_the_homes(self):
        homes = {"OPEN_WEBUI_HOMES": str(self.path), "ENABLE_ADMIN_CHAT_ACCESS": "true",
                 "OAUTH_SUB_CLAIM": "preferred_username", "OPEN_WEBUI_UMASK": "0027", "ENABLE_PASSWORD_AUTH": "false"}
        # true without the switch stops the start and names the switch
        with self.assertRaises(SystemExit) as stop:
            self.run_main(homes)
        self.assertIn("ENABLE_ADMIN_CHAT_ACCESS=true gives administrators content of other users", str(stop.exception))
        self.assertIn("OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS=true", str(stop.exception))
        # true with the switch gives the administrator the access
        line, started, umask = self.run_main({**homes, "OPEN_WEBUI_HOMES_ALLOW_ADMIN_ACCESS": "true"})
        self.assertEqual(started["ENABLE_ADMIN_CHAT_ACCESS"], "true")
        umask.assert_called_once_with(0o027)

    def test_with_the_homes_the_password_sign_in_stops_the_start_before_uvicorn(self):
        with self.assertRaises(SystemExit) as stop:
            self.run_main({"OPEN_WEBUI_HOMES": str(self.path), "OAUTH_SUB_CLAIM": "preferred_username"})
        self.assertIn("ENABLE_PASSWORD_AUTH=true lets an administrator sign in as another user", str(stop.exception))

    def test_without_the_homes_upstream_starts_unchanged(self):
        line, started, umask = self.run_main({})
        self.assertIn("open_webui.main:app", line)
        for name in ("ENABLE_ADMIN_CHAT_ACCESS", "ENABLE_ADMIN_EXPORT", "BYPASS_ADMIN_ACCESS_CONTROL",
                     "OPEN_WEBUI_UMASK"):
            self.assertNotIn(name, started)
        umask.assert_not_called()
        self.raised.assert_not_called()

    def test_the_umask_applies_without_the_homes_too(self):
        line, started, umask = self.run_main({"OPEN_WEBUI_UMASK": "0002"})
        self.assertIn("open_webui.main:app", line)
        umask.assert_called_once_with(0o002)

    def test_homes_that_are_not_mounted_and_no_claim_of_the_name_stop_the_start_before_uvicorn(self):
        with self.assertRaises(SystemExit) as stop:
            self.run_main({"OPEN_WEBUI_HOMES": str(self.path / "absent")})
        self.assertIn("is no directory in the container", str(stop.exception))
        self.assertIn("set OAUTH_SUB_CLAIM=preferred_username", str(stop.exception))


class UnusableSettings(unittest.TestCase):
    def stops(self, environment, *expected):
        with self.assertRaises(SystemExit) as stop:
            start.check_settings(environment)
        for text in expected:
            self.assertIn(text, str(stop.exception))

    def test_the_settings_of_the_image_start(self):
        environment = {"RAG_EMBEDDING_ENGINE": "openai", "RAG_EMBEDDING_MODEL": "text-embedding-3-small",
                       "AUDIO_STT_ENGINE": "openai", "PDF_EXTRACT_IMAGES": "false", "PYTHON_THREAD_STACK_SIZE": "8388608"}
        self.assertEqual(start.check_settings(dict(environment)), environment)

    def test_a_model_name_of_hugging_face_is_a_name_litellm_may_offer(self):
        environment = {"RAG_EMBEDDING_MODEL": "sentence-transformers/all-MiniLM-L6-v2"}
        self.assertEqual(start.check_settings(dict(environment)), environment)

    def test_the_local_engines_stop_the_start(self):
        self.stops({"RAG_EMBEDDING_ENGINE": ""}, "RAG_EMBEDDING_ENGINE", "openai")
        self.stops({"AUDIO_STT_ENGINE": ""}, "AUDIO_STT_ENGINE", "openai")

    def test_text_in_pdf_images_without_tika_stops_the_start(self):
        self.stops({"PDF_EXTRACT_IMAGES": "True", "CONTENT_EXTRACTION_ENGINE": ""},
                   "PDF_EXTRACT_IMAGES=true", "CONTENT_EXTRACTION_ENGINE=tika", "PDF_EXTRACT_IMAGES=false")

    def test_text_in_pdf_images_with_tika_starts(self):
        environment = {"PDF_EXTRACT_IMAGES": "true", "CONTENT_EXTRACTION_ENGINE": "tika"}
        self.assertEqual(start.check_settings(dict(environment)), environment)

    def test_a_setting_of_the_local_models_of_1_0_0_starts_with_a_warning(self):
        environment = {"WHISPER_MODEL": "base", "AUXILIARY_EMBEDDING_MODEL": "TaylorAI/bge-micro-v2",
                       "WHISPER_MODEL_DIR": "/opt/whisper"}
        with mock.patch("builtins.print") as printed:
            self.assertEqual(start.check_settings(dict(environment)), environment)
        warnings = " ".join(str(line) for line in printed.call_args_list)
        for text in ("warning: WHISPER_MODEL=base has no effect", "AUDIO_STT_MODEL",
                     "warning: AUXILIARY_EMBEDDING_MODEL=TaylorAI/bge-micro-v2", "warning: WHISPER_MODEL_DIR=/opt/whisper"):
            self.assertIn(text, warnings)

    def test_a_thread_stack_python_refuses_stops_the_start(self):
        for value in ("8M", "16384", "-1", "8388608.5"):
            self.stops({"PYTHON_THREAD_STACK_SIZE": value}, f"PYTHON_THREAD_STACK_SIZE={value}", "8388608")

    def test_every_problem_is_named_at_once(self):
        self.stops({"PYTHON_THREAD_STACK_SIZE": "8M", "AUDIO_STT_ENGINE": ""},
                   "PYTHON_THREAD_STACK_SIZE=8M", "AUDIO_STT_ENGINE")

    def test_the_settings_of_the_homes_are_checked_with_the_others(self):
        self.stops({"OPEN_WEBUI_HOMES": "homes", "STORAGE_PROVIDER": "s3", "AUDIO_STT_ENGINE": "",
                    "OPEN_WEBUI_UMASK": "8"},
                   "OPEN_WEBUI_HOMES=homes is no absolute path", "STORAGE_PROVIDER=s3",
                   "set OAUTH_SUB_CLAIM=preferred_username", "OPEN_WEBUI_UMASK=8", "AUDIO_STT_ENGINE")


class Reindex(unittest.TestCase):
    """--reindex against a stand-in for Open WebUI that records each request,
    with the accounts and files of the database given directly."""

    TOKEN = "t0ken-of-the-administrator"

    def serve(self, files=(("f1", "harbour text"), ("f2", ""), ("f3", "river text")), broken=(),
              metadata=(("total", 2), ("success", 2)), reindexed=True, vectors=None, unreadable=()):
        """vectors: the file ids of the chunks in the collection of each
        knowledge base; a collection that is not in it does not exist, and one
        in unreadable answers with an error."""
        calls = []
        stored = dict(files)
        vectors = vectors or {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def answer(self, status, body):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                calls.append(("GET", self.path, self.headers.get("X-authentik-email"), self.headers.get("Authorization")))
                if self.headers.get("Authorization") != f"Bearer {Reindex.TOKEN}":
                    return self.answer(401, {"detail": "Not authenticated"})
                identifier = self.path.split("/")[4]
                if identifier in broken:
                    return self.answer(200, b"<html>no JSON")
                return self.answer(200, {"content": stored[identifier]})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"null")
                calls.append(("POST", self.path, self.headers.get("X-authentik-email"), body))
                if self.headers.get("Authorization") != f"Bearer {Reindex.TOKEN}":
                    return self.answer(401, {"detail": "Not authenticated"})
                if self.path.endswith("/data/content/update") and "fail" in body["content"]:
                    return self.answer(500, {"detail": "Failed to process indexed text."})
                if self.path == "/api/v1/knowledge/reindex":
                    return self.answer(200, reindexed)
                if self.path == "/api/v1/knowledge/metadata/reindex":
                    return self.answer(200, dict(metadata))
                if self.path == "/api/v1/retrieval/query/doc":
                    if body["collection_name"] in unreadable:
                        return self.answer(400, {"detail": "Error querying knowledge base"})
                    chunks = vectors.get(body["collection_name"])
                    return self.answer(200, None if chunks is None else {"metadatas": [[{"file_id": file} for file in chunks]]})
                return self.answer(200, True)

            def log_message(self, *arguments):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}", calls, list(stored)

    def records(self, files, knowledge=()):
        """The records of a database with an active administrator."""
        return lambda: start.Records("admin@example.com", 2, 1, list(files), 1, self.TOKEN, list(knowledge))

    def test_knowledge_memories_and_every_file_of_every_user_are_embedded_again(self):
        base, calls, files = self.serve()
        with mock.patch("builtins.print") as printed:
            self.assertEqual(start.reindex(base, self.records(files)), 0)
        posts = [(path, body) for method, path, _, body in calls if method == "POST"]
        self.assertEqual(posts, [
            ("/api/v1/knowledge/reindex", None),
            ("/api/v1/knowledge/metadata/reindex", None),
            ("/api/v1/memories/reindex", None),
            ("/api/v1/files/f1/data/content/update", {"content": "harbour text"}),
            ("/api/v1/files/f3/data/content/update", {"content": "river text"}),
        ])
        self.assertIn("2 of 3 files embedded again, 1 without text, 0 failed", str(printed.call_args_list))
        self.assertIn("runs as the administrator admin@example.com", str(printed.call_args_list))
        # no sign-in mode is used and the token stays out of every output
        self.assertTrue(all(email is None for _, _, email, _ in calls))
        self.assertNotIn(self.TOKEN, str(printed.call_args_list))

    def test_a_file_that_fails_is_named_and_the_others_go_on(self):
        base, calls, files = self.serve(files=(("f1", "fail"), ("f2", "river text"), ("f3", "x")), broken=("f3",))
        with mock.patch("builtins.print") as printed:
            self.assertEqual(start.reindex(base, self.records(files)), 1)
        self.assertIn(("POST", "/api/v1/files/f2/data/content/update", None, {"content": "river text"}), calls)
        lines = str(printed.call_args_list)
        self.assertIn("1 of 3 files embedded again, 0 without text, 2 failed", lines)
        self.assertIn("file f1: POST /api/v1/files/f1/data/content/update answered 500", lines)
        self.assertIn("file f3:", lines)
        self.assertIn("run --reindex again", lines)

    KNOWLEDGE = [("kb1", "Harbour", ["f1", "f2", "f3"]), ("kb2", "Empty", [])]

    def reindex_knowledge(self, **served):
        base, calls, files = self.serve(**served)
        with mock.patch("builtins.print") as printed:
            status = start.reindex(base, self.records(files, self.KNOWLEDGE))
        return status, calls, str(printed.call_args_list)

    def test_a_knowledge_base_that_holds_the_vectors_of_its_files_with_text_passes(self):
        status, calls, lines = self.reindex_knowledge(vectors={"kb1": ["f1", "f3"]})
        self.assertEqual(status, 0)
        # the file without text has no vectors to expect, and a knowledge base without files is not searched
        searches = [body for method, path, _, body in calls if path == "/api/v1/retrieval/query/doc"]
        self.assertEqual(searches, [{"collection_name": "kb1", "query": start.VERIFY_QUERY,
                                     "k": start.VERIFY_RESULTS, "hybrid": False}])
        self.assertNotIn(self.TOKEN, lines)

    def test_a_shortfall_in_the_knowledge_search_fails_it_and_every_file_is_still_embedded(self):
        status, calls, lines = self.reindex_knowledge(metadata=(("total", 2), ("success", 1)),
                                                      vectors={"kb1": ["f1", "f3"]})
        self.assertEqual(status, 1)
        self.assertIn("the knowledge search holds 1 of 2 knowledge bases", lines)
        self.assertIn("Failed to embed knowledge base", lines)
        self.assertIn("/api/v1/knowledge/metadata/reindex incomplete", lines)
        self.assertIn("2 of 3 files embedded again, 1 without text, 0 failed", lines)
        self.assertIn("run --reindex again", lines)

    def test_an_answer_of_the_knowledge_reindex_that_is_not_true_fails_it(self):
        status, _, lines = self.reindex_knowledge(reindexed=False, vectors={"kb1": ["f1", "f3"]})
        self.assertEqual(status, 1)
        self.assertIn("/api/v1/knowledge/reindex answered false instead of true", lines)

    def test_an_answer_of_the_knowledge_search_without_counts_fails_it(self):
        status, _, lines = self.reindex_knowledge(metadata=(("done", True),), vectors={"kb1": ["f1", "f3"]})
        self.assertEqual(status, 1)
        self.assertIn('answered {"done": true} instead of the counts total and success', lines)

    def test_a_knowledge_base_without_a_collection_fails_it(self):
        status, _, lines = self.reindex_knowledge()
        self.assertEqual(status, 1)
        self.assertIn("knowledge base Harbour (kb1) holds no vectors; files with text in it: 2", lines)
        self.assertIn("run --reindex again", lines)

    def test_a_knowledge_base_that_lacks_the_vectors_of_one_file_names_it(self):
        status, _, lines = self.reindex_knowledge(vectors={"kb1": ["f1", "f1"]})
        self.assertEqual(status, 1)
        self.assertIn("knowledge base Harbour (kb1) lacks the vectors of file f3", lines)
        self.assertNotIn("lacks the vectors of file f1", lines)

    def test_a_file_that_failed_is_not_expected_in_its_knowledge_base_again(self):
        base, calls, files = self.serve(files=(("f1", "fail"), ("f3", "river text")), vectors={"kb1": ["f3"]})
        with mock.patch("builtins.print") as printed:
            status = start.reindex(base, self.records(files, [("kb1", "Harbour", ["f1", "f3"])]))
        self.assertEqual(status, 1)
        self.assertIn("1 of 2 files embedded again, 0 without text, 1 failed", str(printed.call_args_list))
        self.assertNotIn("lacks the vectors", str(printed.call_args_list))

    def test_a_search_that_returns_all_it_may_proves_no_file_missing(self):
        with mock.patch.object(start, "VERIFY_RESULTS", 2):
            status, _, lines = self.reindex_knowledge(vectors={"kb1": ["f1", "f1"]})
        self.assertEqual(status, 0)
        self.assertNotIn("lacks the vectors", lines)

    def test_a_knowledge_base_that_cannot_be_searched_fails_it_with_the_answer(self):
        status, _, lines = self.reindex_knowledge(unreadable=("kb1",))
        self.assertEqual(status, 1)
        self.assertIn("knowledge base Harbour (kb1) cannot be checked: POST /api/v1/retrieval/query/doc answered 400", lines)

    def test_an_open_webui_that_does_not_answer_ends_in_a_message(self):
        with self.assertRaises(SystemExit) as stop:
            start.reindex("http://127.0.0.1:9", self.records(["f1"]))
        self.assertIn("run it again", str(stop.exception))

    def without_administrator(self, accounts, administrators, files=("f1",), memories=0, knowledge=()):
        """The stop of a reindex in a database without an active administrator,
        and the requests it sent."""
        base, calls, _ = self.serve()
        stored = start.Records(None, accounts, administrators, list(files), memories, None, list(knowledge))
        with self.assertRaises(SystemExit) as stop:
            start.reindex(base, lambda: stored)
        return str(stop.exception), calls

    def test_accounts_without_an_administrator_stop_it_with_the_cause_and_the_remedy(self):
        message, calls = self.without_administrator(accounts=2, administrators=0)
        self.assertIn("none of the 2 accounts of Open WebUI is an administrator", message)
        self.assertIn("table user of the database to admin and run --reindex again", message)
        self.assertEqual(calls, [])

    def test_administrators_that_are_all_archived_stop_it_with_the_cause_and_the_remedy(self):
        message, calls = self.without_administrator(accounts=3, administrators=2)
        self.assertIn("none of the 2 administrators of Open WebUI is active", message)
        self.assertIn("column archived_at of one of them in the table user of the database to null", message)
        self.assertEqual(calls, [])

    def test_stored_documents_without_any_account_stop_it_until_someone_signs_in(self):
        for stored in ({"files": ["f1"]}, {"files": [], "memories": 1}, {"files": [], "knowledge": [("kb1", "Harbour", [])]}):
            message, calls = self.without_administrator(accounts=0, administrators=0, **stored)
            self.assertIn("but no account, and the reindex needs an active administrator", message)
            self.assertIn("sign in once, which makes the first account an administrator", message)
            self.assertEqual(calls, [])

    def test_a_database_without_accounts_and_documents_has_nothing_to_embed(self):
        base, calls, _ = self.serve()
        with mock.patch("builtins.print") as printed:
            self.assertEqual(start.reindex(base, lambda: start.Records(None, 0, 0, [], 0, None, [])), 0)
        self.assertIn("there is nothing to embed", str(printed.call_args_list))
        self.assertEqual(calls, [])

    def test_an_e_mail_address_after_reindex_is_refused_before_anything_is_read(self):
        with mock.patch.object(sys, "argv", ["start.py", "--reindex", "admin@example.com"]), \
                mock.patch.object(start, "reindex") as reindex, \
                mock.patch.object(start, "known_variables") as variables, \
                self.assertRaises(SystemExit) as stop:
            start.main()
        self.assertIn("--reindex takes no argument any more", str(stop.exception))
        self.assertIn("remove admin@example.com from the command", str(stop.exception))
        reindex.assert_not_called()
        variables.assert_not_called()

    def test_it_needs_no_trusted_header_and_no_sign_in_mode(self):
        base, calls, files = self.serve()
        with mock.patch.dict(os.environ, {"ENABLE_PASSWORD_AUTH": "false", "ENABLE_LOGIN_FORM": "false"}, clear=False), \
                mock.patch("builtins.print"):
            os.environ.pop("WEBUI_AUTH_TRUSTED_EMAIL_HEADER", None)
            self.assertEqual(start.reindex(base, self.records(files)), 0)
        self.assertNotIn("/api/v1/auths/signin", [path for _, path, _, _ in calls])

    # id, e-mail, role, created_at and whether the auth record is active
    ACCOUNTS = (("u1", "user@example.com", "user", 50, True), ("a1", "admin@example.com", "admin", 100, True))

    def backend(self, accounts=ACCOUNTS):
        """A stand-in for the package open_webui with its user, file,
        knowledge, memory and auth models and its token function; the users
        come newest first, as upstream lists them."""
        backend = tempfile.TemporaryDirectory()
        self.addCleanup(backend.cleanup)
        package = pathlib.Path(backend.name, "open_webui")
        for directory in (package, package / "models", package / "utils"):
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "__init__.py").write_text("")
        (package / "models" / "users.py").write_text(
            "ACCOUNTS = " + repr(sorted(accounts, key=lambda account: -account[3])) + "\n"
            "class User:\n"
            "    def __init__(self, id, email, role, created_at, active):\n"
            "        self.id, self.email, self.role, self.created_at = id, email, role, created_at\n"
            "        self.archived_at = None if active else created_at + 1\n"
            "class Table:\n"
            "    async def get_users(self):\n"
            "        users = [User(*account) for account in ACCOUNTS]\n"
            "        return {'users': users, 'total': len(users)}\n"
            "Users = Table()\n")
        (package / "models" / "memories.py").write_text(
            "class Table:\n"
            "    async def get_memories(self):\n"
            "        return [object(), object()]\n"
            "Memories = Table()\n")
        (package / "models" / "files.py").write_text(
            "class File:\n    def __init__(self, id):\n        self.id = id\n"
            "class Table:\n"
            "    async def get_files(self):\n"
            "        return [File('of-the-admin'), File('of-a-role-user')]\n"
            "Files = Table()\n")
        (package / "models" / "knowledge.py").write_text(
            "class Base:\n    def __init__(self, id, name):\n        self.id, self.name = id, name\n"
            "class File:\n    def __init__(self, id):\n        self.id = id\n"
            "class Table:\n"
            "    async def get_knowledge_bases(self):\n"
            "        return [Base('kb1', 'Harbour'), Base('kb2', 'Empty')]\n"
            "    async def get_files_by_id(self, id):\n"
            "        return [File('of-the-admin')] if id == 'kb1' else []\n"
            "Knowledges = Table()\n")
        (package / "models" / "auths.py").write_text(
            "IDS = " + repr([account[0] for account in accounts]) + "\n"
            "class Auth:\n"
            "    def __init__(self, id):\n"
            "        self.session_stamp = 'stamp-of-' + id\n"
            "class Table:\n"
            "    async def get_auth_by_id(self, id):\n"
            "        return Auth(id) if id in IDS else None\n"
            "Auths = Table()\n")
        (package / "utils" / "auth.py").write_text(
            "def create_token(data, expires_delta=None):\n"
            "    claims = [data['id'], data['typ'], data['session_stamp'], str(expires_delta.total_seconds())]\n"
            "    extra = sorted(set(data) - {'id', 'typ', 'session_stamp'})\n"
            "    return '|'.join(claims + [f'{name}={data[name]}' for name in extra])\n")
        self.addCleanup(lambda: [sys.modules.pop(name, None) for name in list(sys.modules) if name.startswith("open_webui")])
        self.addCleanup(lambda: sys.path.remove(backend.name) if backend.name in sys.path else None)
        return backend.name

    def test_the_records_come_from_the_models_of_open_webui(self):
        stored = start.stored_records(self.backend())
        self.assertEqual((stored.administrator, stored.accounts, stored.administrators), ("admin@example.com", 2, 1))
        self.assertEqual((stored.files, stored.memories), (["of-the-admin", "of-a-role-user"], 2))
        self.assertEqual(stored.knowledge, [("kb1", "Harbour", ["of-the-admin"]), ("kb2", "Empty", [])])

    def test_the_token_of_an_administrator_is_made_with_the_token_function_of_open_webui(self):
        stored = start.stored_records(self.backend())
        self.assertEqual(stored.token, "a1|automation|stamp-of-a1|" + str(start.TOKEN_VALIDITY.total_seconds()))
        self.assertLessEqual(start.TOKEN_VALIDITY, start.datetime.timedelta(hours=24))

    def test_with_the_homes_the_token_carries_the_claim_of_the_reindex(self):
        with mock.patch.dict(os.environ, {"OPEN_WEBUI_HOMES": "/home"}):
            stored = start.stored_records(self.backend())
        self.assertEqual(stored.token, "a1|automation|stamp-of-a1|" + str(start.TOKEN_VALIDITY.total_seconds())
                         + "|open_webui_homes_reindex=True")

    def test_of_several_administrators_the_oldest_one_signs(self):
        stored = start.stored_records(self.backend((
            ("a2", "second@example.com", "admin", 300, True), ("u1", "user@example.com", "user", 10, True),
            ("a1", "first@example.com", "admin", 100, True), ("a3", "third@example.com", "admin", 200, True))))
        self.assertEqual((stored.administrator, stored.administrators), ("first@example.com", 3))
        self.assertTrue(stored.token.startswith("a1|automation|stamp-of-a1|"))

    def test_an_archived_oldest_administrator_is_skipped(self):
        stored = start.stored_records(self.backend((
            ("a1", "first@example.com", "admin", 100, False), ("a2", "second@example.com", "admin", 200, True),
            ("a3", "third@example.com", "admin", 300, True))))
        self.assertEqual(stored.administrator, "second@example.com")
        self.assertTrue(stored.token.startswith("a2|automation|stamp-of-a2|"))

    def test_no_token_is_made_without_an_active_administrator(self):
        for accounts, administrators in (((("u1", "user@example.com", "user", 50, True),), 0),
                                         ((("a1", "admin@example.com", "admin", 100, False),), 1),
                                         ((), 0)):
            with self.subTest(accounts=accounts):
                stored = start.stored_records(self.backend(accounts))
                self.assertEqual((stored.administrator, stored.token), (None, None))
                self.assertEqual((stored.accounts, stored.administrators), (len(accounts), administrators))
                for name in [name for name in sys.modules if name.startswith("open_webui")]:
                    sys.modules.pop(name)


class Health(unittest.TestCase):
    def serve(self, status, body):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *arguments):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/health"

    def test_healthy_when_the_status_is_true(self):
        self.assertEqual(start.health(self.serve(200, b'{"status": true}')), 0)

    def test_healthy_past_a_proxy_of_the_environment(self):
        url = self.serve(200, b'{"status": true}')
        proxy = {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY": "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}
        with mock.patch.dict(os.environ, proxy):
            self.assertEqual(start.health(url), 0)

    def test_unhealthy_when_the_status_is_false(self):
        self.assertEqual(start.health(self.serve(200, b'{"status": false}')), 1)

    def test_unhealthy_on_an_error_status(self):
        self.assertEqual(start.health(self.serve(500, b'{"status": true}')), 1)

    def test_unhealthy_without_an_answer(self):
        self.assertEqual(start.health("http://127.0.0.1:9/health", timeout=1), 1)


if __name__ == "__main__":
    unittest.main()
