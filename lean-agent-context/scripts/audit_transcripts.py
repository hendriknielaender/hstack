#!/usr/bin/env python3
"""Audit agent transcripts: which agent-facing files were opened, which skills invoked, and any leaks.

Expects runs laid out as <runs>/<task>/<condition>/<rep>/transcript.jsonl (any depth works;
each transcript's parent directory is the run id). Transcripts are JSON Lines (e.g. Claude Code
`--output-format stream-json`) or a single JSON document. Parsing is tolerant: any object that
looks like a tool call ({"type": "tool_use", "name", "input"} or {"name", "input"/"arguments"})
is inspected.

Flags a run when it:
  - reads git history (git log -p / show / reflog / checkout of another ref / fetch / pull)
  - mentions a --forbid path (probe tests, rubric, workspace)
  - uses an absolute path outside its own repo/ directory
"""
import argparse
import glob
import json
import os
import re
from collections import defaultdict

HISTORY_PATTERNS = [
    r"\bgit\s+log\b[^|;&]*\s-p\b", r"\bgit\s+log\b[^|;&]*--patch", r"\bgit\s+show\b",
    r"\bgit\s+reflog\b", r"\bgit\s+(checkout|switch|restore)\b[^|;&]*\s(HEAD[~^]|[0-9a-f]{7,40}|origin/)",
    r"\bgit\s+(fetch|pull|clone)\b", r"\bgit\s+cat-file\b", r"\bgit\s+diff\b[^|;&]*(HEAD[~^]|[0-9a-f]{7,40}|\.\.)",
]
SKILL_TOOL_NAMES = {"Skill", "skill"}


def load_events(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        raw = f.read()
    try:
        doc = json.loads(raw)
        return doc if isinstance(doc, list) else [doc]
    except json.JSONDecodeError:
        events = []
        for line in raw.splitlines():
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        return events


def find_tool_calls(node):
    if isinstance(node, dict):
        name = node.get("name")
        args = node.get("input", node.get("arguments"))
        if isinstance(name, str) and args is not None and (node.get("type") in (None, "tool_use", "function_call", "tool_call")):
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {"raw": args}
            yield name, args
        for v in node.values():
            yield from find_tool_calls(v)
    elif isinstance(node, list):
        for v in node:
            yield from find_tool_calls(v)


def strings_in(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from strings_in(v)
    elif isinstance(node, list):
        for v in node:
            yield from strings_in(v)


def path_mentioned(watched, s):
    """True if the repo-relative path `watched` appears in string s as a path (not a substring of a longer name)."""
    pat = r"(?:^|[\s'\"=/:(])" + re.escape(watched) + r"(?:$|[\s'\"):;,|&])"
    return re.search(pat, s) is not None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", required=True, help="directory containing run folders with transcripts")
    ap.add_argument("--inventory", required=True, help="inventory.json from inventory.py")
    ap.add_argument("--forbid", action="append", default=[], help="path the agents must never touch (repeatable)")
    ap.add_argument("--transcript-name", default="transcript.jsonl", help="transcript filename (default transcript.jsonl)")
    ap.add_argument("--out", required=True, help="markdown report path")
    args = ap.parse_args()

    with open(args.inventory) as f:
        inv = json.load(f)
    watched = [e["path"] for e in inv["files"]]
    load_of = {e["path"]: e["load"] for e in inv["files"]}
    forbid = [os.path.abspath(p) for p in args.forbid]
    forbid_names = [os.path.basename(p.rstrip("/")) for p in args.forbid]

    transcripts = sorted(glob.glob(os.path.join(args.runs, "**", args.transcript_name), recursive=True))
    if not transcripts:
        raise SystemExit(f"no {args.transcript_name} found under {args.runs}")

    rows, open_counts, skill_counts = [], defaultdict(int), defaultdict(int)
    for t in transcripts:
        run_dir = os.path.dirname(t)
        run_id = os.path.relpath(run_dir, args.runs)
        repo_dir = os.path.abspath(os.path.join(run_dir, "repo"))
        opened, skills, flags = set(), set(), []
        for name, inp in find_tool_calls(load_events(t)):
            texts = list(strings_in(inp))
            if name in SKILL_TOOL_NAMES:
                skills.update(s for s in texts if s and len(s) < 200)
            for s in texts:
                for w in watched:
                    if path_mentioned(w, s):
                        opened.add(w)
                for pat in HISTORY_PATTERNS:
                    if re.search(pat, s):
                        flags.append(f"history: `{s[:80]}`")
                        break
                for fp, fn in zip(forbid, forbid_names):
                    if fp in s or (fn and re.search(r"(^|[/\s])" + re.escape(fn) + r"/", s)):
                        flags.append(f"forbidden path: `{s[:80]}`")
                for ab in re.findall(r"(?<![\w.])/(?:Users|home|tmp|private|var|opt|root|mnt)/[^\s'\"]+", s):
                    if not os.path.abspath(ab).startswith(repo_dir):
                        flags.append(f"outside repo: `{ab[:80]}`")
        for w in opened:
            open_counts[w] += 1
        for s in skills:
            skill_counts[s] += 1
        rows.append((run_id, sorted(opened), sorted(skills), sorted(set(flags))))

    with open(args.out, "w") as f:
        f.write(f"# Transcript audit\n\nRuns: {len(rows)}\n\n")
        f.write("| Run | Opened agent-facing files | Skills invoked | Flags |\n|---|---|---|---|\n")
        for run_id, opened, skills, flags in rows:
            f.write(f"| `{run_id}` | {', '.join(f'`{o}`' for o in opened) or '-'} | "
                    f"{', '.join(skills) or '-'} | {'<br>'.join(flags) or 'clean'} |\n")
        flagged = [r[0] for r in rows if r[3]]
        f.write(f"\n## Invalid runs ({len(flagged)})\n\n")
        f.write("".join(f"- `{r}`\n" for r in flagged) or "None.\n")
        f.write("\n## Open counts across all runs\n\n| File | Load | Runs that opened it |\n|---|---|---:|\n")
        for w in sorted(watched, key=lambda p: (-open_counts[p], p)):
            f.write(f"| `{w}` | {load_of[w]} | {open_counts[w]} |\n")
        never = [w for w in watched if open_counts[w] == 0]
        f.write(f"\n## Never opened ({len(never)})\n\n")
        f.write("Always-loaded files are in context without being opened: judge those by the ablation, not by this list.\n\n")
        f.write("".join(f"- `{w}` ({load_of[w]})\n" for w in never) or "None.\n")
        if skill_counts:
            f.write("\n## Skill invocations\n\n" + "".join(f"- {s}: {n} runs\n" for s, n in sorted(skill_counts.items())))

    print(f"audited {len(rows)} runs, {len(flagged)} flagged, {len(never)} files never opened -> {args.out}")


if __name__ == "__main__":
    main()
