# hstack

Agent skills, one folder each under `skills/`.

## Vendored skills

Some skills in `skills/` are symlinks into [t3dotgg/tstack](https://github.com/t3dotgg/tstack), which is linked as a git submodule at `vendor/tstack`. They are maintained upstream; don't edit them here.

Clone with the submodule:

```bash
git clone --recurse-submodules https://github.com/hendriknielaender/hstack.git
```

Pull the latest upstream skills:

```bash
git submodule update --remote vendor/tstack
```

Then commit the bumped `vendor/tstack` pointer. If upstream adds a new skill, add a symlink for it in `skills/`:

```bash
ln -s ../vendor/tstack/skills/<name> skills/<name>
```
