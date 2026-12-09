# Experiments

Every version of the system that traded the paper account, what it asked Jev,
where its data and code live, and how it did. All versions run forward only:
each call is logged when it is made, and scored once the 24 hours it asks
about have passed.

## What stays the same

| | |
| :- | :- |
| **Model** | `typesafe/jev-1.13-20260917` (TypeSafe System One), via OpenRouter. Pinned: a call whose served model differs abstains. Every logged call was served by this snapshot. |
| **Market** | 82 Coinbase USD coins (`data.symbols`), 1-hour candles, one decision per coin just after each candle closes. |
| **Input** | The anonymized market state from `state/builder.py`: returns, volatility, volume z-score, RSI, distance from moving averages and percentiles. No tickers, dates or prices. |
| **Account** | Simulated, $10,000 at each version's start. Coinbase Advanced costs: 0.60% taker fee per side plus each coin's estimated spread, about 1.5% a round trip. |

## Versions

| | V1: rules on Jev's forecasts | V2: Jev decides (`agent-1`) |
| :- | :- | :- |
| **Period (UTC, candle open)** | 2026-10-06 18:00 to 2026-10-14 21:00 | 2026-10-14 23:00 to now |
| **Hours, calls** | 196 hours, 16,070 calls | 1,325 hours, 108,220 calls (to 2026-12-09 03:00) |
| **Model cost** | $1.33 | $8.71 (to 2026-12-09) |
| **What Jev is asked** | Four forecasts per coin, in parallel: 24-hour direction at a ±3% band, regime, an 8% adverse move, a clear signal | One question per coin: `entry` (buy small / normal / large, or wait) for a coin the account doesn't hold, `manage` (hold or sell) for one it does |
| **Jev sees the account** | No | Yes: cash, coins held, hours held, return since the buy, best and worst since then |
| **Who trades** | A rule-based policy: buy at p(up) ≥ 0.60 with an edge of 0.40, sell at p(down) ≥ 0.40, an 8% stop | Jev itself; code only executes, within the cash it has. No stop-loss, position cap or threshold |
| **In `data-log/decisions/`** | `schema: 1`, no `prompt_version`, `questions_hash: 9260e8fcd33e` | `schema: 2`, `prompt_version: agent-1`, `questions_hash: 24b09d20e817` |
| **Code and prompt** | [`v1-rule-based`](https://github.com/JaeHyun-Cha-00/Jev_Crypto_Trading/tree/v1-rule-based) branch, `docs/jev_prompt.md` there | `main` ([docs/jev_prompt.md](jev_prompt.md)); the dashboard it ran with until 2026-12-09 is on [`v2-dashboard`](https://github.com/JaeHyun-Cha-00/Jev_Crypto_Trading/tree/v2-dashboard) |
| **Account return** | −14.3% (equal-weight hold −9.5%, BTC −4.5%) | −66.2% (equal-weight hold −46.4%, BTC −42.3%), to 2026-12-09 04:00; live in the [README](../README.md#results-so-far) |
| **Trades** | 62 closed, 15% at a profit | 810 closed, 16% at a profit |

Before V1, shakedown runs from 2026-10-04 to 2026-10-06 tested the collector.
Their lines were cleared from `data-log` when V1 started (commit "Reset: start
the log fresh from the 12:00 PDT decision on 2026-10-06") and are left only in
that branch's history; they were never scored.

## What each version taught

**V1: the forecasts were momentum.** Jev's p(up) correlated +0.62 with the
*past* 24-hour return, while the past 24 hours said almost nothing about the
next (−0.03). The account bought after rises and sold on the first dip, most
within hours. Direction calls were right 40% of the time against 51% for always
answering "flat", and the surer Jev was, the worse it did. Full results are in
the `v1-rule-based` README.

**V2: some timing, no coin picking, and costs decide.** On data to 2026-11-28
(87k decisions, 1,065 hours):

- Before costs the same decisions lost 21.4%, ahead of BTC (−26.7%), the
  equal-weight basket (−36.3%) and all 100 random traders with Jev's buy rate,
  sizes and holding times (median −31.8%). Costs turned that into −58.9%.
- Pooled over all hours, a higher p(buy) came with a better 24-hour return.
  Within each hour it did not: the rank correlation with the coin's return
  minus the average coin's was −0.03, and Jev's buys trailed the average coin
  of the same hour by 0.20% (95% CI −0.40% to −0.03%).
- The edge was timing: the market's 24-hour return after the hours Jev bought
  beat the average hour by 1.36% (95% CI +0.65% to +1.92%, day-block
  bootstrap). Together the average buy returned +0.27%, under one 1.54% round
  trip.
- The momentum habit was gone: p(buy) vs the past 24-hour return −0.07.

## Telling the versions apart in the log

`data-log` keeps every version's lines side by side. Select a version by
`schema` and `prompt_version`, or by time: `forward_log.start` in
`config/default.yaml` is the current version's first candle, and the
collector, `jevtrade.forward.log` and the README table all ignore earlier
lines.

```python
import json, glob
v2 = [r for p in glob.glob("data-log/decisions/*.jsonl") for r in map(json.loads, open(p))
      if r.get("prompt_version") == "agent-1"]
```

## Starting a new version

1. Archive the current code on a branch (`vN-<name>`) and link it here.
2. Change the prompt in `src/jevtrade/decision/agent.py` and give it a new
   `PROMPT_VERSION`; regenerate `docs/jev_prompt.md` (`tests/test_agent.py`
   fails until it matches).
3. Set `forward_log.start` to the first candle the new version will be asked
   about, so the account starts again at $10,000 and earlier lines stay out of
   its results.
4. Add a column to the table above, and close the previous one with its end
   date and final numbers.
