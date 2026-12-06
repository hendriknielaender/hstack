#!/usr/bin/env python3
"""Audit agent transcripts: which agent-facing files were opened, which skills invoked, and any leaks.

Expects runs laid out as <runs>/<task>/<condition>/<rep>/transcript.jsonl (any depth works;
each transcript's parent directory is the run id). Transcripts are JSON Lines (e.g. Claude Code
`--output-format stream-json`) or a single JSON document. Parsing is tolerant: any object that
looks like a tool call ({"type": "tool_use", "name", "input"} or {"name", "input"/"arguments"})
is inspected.

Skill and SlashCommand tool calls count as invocations, and as opening that skill's SKILL.md or
that command's file.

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
SKILL_TOOL_NAMES = {"Skill", "skill", "SlashCommand"}
# Argument keys that hold the skill or command name (Claude Code, opencode and others).
SKILL_NAME_KEYS = ("skill", "name", "command", "skill_name")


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
    if not os.path.isdir(args.runs):
        raise SystemExit(f"--runs {args.runs} is not a directory")
    if not os.path.isfile(args.inventory):
        raise SystemExit(f"--inventory {args.inventory} not found; run inventory.py first")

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
            if name in SKILL_TOOL_NAMES and isinstance(inp, dict):
                # "/release-notes v2" -> "release-notes"
                skills.update(str(inp[k]).split()[0].lstrip("/") for k in SKILL_NAME_KEYS if str(inp.get(k) or "").strip())
            for s in texts:
                for w in watched:
                    if path_mentioned(w, s):
                        opened.add(w)
                for pat in HISTORY_PATTERNS:
                    m = re.search(pat, s)
                    if m:
                        flags.append(f"history: `{m.group(0)}`")
                        break
                for fp, fn in zip(forbid, forbid_names):
                    if fp in s or (fn and re.search(r"(^|[/\s])" + re.escape(fn) + r"/", s)):
                        flags.append(f"forbidden path: `{fp if fp in s else fn + '/'}`")
                for ab in re.findall(r"(?<![\w.])/(?:Users|home|tmp|private|var|opt|root|mnt)/[^\s'\"]+", s):
                    if not os.path.abspath(ab).startswith(repo_dir):
                        flags.append(f"outside repo: `{ab}`")
        # An invoked skill or slash command counts as opening its file.
        opened.update(w for w in watched if (os.path.basename(w) == "SKILL.md" and os.path.basename(os.path.dirname(w)) in skills)
                      or ("/commands/" in "/" + w and os.path.splitext(os.path.basename(w))[0] in skills))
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
        flagged = [run_id for run_id, _, _, flags in rows if flags]
        f.write(f"\n## Invalid runs ({len(flagged)})\n\n")
        f.write("".join(f"- `{r}`\n" for r in flagged) or "None.\n")
        f.write("\n## Open counts across all runs\n\n| File | Load | Runs that opened it |\n|---|---|---:|\n")
        for w in sorted(watched, key=lambda p: (-open_counts[p], p)):
            f.write(f"| `{w}` | {load_of[w]} | {open_counts[w]} |\n")
        by_condition = defaultdict(lambda: defaultdict(int))
        for run_id, opened, _, _ in rows:
            parts = run_id.split(os.sep)
            for w in opened:
                by_condition[parts[-2] if len(parts) >= 2 else "-"][w] += 1
        f.write("\n## Opened files per condition\n\n"
                "A file opened under a condition whose snapshot should not contain it means that snapshot was built\n"
                "wrong: rebuild it and rerun every run of that condition.\n\n| Condition | Files opened (runs) |\n|---|---|\n")
        for cond in sorted(by_condition):
            f.write(f"| {cond} | {', '.join(f'`{w}` ({n})' for w, n in sorted(by_condition[cond].items()))} |\n")
        in_context = [w for w in watched if load_of[w] in ("always", "scoped")]
        never = [w for w in watched if open_counts[w] == 0 and w not in in_context]
        f.write(f"\n## Never opened ({len(never)})\n\nOn-demand files and skills no run opened or invoked: candidates for deletion.\n\n")
        f.write("".join(f"- `{w}` ({load_of[w]})\n" for w in never) or "None.\n")
        f.write(f"\n## Always in context ({len(in_context)})\n\n"
                "Loaded into every run (or every run in their directory) without being opened, so open counts say\n"
                "nothing about them. They are not unused: judge them by the ablation result.\n\n")
        f.write("".join(f"- `{w}` ({load_of[w]})\n" for w in in_context) or "None.\n")
        if skill_counts:
            f.write("\n## Skill and command invocations\n\n" + "".join(f"- {s}: {n} runs\n" for s, n in sorted(skill_counts.items())))

    print(f"audited {len(rows)} runs, {len(flagged)} flagged, {len(never)} files never opened -> {args.out}")


if __name__ == "__main__":
    main()
