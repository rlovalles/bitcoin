"""Build the whale dashboard's data files.

    uv run python scripts/build_dashboard.py --data data --out out

Reads data/blocks.csv (from scripts/backfill.py), fetches Hyperliquid whale positions and the
OKX BTC futures order book, keeps running state in data/, and writes one {rows, meta} JSON
file per dashboard dataset to out/.

Scores run from 0 to 1: the share of past days (or past hourly snapshots) whose value was at
or below the current one, so 0.9 means "higher than 90% of the last year".
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from bisect import bisect_left, bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import mean

import httpx

HL_INFO = "https://api.hyperliquid.xyz/info"
HL_LEADERBOARD = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"
OKX = "https://www.okx.com/api/v5"
MEMPOOL = "https://mempool.space/api"

WHALE_ACCOUNT_USD = 1_000_000  # Hyperliquid accounts worth at least this are scanned
WHALE_POSITION_USD = 100_000  # and BTC positions at least this big count as whale positions
BUCKETS = [("$100K–$500K", 100e3, 500e3), ("$500K–$1M", 500e3, 1e6), ("$1M–$50M", 1e6, 50e6), (">$50M", 50e6, float("inf"))]
LARGE_ORDER_USD = 1_000_000
HISTORY_DAYS = 365  # rolling window of past days used for scoring
LEVELS = [(0.7, "High"), (0.5, "Elevated"), (0.4, "Slightly elevated"), (0.2, "Normal"), (0.0, "Low")]

client = httpx.Client(timeout=60)
NOW = datetime.now(timezone.utc)


def level(score: float | None) -> str | None:
    if score is None:
        return None
    return next(name for floor, name in LEVELS if score >= floor)


def percentile(history: list[float], value: float) -> float:
    """Share of history at or below value."""
    s = sorted(history)
    return round(bisect_right(s, value) / len(s), 3) if s else None


def retry(fn, *a, **kw):
    for attempt in range(8):
        try:
            r = fn(*a, **kw)
            if r.status_code == 200:
                return r.json()
            if r.status_code not in (429, 500, 502, 503, 504):
                r.raise_for_status()
        except httpx.TransportError:
            pass
        time.sleep(2**attempt)
    raise RuntimeError("request kept failing")


# ---------- on-chain transfers ----------

def daily_from_blocks(blocks_csv: Path) -> tuple[list[dict], list[dict]]:
    """Daily totals for complete UTC days, plus the block rows of the last 24 hours."""
    days: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    rows = []
    with blocks_csv.open() as f:
        for r in csv.DictReader(f):
            rows.append(r)
            d = days[r["time"][:10]]
            d["blocks"] += 1
            d["price_sum"] += float(r["price_usd"])
            for k in ("tx_count", "n_100k", "n_1m", "n_10m", "n_100btc"):
                d[k] += int(r[k])
            for k in ("total_btc", "vol_100k_btc", "vol_1m_btc", "vol_10m_btc", "vol_100btc"):
                d[k] += float(r[k])
            for k in ("100k", "1m", "10m"):
                d[f"vol_{k}_usd"] += float(r[f"vol_{k}_btc"]) * float(r["price_usd"])
    today = NOW.strftime("%Y-%m-%d")
    first = min(days) if days else None
    oldest = (NOW - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    daily = []
    for day in sorted(days):
        d = days[day]
        if day == today or day == first or day < oldest or d["blocks"] < 100:  # partial or out-of-window days
            continue
        daily.append(
            {
                "date": day,
                "price_usd": round(d["price_sum"] / d["blocks"], 2),
                "blocks": int(d["blocks"]),
                "tx_count": int(d["tx_count"]),
                "n_100k": int(d["n_100k"]),
                "n_1m": int(d["n_1m"]),
                "n_10m": int(d["n_10m"]),
                "vol_100k_usd": round(d["vol_100k_usd"]),
                "vol_1m_usd": round(d["vol_1m_usd"]),
                "vol_10m_usd": round(d["vol_10m_usd"]),
                "total_btc": round(d["total_btc"], 2),
                "n_100btc": int(d["n_100btc"]),
                "vol_100btc": round(d["vol_100btc"], 2),
            }
        )
    cutoff = NOW.timestamp() - 86400
    last24 = [r for r in rows if datetime.fromisoformat(r["time"]).timestamp() >= cutoff]
    return daily, last24


def transfer_metrics(daily: list[dict], last24: list[dict]) -> list[dict]:
    def stats(n100, n1m, n10m, v100, v1m):
        return {
            "count_100k": n100,
            "count_1m": n1m,
            "share_1m": n1m / n100 if n100 else 0,
            "avg_100k": v100 / n100 if n100 else 0,
            "avg_1m": v1m / n1m if n1m else 0,
            "volume_100k": v100,
            "count_10m": n10m,
        }

    hist = [stats(d["n_100k"], d["n_1m"], d["n_10m"], d["vol_100k_usd"], d["vol_1m_usd"]) for d in daily]
    cur = stats(
        sum(int(r["n_100k"]) for r in last24),
        sum(int(r["n_1m"]) for r in last24),
        sum(int(r["n_10m"]) for r in last24),
        sum(float(r["vol_100k_btc"]) * float(r["price_usd"]) for r in last24),
        sum(float(r["vol_1m_btc"]) * float(r["price_usd"]) for r in last24),
    )
    spec = [
        ("count_100k", "Whale transaction count, $100K+", "count", True),
        ("count_1m", "Whale transaction count, $1M+", "count", True),
        ("share_1m", "$1M+ share of $100K+ transactions", "share", True),
        ("avg_100k", "Average whale transaction size, $100K+", "usd", True),
        ("avg_1m", "Average whale transaction size, $1M+", "usd", True),
        ("volume_100k", "Whale transaction volume, $100K+", "usd", False),
        ("count_10m", "Whale transaction count, $10M+", "count", False),
    ]
    rows = [
        {
            "group": "transactions",
            "metric": key,
            "label": label,
            "unit": unit,
            "weighted": weighted,
            "value": round(cur[key], 4),
            "score": percentile([h[key] for h in hist], cur[key]),
        }
        for key, label, unit, weighted in spec
    ]
    # Same transactions sized in BTC instead of dollars, so a falling price doesn't hide them.
    btc_cur = {"count_100btc": sum(int(r["n_100btc"]) for r in last24), "volume_100btc": sum(float(r["vol_100btc"]) for r in last24)}
    btc_hist = {"count_100btc": [d["n_100btc"] for d in daily], "volume_100btc": [d["vol_100btc"] for d in daily]}
    for key, label, weighted in (("count_100btc", "Whale transaction count, 100+ BTC", True), ("volume_100btc", "Whale transaction volume, 100+ BTC (in BTC)", False)):
        rows.append({"group": "btc_size", "metric": key, "label": label, "unit": "count", "weighted": weighted,
                     "value": round(btc_cur[key], 4), "score": percentile(btc_hist[key], btc_cur[key])})
    return rows


# ---------- Hyperliquid positioning ----------

def hyperliquid_positions(workers: int = 4) -> tuple[list[dict], float]:
    board = retry(client.get, HL_LEADERBOARD)["leaderboardRows"]
    accounts = [r["ethAddress"] for r in board if float(r["accountValue"]) >= WHALE_ACCOUNT_USD]

    def one(addr):
        state = retry(client.post, HL_INFO, json={"type": "clearinghouseState", "user": addr})
        for ap in state.get("assetPositions", []):
            p = ap["position"]
            if p["coin"] == "BTC" and float(p["positionValue"]) >= WHALE_POSITION_USD:
                return {
                    "address": addr,
                    "side": "long" if float(p["szi"]) > 0 else "short",
                    "value_usd": float(p["positionValue"]),
                    "margin_usd": float(p["marginUsed"]),
                    "pnl_usd": float(p["unrealizedPnl"]),
                    "funding_usd": float(p.get("cumFunding", {}).get("sinceOpen", 0)),
                }
        return None

    with ThreadPoolExecutor(workers) as pool:
        positions = [p for p in pool.map(one, accounts) if p]
    return positions, len(accounts)


def hl_summary(positions: list[dict], scanned: int) -> dict:
    out = {"wallets": len(positions), "accounts_scanned": scanned}
    for key in ("value_usd", "margin_usd", "pnl_usd", "funding_usd"):
        name = key.replace("_usd", "")
        out[f"{name}_long"] = round(sum(p[key] for p in positions if p["side"] == "long"))
        out[f"{name}_short"] = round(sum(p[key] for p in positions if p["side"] == "short"))
        out[f"{name}_total"] = out[f"{name}_long"] + out[f"{name}_short"]
    out["long_share"] = round(out["value_long"] / out["value_total"], 4) if out["value_total"] else None
    return out


def hl_buckets(positions: list[dict]) -> list[dict]:
    rows = []
    for name, lo, hi in BUCKETS:
        inb = [p for p in positions if lo <= p["value_usd"] < hi]
        long_usd = sum(p["value_usd"] for p in inb if p["side"] == "long")
        short_usd = sum(p["value_usd"] for p in inb if p["side"] == "short")
        total = long_usd + short_usd
        rows.append(
            {
                "bucket": name,
                "wallets": len(inb),
                "long_usd": round(long_usd),
                "short_usd": round(short_usd),
                "total_usd": round(total),
                "long_share": round(long_usd / total, 4) if total else None,
            }
        )
    return rows


def hl_activity(prev: dict, positions: list[dict], keep: list[dict]) -> list[dict]:
    """Opens, closes, flips and big size changes between the previous snapshot and this one."""
    now = {p["address"]: p for p in positions}
    stamp = NOW.isoformat(timespec="seconds")
    new = []

    def add(addr, action, value):
        new.append({"time": stamp, "wallet": addr[:6] + "…" + addr[-4:], "action": action, "value_usd": round(value)})

    if prev:
        for addr, p in now.items():
            q = prev.get(addr)
            side = p["side"].title()
            if q is None:
                add(addr, f"Open {side}", p["value_usd"])
            elif q["side"] != p["side"]:
                add(addr, f"Close {q['side'].title()}", q["value_usd"])
                add(addr, f"Open {side}", p["value_usd"])
            else:
                change = p["value_usd"] - q["value_usd"]
                if abs(change) >= WHALE_POSITION_USD and abs(change) >= 0.25 * q["value_usd"]:
                    add(addr, f"{'Add to' if change > 0 else 'Reduce'} {side}", abs(change))
        for addr, q in prev.items():
            if addr not in now:
                add(addr, f"Close {q['side'].title()}", q["value_usd"])
    new.sort(key=lambda r: r["value_usd"], reverse=True)
    return (new + keep)[:100]


# ---------- OKX large orders ----------

def okx_large_orders() -> tuple[list[dict], float]:
    ct = float(retry(client.get, f"{OKX}/public/instruments", params={"instType": "SWAP", "instId": "BTC-USDT-SWAP"})["data"][0]["ctVal"])
    book = retry(client.get, f"{OKX}/market/books-full", params={"instId": "BTC-USDT-SWAP", "sz": "5000"})["data"][0]
    mid = (float(book["bids"][0][0]) + float(book["asks"][0][0])) / 2
    rows = []
    for side, levels in (("bid", book["bids"]), ("ask", book["asks"])):
        for px, sz, *_ in levels:
            usd = float(px) * float(sz) * ct
            if usd >= LARGE_ORDER_USD:
                rows.append({"side": side, "price": float(px), "value_usd": round(usd), "distance_pct": round((float(px) / mid - 1) * 100, 3), "mid_price": round(mid, 1)})
    return rows, mid


# ---------- main ----------

def price_cycles() -> tuple[list[dict], list[dict]]:
    """Daily BTC price since 2010 and its cycle highs and lows.

    A cycle high (low) is the highest (lowest) price within a year either side of it.
    mempool.space has weekly prices before 2023, so older points are weekly closes.
    """
    prices = retry(client.get, MEMPOOL + "/v1/historical-price", params={"currency": "USD"})["prices"]
    by_day: dict = {}
    for p in sorted(prices, key=lambda p: p["time"]):
        by_day[datetime.fromtimestamp(p["time"], timezone.utc).date()] = float(p["USD"])
    days = sorted(by_day)
    price = [by_day[d] for d in days]
    window = timedelta(days=365)
    points: list[dict] = []
    for i, d in enumerate(days):
        lo, hi = bisect_left(days, d - window), bisect_right(days, d + window)
        for kind, extreme in (("high", max), ("low", min)):
            if price[i] != extreme(price[lo:hi]):
                continue
            if points and points[-1]["kind"] == kind:  # keep the more extreme of two in a row
                if (price[i] > points[-1]["price"]) == (kind == "high"):
                    points[-1] = {"date": d, "price": price[i], "kind": kind}
            else:
                points.append({"date": d, "price": price[i], "kind": kind})
    cycles = []
    for k, pt in enumerate(points):
        prev = points[k - 1] if k else None
        settled = (days[-1] - pt["date"]) >= window
        name = "Euphoric high" if pt["kind"] == "high" else "Apathetic low"
        cycles.append(
            {
                "date": pt["date"].isoformat(),
                "price_usd": pt["price"],
                "kind": pt["kind"],
                "label": name if settled else f"{name} so far",
                "settled": settled,
                "change_pct": round((pt["price"] / prev["price"] - 1) * 100, 1) if prev else None,
                "days_since_prev": (pt["date"] - prev["date"]).days if prev else None,
            }
        )
    history = [{"date": d.isoformat(), "price_usd": by_day[d]} for d in days]
    return history, cycles


def write(out: Path, name: str, rows, meta):
    (out / name).write_text(json.dumps({"rows": rows, "meta": meta}))
    print(f"{name}: {len(rows)} rows")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data")
    ap.add_argument("--out", default="out")
    args = ap.parse_args()
    data, out = Path(args.data), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = NOW.isoformat(timespec="seconds")
    code = Path(__file__).read_text()
    base_meta = [{"label": "build_dashboard.py", "value": code, "type": "code", "lang": "python"}, {"label": "Built at", "value": stamp}]

    daily, last24 = daily_from_blocks(data / "blocks.csv")
    metrics = transfer_metrics(daily, last24)

    positions, scanned = hyperliquid_positions()
    summary = hl_summary(positions, scanned)
    state_file, hist_file = data / "hl_state.json", data / "hl_history.csv"
    state = json.loads(state_file.read_text()) if state_file.exists() else {"positions": {}, "activity": []}
    activity = hl_activity(state["positions"], positions, state["activity"])
    state_file.write_text(json.dumps({"positions": {p["address"]: p for p in positions}, "activity": activity}))

    snapshots = []
    if hist_file.exists():
        with hist_file.open() as f:
            snapshots = list(csv.DictReader(f))
    snap = {"time": stamp, "long_share": summary["long_share"], "value_total": summary["value_total"], "wallets": summary["wallets"]}
    with hist_file.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(snap))
        if not snapshots:
            w.writeheader()
        w.writerow(snap)
    ready = len(snapshots) >= 24  # a day of hourly snapshots before scoring
    for key, label in (("long_share", "Whale long share of BTC positions"), ("value_total", "Total whale BTC position size")):
        metrics.append(
            {
                "group": "positioning",
                "metric": key,
                "label": label,
                "unit": "share" if key == "long_share" else "usd",
                "weighted": True,
                "value": summary[key],
                "score": percentile([float(h[key]) for h in snapshots if h[key]], summary[key]) if ready else None,
            }
        )

    groups = []
    for g, title in (("transactions", "Whale Transactions ($ size)"), ("btc_size", "Whale Transactions (BTC size)"), ("positioning", "Whale Positioning (Hyperliquid)")):
        scores = [m["score"] for m in metrics if m["group"] == g and m["weighted"] and m["score"] is not None]
        s = round(mean(scores), 3) if scores else None
        groups.append({"group": g, "title": title, "score": s, "level": level(s), "metrics": len(scores)})
    have = [g["score"] for g in groups if g["score"] is not None]
    overall = round(mean(have), 3) if have else None
    groups.insert(0, {"group": "overall", "title": "Whale Activity Score", "score": overall, "level": level(overall), "metrics": len(have)})

    orders, mid = okx_large_orders()
    history, cycles = price_cycles()

    hl_meta = base_meta + [{"label": "Input", "value": f"Hyperliquid leaderboard accounts worth ${WHALE_ACCOUNT_USD:,}+ ({scanned} scanned); BTC positions ${WHALE_POSITION_USD:,}+"}]
    write(out, "daily.json", daily, base_meta + [{"label": "Input", "value": "mempool.space block summaries and daily BTC price"}])
    write(out, "metrics.json", metrics, base_meta + [{"label": "Current window", "value": f"last 24 hours ({len(last24)} blocks) vs {len(daily)} past days; positioning vs {len(snapshots)} hourly snapshots"}])
    write(out, "scores.json", groups, base_meta)
    write(out, "hl_summary.json", [summary | {"time": stamp}], hl_meta)
    write(out, "hl_buckets.json", hl_buckets(positions), hl_meta)
    write(out, "hl_activity.json", activity, hl_meta + [{"label": "Note", "value": "Changes between hourly snapshots, not individual trades"}])
    write(out, "okx_orders.json", orders, base_meta + [{"label": "Input", "value": f"OKX BTC-USDT-SWAP order book, 5,000 levels per side; mid price {mid:,.1f}"}])
    px_meta = base_meta + [{"label": "Input", "value": "mempool.space historical BTC/USD prices (weekly before 2023, then daily)"}, {"label": "Cycle rule", "value": "A high or low is the highest or lowest price within 365 days either side; one not yet a year old is marked 'so far'"}]
    write(out, "btc_history.json", history, px_meta)
    write(out, "btc_cycles.json", cycles, px_meta)


if __name__ == "__main__":
    main()
