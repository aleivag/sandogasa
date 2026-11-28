# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Tests for check_names.py: `python3 -m unittest discover scripts/names`."""

import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

import check_names as c

PATTERN = c.name_pattern(["cbspkg", "dbranch", "koji-lag", "sandogasa-cli"])


def doc(*lines):
    return "\n".join(lines) + "\n"


def check(*lines, sections=()):
    return c.check(doc(*lines), PATTERN, sections)


class Check(unittest.TestCase):
    def test_a_plain_name_is_reported_with_its_line(self):
        self.assertEqual(check("Intro.", "", "Run dbranch first."), [(3, "dbranch")])

    def test_names_in_backticks_pass(self):
        self.assertEqual(check("Run `dbranch`, then `cbspkg`'s `build`."), [])

    def test_link_text_is_checked_and_its_target_is_not(self):
        self.assertEqual(check("See [`cbspkg`](tools/cbspkg/)."), [])
        self.assertEqual(check("See [cbspkg](tools/cbspkg/)."), [(1, "cbspkg")])

    def test_possessives_and_punctuation_still_count(self):
        self.assertEqual(
            check("dbranch's plan, and koji-lag."), [(1, "dbranch"), (1, "koji-lag")]
        )

    def test_longer_names_paths_and_files_are_not_names(self):
        self.assertEqual(
            check(
                "koji-lag-metrics, tools/cbspkg/, ~/.cache/dbranch/, dbranch.toml,",
                "sandogasa-clinic and xdbranch",
            ),
            [],
        )

    def test_headings_fences_and_comments_are_left_alone(self):
        self.assertEqual(
            check(
                "## Using dbranch",
                "```",
                "dbranch --stage build",
                "```",
                "<!-- dbranch",
                "cbspkg -->",
            ),
            [],
        )

    def test_a_fence_closes_only_on_its_own_marker(self):
        self.assertEqual(
            check("````", "~~~", "dbranch --help", "```", "cbspkg", "````", "Then koji-lag."),
            [(7, "koji-lag")],
        )

    def test_a_code_span_across_lines_hides_its_content(self):
        self.assertEqual(check("Its output was `Compiling", "sandogasa-cli v1` then."), [])

    def test_a_code_span_does_not_run_past_a_blank_line(self):
        self.assertEqual(check("A stray ` here.", "", "Then dbranch `x`."), [(3, "dbranch")])

    def test_urls_and_reference_definitions_are_left_alone(self):
        self.assertEqual(
            check(
                "At https://crates.io/crates/cbspkg or <https://docs.rs/dbranch>.",
                "[ref]: https://example.org/koji-lag",
            ),
            [],
        )

    def test_a_quoted_section_name_stays_plain(self):
        sections = ["Only dbranch ships binaries", "dbranch is untested in Debian, and more"]
        self.assertEqual(
            check(
                'See "Only dbranch ships binaries" and "dbranch is untested in Debian".',
                sections=sections,
            ),
            [],
        )
        self.assertEqual(check('He said "dbranch works".', sections=sections), [(1, "dbranch")])

    def test_a_line_marked_plain_is_skipped(self):
        self.assertEqual(check('Like ("dbranch now pushes"). <!-- plain names -->'), [])


class Changelog(unittest.TestCase):
    def test_only_the_unreleased_section_is_kept(self):
        text = doc("# Changelog", "", "## Unreleased", "", "new", "", "## v1.0.0", "", "old")
        self.assertEqual(c.unreleased(text), doc("", "", "", "", "new", "", "", "", ""))


class Headings(unittest.TestCase):
    def test_headings_drop_backticks_and_skip_fences(self):
        text = doc("# `cbspkg`", "```", "# not a heading", "```", "## Only dbranch ships ##")
        self.assertEqual(c.headings(text), ["cbspkg", "Only dbranch ships"])


class Workspace(unittest.TestCase):
    def test_names_come_from_the_members_cargo_toml(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "Cargo.toml").write_text(
                '[workspace]\nmembers = ["tools/a", "crates/b"]\n'
            )
            for member, name in [("tools/a", "zeta"), ("crates/b", "alpha-lib")]:
                (root / member).mkdir(parents=True)
                (root / member / "Cargo.toml").write_text(f'[package]\nname = "{name}"\n')
            self.assertEqual(c.workspace_names(root), ["alpha-lib", "zeta"])

    def test_the_real_workspace_lists_its_tools_and_crates(self):
        names = c.workspace_names()
        self.assertIn("dbranch", names)
        self.assertIn("sandogasa-cli", names)


class Main(unittest.TestCase):
    def run_main(self, files):
        out = StringIO()
        with (
            redirect_stdout(out),
            mock.patch.object(c, "workspace_names", return_value=["dbranch"]),
            mock.patch.object(c, "tracked_markdown", return_value=[]),
        ):
            status = c.main([str(f) for f in files])
        return status, out.getvalue()

    def test_findings_are_printed_as_file_and_line(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.md"
            f.write_text(doc("ok", "dbranch here"))
            self.assertEqual(self.run_main([f]), (1, f"{f}:2: dbranch without backticks\n"))

    def test_a_top_level_changelog_given_by_path_is_checked_in_unreleased_only(self):
        changelog = c.ROOT / "CHANGELOG.md"
        text = doc("## Unreleased", "dbranch new", "## v1.0.0", "dbranch old")
        out = StringIO()
        with (
            redirect_stdout(out),
            mock.patch.object(c, "workspace_names", return_value=["dbranch"]),
            mock.patch.object(c, "tracked_markdown", return_value=[]),
            mock.patch.object(Path, "read_text", return_value=text),
            mock.patch.object(Path, "is_symlink", return_value=False),
        ):
            status = c.main([os.path.relpath(changelog)])
        self.assertEqual(status, 1)
        self.assertEqual(out.getvalue().count("without backticks"), 1)
        self.assertIn(":2: dbranch", out.getvalue())

    def test_a_clean_file_passes(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.md"
            f.write_text(doc("`dbranch` here"))
            self.assertEqual(self.run_main([f]), (0, ""))


if __name__ == "__main__":
    unittest.main()
