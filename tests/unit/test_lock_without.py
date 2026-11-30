"""bin/lock-without.py: upstream's lock file without the packages the image
leaves out, and without what only they need."""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile
import unittest

HELPER = pathlib.Path(__file__).resolve().parents[2] / "bin" / "lock-without.py"
spec = importlib.util.spec_from_file_location("lock_without", HELPER)
lock_without = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lock_without)

# entries of backend/requirements.lock of Open WebUI v0.13.5, onnxruntime and
# psycopg-binary with two of their hashes
LOCK = """\
fastapi==0.136.3 \\
    --hash=sha256:3d2a69bdf04b7e9f3afa292c3bc7a98816bbfafa10bc9b45f3f3700d2f761620 \\
    --hash=sha256:e487fae93ad408e6f47641ee4dfe389864fd7bec92e547ea8498fc13f43e83ab
    # via -r requirements.txt
faster-whisper==1.2.1 \\
    --hash=sha256:79a66ad50688c0b794dd501dc340a736992a6342f7f95e5811be60b5224a26a7
    # via -r requirements.txt
filelock==3.32.7 \\
    --hash=sha256:37b8a3d9811b0f9aef7e5ec5c71bb320de52df51e6ca9bcd6f5ad81187660da7 \\
    --hash=sha256:65ff0d0190ea42038b32bda4b77834fb05be2cad4c5b9b01aa4dfb3614536e52
    # via
    #   datasets
    #   huggingface-hub
    #   unstructured
flatbuffers==25.12.19 \\
    --hash=sha256:7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4
    # via onnxruntime
onnxruntime==1.26.0 \\
    --hash=sha256:01498e80ba8988428d08c2d51b1338f89e3de2a93e6ffe555f79c68f26a5c06b \\
    --hash=sha256:f5fc48a91a046a6a5c9b147f83fb41d65d24d24923373b222cdd248f0f4f4aac
    # via
    #   -r requirements.txt
    #   chromadb
    #   faster-whisper
psycopg-binary==3.3.4 ; implementation_name != 'pypy' \\
    --hash=sha256:018fbed325936da502feb546642c982dcc4b9ffdea32dfef78dbf3b7f7ad4070 \\
    --hash=sha256:0579252a1202cd73e4da137a1426e2dae993ae44e757605344282af3a082848c
    # via psycopg
"""


class Without(unittest.TestCase):
    def test_named_packages_and_what_only_they_need_are_left_out(self):
        kept, removed = lock_without.without(LOCK, ["onnxruntime", "faster-whisper"])
        self.assertEqual(removed, ["faster-whisper", "flatbuffers", "onnxruntime"])
        self.assertNotIn("onnxruntime==", kept)
        self.assertNotIn("flatbuffers==", kept)
        self.assertNotIn("faster-whisper==", kept)

    def test_a_package_needed_by_a_kept_one_stays_with_its_hashes(self):
        kept, _ = lock_without.without(LOCK, ["onnxruntime"])
        self.assertIn("filelock==3.32.7 \\\n    --hash=sha256:37b8a3d9811b0f9aef7e5ec5c71bb320de52df51e6ca9bcd6f5ad81187660da7", kept)
        self.assertIn("faster-whisper==1.2.1", kept)
        self.assertIn("psycopg-binary==3.3.4 ; implementation_name != 'pypy'", kept)
        self.assertIn("fastapi==0.136.3", kept)

    def test_names_compare_as_pip_normalises_them(self):
        _, removed = lock_without.without(LOCK, ["Faster_Whisper"])
        self.assertEqual(removed, ["faster-whisper"])

    def test_a_package_the_lock_does_not_list_stops_the_build(self):
        with self.assertRaises(SystemExit) as stop:
            lock_without.without(LOCK, ["onnxruntime", "torch"])
        self.assertIn("torch", str(stop.exception))

    def test_command_writes_the_lock_and_names_what_it_left_out(self):
        with tempfile.TemporaryDirectory() as directory:
            source = pathlib.Path(directory) / "requirements.lock"
            target = pathlib.Path(directory) / "requirements-musl.lock"
            source.write_text(LOCK, encoding="utf-8")
            result = subprocess.run([sys.executable, str(HELPER), str(source), str(target), "onnxruntime"],
                                    capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("2 packages left out: flatbuffers onnxruntime", result.stdout)
            self.assertNotIn("onnxruntime==", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
