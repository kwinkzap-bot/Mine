"""Candle Breakout backtest on real NIFTY 30-second bars: 2026-11-11 / 12 and the Muhurat
session of Sun 2026-11-08.

* 11-12 books 25234.45 → 25318.32 TARGET, what the live algo booked that day.
* 11-11 buys the 09:16:00 bar's open (25337.15, above the 25336.85 range high) and is stopped
  at 09:16:22, inside that bar.
* 11-08 Muhurat (14:20 open) is not a session it trades.

The live algo these days came from was removed on 2026-12-10; the backtest stays.
"""
import pandas as pd

from trading_app.Backtest.second_candle_engine import SecondCandleBacktestEngine

IST = 'Asia/Kolkata'
P = {'candle_index': 2, 'rr_ratio': 2.5, 'exit_hour': 15, 'exit_minute': 25,
     'enable_long': True, 'enable_short': True}

_1111 = [
    (25337.80, 25337.80, 25263.80, 25319.95),   # 09:15:00
    (25317.55, 25336.85, 25315.05, 25336.85),   # 09:15:30  range candle
    (25337.15, 25344.45, 25309.20, 25314.15),   # 09:16:00  opens above the high, hits the low
    (25315.05, 25344.65, 25315.05, 25340.90),   # 09:16:30
    (25341.35, 25347.05, 25325.55, 25328.80),   # 09:17:00
    (25329.55, 25338.05, 25320.90, 25328.80),   # 09:17:30
    (25329.70, 25345.85, 25326.05, 25345.30),   # 09:18:00
    (25345.60, 25352.15, 25341.35, 25350.55),   # 09:18:30
    (25351.75, 25365.50, 25349.95, 25363.40),   # 09:19:00
]

_1112 = [
    (25213.5, 25216.9, 25142.95, 25204.8),      # 09:15:00
    (25203.15, 25234.45, 25200.9, 25229.6),     # 09:15:30  range candle
    (25229.4, 25250.9, 25219.8, 25245.75),      # 09:16:00  breakout
    (25251.2, 25257.05, 25239.55, 25240.7),
    (25245.5, 25266.15, 25236.9, 25261.55),
    (25266.1, 25272.55, 25255.4, 25256.5),
    (25260.8, 25285.6, 25258.75, 25278.55),
    (25281.6, 25295.7, 25277.85, 25294.6),
    (25299.4, 25299.45, 25284.9, 25285.35),
    (25287.1, 25301.55, 25284.55, 25301.15),
    (25303.05, 25312.4, 25295.7, 25295.7),
    (25298.1, 25298.1, 25275.85, 25281.45),
    (25285.75, 25291.45, 25282.35, 25288.05),
    (25289.8, 25292.3, 25282.9, 25287.75),
    (25289.95, 25295.35, 25280.8, 25281.0),
    (25282.3, 25282.3, 25271.4, 25272.85),
    (25275.25, 25299.7, 25266.55, 25297.55),
    (25300.85, 25300.85, 25289.35, 25292.55),
    (25294.5, 25294.5, 25286.1, 25293.6),
    (25295.4, 25300.8, 25291.95, 25298.45),
    (25301.15, 25306.9, 25298.9, 25304.95),
    (25306.7, 25313.75, 25304.75, 25313.1),
    (25316.55, 25326.05, 25313.45, 25322.35),   # 09:26:00  target 25318.32
    (25324.5, 25331.85, 25322.1, 25331.3),
]


def _frame(day, rows, start='09:15'):
    base = pd.Timestamp(f'{day} {start}', tz=IST)
    stamps = [base + pd.Timedelta(seconds=30 * i) for i in range(len(rows))]
    return pd.DataFrame([{'date': ts.tz_localize(None), 'open': o, 'high': h, 'low': l,
                          'close': c, 'volume': 1} for ts, (o, h, l, c) in zip(stamps, rows)])


def _backtest(df):
    trades, _ = SecondCandleBacktestEngine(
        df=df, candle_index=P['candle_index'], rr_ratio=P['rr_ratio'],
        exit_hour=P['exit_hour'], exit_minute=P['exit_minute'],
        enable_long=P['enable_long'], enable_short=P['enable_short']).run()
    return trades


def test_2026_11_12_backtest_books_live_levels():
    df = _frame('2026-11-12', _1112)
    (t,) = _backtest(df)
    assert (t['entry_price'], round(t['exit_price'], 2), t['exit_reason']) == \
           (25234.45, 25318.32, 'TG Hit')
    assert t['entry_time'].endswith('09:16:00') and t['exit_time'].endswith('09:26:00')


def test_2026_11_11_backtest_is_the_gap_open_stopped_in_its_own_bar():
    df = _frame('2026-11-11', _1111)
    (t,) = _backtest(df)
    assert (t['entry_price'], t['exit_price'], t['exit_reason']) == (25337.15, 25315.05, 'SL Hit')


def test_a_muhurat_session_is_not_traded():
    muhurat = _frame('2026-11-08', _1112, start='14:20')
    assert _backtest(muhurat) == []
    regular = _frame('2026-11-12', _1112)
    assert len(_backtest(pd.concat([muhurat, regular], ignore_index=True))) == 1
