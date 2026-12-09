# data-log

Written by the hourly `collect` workflow on main (`python -m jevtrade.collect`).
Jev trades a paper account here: each line is its choice for one coin and
hour. Nothing places real orders.

- `decisions/YYYY-MM-DD.jsonl`: one line per Jev call, per symbol and closed 1h
  candle (day = the candle's open time, UTC), with that candle's `open`, `high`,
  `low`, `close` and `volume` (base units) and `called_at`, when the call was made.
  From schema 2 on, `question` is the question asked (`entry` when the account
  didn't hold the coin, `manage` when it did), `shown` is the account and
  position Jev was shown, and `prompt_version` names the prompt's wording.
  Lines for the newest candle of a run also carry the coin's Coinbase price at
  the start of that run (`cb_price`, `cb_price_at`; absent when Coinbase couldn't
  be read): that hour's trades fill at it. `status` is `answered`, `abstain`
  (Jev responded but the answer was unusable) or `error` (no response); either
  of the last two does nothing. `answers` holds every answer as Jev returned it.
  Schema 1 lines (before the agent prompt) answered the old direction questions.
- `state/YYYY-MM-DD.jsonl.gz`: the state text Jev was shown for each call,
  keyed by `symbol`, `candle_ts` and `input_hash` (gzip; `zcat` reads it).
- `outcomes/YYYY-MM-DD.jsonl`: the realized outcome of each decision once its
  horizon has closed, keyed by `symbol` and `candle_ts`.

The files above are versions 1 and 2. Version 3 (Jev trades a Coinbase and a
Binance account, each told its own costs; see docs/experiments.md on main)
writes under `v3/`:

- `v3/decisions/YYYY-MM-DD.jsonl`: one line per call, keyed by `venue`,
  `symbol` and `candle_ts`, with the `costs` Jev was shown and the `fill` its
  answer gets (`prompt_version: v3`, `schema: 3`).
- `v3/state/YYYY-MM-DD.jsonl.gz`: the state text Jev was shown, per venue.
- `v3/closes/YYYY-MM-DD.jsonl`: every V3 coin's Coinbase candle each hour, which
  V3's returns are measured on.
