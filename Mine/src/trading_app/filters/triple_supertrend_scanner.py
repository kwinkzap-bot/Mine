"""Triple SuperTrend scanner — daily candles, SuperTrend (10, 3), (10, 3.5), (10, 4).

Added 2026-11-30 (the /scanners 🟢 3 ST tab). Every F&O futures stock plus the
indices, on DAILY candles. Two setups, each with an UP and a DOWN side:

  touch    — all three SuperTrends are green (up), the day's LOW touches at
             least one of the green lines (low ≤ line × (1 + tol %)) and the
             day CLOSES ABOVE all three. DOWN mirrors it: all three red, the
             HIGH reaches a red line, the close is below all three.
  break    — EACH of the three SuperTrends turned that colour within the last
             N sessions (N = 1 means on the selected day itself) and all three
             still are: the price has broken through all three lines, up or
             down, together, and has not given it back. Until the evening of
             2026-11-30 only the moment the LAST line turned counted, so
             ENRIN (10,3 green on 11-12, 10,3.5 on 11-13, 10,4 on 11-30) read
             as a fresh break; now its oldest turn, 11 sessions back, keeps
             it out. Same for HAL that day (10,3 re-turned, the others 17d).
  both     — a touch on the selected day AND a break within the last N.

The scan reads every symbol once per date and keeps the readings; the setup,
side, N and tolerance are applied afterwards by select_matches(), so changing
them on the page never re-reads Fyers.

SuperTrend is the app's one implementation (Backtest/st_bb_rsi_engine.supertrend,
ATR = Wilder's RMA, direction flips when the close crosses the PREVIOUS bar's
band — the classic community "SuperTrend" script), run over ~300 calendar days
so the path-dependent bands have settled.

Data comes from Fyers, like the W CPR Open scanner did (ICICI's equity candles
carry stray highs/lows). The selected day's bar, when the daily series does
not have it yet (a session still trading), is built from its 30-minute bars —
so a scan in market hours reads the day so far, and its close is the last price.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, TYPE_CHECKING

import numpy as np
import pandas as pd

from trading_app.Backtest.st_bb_rsi_engine import supertrend

if TYPE_CHECKING:
    from trading_app.filters.cpr_filter import CPRFilterService

logger = logging.getLogger(__name__)

# (ATR period, multiplier) — the three lines on the user's chart.
SUPERTRENDS = ((10, 3.0), (10, 3.5), (10, 4.0))
# Row keys for each line: st_3, st_3_5, st_4.
ST_KEYS = tuple('st_' + f'{m:g}'.replace('.', '_') for _, m in SUPERTRENDS)
ST_LABELS = tuple(f'{p},{m:g}' for p, m in SUPERTRENDS)

MODES = ('touch', 'break', 'both')
SIDES = ('up', 'down', 'both')
DAYS_CHOICES = (1, 2, 3, 5)
# Capped at 0.1 % (the evening of 2026-11-30): a tolerance is only for a low that
# stops a hair short of the line (LUPIN 2024-09-23, 0.05 short). At 0.5 %,
# HDFCBANK 2025-11-07 (low 974.75, 4.25 above the 970.5 line) read as a touch.
MAX_TOL = 0.1
TOL_CHOICES = (0.0, 0.05, 0.1)
# Since 2026-11-30 (evening) a touch is also a REJECTION candle: the wick on
# the line's side is at least this % of the day's range. From the user's eight
# LUPIN samples (2019-08-23 … 2026-04-02), whose line-side wicks run 28-86 %
# while the colour and where the close sits vary: it keeps all eight and drops
# a candle that only opened on the line and ran. The default tolerance is
# 0.1 % because one of them (2024-09-23) stopped 0.05 short of the line.
WICK_CHOICES = (0.0, 25.0, 40.0, 60.0)
DEFAULT_MODE, DEFAULT_SIDE, DEFAULT_DAYS, DEFAULT_TOL = 'touch', 'both', 3, 0.1
DEFAULT_WICK = 25.0

# Calendar days of daily history per symbol — one Fyers request (its daily
# cap is 366 days), enough for the bands to forget their seed.
_LOOKBACK_DAYS = 300
_MIN_BARS = 30
_WORKERS = 4


def _r(v: Optional[float]) -> Optional[float]:
    return None if v is None or not np.isfinite(v) else round(float(v), 2)


def evaluate(df: pd.DataFrame, session_date) -> Optional[Dict]:
    """The three SuperTrends on `df`'s daily bars as of `session_date`.

    Returns the day's OHLC, each line and its direction (with `<key>_age`,
    the sessions since that line last turned, 0 = on the selected day), the
    shared direction (`all_dir`: +1 all green, −1 all red, 0 mixed) and
    `streak` — the age of the OLDEST of the three turns, i.e. how many
    sessions ago the first of them turned (None when mixed, or when a line's
    run reaches back to the start of the history). `break_date` is that
    first turn's date, `all3_date` the day the last one completed the set.
    None when the bars cannot answer.
    """
    if df is None or df.empty:
        return None
    day = pd.Timestamp(session_date).normalize()
    df = df.sort_index()
    df = df[df.index.normalize() <= day]
    if len(df) < _MIN_BARS or df.index[-1].normalize() != day:
        return None

    h, l, c = (df[k].to_numpy(float) for k in ('high', 'low', 'close'))
    lines, dirs = [], []
    for period, mult in SUPERTRENDS:
        line, direction = supertrend(h, l, c, period, mult)
        lines.append(line)
        dirs.append(direction)
    dirs_arr = np.vstack(dirs)
    shared = np.where((dirs_arr == 1).all(axis=0), 1,
                      np.where((dirs_arr == -1).all(axis=0), -1, 0))
    if not all(np.isfinite(line[-1]) for line in lines):
        return None

    def age(line, direction):
        # Sessions since this line last turned; None if its run reaches back
        # to bars where it was still undefined (no known start).
        i = len(direction) - 1
        while i > 0 and direction[i - 1] == direction[-1] and np.isfinite(line[i - 1]):
            i -= 1
        if i == 0 or not np.isfinite(line[i - 1]):
            return None
        return len(direction) - 1 - i

    ages = [age(line, d) for line, d in zip(lines, dirs)]
    all_dir = int(shared[-1])
    streak = break_date = all3_date = None
    if all_dir and all(a is not None for a in ages):
        streak = max(ages)
        break_date = df.index[-1 - streak].strftime('%Y-%m-%d')
        all3_date = df.index[-1 - min(ages)].strftime('%Y-%m-%d')

    prev_close = float(c[-2])
    row = {
        'date': day.strftime('%Y-%m-%d'),
        'open': _r(df['open'].iloc[-1]), 'high': _r(h[-1]), 'low': _r(l[-1]),
        'close': _r(c[-1]), 'prev_close': _r(prev_close),
        'change_pct': round((c[-1] - prev_close) / prev_close * 100, 2) if prev_close else 0.0,
        'all_dir': all_dir, 'streak': streak, 'break_date': break_date,
        'all3_date': all3_date,
    }
    for key, line, direction, a in zip(ST_KEYS, lines, dirs, ages):
        row[key] = _r(line[-1])
        row[key + '_dir'] = int(direction[-1])
        row[key + '_age'] = a
    return row


def rejection_wick_pct(row: Dict, side: str) -> float:
    """The wick on the line's side — lower for 'up', upper for 'down' — as a %
    of the day's High − Low (0 for a flat day)."""
    rng = row['high'] - row['low']
    if rng <= 0:
        return 0.0
    if side == 'up':
        return (min(row['open'], row['close']) - row['low']) / rng * 100
    return (row['high'] - max(row['open'], row['close'])) / rng * 100


def touch(row: Dict, side: str, tol_pct: float = DEFAULT_TOL,
          min_wick_pct: float = 0.0) -> Optional[List[str]]:
    """The lines the day touched on `side` ('up' | 'down') and closed beyond
    all three of, as a rejection candle (line-side wick ≥ `min_wick_pct` % of
    the range), or None when it is not a touch."""
    lines = [row.get(k) for k in ST_KEYS]
    if any(v is None for v in lines):
        return None
    if min_wick_pct and rejection_wick_pct(row, side) < min_wick_pct:
        return None
    f = tol_pct / 100.0
    if side == 'up':
        if row['all_dir'] != 1 or not all(row['close'] > v for v in lines):
            return None
        hit = [lab for lab, v in zip(ST_LABELS, lines) if row['low'] <= v * (1 + f)]
    else:
        if row['all_dir'] != -1 or not all(row['close'] < v for v in lines):
            return None
        hit = [lab for lab, v in zip(ST_LABELS, lines) if row['high'] >= v * (1 - f)]
    return hit or None


def broke(row: Dict, side: str, days: int = DEFAULT_DAYS) -> bool:
    """Each of the three turned `side`'s colour within the last `days` sessions."""
    want = 1 if side == 'up' else -1
    return row['all_dir'] == want and row['streak'] is not None and row['streak'] < days


def gap_pct(row: Dict, side: str) -> Optional[float]:
    """How far the day's low (up) / high (down) stayed from the NEAREST line,
    in % of that line — negative means it went through it."""
    lines = [row.get(k) for k in ST_KEYS if row.get(k)]
    if not lines:
        return None
    if side == 'up':
        return round(min((row['low'] - v) / v * 100 for v in lines), 2)
    return round(min((v - row['high']) / v * 100 for v in lines), 2)


def select_matches(rows: List[Dict], mode: str = DEFAULT_MODE, side: str = DEFAULT_SIDE,
                   days: int = DEFAULT_DAYS, tol_pct: float = DEFAULT_TOL,
                   min_wick_pct: float = DEFAULT_WICK) -> List[Dict]:
    """The rows `mode` keeps on `side`, each tagged with `signal` ('UP' |
    'DOWN'), `touched` (the lines touched) and `gap_pct`. Indices first, then
    the freshest break, then the closest touch."""
    mode = mode if mode in MODES else DEFAULT_MODE
    sides = ('up', 'down') if side not in ('up', 'down') else (side,)
    out = []
    for r in rows:
        for s in sides:
            hit = touch(r, s, tol_pct, min_wick_pct) if mode in ('touch', 'both') else None
            if mode in ('touch', 'both') and not hit:
                continue
            if mode in ('break', 'both') and not broke(r, s, days):
                continue
            out.append({**r, 'signal': 'UP' if s == 'up' else 'DOWN',
                        'touched': ' · '.join(hit) if hit else '',
                        'gap_pct': gap_pct(r, s),
                        'wick_pct': round(rejection_wick_pct(r, s), 1)})
    return sorted(out, key=lambda r: (not r.get('is_index'),
                                      r['streak'] if r['streak'] is not None else 999,
                                      abs(r['gap_pct'] or 0), r['symbol']))


def _frame(data) -> Optional[pd.DataFrame]:
    """Kite-shaped candles -> an OHLC frame on naive IST timestamps."""
    if not data:
        return None
    df = pd.DataFrame(data).set_index('date')[['open', 'high', 'low', 'close']].astype(float)
    df.index = pd.to_datetime(df.index)
    if getattr(df.index, 'tz', None) is not None:
        df.index = df.index.tz_localize(None)
    return df.sort_index()


def get_row(cpr_service: "CPRFilterService", symbol: str, root_date: datetime,
            token=None, is_index: bool = False) -> Optional[Dict]:
    """One symbol's reading for `root_date`, matched or not; None if unreadable."""
    if token is None:
        token = cpr_service.get_token(symbol)
    if not token:
        return None
    start = root_date - timedelta(days=_LOOKBACK_DAYS)
    df = _frame(cpr_service.kite.historical_data(
        token, start.strftime('%Y-%m-%d'), root_date.strftime('%Y-%m-%d'), 'day'))
    if df is None:
        return None
    # A session the daily series does not have yet (still trading, or a
    # provider lagging its daily bar) is built from its 30-minute bars.
    last = df.index.max().date()
    if last < root_date.date():
        intraday = _frame(cpr_service.kite.historical_data(
            token, (last + timedelta(days=1)).strftime('%Y-%m-%d'),
            root_date.strftime('%Y-%m-%d'), '30minute'))
        if intraday is not None:
            daily = intraday.groupby(intraday.index.normalize()).agg(
                {'open': 'first', 'high': 'max', 'low': 'min', 'close': 'last'})
            df = pd.concat([df, daily[daily.index.date > last]]).sort_index()
    reading = evaluate(df, root_date.date())
    if reading is None:
        return None
    return {'symbol': symbol, 'is_index': is_index, **reading}


def filter_triple_supertrend(cpr_service: "CPRFilterService",
                             root_date: Optional[datetime] = None,
                             progress_cb: Optional[Callable[[int, int], None]] = None) -> Dict:
    """Read every futures stock + index for `root_date` (weekend → Friday).

    Returns {'rows': every readable row (select_matches() applies the
    setup), 'scanned', 'read', 'skipped', 'date'}."""
    if root_date is None:
        root_date = datetime.now()
    root_date = root_date.replace(hour=0, minute=0, second=0, microsecond=0)
    if root_date.weekday() >= 5:
        root_date -= timedelta(days=root_date.weekday() - 4)

    from trading_app.filters.cpr_camarilla_scanner import _scan_universe
    universe = _scan_universe(cpr_service)
    rows: List[Dict] = []
    skipped = 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=_WORKERS) as ex:
        futures = {ex.submit(get_row, cpr_service, sym, root_date, tok, idx): sym
                   for sym, tok, idx in universe}
        for n, fut in enumerate(as_completed(futures), 1):
            if progress_cb:
                progress_cb(n, len(futures))
            try:
                row = fut.result()
            except Exception as e:
                logger.error(f"Triple-SuperTrend scan failed for {futures[fut]}: {e}")
                row = None
            if row is None:
                skipped += 1
            else:
                rows.append(row)
    logger.info(f"Triple-SuperTrend scan ({root_date.date()}): {len(rows)} read, "
                f"{skipped} skipped, in {time.time() - t0:.1f}s")
    return {'rows': sorted(rows, key=lambda r: (not r['is_index'], r['symbol'])),
            'scanned': len(universe), 'read': len(rows), 'skipped': skipped,
            'date': root_date.strftime('%Y-%m-%d')}
