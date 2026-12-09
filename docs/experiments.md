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

## Costs: what V2 assumed and what is real

V2's account and prompt use a 0.60% taker fee per side plus each coin's spread
(about 1.5% a round trip), Coinbase Advanced's US entry-tier rate when it was
set up. On 2026-09-16, before V2 started, Coinbase raised that tier's taker fee
to 0.90% (maker 0.50%). V2 keeps 0.60% so its account and prompt stay as they
ran; the README table also shows its result at 0.90%. On 2026-12-09
Robinhood's quotes were about 1.9% wide on every coin checked (≈0.95% a side,
no commission), so a round trip on either US venue costs about 2%.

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

## V3 (running)

**Started 2026-12-09** (set at 07:50 UTC): the first candle is 2026-12-09 09:00
UTC, so the first decisions come just after 10:00 UTC. The run covers the
candles from then until 2027-01-20 09:00 UTC (6 weeks); the verdict is computed
once, after 2027-01-21 09:00 UTC, when every 24-hour return exists. V2's last
decisions were for the candles before the switch.

### Design

Decided so far (2026-12-09):

- **Venues:** every decision is priced twice, on Coinbase Advanced (US,
  0.90% taker, the price source) and on Binance global (about 0.10% taker) as a
  low-cost reference. Binance is not open to US residents; its prices come from
  the public `data-api.binance.vision` (api.binance.com answers 451 from the US).
- **Coins:** the 74 of the current 82 that both venues list, so both accounts
  trade the same coins from the same decisions (Binance lacks POPCAT, VVV,
  MOODENG, XCN, ZORA, SKR, FLR and BILL).
- **One account per venue, each told its own costs.** The prompt text is the
  same for both and says only that trading costs money and what to weigh; the
  numbers go in the state, as a `costs` field (taker fee, the coin's spread,
  the round trip), the way V2 passes the account. Each hour Jev is asked once
  per coin per account (2 × 74 calls, about $0.30 a day), so each account's
  decisions are made knowing its own costs. Both see the same Coinbase market
  state; only the costs and the fills (each venue's own quotes) differ. This
  makes cost the one manipulated variable: does Jev trade less when trading
  costs more, and is that the right call?
- **V2 stops when V3 starts.** Until then it runs unchanged. Its timing
  result is checked inside V3 instead (the primary metric includes timing),
  not by a separate V2 confirmation run.
- **Naming:** prompt versions follow the experiment from now on; V3's prompt
  is `v3`. V2's prompt is logged as `agent-1`, which stays as written in the
  log.

- **Whether and how much are separate questions.** In V2 the buy sizes and
  `wait` were options of one Choice and the account acted on the most likely
  option, so the buy probability split three ways: buying (any size) beat
  waiting in 7.3% of entry asks, but a single size beat `wait` in only 1.4%,
  and `buy_large` never won. V3 asks buy-or-wait as its own question and the
  size as another (and likewise for selling), in the same request.

- **The questions.** For a coin the account doesn't hold: buy or wait
  (Choice), and how much of the account's equity to buy (Score). For one it
  holds: hold, sell or add (Choice), how much of the holding to sell (Score),
  and how much of the equity to add (Score). Sizes are not capped: buys run
  over levels from 1% to 100% of equity (1, 2, 5, 10, 15, 20, 30, 50, 75,
  100) and sells from 10% to 100% of the holding; the Score's value, which can
  fall between levels, is interpolated. Only cash limits a buy (no leverage).
  A Score is a probability-weighted average, so a split answer (1% or 100%)
  lands in between: each answer's confidence is logged to check how often.

- **Model:** the same snapshot as V1 and V2, `typesafe/jev-1.13-20260917`
  (TypeSafe's docs now show jev-1.14), so the model is not one of the
  differences between versions.

- **Hourly,** like V2, just after each candle closes (2 × 74 calls, about
  $0.30 a day): if Jev trades less when costs are higher, it should be its own
  choice, not a slower schedule's.

- **Primary metric (decides the result): the edge of Jev's buy decisions** in
  the Coinbase account. The mean 24-hour return of every coin Jev decided to
  buy (whether or not cash allowed the fill) minus the mean 24-hour return of
  every entry ask over the run, the expected return of buying any coin at any
  hour. It holds both timing and coin selection, and costs cancel out of it, so
  it measures the judgment alone. Pass: greater than 0, one-sided p < 0.05,
  from a day-block bootstrap. On V2's data it is +1.01% (95% CI +0.19% to
  +1.65%, 54 days).
- **Secondary metrics (reported, not used to decide):** the same edge at 1, 3,
  6 and 12 hours and 7 days (one curve; 7 days has few independent windows);
  the same edge in the Binance account; timing and selection separately and the
  within-hour IC; each account's excess return over the equal-weight hold after
  costs, drawdown and fees; how much each account trades (does a higher cost
  mean fewer trades?); the edge of sell and add decisions and whether larger
  sizes did better; the Brier score of the buy probability; and whether buys
  beat their venue's round trip.
- **Baselines (each venue, same coins and costs):** cash; the equal-weight
  hold; BTC hold; 100 random traders matched to Jev's buy rate, sizes and
  holding times; a momentum rule (daily at 00:00 UTC, hold the 10 coins with the
  highest past-24-hour return, equal weights); and a reversal rule (the same
  with the 10 lowest). The rules' buys are scored with the primary metric too.

- **Length: 6 weeks** (42 days) from V3's first candle, then the primary
  metric is computed once. From V2's day-to-day spread, 6 weeks detect an edge
  as large as V2's with about 78% probability and half of it with about 33%.
  No early stop or extension on the strength of the results: if V3 keeps
  running, later data is reported separately and does not change the verdict.

**Implementation** (package `src/jevtrade/v3/`, fixed before the first call):
`settings.py` (coins, venues, costs, size levels, start, length; values in
`config/default.yaml` under `v3`), `prompt.py` (the questions, shown as sent in
[docs/jev_prompt_v3.md](jev_prompt_v3.md)), `quotes.py` (each venue's best bid
and ask once per run), `account.py` (the venue account), `collector.py` (the
hourly run, writing `v3/decisions`, `v3/state` and `v3/closes` on data-log) and
`evaluate.py` (the analysis above, with its constants: 10,000 day-block
resamples, seed 20261209, 100 random traders). `report.py` keeps the README
table during the run, without the primary metric. Rehearsed on 2026-12-09 on
live Coinbase candles and both venues' quotes with a scripted Jev: median
round trip 1.90% on Coinbase and 0.28% on Binance.

A coin is asked only in hours it has a full market state. A few thin coins
(LDO, SNX, BIO, PNUT on 2026-12-09) sometimes lack one because Coinbase has no
candle for an hour without trades; V2 skipped them the same way. Both venue
accounts skip them alike, so the comparison is unaffected.

**To start V3** (in this order, before the first call): set `v3.start` in
`config/default.yaml` to the next hour's candle and `experiment: v3`, write the
start here, merge to main. From the next run on the collector asks V3 and no
longer V2, and the README table shows V3. The verdict:
`python -m jevtrade.v3.evaluate` once the run is over (24 hours after its last
candle); before then only with `--interim`, labelled as not the verdict.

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
