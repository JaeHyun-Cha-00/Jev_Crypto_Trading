"""The README table while V3 runs: two venue accounts and two holds, no verdict."""

from jevtrade.config import AppConfig
from jevtrade.forward.report import END, START
from jevtrade.v3 import report

import test_v3_evaluate as t


def app():
    c = AppConfig()
    c.v3 = t.cfg()
    return c


def test_table_shows_both_venues_and_the_holds():
    c = t.closes()
    block = report.table(t.decisions(c, skill=True), c, app(), now=0)
    assert block.startswith(START) and block.endswith(END)
    assert "| | Jev · Coinbase | Jev · Binance | Equal-weight hold (12 coins) |" in block
    for label in ("Balance", "Last 24 hours", "Last 7 days", "Since start", "Worst drawdown"):
        assert f"| {label} |" in block
    assert "Monitoring only" in block and "edge" not in block.lower()   # no primary metric while it runs


def test_before_the_first_hour():
    assert "no hour logged yet" in report.table([], [], app(), now=0)
