#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Check that the workspace's tool and crate names are in backticks in prose.

CLAUDE.md asks for `cbspkg`, `sandogasa-config` and the like in
backticks, in prose as in code. This lists every name written plain in
the Markdown files git tracks, as `file:line: name`.

Left alone:
- headings, whose anchors backticks would change, and a heading quoted
  as a section name ("Only dbranch ships binaries");
- fenced code, code spans (even across lines), URLs, link targets,
  HTML comments and paths (`tools/cbspkg/`, `~/.cache/ebranch/`);
- a line carrying `<!-- plain names -->`, for text that has to stay
  plain, such as a sample of a plain-text tag message;
- released CHANGELOG.md entries (only `## Unreleased` is checked),
  the tools' own old changelogs, and golden test output.

Usage: check_names.py [FILE...]   (default: every tracked *.md; exit 1
on any finding)
"""

import re
import subprocess
import sys
import tomllib
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLAIN = "<!-- plain names -->"
SKIP = ["tools/*/CHANGELOG.md", "*/tests/golden/*"]

FENCE = re.compile(r"^ *(`{3,}|~{3,})")
HEADING = re.compile(r"^#{1,6} +(.*?) *#* *$")
# Masked before looking for names: code spans (within a paragraph),
# HTML comments, link targets, autolinks, bare URLs and link
# reference definitions.
MASKS = [
    re.compile(r"(`+)(?:(?!\n\s*\n).)+?\1", re.S),
    re.compile(r"<!--.*?-->", re.S),
    re.compile(r"\]\([^)]*\)"),
    re.compile(r"<[a-z]+:[^>\s]*>"),
    re.compile(r"https?://[^\s)>\]]+"),
    re.compile(r"^ *\[[^\]]+\]: *\S+", re.M),
]
QUOTE = re.compile(r'"([^"\n]+)"')


def workspace_names(root=ROOT):
    """The package names of the workspace's members."""
    members = tomllib.loads((root / "Cargo.toml").read_text())["workspace"]["members"]
    return sorted(
        tomllib.loads((root / m / "Cargo.toml").read_text())["package"]["name"] for m in members
    )


def name_pattern(names):
    alt = "|".join(sorted(map(re.escape, names), key=len, reverse=True))
    return re.compile(rf"(?<![\w/.`~-])({alt})(?![\w/`-]|\.\w)")


def fenced_lines(lines):
    """Yield `(line, in_code)`, fence lines counting as code.

    A fence closes only on the character that opened it, repeated at
    least as often, so a `~~~` inside a backtick fence stays code.
    """
    opener = None
    for line in lines:
        m = FENCE.match(line)
        if opener is None and m:
            opener = m.group(1)
            yield line, True
        elif opener is not None:
            if m and m.group(1)[0] == opener[0] and len(m.group(1)) >= len(opener):
                opener = None
            yield line, True
        else:
            yield line, False


def headings(text):
    """The text of each heading, backticks dropped."""
    found = []
    for line, code in fenced_lines(text.splitlines()):
        if not code and (m := HEADING.match(line)):
            found.append(m.group(1).replace("`", ""))
    return found


def blank(m):
    """A match replaced by spaces, keeping its line breaks."""
    return re.sub(r"[^\n]", " ", m.group(0))


def prose(text, section_names=()):
    """The text with everything but prose blanked out, lines kept in place."""
    lines = []
    for line, code in fenced_lines(text.split("\n")):
        if code or HEADING.match(line) or PLAIN in line:
            lines.append("")
        else:
            lines.append(line)
    out = "\n".join(lines)
    for mask in MASKS:
        out = mask.sub(blank, out)

    def quoted(m):
        said = m.group(1).replace("`", "")
        return blank(m) if any(h.startswith(said) for h in section_names) else m.group(0)

    return QUOTE.sub(quoted, out)


def unreleased(text):
    """CHANGELOG text with everything outside `## Unreleased` blanked."""
    out = []
    keep = False
    for line in text.split("\n"):
        if line.startswith("## "):
            keep = line.strip() == "## Unreleased"
            out.append("")
        else:
            out.append(line if keep else "")
    return "\n".join(out)


def check(text, pattern, section_names=()):
    """Findings for one file's text, as `(line, name)` pairs."""
    found = []
    for n, line in enumerate(prose(text, section_names).split("\n"), start=1):
        found += [(n, m.group(1)) for m in pattern.finditer(line)]
    return found


def tracked_markdown(root=ROOT):
    out = subprocess.run(
        ["git", "ls-files", "*.md"], cwd=root, capture_output=True, text=True, check=True
    ).stdout.split()
    return [f for f in out if not any(fnmatch(f, s) for s in SKIP)]


def main(argv):
    files = argv or tracked_markdown()
    texts = {}
    for name in files:
        path = Path(name) if argv else ROOT / name
        if path.is_symlink():
            continue
        text = path.read_text()
        texts[name] = unreleased(text) if path.name == "CHANGELOG.md" and path.resolve().parent == ROOT else text
    section_names = [h for f in tracked_markdown() for h in headings((ROOT / f).read_text())]
    pattern = name_pattern(workspace_names())
    status = 0
    for name, text in texts.items():
        for line, found in check(text, pattern, section_names):
            print(f"{name}:{line}: {found} without backticks")
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
