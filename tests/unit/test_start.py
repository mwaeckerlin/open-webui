"""bin/start.py: secrets from files, the list of the variables of Open WebUI,
the secret key in the data directory, the uvicorn command line and the health
check."""
import http.server
import importlib.util
import os
import pathlib
import stat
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
