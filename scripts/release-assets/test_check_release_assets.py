# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Tests for check_release_assets.py: the parts that need neither git
nor GitHub."""

import unittest

from check_release_assets import (
    CASTS,
    RELEASE,
    TALKS,
    TRAJECTORY,
    Asset,
    Release,
    Run,
    cast_assets,
    dist_assets,
    expected_assets,
    fix_commands,
    missing_assets,
    pick_run,
    status_line,
    talk_assets,
    wait_for,
    workflows_to_ask,
)

TAG = "v1.2.3"
TARGETS = ["x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl"]


def metadata(targets=TARGETS, shipped=("dbranch",)):
    packages = [{"name": "sandogasa-cli", "metadata": None}, {"name": "koji-lag", "metadata": {"dist": {"dist": False}}}]
    packages += [{"name": n, "metadata": {"dist": {"dist": True}}} for n in shipped]
    return {"metadata": {"dist": {"dist": False, "targets": targets}}, "packages": packages}


def names(assets):
    return [a.name for a in assets]


def full_release(expected, draft=False):
    return Release(exists=True, draft=draft, assets=frozenset(names(expected)))


class ExpectedTest(unittest.TestCase):
    def test_each_shipped_app_gets_an_archive_and_checksum_per_target(self):
        self.assertEqual(
            names(dist_assets(metadata())),
            [
                "dbranch-x86_64-unknown-linux-musl.tar.xz",
                "dbranch-x86_64-unknown-linux-musl.tar.xz.sha256",
                "dbranch-aarch64-unknown-linux-musl.tar.xz",
                "dbranch-aarch64-unknown-linux-musl.tar.xz.sha256",
                "dist-manifest.json",
                "sha256.sum",
                "source.tar.gz",
                "source.tar.gz.sha256",
            ],
        )

    def test_a_new_target_or_app_is_picked_up_from_the_metadata(self):
        assets = dist_assets(metadata(targets=["riscv64gc-unknown-linux-musl"], shipped=("dbranch", "ebranch")))
        self.assertIn("ebranch-riscv64gc-unknown-linux-musl.tar.xz", names(assets))
        self.assertIn("dbranch-riscv64gc-unknown-linux-musl.tar.xz.sha256", names(assets))
        self.assertNotIn("koji-lag-riscv64gc-unknown-linux-musl.tar.xz", names(assets))

    def test_each_file_names_the_artifact_it_can_be_copied_from(self):
        by_name = {a.name: a.artifact for a in dist_assets(metadata())}
        self.assertEqual(by_name["dist-manifest.json"], "artifacts-dist-manifest")
        self.assertEqual(by_name["source.tar.gz"], "artifacts-build-global")
        self.assertEqual(
            by_name["dbranch-aarch64-unknown-linux-musl.tar.xz.sha256"],
            "artifacts-build-local-aarch64-unknown-linux-musl",
        )

    def test_a_talk_with_any_changed_file_gets_its_pdf_once(self):
        changed = ["talks/2026-brown-bag/slides.typ", "talks/2026-brown-bag/img/a.png", "talks/README.md"]
        assets = talk_assets(changed, {"talks/2026-brown-bag"})
        self.assertEqual(assets, [Asset("2026-brown-bag.pdf", TALKS)])

    def test_a_talk_the_release_removed_gets_no_pdf(self):
        self.assertEqual(talk_assets(["talks/old/slides.typ"], set()), [])

    def test_each_changed_recording_gets_a_gif(self):
        changed = ["casts/cbspkg-build-promote.cast", "casts/README.md"]
        self.assertEqual(cast_assets(changed), [Asset("cbspkg-build-promote.gif", CASTS)])

    def test_the_trajectory_report_is_always_expected(self):
        assets = expected_assets(TAG, metadata(), [], set(), [])
        self.assertIn(Asset("sandogasa-trajectory-v1.2.3.pdf", TRAJECTORY), assets)
        self.assertEqual(len(assets), 9)

    def test_a_tag_older_than_a_workflow_expects_nothing_from_it(self):
        assets = expected_assets(TAG, metadata(), [], set(), ["casts/c.cast"], {RELEASE, CASTS})
        self.assertNotIn(TRAJECTORY, {a.workflow for a in assets})
        self.assertIn(Asset("c.gif", CASTS), assets)


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.expected = expected_assets(TAG, metadata(), [], set(), [])

    def test_a_published_release_with_every_file_is_complete(self):
        release = full_release(self.expected)
        self.assertEqual(missing_assets(self.expected, release), [])
        self.assertEqual(status_line([], release), "complete")

    def test_missing_files_and_draft_are_both_reported(self):
        release = Release(exists=True, draft=True, assets=frozenset(names(self.expected)) - {"dist-manifest.json"})
        missing = missing_assets(self.expected, release)
        self.assertEqual(names(missing), ["dist-manifest.json"])
        self.assertEqual(status_line(missing, release), "1 missing: dist-manifest.json; still a draft")

    def test_no_release_says_so(self):
        self.assertEqual(status_line(self.expected, Release(exists=False)), "no release yet")


class WaitTest(unittest.TestCase):
    def setUp(self):
        self.expected = expected_assets(TAG, metadata(), [], set(), [])
        self.now = 0.0
        self.said = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def wait(self, states, timeout=100, interval=10):
        states = iter(states)
        last = []

        def fetch():
            try:
                last[:] = [next(states)]
            except StopIteration:
                pass
            return last[0]

        return wait_for(self.expected, fetch, timeout, interval, self.clock, self.sleep, self.said.append)

    def test_it_waits_until_the_release_is_complete(self):
        partial = Release(exists=True, draft=True, assets=frozenset({"sha256.sum"}))
        release, missing = self.wait([Release(exists=False), partial, partial, full_release(self.expected)])
        self.assertFalse(release.draft)
        self.assertEqual(missing, [])
        self.assertEqual(self.now, 30)
        # A line per change, not per poll.
        self.assertEqual(len(self.said), 3)
        self.assertEqual(self.said[-1], "complete")

    def test_an_error_reading_the_release_is_reported_and_the_wait_goes_on(self):
        def fetch():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("HTTP 502")
            return full_release(self.expected)

        calls = []
        release, missing = wait_for(self.expected, fetch, 100, 10, self.clock, self.sleep, self.said.append)
        self.assertEqual(missing, [])
        self.assertEqual(self.said, ["could not read the release: HTTP 502", "complete"])

    def test_it_gives_up_at_the_timeout(self):
        release, missing = self.wait([full_release(self.expected[1:], draft=True)], timeout=25)
        self.assertTrue(release.draft)
        self.assertEqual(names(missing), [self.expected[0].name])
        self.assertEqual(self.now, 25)
        self.assertEqual(len(self.said), 1)


class PickRunTest(unittest.TestCase):
    def test_the_newest_run_for_the_tag_is_taken_whether_pushed_or_started_by_hand(self):
        runs = [
            {"databaseId": 4, "status": "completed", "conclusion": "success", "event": "push",
             "headBranch": "v1.2.4", "displayTitle": "Release v1.2.4"},
            {"databaseId": 3, "status": "in_progress", "conclusion": "", "event": "workflow_dispatch",
             "headBranch": "main", "displayTitle": "Talks v1.2.3"},
            {"databaseId": 2, "status": "completed", "conclusion": "failure", "event": "push",
             "headBranch": "v1.2.3", "displayTitle": "Release v1.2.3"},
        ]
        self.assertEqual(pick_run(runs, TAG), Run(3, "in_progress", None))
        self.assertEqual(pick_run(runs[2:], TAG), Run(2, "completed", "failure"))

    def test_a_run_by_hand_for_another_tag_is_not_taken(self):
        runs = [{"databaseId": 5, "status": "completed", "conclusion": "success", "event": "workflow_dispatch",
                 "headBranch": "main", "displayTitle": "Talks v1.2.30"}]
        self.assertIsNone(pick_run(runs, TAG))


class FixTest(unittest.TestCase):
    def setUp(self):
        self.expected = expected_assets(TAG, metadata(), ["talks/t/slides.typ"], {"talks/t"}, ["casts/c.cast"])

    def without(self, *gone, draft=False):
        release = Release(exists=True, draft=draft, assets=frozenset(names(self.expected)) - set(gone))
        return release, missing_assets(self.expected, release)

    def test_no_release_asks_for_the_draft(self):
        lines = fix_commands(TAG, self.expected, Release(exists=False), {})
        self.assertIn("gh release create v1.2.3 --draft --title v1.2.3 --notes-file <tag message file>", lines)
        self.assertEqual(workflows_to_ask(self.expected, Release(exists=False)), [])

    def test_a_file_a_successful_run_left_out_is_copied_from_its_artifact(self):
        release, missing = self.without("dist-manifest.json")
        lines = fix_commands(TAG, missing, release, {RELEASE: Run(7, "completed", "success")})
        self.assertEqual(
            [line for line in lines if not line.startswith("#")],
            [
                "gh run download 7 -n artifacts-dist-manifest -D artifacts-v1.2.3/artifacts-dist-manifest",
                "gh release upload v1.2.3 artifacts-v1.2.3/artifacts-dist-manifest/dist-manifest.json",
            ],
        )

    def test_a_draft_left_by_a_successful_run_is_published(self):
        release, missing = self.without(draft=True)
        self.assertEqual(workflows_to_ask(missing, release), [RELEASE])
        lines = fix_commands(TAG, missing, release, {RELEASE: Run(7, "completed", "success")})
        self.assertIn("gh release edit v1.2.3 --draft=false", lines)
        self.assertIn("# release.yml: taking the release out of draft", lines)

    def test_a_failed_run_is_rerun(self):
        release, missing = self.without("dbranch-x86_64-unknown-linux-musl.tar.xz", draft=True)
        lines = fix_commands(TAG, missing, release, {RELEASE: Run(7, "completed", "failure")})
        self.assertIn("gh run rerun 7 --failed", lines)
        self.assertNotIn("gh release edit v1.2.3 --draft=false", lines)

    def test_a_running_run_is_watched(self):
        release, missing = self.without("sandogasa-trajectory-v1.2.3.pdf")
        lines = fix_commands(TAG, missing, release, {TRAJECTORY: Run(9, "in_progress", None)})
        self.assertIn("gh run watch 9", lines)

    def test_the_other_workflows_are_run_again_by_tag(self):
        release, missing = self.without("t.pdf", "c.gif")
        self.assertEqual(workflows_to_ask(missing, release), [TALKS, CASTS])
        lines = fix_commands(TAG, missing, release, {TALKS: Run(3, "completed", "success"), CASTS: None})
        self.assertIn("gh workflow run talks.yml -f tag=v1.2.3", lines)
        self.assertIn("gh workflow run casts.yml -f tag=v1.2.3", lines)

    def test_no_release_run_asks_whether_the_tag_was_pushed(self):
        release, missing = self.without("sha256.sum")
        lines = fix_commands(TAG, missing, release, {RELEASE: None})
        self.assertIn("# no release.yml run for v1.2.3: was the tag pushed?", lines)


if __name__ == "__main__":
    unittest.main()
