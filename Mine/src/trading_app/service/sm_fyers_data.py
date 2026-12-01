"""Swing Momentum's prices — Fyers only (since 2026-12-01; Yahoo before).

Everything the Swing Momentum live tab, its rankings, the Swing Trade list and
the Swing Momentum backtest read goes through here:

* ``live_quotes`` — last price + previous close per stock, from Fyers quotes.
* ``daily_closes`` — a frame of daily closes (one column per stock) from the
  Fyers daily-candle disk store (``filters/candle_store``, keys ``fyers__<SYM>``,
  the store Weekly CPR Breakout / 3 SuperTrend already fill), so only what is
  not on disk yet goes to Fyers. ``live=True`` adds today's session from the
  live quote, as Yahoo's daily download used to carry the forming candle.

NSE moves stocks between the EQ and BE (trade-for-trade) series. Fyers calls
the dead series an invalid symbol, and its adapter then serves the last cached
quote: STLTECH moved to BE in Nov 2026 and the card read a 13 Nov 711.40
against Zerodha's live STLTECH-BE 633.5. So quotes ask for both series and the
freshest answer wins, and a stock whose EQ history has stopped is continued on
its BE history.
"""
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional

import pandas as pd

logger = logging.getLogger(__name__)

SERIES = ('EQ', 'BE')
# An EQ history whose last bar is this far behind the asked end is looked for on BE.
STALE_DAYS = 10
WORKERS = 6


def _quote_ts(q: dict) -> datetime:
    ts = q.get('timestamp')
    if isinstance(ts, str):
        try:
            ts = datetime.fromisoformat(ts)
        except ValueError:
            return datetime.min
    return ts if isinstance(ts, datetime) else datetime.min


def live_quotes(provider, symbols: Iterable[str]) -> Dict[str, dict]:
    """{symbol: {'ltp', 'prev_close', 'trade_date'}} on whichever of EQ / BE is live."""
    symbols = list(dict.fromkeys(symbols))
    out: Dict[str, dict] = {}
    if not symbols or provider is None:
        return out
    quotes = provider.quote([f'NSE:{s}-{ser}' for s in symbols for ser in SERIES]) or {}
    for s in symbols:
        best = None
        for ser in SERIES:
            q = quotes.get(f'NSE:{s}-{ser}')
            if q and (q.get('last_price') or 0) > 0 and (best is None or _quote_ts(q) > _quote_ts(best)):
                best = q
        if best is None:
            continue
        ltp = round(float(best['last_price']), 2)
        out[s] = {'ltp': ltp,
                  'prev_close': round(float((best.get('ohlc') or {}).get('close') or ltp), 2),
                  'trade_date': best.get('trade_date')}
    return out


def _closes(df: Optional[pd.DataFrame]) -> Optional[pd.Series]:
    if df is None or df.empty or 'close' not in df:
        return None
    s = pd.to_numeric(df['close'], errors='coerce').dropna()
    if s.empty:
        return None
    s.index = pd.to_datetime(s.index).normalize()      # Fyers stamps 05:30
    return s[~s.index.duplicated(keep='last')].sort_index()


def _history(fyers, sym: str, start: date, end: date) -> Optional[pd.Series]:
    from trading_app.filters.candle_store import get_daily_history
    days = (end - start).days + 1
    end_dt = datetime.combine(end, datetime.min.time())
    eq = _closes(get_daily_history(fyers, f'NSE:{sym}-EQ', f'fyers__{sym}', days, end_date=end_dt))
    if eq is not None and (end - eq.index[-1].date()).days <= STALE_DAYS:
        return eq
    be = _closes(get_daily_history(fyers, f'NSE:{sym}-BE', f'fyers__{sym}-BE', days, end_date=end_dt))
    if be is None:
        return eq
    return be if eq is None else be.combine_first(eq)


def _last_weekday_before(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def daily_closes(symbols: List[str], start: date, end: date, fyers=None,
                 live: bool = False, provider=None) -> pd.DataFrame:
    """Daily closes, one column per symbol, index = session dates (midnight).

    ``live`` (end = today): history is read up to the last session before today —
    so the store needs no intraday tail refreshes — and today's row is the live
    Fyers quote, stamped on the quote's own session date.
    """
    if fyers is None:
        from trading_app.service.provider_logic import get_fyers_adapter
        fyers = get_fyers_adapter()
    if fyers is None:
        raise RuntimeError('Fyers is not connected — log in to Fyers to load Swing Momentum prices')
    symbols = list(dict.fromkeys(symbols))
    hist_end = _last_weekday_before(end) if live else end

    def _one(sym):
        try:
            return sym, _history(fyers, sym, start, hist_end)
        except Exception as e:
            logger.warning('SM Fyers history %s failed: %s', sym, e)
            return sym, None

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        cols = {s: c for s, c in ex.map(_one, symbols) if c is not None}

    if live:
        try:
            for s, q in live_quotes(provider or fyers, symbols).items():
                td = q.get('trade_date')
                if not td:
                    continue
                day = pd.Timestamp(td)
                if day.date() <= hist_end or day.date() > end:
                    continue
                base = cols.get(s, pd.Series(dtype=float))
                cols[s] = pd.concat([base[base.index != day], pd.Series([q['ltp']], index=[day])]).sort_index()
        except Exception as e:
            logger.warning('SM Fyers live overlay failed: %s', e)

    if not cols:
        return pd.DataFrame()
    frame = pd.DataFrame(cols).sort_index()
    frame = frame[(frame.index >= pd.Timestamp(start)) & (frame.index <= pd.Timestamp(end))]
    return frame.dropna(how='all')
