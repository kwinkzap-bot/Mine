"""3 SuperTrend Touch (intraday) — the decisions of the live algo, with no I/O.

The rule is the Backtest page's intraday 3 SuperTrend Touch (``Backtest/triple_supertrend_engine``:
``run_intraday`` / ``_sim_intraday``): the signal candles come from the SAME ``signals()`` and the lines
from the SAME ``_lines()`` the backtest walks, so the two cannot drift. What lives here is what a
backtest does not have to think about — one closed candle at a time, the price in between, a clock.
The backtest in live terms:

* a TOUCH (all three SuperTrends (10,3) (10,3.5) (10,4) one colour, the candle's low reaches a green line —
  high a red one — within ``tol_pct`` %, close beyond all three) arms the wait for a SIGNAL candle: the touch
  candle itself or one of the next ``confirm_days`` that is strong the trade's way (``strong_candle``,
  ``color``, ``min_wick_pct``) and still closes beyond all three. All of that is ``signals()``; a signal
  candle that has just closed ARMS a stop order at its high × (1 + ``buffer_pct`` %) (low × (1 − b) for a
  sell). Nothing is ordered yet.
* the setup lives for the next ``break_days`` candles of the same session, those starting before
  ``entry_end`` (15:00). The moment the index trades STRICTLY through the level the order goes out (the
  backtest's fill at the level). A break candle that OPENS past it is a gap (``gap='skip'``): dropped. A poll that
  finds the level already crossed, with no read of the candle on the near side, cannot tell a gap from a break: it
  waits (``needs_open``) for the candle's open, from the forming minute or, at the latest, the closed one. A
  break candle that closes beyond the (10,4) line without crossing ends the wait, as does the window. A
  level the index is already more than ``MAX_CHASE_RISK_FRAC`` × risk past when read is ``missed``.
* an open trade ends: at the ENTRY candle's close if it closed beyond ANY of the three lines or one turned
  colour (``Invalid (same day)``); at the target (``rr`` × (fill − the (10,4) line at the signal candle),
  watched from the candle after the entry candle — every poll and each closed minute — sold at market);
  at a later candle CLOSE beyond the (10,4) line (``ST stop``, the line trails); or at the 15:15 square-off.
* the trend filters (``vwap_side`` / ``min_adx``, the rows priced with them on): a signal candle closing on the
  wrong side of the session VWAP, or with ADX(14) at or under ``min_adx``, arms nothing — ``trend_filter``, the
  backtest's own, applied before the busy check as the backtest drops it before the walk.
* one trade at a time: a signal candle at or before the candle the last trade exited on is not taken (the
  backtest's ``busy_until``); a trade opening expires any other setup still waiting.

Everything takes plain dicts and DataFrames of CLOSED candles, so it is tested without a broker.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import pandas as pd

from trading_app.Backtest import triple_supertrend_engine as tse
from trading_app.service.live_engine_common import hm as _hm, new_day, num as _r, option_type, taken as _taken

MAX_CHASE_RISK_FRAC = 0.5
_OPEN = 9 * 60 + 15                       # candles are anchored at 09:15

# The settings the engine reads (a spec's params / fixed, as the thread hands them over).
ENGINE_KEYS = ('tol_pct', 'min_wick_pct', 'color', 'confirm_days', 'break_days', 'buffer_pct', 'rr',
               'direction', 'entry_end', 'exit_cutoff', 'vwap_side', 'min_adx')
_DIRECTION = {'both': 'both', 'long': 'buy', 'short': 'sell', 'buy': 'buy', 'sell': 'sell'}


def _fmt(m: int) -> str:
    return f'{m // 60:02d}:{m % 60:02d}'


def _rr(s: Dict[str, Any]) -> Optional[float]:
    rr = float(s.get('rr') or 0)
    return rr if rr > 0 else None


def candle_start(now_min: int, bar_minutes: int) -> int:
    """The minute of day the candle containing `now_min` starts (09:15-anchored)."""
    return _OPEN + ((now_min - _OPEN) // bar_minutes) * bar_minutes


def _live_open(t: Dict[str, Any]) -> bool:
    return t['status'] == 'open' and not t.get('exit_decided')


def _enter(day, t, px: float, how: str, events, now_min: int, bar_minutes: int) -> None:
    """The level was crossed: an entry, unless the price now (`px`) is already a run past it. The backtest
    fills at the level; the target is measured from there and the (10,4) line of the signal candle."""
    long = t['type'] == 'Long'
    over = (px - t['level']) if long else (t['level'] - px)
    if t['risk'] > 0 and over > MAX_CHASE_RISK_FRAC * t['risk']:
        t.update(status='missed', error=f"the index was already {over:,.1f} pts past the {t['level']:,.1f} level "
                                        f"when it was read ({how}) — not chased")
        events.append({'event': 'missed', 'trade': t})
        return
    start = candle_start(now_min, bar_minutes)
    rr = t.get('rr')
    sign = 1.0 if long else -1.0
    t.update(status='open', fill_how=how, index_cross=round(float(px), 2), index_level_fill=float(t['level']),
             entry_bar_start=start, entry_bar_end=start + bar_minutes,
             target=(t['level'] + sign * rr * t['risk']) if (rr and t['risk'] > 0) else None)
    events.append({'event': 'entry', 'trade': t, 'bar': t['signal_bar'], 'stale': False})
    for o in day['trades']:                       # one trade at a time
        if o is not t and o['status'] == 'armed':
            o.update(status='expired', error='a trade opened while it waited — one at a time')
            events.append({'event': 'expired', 'trade': o})


def _exit(t, events, reason: str, index_px: float, bar: Optional[str], level=None, exit_bar: Optional[str] = None,
          day: Optional[Dict[str, Any]] = None) -> None:
    t['exit_decided'] = True
    if day is not None and exit_bar:
        day['busy_until'] = max(day.get('busy_until') or '', exit_bar)
    events.append({'event': 'exit', 'trade': t, 'bar': bar, 'index_close': float(index_px), 'reason': reason,
                   'level': level})


def _walk(day, hi: float, lo: float, last: float, now_min: int, how: str, events: List[Dict[str, Any]],
          s: Dict[str, Any], bar_minutes: int, gap_open: Optional[float] = None,
          candle_open: Optional[float] = None) -> None:
    """One read of the index (a poll: hi = lo = last; a closed minute or candle: its range and close).
    Armed: the strict break of the level inside the window (a candle opening past it is a gap — skipped).
    Open: the target, from the candle after the entry candle (the backtest's `m > k`)."""
    for t in list(day['trades']):
        long = t['type'] == 'Long'
        if t['status'] == 'armed':
            if not t['break_start'] <= now_min < t['break_end']:
                continue
            if _taken(day) >= int(s.get('max_trades', 10)):
                t.update(status='expired', error='the day\'s trades are taken')
                events.append({'event': 'expired', 'trade': t})
                continue
            start = candle_start(now_min, bar_minutes)
            crossed = (hi > t['level']) if long else (lo < t['level'])
            if how == 'poll' and crossed and t.get('inside') != start:
                # 2026-12-22, SENSEX: the 09:20 candle opened 83,005 under an 83,019 level, a gap the backtest skips;
                # the first poll, 2 s in, read it as the break and five rows sold.
                if candle_open is None:
                    continue
                gap_open = candle_open
            at_candle_open = gap_open is not None and (how == 'poll' or now_min == start)
            if at_candle_open and ((gap_open > t['level']) if long else (gap_open < t['level'])):
                t.update(status='expired', error=f"the {_fmt(start)} candle opened past the {t['level']:,.1f} level "
                                                 f"({gap_open:,.1f}) — a gap is not taken")
                events.append({'event': 'expired', 'trade': t})
                continue
            t['inside'] = start                       # this candle opened on the near side of the level
            if crossed:
                _enter(day, t, last, how, events, now_min, bar_minutes)
        elif _live_open(t):
            tg = t.get('target')
            if tg is None or now_min < t['entry_bar_end']:
                continue
            if (hi >= tg) if long else (lo <= tg):
                start = candle_start(now_min, bar_minutes)
                _exit(t, events, 'Target', last, None, level=tg,
                      exit_bar=f"{day['date']} {_fmt(start)}:00", day=day)


def on_bar(day: Dict[str, Any], bars: pd.DataFrame, s: Dict[str, Any], bar_minutes: int = 5) -> List[Dict[str, Any]]:
    """Read the LAST candle of `bars` (every candle in it is closed). Returns events:
    {'event': 'armed'|'expired'|'missed'|'entry'|'exit', 'trade': t, ...}. Mutates `day`."""
    if bars is None or len(bars) < 30:
        return []
    bars = bars.sort_index()
    i = len(bars) - 1
    ts = bars.index[i]
    ts_s = ts.strftime('%Y-%m-%d %H:%M:%S')
    if ts_s[:10] != day['date'] or ts_s == day.get('last_bar'):
        return []
    day['last_bar'] = ts_s
    tmin = int(ts.hour * 60 + ts.minute)
    bar_end = tmin + bar_minutes
    p = tse._IntradayPrep(bars, None, bar_minutes)
    o, h, l, c = p.o[i], p.h[i], p.l[i], p.c[i]
    far = float(p.far[i])
    events: List[Dict[str, Any]] = []

    # 1. the candle as a whole — only when its minutes were not read one by one (a late feed, a restart
    #    catching up): the net for a break or a target. Its minutes count as read from here on.
    last_min = (ts + pd.Timedelta(minutes=bar_minutes - 1)).strftime('%Y-%m-%d %H:%M:%S')
    if (day.get('last_minute') or '') < last_min:
        _walk(day, h, l, c, tmin, 'candle', events, s, bar_minutes, gap_open=o)
        day['last_minute'] = last_min

    # 2. the close: an open trade's entry candle closing beyond any line, or a later one beyond the (10,4) line
    for t in day['trades']:
        if not _live_open(t) or tmin < t['entry_bar_start']:
            continue
        long = t['type'] == 'Long'
        t['stop_line'] = round(far, 2)                       # the (10,4) line trails; the tab shows it
        if tmin == t['entry_bar_start']:
            if p.beyond_any(i, long):
                _exit(t, events, 'Invalid (same day)', c, ts_s, level=None, exit_bar=ts_s, day=day)
        elif (c < far) if long else (c > far):
            _exit(t, events, 'ST stop', c, ts_s, level=far, exit_bar=ts_s, day=day)

    # 3. a waiting setup: a break candle closing beyond the (10,4) line without crossing ends it; so does the window
    for t in day['trades']:
        if t['status'] != 'armed':
            continue
        long = t['type'] == 'Long'
        if t['break_start'] <= tmin < t['break_end'] and ((c < far) if long else (c > far)):
            t.update(status='expired', error=f"the {ts_s[11:16]} candle closed beyond the (10,4) line "
                                             f"({far:,.1f}) before the {t['level']:,.1f} break — setup dropped")
            events.append({'event': 'expired', 'trade': t})
        elif bar_end >= t['break_end']:
            t.update(status='expired', error=f"the {t['level']:,.1f} level was not crossed by "
                                             f"{_fmt(t['break_end'])} — setup dropped")
            events.append({'event': 'expired', 'trade': t})

    # 4. a signal candle that has just closed arms the next candles' break
    start = bars.index[max(0, i - 3 * (int(s.get('confirm_days', 1)) + 2))].strftime('%Y-%m-%d')
    sig = next((g for g in tse.signals(bars, start, day['date'], _DIRECTION.get(str(s.get('direction', 'both')), 'both'),
                                       float(s.get('tol_pct', 0)), float(s.get('min_wick_pct', 0)),
                                       str(s.get('color', 'any')), int(s.get('confirm_days', 0)))
                if g['i'] == i), None)
    # the backtest's trend filters, on the same candles (session VWAP restarts each day; ADX(14) on the run-in)
    if sig is not None and (s.get('vwap_side') or float(s.get('min_adx') or 0)):
        if not tse.trend_filter(bars, [sig], bool(s.get('vwap_side')), float(s.get('min_adx') or 0)):
            day.setdefault('filtered', []).append(ts_s)
            return events
    if sig is None:
        return events
    long = sig['side'] == 'up'
    entry_end = _hm(str(s.get('entry_end', tse.ENTRY_END)))
    break_end = min(bar_end + int(s.get('break_days', 1)) * bar_minutes, entry_end)
    if break_end <= bar_end:
        return events                                       # no candle left to break in before entry_end
    busy = any(_live_open(t) for t in day['trades']) or ts_s <= (day.get('busy_until') or '')
    if busy:
        day['trades'].append({'n': len(day['trades']) + 1, 'type': 'Long' if long else 'Short', 'status': 'expired',
                              'signal_bar': ts_s, 'error': 'a trade was open when the signal candle closed (busy)'})
        events.append({'event': 'expired', 'trade': day['trades'][-1]})
        return events
    if _taken(day) >= int(s.get('max_trades', 10)):
        return events
    b = float(s.get('buffer_pct', 0)) / 100.0
    level = sig['high'] * (1 + b) if long else sig['low'] * (1 - b)
    risk = (level - far) if long else (far - level)
    t = {'n': len(day['trades']) + 1, 'type': 'Long' if long else 'Short', 'status': 'armed',
         'signal_bar': ts_s, 'touch_bar': sig['touch_date'], 'break_start': bar_end, 'break_end': break_end,
         'level': float(level), 'stop_line': round(far, 2), 'risk': float(risk), 'rr': _rr(s),
         'signal': {'rsi': None, 'close': round(float(c), 2), 'high': round(float(h), 2), 'low': round(float(l), 2),
                    'level': round(level, 2), 'touched': sig['touched'], 'wick_pct': sig['wick_pct'],
                    'st_3': _r(sig['st_3']), 'st_3_5': _r(sig['st_3_5']), 'st_4': _r(sig['st_4']),
                    'supertrend': round(far, 2)}}
    day['trades'].append(t)
    events.append({'event': 'armed', 'trade': t, 'bar': ts_s})
    return events


def needs_open(day: Dict[str, Any], ltp: Optional[float], hhmm: str, bar_minutes: int = 5) -> bool:
    """Is the forming candle's open wanted: a waiting level reads crossed, and no read of this candle was short of it."""
    if not ltp:
        return False
    now = _hm(hhmm)
    start = candle_start(now, bar_minutes)
    return any(t['status'] == 'armed' and t['break_start'] <= now < t['break_end'] and t.get('inside') != start
               and ((ltp > t['level']) if t['type'] == 'Long' else (ltp < t['level'])) for t in day['trades'])


def on_price(day: Dict[str, Any], ltp: Optional[float], hhmm: str, s: Dict[str, Any],
             bar_minutes: int = 5, candle_open: Optional[float] = None) -> List[Dict[str, Any]]:
    """The index price between candles; `candle_open` = the forming candle's open, when known. Mutates `day`."""
    if not ltp:
        return []
    events: List[Dict[str, Any]] = []
    _walk(day, float(ltp), float(ltp), float(ltp), _hm(hhmm), 'poll', events, s, bar_minutes,
          candle_open=candle_open)
    return events


def on_minute(day: Dict[str, Any], minute: Dict[str, Any], s: Dict[str, Any],
              bar_minutes: int = 5) -> List[Dict[str, Any]]:
    """A CLOSED 1-minute index bar (`ts` 'YYYY-MM-DD HH:MM:SS', open/high/low/close): the backtest finds the
    break and the target inside these very minutes, so one touched between two polls is still taken — a few
    seconds after the minute, at market. Each minute is read once (`last_minute`). Mutates `day`."""
    ts = str(minute.get('ts') or '')[:19]
    if ts[:10] != day['date'] or ts <= (day.get('last_minute') or ''):
        return []
    day['last_minute'] = ts
    hi, lo, cl, op = (minute.get(k) for k in ('high', 'low', 'close', 'open'))
    if hi is None or lo is None or cl is None:
        return []
    events: List[Dict[str, Any]] = []
    _walk(day, float(hi), float(lo), float(cl), _hm(ts[11:16]), 'minute', events, s, bar_minutes,
          gap_open=float(op) if op is not None else None)
    return events


def watching(day: Dict[str, Any], hhmm: str, s: Dict[str, Any], bar_minutes: int = 5) -> bool:
    """Is a price read worth its request: a setup whose window is running, or an open trade with a target."""
    now = _hm(hhmm)
    return any((t['status'] == 'armed' and t['break_start'] <= now < t['break_end'])
               or (_live_open(t) and t.get('target') is not None) for t in day['trades'])


def levels(day: Dict[str, Any]) -> List[float]:
    """The index levels a read is waiting on (for the 1 s poll near one)."""
    out = []
    for t in day['trades']:
        if t['status'] == 'armed':
            out.append(t['level'])
        elif _live_open(t) and t.get('target') is not None:
            out.append(t['target'])
    return out


__all__ = ['new_day', 'option_type', 'on_bar', 'on_price', 'on_minute', 'watching', 'levels', 'needs_open', 'candle_start',
           'ENGINE_KEYS', 'MAX_CHASE_RISK_FRAC']
