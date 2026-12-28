#!/bin/bash
set -e

HOOK_NAME="${1:-}"
if [ -z "$HOOK_NAME" ]; then
  exit 0
fi
shift

REPO_ROOT="$(git rev-parse --show-toplevel)"
REPO_HOOKS_DIR="$(cd "$REPO_ROOT/.github/hooks" && pwd -P)"
GIT_DIR_HOOKS="$(cd "$(git rev-parse --git-dir)" && pwd -P)/hooks"

GLOBAL_HOOKS_DIR="$(
  git config --global --path --get core.hooksPath 2>/dev/null \
    || git config --system --path --get core.hooksPath 2>/dev/null \
    || true
)"
if [ -z "$GLOBAL_HOOKS_DIR" ] || [ ! -d "$GLOBAL_HOOKS_DIR" ]; then
  exit 0
fi

GLOBAL_HOOKS_REAL="$(cd "$GLOBAL_HOOKS_DIR" && pwd -P)"
if [ "$GLOBAL_HOOKS_REAL" = "$REPO_HOOKS_DIR" ] || [ "$GLOBAL_HOOKS_REAL" = "$GIT_DIR_HOOKS" ]; then
  exit 0
fi

GLOBAL_HOOK="$GLOBAL_HOOKS_REAL/$HOOK_NAME"
if [ -x "$GLOBAL_HOOK" ]; then
  "$GLOBAL_HOOK" "$@"
fi
