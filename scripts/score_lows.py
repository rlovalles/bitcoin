"""Whale Transactions score around past BTC lows, scored like the dashboard.

Each day is scored against the 365 days before it (not including it):
  - dashboard score: mean percentile of the five weighted dollar-tier metrics
  - BTC score: percentile of the count of transactions of 100 BTC or more
    (not tied to price level, so it shows whether whales really moved more)

    uv run python scripts/score_lows.py data/lows/2018.csv 2018-12-15
"""

from __future__ import annotations

import csv
import sys
from bisect import bisect_right
from collections import defaultdict
from datetime import date, timedelta

WEIGHTED = ["count_100k", "count_1m", "share_1m", "avg_100k", "avg_1m"]


def daily(path: str) -> dict[str, dict]:
    days: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    with open(path) as f:
        for r in csv.DictReader(f):
            d = days[r["time"][:10]]
            px = float(r["price_usd"])
            d["blocks"] += 1
            d["price"] += px
            d["n_100k"] += int(r["n_100k"])
            d["n_1m"] += int(r["n_1m"])
            d["n_100btc"] += int(r["n_100btc"])
            d["vol_100k_usd"] += float(r["vol_100k_btc"]) * px
            d["vol_1m_usd"] += float(r["vol_1m_btc"]) * px
    out = {}
    for day, d in sorted(days.items()):
        if d["blocks"] < 100:  # partial first/last day
            continue
        n100, n1m = d["n_100k"], d["n_1m"]
        out[day] = {
            "price": d["price"] / d["blocks"],
            "count_100k": n100,
            "count_1m": n1m,
            "share_1m": n1m / n100 if n100 else 0,
            "avg_100k": d["vol_100k_usd"] / n100 if n100 else 0,
            "avg_1m": d["vol_1m_usd"] / n1m if n1m else 0,
            "n_100btc": d["n_100btc"],
        }
    return out


def pct(hist: list[float], v: float) -> float:
    s = sorted(hist)
    return bisect_right(s, v) / len(s)


def scores(days: dict[str, dict], day: str) -> tuple[float, float, int] | None:
    d0 = date.fromisoformat(day)
    hist = [days[k] for k in days if d0 - timedelta(days=365) <= date.fromisoformat(k) < d0]
    if len(hist) < 300 or day not in days:
        return None
    cur = days[day]
    usd = sum(pct([h[m] for h in hist], cur[m]) for m in WEIGHTED) / len(WEIGHTED)
    btc = pct([h["n_100btc"] for h in hist], cur["n_100btc"])
    return usd, btc, len(hist)


def level(s: float) -> str:
    return "High" if s >= 0.7 else "Elevated" if s >= 0.5 else "Slightly elevated" if s >= 0.4 else "Normal" if s >= 0.2 else "Low"


def main() -> None:
    path, low = sys.argv[1], sys.argv[2]
    days = daily(path)
    d0 = date.fromisoformat(low)
    print(f"{path}: {len(days)} full days, {min(days)} to {max(days)}")
    print("date        price      $-tier score         100+ BTC score   100+ BTC txs")
    for off in range(-10, 11):
        day = (d0 + timedelta(days=off)).isoformat()
        s = scores(days, day)
        if not s:
            continue
        usd, btc, _ = s
        mark = "  <- low" if off == 0 else ""
        print(f"{day}  ${days[day]['price']:>9,.0f}  {usd:.2f} {level(usd):<17}  {btc:.2f} {level(btc):<9}  {days[day]['n_100btc']:>6}{mark}")


if __name__ == "__main__":
    main()
