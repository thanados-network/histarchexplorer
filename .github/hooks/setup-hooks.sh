#!/bin/bash
# ===========================================================
# HistArch hook setup script
# Configures repo-local Git hooks (.github/hooks) and fallback
# symlinks in .git/hooks/, while chaining global core.hooksPath
# ===========================================================

set -e

REPO_ROOT="$(git rev-parse --show-toplevel 2>/dev/null || echo "")"
if [ -z "$REPO_ROOT" ]; then
  echo "❌ Not inside a git repository."
  exit 1
fi

HOOK_SRC_DIR="$REPO_ROOT/.github/hooks"
HOOK_DEST_DIR="$REPO_ROOT/.git/hooks"

echo "🔧 Configuring Git hooks from $HOOK_SRC_DIR"

chmod +x "$HOOK_SRC_DIR/_chain_global_hook.sh" "$HOOK_SRC_DIR/setup-hooks.sh"

HOOKS=("post-checkout" "post-merge" "pre-commit")

for hook in "${HOOKS[@]}"; do
  SRC="$HOOK_SRC_DIR/$hook"
  DEST="$HOOK_DEST_DIR/$hook"

  if [ -f "$SRC" ]; then
    echo "➡️  Enabling $hook hook..."
    chmod +x "$SRC"
    if [ -d "$HOOK_DEST_DIR" ]; then
      ln -sf "../../.github/hooks/$hook" "$DEST"
    fi
  else
    echo "⚠️  Hook file $SRC not found, skipping."
  fi
done

git config --local core.hooksPath .github/hooks

GLOBAL_HOOKS_DIR="$(git config --global --path --get core.hooksPath 2>/dev/null || true)"
if [ -n "$GLOBAL_HOOKS_DIR" ]; then
  echo "🔗 Global core.hooksPath ($GLOBAL_HOOKS_DIR) will be chained automatically."
fi

echo "✅ Git hooks installed successfully (local core.hooksPath = .github/hooks)!"
