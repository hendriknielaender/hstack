#!/usr/bin/env python3
"""Package each run's changes and build artifacts into anonymized bundles for blind grading.

Expects <runs>/<task>/<condition>/<rep>/repo/ : the agent's final working tree, copied from a
condition snapshot that is still untouched at <snapshots>/<task>/<condition>/ or
<snapshots>/<condition>/. Each bundle's diff.patch is a unified diff from that snapshot to the
run's tree (git apply / patch -p1 compatible). Binary changes are listed but not embedded; pass
them with --artifact if graders need them. Nothing in the runs or snapshots is modified, and git
is not needed.

For each run, writes <out>/<bundle-id>/diff.patch (+ artifacts/) and records the mapping in --key,
which should live in a separate directory you do not open until all scores are recorded.

Removed or scrubbed from bundles:
  - .git/ and dependency/cache directories (node_modules, .venv, __pycache__, ...)
  - changes to agent-facing text files (from inventory.json) and --exclude globs
  - hex strings of 7-40 chars (commit SHAs) -> <sha>
  - every --scrub term, matched as a whole word -> <redacted>
  - absolute paths of the run directory -> <run>
"""
import argparse
import difflib
import filecmp
import fnmatch
import glob
import json
import os
import random
import re
import shutil

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
             ".mypy_cache", ".ruff_cache", ".tox"}
ANY_DIRS = "**/"


def glob_match(path, pattern):
    """fnmatch where '**/' may match zero directories."""
    if fnmatch.fnmatch(path, pattern):
        return True
    if pattern.startswith(ANY_DIRS) and glob_match(path, pattern[len(ANY_DIRS):]):
        return True
    if "/**/" in pattern and glob_match(path, pattern.replace("/**/", "/", 1)):
        return True
    return False


def tree_files(root):
    """Map repo-relative POSIX path -> absolute path for every regular file under root."""
    found = {}
    for d, dirs, names in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
        for n in names:
            full = os.path.join(d, n)
            if os.path.isfile(full):
                found[os.path.relpath(full, root).replace(os.sep, "/")] = full
    return found


def read_lines(path):
    """Lines of a text file (empty for a missing side), or None if the file is binary."""
    if path is None:
        return []
    with open(path, "rb") as f:
        data = f.read()
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError:
        return None


def file_diff(rel, old, new):
    a_name = f"a/{rel}" if old else "/dev/null"
    b_name = f"b/{rel}" if new else "/dev/null"
    out = [f"diff --git a/{rel} b/{rel}\n"]
    if not old:
        out.append("new file mode 100644\n")
    elif not new:
        out.append("deleted file mode 100644\n")
    a, b = read_lines(old), read_lines(new)
    if a is None or b is None:
        out.append(f"Binary files {a_name} and {b_name} differ\n")
        return "".join(out)
    for line in difflib.unified_diff(a, b, a_name, b_name):
        out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


def run_diff(snapshot, repo, excludes):
    old, new = tree_files(snapshot), tree_files(repo)
    parts = []
    for rel in sorted(set(old) | set(new)):
        if any(glob_match(rel, g) for g in excludes):
            continue
        a, b = old.get(rel), new.get(rel)
        if a and b and filecmp.cmp(a, b, shallow=False):
            continue
        parts.append(file_diff(rel, a, b))
    return "".join(parts)


def find_snapshot(snapshots, parts):
    """<snapshots>/<task>/<condition> if it exists, else <snapshots>/<condition>."""
    candidates = [os.path.join(snapshots, *parts[:-1]), os.path.join(snapshots, parts[-2])]
    for c in candidates:
        if os.path.isdir(c):
            return c
    raise SystemExit(f"no snapshot for run {'/'.join(parts)}: looked for {' and '.join(candidates)}")


def scrub(text, terms, run_dir):
    text = text.replace(os.path.abspath(run_dir), "<run>")
    text = re.sub(r"(?<![0-9A-Za-z])[0-9a-f]{7,40}(?![0-9A-Za-z])", "<sha>", text)
    for t in sorted(terms, key=len, reverse=True):
        if t:
            text = re.sub(r"(?<!\w)" + re.escape(t) + r"(?!\w)", "<redacted>", text)
    return text


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", required=True, help="runs root (<task>/<condition>/<rep>/repo)")
    ap.add_argument("--snapshots", required=True,
                    help="untouched condition snapshots (<task>/<condition>/ or <condition>/)")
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
    if not os.path.isdir(args.snapshots):
        raise SystemExit(f"--snapshots {args.snapshots} is not a directory")

    with open(args.inventory) as f:
        excludes = [e["path"] for e in json.load(f)["files"]] + args.exclude

    repos = sorted(p for p in glob.glob(os.path.join(args.runs, "**", "repo"), recursive=True) if os.path.isdir(p))
    if not repos:
        raise SystemExit(f"no run repos found under {args.runs}")
    random.Random(args.seed).shuffle(repos)

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.key)), exist_ok=True)
    key = {}
    for n, repo in enumerate(repos, start=1):
        run_dir = os.path.dirname(repo)
        parts = os.path.relpath(run_dir, args.runs).split(os.sep)
        if len(parts) < 2:
            raise SystemExit(f"run {run_dir} is not laid out as <condition>/<rep>/repo")
        snapshot = find_snapshot(args.snapshots, parts)
        bid = f"bundle-{n:03d}"
        bdir = os.path.join(args.out, bid)
        os.makedirs(bdir)
        with open(os.path.join(bdir, "diff.patch"), "w") as f:
            f.write(scrub(run_diff(snapshot, repo, excludes), args.scrub, run_dir))
        copied = 0
        for g in args.artifact:
            for src in glob.glob(os.path.join(repo, g), recursive=True):
                rel = os.path.relpath(src, repo)
                if os.path.isfile(src) and not any(fnmatch.fnmatch(rel, x) for x in excludes):
                    dst = os.path.join(bdir, "artifacts", rel)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                    copied += 1
        key[bid] = {"run": "/".join(parts), "task": parts[0] if parts[:-2] else None,
                    "condition": parts[-2], "rep": parts[-1], "artifacts": copied}

    with open(args.key, "w") as f:
        json.dump(key, f, indent=2, sort_keys=True)
    print(f"{len(key)} bundles -> {args.out}; key sealed at {args.key} (do not open until scores are recorded)")


if __name__ == "__main__":
    main()
