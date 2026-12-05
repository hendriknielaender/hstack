---
name: lean-agent-context
description: Audit and shrink the agent-facing prose in a repository (AGENTS.md, CLAUDE.md, Cursor/Copilot/Windsurf/Cline rules, skills, slash commands, architecture/spec/ADR markdown). It deletes text that restates the code, turns enforceable rules into lints, types and tests, then runs a pre-registered, blinded ablation eval to show which remaining text actually improves agent results. Use this whenever someone wants to clean up, trim, audit or justify their AGENTS.md, CLAUDE.md, rules or skills. Also use it when they say agent instructions are bloated, stale or ignored, ask whether their docs or skills "actually help" the agent, want conventions turned into CI checks, or want to measure what instructions cost in context. They don't need to name this skill or say "ablation".
---

# Lean agent context

Agent-facing prose costs something on every run. Each always-loaded byte is paid on every task. The text drifts away from the code without anyone noticing, and agents follow it unevenly. Code, types, lints and tests behave differently: when they drift, they fail loudly. This skill moves as much as it can from "text the agent should obey" to "checks the agent cannot pass without obeying". Then it keeps only the text that can be shown to help.

There are four phases. Each one ends with an artifact on disk. That lets the user review each decision, and later phases can't quietly rewrite earlier ones.

**Before starting:**
- Work on a branch. Phase 2 deletes writing the user cares about, and they should review it as a diff.
- Keep the working files in a **workspace outside the repo**, for example `../<repo>-lean-agent-context/`. Phase 3 runs agents against copies of the repo. Any inventory, rubric or probe test inside the repo would become instructions they can read, and that contaminates the experiment.
- Bundled scripts are in `scripts/` next to this file. They use only the Python 3.9+ standard library. Run each with `--help` for its options.

## Phase 1: Inventory

```bash
python <skill-dir>/scripts/inventory.py <repo> --out <workspace>
```

This writes three files:
- `inventory.md`: every agent-facing text file with its bytes, estimated tokens and **load mode**. `always` means it is injected into every session. `scoped` means it loads when the agent works in that directory. `on-demand` means the agent has to open it. Always-loaded bytes cost the most, so look at those first.
- `inventory.json`: the same data, read by the later scripts.
- `claims.csv`: one row per claim (a bullet, a numbered item or a paragraph), with empty `class`, `evidence` and `action` columns for you to fill in.

The script finds the usual file names. Ask the user whether their agents also read other docs, and pass those with `--include 'glob'`.

Classify every claim. **Check each one against the code before you classify it.** Open the config, the source or the scripts that the sentence describes. A claim that sounds authoritative is often stale.

| Class | What it looks like | Action |
|---|---|---|
| `restates` | "We use pnpm" (the lockfile says so). "API handlers live in src/api" (the tree shows it). "Run tests with `make test`" (the Makefile has it). This includes **stale** claims that the code now contradicts. | Delete it. In `evidence`, cite the file:line that makes it redundant. Mark stale claims `restates-stale`: they actively mislead, and the report should say how many there were. |
| `enforceable` | "Never import from `internal/` outside its package." "No `any`." "Every migration must have a down step." "Handlers validate input with zod." | Convert it into a check (Phase 2), then delete the prose. |
| `judgment` | "Prefer extending `retry.ts` to writing new backoff logic: we had three incidents from divergent retry behavior." "Ask before changing rounding in billing." | Keep it as a candidate, only if it is short, and Phase 3 decides. |

The test for `judgment` is whether a precise check could exist at all. It doesn't matter that nobody has written one yet. Rules that are "hard to lint" are often easy as a test or a typed API.

Show the user a summary before Phase 2: totals per class, the largest files and the stale claims. The next phase deletes their writing, and the classification is where they can still disagree cheaply.

## Phase 2: Enforce, then prune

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
- **It runs in CI**, not only on someone's machine.
- **Its error message states the rule and the fix.** That message is now the instruction the agent reads, and it shows up exactly when the agent breaks the rule. That timing is why a check beats a paragraph in AGENTS.md.

Don't overreach. A check that often fires on code that is fine teaches people and agents to suppress it. If a rule can't be stated precisely, leave it as judgment text rather than shipping a noisy check.

Then prune:
- Delete `restates` claims and `enforceable` claims that now have a check.
- Shrink the root file down to `judgment` claims that apply across the repo.
- Move judgment that applies to one area into the nearest directory-level file, or into an on-demand skill, so that it loads only when it's relevant.
- Run the full CI. Commit the enforcement and the pruning **separately**, so a reviewer can check each new check apart from the deletions.

## Phase 3: Blinded ablation

Read `references/ablation-protocol.md` before you build anything. Most ways this experiment goes wrong are quiet leaks: git history, user-level config, probe tests the agent can see. The protocol shows how to close each one. These points can't be skipped:

1. **Tasks.** Pick 1 or 2 real tasks typical of the agent work in this repo. Redoing a recently merged PR from its parent commit works well. Each task needs an objective rubric and **hidden probe tests** that include stress cases. Keep the probe tests in the workspace, never in the repo.
2. **Pre-register before the first run.** Write `preregistration.md` with the tasks, rubric, conditions, replicate count, judge model and **prune rule**, and record its hash. The default rule is: *drop the larger text set unless its median score beats the next-smaller set by at least 2 points on the 0–10 rubric, and ties go to the smaller set.* With 3 replicates, noise is easy to explain away after you've seen the results. Writing the rule first stops that.
3. **Conditions.** These are code snapshots that are byte-identical except for the text under test:
   - **A**: all agent-facing text left after Phase 2, including skills
   - **B**: domain-only instructions (the judgment about this codebase, without general coding advice or process boilerplate)
   - **C**: the minimal root instructions only, with no skills and no extra docs

   It is optional but useful to add **A0**, the text as it was before this cleanup, to measure what Phase 2 changed. Build each snapshot as a fresh repository with a single commit. If the history held the deleted docs, the agent could recover them with `git show`.
4. **Replicates.** Run 3 replicates per condition per task. Each one gets a fresh session in its own copy of the repo, with the same model and settings. Hold user-level config constant (CLAUDE.md, skills, memory, MCP servers), or turn it off, and record which you did. Shuffle the order of the runs.
5. **Leak audit.** Run `scripts/audit_transcripts.py`. It reports which text files each run actually **opened** and which skills it **invoked**, and it flags any reads of git history, probe tests or paths outside the snapshot. "Loaded" is not "opened": an always-loaded file was in context whether or not the agent read it again. Throw out and rerun any run that leaked, and report it.
6. **Blind grading.** Run `scripts/blind.py`. It exports each run's diff and build outputs under a random ID. It strips commit SHAs, branch names, condition labels and edits to the text files themselves, and it seals the key in a separate file. Grade each bundle with the probe tests, and with a judge from a **different model** than the one under test. The judge sees only the rubric and the bundle. Unseal the key after every score is recorded.
7. **Apply the pre-registered rule as written.** If the result seems wrong, say so in the report, but don't change the rule after the fact.

## Phase 4: Report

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

Close by giving the user the scorecard and the branch. The deletions that Phase 3 decided on are theirs to merge.
