"""bin/collect-runtime.py --verify: the answer of the musl loader for every ELF
file of the final file tree, a failure of chroot or of the loader included."""
import importlib.util
import os
import pathlib
import subprocess
import tempfile
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "bin" / "collect-runtime.py"
spec = importlib.util.spec_from_file_location("collect_runtime", SCRIPT)
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)

LOADER = "/lib/ld-musl-x86_64.so.1"
# answers of the musl loader of Alpine to --list, as the build saw them
LISTED = f"\t{LOADER} (0x7f3a2c000000)\n\tlibz.so.1 => /usr/lib/libz.so.1 (0x7f3a2bfd0000)\n"
EXTENSION = (f"\t{LOADER} (0x7f3a2c000000)\n",
             "Error relocating /opt/open-webui/venv/lib/python3.12/site-packages/_cffi.so: PyLong_Type: symbol not found\n")


def answer(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess(["chroot"], returncode, stdout, stderr)


class Answer(unittest.TestCase):
    def test_a_listed_library_is_no_problem(self):
        self.assertEqual(collect.problems_of("/usr/bin/ffmpeg", answer(LISTED)), [])

    def test_an_extension_module_whose_symbols_the_interpreter_holds_is_no_problem(self):
        self.assertEqual(collect.problems_of("/x/_cffi.so", answer(*EXTENSION, returncode=127)), [])

    def test_a_static_program_is_no_problem(self):
        self.assertEqual(collect.problems_of("/usr/bin/tool", answer("", f"{LOADER}: /usr/bin/tool: Not a valid dynamic program\n", 1)), [])

    def test_a_library_not_found_is_named(self):
        result = answer(f"\t{LOADER} (0x7f)\n", "Error loading shared library libre2.so.11: No such file or directory (needed by /x/_re2.so)\n", 127)
        self.assertEqual(collect.problems_of("/x/_re2.so", result), ["needs libre2.so.11, which the image does not hold"])

    def test_a_failed_chroot_is_a_problem(self):
        result = answer("", "chroot: cannot change root directory to '/verify': Operation not permitted\n", 125)
        problems = collect.problems_of("/usr/bin/ffmpeg", result)
        self.assertEqual(len(problems), 1)
        self.assertIn("exit 125", problems[0])
        self.assertIn("Operation not permitted", problems[0])

    def test_a_loader_without_an_answer_is_a_problem(self):
        self.assertEqual(collect.problems_of("/usr/bin/ffmpeg", answer("", "", 0)),
                         ["has no answer of the loader (exit 0): no output"])


class Verify(unittest.TestCase):
    def tree(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = directory.name
        os.makedirs(os.path.join(root, "lib"))
        os.makedirs(os.path.join(root, "usr", "bin"))
        for path in (LOADER, "/usr/bin/ffmpeg"):
            with open(root + path, "wb") as handle:
                handle.write(b"\x7fELF" + b"\0" * 60)
        return root

    def test_the_tree_passes_when_every_file_is_listed(self):
        with mock.patch.object(collect.subprocess, "run", return_value=answer(LISTED)), \
                mock.patch("builtins.print"):
            self.assertEqual(collect.verify(self.tree()), 0)

    def test_the_tree_fails_when_chroot_fails(self):
        failed = answer("", "chroot: failed to run command '/lib/ld-musl-x86_64.so.1': Permission denied\n", 126)
        with mock.patch.object(collect.subprocess, "run", return_value=failed), \
                mock.patch("builtins.print") as printed:
            with self.assertRaises(SystemExit) as stop:
                collect.verify(self.tree())
        self.assertIn("were not checked", str(stop.exception))
        self.assertTrue(any("Permission denied" in str(line) for line in printed.call_args_list))


class Forbidden(unittest.TestCase):
    def collect(self, *paths):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for path in paths:
            os.makedirs(os.path.dirname(directory.name + path), exist_ok=True)
            with open(directory.name + path, "w") as handle:
                handle.write("")
        with mock.patch.object(collect.sys, "argv", ["collect-runtime.py", directory.name]), \
                mock.patch("builtins.print"):
            return collect.main()

    def test_a_runtime_without_shell_and_package_manager_passes(self):
        self.assertIsNone(self.collect("/usr/bin/ffmpeg"))

    def test_the_package_manager_of_alpine_stops_the_collection(self):
        with self.assertRaises(SystemExit) as stop:
            self.collect("/sbin/apk")
        self.assertIn("/sbin/apk", str(stop.exception))

    def test_a_shell_stops_the_collection(self):
        with self.assertRaises(SystemExit) as stop:
            self.collect("/bin/sh")
        self.assertIn("/bin/sh", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
