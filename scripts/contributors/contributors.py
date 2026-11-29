# SPDX-License-Identifier: Apache-2.0 OR MIT
"""List the people whose work a release carries, for its tag message.

Since a tag (by default the latest `v*` tag) up to a ref (HEAD), it
lists:

- the authors of the commits, by GitHub login, with the pull request
  each commit came in (or the commit, for one pushed without);
- the people who filed the issues those commits close (`Fixes #N`,
  `Resolves #N`).

The repository's owner and bots are left out. One entry per person:
an issue its reporter closed with their own pull request is credited
as that pull request, not again as a report. Anyone with no commit and
no closed issue before the tag is marked as a first contribution, and
someone whose earlier work was only reports, on a first commit, as a
first code contribution.

GitHub is asked through `gh`, in GraphQL queries of up to 50 commits,
issues or contributors each.

Usage: contributors.py [--since TAG] [--until REF]
"""

import argparse
import json
import re
import subprocess
import sys
import textwrap
from dataclasses import dataclass, field

BATCH = 50
CLOSES = re.compile(r"\b(?:Fixes|Resolves):?\s+#(\d+)", re.IGNORECASE)


@dataclass
class Commit:
    sha: str
    name: str
    email: str
    message: str


@dataclass
class Person:
    """One contributor: a GitHub login, or a commit author GitHub does
    not map to one, by name."""

    key: str
    name: str
    login: str | None = None
    code: list[str] = field(default_factory=list)
    reports: list[int] = field(default_factory=list)
    first: str | None = None


def parse_log(text: str) -> list[Commit]:
    """Commits from `git log --format=%H%x1f%an%x1f%ae%x1f%B%x1e`."""
    commits = []
    for record in text.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, name, email, message = record.split("\x1f", 3)
        commits.append(Commit(sha, name, email, message))
    return commits


def closed_issues(message: str) -> list[int]:
    """The issues a commit message closes, in order, each once."""
    seen = []
    for n in CLOSES.findall(message):
        if int(n) not in seen:
            seen.append(int(n))
    return seen


def is_bot(login: str | None, email: str) -> bool:
    return (login or "").endswith("[bot]") or "[bot]" in email


def credits(
    commits: list[Commit],
    commit_info: dict[str, dict],
    issue_info: dict[int, dict],
    maintainer: str,
    maintainer_name: str | None = None,
) -> list[Person]:
    """Who contributed what, from the commits and what GitHub said about
    them: `commit_info[sha]` has `login`, `name` and `pr` (number or
    None), `issue_info[n]` the reporter's `login` and `name`, or is
    missing for a pull request number. `maintainer_name` is the git
    author name of the person running this (`git config user.name`),
    for commits GitHub does not link to an account."""
    people: dict[str, Person] = {}
    # Issues closed by a pull request of their own reporter count as
    # that pull request only, whoever else's commits also close them.
    closed_by: dict[int, set[str]] = {}

    def person(login: str | None, name: str, email: str) -> Person:
        key = login.lower() if login else f"email:{email.lower()}"
        if key not in people:
            people[key] = Person(key=key, name=name, login=login)
        elif not people[key].name and name:
            people[key].name = name
        return people[key]

    # A commit from an address GitHub does not link to the maintainer's
    # account is still theirs when it carries the name their linked
    # commits do.
    maintainer_names = {
        c.name
        for c in commits
        if (commit_info.get(c.sha, {}).get("login") or "").lower() == maintainer.lower()
    } | ({maintainer_name} if maintainer_name else set())
    for c in commits:
        info = commit_info.get(c.sha, {})
        login = info.get("login")
        for n in closed_issues(c.message):
            closed_by.setdefault(n, set()).add((login or "").lower())
        if is_bot(login, c.email) or (login or "").lower() == maintainer.lower():
            continue
        if login is None and c.name in maintainer_names:
            continue
        p = person(login, info.get("name") or c.name, c.email)
        ref = f"#{info['pr']}" if info.get("pr") else c.sha[:8]
        if ref not in p.code:
            p.code.append(ref)

    for n, closers in closed_by.items():
        issue = issue_info.get(n)
        if not issue or not issue.get("login"):
            continue
        login = issue["login"]
        if login.lower() == maintainer.lower() or is_bot(login, ""):
            continue
        if login.lower() in closers:
            continue
        p = person(login, issue.get("name") or login, "")
        if n not in p.reports:
            p.reports.append(n)

    return sorted(people.values(), key=lambda p: (p.name or p.login or p.key).lower())


def landed_in(prs: list[dict], base: str) -> int | None:
    """The pull request a commit landed in: the merged one into `base`,
    else any merged one; an open pull request that only contains the
    commit (a fork's branch started from it) is not where it came from."""
    merged = [p for p in prs if p.get("merged")]
    into_base = [p for p in merged if p.get("baseRefName") == base]
    pick = into_base or merged
    return pick[0]["number"] if pick else None


def mark_first(people: list[Person], earlier: dict[str, tuple[bool, bool]]) -> None:
    """Mark first contributions, `earlier[key]` saying whether the person
    had (commits, issues) before the range. Someone with no entry there,
    a commit author GitHub links to no account, is not marked, as their
    earlier work could not be looked up."""
    for p in people:
        if p.key not in earlier:
            continue
        had_code, had_reports = earlier[p.key]
        if not had_code and not had_reports:
            p.first = "first contribution"
        elif not had_code and p.code:
            p.first = "first code contribution"


def render(people: list[Person]) -> str:
    """The tag message's `Contributors:` block, plain text wrapped at 72
    columns; empty when nobody but the maintainer contributed."""
    if not people:
        return ""
    lines = ["Contributors:"]
    for p in people:
        who = p.name or p.login or p.key
        if p.login and p.login.lower() != who.lower():
            who = f"{who} ({p.login})"
        parts = []
        if p.code:
            parts.append("code in " + ", ".join(p.code))
        if p.reports:
            parts.append("reported " + ", ".join(f"#{n}" for n in sorted(p.reports)))
        text = f"{who}: {'; '.join(parts)}"
        if p.first:
            text += f" ({p.first})"
        lines.extend(
            textwrap.wrap(text, width=72, initial_indent="- ", subsequent_indent="  ")
        )
    return "\n".join(lines) + "\n"


# ---- GitHub and git, through their CLIs ----


def run(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def graphql(query: str) -> dict:
    """The query's data. `gh` exits non-zero when part of a query fails,
    such as a number that is no issue, yet prints the rest: each error is
    reported and the rest used."""
    done = subprocess.run(
        ["gh", "api", "graphql", "-f", f"query={query}"], capture_output=True, text=True
    )
    try:
        body = json.loads(done.stdout)
    except json.JSONDecodeError:
        sys.exit(f"gh api graphql failed: {done.stderr.strip()}")
    for e in body.get("errors") or []:
        print(f"warning: {e.get('message')}", file=sys.stderr)
    if not body.get("data"):
        sys.exit(f"gh api graphql failed: {done.stderr.strip()}")
    return body["data"]


def repo() -> tuple[str, str, str]:
    """The repository's owner, name and default branch."""
    owner, name, base = run(
        "gh",
        "repo",
        "view",
        "--json",
        "owner,name,defaultBranchRef",
        "-q",
        '.owner.login + " " + .name + " " + .defaultBranchRef.name',
    ).split()
    return owner, name, base


def fetch_commits(owner: str, name: str, base: str, shas: list[str]) -> dict[str, dict]:
    out = {}
    for i in range(0, len(shas), BATCH):
        batch = shas[i : i + BATCH]
        fields = "\n".join(
            f'c{j}: object(oid: "{sha}") {{ ... on Commit {{ oid '
            "author { user { login name } } "
            "associatedPullRequests(first: 5) { nodes { number merged baseRefName } } } }"
            for j, sha in enumerate(batch)
        )
        data = graphql(f'{{ repository(owner: "{owner}", name: "{name}") {{ {fields} }} }}')
        for node in data["repository"].values():
            if not node:
                continue
            user = (node.get("author") or {}).get("user") or {}
            out[node["oid"]] = {
                "login": user.get("login"),
                "name": user.get("name"),
                "pr": landed_in(node["associatedPullRequests"]["nodes"], base),
            }
    return out


def fetch_issues(owner: str, name: str, numbers: list[int]) -> dict[int, dict]:
    out = {}
    for i in range(0, len(numbers), BATCH):
        batch = numbers[i : i + BATCH]
        fields = "\n".join(
            f"i{j}: issueOrPullRequest(number: {n}) {{ ... on Issue {{ number "
            "author { login ... on User { name } } } }"
            for j, n in enumerate(batch)
        )
        data = graphql(f'{{ repository(owner: "{owner}", name: "{name}") {{ {fields} }} }}')
        for node in data["repository"].values():
            if node and node.get("number"):
                author = node.get("author") or {}
                out[node["number"]] = {"login": author.get("login"), "name": author.get("name")}
    return out


def earlier_work(
    owner: str, name: str, base: str, logins: list[str], before: str
) -> dict[str, tuple[bool, bool]]:
    """For each login, whether it had commits on `base`, and issues closed,
    up to the time `before` (the previous tag's), inclusive."""
    out = {}
    for i in range(0, len(logins), BATCH):
        batch = logins[i : i + BATCH]
        users = graphql(
            "{ "
            + " ".join(f'u{j}: user(login: "{login}") {{ id }}' for j, login in enumerate(batch))
            + " }"
        )
        ids = {login: (users.get(f"u{j}") or {}).get("id") for j, login in enumerate(batch)}
        history = " ".join(
            f'h{j}: history(first: 0, until: "{before}", author: {{id: "{ids[login]}"}}) '
            "{ totalCount }"
            for j, login in enumerate(batch)
            if ids[login]
        )
        searches = " ".join(
            f's{j}: search(type: ISSUE, first: 0, query: "repo:{owner}/{name} '
            f'author:{login} is:issue is:closed closed:<={before}") {{ issueCount }}'
            for j, login in enumerate(batch)
        )
        data = graphql(
            f'{{ repository(owner: "{owner}", name: "{name}") {{ '
            f'ref(qualifiedName: "refs/heads/{base}") {{ target {{ ... on Commit {{ {history} }} }} }} }} '
            f"{searches} }}"
        )
        target = ((data.get("repository") or {}).get("ref") or {}).get("target") or {}
        for j, login in enumerate(batch):
            commits = (target.get(f"h{j}") or {}).get("totalCount", 0)
            issues = (data.get(f"s{j}") or {}).get("issueCount", 0)
            out[login.lower()] = (commits > 0, issues > 0)
    return out


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", help="the previous tag (default: the latest v* tag)")
    ap.add_argument("--until", default="HEAD", help="the ref to list up to (default: HEAD)")
    args = ap.parse_args(argv)
    # The previous tag, not the one on the release itself when it is
    # already tagged.
    since = args.since or run(
        "git", "describe", "--tags", "--abbrev=0", "--match", "v*", f"{args.until}^"
    ).strip()
    log = run("git", "log", "--format=%H%x1f%an%x1f%ae%x1f%B%x1e", f"{since}..{args.until}")
    commits = parse_log(log)
    owner, name, base = repo()
    print(f"Reading {len(commits)} commits since {since} from GitHub...", file=sys.stderr)
    commit_info = fetch_commits(owner, name, base, [c.sha for c in commits])
    numbers = sorted({n for c in commits for n in closed_issues(c.message)})
    issue_info = fetch_issues(owner, name, numbers)
    me = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True).stdout.strip()
    people = credits(commits, commit_info, issue_info, owner, me or None)
    logins = [p.login for p in people if p.login]
    if logins:
        print(f"Reading what {len(logins)} contributor(s) did before {since}...", file=sys.stderr)
        before = run("git", "log", "-1", "--format=%cI", since).strip()
        mark_first(people, earlier_work(owner, name, base, logins, before))
    sys.stdout.write(render(people) or "No contributors besides the maintainer.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
