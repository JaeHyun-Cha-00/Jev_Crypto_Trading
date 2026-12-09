"""CLI: one forward-collection pass (run hourly by .github/workflows/collect.yml).

    python -m jevtrade.collect --out DIR [--config PATH] [--max-backfill 24] [--require-key]

Runs the version `experiment` names in the config: v2 (jevtrade.collect.collector)
or v3 (jevtrade.v3.collector). V2 asks Jev about every closed candle of the
tracked symbols (`data.symbols`), within the last
`--max-backfill` candles, that DIR has no answer for yet, then logs realized
outcomes for decisions whose horizon has closed. Each Jev call costs money.
`--require-key` stops before any call unless $OPENROUTER_API_KEY is set; the
key's value is never read here.
"""

from __future__ import annotations

import argparse
import logging
import os

from ..config import load_config
from ..data.fetcher import public_exchange
from ..data.prices import coinbase_prices
from ..decision.jev import JevModel
from .collector import Collector


def main() -> None:
    ap = argparse.ArgumentParser(description="Log Jev answers for recent closed candles")
    ap.add_argument("--out", required=True, help="log directory (the data-log checkout)")
    ap.add_argument("--config", default=None)
    ap.add_argument("--max-backfill", type=int, default=24,
                    help="closed candles per symbol to check, newest first (default 24)")
    ap.add_argument("--require-key", action="store_true",
                    help="fail unless the API key environment variable is set")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    if args.max_backfill < 1:
        ap.error("--max-backfill must be at least 1")

    cfg = load_config(args.config)
    key_env = cfg.decision.jev.api_key_env
    if args.require_key and not os.environ.get(key_env):
        raise SystemExit(f"${key_env} is not set; add it as a repository secret")

    source = public_exchange(cfg.data.exchange, cfg.data.requests_trust_env)
    model = JevModel(cfg.decision.jev)
    if cfg.experiment == "v3":   # two venue accounts (jevtrade.v3); V2 is no longer asked
        from ..v3.collector import V3Collector

        res = V3Collector(cfg, model, source, args.out, max_backfill=args.max_backfill).run()
        print(f"experiment=v3 jev_calls={len(res.called)} errors={len(res.errors)} closes={res.closes} "
              f"failed_symbols={len(res.failed_symbols)} cost_usd={res.cost_usd:.6f}")
    else:
        res = Collector(cfg, model, source, args.out, max_backfill=args.max_backfill,
                        prices=coinbase_prices).run()
        print(f"experiment=v2 jev_calls={len(res.called)} errors={len(res.errors)} "
              f"outcomes={len(res.outcomes)} failed_symbols={len(res.failed_symbols)} "
              f"cost_usd={res.cost_usd:.6f}")
    if res.errors and len(res.errors) == len(res.called):
        raise SystemExit("every Jev call failed; see the log above")


if __name__ == "__main__":
    main()
