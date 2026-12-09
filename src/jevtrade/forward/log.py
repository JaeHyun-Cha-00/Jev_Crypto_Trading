"""Reading the forward log back: Jev's decisions joined with what happened next.

The collect workflow writes `decisions/YYYY-MM-DD.jsonl` and
`outcomes/YYYY-MM-DD.jsonl` to the `data-log` branch (see
jevtrade.collect.collector). `load_rows` reads a local checkout of that branch
(`git worktree add data-log origin/data-log`), keeps one decision per coin and
hour, joins each with its outcome, and scores the choice: whether each buy,
wait, hold and sell was right given what the price did over the horizon. It
only reads: no writes, model calls or exchange calls.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger(__name__)

FOLDERS = ("decisions", "outcomes")
CHOICES = {"entry": ("buy_small", "buy_normal", "buy_large", "wait"), "manage": ("hold", "sell")}
BUYS = CHOICES["entry"][:3]
_DAYFILE = re.compile(r"^\d{4}-\d{2}-\d{2}\.jsonl$")
# Large or debugging-only fields that nothing reading the log back uses.
# Dropping them as each line is parsed keeps 100k+ lines to a few hundred MB.
_DROP = ("state", "raw_response", "schema", "cb_price_at", "requested_model", "questions_hash",
         "probs", "input_tokens", "attempts", "generation_id", "input_hash")


def parse_jsonl(text: str) -> list[dict]:
    """One record per non-empty line, without the fields in `_DROP`; unreadable lines are skipped."""
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            log.warning("skipping unreadable forward-log line")
            continue
        if isinstance(rec, dict) and "symbol" in rec and "candle_ts" in rec:
            for k in _DROP:
                rec.pop(k, None)
            out.append(rec)
    return out


def right(question: str | None, pick: str | None, ret: float, round_trip: float) -> bool | None:
    """Whether a choice beat its alternative over the horizon (`ret` and `round_trip` as fractions).

    A buy is right when the move more than repaid a round trip of costs, and
    a wait when it didn't. Holding is right when the price then rose, and
    selling when it didn't: the exit is paid either way.
    """
    if question == "entry" and pick in CHOICES["entry"]:
        return (ret > round_trip) == (pick != "wait")
    if question == "manage" and pick in CHOICES["manage"]:
        return (ret > 0) == (pick == "hold")
    return None


def join(decisions: list[dict], outcomes: list[dict], round_trip: float = 0.0) -> list[dict]:
    """One row per (symbol, candle), newest first: the latest decision line for it, with Jev's
    `choice`, its probabilities (`p_choice`, `p_buy`, `p_sell`), the `outcome` (None until the
    horizon closes) and whether the choice was `right`. The decision records are updated in place."""
    final: dict[tuple[str, int], dict] = {}
    for d in sorted(decisions, key=lambda r: str(r.get("called_at") or "")):
        final[(d["symbol"], d["candle_ts"])] = d   # a later line for the same candle wins
    outs = {(o["symbol"], o["candle_ts"]): o for o in outcomes}
    rows = []
    for key, d in final.items():
        q = d.get("question")
        ans = (d.get("answers") or {}).get(q) or {} if d.get("status") == "answered" else {}
        pick = ans.get("choice") if ans.get("choice") in CHOICES.get(q, ()) else None
        probs = ans.get("probabilities") or {}
        o = outs.get(key)
        d.update(
            choice=pick,
            p_choice=float(probs[pick]) if pick and pick in probs else None,
            p_buy=round(sum(float(probs.get(b) or 0) for b in BUYS), 6) if pick and q == "entry" else None,
            p_sell=float(probs.get("sell") or 0) if pick and q == "manage" else None,
            outcome=o,
            right=right(q, pick, o["ret_pct"] / 100, round_trip) if pick and o else None,
        )
        rows.append(d)
    rows.sort(key=lambda r: (-r["candle_ts"], r["symbol"]))
    return rows


def load_rows(log_dir: str | Path, start_ms: int | None = None, round_trip: float = 0.0) -> list[dict]:
    """Every decision in a data-log checkout from `start_ms` on, joined and scored (see `join`)."""
    root = Path(log_dir)
    if not (root / "decisions").is_dir():
        raise FileNotFoundError(f"{root} has no decisions/: check out the data-log branch there "
                                f"(git worktree add {root} origin/data-log)")
    first = time.strftime("%Y-%m-%d.jsonl", time.gmtime(start_ms / 1000)) if start_ms is not None else ""
    data = {}
    for folder in FOLDERS:
        d = root / folder
        names = sorted(p.name for p in d.glob("*.jsonl") if _DAYFILE.match(p.name) and p.name >= first) \
            if d.is_dir() else []   # no outcomes/ until the first horizon closes
        recs = [r for n in names for r in parse_jsonl((d / n).read_text())]
        data[folder] = recs if start_ms is None else [r for r in recs if r["candle_ts"] >= start_ms]
    return join(data["decisions"], data["outcomes"], round_trip)
