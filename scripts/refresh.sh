#!/usr/bin/env bash
# Hourly refresh: restore saved state from the whale-data branch, catch up recent blocks,
# rebuild the dashboard JSON into $OUT, and save the state back to whale-data.
#   OUT=/tmp/whale-out scripts/refresh.sh
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=${OUT:-out}
STATE=$(mktemp -d)

git fetch -q origin whale-data:refs/remotes/origin/whale-data
git worktree add -q -f "$STATE/wt" origin/whale-data
mkdir -p data
cp "$STATE"/wt/data/* data/

uv run --frozen python scripts/backfill.py --days 2 --out data/blocks.csv --workers 4
uv run --frozen python scripts/build_dashboard.py --data data --out "$OUT"

cp data/blocks.csv data/hl_state.json data/hl_history.csv "$STATE/wt/data/"
cd "$STATE/wt"
git add data
git -c user.name="whale-watch bot" -c user.email="noreply@anthropic.com" \
  commit -q -m "Hourly data refresh $(date -u +%Y-%m-%dT%H:%MZ)"
for i in 1 2 3 4; do git -c push.negotiate=true push -q origin HEAD:whale-data && break || sleep $((2**i)); done
cd - >/dev/null
git worktree remove --force "$STATE/wt"
echo "refreshed: $(ls "$OUT")"
