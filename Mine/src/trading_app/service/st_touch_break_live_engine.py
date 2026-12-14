"""ST Touch Break — the decisions of the live algo, with no I/O.

The rule is the Backtest page's (``Backtest/st_touch_break_engine.StTouchBreakEngine``): the touch
candles and the SuperTrend line come from the SAME ``indicators()`` / ``touches()`` the backtest
simulates with, so the two cannot drift. What lives here is what a backtest does not have to think
about — one closed candle at a time, a price poll in between, and a clock:

* a TOUCH candle that has just closed ARMS the setup: a buy above its high (a short below its low,
  with the direction on Both). Nothing is ordered yet;
* the setup lives for the NEXT candle only. The moment the index trades through the level inside it
  the order goes out — the backtest's "fills at the break level" — and if that candle closes
  without the level being crossed the setup is dropped (``expired``);
* an open trade ends when a later candle CLOSES with the SuperTrend against it (``stop_mode``
  ``close``), or — with ``stop_mode`` ``touch`` — as soon as the index trades through the line of
  the candle before, or at the square-off minute. There is no target. The touch is watched on a
  5 s price poll, which can miss a spike that reverses between two reads; the closed candle's
  low (high for a short) is the net for it — through the line, the trade is out at that close
  (since 2026-10-30), so live takes every exit the backtest takes, if a few seconds later;
* at most ``max_trades`` a day, one at a time.

**Bounce and Through** (``modes``, a row's fixed setting; Through since 2026-10-30). A Bounce breaks
AWAY from the line (an uptrend touch, then the touch high); a Through breaks THROUGH it (an uptrend
touch, then the touch LOW — a short against the trend; mirror for a downtrend). The backtest does not
need the SuperTrend to flip for a Through: it fills at the level and, if the break candle's close
leaves the trend still against the trade, exits at that close (``SuperTrend flip``) — which is what
step 2 of ``on_bar`` does here too. A one-sided row (BUY only / SELL only) or a Bounce-only row has one
side per touch. With ``modes='both'`` and the direction on Both (BANKNIFTY rows, 2026-11-29) a touch arms
BOTH sides — the bounce above the touch high and the through below its low (mirror for a downtrend) — as
the backtest watches both: the break decides. Judged at the close, ``_confirm`` resolves the break candle
the same way for each, so at most one becomes the trade; intrabar, the first crossed is entered and the
other is dropped (``other side``). Until then the bounce side alone was armed, and a through the backtest
took was missing live.

**Confirmed at the close** (since 2026-10-28, the "NIFTY - Both - 3m" tab). ``min_body_pct`` (the
break candle's body share, closing the way it broke) and ``outside_bar='close'`` (an outside bar
goes with the side it closes on) both read the break candle's CLOSE, so with either one on the
order cannot go out intrabar: the setup is judged when the break candle closes and, if it broke
the level, closed the way it broke with the body asked for and the SuperTrend still with it, the
order goes out THEN — at that close, not at the level. Since 2026-10-30 the backtest fills these
at the same close (it used to fill at the level with the close already known, a look-ahead the live
tab could never earn). With both off (``min_body_pct`` 0, ``outside_bar`` 'first')
the intrabar entry above is unchanged.

**VWAP side and the R exits** (2026-12-06, the BANKNIFTY rows ticked on the Find Best Params 🧩 Combined popup).
``vwap_side``: a side is armed only when the touch candle closed on that side of the session VWAP (equal-weight,
the backtest's ``session_vwap``). ``breakeven_rr`` / ``lock_to_rr``: risk R = the entry (the break level, or the
close for a close-confirmed entry) to the touch candle's SuperTrend line; once a closed candle after the entry
candle reaches ``breakeven_rr`` R, a stop rests at cost (``lock_to_rr`` R past the fill when set, capped at the
breakeven R) from the next candle on — the backtest's ``armed`` stop. It is watched like the touch stop (the
poll, each closed minute, the closed candle as the net), and when both are live the tighter one is the stop.

Everything takes plain dicts and a DataFrame of CLOSED candles, so it is tested without a broker.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from trading_app.Backtest.st_touch_break_engine import StTouchBreakEngine

# An order is not sent if the index is already this far past the level, in units of the setup's
# risk (level to the SuperTrend line): the trade the backtest takes is AT the level, and chasing a
# run is a different — worse — trade. A gap open is a first-poll event and stays inside it.
MAX_CHASE_RISK_FRAC = 0.5


def new_day(date_str: str) -> Dict[str, Any]:
    return {'date': date_str, 'trades': [], 'last_bar': None}


def option_type(t: Dict[str, Any]) -> str:
    """A long setup buys a CALL, a short setup buys a PUT."""
    return 'CE' if t['type'] == 'Long' else 'PE'


def _hm(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def _r(v, nd=2):
    try:
        v = float(v)
        return round(v, nd) if np.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def engine_for(bars: pd.DataFrame, s: Dict[str, Any], bar_minutes: int) -> StTouchBreakEngine:
    return StTouchBreakEngine(
        bars, st_period=int(s.get('st_period', 10)), st_mult=float(s.get('st_mult', 2)),
        touch_tol_pct=float(s.get('touch_tol_pct', 0)), min_wick_pct=float(s.get('min_wick_pct', 0)),
        min_body_pct=float(s.get('min_body_pct', 0)), outside_bar=s.get('outside_bar', 'first'),
        modes=s.get('modes', 'bounce'), direction=s.get('direction', 'long'),
        stop_mode='touch' if s.get('stop_touch') else 'close',
        entry_start=s.get('entry_start', '09:15'), entry_end=s.get('entry_end', '15:14'),
        exit_cutoff=s.get('exit_cutoff', '15:14'), max_trades_per_day=int(s.get('max_trades', 5)),
        bar_minutes=bar_minutes, vwap_side=bool(s.get('vwap_side')),
        breakeven_rr=float(s.get('breakeven_rr') or 0), lock_to_rr=float(s.get('lock_to_rr') or 0))


def _set_r_exits(t: Dict[str, Any], s: Dict[str, Any]) -> None:
    """On entry: the breakeven trigger and the cost / lock level in index points, as the backtest's
    ``be_at`` / ``cost`` — R from the entry (the level intrabar, the close when confirmed) to the touch
    candle's line."""
    be, lock = float(s.get('breakeven_rr') or 0), float(s.get('lock_to_rr') or 0)
    line = t.get('line')
    if be <= 0 or line is None:
        return
    entry = float(t['index_cross'] if t.get('confirm') else t['level'])
    r0 = abs(entry - float(line))
    if r0 <= 0:
        return
    side = 1 if t['type'] == 'Long' else -1
    t['be_at'] = round(entry + side * be * r0, 2)
    t['cost_px'] = round(entry + side * min(lock, be) * r0, 2)
    t['lock_reason'] = 'Breakeven' if lock <= 0 else 'Profit lock'


def _stop_hit(t: Dict[str, Any], s: Dict[str, Any], lo: Optional[float], hi: Optional[float]) -> Optional[str]:
    """Which stop a price range [lo, hi] went through, the tighter one first (the backtest's ``tighter``):
    the armed cost / lock stop or, with the touch stop, the candle-before SuperTrend line. None if neither."""
    long = t['type'] == 'Long'
    stops = []
    if t.get('lock_stop') is not None:
        stops.append((float(t['lock_stop']), t.get('lock_reason') or 'Breakeven'))
    if s.get('stop_touch') and t.get('stop_line'):
        stops.append((float(t['stop_line']), 'SuperTrend stop'))
    if not stops:
        return None
    # the tighter stop is nearer the market (higher for a long); a tie goes to the lock, as the backtest
    lvl, why = (max if long else min)(stops, key=lambda x: (x[0], x[1] != 'SuperTrend stop') if long
                                      else (x[0], x[1] == 'SuperTrend stop'))
    px = lo if long else hi
    if px is None:
        return None
    return why if ((px <= lvl) if long else (px >= lvl)) else None


def confirm_at_close(s: Dict[str, Any]) -> bool:
    """Is the break judged at the break candle's close (see the module note) rather than intrabar."""
    return float(s.get('min_body_pct') or 0) > 0 or s.get('outside_bar', 'first') == 'close'


def _confirm(t: Dict[str, Any], eng: StTouchBreakEngine, df: pd.DataFrame, i: int, trend) -> Optional[str]:
    """The break candle `i` has closed: None if it is the trade, else why not. The backtest's own
    tests, in its order — which side broke (an outside bar goes the way it closed), then the body."""
    long = t['type'] == 'Long'
    o, h, l, c = (float(df[k].iloc[i]) for k in ('open', 'high', 'low', 'close'))
    th, tl = t['signal']['touch_high'], t['signal']['touch_low']
    up, dn = h > th, l < tl
    if up and dn:
        if eng.outside_bar == 'close' and c != o:
            up = c > o
        else:                                   # no minutes here: the backtest's tie-break, nearer level first
            up = abs(th - o) <= abs(o - tl)
        dn = not up
    if not (up if long else dn):
        return 'the break candle did not break the ' + (f"{th:,.1f} high" if long else f"{tl:,.1f} low") \
            + (' (an outside bar, closed the other way)' if (h > th and l < tl) else '')
    rng, body = h - l, abs(c - o)
    if eng.min_body and (rng <= 0 or body / rng < eng.min_body or (c > o) != long):
        pct = body / rng * 100 if rng > 0 else 0
        return f"the break candle's body was {pct:.0f}% of its range{'' if (c > o) == long else ', closing the other way'}" \
               f" — {eng.min_body * 100:.0f}% asked"
    if int(trend[i]) == (-1 if long else 1):
        return 'the SuperTrend turned against it on the break candle'
    return None


def _taken(day: Dict[str, Any]) -> int:
    """Trades that reached an order (or tried to) — what ``max_trades`` counts."""
    return sum(1 for t in day['trades'] if t['status'] in ('open', 'closed', 'failed'))


def on_bar(day: Dict[str, Any], bars: pd.DataFrame, s: Dict[str, Any], bar_minutes: int = 3) -> List[Dict[str, Any]]:
    """Read the LAST candle of `bars` (every candle in it is closed). Returns events:
    {'event': 'armed'|'expired'|'exit', 'trade': t, ...}. Mutates `day`."""
    if bars is None or len(bars) < int(s.get('st_period', 10)) + 3:
        return []
    eng = engine_for(bars, s, bar_minutes)
    ind = eng.indicators()
    touch = eng.touches(ind)
    line, trend = ind['line'], ind['trend']
    df = eng.df
    i = len(df) - 1
    ts = df.index[i]
    ts_s = ts.strftime('%Y-%m-%d %H:%M:%S')
    if ts_s[:10] != day['date'] or ts_s == day.get('last_bar'):
        return []
    day['last_bar'] = ts_s
    tmin = int(ts.hour * 60 + ts.minute)
    bar_end = tmin + bar_minutes
    close = float(df['close'].iloc[i])
    events: List[Dict[str, Any]] = []

    # 1. the break candle has closed: a setup that never crossed its level is over — or, confirmed
    #    at the close, the setup is judged on that close and entered at it
    for t in day['trades']:
        if t['status'] == 'armed' and t.get('confirm') and tmin == t['break_start']:
            why = _confirm(t, eng, df, i, trend)
            if why is None:
                t.update(status='open', index_cross=round(close, 2))
                _set_r_exits(t, s)
                events.append({'event': 'entry', 'trade': t, 'bar': ts_s})
            else:
                t.update(status='expired', error=why)
                events.append({'event': 'expired', 'trade': t, 'bar': ts_s})
        elif t['status'] == 'armed' and tmin >= t['break_start']:
            t['status'] = 'expired'
            events.append({'event': 'expired', 'trade': t, 'bar': ts_s})

    # 2. an open trade: its candle traded through the stop line (a wick the 5 s price poll missed), or
    #    closed with the SuperTrend against it
    # the newest: a restart's catch-up acts on its events only at the end, so a trade exited on an earlier candle
    # of it is still 'open' here and must not hide the one entered after it
    open_t = next((t for t in reversed(day['trades']) if t['status'] == 'open'), None)
    if open_t is not None:
        side = 1 if open_t['type'] == 'Long' else -1
        if tmin >= open_t['entry_bar_start']:
            hi, lo = float(df['high'].iloc[i]), float(df['low'].iloc[i])
            after_entry = tmin >= open_t['entry_bar_start'] + bar_minutes       # the backtest's `k > e`
            hit = _stop_hit(open_t, s, lo, hi) if after_entry else None
            if hit:
                # the backtest exits on this candle's low/high (the touch stop, or the armed cost / lock stop); a
                # spike shorter than the poll went unseen, so the trade is out now, at market, a few seconds after the close
                events.append({'event': 'exit', 'trade': open_t, 'bar': ts_s, 'index_close': close, 'reason': hit})
            elif int(trend[i]) == -side:
                events.append({'event': 'exit', 'trade': open_t, 'bar': ts_s, 'index_close': close,
                               'reason': 'SuperTrend Down' if side == 1 else 'SuperTrend Up'})
            else:
                # the line a 'touch' stop reads on the next candle: this one's, while it is still with the trade
                open_t['stop_line'] = _r(line[i]) if int(trend[i]) == side and np.isfinite(line[i]) else None
                # breakeven arms on this candle's extreme and counts from the next one (the backtest's `armed`)
                be_at = open_t.get('be_at')
                if (after_entry and be_at is not None and open_t.get('lock_stop') is None
                        and ((hi >= be_at) if side == 1 else (lo <= be_at))):
                    open_t['lock_stop'] = open_t['cost_px']
                    events.append({'event': 'lock', 'trade': open_t, 'bar': ts_s})
        if not any(e['event'] == 'exit' for e in events):
            return events
        # Closed on this candle: the backtest frees the slot from this very candle (`free_from = exit_k + 1` is
        # the BREAK candle), so a touch on it arms the next one. Until 2026-12-14 live returned here and missed it:
        # 📈 #7 BANKNIFTY that day, out at the 10:30 close on a SuperTrend flip, the backtest then sold the 10:15
        # touch at 10:32. The exit is booked by the caller before it reads the armed event.

    # 3. a touch candle that has just closed arms the next candle's break
    if any(t['status'] == 'armed' for t in day['trades']) or not touch[i]:
        return events
    up_touch = int(touch[i]) == 1              # the wick is on an UPtrend's line: a bounce breaks up, a through down
    modes = s.get('modes', 'bounce')
    sides = [lg for lg, ok in ((up_touch, modes in ('bounce', 'both')), (not up_touch, modes in ('through', 'both')))
             if ok and not (s.get('direction') == 'long' and not lg) and not (s.get('direction') == 'short' and lg)]
    if not sides:
        return events
    entry_start = eng.entry_start
    if (_taken(day) >= eng.max_trades_per_day or not entry_start <= bar_end <= eng.entry_end
            or bar_end >= eng.exit_cutoff):
        return events
    h, l = float(df['high'].iloc[i]), float(df['low'].iloc[i])
    vwap = None
    if s.get('vwap_side'):
        vwap = float(eng._columns()['vwap'][i])
        # the backtest's filter: a long needs the touch candle to close above the session VWAP, a short not
        sides = [lg for lg in sides if (close > vwap) == lg]
        if not sides:
            return events
    for long in sides:                         # one side, or both on a Both-direction Bounce + Through row
        setup = 'Bounce' if long == up_touch else 'Through'
        level = h if long else l
        # how far past the level is still "at" it: a bounce's risk runs to the line under it; a through's
        # level sits ON the line, so its touch candle's range is the yardstick
        risk = abs(level - line[i]) if setup == 'Bounce' and np.isfinite(line[i]) else h - l
        t = {'n': len(day['trades']) + 1, 'type': 'Long' if long else 'Short', 'status': 'armed', 'setup': setup,
             'risk': _r(risk),
             'signal_bar': ts_s, 'break_start': bar_end, 'entry_bar_start': bar_end, 'level': round(level, 2),
             'line': _r(line[i]), 'confirm': confirm_at_close(s),
             'signal': {'rsi': None, 'close': round(close, 2), 'level': round(level, 2), 'touch_high': round(h, 2),
                        'touch_low': round(l, 2), 'supertrend': _r(line[i]), 'vwap': _r(vwap)}}
        day['trades'].append(t)
        events.append({'event': 'armed', 'trade': t, 'bar': ts_s})
    return events


def on_price(day: Dict[str, Any], ltp: Optional[float], hhmm: str, s: Dict[str, Any],
             bar_minutes: int = 3) -> List[Dict[str, Any]]:
    """The index price between candles: an armed setup whose level is crossed inside its break
    candle becomes an entry; with the 'touch' stop an open trade ends the moment the index trades
    through the candle-before line. Mutates `day`."""
    if not ltp:
        return []
    now = _hm(hhmm)
    events: List[Dict[str, Any]] = []
    for t in day['trades']:
        long = t['type'] == 'Long'
        if t['status'] == 'armed':
            if t.get('confirm') or not t['break_start'] <= now < t['break_start'] + bar_minutes:
                continue
            crossed = ltp > t['level'] if long else ltp < t['level']
            if not crossed:
                continue
            risk = t['risk'] if t.get('risk') is not None else abs(t['level'] - (t.get('line') or t['level']))
            over = (ltp - t['level']) if long else (t['level'] - ltp)
            if risk > 0 and over > MAX_CHASE_RISK_FRAC * risk:
                t.update(status='missed', error=f"the index was already {over:,.1f} pts past the "
                                                f"{t['level']:,.1f} level when it was read — not chased")
                events.append({'event': 'missed', 'trade': t})
                continue
            t['status'] = 'open'
            t['index_cross'] = round(float(ltp), 2)
            _set_r_exits(t, s)
            events.append({'event': 'entry', 'trade': t, 'bar': t['signal_bar'], 'stale': False})
            for o in day['trades']:            # the other side of the same touch: one trade at a time
                if o is not t and o['status'] == 'armed' and o['signal_bar'] == t['signal_bar']:
                    o.update(status='expired', error='the other side broke first')
                    events.append({'event': 'expired', 'trade': o})
        elif t['status'] == 'open' and _stops_live(t, s):
            # not on the entry candle itself — the backtest's `k > e`
            hit = _stop_hit(t, s, float(ltp), float(ltp)) if now >= t['entry_bar_start'] + bar_minutes else None
            if hit:
                events.append({'event': 'exit', 'trade': t, 'bar': None, 'index_close': float(ltp), 'reason': hit})
    return events


def on_minute(day: Dict[str, Any], minute: Dict[str, Any], s: Dict[str, Any],
              bar_minutes: int = 3) -> List[Dict[str, Any]]:
    """A CLOSED 1-minute index bar (`ts` 'YYYY-MM-DD HH:MM:SS', `high`, `low`, `close`): with the
    'touch' stop, an open trade whose line that minute traded through is out at the minute's close.

    The 1 s poll cannot see a dip shorter than a second; the backtest's 1-minute bar does. 16 Nov 2026
    (tab 1, line 25,215.41): minute 11:46 went to 25,215.15 and closed 25,216.0, every poll read above
    the line, and live only sold at 11:47:05 (index 25,212, premium 243.5) when the index fell for real.
    Reading the closed minute is the backtest's own decision, a second after it is known. Only the
    minutes of the candle still forming are read: a closed candle was judged whole by `on_bar`.
    Mutates `day`."""
    ts = str(minute.get('ts') or '')[:19]
    if not any(t['status'] == 'open' and _stops_live(t, s) for t in day['trades']) \
            or ts[:10] != day['date'] or ts <= (day.get('last_minute') or ''):
        return []
    day['last_minute'] = ts
    m = _hm(ts[11:16])
    last_bar = day.get('last_bar')
    if last_bar and last_bar[:10] == day['date'] and m < _hm(last_bar[11:16]) + bar_minutes:
        return []
    lo, hi, cl = minute.get('low'), minute.get('high'), minute.get('close')
    events: List[Dict[str, Any]] = []
    for t in day['trades']:
        if t['status'] != 'open' or not _stops_live(t, s) or m < t['entry_bar_start'] + bar_minutes:
            continue
        hit = _stop_hit(t, s, None if lo is None else float(lo), None if hi is None else float(hi))
        if hit:
            events.append({'event': 'exit', 'trade': t, 'bar': None,
                           'index_close': float(cl if cl else (t.get('stop_line') or t.get('lock_stop'))),
                           'reason': hit})
    return events


def watching(day: Dict[str, Any], hhmm: str, s: Dict[str, Any], bar_minutes: int = 3) -> bool:
    """Is a price poll worth its request right now: a setup whose break candle is running, or an
    open trade under a 'touch' stop."""
    now = _hm(hhmm)
    for t in day['trades']:
        if t['status'] == 'armed' and not t.get('confirm') and t['break_start'] <= now < t['break_start'] + bar_minutes:
            return True
        if t['status'] == 'open' and _stops_live(t, s):
            return True
    return False


def _stops_live(t: Dict[str, Any], s: Dict[str, Any]) -> bool:
    """An open trade has an index stop to watch between candles: the touch stop's line, or an armed cost / lock."""
    return bool((s.get('stop_touch') and t.get('stop_line')) or t.get('lock_stop') is not None)


def minute_watch(day: Dict[str, Any], s: Dict[str, Any]) -> bool:
    """Are closed 1-minute bars worth reading: an open trade with a stop between candles."""
    return any(t['status'] == 'open' and _stops_live(t, s) for t in day['trades'])


__all__ = ['new_day', 'option_type', 'on_bar', 'on_price', 'on_minute', 'watching', 'minute_watch', 'engine_for',
           'confirm_at_close',
           'MAX_CHASE_RISK_FRAC']
