# Ablation protocol

How to run Phase 3 so that the result means something. Each section closes one way the comparison can be quietly invalidated.

## Contents
1. Workspace layout
2. Choosing tasks, rubric and probe tests
3. Pre-registration
4. Building the condition snapshots
5. Running the replicates
6. Leak audit
7. Blind grading
8. Aggregating and deciding
9. Pitfalls checklist
10. Scorecard template

---

## 1. Workspace layout

Everything lives **outside** the repo under test:

```
<repo>-lean-agent-context/
├── inventory.md / inventory.json / claims.csv   # Phase 1
├── preregistration.md                           # written and hashed before any run
├── tasks/<task-id>/
│   ├── prompt.md          # exactly what the agent is told
│   ├── rubric.md          # 0–10 scoring criteria
│   └── probes/            # hidden tests; never copied into a snapshot
├── snapshots/{A,B,C}/     # clean single-commit repos, one per condition
├── runs/<task>/<cond>/rep-<n>/
│   ├── repo/              # this run's private copy of the snapshot, after the agent ran
│   ├── transcript.jsonl
│   └── meta.json          # model, flags, start/end time, tokens
├── blind/                 # anonymized bundles for the judge
├── sealed/key.json        # bundle id -> (task, condition, rep); don't open until scores are in
└── scorecard.md
```

## 2. Choosing tasks, rubric and probe tests

**Tasks.** Pick real work that the instructions are supposed to help with. Good sources:
- A recently merged PR of moderate size (roughly 50–400 changed lines) that touches the areas the kept text talks about. The task starts at the PR's parent commit, and the prompt is the issue or PR description, rewritten so it doesn't give away the solution.
- A small feature or fix the team actually wants done.

Avoid tasks that are trivial (every condition gets full marks) or that depend on knowledge outside the repo (every condition fails). Neither tells the conditions apart. If you have 2 tasks, make one of them **exercise the judgment text** you are thinking of keeping. A tool that never comes up can't show that it helps.

**Rubric (0–10).** Write it as criteria a stranger can check, each worth a set number of points. For example:
- 4 points: the probe tests pass (prorated)
- 2 points: the existing test suite and lints pass
- 2 points: the change follows codebase conventions X and Y (name them specifically)
- 1 point: no unrelated files were changed
- 1 point: no new dependencies or duplicated helpers

**Probe tests.** These are hidden tests that check behavior, including stress cases: empty input, very large input, concurrency, bad input, the edge case the original PR's reviewers caught. Write them against the public interface the task implies, so that any reasonable implementation can be tested. Check that they **fail on the parent commit** and **pass on the merged PR**. If they don't, they aren't measuring the task.

Probes stay in the workspace. A test the agent can see becomes an instruction to it, and then you are measuring "did the agent read the test" instead of "did the text help".

## 3. Pre-registration

Write `preregistration.md` before any run:

```markdown
# Pre-registration: <repo> lean-agent-context ablation
Date: <iso date>
Tasks: <ids + one-line descriptions>
Conditions: A (<n> bytes), B (<n> bytes), C (<n> bytes)   # list the exact files in each
Replicates: 3 per condition per task
Agent model + flags: <exact>
Judge model: <exact, different from agent model>
Score: rubric total 0–10; condition score = median over replicates, averaged over tasks
Prune rule: Compare adjacent conditions from largest to smallest (A vs B, then B vs C).
  Keep the larger set only if its median beats the smaller set by ≥ 2.0 points.
  Ties and smaller margins go to the smaller set.
Probe failure rule: a condition whose median probe pass rate is < 50% of the best condition's is dropped regardless of rubric score.
Exclusions: a run is invalid if the leak audit flags it; invalid runs are rerun once, and if they leak again the condition is reported as compromised.
```

Then record `shasum -a 256 preregistration.md` in the report. If you have to change it, add a dated amendment section and explain the change. Don't edit the text in place.

## 4. Building the condition snapshots

All conditions start from the same code commit (the task's base). Only the text under test is different.

```bash
BASE=<task base commit>
mkdir snapshots/A snapshots/B snapshots/C   # new, empty directories
for C in A B C; do
  git -C <repo> archive "$BASE" | tar -x -C "snapshots/$C"   # tree only, no history
done
# Now edit the text files in each snapshot so they match its condition:
#   A: the Phase-2 output text (copy those files over the base's versions)
#   B: only domain judgment; delete skills and docs not in B
#   C: only the minimal root file; delete every other agent-facing file
for C in A B C; do
  (cd snapshots/$C && git init -q && git add -A && \
   git -c user.name=lean-agent-context -c user.email=lean-agent-context@localhost commit -qm "snapshot")
done
```

If a snapshot directory is left over from an earlier attempt, move it aside instead of extracting over it: stale files would survive. `git archive` exports a tree without history, so an agent can't run `git log -p` and find the deleted docs. The commit message and author are the same in every condition, so they reveal nothing.

**Check that the only difference is the text:**

```bash
diff -rq snapshots/A snapshots/C -x .git
```

Every line of output should be a path listed in `inventory.json`. If any other file differs, the conditions aren't comparable. The usual cause is a Phase-2 lint config or test that went into one snapshot and not the others. **Checks added in Phase 2 belong in every condition**, because they are code. Only prose is being tested.

## 5. Running the replicates

Each replicate gets:
- a **fresh copy** of its snapshot: `cp -R snapshots/$C runs/$T/$C/rep-$N/repo`
- a **fresh session**, with no resume and no shared memory
- the **same** model, flags, tool permissions and prompt (`tasks/$T/prompt.md`, word for word)

Hold user-level and machine-level context constant. These leak into every condition and hide real differences:
- user-level `~/.claude/CLAUDE.md`, user skills, plugins, auto-memory
- MCP servers that bring in their own instructions
- global Cursor or Copilot rules, if you are testing those tools

For Claude Code, start a headless (print-mode) run from inside `runs/<T>/<C>/rep-<N>/repo`, pass the text of `tasks/<T>/prompt.md` as the prompt, and save stdout to `../transcript.jsonl`. These options matter; check the CLI's help for the version you have:
- the pinned agent model, the same for every run
- `--setting-sources project`: no user-level settings
- `--strict-mcp-config`: only the MCP servers you configure for the run
- `--output-format stream-json --verbose`: a transcript that `audit_transcripts.py` can read
- `--permission-mode acceptEdits`: no prompts that would stall a headless run

`--setting-sources project` leaves out user-level settings. If you need to isolate further, point `CLAUDE_CONFIG_DIR` at an empty directory for the run, or use `--bare`. If you can't fully turn user-level context off, keep it identical across all runs and **write that down in Limits**.

Other harnesses (Codex CLI, Cursor agent CLI, Aider) follow the same idea: a non-interactive run, a fresh workspace, a transcript saved as JSON, and the same flags everywhere.

**Order:** make the list of `(task, condition, rep)` triples, shuffle it, and run it in that order, either one at a time or in parallel with a fixed number running at once. Running all of A first lets rate limits, time of day and model-serving changes line up with the condition.

Write `meta.json` for each run with the model, flags, start and end time, and token counts if the harness reports them.

## 6. Leak audit

```bash
python3 scripts/audit_transcripts.py \
  --runs <workspace>/runs \
  --inventory <workspace>/inventory.json \
  --forbid <workspace>/tasks \
  --out <workspace>/audit.md
```

The script reads every `transcript.jsonl` and reports, for each run:
- **opened**: agent-facing text files the agent read, searched or ran `cat` on, based on its tool calls
- **skills**: skills the agent invoked
- **flags**: history access (`git log -p`, `git show`, `git reflog`, checking out other refs), any mention of a forbidden path (probes or rubric), absolute paths outside the run's repo, and network fetches of the repo's remote (which could pull back deleted docs)

What to do with the results:
- Any flag means the run is invalid. Rerun it once, following the pre-registration.
- Files and skills **never opened in any run** go in the report's "Never opened" section.
- If a condition-C run opens a file that should not exist in C, the snapshot was built wrong. Rebuild it and rerun everything for that condition.

Always-loaded files (root AGENTS.md/CLAUDE.md, `alwaysApply` rules, skill descriptions) are in context without being opened. For those, "never opened" tells you nothing, and the ablation decides.

## 7. Blind grading

```bash
python3 scripts/blind.py \
  --runs <workspace>/runs \
  --snapshots <workspace>/snapshots \
  --inventory <workspace>/inventory.json \
  --out <workspace>/blind \
  --key <workspace>/sealed/key.json \
  --scrub "A" --scrub "B" --scrub "C" --scrub "<branch names>" \
  --artifact 'dist/**' --exclude 'NOTES.md'
```

Each bundle `blind/<id>/` holds:
- `diff.patch`: the run's changes against its untouched snapshot (so keep `snapshots/` read-only once runs start), with edits to agent-facing text files removed. A run that edits AGENTS.md would otherwise show which condition it came from.
- `artifacts/`: build outputs that match `--artifact`, if any
- no transcript, no timing, no notes from the agent

Scrubbing replaces hex strings of 7–40 characters (SHAs) and every `--scrub` term with neutral placeholders. Single-letter condition names are only replaced as whole words.

**Probe grading (automated).** For each bundle, start from a clean copy of the **task base commit with the condition-C text**, so every bundle is applied to the same tree. Apply `diff.patch`, copy in `tasks/<T>/probes/`, run them and record the pass rate. This step is mechanical, so do it with a script and not by eye.

**Judge grading.** Give a model that is **different from the agent model** the rubric and one bundle at a time. A different model is less likely to favor its own style:

```
You are grading a code change against a rubric. You do not know who wrote it or under what conditions.
Score each rubric criterion with the points it allows, citing the specific lines of the diff that justify the score.
Then give the total out of 10.
Rubric:
<rubric.md>
Probe results (automated): <pass>/<total>
Change:
<diff.patch>
```

Give bundles to the judge in random order. Every bundle goes through the same prompt and model. Record `scores.csv` as `bundle_id,criterion,points,total` **before** you open `sealed/key.json`.

## 8. Aggregating and deciding

1. Join the scores to the key.
2. For each condition and task: median and range of the total score, probe pass rate, mean tokens and time.
3. Condition score = the mean over tasks of the per-task medians.
4. Apply the pre-registered rule exactly as written. Write down the comparison: "B median 7.0 vs C median 6.5: margin 0.5 < 2.0, so C."
5. Read the transcripts of the best and worst runs in each condition. That is where you find the "helped or hurt" stories: an agent following a stale line, a skill that led straight to the right helper, extra text that sent the agent off course.

With 3 replicates per cell, all you can say is "a large effect was or was not seen". Don't compute p-values or call anything significant. If the margins sit near the threshold, say that the experiment was underpowered and suggest more replicates or tasks as a follow-up, rather than leaning one way.

## 9. Pitfalls checklist

- [ ] Workspace (inventory, rubric, probes) is outside every snapshot
- [ ] Snapshots have a single commit with identical metadata; `diff -rq` shows only text paths
- [ ] Phase-2 checks are in every condition
- [ ] User-level config, memory, MCP and plugins held constant or turned off, and recorded
- [ ] Run order shuffled
- [ ] Pre-registration hashed before the first run
- [ ] Leak audit run; flagged runs rerun
- [ ] Bundles scrubbed, with text-file edits removed from the diffs
- [ ] Judge model is different from the agent model
- [ ] Scores recorded before the key was opened
- [ ] Rule applied as written; any disagreement noted in the report, not acted on

## 10. Scorecard template

Write `scorecard.md` in the workspace with this structure:

```markdown
# Lean agent context report: <repo>

## Summary
<2–4 sentences: what was removed, what checks replaced it, what the ablation decided>

## Scorecard
| Condition | Always-loaded tokens | On-demand tokens | Median score (range) | Probe pass rate | Mean tokens/run | Mean time/run |
|---|---|---|---|---|---|---|

## Decision
<the pre-registered rule, quoted; the outcome; what text is kept or dropped as a result>

## Never opened
<on-demand files and skills with 0 opens in every run: strong candidates for deletion. List always-loaded files separately: being "never opened" means nothing for them, so judge them by the ablation result>

## Where text helped or hurt
<specific moments from the transcripts, e.g. "In 2/3 runs under A the agent followed the stale 'use axios' line and failed probe P3"; "the migrations skill led to the reversible-migration pattern in 3/3 runs">

## Before → after
| | Files | Bytes | Est. tokens (always / on-demand) |
|---|---|---|---|
| Before | | | |
| After | | | |

New checks (each with the claims it replaces):
- <check> ← <claim ids>

Stale claims found: <n>

## Limits
<number of tasks, replicates, judge model, leaked runs that were rerun, anything not measured. With n=3 only large effects show up, so say that plainly instead of calling a result significant>
```
