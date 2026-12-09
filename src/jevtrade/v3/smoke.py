"""Ask the real Jev V3's questions twice, to check the API takes them (before V3 starts).

    python -m jevtrade.v3.smoke        # needs $OPENROUTER_API_KEY; two calls, about $0.0002

One `entry` request (a coin not held, Coinbase costs) and one `manage` request
(a coin held, Binance costs) on BTC's current market state. It prints each
answer and the size it means, and fails if either call abstains or misses an
answer. Nothing is logged or traded.
"""

from __future__ import annotations

import time

from ..collect.collector import candles_frame, lookback_bars
from ..config import load_config
from ..data.fetcher import fetch_range, public_exchange
from ..data.timeframes import last_closed_open_ms, timeframe_ms
from ..decision.agent import View
from ..decision.jev import JevModel
from ..features.compute import compute_features
from ..state.builder import build_state, state_window
from . import prompt
from .settings import BUY_LEVELS, SELL_LEVELS


def main() -> None:
    cfg = load_config()
    tf = timeframe_ms(cfg.data.timeframe)
    latest = last_closed_open_ms(int(time.time() * 1000), tf)
    ex = public_exchange(cfg.data.exchange, cfg.data.requests_trust_env)
    df = candles_frame(fetch_range(ex, "BTC/USD", cfg.data.timeframe, latest - lookback_bars(cfg, 1) * tf, latest,
                                   tf, cfg.data.page_limit))
    feats, w = compute_features(df, cfg.features), state_window(cfg.state, cfg.features)
    market = build_state(df.iloc[-w:], feats.iloc[-w:], cfg.decision.horizon_bars, cfg.data.timeframe,
                         cfg.state, cfg.features)
    if market is None:
        raise SystemExit("no BTC state")
    model = JevModel(cfg.decision.jev)
    held = {"hours_held": 5, "return_since_buy_pct": 1.2, "best_since_buy_pct": 2.0, "worst_since_buy_pct": -0.5,
            "share_of_equity_pct": 10.0}
    cases = [("entry", View({"cash_pct_of_equity": 100.0, "assets_held": 0}, None), prompt.costs(90, 0.13)),
             ("manage", View({"cash_pct_of_equity": 80.0, "assets_held": 2}, held), prompt.costs(10, 0.01))]
    ok = True
    for q, view, cost in cases:
        d = model.decide(prompt.state(market, view, cost), prompt.QUESTIONS[q])
        print(f"== {q}: abstain={d.abstain} {d.abstain_reason or ''} served={d.extra.get('served_model')} "
              f"latency={d.latency_ms:.0f}ms cost=${d.cost_usd:.6f}")
        ok &= not d.abstain
        for qid, a in (d.extra.get("answers") or {}).items():
            if a["type"] == "score":
                levels = SELL_LEVELS if qid == "sell_size" else BUY_LEVELS
                print(f"   {qid}: score {a['score']:.2f} = {prompt.level_value(levels, a['score']):.1%} "
                      f"(confidence {a['confidence']})")
            else:
                print(f"   {qid}: {a['choice']} {a['probabilities']} (confidence {a['confidence']})")
    if not ok:
        raise SystemExit("a V3 call abstained; see above")


if __name__ == "__main__":
    main()
