"""Put `src/` on sys.path for the test suite.

`trading_app` is not pip-installed into the venv, so without this the tests
that don't hand-roll their own `sys.path.insert` fail at collection with
ModuleNotFoundError. Living at the rootdir means it also applies if pytest is
ever pointed somewhere other than `tests/`.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))


# ── No outbound side effects from the test suite ─────────────────────────
# The algos' exit/entry paths now raise an in-app notification and a Telegram
# alert. Several tests drive those paths with real algo objects (e.g. the roll
# tests calling _tick with an open position), so without this the suite writes
# into the LIVE notification store — which it did: four identical "EMA
# Confluence — SL HIT NHPC" alerts appeared on the dashboard, one per suite run,
# quoting the roll fixture's numbers (entry 77.5, qty 5400) for a position that
# was never actually closed.
#
# Autouse so it protects every test, including ones written later that have no
# idea a helper deep in the call graph notifies. Tests that WANT to assert on
# notifications patch the same names themselves; monkeypatch applies theirs
# after this one, so they still win.
import pytest


@pytest.fixture(autouse=True)
def _block_outbound_side_effects(monkeypatch):
    try:
        import trading_app.service.notification_service as ns
        monkeypatch.setattr(ns, "create_notification", lambda *a, **k: 0)
    except Exception:
        pass
    try:
        import trading_app.service.telegram_service as ts
        monkeypatch.setattr(
            ts.TelegramService, "send_text",
            lambda self, *a, **k: {"success": True, "blocked_in_tests": True})
    except Exception:
        pass
    # The Swing Momentum value ledger (algo/swing_momentum/sm_daily_values.csv)
    # is written from /signal/<id> as a side effect of pricing a card, so any
    # test that drives that route would otherwise put its fixture's numbers
    # into the real sheet — the one the Live Watch graphs plot. Every test
    # gets a scratch copy; the ledger's own tests patch the same name.
    try:
        import tempfile
        from trading_app.algo.swing_momentum import sm_value_history as vh
        monkeypatch.setattr(vh, "SM_DAILY_VALUES_PATH",
                            os.path.join(tempfile.mkdtemp(), "sm_daily_values.csv"))
    except Exception:
        pass
    # Event blackouts (RBI days, app/utils/event_blackout.py) are read by every entry path
    # off the real clock: on a real event morning the real file would skip the entries the
    # algo tests drive. Every test starts with no events; its own tests patch the same name.
    try:
        import tempfile
        from trading_app.app.utils import event_blackout as eb
        monkeypatch.setattr(eb, "PATH", os.path.join(tempfile.mkdtemp(), "event_blackouts.json"))
        eb._cache.update(mtime=None, events=[])
    except Exception:
        pass
    # Index lots come from today's real contract list (service/fno_contracts.py); a test's must not change with the month.
    try:
        from trading_app.service import fno_contracts as _fc
        monkeypatch.setattr(_fc, "index_lots", lambda today=None: {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60, "MIDCPNIFTY": 120, "SENSEX": 20})
    except Exception:
        pass
    # Option sessions shared between a backtest's threads: one test's fake candles must not answer the next one's.
    try:
        from trading_app.service import cpr_option_service as _cos
        _cos._shared_reads.clear()
    except Exception:
        pass
    # The /backtest 🔖 Saved list (service/saved_strategies.py): never the user's real one.
    try:
        import tempfile
        from trading_app.service import saved_strategies as ss
        monkeypatch.setattr(ss, "PATH", os.path.join(tempfile.mkdtemp(), "bt_saved_strategies.json"))
        from trading_app.service import combined_strategies as cst      # the Combined popup's copy of it
        monkeypatch.setattr(cst, "PATH", os.path.join(tempfile.mkdtemp(), "bt_combined_strategies.json"))
        from trading_app.service import renko_all_symbols as ras
        monkeypatch.setattr(ras, "DIR", os.path.join(tempfile.mkdtemp(), "renko_scan"))
    except Exception:
        pass
    # The Stock Option live algo: its strategies, open positions and trades are the user's real ones.
    try:
        import tempfile
        from trading_app.algo.stock_option import stock_option_algo as _so
        from trading_app.service import stock_option_set as _sos
        _d = tempfile.mkdtemp()
        monkeypatch.setattr(_sos, "PATH", os.path.join(_d, "stock_option_set.json"))
        monkeypatch.setattr(_so, "STATE_FILE", os.path.join(_d, "stock_option_state.json"))
        monkeypatch.setattr(_so, "HISTORY_FILE", os.path.join(_d, "stock_option_trades_history.json"))
    except Exception:
        pass


@pytest.fixture
def retired_specs(monkeypatch):
    """Simple Trader-chassis strategies taken off /algo (sim.RETIRED) back in the lists, for tests of the chassis itself
    that run on one of them. They still template the 🏆 / ⭐ copies."""
    from trading_app.algo.simple_trader import simple_trader_algo as algo
    from trading_app.app.routes import api
    from trading_app.service import simple_trader_live_engine as sim
    for n, sp in sim.RETIRED.items():
        monkeypatch.setitem(sim.SPECS, n, sp)
        monkeypatch.setitem(algo.PROFILES, n, algo.SimpleProfile(sp))
        monkeypatch.setitem(api._STBB_FLAGS, f'st{n}', sim.broker_key(sp))
