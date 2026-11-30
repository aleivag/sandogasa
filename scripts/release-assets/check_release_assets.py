# SPDX-License-Identifier: Apache-2.0 OR MIT
"""Check that a GitHub release carries every asset it should.

Run after pushing a release tag and creating its draft release. Four
workflows attach files to it, each on its own schedule:

- `release.yml` (cargo-dist): an archive and its `.sha256` per target
  for each app with `[package.metadata.dist] dist = true`, then
  `dist-manifest.json`, `sha256.sum`, `source.tar.gz` and its
  `.sha256`; its last job takes the release out of draft;
- `talks.yml`: `<name>.pdf` for each talk under `talks/` the release
  adds or changes;
- `casts.yml`: `<name>.gif` for each recording under `casts/` it adds
  or changes;
- `trajectory.yml`: `sandogasa-trajectory-<tag>.pdf`.

A missing file produces no error anywhere (#317), so this works out
the list from the tag, the way the workflows do, and polls the release
until every file is there and it is no longer a draft, or the timeout
passes. It then prints, per workflow, the command that fills each gap.

Usage: check_release_assets.py [TAG] [--timeout SECONDS] [--interval SECONDS]

TAG defaults to the latest `v*` tag reachable from HEAD.
"""

import argparse
import json
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Callable

RELEASE = "release.yml"
TALKS = "talks.yml"
CASTS = "casts.yml"
TRAJECTORY = "trajectory.yml"

# The files cargo-dist's global build makes, and the artifact holding
# them in a `release.yml` run.
GLOBAL_FILES = ["sha256.sum", "source.tar.gz", "source.tar.gz.sha256"]
GLOBAL_ARTIFACT = "artifacts-build-global"
MANIFEST = "dist-manifest.json"
MANIFEST_ARTIFACT = "artifacts-dist-manifest"


@dataclass(frozen=True)
class Asset:
    """A file the release should carry, and where it comes from: the
    workflow that attaches it and, for `release.yml`, the run artifact
    it can be copied from."""

    name: str
    workflow: str
    artifact: str | None = None


@dataclass
class Release:
    """What the release looks like now; `exists` is false before the
    draft is created."""

    exists: bool
    draft: bool = True
    assets: frozenset[str] = frozenset()


@dataclass
class Run:
    """A workflow's run for the tag."""

    id: int
    status: str
    conclusion: str | None


def dist_assets(metadata: dict) -> list[Asset]:
    """`release.yml`'s files, from `cargo metadata`: each shipped app's
    archives for the workspace's dist targets, then the global files."""
    targets = metadata.get("metadata", {}).get("dist", {}).get("targets", [])
    apps = sorted(
        p["name"]
        for p in metadata["packages"]
        if ((p.get("metadata") or {}).get("dist") or {}).get("dist") is True
    )
    assets = []
    for app in apps:
        for target in targets:
            archive = f"{app}-{target}.tar.xz"
            artifact = f"artifacts-build-local-{target}"
            assets.append(Asset(archive, RELEASE, artifact))
            assets.append(Asset(f"{archive}.sha256", RELEASE, artifact))
    assets.append(Asset(MANIFEST, RELEASE, MANIFEST_ARTIFACT))
    assets.extend(Asset(f, RELEASE, GLOBAL_ARTIFACT) for f in GLOBAL_FILES)
    return assets


def talk_assets(changed: list[str], dirs_at_tag: set[str]) -> list[Asset]:
    """One PDF per talk directory with a changed file, as `talks.yml`
    picks them: a talk the release removed has nothing to build."""
    talks = sorted(
        {"/".join(f.split("/")[:2]) for f in changed if f.count("/") >= 2}
        & dirs_at_tag
    )
    return [Asset(f"{t.split('/')[1]}.pdf", TALKS) for t in talks]


def cast_assets(changed: list[str]) -> list[Asset]:
    """One GIF per changed recording (`casts/<name>.cast`); the caller
    passes the diff without deleted files, as `casts.yml` takes it."""
    names = sorted(
        f.rsplit("/", 1)[-1].removesuffix(".cast") for f in changed if f.endswith(".cast")
    )
    return [Asset(f"{n}.gif", CASTS) for n in names]


def expected_assets(
    tag: str,
    metadata: dict,
    talks_changed: list[str],
    talk_dirs: set[str],
    casts_changed: list[str],
    workflows: set[str] = frozenset({RELEASE, TALKS, CASTS, TRAJECTORY}),
) -> list[Asset]:
    """Every file the release should carry, from the `workflows` that
    exist at the tag: an older tag predates some of them."""
    assets = (
        dist_assets(metadata)
        + [Asset(f"sandogasa-trajectory-{tag}.pdf", TRAJECTORY)]
        + talk_assets(talks_changed, talk_dirs)
        + cast_assets(casts_changed)
    )
    return [a for a in assets if a.workflow in workflows]


def missing_assets(expected: list[Asset], release: Release) -> list[Asset]:
    return [a for a in expected if a.name not in release.assets]


def complete(missing: list[Asset], release: Release) -> bool:
    return release.exists and not release.draft and not missing


def status_line(missing: list[Asset], release: Release) -> str:
    if not release.exists:
        return "no release yet"
    parts = []
    if missing:
        parts.append(f"{len(missing)} missing: " + ", ".join(a.name for a in missing))
    if release.draft:
        parts.append("still a draft")
    return "; ".join(parts) or "complete"


def fix_commands(
    tag: str,
    missing: list[Asset],
    release: Release,
    runs: dict[str, Run | None],
) -> list[str]:
    """What to run for each gap, grouped by the workflow that should
    have filled it, from the state of that workflow's run for the tag.
    Lines starting with `#` explain; the rest are commands."""
    if not release.exists:
        return [
            f"# {tag} has no release: create the draft from the tag message,",
            "# and the workflows waiting for it attach their files:",
            f"gh release create {tag} --draft --title {tag} --notes-file <tag message file>",
        ]
    lines: list[str] = []
    for workflow in (RELEASE, TALKS, CASTS, TRAJECTORY):
        gaps = [a for a in missing if a.workflow == workflow]
        undraft = workflow == RELEASE and release.draft
        if not gaps and not undraft:
            continue
        what = ", ".join(a.name for a in gaps)
        if undraft:
            what = f"{what}, and taking the release out of draft" if what else "taking the release out of draft"
        lines.append(f"# {workflow}: {what}")
        run = runs.get(workflow)
        if run is None:
            if workflow == RELEASE:
                lines.append(f"# no {RELEASE} run for {tag}: was the tag pushed?")
            else:
                lines.append(f"gh workflow run {workflow} -f tag={tag}")
        elif run.status != "completed":
            lines.append(f"# run {run.id} is still going (status {run.status}):")
            lines.append(f"gh run watch {run.id}")
        elif run.conclusion != "success":
            lines.append(f"# run {run.id} ended with {run.conclusion}:")
            lines.append(f"gh run rerun {run.id} --failed")
        elif workflow == RELEASE:
            lines.append(f"# run {run.id} succeeded but left these out; copy them from its artifacts:")
            directory = f"artifacts-{tag}"
            for artifact in sorted({a.artifact for a in gaps if a.artifact}):
                lines.append(f"gh run download {run.id} -n {artifact} -D {directory}/{artifact}")
            for a in gaps:
                lines.append(f"gh release upload {tag} {directory}/{a.artifact}/{a.name}")
            if undraft:
                lines.append(f"gh release edit {tag} --draft=false")
        else:
            lines.append(f"# run {run.id} succeeded but the files are not attached; run it again:")
            lines.append(f"gh workflow run {workflow} -f tag={tag}")
    return lines


def pick_run(runs: list[dict], tag: str) -> Run | None:
    """The newest of `runs` (as `gh run list` gives them, newest first)
    that was for `tag`: started by the tag push, or by hand with the
    tag as input. GitHub files a run started by hand under the default
    branch, so that one is known by its title, which the workflows set
    to end in the tag."""
    for r in runs:
        pushed = r.get("event") == "push" and r.get("headBranch") == tag
        by_hand = r.get("event") == "workflow_dispatch" and r.get("displayTitle", "").endswith(f" {tag}")
        if pushed or by_hand:
            return Run(r["databaseId"], r["status"], r.get("conclusion") or None)
    return None


def workflows_to_ask(missing: list[Asset], release: Release) -> list[str]:
    """The workflows whose runs `fix_commands` needs: those with a gap,
    and `release.yml` while the release is a draft."""
    if not release.exists:
        return []
    wanted = {a.workflow for a in missing}
    if release.draft:
        wanted.add(RELEASE)
    return [w for w in (RELEASE, TALKS, CASTS, TRAJECTORY) if w in wanted]


def wait_for(
    expected: list[Asset],
    fetch: Callable[[], Release],
    timeout: float,
    interval: float,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    say: Callable[[str], None] = print,
) -> tuple[Release, list[Asset]]:
    """Poll the release until it is complete or `timeout` seconds have
    passed, printing a line whenever what it waits for changes."""
    deadline = clock() + timeout
    last = None
    release = Release(exists=False)
    while True:
        try:
            release = fetch()
            missing = missing_assets(expected, release)
            line = status_line(missing, release)
        except (RuntimeError, OSError, ValueError) as error:
            # A blip in a long wait; keep the last state seen.
            missing = missing_assets(expected, release)
            line = f"could not read the release: {error}"
        if line != last:
            say(line)
            last = line
        if complete(missing, release) or clock() >= deadline:
            return release, missing
        sleep(max(0.0, min(interval, deadline - clock())))


def run(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def lines_of(text: str) -> list[str]:
    return [line for line in text.splitlines() if line]


def fetch_release(tag: str) -> Release:
    done = subprocess.run(
        ["gh", "release", "view", tag, "--json", "assets,isDraft"],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        if "not found" in done.stderr:
            return Release(exists=False)
        raise RuntimeError(f"gh release view {tag}: {done.stderr.strip()}")
    data = json.loads(done.stdout)
    return Release(
        exists=True,
        draft=data["isDraft"],
        assets=frozenset(a["name"] for a in data["assets"]),
    )


def fetch_run(workflow: str, tag: str) -> Run | None:
    out = run(
        "gh", "run", "list", "--workflow", workflow, "--limit", "30",
        "--json", "databaseId,status,conclusion,event,headBranch,displayTitle",
    )
    return pick_run(json.loads(out), tag)


def changed_files(tag: str, path: str, *extra: str) -> list[str]:
    """Files under `path` changed since the previous `v*` tag, or all
    of them for the first release, as the workflows list them."""
    prev = subprocess.run(
        ["git", "describe", "--tags", "--abbrev=0", "--match", "v*", f"{tag}^"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    if prev:
        return lines_of(run("git", "diff", "--name-only", *extra, prev, tag, "--", path))
    return lines_of(run("git", "ls-tree", "-r", "--name-only", tag, "--", path))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("tag", nargs="?", help="release tag (default: latest v* tag)")
    parser.add_argument("--timeout", type=float, default=1800, help="seconds to wait (default 1800)")
    parser.add_argument("--interval", type=float, default=30, help="seconds between checks (default 30)")
    args = parser.parse_args(argv)

    tag = args.tag or run("git", "describe", "--tags", "--abbrev=0", "--match", "v*").strip()
    known = subprocess.run(["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"], capture_output=True)
    if known.returncode != 0:
        print(f"{tag}: no such tag here (git fetch --tags?)", file=sys.stderr)
        return 2
    metadata = json.loads(run("cargo", "metadata", "--format-version", "1", "--no-deps"))
    talks = changed_files(tag, "talks/")
    talk_dirs = set(lines_of(run("git", "ls-tree", "-d", "--name-only", tag, "talks/")))
    casts = changed_files(tag, "casts/", "--diff-filter=d")
    workflows = {
        w
        for w in (RELEASE, TALKS, CASTS, TRAJECTORY)
        if subprocess.run(["git", "cat-file", "-e", f"{tag}:.github/workflows/{w}"], capture_output=True).returncode == 0
    }
    expected = expected_assets(tag, metadata, talks, talk_dirs, casts, workflows)

    print(f"{tag}: expecting {len(expected)} assets:")
    for a in expected:
        print(f"  {a.name}  ({a.workflow})")
    release, missing = wait_for(expected, lambda: fetch_release(tag), args.timeout, args.interval)
    if complete(missing, release):
        print(f"{tag}: every asset is attached and the release is published")
        return 0

    runs = {w: fetch_run(w, tag) for w in workflows_to_ask(missing, release)}
    print(f"\n{tag} is not complete after {args.timeout:.0f}s. To fix it:")
    for line in fix_commands(tag, missing, release, runs):
        print(f"  {line}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
