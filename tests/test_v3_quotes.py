"""V3's venue quotes: mid and half-spread from each venue's best bid and ask (network faked)."""

import json
from urllib.parse import unquote

import pytest

from jevtrade.v3 import quotes
from jevtrade.v3.settings import V3Config

CFG = V3Config(symbols=["BTC/USD", "ETH/USD"])


def test_quote_math():
    q = quotes.quote(99.0, 101.0, 5)
    assert q["mid"] == 100.0 and q["half_spread_bps"] == 100.0 and q["at"] == 5
    assert quotes.quote(0, 101, 5) is None and quotes.quote(101, 99, 5) is None   # empty or crossed


def test_coinbase_reads_each_ticker_and_skips_failures():
    seen = []

    def get(url, headers, timeout):
        seen.append(url)
        if "ETH-USD" in url:
            raise OSError("down")
        return json.dumps({"bid": "47548.19", "ask": "47548.20"}).encode()

    out = quotes.coinbase_quotes(CFG, http_get=get, sleep=lambda s: None, clock=lambda: 1.0)
    assert seen == ["https://api.exchange.coinbase.com/products/BTC-USD/ticker",
                    "https://api.exchange.coinbase.com/products/ETH-USD/ticker"]
    assert set(out) == {"BTC/USD"} and out["BTC/USD"]["half_spread_bps"] == pytest.approx(0.0011, abs=1e-4)


def test_binance_reads_one_book_ticker_for_all_coins():
    seen = []

    def get(url, headers, timeout):
        seen.append(unquote(url))
        return json.dumps([{"symbol": "BTCUSDT", "bidPrice": "47105.0", "askPrice": "47106.0"},
                           {"symbol": "ETHUSDT", "bidPrice": "0", "askPrice": "0"}]).encode()

    out = quotes.binance_quotes(CFG, http_get=get, clock=lambda: 2.0)
    assert seen == ['https://data-api.binance.vision/api/v3/ticker/bookTicker?symbols=["BTCUSDT","ETHUSDT"]']
    assert set(out) == {"BTC/USD"} and out["BTC/USD"]["mid"] == 47105.5


def test_a_venue_that_fails_is_empty():
    def get(url, headers, timeout):
        raise OSError("451")
    out = quotes.all_quotes(CFG, http_get=get)
    assert out == {"coinbase": {}, "binance": {}}
