# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Tests for contributors.py: the parts that need neither git nor GitHub."""

import unittest

from contributors import (
    Commit,
    closed_issues,
    credits,
    landed_in,
    mark_first,
    parse_log,
    render,
)

MAINTAINER = "maint"


def commit(sha, name, message, email="x@example.com"):
    return Commit(sha=sha, name=name, email=email, message=message)


class ParseTest(unittest.TestCase):
    def test_a_log_is_read_into_commits_with_their_whole_messages(self):
        log = (
            "aaa\x1fAnn\x1fann@example.com\x1fsubject\n\nbody\n\nFixes #3\n\x1e\n"
            "bbb\x1fBob\x1fbob@example.com\x1fother\n\x1e\n"
        )
        commits = parse_log(log)
        self.assertEqual([c.sha for c in commits], ["aaa", "bbb"])
        self.assertEqual(commits[0].message, "subject\n\nbody\n\nFixes #3")
        self.assertEqual(commits[1].email, "bob@example.com")

    def test_the_issues_a_commit_closes_are_read_once_each(self):
        self.assertEqual(closed_issues("x\n\nFixes #12\nResolves #7\nRefs #9\nfixes #12"), [12, 7])
        self.assertEqual(closed_issues("Fixes: #5"), [5])


class CreditsTest(unittest.TestCase):
    def test_the_maintainer_and_bots_are_left_out(self):
        commits = [
            commit("m1", "Maint Ainer", "a"),
            commit("m2", "Maint Ainer", "b", email="unlinked@example.org"),
            commit("d1", "dependabot[bot]", "c", email="1+dependabot[bot]@users.noreply.github.com"),
        ]
        info = {
            "m1": {"login": "maint", "name": "Maint Ainer", "pr": None},
            "m2": {"login": None, "name": None, "pr": None},
            "d1": {"login": "dependabot[bot]", "name": None, "pr": 4},
        }
        self.assertEqual(credits(commits, info, {}, MAINTAINER), [])

    def test_an_issue_closed_by_its_reporters_own_pull_request_counts_once(self):
        # #239 was filed by dc and closed by dc's pull request #236.
        commits = [commit("c1", "D C", "fix\n\nFixes #239")]
        info = {"c1": {"login": "dc", "name": "D C", "pr": 236}}
        issues = {239: {"login": "dc", "name": "D C"}}
        [p] = credits(commits, info, issues, MAINTAINER)
        self.assertEqual((p.code, p.reports), (["#236"], []))

    def test_one_entry_per_person_with_code_and_reports(self):
        commits = [
            commit("c1", "D C", "fix\n\nFixes #239"),
            commit("c2", "Maint Ainer", "fix\n\nResolves #237\nFixes #238"),
            commit("c3", "Maint Ainer", "fix\n\nFixes #240"),
        ]
        info = {
            "c1": {"login": "dc", "name": "D C", "pr": 236},
            "c2": {"login": "maint", "name": "Maint Ainer", "pr": 241},
            "c3": {"login": "maint", "name": "Maint Ainer", "pr": None},
        }
        issues = {
            237: {"login": "DC", "name": "D C"},
            238: {"login": "dc", "name": "D C"},
            239: {"login": "dc", "name": "D C"},
            240: {"login": "maint", "name": "Maint Ainer"},
        }
        [p] = credits(commits, info, issues, MAINTAINER)
        self.assertEqual(p.login, "dc")
        self.assertEqual((p.code, sorted(p.reports)), (["#236"], [237, 238]))

    def test_a_commit_without_a_pull_request_or_a_login_is_still_credited(self):
        commits = [commit("0123456789ab", "Ben B", "update", email="ben@example.net")]
        info = {"0123456789ab": {"login": None, "name": None, "pr": None}}
        [p] = credits(commits, info, {}, MAINTAINER)
        self.assertEqual((p.name, p.login, p.code), ("Ben B", None, ["01234567"]))


class ReviewFixesTest(unittest.TestCase):
    def test_a_reporters_own_fix_counts_once_though_a_follow_up_also_closes_it(self):
        # git log order: the maintainer's follow-up first, then dc's fix.
        commits = [
            commit("m1", "Maint Ainer", "follow-up\n\nFixes #239"),
            commit("c1", "D C", "fix\n\nFixes #239"),
        ]
        info = {
            "m1": {"login": "maint", "name": "Maint Ainer", "pr": 250},
            "c1": {"login": "dc", "name": "D C", "pr": 236},
        }
        [p] = credits(commits, info, {239: {"login": "dc", "name": "D C"}}, MAINTAINER)
        self.assertEqual((p.code, p.reports), (["#236"], []))

    def test_the_maintainers_unpushed_commits_are_known_by_git_config(self):
        commits = [commit("u1", "Maint Ainer", "not pushed yet")]
        info = {}  # GitHub has no record of an unpushed commit
        self.assertEqual(credits(commits, info, {}, MAINTAINER, "Maint Ainer"), [])

    def test_a_contributor_with_no_login_is_never_marked_first(self):
        commits = [commit("c1", "Ben B", "x", email="ben@example.net")]
        info = {"c1": {"login": None, "name": None, "pr": 9}}
        people = credits(commits, info, {}, MAINTAINER)
        mark_first(people, {})
        self.assertIsNone(people[0].first)

    def test_a_commit_is_credited_to_the_pull_request_it_landed_in(self):
        prs = [
            {"number": 300, "merged": False, "baseRefName": "main"},
            {"number": 12, "merged": True, "baseRefName": "main"},
        ]
        self.assertEqual(landed_in(prs, "main"), 12)
        self.assertEqual(landed_in(prs[:1], "main"), None)
        other = [{"number": 5, "merged": True, "baseRefName": "stable"}]
        self.assertEqual(landed_in(other, "main"), 5)


class RenderTest(unittest.TestCase):
    def test_first_contributions_are_marked_and_the_block_is_plain_text(self):
        commits = [
            commit("c1", "D C", "fix\n\nFixes #239"),
            commit("c2", "Ben B", "update"),
        ]
        info = {
            "c1": {"login": "dc", "name": "D C", "pr": 236},
            "c2": {"login": "benb", "name": "Ben B", "pr": 12},
        }
        people = credits(commits, info, {}, MAINTAINER)
        # dc had only reports before; benb nothing at all.
        mark_first(people, {"dc": (False, True), "benb": (False, False)})
        self.assertEqual(
            render(people),
            "Contributors:\n"
            "- Ben B (benb): code in #12 (first contribution)\n"
            "- D C (dc): code in #236 (first code contribution)\n",
        )

    def test_someone_with_earlier_code_is_not_marked(self):
        commits = [commit("c1", "D C", "x")]
        info = {"c1": {"login": "dc", "name": "D C", "pr": 300}}
        people = credits(commits, info, {}, MAINTAINER)
        mark_first(people, {"dc": (True, True)})
        self.assertEqual(render(people), "Contributors:\n- D C (dc): code in #300\n")

    def test_a_long_entry_wraps_at_72_columns_with_a_hanging_indent(self):
        commits = [commit("c1", "A Very Long Contributor Name", "x")]
        info = {"c1": {"login": "longname", "name": "A Very Long Contributor Name", "pr": 1}}
        issues = {n: {"login": "longname", "name": None} for n in range(100, 112)}
        people = credits(commits, info, issues, MAINTAINER)
        people[0].reports = list(range(100, 112))
        out = render(people).splitlines()
        self.assertTrue(all(len(line) <= 72 for line in out), out)
        self.assertTrue(out[2].startswith("  "), out)

    def test_nobody_but_the_maintainer_renders_nothing(self):
        self.assertEqual(render([]), "")


if __name__ == "__main__":
    unittest.main()
