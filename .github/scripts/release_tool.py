#!/usr/bin/env python3
"""Release helper for tag-based releases with feature-level rollback (DEMO).

Used by the GitHub Actions workflows and by scripts/local_demo.sh.

Conventions
  Release tag : vYYYY.M.N         e.g. v2026.12.1   -> edh-prod
  rc tag      : vYYYY.M.N-rc.K    e.g. v2026.12.1-rc.2 -> edh-stage
  Feature     : one squash commit per PR, subject "EDH-123: title (#412)"
  Revert      : subject 'Revert "EDH-123: ..."', body "This reverts commit <sha>."

Sub-commands
  classify <ref> <event>          print kind/environment/tag for GITHUB_OUTPUT
  check-version <version>         validate format and that the tag does not exist
  check-title <title>             PR title must start with a ticket ID or 'Revert "'
  check-base <sha>                last Prod tag must be an ancestor of <sha>
  last-prod-tag [--before TAG]    highest release tag (optionally below TAG's version)
  next-rc <version>               next free rc tag for a version
  find-feature --tag T --ticket X active commits of a feature reachable from T, newest first
  manifest --tag T [...]          release manifest (JSON) with the feature inventory
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys

VERSION_RE = re.compile(r"^(\d{4})\.(1[0-2]|[1-9])\.([1-9]\d*)$")
RELEASE_RE = re.compile(r"^v(\d{4})\.(1[0-2]|[1-9])\.([1-9]\d*)$")
RC_RE = re.compile(r"^v(\d{4})\.(1[0-2]|[1-9])\.([1-9]\d*)-rc\.([1-9]\d*)$")
TICKET_RE = re.compile(r"^([A-Z][A-Z0-9]+-\d+)\b")
TITLE_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+: \S")
PR_RE = re.compile(r"\(#(\d+)\)\s*$")
REVERT_RE = re.compile(r'^Revert "(.+)"')
REAPPLY_RE = re.compile(r'^Reapply "(.+)"')  # git >= 2.43 names a revert-of-revert "Reapply"
REVERTS_COMMIT_RE = re.compile(r"This reverts commit ([0-9a-f]{40})")

ENVIRONMENTS = {"test": "edh-test", "rc": "edh-stage", "release": "edh-prod", "redeploy": "edh-prod"}


class ReleaseError(Exception):
    pass


def git(*args: str, check: bool = True) -> str:
    res = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and res.returncode != 0:
        raise ReleaseError(f"git {' '.join(args)} failed: {res.stderr.strip()}")
    return res.stdout.strip()


def git_ok(*args: str) -> bool:
    return subprocess.run(["git", *args], capture_output=True, text=True).returncode == 0


def version_key(tag: str) -> tuple[int, int, int]:
    m = RELEASE_RE.match(tag) or RC_RE.match(tag)
    if not m:
        raise ReleaseError(f"Not a release or rc tag: {tag}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def release_tags() -> list[str]:
    tags = [t for t in git("tag", "--list", "v*").splitlines() if RELEASE_RE.match(t)]
    return sorted(tags, key=version_key)


def last_prod_tag(before: str | None = None) -> str:
    tags = release_tags()
    if before:
        limit = version_key(before)
        tags = [t for t in tags if version_key(t) < limit]
    return tags[-1] if tags else ""


def tag_commit(tag: str) -> str:
    return git("rev-list", "-n", "1", f"refs/tags/{tag}")


def ticket_of(subject: str) -> str | None:
    m = TICKET_RE.match(subject)
    return m.group(1) if m else None


def read_commits(rev_range: str) -> list[tuple[str, str, str]]:
    raw = git("log", "--reverse", "--format=%H%x1f%s%x1f%b%x1e", rev_range)
    commits = []
    for rec in raw.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, subject, body = (rec.split("\x1f") + ["", ""])[:3]
        commits.append((sha.strip(), subject.strip(), body.strip()))
    return commits


def parse_history(commits: list[tuple[str, str, str]]) -> dict:
    """Build the feature inventory, applying reverts and reverts-of-reverts in order."""
    features: list[dict] = []
    by_sha: dict[str, dict] = {}
    revert_targets: dict[str, list[str]] = {}
    external_reverts: list[dict] = []
    restored: list[dict] = []
    untracked: list[dict] = []

    for sha, subject, body in commits:
        targets = REVERTS_COMMIT_RE.findall(body)
        m = REVERT_RE.match(subject)
        rp = REAPPLY_RE.match(subject)
        if m or rp or targets:
            if not targets and m:  # squash message without body: fall back to ticket
                t = ticket_of(m.group(1))
                targets = [f["commit"] for f in features if f["ticket"] == t and f["status"] == "active"]
            for target in targets:
                if target in by_sha:
                    by_sha[target]["status"] = "reverted"
                    by_sha[target]["revert_commit"] = sha
                elif target in revert_targets:  # revert of a revert: restore the feature
                    for orig in revert_targets[target]:
                        if orig in by_sha:
                            by_sha[orig]["status"] = "active"
                            by_sha[orig].pop("revert_commit", None)
                else:
                    inner = REVERT_RE.match(m.group(1)) if m else rp
                    if inner:  # revert of a revert made in an earlier release: feature restored
                        restored.append({"ticket": ticket_of(inner.group(1)), "commit": sha, "title": subject})
                    else:
                        external_reverts.append({"commit": target, "revert_commit": sha,
                                                 "ticket": ticket_of(m.group(1)) if m else None})
            revert_targets[sha] = targets
            continue
        pr = PR_RE.search(subject)
        entry = {"ticket": ticket_of(subject), "pr": int(pr.group(1)) if pr else None,
                 "commit": sha, "title": subject, "status": "active"}
        if entry["ticket"]:
            features.append(entry)
            by_sha[sha] = entry
        else:
            untracked.append({"commit": sha, "title": subject})
    return {"features": features, "external_reverts": external_reverts, "restored": restored,
            "untracked": untracked}


# ---------------------------------------------------------------- commands
def cmd_classify(a) -> None:
    out: dict[str, str] = {}
    if a.ref == "refs/heads/test" and a.event in ("push", "workflow_dispatch"):
        out = {"kind": "test"}
    elif a.ref.startswith("refs/tags/"):
        tag = a.ref[len("refs/tags/"):]
        if RC_RE.match(tag):
            out = {"kind": "rc", "tag": tag}
        elif RELEASE_RE.match(tag):
            out = {"kind": "redeploy" if a.event == "workflow_dispatch" else "release", "tag": tag}
    if not out:
        raise ReleaseError(f"No deployment is defined for ref '{a.ref}' (event '{a.event}')")
    out["environment"] = ENVIRONMENTS[out["kind"]]
    for k, v in out.items():
        print(f"{k}={v}")


def cmd_check_version(a) -> None:
    if not VERSION_RE.match(a.version):
        raise ReleaseError(f"Invalid version '{a.version}' (expected YYYY.M.N, e.g. 2026.12.1)")
    if git_ok("rev-parse", "-q", "--verify", f"refs/tags/v{a.version}"):
        raise ReleaseError(f"Tag v{a.version} already exists – versions are never reused")
    print(f"version v{a.version} is valid and unused")


def cmd_check_title(a) -> None:
    if TITLE_RE.match(a.title) or a.title.startswith(('Revert "', 'Reapply "')):
        print("PR title OK")
        return
    raise ReleaseError("PR title must start with a ticket ID, e.g. 'EDH-123: add customer contract', "
                       "or be a revert ('Revert \"...\"')")


def cmd_check_base(a) -> None:
    last = last_prod_tag()
    if not last:
        print("No Production tag yet – base check skipped")
        return
    if not git_ok("merge-base", "--is-ancestor", f"refs/tags/{last}", a.sha):
        raise ReleaseError(f"{a.sha[:12]} does not contain the last Production tag {last}. "
                           "Release branches must be cut from the last Prod tag.")
    print(f"OK: contains last Production tag {last}")


def cmd_last_prod_tag(a) -> None:
    print(last_prod_tag(a.before))


def cmd_next_rc(a) -> None:
    if not VERSION_RE.match(a.version):
        raise ReleaseError(f"Invalid version '{a.version}'")
    nums = [int(m.group(4)) for t in git("tag", "--list", f"v{a.version}-rc.*").splitlines()
            if (m := RC_RE.match(t))]
    print(f"v{a.version}-rc.{max(nums, default=0) + 1}")


def cmd_find_feature(a) -> None:
    history = parse_history(read_commits(f"refs/tags/{a.tag}"))
    shas = [f["commit"] for f in history["features"] if f["ticket"] == a.ticket and f["status"] == "active"]
    if not shas:
        raise ReleaseError(f"No active commit for {a.ticket} in {a.tag}")
    for sha in reversed(shas):  # newest first, so reverts apply cleanly
        print(sha)


def cmd_manifest(a) -> None:
    sha = tag_commit(a.tag)
    base = a.base if a.base is not None else last_prod_tag(before=a.tag)
    rev_range = f"refs/tags/{base}..{sha}" if base else sha
    history = parse_history(read_commits(rev_range))
    kind = "release" if RELEASE_RE.match(a.tag) else "rc"
    manifest = {
        "tag": a.tag,
        "kind": kind,
        "version": "{}.{}.{}".format(*version_key(a.tag)),
        "commit_sha": sha,
        "base_tag": base or None,
        "rc_tags_on_commit": sorted(t for t in git("tag", "--points-at", sha).splitlines() if RC_RE.match(t)),
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "features": [{k: f[k] for k in ("ticket", "pr", "commit", "title")}
                     for f in history["features"] if f["status"] == "active"],
        "reverted": [{k: f.get(k) for k in ("ticket", "pr", "commit", "revert_commit", "title")}
                     for f in history["features"] if f["status"] == "reverted"] + history["external_reverts"],
        "restored": history["restored"],
        "untracked_commits": history["untracked"],
    }
    if a.deployment_environment:
        manifest["deployment"] = {"environment": a.deployment_environment,
                                  "status": a.deployment_status, "run_url": a.run_url}
    if a.summary:
        print(f"  tag {manifest['tag']}  commit {sha[:10]}  base {manifest['base_tag']}  "
              f"rc {manifest['rc_tags_on_commit']}")
        print("  new features:", ", ".join(f["ticket"] for f in manifest["features"]) or "-")
        print("  reverted:", ", ".join(str(r["ticket"]) for r in manifest["reverted"]) or "-")
        if manifest["restored"]:
            print("  restored:", ", ".join(str(r["ticket"]) for r in manifest["restored"]))
        return
    text = json.dumps(manifest, indent=2)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    print(text)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("classify"); s.add_argument("ref"); s.add_argument("event"); s.set_defaults(fn=cmd_classify)
    s = sub.add_parser("check-version"); s.add_argument("version"); s.set_defaults(fn=cmd_check_version)
    s = sub.add_parser("check-title"); s.add_argument("title"); s.set_defaults(fn=cmd_check_title)
    s = sub.add_parser("check-base"); s.add_argument("sha"); s.set_defaults(fn=cmd_check_base)
    s = sub.add_parser("last-prod-tag"); s.add_argument("--before"); s.set_defaults(fn=cmd_last_prod_tag)
    s = sub.add_parser("next-rc"); s.add_argument("version"); s.set_defaults(fn=cmd_next_rc)
    s = sub.add_parser("find-feature"); s.add_argument("--tag", required=True)
    s.add_argument("--ticket", required=True); s.set_defaults(fn=cmd_find_feature)
    s = sub.add_parser("manifest"); s.add_argument("--tag", required=True); s.add_argument("--base")
    s.add_argument("--out"); s.add_argument("--deployment-environment"); s.add_argument("--deployment-status")
    s.add_argument("--run-url"); s.add_argument("--summary", action="store_true")
    s.set_defaults(fn=cmd_manifest)
    a = p.parse_args(argv)
    try:
        a.fn(a)
    except ReleaseError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
