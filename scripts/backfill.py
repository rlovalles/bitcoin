"""Download whale statistics for every block in a height range from mempool.space.

Resumable: blocks already in the output CSV are skipped, so it can be stopped and rerun.

    uv run python scripts/backfill.py --days 365            # last year up to the tip
    uv run python scripts/backfill.py --days 1              # just catch up recent blocks
    uv run python scripts/backfill.py --from 2017-12-01 --to 2019-01-15 --out data/lows/2018.csv

One row per block: USD whale tiers use that day's BTC price from mempool.space.
"""

from __future__ import annotations

import argparse
import csv
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import httpx

API = "https://mempool.space/api"
SATS = 100_000_000
BLOCKS_PER_DAY = 144
USD_TIERS = {"100k": 100_000, "1m": 1_000_000, "10m": 10_000_000}
BTC_WHALE = 100  # the original 100 BTC definition, kept for the existing score
FIELDS = (
    ["height", "time", "price_usd", "tx_count", "total_btc", "max_tx_btc", "n_100btc", "vol_100btc"]
    + [f"n_{k}" for k in USD_TIERS]
    + [f"vol_{k}_btc" for k in USD_TIERS]
)

client = httpx.Client(timeout=60)
_price_cache: dict[str, float] = {}
_lock = threading.Lock()


def get(path: str, **params):
    for attempt in range(8):
        try:
            r = client.get(API + path, params=params or None)
        except httpx.HTTPError:
            time.sleep(2**attempt)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(int(r.headers.get("retry-after", 0)) or 2**attempt)
            continue
        r.raise_for_status()
    raise RuntimeError(f"giving up on {path}")


def price_for(ts: int) -> float:
    day = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    with _lock:
        if day in _price_cache:
            return _price_cache[day]
    prices = get("/v1/historical-price", currency="USD", timestamp=ts)["prices"]
    price = float(prices[0]["USD"])
    with _lock:
        _price_cache[day] = price
    return price


def height_at(date: str, end_of_day: bool = False) -> int:
    """Height of the last block mined before the start (or end) of a UTC date."""
    ts = int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp()) + (86399 if end_of_day else 0)
    return int(get(f"/v1/mining/blocks/timestamp/{ts}")["height"])


def block_row(b: dict) -> dict:
    txs = get(f"/v1/block/{b['id']}/summary")
    price = price_for(b["timestamp"])
    values = [t["value"] / SATS for t in txs]
    row = {
        "height": b["height"],
        "time": datetime.fromtimestamp(b["timestamp"], timezone.utc).isoformat(),
        "price_usd": price,
        "tx_count": len(values),
        "total_btc": round(sum(values), 4),
        "max_tx_btc": round(max(values, default=0), 4),
        "n_100btc": sum(v >= BTC_WHALE for v in values),
        "vol_100btc": round(sum(v for v in values if v >= BTC_WHALE), 4),
    }
    for k, usd in USD_TIERS.items():
        big = [v for v in values if v * price >= usd]
        row[f"n_{k}"] = len(big)
        row[f"vol_{k}_btc"] = round(sum(big), 4)
    return row


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=float, default=365)
    ap.add_argument("--out", default="data/blocks.csv")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--from", dest="date_from", help="first UTC date (YYYY-MM-DD) instead of --days")
    ap.add_argument("--to", dest="date_to", help="last UTC date (YYYY-MM-DD), default today")
    args = ap.parse_args()

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done: set[int] = set()
    if out.exists():
        with out.open() as f:
            done = {int(r["height"]) for r in csv.DictReader(f)}

    tip = int(client.get(API + "/blocks/tip/height").text)
    start = tip - int(args.days * BLOCKS_PER_DAY) + 1
    if args.date_from:
        start = height_at(args.date_from) + 1
    if args.date_to:
        tip = min(tip, height_at(args.date_to, end_of_day=True))
    todo = [h for h in range(start, tip + 1) if h not in done]
    todo_set = set(todo)
    print(f"tip {tip}, range {start}-{tip}, {len(todo)} blocks to fetch", flush=True)

    new_file = not out.exists()
    f = out.open("a", newline="")
    writer = csv.DictWriter(f, fieldnames=FIELDS)
    if new_file:
        writer.writeheader()

    t0, n = time.time(), 0
    # Walk down from the top of each 15-block page, newest pages first.
    pages = sorted({h + (14 - (h - start) % 15) for h in todo}, reverse=True)
    with ThreadPoolExecutor(args.workers) as pool:
        for top in pages:
            page = [b for b in get(f"/v1/blocks/{min(top, tip)}") if b["height"] in todo_set]
            todo_set.difference_update(b["height"] for b in page)
            for row in pool.map(block_row, page):
                with _lock:
                    writer.writerow(row)
                    n += 1
            f.flush()
            if n and n % 300 < len(page):
                rate = n / (time.time() - t0) * 60
                left = (len(todo) - n) / rate if rate else 0
                print(f"{n}/{len(todo)} blocks, {rate:.0f}/min, ~{left:.0f} min left", flush=True)
    f.close()
    print(f"done: {n} blocks in {(time.time() - t0) / 60:.1f} min", flush=True)


if __name__ == "__main__":
    sys.exit(main())
