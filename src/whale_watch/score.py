"""Whale activity score: how much of recent on-chain volume comes from very large transactions.

The score runs from 0 to 100 and is the average of two parts, each capped at 50:

* **Frequency**: whale transactions per block, against ``ref_count`` per block.
* **Dominance**: the share of all moved BTC that whale transactions account for,
  against ``ref_share``.

A transaction counts as a whale when its total output is at least ``threshold_btc``.
Calibrated on 15 blocks in Dec 2026 (median ~16 whales/block, ~65% share): a typical
block scores about 50 (Moderate). Retune if the baseline drifts.
"""

from __future__ import annotations

from dataclasses import dataclass

from .mempool import SATS_PER_BTC, Tx

DEFAULT_THRESHOLD_BTC = 100.0
DEFAULT_REF_COUNT = 40.0
DEFAULT_REF_SHARE = 1.0

LEVELS = [(80, "Extreme"), (60, "High"), (40, "Moderate"), (0, "Calm")]


@dataclass(frozen=True)
class WhaleScore:
    score: float
    level: str
    whale_count: int
    blocks: int
    whale_btc: float
    total_btc: float
    whales: list[Tx]

    @property
    def whales_per_block(self) -> float:
        return self.whale_count / self.blocks if self.blocks else 0.0

    @property
    def whale_share(self) -> float:
        return self.whale_btc / self.total_btc if self.total_btc else 0.0


def level_for(score: float) -> str:
    for floor, name in LEVELS:
        if score >= floor:
            return name
    return LEVELS[-1][1]


def whale_score(
    txs: list[Tx],
    blocks: int,
    threshold_btc: float = DEFAULT_THRESHOLD_BTC,
    ref_count: float = DEFAULT_REF_COUNT,
    ref_share: float = DEFAULT_REF_SHARE,
) -> WhaleScore:
    if blocks <= 0:
        raise ValueError("blocks must be positive")
    threshold_sats = threshold_btc * SATS_PER_BTC
    whales = sorted((t for t in txs if t.value_sats >= threshold_sats), key=lambda t: t.value_sats, reverse=True)
    whale_btc = sum(t.value_sats for t in whales) / SATS_PER_BTC
    total_btc = sum(t.value_sats for t in txs) / SATS_PER_BTC

    per_block = len(whales) / blocks
    share = whale_btc / total_btc if total_btc else 0.0
    frequency = 50 * min(per_block / ref_count, 1.0)
    dominance = 50 * min(share / ref_share, 1.0)
    score = round(frequency + dominance, 1)

    return WhaleScore(
        score=score,
        level=level_for(score),
        whale_count=len(whales),
        blocks=blocks,
        whale_btc=whale_btc,
        total_btc=total_btc,
        whales=whales,
    )
