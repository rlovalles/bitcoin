#!/usr/bin/env bash
# Download per-block whale stats for every gap in Bitcoin's history, in parallel chunks.
# Resumable: rerun it after a stop and each chunk picks up where it left off.
# Output: data/history/<chunk>.csv (data/lows/*.csv and data/blocks.csv cover the rest).
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/history
CHUNKS=(
  "2009-2011 2009-01-04 2011-12-31"
  "2012-2013 2012-01-01 2013-12-31"
  "2014-2015 2014-01-01 2015-12-31"
  "2016-2017 2016-01-01 2017-12-14"
  "2019 2019-01-16 2019-03-12"
  "2020-2021 2020-04-13 2021-11-20"
  "2023 2022-12-22 2023-12-31"
  "2024-2025 2024-01-01 ${LAST_DAY:-2025-12-06}"
)
for spec in "${CHUNKS[@]}"; do
  set -- $spec
  (
    grep -q FINISHED "data/history/$1.log" 2>/dev/null && exit 0
    until uv run --frozen python scripts/backfill.py --from "$2" --to "$3" \
        --out "data/history/$1.csv" --workers 4 >> "data/history/$1.log" 2>&1; do sleep 30; done
    echo FINISHED >> "data/history/$1.log"
  ) &
done
wait
tail -qn 1 data/history/*.log
