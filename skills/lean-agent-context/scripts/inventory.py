#!/usr/bin/env python3
"""Inventory agent-facing text in a repo and split it into claims to classify.

Writes to --out:
  inventory.md    human-readable table (largest and always-loaded first)
  inventory.json  machine-readable, consumed by audit_transcripts.py and blind.py
  claims.csv      one row per claim, with empty class/evidence/action columns

Token counts are estimates (bytes / --bytes-per-token, default 4).
Files are found by walking the tree (no git needed). Dependency and build directories and paths
matched by .gitignore files are skipped, except root instruction files such as CLAUDE.local.md:
harnesses load those whether or not git tracks them.
"""
import argparse
import csv
import fnmatch
import json
import os
import re
import sys
from collections import defaultdict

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

# Which tools load a file, by first matching glob. Anything else is read by any tool on request.
TOOLS = [
    ("**/AGENTS.md", "AGENTS.md readers (Codex, OpenCode, Cursor, Copilot, ...)"),
    ("**/CLAUDE.md", "Claude Code"),
    ("CLAUDE.local.md", "Claude Code"),
    (".claude/**", "Claude Code"),
    ("GEMINI.md", "Gemini CLI"),
    (".cursorrules", "Cursor"),
    (".cursor/**", "Cursor"),
    (".windsurfrules", "Windsurf"),
    (".windsurf/**", "Windsurf"),
    (".clinerules", "Cline"),
    (".clinerules/**", "Cline"),
    (".github/copilot-instructions.md", "Copilot"),
    (".github/instructions/**", "Copilot"),
    ("**/SKILL.md", "skill-capable tools"),
]
ANY_TOOL = "any tool, on request"

TEXT_EXT = {".md", ".mdc", ".txt", ""}
SKIP_DIRS = {".git", "node_modules", "vendor", ".venv", "venv", "dist", "build", "target", "__pycache__",
             ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".next"}
ANY_DIRS = "**/"
FENCE = "---"


def glob_match(path, pattern):
    """fnmatch where '**/' may match zero directories."""
    if fnmatch.fnmatch(path, pattern):
        return True
    if pattern.startswith(ANY_DIRS) and glob_match(path, pattern[len(ANY_DIRS):]):
        return True
    if "/**/" in pattern and glob_match(path, pattern.replace("/**/", "/", 1)):
        return True
    return False


def read_gitignore(path, base):
    """Rules (negate, dir_only, anchored, pattern, base) from one .gitignore; base is its repo-relative dir."""
    rules = []
    if not os.path.isfile(path):
        return rules
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            negate = line.startswith("!")
            line = line.lstrip("!")
            dir_only = line.endswith("/")
            line = line.rstrip("/")
            anchored = "/" in line
            rules.append((negate, dir_only, anchored, line.lstrip("/"), base))
    return rules


def gitignored(rel, is_dir, rules):
    """Last matching rule wins, as in git (simplified: no escapes, no re-including below an ignored dir)."""
    ignored = False
    for negate, dir_only, anchored, pattern, base in rules:
        if dir_only and not is_dir:
            continue
        sub = rel[len(base) + 1:] if base else rel
        if base and not rel.startswith(base + "/"):
            continue
        target = sub if anchored else sub.rsplit("/", 1)[-1]
        if glob_match(target, pattern):
            ignored = not negate
    return ignored


def list_files(repo):
    files, rules_of = [], {}
    root_files = {g for g, kind, _ in PATTERNS if kind == "root-instructions"}
    for root, dirs, names in os.walk(repo):
        rel_root = os.path.relpath(root, repo).replace(os.sep, "/")
        rel_root = "" if rel_root == "." else rel_root
        parent = rel_root.rsplit("/", 1)[0] if "/" in rel_root else ""
        rules = rules_of.get(parent, []) if rel_root else []
        rules = rules + read_gitignore(os.path.join(root, ".gitignore"), rel_root)
        rules_of[rel_root] = rules
        join = (lambda n: f"{rel_root}/{n}") if rel_root else (lambda n: n)
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not gitignored(join(d), True, rules)]
        files.extend(join(n) for n in names if join(n) in root_files or not gitignored(join(n), False, rules))
    return sorted(files)


def read_text(path):
    with open(path, "rb") as f:
        data = f.read()
    return data, data.decode("utf-8", "replace")


def frontmatter(text):
    if not text.startswith(FENCE):
        return {}, text, 0
    end = text.find("\n" + FENCE, len(FENCE))
    if end == -1:
        return {}, text, 0
    raw = text[len(FENCE):end]
    meta = {}
    for line in raw.splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2).strip().strip("\"'")
    body_start = end + len("\n" + FENCE)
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
    ap.add_argument("--bytes-per-token", type=float, default="4", help="bytes per estimated token (default 4)")
    args = ap.parse_args()
    if not os.path.isdir(args.repo):
        raise SystemExit(f"{args.repo} is not a directory")
    if args.bytes_per_token <= 0:
        raise SystemExit("--bytes-per-token must be positive")
    bpt = args.bytes_per_token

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
        tools = next((t for g, t in TOOLS if glob_match(rel, g)), ANY_TOOL)
        entries.append({
            "path": rel, "kind": kind, "load": load, "tools": tools, "bytes": len(data),
            "est_tokens": int(len(data) / bpt), "always_bytes": always_bytes,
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
    by_tool = defaultdict(int)
    for e in entries:
        if e["always_bytes"]:
            by_tool[e["tools"]] += e["always_bytes"]
    by_tool = dict(sorted(by_tool.items(), key=lambda kv: -kv[1]))

    with open(os.path.join(out, "inventory.json"), "w") as f:
        json.dump({"repo": repo, "files": entries, "total_bytes": total, "always_bytes": always,
                   "always_bytes_by_tool": by_tool, "bytes_per_token": bpt}, f, indent=2)

    with open(os.path.join(out, "claims.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "file", "line", "heading", "text", "class", "evidence", "action"])
        w.writeheader()
        w.writerows(claims)

    with open(os.path.join(out, "inventory.md"), "w") as f:
        f.write(f"# Agent-facing text inventory\n\nRepo: `{repo}`\n\n")
        f.write(f"- Files: {len(entries)}\n- Total: {total:,} bytes (~{int(total / bpt):,} tokens)\n")
        f.write(f"- Always-loaded, all tools combined: {always:,} bytes (no single tool loads all of it; see below)\n")
        f.write(f"- Claims to classify: {len(claims)}\n\n")
        f.write("## Always loaded, per tool\n\nEach tool pays for its own files in every session. Skill descriptions are paid by\n"
                "every tool that supports skills, on top of its own instruction files.\n\n"
                "| Tool | Always-loaded bytes | ~Tokens |\n|---|---:|---:|\n")
        for tool, n in by_tool.items():
            f.write(f"| {tool} | {n:,} | {int(n / bpt):,} |\n")
        f.write("\n## Files\n\n| Path | Kind | Load | Loaded by | Bytes | ~Tokens | Always-loaded bytes | Claims |\n"
                "|---|---|---|---|---:|---:|---:|---:|\n")
        for e in entries:
            f.write(f"| `{e['path']}` | {e['kind']} | {e['load']} | {e['tools']} | {e['bytes']:,} | {e['est_tokens']:,} "
                    f"| {e['always_bytes']:,} | {e['claims']} |\n")

    per_tool = ", ".join(f"{t}: {n:,}" for t, n in by_tool.items()) or "none"
    print(f"{len(entries)} files, {total:,} bytes, {len(claims)} claims; always-loaded bytes per tool: {per_tool} -> {out}")


if __name__ == "__main__":
    main()
