---
name: docs-sync
description: Audit a repository's documentation (README, AGENTS.md, CLAUDE.md, CONTRIBUTING, docs/) against the actual code and fix whatever is stale — file paths, dependencies, commands and scripts, CI and deployment behavior, auth and architecture, required environment variables, and test configuration. Use when the user asks to update, sync, refresh, verify or audit docs, or after a change that likely made docs inaccurate.
---

# docs-sync

Keep documentation true to the code. The code is the source of truth: when a doc and the code disagree, change the doc. Never change code to match docs, and never invent facts the code does not support.

## Workflow

### 1. Discover

Run `scripts/find-docs.sh [repo-root]` (relative to this skill's directory). It lists every doc file and the config files you will verify against. Also glance at the top-level layout. Read every doc file listed, in full. If the user named specific files or a scope, restrict to that; otherwise cover all of them.

### 2. Extract claims

For each doc, list the checkable claims it makes. Ignore prose that is opinion or intent; focus on facts that can go stale. Work through the categories below.

### 3. Verify each claim against the code

Check the source, don't assume. Use Grep/Read; run read-only commands (`--help`, `--list`, `git ls-files`) only when safe. Do not run deploys, migrations, installs or anything with side effects.

| Category | Verify against |
|---|---|
| **File and directory paths** | Every path, glob and tree diagram: confirm it exists (`ls`, `git ls-files`). Find renamed/moved targets with `git log --diff-filter=R --name-status` or by searching for the basename. Check that described directory contents match. |
| **Dependencies** | Manifests and lockfiles (`package.json`, `pyproject.toml`, `requirements*.txt`, `go.mod`, `Cargo.toml`, ...). Check named libraries/frameworks are still present, removed ones are gone, and stated runtime versions (Node, Python, Go) match `engines`, `requires-python`, `.nvmrc`, `.python-version`, `.tool-versions`, Dockerfile base images, CI matrices. Also check the install command and package manager (npm vs pnpm vs yarn vs uv vs poetry) match the lockfile. |
| **Commands and scripts** | Every documented command must exist: `npm run X` → `scripts.X` in `package.json`; `make X` → Makefile target; `just`/`task`/`tox -e`/`nox -s` targets; `python -m pkg`, `manage.py` subcommands, CLI entry points (`[project.scripts]`, `bin`). Confirm flags and what the script actually does. Add important undocumented scripts only if the doc is meant to be a full list. |
| **CI and deployment behavior** | `.github/workflows/*`, `.gitlab-ci.yml`, `.circleci`, `Jenkinsfile`, Dockerfile, compose, `vercel.json`/`fly.toml`/`netlify.toml`/Terraform/Helm/Procfile. Check triggers (push, PR, tag, schedule), branches, jobs and their order, what gates a deploy, target environments, build/release commands, and required checks. |
| **Auth and architecture** | Entry points, module/package layout, service boundaries, data stores, queues, and external services actually imported or configured. For auth: the real mechanism (session, JWT, OAuth/OIDC provider, API keys, middleware/guards/decorators), where it is enforced, and roles/scopes. Update diagrams and component lists that name things that no longer exist. |
| **Environment variables** | Build the real list from code: `os.environ`, `os.getenv`, `process.env`, `import.meta.env`, `env::var`, `os.Getenv`, pydantic `BaseSettings` fields (env name = field name plus any `env_prefix`/alias), Django/Flask `settings.py` and other config modules, `.env.example`, Dockerfile `ENV`/`ARG`, compose `environment`, CI `env`/`secrets`, deploy manifests. Diff against documented variables: add missing **required** ones (no default), remove ones nothing reads, fix names and note defaults and which are secrets. Never write real secret values into docs. |
| **Testing configuration** | Runner and config (`pytest.ini`/`pyproject` `[tool.pytest]`, `conftest.py`, `jest`/`vitest`/`playwright` config, `tox`, `go test` flags), test directory layout, markers/tags, coverage thresholds, required services (DB, Redis, docker), fixtures/env needed, and the exact command CI runs. |

### 3b. Flag problematic code

While verifying, you will read code that is itself misleading. **Do not fix it** (docs-sync only edits docs); record each case with `path:line` and a one-line reason for the report. Look for:

- **Dead or stale comments**: comments, docstrings and TODO/FIXME notes describing behavior the code no longer has, referencing removed functions, files or flags, or commented-out code blocks.
- **Descriptions that contradict behavior**: a docstring, `--help` text, config comment, type hint, or function/variable name that says one thing while the code does another (e.g. "retries 3 times" but the loop runs once; `is_admin` that checks a different role).
- **Dead configuration**: env vars, settings, scripts, Makefile/npm targets, CI jobs or dependencies that are defined but never used, or used but never defined.
- **Unreachable or unused code**: functions, routes, modules or feature flags nothing calls; branches that can never execute.
- **Docs-versus-code conflicts you can't resolve**: when it's unclear which side is wrong (the code may be the bug, e.g. a missing auth check that the docs say exists), flag it rather than rewriting the doc to bless questionable behavior.
- **Security-relevant mismatches**: documented auth, validation or secret handling that the code doesn't actually enforce.

Only flag things you verified by reading the code. Mark confidence if unsure.

Also check, where relevant: linters/formatters/type checkers and pre-commit hooks, Docker run instructions, ports, and stated versions or badges.

### 4. Update

- Edit only what is verifiably wrong, missing, or misleading. Preserve each file's voice, structure, headings and formatting; make minimal diffs.
- Fix instruction files (`AGENTS.md`, `CLAUDE.md`) with extra care: they steer agents, so wrong commands or paths there cause real damage. Keep them terse.
- If one fact appears in several docs, fix all occurrences consistently.
- If a doc points at something you cannot confirm either way (e.g. an external service, a private dashboard), leave it and list it in the report instead of guessing.
- Remove references to deleted things rather than leaving stubs. Don't add new doc files unless the user asks; if essential docs are absent entirely (e.g. no env var docs at all), say so and propose it instead.
- Don't touch generated files, changelogs of past releases, or vendored docs.

### 5. Report

Finish with a concise summary:

1. **Updated**: per file, each change as "was → now" and the code location that justified it (`path:line`).
2. **Unverified**: claims you couldn't check and why.
3. **Gaps**: important things the code has that no doc mentions (env vars, commands, CI gates) and where you recommend documenting them.
4. **Code issues flagged**: the problematic code from step 3b, as `path:line` plus reason, ordered by severity (security-relevant first). Left unmodified.

Do not commit unless the user asks.

## Quality bar

- Every edit is backed by something you read in the code this session.
- Commands in docs should be copy-pasteable and correct for the repo's actual package manager and layout.
- If everything is already accurate, say so; don't make cosmetic edits to justify the run.
