#!/usr/bin/env bash
set -euo pipefail

REPO_NAME="${1:-ollama-tool-agent}"
VISIBILITY="${2:-public}" # public or private
COMMIT_MESSAGE="${3:-Update Ollama tool agent}"

echo "== Ollama Tool Agent GitHub Push Helper =="
command -v git >/dev/null || { echo "git not found" >&2; exit 1; }
command -v gh >/dev/null || { echo "gh not found. Install from https://cli.github.com/" >&2; exit 1; }

gh auth status >/dev/null 2>&1 || gh auth login

[ -d .git ] || git init
git branch -M main
git add .
if [ -n "$(git status --porcelain)" ]; then
  git commit -m "$COMMIT_MESSAGE"
else
  echo "No file changes to commit."
fi

if git remote get-url origin >/dev/null 2>&1; then
  git push -u origin main
else
  if [ "$VISIBILITY" = "private" ]; then
    gh repo create "$REPO_NAME" --private --source=. --remote=origin --push
  else
    gh repo create "$REPO_NAME" --public --source=. --remote=origin --push
  fi
fi

echo "Done."
