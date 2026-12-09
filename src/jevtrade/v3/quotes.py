"""Each venue's best bid and ask for V3's coins, read once per run before asking Jev.

The mid is where that hour's fills start and half the bid-ask spread is what a
fill crosses, so both venues' costs are measured, not assumed. Public endpoints
only: Coinbase Exchange's per-product ticker, and Binance's book ticker from its
public market-data mirror (data-api.binance.vision). No keys, no orders.
"""

from __future__ import annotations

import json
import logging
import time
from typing import Callable

from .. import net
from ..net import HttpGet
from .settings import V3Config

log = logging.getLogger(__name__)
_HEADERS = {"Accept": "application/json", "User-Agent": "jevtrade-collect"}


def quote(bid: float, ask: float, at_ms: int) -> dict | None:
    """{mid, half_spread_bps, bid, ask, at}, or None for an empty or crossed book."""
    if not (bid > 0 and ask > 0 and ask >= bid):
        return None
    mid = (bid + ask) / 2
    return {"mid": mid, "half_spread_bps": round((ask - bid) / mid / 2 * 10_000, 4), "bid": bid, "ask": ask,
            "at": at_ms}


def coinbase_quotes(cfg: V3Config, http_get: HttpGet | None = None, pause_s: float = 0.12,
                    sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time
                    ) -> dict[str, dict]:
    """Symbol -> quote for every V3 coin on Coinbase (one ticker call each, spaced under the
    public rate limit). A coin whose call fails is left out."""
    get = http_get or net.get
    out = {}
    for i, sym in enumerate(cfg.symbols):
        if i:
            sleep(pause_s)
        try:
            t = json.loads(get(f"{cfg.coinbase_url.rstrip('/')}/products/{sym.replace('/', '-')}/ticker",
                               _HEADERS, 20.0))
            q = quote(float(t["bid"]), float(t["ask"]), int(clock() * 1000))
        except Exception as e:  # noqa: BLE001 - one coin's failure must not cost the rest
            log.warning("%s: Coinbase quote failed: %s", sym, e)
            continue
        if q:
            out[sym] = q
    return out


def binance_quotes(cfg: V3Config, http_get: HttpGet | None = None,
                   clock: Callable[[], float] = time.time) -> dict[str, dict]:
    """Symbol -> quote for every V3 coin on Binance, in one book-ticker call."""
    get = http_get or net.get
    want = {cfg.binance_symbol(s): s for s in cfg.symbols}
    names = json.dumps(sorted(want), separators=(",", ":"))
    body = json.loads(get(f"{cfg.binance_url.rstrip('/')}/api/v3/ticker/bookTicker?symbols={names}", _HEADERS, 30.0))
    at = int(clock() * 1000)
    out = {}
    for b in body if isinstance(body, list) else []:
        sym = want.get(b.get("symbol"))
        q = quote(float(b["bidPrice"]), float(b["askPrice"]), at) if sym else None
        if q:
            out[sym] = q
    return out


def all_quotes(cfg: V3Config, http_get: HttpGet | None = None) -> dict[str, dict[str, dict]]:
    """{venue: {symbol: quote}}; a venue that can't be read is empty, and its fills that hour
    fall back to the candle's close (see jevtrade.v3.collector)."""
    out: dict[str, dict[str, dict]] = {}
    for venue, read in (("coinbase", coinbase_quotes), ("binance", binance_quotes)):
        try:
            out[venue] = read(cfg, http_get)
        except Exception as e:  # noqa: BLE001
            log.warning("%s quotes unavailable: %s", venue, e)
            out[venue] = {}
    return out
