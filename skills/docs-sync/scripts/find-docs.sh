#!/usr/bin/env bash
# List documentation files and likely source-of-truth config files in a repo.
# Usage: find-docs.sh [repo-root]   (defaults to the current directory)
set -euo pipefail
root="${1:-.}"
cd "$root"

prune=(-name .git -o -name node_modules -o -name .venv -o -name venv -o -name dist \
       -o -name build -o -name target -o -name __pycache__ -o -name vendor -o -name .next)

echo "## Documentation files"
find . \( "${prune[@]}" \) -prune -o -type f \( \
    -iname 'README*' -o -iname 'AGENTS.md' -o -iname 'CLAUDE.md' -o -iname 'GEMINI.md' \
    -o -iname 'CONTRIBUTING*' -o -iname 'ARCHITECTURE*' -o -iname 'DEPLOY*' \
    -o -iname 'SECURITY.md' -o -iname 'CHANGELOG*' -o -iname '.cursorrules' \
    -o -iname 'copilot-instructions.md' -o -iname '.env.example' -o -iname '.env.sample' \
    -o -path '*/docs/*.md' -o -path '*/docs/*.mdx' -o -path '*/docs/*.rst' \
  \) -print | sort

echo
echo "## Source-of-truth candidates (dependencies, scripts, CI, deploy, config, tests)"
find . \( "${prune[@]}" \) -prune -o -type f \( \
    -name package.json -o -name pyproject.toml -o -name setup.py -o -name setup.cfg \
    -o -name 'requirements*.txt' -o -name Pipfile -o -name go.mod -o -name Cargo.toml \
    -o -name Gemfile -o -name pom.xml -o -name 'build.gradle*' -o -name composer.json \
    -o -name Makefile -o -name justfile -o -name Taskfile.yml -o -name tox.ini -o -name noxfile.py \
    -o -name Dockerfile -o -name 'Dockerfile.*' -o -name 'docker-compose*.y*ml' -o -name 'compose*.y*ml' \
    -o -name '.pre-commit-config.yaml' -o -name '.tool-versions' -o -name .nvmrc -o -name .python-version \
    -o -name 'pytest.ini' -o -name 'conftest.py' -o -name 'jest.config.*' -o -name 'vitest.config.*' \
    -o -name 'playwright.config.*' -o -name 'settings.py' -o -name 'config.py' -o -name 'settings.*.py' \
    -o -name 'vercel.json' -o -name 'netlify.toml' -o -name 'fly.toml' -o -name 'Procfile' \
    -o -name 'app.yaml' -o -name 'serverless.y*ml' -o -name 'wrangler.toml' -o -name '*.tf' \
    -o -path './.github/workflows/*' -o -name '.gitlab-ci.yml' -o -name Jenkinsfile \
    -o -path './.circleci/config.yml' -o -path './.claude-plugin/*.json' -o -name 'hooks.json' \
  \) -print | sort

echo
echo "## Top-level layout"
ls -1A | grep -v '^\.git$' || true
