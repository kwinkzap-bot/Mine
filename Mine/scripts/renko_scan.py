"""🏆 All symbols: the estimate scan of service/renko_all_symbols.py. Reads .cache/renko_scan/job.json, writes est/<SYMBOL>.json.

Stored candles only: no app, no broker, no request. Runs at low priority beside the live app and stops by itself before
09:14 on a trading day. Normally started from the popup; by hand: PYTHONPATH=src ../.venv/bin/python scripts/renko_scan.py
`renko_scan.py books` only adds the trades (books/est/) that saved estimates lack, no search: a few minutes for all.
"""
import multiprocessing as mp
import os
import signal
import sys
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))
import pandas as pd  # noqa: E402

from trading_app.Backtest import event_blackout_filter as ebf, renko_supertrend_engine as rse  # noqa: E402
from trading_app.Backtest.minute_candle_store import _load_disk  # noqa: E402
from trading_app.Backtest.st_bb_rsi_engine import brokerage_for  # noqa: E402
from trading_app.service import renko_all_symbols as ras  # noqa: E402

WORKERS = 6
JOB = {}


def candles(symbol, start, end):
    """The stored 1-minute frame from 60 days before `start`, without the closing-minute junk (as _sbr_load_minutes)."""
    entry = _load_disk(f'fyers_{symbol}')
    if not entry:
        return None
    m = entry['df']
    m = m[(m.index >= pd.Timestamp(start) - pd.Timedelta(days=60)) & (m.index < pd.Timestamp(end) + pd.Timedelta(days=1))]
    late = (m.index.hour * 60 + m.index.minute >= 915) & ((m['high'] - m['low']) > 0.003 * m['close'])
    return m[~late]


def bars_of(m, mins):
    anchor = pd.Timedelta(hours=9, minutes=15)
    return m.groupby((m.index - anchor).floor(f'{mins}min') + anchor).agg(
        open=('open', 'first'), high=('high', 'max'), low=('low', 'min'), close=('close', 'last')).dropna()


def book_of(prep, row, start, end, base, lot, lots, premium):
    """The estimated trades of one row of a result, as the Combined popups' books hold them (no strike: there is none)."""
    out = []
    for t in rse.run(prep, start, end, event_for=ebf.event_for, **{**base, **{k: row[k] for k in (*rse.SWEPT, 'brick_unit', 'vote', 'shift')}}):
        prem, pts = ras.estimate(t['entry_price'], t['pnl'], datetime.strptime(t['entry_time'][:10], '%Y-%m-%d').date(), premium)
        gross = pts * lot * lots
        out.append([t['entry_time'][:16], t['exit_time'][:16], 'CE' if t['direction'] == 'BUY' else 'PE', None, round(prem, 2), round(prem + pts, 2),
                    lots, 'Premium stop' if pts <= -ras.EST_EXIT[0] / 100 * prem else t['exit_reason'], round(gross, 2), 0])
    return out


def books_of(m, rows, start, end, base, lot, lots, premium):
    """book_of each row, in the rows' order."""
    out = [None] * len(rows)
    for tf, mins in rse.INTERVALS.items():
        mine = [n for n, r in enumerate(rows) if r['timeframe'] == tf]
        if mine:
            prep = rse.Prep(bars_of(m, mins), m, mins)
            for n in mine:
                out[n] = book_of(prep, rows[n], start, end, base, lot, lots, premium)
            prep.forget()
    return out


def add_books(args):
    """The trades of a saved estimate. Kept only when they add up to the figures its rows show."""
    symbol, lot, premium = args
    try:
        res = ras._read(ras._path('est', f'{symbol}.json')) or {}
        if not res.get('rows'):
            return symbol, 'no result'
        m = candles(symbol, res['start'], res['end'])
        books = books_of(m, res['rows'], res['start'], res['end'], res['base'], res['lot'], res['lots'], premium)
        brok = brokerage_for(res['lots'])
        for r, b in zip(res['rows'], books):
            net = sum(e[8] - brok for e in b)
            if len(b) != r['trades'] or abs(net - r['net']) > 5:
                return symbol, f"NOT kept: {len(b)} trades {net:.0f}, the row says {r['trades']} {r['net']}"
        ras.save_books('est', symbol, res['at'], books)
        return symbol, 'trades added'
    except Exception as e:          # noqa: BLE001
        return symbol, f'failed: {e!r}'


def best_of(symbol, lot, premium, start, end, base, lots):
    """The symbol's result as the popup reads it."""
    m = candles(symbol, start, end)
    if m is None or len(m) < 5000:
        return {'rows': [], 'error': 'No stored candles'}, []
    qty, brok, out = lot * lots, brokerage_for(lots), []
    for tf, mins in rse.INTERVALS.items():
        prep = rse.Prep(bars_of(m, mins), m, mins)
        best, _n = rse.sweep(prep, start, end, base, event_for=ebf.event_for)
        for r in best:
            books = []
            for shift in rse.SHIFTS:
                trades = rse.run(prep, start, end, event_for=ebf.event_for, **{**base, **r['d'], 'shift': shift})
                books.append([ras.estimate(t['entry_price'], t['pnl'], datetime.strptime(t['entry_time'][:10], '%Y-%m-%d').date(), premium)
                              for t in trades])
            got = [rse.score([pts * qty - brok for _p, pts in b]) for b in books]
            at = rse.middle([g.get('score', 0) for g in got])
            sc, sl = [g.get('score', 0) for g in got], ras.EST_EXIT
            out.append({**{k: r['d'][k] for k in rse.SWEPT}, 'brick_unit': 'pct', 'vote': True, 'timeframe': tf, 'shift': rse.SHIFTS[at],
                        'sl_pct': sl[0], 'be_pct': sl[1], 'lock_pct': sl[2], **got[at], 'score_lo': min(sc), 'score_hi': max(sc),
                        'capital': round(max(p for p, _x in books[at]) * qty + got[at].get('dd', 0))})
        prep.forget()
    out.sort(key=lambda r: (-r.get('score', 0), -r.get('net', 0)))
    rows = ras.best(out)
    return {'rows': rows, 'depth': ras.TOP, 'end': str(m.index[-1].date())}, books_of(m, rows, start, end, base, lot, lots, premium)


def one(args):
    symbol, lot, premium = args
    if ras.in_market():
        return symbol, 'left for after the market'
    try:
        res, books = best_of(symbol, lot, premium, JOB['start'], JOB['end'], JOB['base'], JOB['lots'])
        ras.save('est', symbol, {'start': JOB['start'], 'asked': JOB['start'], 'end': JOB['end'], 'lot': lot, 'lots': JOB['lots'],
                                 'base': JOB['base'], **res}, books)
        return symbol, res.get('error') or f"{len(res['rows'])} rows"
    except Exception as e:          # noqa: BLE001 — one symbol is not the scan
        return symbol, f'failed: {e!r}'


def _init(job):
    JOB.update(job)
    os.nice(10)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)


def main():
    job, work = ras._read(ras._path('job.json')), one
    if sys.argv[1:] == ['books']:
        est, saved = ras._all('est'), lambda s: (ras._read(ras._path('books', 'est', f'{s}.json')) or {}).get('at')
        premium = {'NIFTY': 250.0, 'BANKNIFTY': 500.0, 'SENSEX': 500.0}         # else ATM, as api._tst_premium
        job, work = {'symbols': [(s, d['lot'], premium.get(s)) for s, d in est.items() if saved(s) != d['at']]}, add_books
    if not job or not job['symbols'] or ras.scan_pid():
        return
    ras.write(ras._path('scan.json'), {'pid': os.getpid()})

    def _stop(*_a):
        raise SystemExit(0)                    # leaves the `with`, which ends the workers
    with mp.get_context('spawn').Pool(WORKERS, _init, (job,)) as pool:
        signal.signal(signal.SIGTERM, _stop)
        for symbol, said in pool.imap_unordered(work, job['symbols']):
            print(datetime.now().strftime('%H:%M:%S'), symbol, said, flush=True)


if __name__ == '__main__':
    main()
