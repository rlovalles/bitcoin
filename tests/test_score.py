import json

import httpx
import pytest

from whale_watch.mempool import SATS_PER_BTC, Block, MempoolClient, Tx
from whale_watch.score import level_for, whale_score


def tx(btc: float, height: int = 1) -> Tx:
    return Tx(txid=f"{btc}-{height}", value_sats=int(btc * SATS_PER_BTC), fee_sats=0, block_height=height)


def test_no_whales_scores_zero():
    r = whale_score([tx(1), tx(5)], blocks=1)
    assert r.score == 0
    assert r.level == "Calm"


def test_score_combines_frequency_and_dominance():
    # 20 whales in 1 block -> frequency 25 of 50; whales are 2000 of 4000 BTC -> dominance 25 of 50
    txs = [tx(100)] * 20 + [tx(50)] * 40
    r = whale_score(txs, blocks=1)
    assert r.whale_count == 20
    assert r.whale_share == pytest.approx(0.5)
    assert r.score == 50
    assert r.level == "Moderate"


def test_score_is_capped_at_100():
    assert whale_score([tx(1000)] * 50, blocks=1).score == 100


def test_whales_sorted_largest_first_and_threshold_respected():
    r = whale_score([tx(150), tx(99.99), tx(400)], blocks=1, threshold_btc=100)
    assert [w.value_btc for w in r.whales] == [400, 150]


def test_blocks_must_be_positive():
    with pytest.raises(ValueError):
        whale_score([], blocks=0)


@pytest.mark.parametrize("score,level", [(0, "Calm"), (40, "Moderate"), (60, "High"), (99, "Extreme")])
def test_levels(score, level):
    assert level_for(score) == level


def test_client_parses_api_responses():
    responses = {
        "/api/v1/blocks": [{"id": "abc", "height": 900000, "timestamp": 1, "tx_count": 2}],
        "/api/v1/block/abc/summary": [
            {"txid": "t1", "value": 250 * SATS_PER_BTC, "fee": 500, "vsize": 200},
            {"txid": "t2", "value": 1000, "fee": 300, "vsize": 150},
        ],
        "/api/v1/prices": {"time": 1, "USD": 90000},
    }
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=json.dumps(responses[req.url.path])))
    client = MempoolClient(client=httpx.Client(transport=transport))

    blocks = client.recent_blocks()
    assert blocks == [Block(hash="abc", height=900000, timestamp=1, tx_count=2)]
    txs = client.block_txs(blocks[0])
    assert txs[0].value_btc == 250 and txs[0].block_height == 900000
    assert client.btc_usd() == 90000
