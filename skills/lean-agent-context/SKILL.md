---
name: lean-agent-context
description: Use for any task on agent instructions (AGENTS.md, CLAUDE.md, Copilot/Cursor rules, skills) to clean up, fact-check, measure context cost, turn ignored rules into lint/tests, leak-audit ablations.
license: MIT
allowed-tools: Read Grep Glob Edit Write Bash(python3:*)
metadata:
  author: hendriknielaender
  tags: agent-context, agents-md, linting, evaluation
  version: 1.2.0
---

# Lean agent context

## Purpose

Agent-facing prose costs something on every run: always-loaded bytes are paid on every task, the text drifts from the code unnoticed, and agents follow it unevenly. Code, types, lints and tests behave differently: when they drift, they fail loudly. This skill moves as much as it can from "text the agent should obey" to "checks the agent cannot pass without obeying". Then it keeps only the text that can be shown to help.

There are four phases. Each one ends with an artifact on disk, so the user can review each decision and later phases can't quietly rewrite earlier ones. Do the phases the request needs, then say which you did and which you skipped:
- "Clean up", "trim", "fix" or "make the rules stick": Phases 1–2. A rule leaves the prose only once a check enforces it, so the checks are part of the cleanup, not an extra.
- "Is this still true?", "fix what's wrong": Phase 1, then correct or delete the stale facts. Rules stay; report what violates them.
- "Just measure", "just classify", "don't edit yet": Phase 1, no edits.
- "Plan the ablation": Phase 3 steps 1–2, nothing run.
- "Audit these runs": Phase 3 step 5 on the transcripts you're given.

## Prerequisites

- Python 3.9+. The bundled scripts use only the standard library and don't need git.
- A branch for the changes. Phase 2 deletes writing the user cares about, and they should review it as a diff.
- A **workspace outside the repo** for every working file, for example `../<repo>-lean-agent-context/`. Phase 3 runs agents against copies of the repo. Any inventory, rubric or probe test inside the repo would become instructions they can read, and that contaminates the experiment.
- Scratch copies go in a new `mktemp -d` directory each time and stay there: never clean up with a recursive delete, which on a computed path is how real work gets lost. Run Python probes with `python3 -B -m pytest -p no:cacheprovider` so no caches land in the workspace.
- Phase 3 only: a headless agent CLI, budget for roughly 20 agent runs, and a judge model different from the agent model.

## Available Scripts

Paths are relative to this skill's directory. Run them with `python3` (or your harness's `run_script` tool); each one explains its options with `--help`.

| Script | Phase | What it does |
|---|---|---|
| `scripts/inventory.py` | 1 | Lists agent-facing text files with bytes, estimated tokens and load mode, and splits them into claims to classify |
| `scripts/audit_transcripts.py` | 3 | Reports which text files and skills each agent run opened or invoked, and flags leaks: git history, forbidden paths, paths outside the run |
| `scripts/blind.py` | 3 | Diffs each run against its untouched snapshot and writes anonymized bundles plus a sealed key for blind grading |

## Instructions

### Phase 1: Inventory

```bash
python3 scripts/inventory.py <repo> --out <workspace>
```

This writes three files:
- `inventory.md`: every agent-facing text file with its bytes, estimated tokens and **load mode**. `always` means it is injected into every session. `scoped` means it loads when the agent works in that directory. `on-demand` means the agent has to open it. Each file also lists the **tools** that load it: CLAUDE.md is read by Claude Code, `.github/copilot-instructions.md` by Copilot, AGENTS.md by Codex, OpenCode, Cursor and others. The always-loaded cost is per tool, so report it per tool, never as one sum across tools. Always-loaded bytes cost the most, so look at those first.
- `inventory.json`: the same data, read by the later scripts.
- `claims.csv`: one row per claim (a bullet, a numbered item or a paragraph), with empty `class`, `evidence` and `action` columns for you to fill in.

The script finds the usual file names. Ask the user whether their agents also read other docs, and pass those with `--include 'glob'`.

Classify every claim. **Check each one against the code before you classify it.** Open the config, the source or the scripts that the sentence describes. A claim that sounds authoritative is often stale.

| Class | What it looks like | Action |
|---|---|---|
| `restates` | "We use pnpm" (the lockfile says so). "API handlers live in src/api" (the tree shows it). "Run tests with `make test`" (the Makefile has it). This includes **stale** facts that the code now contradicts. | Delete it. In `evidence`, cite the file:line that makes it redundant. Mark stale claims `restates-stale`: they actively mislead, and the report should say how many there were. |
| `enforceable` | "Never import from `internal/` outside its package." "No `any`." "Every migration must have a down step." "Handlers validate input with zod." | Convert it into a check (Phase 2), then delete the prose. |
| `judgment` | "Prefer extending `retry.ts` to writing new backoff logic: we had three incidents from divergent retry behavior." "Ask before changing rounding in billing." | Keep it as a candidate, only if it is short, and Phase 3 decides. |

The test for `judgment` is whether a precise check could exist at all. It doesn't matter that nobody has written one yet. Rules that are "hard to lint" are often easy as a test or a typed API.

**Facts and rules go stale differently.** A fact ("the server listens on port 3000") is stale when the code contradicts it. A rule ("never use `console.log` in src/") is not stale because some code breaks it: the violation is a finding. Classify the rule as `enforceable`, and in Phase 2 fix the violation or report it. When code breaks a rule, assume the code is wrong, not the rule: keep the rule (or its check) and list the violation for the user. Never delete a true rule without a check that replaces it, unless the user confirms it is obsolete.

Fill in `claims.csv` itself (see Examples), then show the user a summary before Phase 2: totals per class, the largest files and the stale claims. The next phase deletes their writing, and the classification is where they can still disagree cheaply. If they asked for the whole cleanup in one go, don't stop to wait: put the summary in your final answer.

### Phase 2: Enforce, then prune

**Order matters: enforce first, delete second.** If you delete a rule before its check exists, nothing guards it for a while, and that gap rarely gets noticed.

For each `enforceable` claim, choose the cheapest mechanism that fails loudly. Roughly in order of preference:

1. **Types or the compiler**: strict flags, branded or newtype IDs, exhaustive enums, module visibility.
2. **A rule already in an existing linter**: `no-restricted-imports`, ruff, clippy, golangci-lint. Configure an existing rule before you write a custom one.
3. **Architecture or dependency checks**: dependency-cruiser, import-linter, ArchUnit, Go `internal/`, a custom lint rule.
4. **A typed API that makes the wrong thing impossible to express**: export one safe wrapper and hide the raw call.
5. **Tests or CI scripts** for what the options above can't express: contract tests, snapshot tests, or a short script that fails CI.

`references/enforcement-recipes.md` maps common kinds of claims to mechanisms in several languages. Read it when a claim doesn't obviously fit one of the options above.

Every new check has to meet three conditions:
- **It has been seen to fail.** Add a violation, watch the check go red, and revert the violation. A check that has never failed proves nothing.
- **It runs in CI**, not only on someone's machine. Prefer wiring it into a command CI already runs (the test suite, the lint step) over a new job.
- **Its error message states the rule and the fix.** That message is now the instruction the agent reads, and it shows up exactly when the agent breaks the rule. That timing is why a check beats a paragraph in AGENTS.md.

Don't overreach. A check that often fires on code that is fine teaches people and agents to suppress it. If a rule can't be stated precisely, leave it as judgment text rather than shipping a noisy check.

Then prune:
- Delete `restates` claims and `enforceable` claims that now have a check.
- Shrink the root file down to `judgment` claims that apply across the repo.
- Move judgment that applies to one area into the nearest directory-level file, or into an on-demand skill, so that it loads only when it's relevant.
- Run the full CI. Commit the enforcement and the pruning **separately**, so a reviewer can check each new check apart from the deletions.

### Phase 3: Blinded ablation

Read `references/ablation-protocol.md` before you build anything. Most ways this experiment goes wrong are quiet leaks: git history, user-level config, probe tests the agent can see. The protocol shows how to close each one.

If agents can't be run here (no CLI, no budget, or the user asked only for a plan), stop after step 2: hand over `preregistration.md` with its tasks, rubrics and probe tests, and say plainly that nothing was measured yet. Never report ablation results you didn't measure.

These points can't be skipped:

1. **Tasks.** Pick 1 or 2 real tasks typical of the agent work in this repo. Redoing a recently merged PR from its parent commit works well. Each task needs an objective rubric and **hidden probe tests** that include stress cases. Keep the probe tests in the workspace, never in the repo. Check each probe in a fresh copy (`d=$(mktemp -d)`, then `cp -R <repo>/. "$d"`): it must fail on the base code and pass with the gold change. Leave the copy in place afterwards; no cleanup step.
2. **Pre-register before the first run.** Write `preregistration.md` with the tasks, rubric, conditions, replicate count, judge model and **prune rule**, and record its hash. The default rule is: *drop the larger text set unless its median score beats the next-smaller set by at least 2 points on the 0–10 rubric, and ties go to the smaller set.* With 3 replicates, noise is easy to explain away after you've seen the results. Writing the rule first stops that.
3. **Conditions.** These are code snapshots that are byte-identical except for the text under test:
   - **A**: all agent-facing text left after Phase 2, including skills
   - **B**: domain-only instructions (the judgment about this codebase, without general coding advice or process boilerplate)
   - **C**: the minimal root instructions only, with no skills and no extra docs

   It is optional but useful to add **A0**, the text as it was before this cleanup, to measure what Phase 2 changed. Build each snapshot as a fresh repository with a single commit. If the history held the deleted docs, the agent could recover them with `git show`.
4. **Replicates.** Run 3 replicates per condition per task. Each one gets a fresh session in its own copy of the repo, with the same model and settings. Hold user-level config constant (CLAUDE.md, skills, memory, MCP servers), or turn it off, and record which you did. Shuffle the order of the runs.
5. **Leak audit.** Run `scripts/audit_transcripts.py`. It reports which text files each run actually **opened** and which skills it **invoked**, and it flags any reads of git history, probe tests or paths outside the snapshot. Throw out and rerun any run that leaked, and report it. Two things the flags don't tell you:
   - **Loaded is not opened.** An always-loaded file was in context in every run whether or not the agent read it again, so zero opens says nothing about it. Report always-loaded files apart from the never-opened ones, and never call them unused.
   - **Check opens against each condition.** A run that opened a file its condition shouldn't contain means that snapshot was built wrong. Rebuild it and rerun every run of that condition, not just the one that noticed.
6. **Blind grading.** Run `scripts/blind.py`. It diffs each run's final tree against its untouched snapshot and exports the diff and build outputs under a neutral bundle ID. It strips commit SHAs, branch names, condition labels and edits to the text files themselves, and it seals the key in a separate file. Grade each bundle with the probe tests, and with a judge from a **different model** than the one under test. The judge sees only the rubric and the bundle. Unseal the key after every score is recorded.
7. **Apply the pre-registered rule as written.** If the result seems wrong, say so in the report, but don't change the rule after the fact.

### Phase 4: Report

If you stopped after Phase 2, skip the scorecard and end your answer with: what you removed and why (by class), how many stale claims you found, each new check and the claims it replaces with the failing output that proved it works, any violations the checks caught, the final passing lint/test run, and before → after always-loaded bytes per tool (rerun `inventory.py`; it overwrites its own output, so nothing needs deleting).

After Phase 3, write `scorecard.md` in the workspace from the template in `references/ablation-protocol.md` (section 10): scorecard per condition, the pre-registered decision, never-opened files, where text helped or hurt, before → after sizes, new checks, stale claims found, and limits.

Close by giving the user the summary or scorecard and the branch. The deletions are theirs to merge.

## Examples

`claims.csv` rows after classification. Evidence is always a file:line someone can open:

```csv
id,file,line,heading,text,class,evidence,action
AGENTS.md#2,AGENTS.md,6,Setup,We use pnpm for installs.,restates,pnpm-lock.yaml:1,delete
AGENTS.md#4,AGENTS.md,8,Setup,Run unit tests with npm run test:unit.,restates-stale,package.json:7 (only a test script exists),delete
AGENTS.md#7,AGENTS.md,13,Code,Never use console.log in src/.,enforceable,eslint.config.js:4 (no no-console rule yet),add no-console error; delete
AGENTS.md#9,AGENTS.md,18,Billing,Ask before changing rounding in billing.,judgment,src/billing/round.ts:12,keep; Phase 3 decides
```

A new check, seen failing before the prose goes:

```bash
echo 'console.log("x")' >> src/app.ts && npm run lint   # fails: "no-console: use logger from src/log.ts"
git checkout src/app.ts && npm run lint                 # passes; now delete AGENTS.md#7
```

## Troubleshooting

| Error | Cause | Solution |
|---|---|---|
| `inventory.py` misses docs the agents read | They have non-standard names | Ask the user, then pass `--include 'glob'` |
| A new check passes with the violation still in place | It isn't wired in: wrong path, or the file isn't part of the test or lint run | Fix the wiring; keep the prose until you've seen the check fail |
| Every run is flagged `outside repo` | The harness logs its own config or temp paths | Read the flagged paths. The harness's own files are harmless; the workspace, other snapshots or git history invalidate the run |
| `blind.py`: no snapshot for run | Snapshot folders don't match the run's condition names | Lay snapshots out as `<snapshots>/<condition>/` or `<snapshots>/<task>/<condition>/` |

## Limitations

- Token counts are estimates (bytes / 4 by default); pass `--bytes-per-token` to match your tokenizer.
- `audit_transcripts.py` sees only tool calls. It can't show what the model did with always-loaded text, and it can miss opens through tools that don't name the path.
- With 3 replicates per condition, only large effects show up. The ablation can say "no large effect was seen", never "this text has no effect".
