"""tests/audit.py: only advisories of a kept SECURITY-WORKAROUND marker pass,
so the advisory of a lost pin turns the audit red."""
import importlib.util
import json
import os
import pathlib
import unittest
from unittest import mock

# AUDIT_SCRIPT names a copy of the audit, as a negative with one fix taken out does
SCRIPT = pathlib.Path(os.environ.get("AUDIT_SCRIPT") or pathlib.Path(__file__).resolve().parents[1] / "audit.py")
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


REPORT = {"vulnerabilities": {"left-pad": {"via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc",
                                                      "source": 1}]}},
          "metadata": {"vulnerabilities": {"total": 1}}}
CLEAN = {"vulnerabilities": {}, "metadata": {"vulnerabilities": {"total": 0}}}
LOCK = {"packages": {"node_modules/left-pad": {"version": "1.0.0"}}}


def producers(npm=(1, REPORT), lock=(0, LOCK), python=(0, [["pkg", "1.0"]])):
    """audit.run as the frontend image and the Python of the image would answer it."""
    def run(*command):
        if "npm" in command:
            return npm[0], json.dumps(npm[1]) if not isinstance(npm[1], str) else npm[1], ""
        if "cat" in command:
            return lock[0], json.dumps(lock[1]) if not isinstance(lock[1], str) else lock[1], ""
        if "build" in command:
            return 0, "", ""
        return python[0], json.dumps(python[1]), ""
    return mock.patch.object(audit, "run", run)


class Reports(unittest.TestCase):
    """The reports of npm and OSV have to be real reports; only then are their findings the audit's."""

    def setUp(self):
        for name, value in (("IMAGE", "img:1"), ("FRONTEND", "front:1")):
            patcher = mock.patch.object(audit, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def stops(self, call, text):
        with self.assertRaises(SystemExit) as stop:
            call()
        self.assertIn(text, str(stop.exception))

    def test_a_report_with_an_advisory_and_a_non_zero_status_is_a_finding(self):
        with producers():
            self.assertEqual(audit.npm_findings(), [("left-pad", "1.0.0", "GHSA-aaaa-bbbb-cccc", {"GHSA-aaaa-bbbb-cccc"})])

    def test_a_clean_report_is_no_finding(self):
        with producers(npm=(0, {"vulnerabilities": {}, "metadata": {"vulnerabilities": {"total": 0}}})):
            self.assertEqual(audit.npm_findings(), [])

    def test_an_error_object_is_no_clean_report(self):
        with producers(npm=(1, {"error": {"code": "ENOAUDIT", "summary": "no"}})):
            self.stops(audit.npm_findings, "no report of vulnerabilities")

    def test_json_without_the_shape_of_a_report_is_no_clean_report(self):
        for body in ({}, [], {"vulnerabilities": []}, {"vulnerabilities": {}}, {"metadata": {}}):
            with self.subTest(body=body), producers(npm=(0, body)):
                self.stops(audit.npm_findings, "no report of vulnerabilities")

    def test_a_failed_lock_read_stops_the_audit_whatever_it_printed(self):
        with producers(lock=(1, LOCK)):
            self.stops(audit.npm_findings, "cannot be read")

    def test_a_lock_without_packages_stops_the_audit(self):
        for body in ("{}", "[]", "no json", '{"packages": []}'):
            with self.subTest(body=body), producers(lock=(0, body)):
                self.stops(audit.npm_findings, "package-lock.json")

    def test_a_full_answer_of_osv_is_read(self):
        with producers(), mock.patch.object(audit, "post", return_value={"results": [{"vulns": [{"id": "GHSA-dddd-eeee-ffff"}]}]}), \
                mock.patch.object(audit, "get", return_value={"aliases": ["CVE-2026-1"]}):
            self.assertEqual(audit.python_findings(), [("pkg", "1.0", "GHSA-dddd-eeee-ffff", {"GHSA-dddd-eeee-ffff", "CVE-2026-1"})])

    def test_an_answer_with_fewer_results_than_distributions_stops_the_audit(self):
        with producers(python=(0, [["a", "1"], ["b", "2"]])), mock.patch.object(audit, "post", return_value={"results": [{}]}):
            self.stops(audit.python_findings, "1 results for 2 queries")

    def test_an_answer_without_results_stops_the_audit(self):
        for answer in ({}, {"results": None}, [], {"results": {}}):
            with self.subTest(answer=answer), producers(), mock.patch.object(audit, "post", return_value=answer):
                self.stops(audit.python_findings, "results for 1 queries")

    def test_a_clean_report_with_a_non_zero_status_is_a_failure_of_npm_or_docker(self):
        with producers(npm=(1, CLEAN)):
            self.stops(audit.npm_findings, "ended with status 1 and a clean report")

    def test_a_report_without_the_summary_of_its_counts_is_incomplete(self):
        for metadata in ({}, {"vulnerabilities": {}}, {"vulnerabilities": []}, {"vulnerabilities": {"total": "0"}}):
            with self.subTest(metadata=metadata), producers(npm=(0, {"vulnerabilities": {}, "metadata": metadata})):
                self.stops(audit.npm_findings, "no summary of its vulnerability counts")

    def test_a_total_that_is_a_boolean_or_a_float_is_no_count(self):
        advisory = {"via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc", "source": 1}]}
        for total in (True, 1.0):
            body = {"vulnerabilities": {"left-pad": advisory}, "metadata": {"vulnerabilities": {"total": total}}}
            with self.subTest(total=total), producers(npm=(1, body)):
                self.stops(audit.npm_findings, "no summary of its vulnerability counts")

    def test_counts_and_list_that_disagree_are_incomplete(self):
        for body in ({"vulnerabilities": {}, "metadata": {"vulnerabilities": {"total": 2}}},
                     {**REPORT, "metadata": {"vulnerabilities": {"total": 0}}}):
            with self.subTest(body=body), producers(npm=(1, body)):
                self.stops(audit.npm_findings, "counts")

    def vulnerable(self, entries, total=None):
        return {"vulnerabilities": entries, "metadata": {"vulnerabilities": {"total": len(entries) if total is None else total}}}

    def test_an_entry_without_an_advisory_that_can_be_read_is_refused_not_dropped(self):
        advisory = {"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc", "source": 1}
        for name, entries in (("missing via", {"left-pad": {}}),
                              ("empty via", {"left-pad": {"via": []}}),
                              ("via that is no list", {"left-pad": {"via": "other"}}),
                              ("object without url and source", {"left-pad": {"via": [{"title": "x"}]}}),
                              ("reference to nothing", {"left-pad": {"via": ["absent"]}}),
                              ("references in a cycle", {"a": {"via": ["b"]}, "b": {"via": ["a"]}}),
                              ("one entry of two", {"left-pad": {"via": [advisory]}, "other": {}})):
            with self.subTest(name), producers(npm=(1, self.vulnerable(entries))):
                self.stops(audit.npm_findings, "without an advisory that can be read")

    def test_a_reference_to_an_entry_with_an_advisory_is_resolved_through_the_chain(self):
        advisory = {"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc", "source": 1}
        entries = {"a": {"via": ["b"]}, "b": {"via": ["c", advisory]}, "c": {"via": [advisory]}}
        with producers(npm=(1, self.vulnerable(entries))):
            found = audit.npm_findings()
        self.assertEqual([item[0] for item in found], ["b", "c"])
        self.assertEqual({item[2] for item in found}, {"GHSA-aaaa-bbbb-cccc"})

    def test_a_total_that_is_not_the_number_of_listed_entries_is_refused_with_a_non_zero_status(self):
        advisory = {"via": [{"url": "https://github.com/advisories/GHSA-aaaa-bbbb-cccc", "source": 1}]}
        for total in (2, 0, -1):
            with self.subTest(total=total), producers(npm=(1, self.vulnerable({"left-pad": advisory}, total=total))):
                self.stops(audit.npm_findings, f"counts {total} vulnerabilities and lists 1")

    def test_a_second_page_of_one_of_two_queries_is_followed_with_its_distribution(self):
        asked = []

        def post(url, body):
            asked.append(body)
            if len(asked) == 1:
                return {"results": [{}, {"next_page_token": "page-2"}]}
            return {"results": [{"vulns": [{"id": "GHSA-gggg-hhhh-iiii"}]}]}

        with producers(python=(0, [["a", "1"], ["b", "2"]])), mock.patch.object(audit, "post", side_effect=post), \
                mock.patch.object(audit, "get", return_value={"aliases": []}):
            findings = audit.python_findings()
        self.assertEqual(findings, [("b", "2", "GHSA-gggg-hhhh-iiii", {"GHSA-gggg-hhhh-iiii"})])
        self.assertEqual(len(asked), 2)
        self.assertEqual(asked[1]["queries"], [{"package": {"name": "b", "ecosystem": "PyPI"}, "version": "2",
                                                 "page_token": "page-2"}])

    def test_pages_that_do_not_end_make_the_observation_incomplete(self):
        with producers(), mock.patch.dict(os.environ, {"AUDIT_OSV_MAX_PAGES": "3"}), \
                mock.patch.object(audit, "post", return_value={"results": [{"next_page_token": "again"}]}) as post:
            self.stops(audit.python_findings, "after 3 requests per query (AUDIT_OSV_MAX_PAGES)")
        self.assertEqual(post.call_count, 3)

    def test_the_default_limit_is_very_high_and_a_lower_one_is_read_from_the_environment(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AUDIT_OSV_MAX_PAGES", None)
            self.assertEqual(audit.osv_max_pages(), 1000)
        with mock.patch.dict(os.environ, {"AUDIT_OSV_MAX_PAGES": "7"}):
            self.assertEqual(audit.osv_max_pages(), 7)

    def test_an_invalid_limit_is_refused_with_its_name_and_value(self):
        for value in ("0", "-1", "ten", "2.5", " 3"):
            with self.subTest(value=value), producers(), mock.patch.dict(os.environ, {"AUDIT_OSV_MAX_PAGES": value}), \
                    mock.patch.object(audit, "post") as post:
                self.stops(audit.python_findings, f"AUDIT_OSV_MAX_PAGES is '{value}', which is no positive whole number")
                post.assert_not_called()

    def test_pages_that_end_within_a_lower_limit_are_read_in_full(self):
        answers = [{"results": [{"next_page_token": "p2"}]}, {"results": [{"vulns": [{"id": "GHSA-jjjj-kkkk-llll"}]}]}]
        with producers(), mock.patch.dict(os.environ, {"AUDIT_OSV_MAX_PAGES": "2"}), \
                mock.patch.object(audit, "post", side_effect=answers), mock.patch.object(audit, "get", return_value={}):
            self.assertEqual(audit.python_findings(), [("pkg", "1.0", "GHSA-jjjj-kkkk-llll", {"GHSA-jjjj-kkkk-llll"})])

    def test_a_failed_listing_of_the_distributions_stops_the_audit_whatever_it_printed(self):
        with producers(python=(1, [["pkg", "1.0"]])):
            self.stops(audit.python_findings, "cannot be listed")


GATEWAY = (1, "", 'ERROR: failed to resolve source metadata for docker.io/mwaeckerlin/nodejs-build:latest: unexpected '
              'status from HEAD request to https://registry-1.docker.io/v2/mwaeckerlin/nodejs-build/manifests/latest: '
              '502 Bad Gateway')
PIP = (1, "", 'ERROR: process "/bin/sh -c pip install x" did not complete successfully: exit code: 1')


class Pulls(unittest.TestCase):
    """The build of the frontend runs again only after an answer 5xx of a registry, up to the bound."""

    def build(self, *answers, settings=None):
        calls = []

        def run(*command):
            calls.append(command)
            return answers[len(calls) - 1]
        with mock.patch.object(audit, "run", run), mock.patch.object(audit.time, "sleep") as sleep, \
                mock.patch.dict(os.environ, settings or {}):
            result = audit.pull_retrying("docker", "build", ".")
        return result, len(calls), [call.args[0] for call in sleep.call_args_list]

    def test_a_build_answered_with_502_runs_again_with_a_growing_delay_until_it_succeeds(self):
        self.assertEqual(self.build(GATEWAY, GATEWAY, (0, "built", "")), ((0, "built", ""), 3, [15, 30]))

    def test_a_build_answered_with_5xx_ends_after_four_attempts_with_its_status(self):
        self.assertEqual(self.build(*[GATEWAY] * 5), (GATEWAY, 4, [15, 30, 45]))

    def test_a_build_that_fails_in_a_step_of_its_own_ends_at_once(self):
        self.assertEqual(self.build(PIP, (0, "built", "")), (PIP, 1, []))

    def test_the_bound_and_the_delay_follow_their_settings(self):
        self.assertEqual(self.build(*[GATEWAY] * 3, settings={"PULL_ATTEMPTS": "2", "PULL_RETRY_DELAY": "1"}),
                         (GATEWAY, 2, [1]))

    def test_a_setting_that_is_no_positive_whole_number_stops_the_audit(self):
        for name in ("PULL_ATTEMPTS", "PULL_RETRY_DELAY"):
            for value in ("0", "-1", "x", "1.5", "015", "²"):
                with self.subTest(name=name, value=value):
                    with self.assertRaises(SystemExit) as stop:
                        self.build((0, "", ""), settings={name: value})
                    self.assertIn(f"{name} is '{value}', which is no positive whole number", str(stop.exception))

    def test_a_term_during_the_wait_between_two_attempts_ends_the_audit_with_143(self):
        def sleep(seconds):
            audit.interrupted(15, None)
        with mock.patch.object(audit, "run", return_value=GATEWAY), mock.patch.object(audit.time, "sleep", sleep), \
                mock.patch.object(audit, "INTERRUPTED", False), self.assertRaises(SystemExit) as stop:
            audit.pull_retrying("docker", "build", ".")
        self.assertEqual(stop.exception.code, 143)

    def test_the_frontend_is_built_through_the_retry(self):
        with producers(npm=(0, CLEAN)), mock.patch.object(audit, "FRONTEND", "front:1"), \
                mock.patch.object(audit, "pull_retrying", return_value=(0, "", "")) as retrying:
            audit.npm_findings()
        self.assertEqual(retrying.call_args.args[:2], ("docker", "build"))


if __name__ == "__main__":
    unittest.main()
