"""How often a 0.9+ score on the 100+ BTC count lands near a price bottom.

Merges every per-block CSV (data/history, data/lows, data/blocks.csv), builds
daily totals, scores each day against the 365 days before it like the
dashboard does, then groups 0.9+ days into spikes (days within a week of
each other are one spike) and checks each one against the price around it.

    uv run python scripts/spike_check.py [threshold]
"""

from __future__ import annotations

import csv
import glob
import sys
from bisect import bisect_right, insort
from collections import defaultdict
from datetime import date, timedelta

# Cycle bottoms and the March 2020 crash low.
BOTTOMS = ["2011-11-18", "2015-01-14", "2018-12-15", "2020-03-12", "2022-11-21"]


def load() -> dict[str, dict]:
    seen: set[int] = set()
    days: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    files = sorted(glob.glob("data/history/*.csv")) + sorted(glob.glob("data/lows/*.csv")) + ["data/blocks.csv"]
    for path in files:
        with open(path) as f:
            for r in csv.DictReader(f):
                h = int(r["height"])
                if h in seen:
                    continue
                seen.add(h)
                d = days[r["time"][:10]]
                d["blocks"] += 1
                d["price"] += float(r["price_usd"] or 0)
                d["n_100btc"] += int(r["n_100btc"])
    out = {}
    for day, d in sorted(days.items()):
        if d["blocks"] < 50:  # partial or missing day
            continue
        out[day] = {"price": d["price"] / d["blocks"], "n": d["n_100btc"]}
    return out


def main() -> None:
    thr = float(sys.argv[1]) if len(sys.argv) > 1 else 0.9
    days = load()
    keys = sorted(days)
    print(f"{len(keys)} days, {keys[0]} to {keys[-1]}")

    # Rolling 365-day percentile of the 100+ BTC count.
    score: dict[str, float] = {}
    window: list[tuple[date, float]] = []
    sorted_vals: list[float] = []
    start = 0
    for k in keys:
        d0 = date.fromisoformat(k)
        while start < len(window) and window[start][0] < d0 - timedelta(days=365):
            v = window[start][1]
            sorted_vals.pop(bisect_right(sorted_vals, v) - 1)
            start += 1
        if len(sorted_vals) >= 300 and k >= "2011-01-01":
            score[k] = bisect_right(sorted_vals, days[k]["n"]) / len(sorted_vals)
        window.append((d0, days[k]["n"]))
        insort(sorted_vals, days[k]["n"])

    hot = [k for k in sorted(score) if score[k] >= thr]
    spikes: list[list[str]] = []
    for k in hot:
        if spikes and date.fromisoformat(k) - date.fromisoformat(spikes[-1][-1]) <= timedelta(days=7):
            spikes[-1].append(k)
        else:
            spikes.append([k])

    def price_window(k: str, lo: int, hi: int) -> list[float]:
        d0 = date.fromisoformat(k)
        out = []
        for off in range(lo, hi + 1):
            dk = (d0 + timedelta(days=off)).isoformat()
            if dk in days and days[dk]["price"] > 0:
                out.append(days[dk]["price"])
        return out

    print(f"\n{len(hot)} days at {thr}+ in {len(spikes)} spikes (scored days: {len(score)})\n")
    print("peak day    score  days  price      to bottom   next 90d low  next 90d high  near low?")
    near = 0
    for sp in spikes:
        peak = max(sp, key=lambda k: score[k])
        px = days[peak]["price"]
        d0 = date.fromisoformat(peak)
        dist = min(BOTTOMS, key=lambda b: abs((date.fromisoformat(b) - d0).days))
        gap = (date.fromisoformat(dist) - d0).days
        fwd = price_window(peak, 1, 90)
        if (date.fromisoformat(keys[-1]) - d0).days < 90:
            tail = "   too recent to judge"
        elif px > 0 and fwd:
            dn = min(fwd) / px - 1
            up = max(fwd) / px - 1
            # "near a low": price never fell more than 10% below it over the next 90 days
            is_low = dn > -0.10
            near += is_low
            tail = f"{dn:+7.0%}       {up:+7.0%}        {'yes' if is_low else 'no'}"
        else:
            tail = "   n/a (no price)"
        gtxt = f"{gap:+d}d to {dist}" if abs(gap) <= 30 else ""
        print(f"{peak}  {score[peak]:.2f}  {len(sp):4d}  {px:9,.0f}  {gtxt:22s} {tail}")

    last = date.fromisoformat(keys[-1])
    judged = [sp for sp in spikes if (last - date.fromisoformat(max(sp, key=lambda k: score[k]))).days >= 90]
    print(f"\nSpikes old enough to judge: {len(judged)}; price held within 10% over next 90 days: {near}")
    base = [k for k in score if (last - date.fromisoformat(k)).days >= 90 and days[k]["price"] > 0]
    base = [k for k in base if price_window(k, 1, 90)]
    held = sum(min(price_window(k, 1, 90)) / days[k]["price"] - 1 > -0.10 for k in base)
    print(f"Any random day for comparison: {held / len(base):.0%} held within 10% ({len(base)} days)")
    print("\nAround each bottom (best score within 14 days either side):")
    for b in BOTTOMS:
        d0 = date.fromisoformat(b)
        near_days = [(d0 + timedelta(days=o)).isoformat() for o in range(-14, 15)]
        sc = [(score[k], k) for k in near_days if k in score]
        if sc:
            s, k = max(sc)
            print(f"  {b}: max {s:.2f} on {k} ({(date.fromisoformat(k) - d0).days:+d}d), on the day {score.get(b, float('nan')):.2f}")
        else:
            print(f"  {b}: no data")


if __name__ == "__main__":
    main()
