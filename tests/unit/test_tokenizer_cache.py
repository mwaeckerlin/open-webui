"""bin/tokenizer-cache.py: the checked files of one revision of a model become
the cache of the Hugging Face Hub; no file or two revisions stop the build."""
import importlib.util
import os
import pathlib
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "bin" / "tokenizer-cache.py"
spec = importlib.util.spec_from_file_location("tokenizer_cache", SCRIPT)
cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cache)

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"


class LayOut(unittest.TestCase):
    def directory(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return directory.name

    def downloads(self, *revisions):
        root = self.directory()
        for revision in revisions:
            folder = os.path.join(root, MODEL, "resolve", revision)
            os.makedirs(folder)
            for name in ("tokenizer.json", "vocab.txt"):
                pathlib.Path(folder, name).write_text(f"{name} of {revision}")
        return root

    def test_the_files_of_one_revision_form_the_cache_of_the_hub(self):
        target = self.directory()
        cache.lay_out(self.downloads(REVISION), MODEL, target)
        entry = pathlib.Path(target, "models--sentence-transformers--all-MiniLM-L6-v2")
        self.assertEqual((entry / "refs" / "main").read_text(), REVISION)
        self.assertEqual((entry / "snapshots" / REVISION / "vocab.txt").read_text(), f"vocab.txt of {REVISION}")
        self.assertEqual(sorted(os.listdir(entry / "snapshots" / REVISION)), ["tokenizer.json", "vocab.txt"])

    def test_a_model_without_files_stops_and_names_what_to_add(self):
        with self.assertRaises(SystemExit) as stop:
            cache.lay_out(self.downloads(), MODEL, self.directory())
        self.assertIn(f"https://huggingface.co/{MODEL}/resolve/<revision>/<file>", str(stop.exception))

    def test_two_revisions_of_a_model_stop_the_build(self):
        with self.assertRaises(SystemExit) as stop:
            cache.lay_out(self.downloads(REVISION, "0" * 40), MODEL, self.directory())
        self.assertIn("2 revisions", str(stop.exception))


if __name__ == "__main__":
    unittest.main()
