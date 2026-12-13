#!/usr/bin/env python3
"""Inventory agent-facing text in a repo and split it into claims to classify.

Writes to --out:
  inventory.md    human-readable table (largest and always-loaded first)
  inventory.json  machine-readable, consumed by audit_transcripts.py and blind.py
  claims.csv      one row per claim, with empty class/evidence/action columns

Token counts are estimates (bytes / 4).
"""
import argparse
import csv
import fnmatch
import json
import os
import re
import subprocess
import sys

# (glob, kind, load mode). Matched against repo-relative POSIX paths.
# 'always'    = injected into every session by the harness
# 'scoped'    = injected when working in that directory (nested AGENTS.md / CLAUDE.md)
# 'on-demand' = only enters context if the agent opens/invokes it
# 'varies'    = depends on per-file metadata (resolved below)
PATTERNS = [
    ("AGENTS.md", "root-instructions", "always"),
    ("CLAUDE.md", "root-instructions", "always"),
    ("CLAUDE.local.md", "root-instructions", "always"),
    (".claude/CLAUDE.md", "root-instructions", "always"),
    ("GEMINI.md", "root-instructions", "always"),
    (".cursorrules", "root-instructions", "always"),
    (".windsurfrules", "root-instructions", "always"),
    (".clinerules", "root-instructions", "always"),
    (".github/copilot-instructions.md", "root-instructions", "always"),
    ("**/AGENTS.md", "nested-instructions", "scoped"),
    ("**/CLAUDE.md", "nested-instructions", "scoped"),
    (".cursor/rules/**", "cursor-rule", "varies"),
    (".github/instructions/**", "copilot-instructions", "scoped"),
    (".clinerules/**", "cline-rule", "always"),
    (".windsurf/rules/**", "windsurf-rule", "varies"),
    ("**/SKILL.md", "skill", "varies"),
    (".claude/commands/**", "command", "on-demand"),
    (".claude/agents/**", "subagent", "on-demand"),
    ("ARCHITECTURE.md", "doc", "on-demand"),
    ("CONTRIBUTING.md", "doc", "on-demand"),
    ("**/ARCHITECTURE.md", "doc", "on-demand"),
    ("**/*SPEC*.md", "doc", "on-demand"),
    ("**/*DESIGN*.md", "doc", "on-demand"),
    ("docs/**/*.md", "doc", "on-demand"),
    ("doc/**/*.md", "doc", "on-demand"),
    ("**/adr/**/*.md", "doc", "on-demand"),
    ("**/adrs/**/*.md", "doc", "on-demand"),
    ("**/decisions/**/*.md", "doc", "on-demand"),
]

TEXT_EXT = {".md", ".mdc", ".txt", ""}
SKIP_DIRS = {".git", "node_modules", "vendor", ".venv", "venv", "dist", "build", "target", "__pycache__"}


def glob_match(path, pattern):
    """fnmatch where '**/' may match zero directories."""
    if fnmatch.fnmatch(path, pattern):
        return True
    if pattern.startswith("**/") and glob_match(path, pattern[3:]):
        return True
    if "/**/" in pattern and glob_match(path, pattern.replace("/**/", "/", 1)):
        return True
    return False


def list_files(repo):
    try:
        out = subprocess.run(
            ["git", "-C", repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            check=True, capture_output=True,
        ).stdout.decode("utf-8", "replace")
        return sorted(p for p in out.split("\0") if p)
    except (subprocess.CalledProcessError, FileNotFoundError):
        files = []
        for root, dirs, names in os.walk(repo):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for n in names:
                files.append(os.path.relpath(os.path.join(root, n), repo).replace(os.sep, "/"))
        return sorted(files)


def read_text(path):
    with open(path, "rb") as f:
        data = f.read()
    return data, data.decode("utf-8", "replace")


def frontmatter(text):
    if not text.startswith("---"):
        return {}, text, 0
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text, 0
    raw = text[3:end]
    meta = {}
    for line in raw.splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2).strip().strip("\"'")
    body_start = end + len("\n---")
    skipped_lines = text[:body_start].count("\n") + 1
    return meta, text[body_start:].lstrip("\n"), skipped_lines


def resolve_load(kind, mode, meta, text_bytes, body_bytes):
    """Return (load_mode, always_loaded_bytes)."""
    if kind == "skill":
        # name + description are always in context; body loads on invocation.
        desc = (meta.get("name", "") + meta.get("description", "")).encode()
        return "on-demand (desc always)", len(desc)
    if mode == "varies":
        if meta.get("alwaysApply", "").lower() == "true" or meta.get("trigger", "") == "always_on":
            return "always", text_bytes
        if meta.get("globs") or meta.get("trigger") == "glob":
            return "scoped", 0
        return "on-demand", 0
    return mode, text_bytes if mode == "always" else 0


def split_claims(body, line_offset):
    """Yield (line_no, heading, text) for bullets, numbered items and paragraphs. Skips code fences."""
    heading = ""
    in_fence = False
    buf, buf_line = [], 0

    def flush():
        nonlocal buf
        if buf:
            text = " ".join(s.strip() for s in buf).strip()
            if len(text) > 2:
                yield (buf_line, heading, text)
        buf = []

    for i, line in enumerate(body.splitlines(), start=1 + line_offset):
        s = line.rstrip()
        if s.lstrip().startswith(("```", "~~~")):
            yield from flush()
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if re.match(r"^\s{0,3}#{1,6}\s", s):
            yield from flush()
            heading = s.lstrip("# ").strip()
            continue
        if not s.strip() or re.match(r"^\s*(-{3,}|\|[-:| ]+\|)\s*$", s):
            yield from flush()
            continue
        if re.match(r"^\s*([-*+]|\d+[.)])\s+", s):
            yield from flush()
            buf, buf_line = [re.sub(r"^\s*([-*+]|\d+[.)])\s+", "", s)], i
            continue
        if not buf:
            buf_line = i
        buf.append(s)
    yield from flush()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo", help="path to the repository")
    ap.add_argument("--out", required=True, help="output directory (keep it OUTSIDE the repo)")
    ap.add_argument("--include", action="append", default=[], help="extra glob of agent-facing docs (repeatable)")
    ap.add_argument("--exclude", action="append", default=[], help="glob to skip (repeatable)")
    args = ap.parse_args()

    repo = os.path.abspath(args.repo)
    out = os.path.abspath(args.out)
    if out == repo or out.startswith(repo + os.sep):
        print("warning: --out is inside the repo; ablation agents will be able to read it", file=sys.stderr)
    os.makedirs(out, exist_ok=True)

    patterns = PATTERNS + [(g, "doc", "on-demand") for g in args.include]
    entries, claims = [], []
    for rel in list_files(repo):
        if any(glob_match(rel, g) for g in args.exclude):
            continue
        if os.path.splitext(rel)[1].lower() not in TEXT_EXT:
            continue
        hit = next(((k, m) for g, k, m in patterns if glob_match(rel, g)), None)
        if not hit:
            continue
        kind, mode = hit
        full = os.path.join(repo, rel)
        if not os.path.isfile(full):
            continue
        data, text = read_text(full)
        meta, body, off = frontmatter(text)
        load, always_bytes = resolve_load(kind, mode, meta, len(data), len(body.encode()))
        file_claims = list(split_claims(body, off))
        entries.append({
            "path": rel, "kind": kind, "load": load, "bytes": len(data),
            "est_tokens": len(data) // 4, "always_bytes": always_bytes,
            "lines": text.count("\n") + 1, "claims": len(file_claims),
        })
        for n, (line, heading, ctext) in enumerate(file_claims, start=1):
            claims.append({
                "id": f"{rel}#{n}", "file": rel, "line": line, "heading": heading,
                "text": ctext, "class": "", "evidence": "", "action": "",
            })

    entries.sort(key=lambda e: (-e["always_bytes"], -e["bytes"]))
    total = sum(e["bytes"] for e in entries)
    always = sum(e["always_bytes"] for e in entries)

    with open(os.path.join(out, "inventory.json"), "w") as f:
        json.dump({"repo": repo, "files": entries, "total_bytes": total, "always_bytes": always}, f, indent=2)

    with open(os.path.join(out, "claims.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "file", "line", "heading", "text", "class", "evidence", "action"])
        w.writeheader()
        w.writerows(claims)

    with open(os.path.join(out, "inventory.md"), "w") as f:
        f.write(f"# Agent-facing text inventory\n\nRepo: `{repo}`\n\n")
        f.write(f"- Files: {len(entries)}\n- Total: {total:,} bytes (~{total // 4:,} tokens)\n")
        f.write(f"- Always loaded every session: {always:,} bytes (~{always // 4:,} tokens)\n")
        f.write(f"- Claims to classify: {len(claims)}\n\n")
        f.write("| Path | Kind | Load | Bytes | ~Tokens | Always-loaded bytes | Claims |\n|---|---|---|---:|---:|---:|---:|\n")
        for e in entries:
            f.write(f"| `{e['path']}` | {e['kind']} | {e['load']} | {e['bytes']:,} | {e['est_tokens']:,} | {e['always_bytes']:,} | {e['claims']} |\n")

    print(f"{len(entries)} files, {total:,} bytes ({always:,} always-loaded), {len(claims)} claims -> {out}")


if __name__ == "__main__":
    main()
