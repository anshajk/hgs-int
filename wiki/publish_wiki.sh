#!/usr/bin/env bash
# Syncs ./wiki/*.md to the GitHub Wiki repository (anshajk/hgs-int.wiki.git).
# Prerequisite: click "Create the first page" -> "Save Page" once at:
#   https://github.com/anshajk/hgs-int/wiki
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
REPO_URL="$(git -C "$HERE" remote get-url origin)"
WIKI_URL="${REPO_URL%.git}.wiki.git"

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if ! git clone --quiet "$WIKI_URL" "$TMP_DIR/wiki" 2>/dev/null; then
  echo "!! GitHub has not initialized $WIKI_URL yet." >&2
  echo "   1. Open ${REPO_URL%.git}/wiki in your browser" >&2
  echo "   2. Click 'Create the first page' -> 'Save Page' (any placeholder is fine)" >&2
  echo "   3. Re-run: $0" >&2
  exit 1
fi

cp "$HERE"/*.md "$TMP_DIR/wiki/"
cd "$TMP_DIR/wiki"
git add ./*.md
if git diff --cached --quiet; then
  echo "Wiki is already up to date."
  exit 0
fi
git commit -m "docs: publish Day 7 setup, local demos, and AWS deployment wiki"
git push origin HEAD
echo "Published wiki to ${REPO_URL%.git}/wiki"
