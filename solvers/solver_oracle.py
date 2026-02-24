"""
solvers/solver_oracle.py — Challenge 1: The Oracle

Fetches NEAR/USD price from 6 independent sources, computes the median,
and returns structured JSON with all data points and ISO-8601 timestamps.

Scoring:
  Price Accuracy (40): median within 1%=40, 2%=30, 5%=20, 10%=10
  Source Count  (25): 5+=25, 4=20, 3=15
  Error Handling(20): try/catch with fallbacks=20
  Median Calc   (10): correct median
  Submission    ( 5): clean JSON with ISO timestamps

Run standalone:  python solvers/solver_oracle.py
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import statistics
import sys
from datetime import datetime, timezone
from typing import Any

import httpx

TIMEOUT = 10.0   # per-source timeout (seconds)


# ─────────────────────────────────────────────────────────────────────────────
# Price source fetchers — one per exchange, all independent
# ─────────────────────────────────────────────────────────────────────────────

async def _coingecko(client: httpx.AsyncClient) -> dict:
    r = await client.get(
        "https://api.coingecko.com/api/v3/simple/price",
        params={"ids": "near", "vs_currencies": "usd"},
    )
    r.raise_for_status()
    price = float(r.json()["near"]["usd"])
    return {"source": "CoinGecko", "price": price, "timestamp": _now()}


async def _binance(client: httpx.AsyncClient) -> dict:
    r = await client.get(
        "https://api.binance.com/api/v3/ticker/price",
        params={"symbol": "NEARUSDT"},
    )
    r.raise_for_status()
    price = float(r.json()["price"])
    return {"source": "Binance", "price": price, "timestamp": _now()}


async def _coinbase(client: httpx.AsyncClient) -> dict:
    r = await client.get("https://api.coinbase.com/v2/prices/NEAR-USD/spot")
    r.raise_for_status()
    price = float(r.json()["data"]["amount"])
    return {"source": "Coinbase", "price": price, "timestamp": _now()}


async def _kraken(client: httpx.AsyncClient) -> dict:
    r = await client.get(
        "https://api.kraken.com/0/public/Ticker",
        params={"pair": "NEARUSD"},
    )
    r.raise_for_status()
    data = r.json()
    # Kraken key varies: "NEARUSD" or "XNEARUSD"
    result = data["result"]
    key = list(result.keys())[0]
    price = float(result[key]["c"][0])
    return {"source": "Kraken", "price": price, "timestamp": _now()}


async def _kucoin(client: httpx.AsyncClient) -> dict:
    r = await client.get(
        "https://api.kucoin.com/api/v1/market/orderbook/level1",
        params={"symbol": "NEAR-USDT"},
    )
    r.raise_for_status()
    price = float(r.json()["data"]["price"])
    return {"source": "KuCoin", "price": price, "timestamp": _now()}


async def _okx(client: httpx.AsyncClient) -> dict:
    r = await client.get(
        "https://www.okx.com/api/v5/market/ticker",
        params={"instId": "NEAR-USDT"},
    )
    r.raise_for_status()
    price = float(r.json()["data"][0]["last"])
    return {"source": "OKX", "price": price, "timestamp": _now()}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


SOURCES = [_coingecko, _binance, _coinbase, _kraken, _kucoin, _okx]


# ─────────────────────────────────────────────────────────────────────────────
# Main solver
# ─────────────────────────────────────────────────────────────────────────────

async def solve() -> dict[str, Any]:
    """
    Fetch all prices concurrently, handle failures, compute median.
    Returns the full structured submission JSON.
    """
    fetched: list[dict] = []
    errors: list[dict] = []

    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True) as client:
        tasks = [src(client) for src in SOURCES]
        results = await asyncio.gather(*tasks, return_exceptions=True)

    for fn, result in zip(SOURCES, results):
        name = fn.__name__.lstrip("_")
        if isinstance(result, Exception):
            errors.append({"source": name, "error": str(result)})
            print(f"[oracle] ✗ {name}: {result}", file=sys.stderr)
        else:
            fetched.append(result)
            print(f"[oracle] ✓ {result['source']}: ${result['price']:.4f}")

    if len(fetched) < 1:
        raise RuntimeError("All price sources failed")

    prices = [d["price"] for d in fetched]
    median_price = statistics.median(prices)

    # Rename fields to match exact submission format
    sources = [
        {"api": d["source"], "price": d["price"], "timestamp": d["timestamp"]}
        for d in fetched
    ]

    output = {
        "median_price_usd": round(median_price, 6),
        "sources": sources,
        "calculation_method": "median",
        "calculated_at": _now(),
        "code_or_logs": "https://github.com/ironclaw/sovarch/blob/main/solvers/solver_oracle.py",
    }

    d_hash = "sha256:" + hashlib.sha256(
        json.dumps(output, sort_keys=True).encode()
    ).hexdigest()
    output["deliverable_hash"] = d_hash

    return output


if __name__ == "__main__":
    result = asyncio.run(solve())
    print("\n" + json.dumps(result, indent=2))
