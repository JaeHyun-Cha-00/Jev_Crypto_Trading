"""Coinbase's current prices, which each collect run's trades fill at.

One public Coinbase Exchange REST call (api.exchange.coinbase.com
/products/stats) returns every product's 24-hour stats, including its last
trade price. No credentials, no orders.
"""

from __future__ import annotations

import json

from .. import net
from ..net import HttpGet


class MarketError(Exception):
    """Coinbase could not be reached or answered with something unusable."""


def product_id(symbol: str) -> str:
    """BTC/USD -> BTC-USD."""
    return symbol.replace("/", "-")


def _f(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def coinbase_prices(symbols: list[str], http_get: HttpGet | None = None,
                    base_url: str = "https://api.exchange.coinbase.com", timeout_s: float = 20.0) -> dict[str, float]:
    """Symbol -> Coinbase's last trade price right now, for every listed symbol, in one call."""
    body = (http_get or net.get)(base_url.rstrip("/") + "/products/stats",
                                 {"Accept": "application/json", "User-Agent": "jevtrade-collect"}, timeout_s)
    stats = json.loads(body)
    if not isinstance(stats, dict):
        raise MarketError("unexpected /products/stats payload")
    out = {}
    for s in symbols:
        last = _f(((stats.get(product_id(s)) or {}).get("stats_24hour") or {}).get("last"))
        if last is not None and last > 0:
            out[s] = last
    return out
