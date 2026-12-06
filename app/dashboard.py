"""Streamlit dashboard. Run with: uv run streamlit run app/dashboard.py"""

from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from whale_watch.mempool import MempoolClient
from whale_watch.score import DEFAULT_THRESHOLD_BTC, whale_score

st.set_page_config(page_title="Bitcoin Whale Watch", layout="wide")
st.title("Bitcoin Whale Watch")

with st.sidebar:
    n_blocks = st.slider("Recent blocks to scan", 1, 15, 6)
    threshold = st.number_input("Whale threshold (BTC)", 1.0, 100_000.0, DEFAULT_THRESHOLD_BTC, step=50.0)
    st.caption("Data: mempool.space public API. Output totals include change, so volumes are upper bounds.")


@st.cache_data(ttl=120, show_spinner="Fetching recent blocks…")
def load(n: int):
    client = MempoolClient()
    blocks = client.recent_blocks(n)
    txs = [tx for b in blocks for tx in client.block_txs(b)]
    return blocks, txs, client.btc_usd()


try:
    blocks, txs, price = load(n_blocks)
except Exception as exc:  # shown in the page rather than a stack trace
    st.error(f"Could not reach mempool.space: {exc}")
    st.stop()

result = whale_score(txs, len(blocks), threshold_btc=threshold)

c1, c2, c3, c4 = st.columns(4)
c1.metric("Whale activity score", f"{result.score:.0f} / 100", result.level)
c2.metric("Whale transactions", result.whale_count, f"{result.whales_per_block:.1f} per block")
c3.metric("Share of moved BTC", f"{result.whale_share:.0%}")
c4.metric("BTC price", f"${price:,.0f}")

per_block = pd.DataFrame(
    {
        "height": [b.height for b in blocks],
        "whale txs": [sum(1 for w in result.whales if w.block_height == b.height) for b in blocks],
    }
).set_index("height")
st.subheader("Whale transactions per block")
st.bar_chart(per_block)

st.subheader("Largest transactions")
rows = [
    {
        "block": w.block_height,
        "BTC": round(w.value_btc, 2),
        "USD": f"${w.value_btc * price:,.0f}",
        "txid": f"https://mempool.space/tx/{w.txid}",
    }
    for w in result.whales[:50]
]
st.dataframe(
    pd.DataFrame(rows),
    column_config={"txid": st.column_config.LinkColumn("transaction", display_text=r"tx/(\w{12})")},
    hide_index=True,
    use_container_width=True,
)
st.caption(f"Updated {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC · tip height {blocks[0].height}")
