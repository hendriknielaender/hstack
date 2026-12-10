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

Some skills in `skills/` are symlinks into upstream repos linked as git submodules. They are maintained upstream; don't edit them here.

| Submodule | Upstream | Skills |
|-----------|----------|--------|
| `vendor/tstack` | [t3dotgg/tstack](https://github.com/t3dotgg/tstack) | babysit-pr, catch-up, council, file-pr, full-send, full-stop, leaving-pr-comments, modernize, sol-loop, takeover |
| `vendor/cursor-plugins` | [cursor/plugins](https://github.com/cursor/plugins) (pstack) | typescript-best-practices, principle-type-system-discipline, principle-boundary-discipline |

See the [tstack README](https://github.com/t3dotgg/tstack#readme) for which tstack skills depend on each other and what they need (`gh`, `python3`, other-provider models).

Pull the latest upstream skills:

```bash
git submodule update --remote
```

Then commit the bumped submodule pointers. To vendor another upstream skill, add a symlink for it in `skills/`:

```bash
ln -s ../vendor/tstack/skills/<name> skills/<name>
ln -s ../vendor/cursor-plugins/pstack/skills/<name> skills/<name>
```
