# Jev_Crypto_Trading

A personal research system where **Jev** (TypeSafe AI) paper-trades crypto
on its own: every hour it decides, coin by coin, whether to buy (and how
much), wait, hold or sell, and a simulated account executes exactly that.

> **Paper trading only.** This system never places real orders. It uses no
> exchange API keys and calls no authenticated endpoints. Market data comes from
> public endpoints only. `tests/test_safety.py` enforces this.

## Results so far

Version 3 is running from 2026-12-09 for six weeks: Jev trades a Coinbase and a
Binance account, each told its own costs, beside two passive holds at the same
costs (see [docs/experiments.md](docs/experiments.md)). The table is rebuilt once
a day by `.github/workflows/readme.yml` (`python -m jevtrade.forward.report`) and
is monitoring only; the pre-registered verdict is computed once the run is over.
Version 2's results are in docs/experiments.md.

<!-- jev-stats:start -->
| | Jev · Coinbase | Jev · Binance | Equal-weight hold (74 coins) | BTC hold |
| :- | -: | -: | -: | -: |
| Balance | $9,879 | $9,186 | $9,407 | $9,325 |
| Last 24 hours | −4.2% | −3.9% | −3.1% | −2.9% |
| Last 7 days | – | – | – | – |
| Since start | −1.2% | −8.1% | −5.9% | −6.7% |
| Worst drawdown | −4.5% | −14.1% | −9.7% | −14.3% |

Coinbase: 4 coins held, $7,176 cash, 4 buys and adds, 7 sells, $167 in fees. Binance: 32 coins held, $2,387 cash, 32 buys and adds, 132 sells, $38 in fees.

<sub>V3 (docs/experiments.md): simulated with fake money from $10,000 per account since 2026-12-09 09:00 UTC, through the hour ending 2026-12-15 19:00 UTC. The holds pay Coinbase's costs. Monitoring only: the verdict is computed once, after 2027-01-21 09:00 UTC. Updated daily (last run 2026-12-15 19:35 UTC).</sub>
<!-- jev-stats:end -->

## Design principle

Jev trades with one **fixed prompt** (`docs/jev_prompt.md`, version-stamped
and locked by a test): a mandate (long-only spot, costs, the goal is profit
after costs), the coin's anonymized market state, the account, and the coin's
position. Code keeps the loop and the memory, the account and positions
replayed from the log, and executes Jev's choices within the cash it has.
There is no stop-loss, time limit, position cap or probability threshold.

## Layout

Python package `src/jevtrade/`, in the order data flows through it:

| Module | Purpose |
|---|---|
| `data/` | Public OHLCV via ccxt (`fetcher.py`) and Coinbase's current prices, which each hour's trades fill at (`prices.py`) |
| `features/` | Closed-candle features, no look-ahead |
| `state/` | Anonymized JSON market state for the model |
| `decision/` | The Jev client (via OpenRouter) and the fixed prompt (`agent.py`); `python -m jevtrade.decision` asks Jev once from the terminal |
| `collect/` | The hourly run: Jev trades the account one closed candle at a time (GitHub Actions → `data-log` branch) |
| `forward/` | The paper account the collector steps through (`agent.py`), reading the log back and scoring Jev's choices (`log.py`), and the README's results table (`report.py`) |
| `v3/` | Version 3 (see `docs/experiments.md`): its settings, prompt, venue quotes, venue account, hourly collector, README table and pre-registered analysis |
| `net.py` | The plain HTTPS GET behind `prices.py` |
| `config.py` | Typed settings loaded from `config/default.yaml` |

Elsewhere: `tests/` mirrors the modules, `config/` holds the YAML, `docs/`
the longer guides, and `notebooks/` the analyses of the log.

## How it runs

Everything runs in GitHub Actions; nothing needs to run on your own computer.

- **`collect.yml`** has Jev trade every tracked coin each hour and commits
  its choices to the `data-log` branch. GitHub drops most scheduled runs, so an
  external cron (cron-job.org) starts it at :01 each hour; its own schedule at
  :17 is the backup and calls nothing after a normal hour.
- **`readme.yml`** rebuilds the [results table](#results-so-far) once a day.

Until 2026-12-09 a web dashboard on Render showed the account live. It is
archived on the [`v2-dashboard`](https://github.com/JaeHyun-Cha-00/Jev_Crypto_Trading/tree/v2-dashboard)
branch.

## How the Jev portfolio trades

Simulated with fake money; nothing here places orders.

- Every hour, for a coin the account doesn't hold, Jev chooses **buy small,
  buy normal, buy large or wait** (5%, 10% or 20% of equity); for a coin it
  holds, **hold or sell**. It sees how long it has held the coin, the return
  since the buy, the best and worst since then, and the account's cash.
- The account sells first, then buys the most confident choices first, each
  cut to the cash left. Nothing else sells: no stop-loss and no time limit.
- **Costs** are Coinbase Advanced's: a 0.60% taker fee per side plus an
  estimated spread, about 1.2–1.8% a round trip. Jev's mandate quotes ~1.5%.
- It starts at $10,000 from `forward_log.start` (the first decision is an hour
  later, as that candle closes); the settings are under `jev_paper` in
  `config/default.yaml`.
- Until 2026-10-14 a rule-based policy traded on Jev's direction
  probabilities instead: see [Version 1](#version-1-rule-based-archived).

## Setup

Requires Python 3.11 or newer.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env   # only needed to call Jev yourself
pytest
```

To read the log yourself, check it out next to the code with
`git worktree add data-log origin/data-log` (git ignores it); then
`python -m jevtrade.forward.report` rebuilds the results table, and
`jevtrade.forward.log.load_rows("data-log")` returns every decision joined with
its outcome.

## Configuration

Settings live in `config/default.yaml`, which is validated by pydantic models
in `src/jevtrade/config.py`. Pass `--config path.yaml` to any CLI to use another
file. A misspelled key is an error, not silently ignored. Secrets are read
**only** from environment variables (`.env`, which git ignores), never from YAML.

```yaml
data:
  exchange: coinbaseexchange # api.exchange.coinbase.com, the only exchange supported
  symbols: [BTC/USD, ETH/USD, ...]  # the 82 coins Jev is asked about hourly; all on Coinbase
  timeframe: 1h
  page_limit: 300            # candles per request; Coinbase serves at most 300
  requests_trust_env: true   # honour HTTPS_PROXY / REQUESTS_CA_BUNDLE
```

## Docs

| File | What it covers |
|---|---|
| [docs/experiments.md](docs/experiments.md) | Every version that traded (V1 rules on Jev's forecasts, V2 Jev decides): prompt, period, data, results and lessons |
| [docs/forward-log.md](docs/forward-log.md) | The hourly forward log of Jev's answers: the collect workflow, the `data-log` branch, how calls are scored |
| [docs/jev_prompt.md](docs/jev_prompt.md) | V2's prompt (`agent-1`), and how the account executes it |
| [docs/jev_prompt_v3.md](docs/jev_prompt_v3.md) | V3's prompt (`v3`), generated from `src/jevtrade/v3/prompt.py` |

## Version 1: rule-based (archived)

From 2026-10-06 to 2026-10-14 Jev answered four fixed questions per coin
(24-hour direction at a 3% band, regime, an 8% dip, a clear signal) without
seeing the account, and a rule-based policy traded on the direction
probabilities: buy at p(up) ≥ 0.60 with an edge of 0.40, sell at
p(down) ≥ 0.40, an 8% stop.

| | Return, 10-06 18:00Z to 10-14 21:00Z |
|---|---|
| Jev account | −14.3% (62 trades, 9 winners) |
| Equal-weight buy and hold, 82 coins | −9.5% |
| BTC | −4.5% |

Its direction calls were right 40% of the time against 51% for always
"flat", and its buy signals returned the same as the average coin. The
answers followed the last 24 hours (p(up) vs. the prior 24-hour return:
+0.62), so it bought after rises and sold on the first pullback, most within
hours. The code, the full results and the prompt are on the
[`v1-rule-based`](https://github.com/JaeHyun-Cha-00/Jev_Crypto_Trading/tree/v1-rule-based)
branch; its log stays on `data-log` (schema 1 lines).

## Evaluation validity

Jev may have seen historical market data during training, so results on any
period before its release are **potentially contaminated**. That is why Jev is
judged only on the forward log: answers given hour by hour, scored once the
future they asked about has happened.
