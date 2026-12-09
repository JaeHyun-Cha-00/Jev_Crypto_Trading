"""V3's hourly run: Jev trades a Coinbase and a Binance account, each told its own costs.

Each run reads both venues' quotes, fetches recent Coinbase candles for V3's
coins, then walks the closed candles not yet asked about, oldest first, from
`v3.start` on. For each hour it builds every coin's market state once, and for
each venue account replays the account from the log (jevtrade.v3.account),
shows Jev the coin's market state, that account and position and that venue's
`costs`, asks the V3 questions (jevtrade.v3.prompt) and executes the hour's
answers. Both accounts see the same market state; only the account, the costs
and the fills differ.

Written under `<out>/v3/`, beside V2's files on the data-log branch:
- `decisions/YYYY-MM-DD.jsonl`: one line per call (venue, coin, hour), with the
  costs and the fill Jev's answer would get, appended as soon as it returns;
- `state/YYYY-MM-DD.jsonl.gz`: the state text Jev was shown;
- `closes/YYYY-MM-DD.jsonl`: every V3 coin's Coinbase candle for every hour,
  which the evaluation (jevtrade.v3.evaluate) measures returns on.

As in V2, an hour's answers are final and a run never asks about an hour older
than the newest one logged. Simulated only: nothing here places an order.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pandas as pd

from ..collect.collector import (README, JsonlLog, StateLog, candles_frame, lookback_bars, questions_hash,
                                 state_record)
from ..data.fetcher import OHLCVSource, fetch_range
from ..data.timeframes import last_closed_open_ms, ms_to_iso, timeframe_ms
from ..decision.base import Decision, DecisionModel
from ..features.compute import compute_features
from ..state.builder import build_state, state_window
from . import account, prompt
from .quotes import all_quotes

log = logging.getLogger(__name__)

SCHEMA_VERSION = 3   # 3: V3 (venue accounts, costs in the state, Score sizes)
_CANDLE = ("open", "high", "low", "close", "volume")


@dataclass
class V3Result:
    called: list[tuple[str, str, int]] = field(default_factory=list)   # (venue, symbol, candle_ts)
    errors: list[tuple[str, str, int]] = field(default_factory=list)
    failed_symbols: list[str] = field(default_factory=list)
    closes: int = 0
    cost_usd: float = 0.0


def decision_record(venue: str, symbol: str, ts: int, candle: dict, d: Decision, qhash: str, called_at_ms: int,
                    question: str, shown: dict, cost: dict, fill: dict) -> dict:
    if not d.abstain:
        status = "answered"
    elif (d.abstain_reason or "").startswith("request failed"):
        status = "error"
    else:
        status = "abstain"
    x = d.extra
    return {
        "schema": SCHEMA_VERSION,
        "prompt_version": prompt.PROMPT_VERSION,
        "venue": venue,
        "symbol": symbol,
        "candle_ts": ts,
        "candle_open": ms_to_iso(ts),
        **{k: candle.get(k) for k in _CANDLE},
        "called_at": ms_to_iso(called_at_ms),
        "status": status,
        "abstain_reason": d.abstain_reason,
        "question": question,
        "shown": shown,
        "costs": cost,
        "fill": fill,
        "requested_model": x.get("requested_model"),
        "served_model": x.get("served_model"),
        "questions_hash": qhash,
        "answers": x.get("answers"),
        "latency_ms": round(d.latency_ms, 1),
        "input_tokens": d.input_tokens,
        "cost_usd": d.cost_usd,
        "attempts": x.get("attempts"),
        "generation_id": x.get("generation_id"),
        "input_hash": d.input_hash,
        "raw_response": d.raw_output if d.abstain else None,
    }


class V3Collector:
    def __init__(self, app_cfg, model: DecisionModel, source: OHLCVSource, out_dir: str | Path,
                 max_backfill: int = 24, quotes: Callable[..., dict] = all_quotes):
        self.cfg, self.v3 = app_cfg, app_cfg.v3
        self.model, self.source, self.quotes = model, source, quotes
        self.max_backfill = max_backfill
        self.tf_ms = timeframe_ms(app_cfg.data.timeframe)
        self.out = Path(out_dir)
        root = self.out / "v3"
        self.decisions = JsonlLog(root / "decisions")
        self.states = StateLog(root / "state")
        self.closes = JsonlLog(root / "closes")
        self.window = state_window(app_cfg.state, app_cfg.features)
        self.qhash = questions_hash(prompt.QUESTIONS["entry"] + prompt.QUESTIONS["manage"])

    def fetch(self, symbol: str, latest: int) -> pd.DataFrame:
        d = self.cfg.data
        lookback = lookback_bars(self.cfg, self.max_backfill)
        rows = fetch_range(self.source, symbol, d.timeframe, latest - lookback * self.tf_ms, latest, self.tf_ms,
                           d.page_limit)
        return candles_frame(rows) if rows else candles_frame([])

    def run(self, now_ms: int | None = None) -> V3Result:
        start = self.v3.start_ms()
        if start is None:
            raise SystemExit("v3.start is not set: V3 has not started (config/default.yaml)")
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        latest = last_closed_open_ms(now_ms, self.tf_ms)
        res = V3Result()
        if latest < start:
            return res
        self.out.mkdir(parents=True, exist_ok=True)
        readme = self.out / "README.md"
        if not readme.exists() or readme.read_text() != README:
            readme.write_text(README)
        window_first = max(latest - (self.max_backfill - 1) * self.tf_ms, start)
        logged = [r for r in self.decisions.read_all() if r["candle_ts"] >= start]
        first = max([window_first] + [r["candle_ts"] for r in logged])
        done = {(r["venue"], r["symbol"], r["candle_ts"]) for r in logged}
        accounts = {v: account.run(logged, v, self.v3, self.tf_ms, until_ts=first) for v in self.v3.venues}
        spreads = account.last_spreads(logged)
        try:
            quotes = self.quotes(self.v3)
        except Exception as e:  # noqa: BLE001 - fills then use the candle close
            log.warning("quotes unavailable: %s", e)
            quotes = {}

        frames: dict[str, tuple[pd.DataFrame, pd.DataFrame, dict[int, int]]] = {}
        for sym in self.v3.symbols:
            try:
                df = self.fetch(sym, latest)
            except Exception as e:  # noqa: BLE001 - one coin's exchange error must not cost the rest
                log.warning("%s: candle fetch failed: %s", sym, e)
                res.failed_symbols.append(sym)
                continue
            if df.empty:
                continue
            frames[sym] = (df, compute_features(df, self.cfg.features),
                           {int(ix.value // 1_000_000): i for i, ix in enumerate(df.index)})

        self._log_closes(frames, window_first, latest, res)
        states: list[dict] = []
        try:
            for ts in range(first, latest + 1, self.tf_ms):
                self._hour(ts, latest, frames, accounts, done, logged, spreads, quotes, states, res)
        finally:   # whatever was asked before a failure keeps its state
            self.states.append(states)
        return res

    def _log_closes(self, frames: dict, first: int, latest: int, res: V3Result) -> None:
        have = {(r["symbol"], r["candle_ts"]) for r in self.closes.read(first, latest)}
        for sym, (df, _, pos) in frames.items():
            for ts in range(first, latest + 1, self.tf_ms):
                if ts in pos and (sym, ts) not in have:
                    bar = df.iloc[pos[ts]]
                    self.closes.append({"symbol": sym, "candle_ts": ts, **{k: float(bar[k]) for k in _CANDLE}})
                    res.closes += 1

    def _cost_and_fill(self, venue: str, sym: str, ts: int, latest: int, quotes: dict,
                       spreads: dict) -> tuple[dict, dict]:
        fee = self.v3.venues[venue].fee_bps
        q = (quotes.get(venue) or {}).get(sym) if ts == latest else None
        if q:
            hs = q["half_spread_bps"]
            fill = {"price": q["mid"], "at": ms_to_iso(q["at"]), "half_spread_bps": hs, "fee_bps": fee,
                    "source": "quote"}
        else:   # a backfilled hour, or no quote: the candle close and the last spread seen
            hs = spreads.get((venue, sym), self.v3.venues[venue].default_half_spread_bps)
            fill = {"price": None, "at": None, "half_spread_bps": hs, "fee_bps": fee, "source": "close"}
        return prompt.costs(fee, hs), fill

    def _hour(self, ts: int, latest: int, frames: dict, accounts: dict, done: set, logged: list[dict],
              spreads: dict, quotes: dict, states: list[dict], res: V3Result) -> None:
        markets: dict[str, tuple] = {}
        for sym, (df, feats, pos) in frames.items():
            if ts not in pos:
                continue
            i = pos[ts]
            lo = max(0, i + 1 - self.window)
            market = build_state(df.iloc[lo:i + 1], feats.iloc[lo:i + 1], self.cfg.decision.horizon_bars,
                                 self.cfg.data.timeframe, self.cfg.state, self.cfg.features)
            if market is None:
                log.warning("%s %s: not enough history for a state", sym, ms_to_iso(ts))
                continue
            bar = df.iloc[i]
            markets[sym] = (market, {k: float(bar[k]) for k in _CANDLE})
        for venue, acct in accounts.items():
            rows = [r for r in logged if r["venue"] == venue and r["candle_ts"] == ts]
            todo = [s for s in markets if (venue, s, ts) not in done]
            acct.mark(rows + [{"symbol": s, "candle_ts": ts, **markets[s][1]} for s in todo])
            for sym in todo:
                market, candle = markets[sym]
                view = acct.view(sym, ts)
                q = "manage" if view.position is not None else "entry"
                cost, fill = self._cost_and_fill(venue, sym, ts, latest, quotes, spreads)
                st = prompt.state(market, view, cost)
                d = self.model.decide(st, prompt.QUESTIONS[q])
                rec = decision_record(venue, sym, ts, candle, d, self.qhash, int(time.time() * 1000), q,
                                      view.as_dict(), cost, fill)
                self.decisions.append(rec)
                states.append({**state_record(rec, st.text), "venue": venue})
                logged.append(rec)
                rows.append(rec)
                done.add((venue, sym, ts))
                if fill["source"] == "quote":
                    spreads[(venue, sym)] = fill["half_spread_bps"]
                res.called.append((venue, sym, ts))
                res.cost_usd += d.cost_usd
                if rec["status"] == "error":
                    res.errors.append((venue, sym, ts))
                log.info("%s %s %s: %s %s", venue, sym, rec["candle_open"], q,
                         ((rec.get("answers") or {}).get(q) or {}).get("choice") or rec["status"])
            acct.apply(ts, rows)
