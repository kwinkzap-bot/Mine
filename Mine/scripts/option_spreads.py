"""Measure the bid / offer gap of every CPR Stack strategy's at-the-money option → static/data/option_spreads.json.

    PYTHONPATH=src ../.venv/bin/python scripts/option_spreads.py [samples=8] [minutes apart=3]

READ ONLY: Kite's instrument dump, ltp() and quote(). Market hours only (there is no bid or offer outside them).
About 3 requests a sample, 1.5 s apart: the live algos share Kite's quote limit. Runs add up: each one's samples are
kept with the earlier ones (the last KEEP per stock), and the figure used is their median.

One side's cost = what buying ONE LOT through the offers costs above what selling it into the bids brings, so a lot bigger
than the best line pays the next lines too. A backtest fills at the traded price, about the middle, at entry and at
exit: the two halves are one full gap. It is kept as a % of the premium, because an old trade's premium was another.
"""
import datetime as dt
import json
import os
import statistics as st
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'static', 'data', 'option_spreads.json')
RAW = os.path.join(ROOT, 'src', 'trading_app', '.cache', 'option_spread_samples.json')      # every reading; the page gets the medians only
KEEP = 60
NOBODY = 20          # a gap above this % of the premium is nobody quoting, not a price
SPOT = {'NIFTY': 'NSE:NIFTY 50', 'BANKNIFTY': 'NSE:NIFTY BANK', 'SENSEX': 'BSE:SENSEX'}


def walk(levels, qty):
    """(average price of `qty` through the book, False if its five lines hold less than that)."""
    left, paid, last = qty, 0.0, 0.0
    for lv in levels:
        if lv['quantity'] <= 0 or lv['price'] <= 0:
            continue
        n = min(left, lv['quantity'])
        paid, left, last = paid + n * lv['price'], left - n, lv['price']
        if not left:
            break
    return ((paid + left * last) / qty if last else None), not left


def gap(depth, lot):
    """One lot's round trip through the book: (mid, best gap ₹, one-lot gap ₹, enough quantity), None with a side empty."""
    (buy, full_b), (sell, full_s) = walk(depth['sell'], lot), walk(depth['buy'], lot)
    if not buy or not sell:
        return None
    ask, bid = depth['sell'][0]['price'], depth['buy'][0]['price']
    return (ask + bid) / 2, ask - bid, buy - sell, full_b and full_s


def summarise(samples):
    """{symbol: [[time, side, strike, mid, best gap, lot gap, full], …]} → the figures the popup reads."""
    out = {}
    for sym, d in samples.items():
        rows = d['rows']
        out[sym] = {'lot': d['lot'], 'n': len(rows), 'strike': rows[-1][2], 'expiry': d['expiry'],
                    'premium': round(st.median(r[3] for r in rows), 2), 'gap': round(st.median(r[4] for r in rows), 2),
                    'lot_gap': round(st.median(r[5] for r in rows), 2), 'pct': round(st.median(r[5] / r[3] * 100 for r in rows), 3),
                    'rupees': round(st.median(r[5] for r in rows) * d['lot']), 'thin': sum(1 for r in rows if not r[6])}
    # A strike nobody quotes today says nothing about the old trades: they are charged the widest gap a quoted stock has.
    normal = [g['pct'] for g in out.values() if g['pct'] <= NOBODY]
    for g in out.values():
        g['use'] = g['pct'] if g['pct'] <= NOBODY or not normal else max(normal)
    return out


def main(n, apart):
    sys.path.insert(0, os.path.join(ROOT, 'src'))
    from trading_app.app.utils.user_env import UserEnvManager
    from trading_app.service.provider_logic import get_kite
    kite = next((k for i in range(1, 11) if (UserEnvManager.get_user_var('Mine', f'BROKER_{i}_TYPE', '') or '').lower() == 'zerodha'
                 for k in [get_kite(user='Mine', instance=i)] if k), None)
    if kite is None:
        sys.exit('No Zerodha login')
    with open(os.path.join(ROOT, 'src/trading_app/app/utils/bt_combined_strategies.json')) as f:
        syms = sorted({x['symbol'] for x in json.load(f)['Mine']['items']})

    def ask(fn, *a):
        time.sleep(1.5)
        return fn(*a)
    today = dt.date.today()
    chain = {}
    for ex in ('NFO', 'BFO'):
        for r in ask(kite.instruments, ex):
            if r['instrument_type'] in ('CE', 'PE') and r['name'] in syms and r['expiry'] >= today:
                chain.setdefault(r['name'], {}).setdefault(r['expiry'], {})[(r['strike'], r['instrument_type'])] = (f"{ex}:{r['tradingsymbol']}", r['lot_size'])
    print(len(syms), 'symbols; no listed option:', [s for s in syms if s not in chain], flush=True)
    syms = [s for s in syms if s in chain]
    try:
        with open(RAW) as f:
            samples = json.load(f)
    except (OSError, ValueError):
        samples = {}
    for k in range(n):
        if k:
            time.sleep(apart * 60)
        now = dt.datetime.now()
        if not dt.time(9, 16) <= now.time() <= dt.time(15, 29):
            print('market closed'); break
        try:
            ltp = ask(kite.ltp, [SPOT.get(s, 'NSE:' + s) for s in syms])
            want = {}
            for s in syms:
                px = (ltp.get(SPOT.get(s, 'NSE:' + s)) or {}).get('last_price')
                if not px:
                    continue
                exp = min(chain[s]); opts = chain[s][exp]
                both = [x for x, t in opts if t == 'CE' and (x, 'PE') in opts]
                k0 = min(both, key=lambda x: abs(x - px))
                for t in ('CE', 'PE'):
                    want[opts[(k0, t)][0]] = (s, t, k0, opts[(k0, t)][1], exp)
            names, q = list(want), {}
            for i in range(0, len(names), 450):
                q.update(ask(kite.quote, names[i:i + 450]))
        except Exception as e:  # noqa: BLE001 - one refused read is one sample less
            print('sample failed:', type(e).__name__, e, flush=True); continue
        got = 0
        for name, (s, t, strike, lot, exp) in want.items():
            g = gap(q[name]['depth'], lot) if name in q and q[name].get('depth') else None
            if not g:
                continue
            d = samples.setdefault(s, {'rows': []})
            d.update(lot=lot, expiry=exp.isoformat())
            d['rows'] = (d['rows'] + [[now.isoformat(timespec='minutes'), t, strike, round(g[0], 2), round(g[1], 2), round(g[2], 3), g[3]]])[-KEEP:]
            got += 1
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        for path, body in ((RAW, samples), (OUT, {'at': now.isoformat(timespec='minutes'), 'spreads': summarise(samples)})):
            with open(path + '.tmp', 'w') as f:
                json.dump(body, f, separators=(',', ':'))
            os.replace(path + '.tmp', path)
        print(now.strftime('%H:%M'), got, 'of', len(want), 'options read', flush=True)


if __name__ == '__main__':
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 8, float(sys.argv[2]) if len(sys.argv) > 2 else 3)
