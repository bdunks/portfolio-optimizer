#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
# Reserve the checkout even if Python or npm is unavailable.
mkdir -p .local
exec 9<.local
flock -n 9
stage=$(mktemp -d "$PWD/.local/setup.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT

if [[ -f .local/storage.toml ]]; then
  (cd backend && python3 -m scripts.setup_worktree "$stage")
  exit 0
fi

(cd frontend && npm ci) &
npm_pid=$!
status=0
(cd backend && python3 -m scripts.setup_worktree "$stage") || status=$?
wait "$npm_pid" || status=$?
if ((status != 0)); then exit "$status"; fi

# Publish the ready marker only after both jobs succeed.
mv "$stage/data" "$stage/state" .local/
mv "$stage/storage.toml" .local/
echo "Worktree snapshot ready. Live order placement disabled."
