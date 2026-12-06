# hstack

Agent skills, one folder each under `skills/`. They work in Claude Code and Codex.

## Install

```bash
git clone --recurse-submodules https://github.com/hendriknielaender/hstack.git
cp -RL hstack/skills/* ~/.claude/skills/   # Claude Code
cp -RL hstack/skills/* ~/.codex/skills/    # Codex
```

Use `--recurse-submodules` and `cp -RL`: the vendored skills are symlinks into the submodule, and `-L` copies the files they point to instead of the links. To install a single skill, copy just its folder, e.g. `cp -RL hstack/skills/slow-frontend ~/.claude/skills/`.

## Vendored skills

Some skills in `skills/` are symlinks into [t3dotgg/tstack](https://github.com/t3dotgg/tstack), which is linked as a git submodule at `vendor/tstack`. They are maintained upstream; don't edit them here. See the [tstack README](https://github.com/t3dotgg/tstack#readme) for which of them depend on each other and what they need (`gh`, `python3`, other-provider models).

Pull the latest upstream skills:

```bash
git submodule update --remote vendor/tstack
```

Then commit the bumped `vendor/tstack` pointer. If upstream adds a new skill, add a symlink for it in `skills/`:

```bash
ln -s ../vendor/tstack/skills/<name> skills/<name>
```
