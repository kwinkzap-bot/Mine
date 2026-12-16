"""Live algos' candles go ahead of charts and backtests in the Fyers queue (2026-12-16)."""
import threading
import time

import pytest

from trading_app.service import fyers_data_service as fds
from trading_app.service import multichart_service as mc
from trading_app.service import provider_logic as pl
from trading_app.service.fyers_data_service import (
    FyersRateLimiter, PRIORITY_BULK, PRIORITY_CHART, PRIORITY_CRITICAL)

ARGS = ('NSE:NIFTY50-INDEX', '2026-12-01', '2026-12-16', 'minute')


class _Sdk:
    """A fake Fyers client: no network."""

    def __init__(self, gate=None):
        self.calls, self.gate = 0, gate

    def history(self, data=None):
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(5)
        return {'s': 'ok', 'candles': [[1797392700, 1, 2, 0.5, 1.5, 0]]}


@pytest.fixture
def adapter(monkeypatch):
    lanes = []

    class _Limiter:
        def wait(self, priority=PRIORITY_CRITICAL, max_wait=None):
            lanes.append(priority)
            return True

    monkeypatch.setattr(fds, '_rate_limiter', _Limiter())
    monkeypatch.setattr(fds, '_FYERS_HIST_CACHE', {})
    ad = fds.FyersDataServiceAdapter.__new__(fds.FyersDataServiceAdapter)
    ad.__dict__['fyers'] = _Sdk()
    ad.lanes = lanes
    return ad


def _chain(monkeypatch, adapter, env=None):
    from trading_app.app.utils.user_env import UserEnvManager
    monkeypatch.setattr(UserEnvManager, 'get_user_var', staticmethod(lambda u, k, d='': (env or {}).get(k, d)))
    monkeypatch.setattr(pl, '_get_fyers_adapter', lambda u: adapter)


@pytest.mark.parametrize('context, lane', [
    ('algo_st1', PRIORITY_CRITICAL), ('algo_st7', PRIORITY_CRITICAL), ('algo_st161', PRIORITY_CRITICAL),
    ('algo_so', PRIORITY_CHART)])
def test_the_simple_trader_algos_read_in_the_first_lane(monkeypatch, adapter, context, lane):
    _chain(monkeypatch, adapter)
    assert mc.algo_provider(context, 'Mine').historical_data(*ARGS, use_cache=False)
    assert adapter.lanes == [lane]


def test_a_page_replaying_an_algos_feed_stays_with_the_charts(monkeypatch, adapter):
    _chain(monkeypatch, adapter)
    mc.algo_provider('algo_st1', 'Mine').historical_data(*ARGS, use_cache=False, priority=PRIORITY_CHART)
    assert adapter.lanes == [PRIORITY_CHART]


def test_everything_else_keeps_the_chart_lane(adapter):
    adapter.historical_data(*ARGS, use_cache=False)
    assert adapter.lanes == [PRIORITY_CHART]


def test_the_lane_is_not_passed_to_icici(monkeypatch, adapter):
    class _Icici:
        def historical_data(self, instrument_token, from_date, to_date, interval, use_cache=True):
            return [{'close': 3}]

    _chain(monkeypatch, adapter, {'ALGO_ST4_DATA_PROVIDER': 'ICICI'})
    monkeypatch.setattr(pl, '_get_icici_adapter', lambda u: _Icici())
    assert mc.algo_provider('algo_st4', 'Mine').historical_data(*ARGS, use_cache=False) == [{'close': 3}]


def test_an_algo_does_not_wait_for_busy_chart_reads(adapter):
    """Four slow chart reads fill the charts' places, one of them asking for the very same candles."""
    gate = threading.Event()
    slow = adapter.__dict__['fyers'] = _Sdk(gate)
    ts = [threading.Thread(target=adapter.historical_data, args=(ARGS[0], f'2026-12-0{i}', *ARGS[2:]),
                           kwargs={'use_cache': False}) for i in range(1, 5)]
    try:
        [t.start() for t in ts]
        end = time.time() + 5
        while slow.calls < 4 and time.time() < end:
            time.sleep(0.01)
        assert slow.calls == 4
        adapter.__dict__['fyers'] = _Sdk()
        out = []
        t = threading.Thread(target=lambda: out.append(
            adapter.historical_data(*ARGS, use_cache=False, priority=PRIORITY_CRITICAL)))
        t.start(); t.join(2)
        assert out and out[0]
    finally:
        gate.set()
        [t.join(5) for t in ts]


@pytest.mark.parametrize('lane', [PRIORITY_CHART, PRIORITY_BULK])
def test_an_algo_goes_ahead_of_calls_already_queued(lane):
    lim = FyersRateLimiter(8.0)
    done = []

    def call(p):
        lim.wait(p)
        done.append(p)

    lim.wait(lane)
    queued = [threading.Thread(target=call, args=(lane,)) for _ in range(10)]
    [t.start() for t in queued]
    time.sleep(0.05)
    started = time.time()
    call(PRIORITY_CRITICAL)
    took = time.time() - started
    ahead = done.index(PRIORITY_CRITICAL)
    [t.join(5) for t in queued]
    assert ahead <= 2 and took < 0.5        # it waited its turn behind ten (1.25 s) before
    assert len(done) == 11                  # and nobody queued was lost


def test_the_pace_holds_with_both_lanes_calling():
    lim = FyersRateLimiter(8.0)
    started = time.time()
    ts = [threading.Thread(target=lim.wait, args=(p,)) for p in [PRIORITY_CHART, PRIORITY_CRITICAL] * 6]
    [t.start() for t in ts]
    [t.join(10) for t in ts]
    assert time.time() - started >= 11 * 0.125 - 0.02
    assert lim.stats()['by_lane'] == {PRIORITY_CRITICAL: 6, PRIORITY_CHART: 6, PRIORITY_BULK: 0}


def test_waiting_for_the_second_is_not_a_refusal():
    lim = FyersRateLimiter(8.0)
    assert lim.wait(PRIORITY_BULK) and lim.wait(PRIORITY_BULK, max_wait=0.0) is True
