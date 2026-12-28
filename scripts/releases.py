#!/usr/bin/env python3
"""Tag the repos whose version in releases.yaml has no tag yet.

    releases.py --check   say what a merge would release, change nothing
    releases.py           release it

A release tags the newest commit of the repo's default branch, and only when
every check on that commit passed. READ_TOKEN reads (any token: the repos are
public), WRITE_TOKEN creates the tags. Standard library only.
"""
import json
import os
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request

ORG = "sharkops-io"
FILE = pathlib.Path(__file__).resolve().parent.parent / "releases.yaml"
VERSION = re.compile(r"(v?)(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
GOOD = {"success", "skipped", "neutral"}
# Published by a GitHub release instead of a bare tag, and only when this
# package.json carries the same version (its RELEASING.md).
NPM = {"shark-ng-table": "projects/shark-ng-table/package.json"}


class Refused(Exception):
    """This repo can't be released now; the message says why."""


def parse(text):
    versions = {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        m = re.fullmatch(r"([A-Za-z0-9_.-]+): (\S+)\s*", line)
        if not m or not VERSION.fullmatch(m[2]):
            raise SystemExit(f"releases.yaml line {n}: expected '<repo>: X.Y.Z', got {line!r}")
        if m[1] in versions:
            raise SystemExit(f"releases.yaml line {n}: {m[1]} is listed twice")
        versions[m[1]] = m[2]
    return versions


def number(version):
    return tuple(int(x) for x in VERSION.fullmatch(version).groups()[1:])


def github(method, path, token, body=None, raw=False):
    req = urllib.request.Request(
        os.environ.get("GITHUB_API_URL", "https://api.github.com") + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise Refused(f"{method} {path}: HTTP {e.code} {e.read().decode(errors='replace')[:300]}") from e


def pages(get, path, key=None):
    out, page = [], 1
    while True:
        got = get(f"{path}?per_page=100&page={page}")
        got = got[key] if key else got
        out += got
        if len(got) < 100:
            return out
        page += 1


def checks(get, repo, sha):
    """(names still running, names that failed) on a commit."""
    runs = pages(get, f"/repos/{ORG}/{repo}/commits/{sha}/check-runs", "check_runs")
    if not runs:
        raise Refused(f"no check has run on {sha[:8]}")
    return ([r["name"] for r in runs if r["status"] != "completed"],
            [r["name"] for r in runs if r["status"] == "completed" and r["conclusion"] not in GOOD])


def plan(get, repo, version):
    """What releasing `version` means, or None when its tag exists."""
    tags = [t["name"] for t in pages(get, f"/repos/{ORG}/{repo}/tags") if VERSION.fullmatch(t["name"])]
    if version in tags:
        newest = max(tags, key=number)
        if number(newest) > number(version):
            print(f"::warning file=releases.yaml::{repo} is at {newest} already, releases.yaml says {version}")
        return None
    last = max(tags, key=number, default=None)
    if last and number(version) <= number(last):
        raise Refused(f"{version} is not newer than {last}")
    if last and version.startswith("v") != last.startswith("v"):
        raise Refused(f"{version} has another form than its last tag {last}")

    branch = get(f"/repos/{ORG}/{repo}")["default_branch"]
    sha = get(f"/repos/{ORG}/{repo}/commits/{branch}")["sha"]
    commits = []
    if last:
        diff = get(f"/repos/{ORG}/{repo}/compare/{last}...{sha}")
        commits = [c["commit"]["message"].splitlines()[0] for c in diff["commits"]]
        if not diff["ahead_by"]:
            raise Refused(f"nothing new on {branch} since {last}")
    if repo in NPM:
        package = get(f"/repos/{ORG}/{repo}/contents/{NPM[repo]}?ref={sha}", raw=True)["version"]
        if package != version:
            raise Refused(f"{NPM[repo]} on {branch} says {package}, not {version}")
    return {"last": last, "sha": sha, "commits": commits}


def tag(post, repo, version, sha):
    if repo in NPM:
        post(f"/repos/{ORG}/{repo}/releases",
             {"tag_name": version, "target_commitish": sha, "name": version, "generate_release_notes": True})
    else:
        post(f"/repos/{ORG}/{repo}/git/refs", {"ref": f"refs/tags/{version}", "sha": sha})


def release(get, post, versions, check, wait=1200, sleep=time.sleep):
    """Release what is missing. Returns (report lines, whether all went well)."""
    report, ok = [], True
    for repo, version in versions.items():
        try:
            todo = plan(get, repo, version)
            if not todo:
                continue
            sha, left = todo["sha"], wait
            running, failed = checks(get, repo, sha)
            while running and not failed and not check and left > 0:
                print(f"{repo}: waiting for {', '.join(running)}", flush=True)
                sleep(30)
                left -= 30
                running, failed = checks(get, repo, sha)
            if failed:
                raise Refused(f"failed on {sha[:8]}: {', '.join(failed)}")
            if running and not check:
                raise Refused(f"still running on {sha[:8]}: {', '.join(running)}")
            if not check:
                tag(post, repo, version, sha)
            report.append(f"### {repo} {version} {'would be released' if check else 'released'}")
            report.append(f"Commit {sha[:8]}, after {todo['last'] or 'no earlier release'}.")
            if running:
                report.append(f"Still running there: {', '.join(running)}. The release waits for them.")
            report += ["", "```text", *todo["commits"], "```", ""]
        except Refused as e:
            ok = False
            print(f"::error file=releases.yaml::{repo} {version}: {e}")
            report += [f"### {repo} {version} refused", str(e), ""]
    return report or ["Nothing to release: every version in releases.yaml has its tag."], ok


def main():
    read, write = os.environ["READ_TOKEN"], os.environ.get("WRITE_TOKEN")
    check = "--check" in sys.argv[1:]
    report, ok = release(lambda path, raw=False: github("GET", path, read, raw=raw),
                         lambda path, body: github("POST", path, write, body),
                         parse(FILE.read_text()), check)
    text = "\n".join(report)
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
