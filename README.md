# Bitcoin Whale Watch

A Streamlit dashboard that scans recent Bitcoin blocks for very large ("whale") transactions and rolls them into a **whale activity score** from 0 to 100.

Data comes from the free public [mempool.space](https://mempool.space/docs/api/rest) API, which needs no API key.

## Run it

```sh
uv sync
uv run streamlit run app/dashboard.py
uv run pytest
```

## The score

A transaction is a whale when its total output is at least 100 BTC (you can change this in the sidebar). The score is the sum of two parts, each worth up to 50:

| Part | Measures | Full marks at |
|---|---|---|
| Frequency | whale transactions per block | 40 per block |
| Dominance | whales' share of all BTC moved | 100% |

Levels: 0–39 Calm, 40–59 Moderate, 60–79 High, 80–100 Extreme. A typical block (about 16 whales, 65% share) scores around 50.

Output totals include change returned to the sender, so volumes are upper bounds. The reference values in `src/whale_watch/score.py` were calibrated on 15 blocks in December 2026; retune them if the baseline drifts.
