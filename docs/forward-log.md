# Forward data collection (GitHub Actions)

`.github/workflows/collect.yml` is started at 1 minute past every hour by an
external cron (below), again by its own schedule at :17 as a backup, and on
demand via **Run workflow**. Each run:

- reads every coin's current Coinbase price in one call and logs it on the
  newest candle's line (`cb_price`, `cb_price_at`): that hour's trades fill at it;
- fetches recent public 1h candles from Coinbase for every coin in `data.symbols`;
- walks the closed candles not asked about yet, oldest first, looking back at
  most 24 candles but never before the newest hour already logged: for each
  hour it replays the account, asks Jev (the pinned snapshot) once per coin with
  the fixed prompt (`entry` for a coin the account doesn't hold, `manage` for
  one it does, see `docs/jev_prompt.md`), and executes the hour's choices;
- logs the realized outcome of each decision once its horizon has closed;
- commits the JSONL files to the orphan `data-log` branch, never to main.

`forward_log.start` is a fresh-start cutoff: the collector never asks about a
candle before it (the backfill stops there), and readers of the log ignore
earlier lines, so the portfolio starts at its full balance and the scores start empty.
To restart, move it to a later hour; earlier lines stay on `data-log`.

Each hour's calls step Jev's paper account (`src/jevtrade/forward/agent.py`),
so the next hour's questions show the positions Jev just chose. An hour's
answers are final: a call that got no response is logged with
`status: "error"`, does nothing, and is not asked again. The key comes
from the `OPENROUTER_API_KEY` repository secret (Settings → Secrets and
variables → Actions); the run stops before any call if it is missing. Each
call costs money: about $0.00008 at the recorded ~2,000 input tokens, so the
default 82 coins hourly is roughly $0.16 a day (about $4.70 a month). Trim
`data.symbols` to spend less. A coin whose candles can't be fetched is skipped
for that run and retried the next hour; the other coins still run.

Locally, against any directory:

```bash
python -m jevtrade.collect --out data-log --max-backfill 24
```

GitHub delays scheduled runs and drops many of them: from 2026-11-05 to 12-08
it ran about 30% of this workflow's hourly schedule. So since 2026-12-09 a
[cron-job.org](https://cron-job.org) job starts it at :01 each hour with
`POST https://api.github.com/repos/JaeHyun-Cha-00/jev_crypto_trading/actions/workflows/collect.yml/dispatches`,
body `{"ref":"main"}`, and a fine-grained token allowed only to run this
repo's workflows (Actions: read and write; it expires 2027-10-02). A run asks
only about closed candles not logged yet (looking back up to 24), so the
workflow's own :17 schedule calls nothing after a normal hour and fills in an
hour the cron missed. (Until 2026-12-09 the Render dashboard started a run
whenever none had started by :03; it is archived on the `v2-dashboard` branch.)

## Reading it back

`jevtrade.forward.log.load_rows(log_dir, start_ms)` reads a checkout of the
`data-log` branch (`git worktree add data-log origin/data-log`; git ignores
it), keeps the latest line per coin and hour, joins each decision with its
outcome, and scores the call once the `horizon_bars` it asked about have
passed (24 hours, so a call made at 10:00 is scored at 10:00 the next day). A
buy is right when the price then rose by more than a round trip of costs, a
wait when it didn't; a hold is right when the price then rose, a sell when it
didn't. The README's results table (`jevtrade.forward.report`) and the
notebooks read the log this way, from `forward_log.start` on.

| `forward_log` key | Default | Meaning |
|---|---|---|
| `local_dir` | `data-log` | where the checkout of the branch is |
| `start` | the current version's first candle | lines before it are left out; see `docs/experiments.md` |
