# Enforcement recipes

Common kinds of prose rules and the cheapest check that replaces each one. Match by *kind* rather than exact wording. The examples are starting points, so confirm what the repo already uses before you add a tool.

Whatever the mechanism, write the error message as **rule + fix**: "Import from `@app/db` instead of `pg` directly: the wrapper adds tracing and pooling." An agent that trips the check reads that sentence at the moment it matters.

## Import and dependency boundaries
*"Don't import X from Y." "UI must not touch the DB." "Only `core/` may use `internal/`."*

| Ecosystem | Mechanism |
|---|---|
| TS/JS | ESLint `no-restricted-imports` / `import/no-restricted-paths`; dependency-cruiser for layer rules; package `exports` to hide internals |
| Python | import-linter contracts (`layers`, `forbidden`, `independence`); ruff `TID251` banned-api |
| Go | `internal/` directories (the compiler enforces them); depguard in golangci-lint |
| Rust | `pub(crate)` visibility; crate boundaries in a workspace; `clippy::disallowed_methods` / `disallowed_types` |
| JVM | ArchUnit tests; module-info `exports` |

## Banned APIs and preferred wrappers
*"Use our `http` client, not fetch." "Never call `datetime.now()` directly." "Use the logger, not print."*

- Lint ban: ESLint `no-restricted-globals` / `no-restricted-syntax`, ruff `TID251`, clippy `disallowed_methods`, forbidigo (Go).
- Better still, a **typed API**: make the wrapper the only exported way in and make the raw client private, so the right path is also the easy one.

## Type discipline
*"No `any`." "IDs are strings, don't mix user and org IDs." "Handle every status case."*

- Compiler strict flags: `strict`, `noImplicitAny`, `noUncheckedIndexedAccess`; mypy/pyright `strict`.
- Branded or newtype IDs (`type UserId = string & {__brand: 'UserId'}`, `NewType`, Rust newtypes).
- Exhaustiveness: `switch` + `never` check (TS), `match` with `assert_never` (Python), non-wildcard `match` (Rust).

## Input validation and contracts
*"All handlers validate input with zod/pydantic." "API responses match the OpenAPI spec."*

- Route-registration helper that **takes a schema as a required argument**, so a handler without validation doesn't type-check.
- Contract tests generated from the OpenAPI or JSON schema; a CI step that diffs the generated spec against the committed one.

## Naming, layout and file conventions
*"Components go in `src/components/<Name>/index.tsx`." "Test files end in `_test.go`." "One migration per file with a timestamp prefix."*

- ESLint `filenames`/`check-file` plugins, ruff `N` rules, or a 20-line CI script that walks the tree and fails with the expected path.
- Generators and scaffolds (`plop`, `cookiecutter`, a `make new-migration` target) so the right shape comes out by default.

## Process rules
*"Every migration must be reversible." "Update CHANGELOG for user-facing changes." "Regenerate the client after changing the schema."*

- Test: apply each migration up → down → up against a scratch DB.
- CI check: if `src/public-api/**` changed and `CHANGELOG.md` didn't, fail with the rule.
- Generated-file freshness: regenerate in CI and fail on `git diff --exit-code`.

## Tooling and command choices
*"Use pnpm, not npm." "Run `make check` before committing."*

- `packageManager` field + `only-allow` preinstall; Corepack.
- These claims usually **restate** the lockfile or Makefile. Check that first: deleting the line may be all that's needed.
- Pre-commit hooks or a CI step that runs the same target, so "remember to run X" becomes "X ran".

## Security and secrets
*"Never log tokens." "Don't commit .env."*

- Secret scanners in CI (gitleaks, trufflehog); a `.gitignore` entry plus a pre-commit check.
- Logger redaction built into the wrapper, with a test that logs a fake token and asserts it is masked.

## Style and formatting
*"2-space indent." "Sort imports." "Max line length 100."*

- These belong entirely to formatters (prettier, black/ruff format, gofmt, rustfmt) run in CI with `--check`. Delete any prose about them.

## Usually *not* enforceable (judgment: leave as text if it earns its place)
- Why a design was chosen and what was tried before ("we moved off Redis queues because of X").
- When to ask a human ("billing rounding changes need sign-off").
- Which of two valid approaches to prefer in an area where both type-check.
- Pointers to non-obvious things ("the real entry point is `cmd/worker`, not `main.go`"). Check first whether renaming the file would remove the need for the pointer.
