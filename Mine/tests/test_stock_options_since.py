"""Where a stock's option prices begin (cpr_option_service.stock_options_since)."""
import pandas as pd
import pytest

from trading_app.service import cpr_option_service as cos, icici_data_service as ids

DAYS = [d for d in pd.bdate_range('2020-01-01', '2026-12-18')]
MINUTES = pd.DataFrame({'close': 1000.0}, index=pd.DatetimeIndex([d + pd.Timedelta(hours=9, minutes=15) for d in DAYS]))


@pytest.fixture
def stock(monkeypatch):
    monkeypatch.setattr(cos, 'stock_spec', lambda s: {'lot': 100, 'step': 10})
    monkeypatch.setattr(ids, 'cached_option_days', lambda root: [])


def _ask(has, start='2020-01-01', symbol='XYZ'):
    asked = []

    def fetch(con, day):
        asked.append(day.isoformat())
        return [{'time': '09:15'}] if has(day.isoformat()) else []
    return cos.stock_options_since(symbol, MINUTES, start, '2026-12-18', fetch), asked


@pytest.mark.parametrize('first', ['2020-02', '2023-01', '2025-07', '2026-11'])
def test_the_first_month_is_found_in_a_few_requests(stock, first):
    since, asked = _ask(lambda d: d >= first)
    assert since == f'{first}-01' and len(asked) <= 48


def test_a_stock_with_prices_from_the_start_is_left_alone(stock):
    since, asked = _ask(lambda d: True)
    assert since == '2020-01-01' and len(asked) <= 4
    assert _ask(lambda d: d >= '2025-07', start='2025-07-01')[0] == '2025-07-01'      # asking again from there moves nothing


def test_a_hole_is_not_the_beginning(stock):
    assert _ask(lambda d: d >= '2024-12' and d[:7] != '2025-05')[0] == '2024-12-01'


def test_saved_sessions_answer_without_a_request(stock, monkeypatch):
    monkeypatch.setattr(ids, 'cached_option_days', lambda root: [(d.strftime('%Y-%m-%d'), d >= pd.Timestamp('2025-07-01')) for d in DAYS[::4]])
    assert _ask(lambda d: pytest.fail('asked')) == ('2025-07-01', [])


def test_no_answer_changes_nothing(stock):
    def down(_d):
        raise OSError('no session')
    assert _ask(down)[0] == '2020-01-01' and _ask(down, symbol='NIFTY') == ('2020-01-01', [])
