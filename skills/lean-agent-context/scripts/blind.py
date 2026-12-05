#!/usr/bin/env python3
"""Package each run's diff and build artifacts into anonymized bundles for blind grading.

Expects <runs>/<task>/<condition>/<rep>/repo/ : a git repo whose root commit is the condition snapshot
and whose working tree is the agent's final state. The run's own index is never modified.

For each run, writes <out>/<random-id>/diff.patch (+ artifacts/) and records the mapping in --key,
which should live in a separate directory you do not open until all scores are recorded.

Removed or scrubbed from bundles:
  - changes to agent-facing text files (from inventory.json) and --exclude globs
  - hex strings of 7-40 chars (commit SHAs) -> <sha>
  - every --scrub term (whole-word for short terms) -> <redacted>
  - absolute paths of the run directory -> <run>
"""
import argparse
import fnmatch
import glob
import json
import os
import random
import re
import secrets
import shutil
import subprocess
import tempfile


def git(repo, *a, env=None):
    return subprocess.run(["git", "-C", repo, *a], check=True, capture_output=True, env=env).stdout.decode("utf-8", "replace")


def run_diff(repo, excludes):
    root = git(repo, "rev-list", "--max-parents=0", "HEAD").split()[0]
    with tempfile.TemporaryDirectory() as td:
        env = dict(os.environ, GIT_INDEX_FILE=os.path.join(td, "index"))
        git(repo, "read-tree", root, env=env)
        git(repo, "add", "-A", env=env)
        pathspec = ["--", "."] + [f":(exclude,glob){g}" for g in excludes]
        return git(repo, "diff", "--cached", "--binary", root, *pathspec, env=env)


def scrub(text, terms, run_dir):
    text = text.replace(os.path.abspath(run_dir), "<run>")
    text = re.sub(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])", "<sha>", text)
    for t in sorted(terms, key=len, reverse=True):
        if not t:
            continue
        pat = r"\b" + re.escape(t) + r"\b" if len(t) <= 3 else re.escape(t)
        text = re.sub(pat, "<redacted>", text)
    return text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", required=True, help="runs root (<task>/<condition>/<rep>/repo)")
    ap.add_argument("--inventory", required=True, help="inventory.json; its files are excluded from diffs")
    ap.add_argument("--out", required=True, help="directory for anonymized bundles")
    ap.add_argument("--key", required=True, help="where to write the sealed id->run mapping (keep separate from --out)")
    ap.add_argument("--scrub", action="append", default=[], help="term to redact: condition names, branch names (repeatable)")
    ap.add_argument("--exclude", action="append", default=[], help="extra glob to drop from diffs, e.g. agent notes (repeatable)")
    ap.add_argument("--artifact", action="append", default=[], help="glob of build outputs to include, relative to repo (repeatable)")
    ap.add_argument("--seed", type=int, default=None, help="shuffle seed (default: random)")
    args = ap.parse_args()

    if os.path.abspath(os.path.dirname(args.key)).startswith(os.path.abspath(args.out)):
        raise SystemExit("--key must not be inside --out, or the judge could see it")

    with open(args.inventory) as f:
        excludes = [e["path"] for e in json.load(f)["files"]] + args.exclude

    repos = sorted(p for p in glob.glob(os.path.join(args.runs, "**", "repo"), recursive=True)
                   if os.path.isdir(os.path.join(p, ".git")))
    if not repos:
        raise SystemExit(f"no run repos found under {args.runs}")
    random.Random(args.seed).shuffle(repos)

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.key)), exist_ok=True)
    key = {}
    for repo in repos:
        run_dir = os.path.dirname(repo)
        bid = secrets.token_hex(4)
        while bid in key:
            bid = secrets.token_hex(4)
        bdir = os.path.join(args.out, bid)
        os.makedirs(bdir)
        with open(os.path.join(bdir, "diff.patch"), "w") as f:
            f.write(scrub(run_diff(repo, excludes), args.scrub, run_dir))
        copied = 0
        for g in args.artifact:
            for src in glob.glob(os.path.join(repo, g), recursive=True):
                rel = os.path.relpath(src, repo)
                if os.path.isfile(src) and not any(fnmatch.fnmatch(rel, x) for x in excludes):
                    dst = os.path.join(bdir, "artifacts", rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                    copied += 1
        parts = os.path.relpath(run_dir, args.runs).split(os.sep)
        key[bid] = {"run": os.path.relpath(run_dir, args.runs),
                    "task": parts[0] if len(parts) > 2 else None,
                    "condition": parts[-2] if len(parts) >= 2 else None,
                    "rep": parts[-1], "artifacts": copied}

    with open(args.key, "w") as f:
        json.dump(key, f, indent=2, sort_keys=True)
    print(f"{len(key)} bundles -> {args.out}; key sealed at {args.key} (do not open until scores are recorded)")


if __name__ == "__main__":
    main()
