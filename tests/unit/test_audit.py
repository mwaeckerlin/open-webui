"""tests/audit.py: only advisories of a kept SECURITY-WORKAROUND marker pass,
so the advisory of a lost pin turns the audit red."""
import importlib.util
import pathlib
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "audit.py"
spec = importlib.util.spec_from_file_location("audit", SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

MARKERS = [
    "# SECURITY-WORKAROUND: GHSA-q5f5-3gjm-7mfm, GHSA-w828-4qhx-vxx3, anthropic 0.86.0; fixed in 0.87.0; review 2026-12-29\n",
    "anthropic==0.87.0\n",
    "# SECURITY-WORKAROUND: kept, GHSA-f4j7-r4q5-qw2c, chromadb 1.5.9, no fixed version; review 2026-12-29\n",
    "# the same advisory in prose: GHSA-xph7-9rjv-w5fr\n",
]


def finding(package, version, advisory, *aliases):
    return (package, version, advisory, {advisory, *aliases})


class Kept(unittest.TestCase):
    def test_only_the_advisories_of_a_kept_marker_are_accepted(self):
        self.assertEqual(audit.kept(MARKERS), {"GHSA-f4j7-r4q5-qw2c"})

    def test_a_kept_advisory_passes_also_under_its_alias(self):
        findings = [finding("chromadb", "1.5.9", "PYSEC-2026-311", "GHSA-f4j7-r4q5-qw2c")]
        self.assertEqual(audit.unexplained(findings, audit.kept(MARKERS)), [])

    def test_a_lost_pin_turns_the_audit_red(self):
        # without the pin, the image holds anthropic 0.86.0 again
        lost = finding("anthropic", "0.86.0", "GHSA-q5f5-3gjm-7mfm")
        self.assertEqual(audit.unexplained([lost], audit.kept(MARKERS)), [lost])

    def test_an_advisory_no_marker_names_turns_the_audit_red(self):
        new = finding("chromadb", "1.5.9", "GHSA-xph7-9rjv-w5fr")
        self.assertEqual(audit.unexplained([new], audit.kept(MARKERS)), [new])


if __name__ == "__main__":
    unittest.main()
