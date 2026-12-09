"""V3's hourly run: two venue accounts, each told its own costs. Jev and the venues are faked."""

import json
from datetime import datetime, timezone

import pytest

from jevtrade.config import load_config
from jevtrade.decision.base import JevConfig
from jevtrade.decision.jev import HttpResponse, JevModel
from jevtrade.v3.collector import V3Collector

from conftest import H, T0
from test_collect import PINNED, MultiSource, _now


def respond(questions: dict, action: str | None = None, size: float = 3.0, p: float = 0.8) -> HttpResponse:
    """A System One answer to V3's questions: `action` for the Choice, `size` for every Score."""
    answers = {}
    for qid, q in questions.items():
        if q["type"] == "choice":
            opts = list(q["criteria"])
            pick = action if action in opts else opts[-1] if qid == "entry" else "hold"
            probs = {o: (p if o == pick else (1 - p) / (len(opts) - 1)) for o in opts}
            answers[qid] = {"type": "choice", "choice": pick, "probabilities": probs, "confidence": p}
        else:
            n = len(q["criteria"])
            lo = int(size)
            probs = {str(i): 0.0 for i in range(n)}
            probs[str(lo)] = 1 - (size - lo)
            if lo + 1 < n:
                probs[str(lo + 1)] = size - lo
            answers[qid] = {"type": "score", "score": size, "probabilities": probs, "confidence": 0.5}
    body = {"model": PINNED, "id": "gen-v3", "usage": {"input_tokens": 2100, "cost": 0.00009}, "answers": answers}
    return HttpResponse(200, json.dumps(body))


class Jev:
    """Answers from `decide(payload) -> (action, size)`; default: wait / hold."""

    def __init__(self, decide=None):
        self.decide, self.payloads = decide, []

    def __call__(self, url, payload, headers, timeout_s):
        self.payloads.append(payload)
        action, size = self.decide(payload) if self.decide else (None, 3.0)
        return respond(payload["questions"], action, size)


QUOTES = {"coinbase": {"BTC/USD": {"mid": 100.0, "half_spread_bps": 1.0, "at": 0},
                       "ETH/USD": {"mid": 50.0, "half_spread_bps": 4.0, "at": 0}},
          "binance": {"BTC/USD": {"mid": 100.5, "half_spread_bps": 0.5, "at": 0}}}


def collector(tmp_path, jev, start_index=1195, quotes=QUOTES, max_backfill=24):
    cfg = load_config()
    cfg.experiment = "v3"
    cfg.v3.symbols = ["BTC/USD", "ETH/USD"]
    cfg.v3.start = datetime.fromtimestamp((T0 + start_index * H) / 1000, tz=timezone.utc)
    model = JevModel(JevConfig(max_retries=0), transport=jev, sleep=lambda s: None)
    return V3Collector(cfg, model, MultiSource(), tmp_path, max_backfill=max_backfill, quotes=lambda c: quotes)


def lines(tmp_path, folder="decisions"):
    out = []
    for p in sorted((tmp_path / "v3" / folder).glob("*.jsonl")):
        out += [json.loads(line) for line in p.read_text().splitlines()]
    return out


def test_each_venue_is_asked_about_every_coin_and_hour_from_the_start(tmp_path):
    jev = Jev()
    res = collector(tmp_path, jev).run(_now(1200))
    # 6 hours (1195..1200) x 2 coins x 2 venues
    assert len(res.called) == 24 and len(jev.payloads) == 24
    recs = lines(tmp_path)
    assert {r["venue"] for r in recs} == {"coinbase", "binance"}
    assert sorted({r["candle_ts"] for r in recs}) == [T0 + i * H for i in range(1195, 1201)]
    r = recs[0]
    assert r["schema"] == 3 and r["prompt_version"] == "v3" and r["status"] == "answered"
    assert r["question"] == "entry" and set(r["answers"]) == {"entry", "entry_size"}
    assert (tmp_path / "README.md").exists() and "v3/decisions" in (tmp_path / "README.md").read_text()


def test_each_venue_sees_its_own_costs_and_the_same_market(tmp_path):
    jev = Jev()
    collector(tmp_path, jev).run(_now(1200))
    newest = [p for p in jev.payloads[-4:]]
    by_venue = {}
    for p in newest:
        by_venue.setdefault(p["state"]["costs"]["fee_pct"], []).append(p["state"])
    assert set(by_venue) == {0.9, 0.1}                         # Coinbase 0.90%, Binance 0.10%
    cb, bn = by_venue[0.9], by_venue[0.1]
    assert {json.dumps(s["market"], sort_keys=True) for s in cb} == {json.dumps(s["market"], sort_keys=True) for s in bn}
    assert all(not any(c.isdigit() for c in s["mandate"].replace("1h bar", "")) for s in cb + bn)


def test_the_newest_hour_fills_at_the_venue_quote_and_backfills_at_the_close(tmp_path):
    collector(tmp_path, Jev()).run(_now(1200))
    recs = lines(tmp_path)
    newest = [r for r in recs if r["candle_ts"] == T0 + 1200 * H]
    btc_cb = next(r for r in newest if r["venue"] == "coinbase" and r["symbol"] == "BTC/USD")
    assert btc_cb["fill"]["source"] == "quote" and btc_cb["fill"]["price"] == 100.0
    assert btc_cb["costs"] == {"fee_pct": 0.9, "half_spread_pct": 0.01, "per_trade_pct": 0.91, "round_trip_pct": 1.82}
    eth_bn = next(r for r in newest if r["venue"] == "binance" and r["symbol"] == "ETH/USD")
    assert eth_bn["fill"]["source"] == "close" and eth_bn["fill"]["half_spread_bps"] == 5   # no quote: the default
    old = next(r for r in recs if r["candle_ts"] == T0 + 1195 * H)
    assert old["fill"]["source"] == "close" and old["fill"]["price"] is None


def test_a_buy_becomes_a_position_the_next_hour_manages(tmp_path):
    def decide(payload):
        return ("buy", 3.0) if "entry" in payload["questions"] else ("hold", 3.0)
    # No quotes: fills at the candle close, so the share is the size Jev chose.
    c = collector(tmp_path, Jev(decide), start_index=1199, quotes={})
    c.run(_now(1199))
    c2 = collector(tmp_path, Jev(decide), start_index=1199, quotes={})
    c2.run(_now(1200))
    recs = lines(tmp_path)
    nxt = [r for r in recs if r["candle_ts"] == T0 + 1200 * H]
    assert all(r["question"] == "manage" and set(r["answers"]) == {"manage", "sell_size", "add_size"} for r in nxt)
    pos = nxt[0]["shown"]["position"]
    assert pos["hours_held"] == 1 and pos["share_of_equity_pct"] == pytest.approx(10, abs=1)


def test_a_rerun_asks_nothing_twice_and_closes_are_logged_once(tmp_path):
    collector(tmp_path, Jev()).run(_now(1200))
    jev = Jev()
    res = collector(tmp_path, jev).run(_now(1200))
    assert jev.payloads == [] and res.closes == 0
    closes = lines(tmp_path, "closes")
    assert len(closes) == len({(c["symbol"], c["candle_ts"]) for c in closes}) == 2 * 6
    assert set(closes[0]) == {"symbol", "candle_ts", "open", "high", "low", "close", "volume"}


def test_nothing_before_the_start_and_no_start_is_an_error(tmp_path):
    jev = Jev()
    assert collector(tmp_path, jev, start_index=1300).run(_now(1200)).called == [] and jev.payloads == []
    c = collector(tmp_path, Jev())
    c.v3.start = None
    with pytest.raises(SystemExit, match="v3.start is not set"):
        c.run(_now(1200))
