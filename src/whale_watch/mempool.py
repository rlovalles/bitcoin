"""Small client for the public mempool.space REST API (no API key needed)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

DEFAULT_BASE_URL = "https://mempool.space/api"
SATS_PER_BTC = 100_000_000


@dataclass(frozen=True)
class Block:
    hash: str
    height: int
    timestamp: int
    tx_count: int


@dataclass(frozen=True)
class Tx:
    """A transaction as listed in a block summary.

    ``value_sats`` is the sum of all outputs, which includes change sent back
    to the sender, so it overstates the amount that actually changed hands.
    """

    txid: str
    value_sats: int
    fee_sats: int
    block_height: int

    @property
    def value_btc(self) -> float:
        return self.value_sats / SATS_PER_BTC


class MempoolClient:
    def __init__(self, base_url: str = DEFAULT_BASE_URL, client: httpx.Client | None = None):
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=20.0)

    def _get(self, path: str):
        resp = self._client.get(f"{self.base_url}{path}")
        resp.raise_for_status()
        return resp.json()

    def recent_blocks(self, count: int = 6) -> list[Block]:
        """The newest blocks, newest first (the API returns 15 at most per call)."""
        data = self._get("/v1/blocks")
        return [
            Block(hash=b["id"], height=b["height"], timestamp=b["timestamp"], tx_count=b["tx_count"])
            for b in data[:count]
        ]

    def block_txs(self, block: Block) -> list[Tx]:
        data = self._get(f"/v1/block/{block.hash}/summary")
        return [
            Tx(txid=t["txid"], value_sats=t["value"], fee_sats=t.get("fee", 0), block_height=block.height)
            for t in data
        ]

    def btc_usd(self) -> float:
        return float(self._get("/v1/prices")["USD"])
