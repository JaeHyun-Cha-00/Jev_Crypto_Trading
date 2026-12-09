# Forward data collection (GitHub Actions)

`.github/workflows/collect.yml` runs at 1 minute past every hour, again at 31
minutes past as a backstop, and on demand via **Run workflow**. Each run:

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

GitHub can delay or skip scheduled runs. The :31 run is the backstop: it
asks only about closed candles not logged yet (looking back up to 24), so it
fills an hour the :01 run missed, and after a normal hour it calls nothing.
(Until 2026-12-09 the Render dashboard did this instead, by starting a run
when none had started by :03; it is archived on the `v2-dashboard` branch.)

## Scoring

`jevtrade.forward.log` reads the `data-log` branch back and scores each call
once the `horizon_bars` it asked about have passed (24 hours, so a call made
at 10:00 is scored at 10:00 the next day). A buy is right when the price then
rose by more than a round trip of costs, a wait when it didn't; a hold is
right when the price then rose, a sell when it didn't. The README's results
table (`jevtrade.forward.report`) and the notebooks read the log the same way.

Configure it under `forward_log` in `config/default.yaml`:

| Key | Default | Meaning |
|---|---|---|
| `source` | `github` | `github` (HTTPS), `local` (a directory) or `off` |
| `repo`, `branch` | this repo, `data-log` | where `source: github` reads |
| `local_dir` | `data-log` | for `source: local`, e.g. `git worktree add data-log origin/data-log` |
| `refresh_seconds` | `300` | re-read at most this often; a failed refresh keeps the last good data |
| `max_days` | `400` | newest day files to load; the account is replayed from `start`, so it must reach back that far |
| `token_env` | `GITHUB_TOKEN` | env var with an optional GitHub token |

The GitHub source lists files with the contents API and downloads only new
or changed day files. The repo is public, so no token is needed; a
`GITHUB_TOKEN` with read-only Contents access lifts GitHub's rate limit. It
only reads: no writes, model calls or exchange calls.
