"""Zerodha stream vs the live candles, day by day (read only).

    PYTHONPATH=src ../.venv/bin/python scripts/stream_watch_report.py            # every saved report
    PYTHONPATH=src ../.venv/bin/python scripts/stream_watch_report.py 2026-12-17 # one day in full
"""
import json
import sys

from trading_app.service import kite_stream_watch as ksw

days = sys.argv[1:]
files = [ksw.DIR / f'report_{d}.json' for d in days] or sorted(ksw.DIR.glob('report_*.json'))
if not files:
    print('No reports yet: the first one is written after 15:50 on the first market day.')
for f in files:
    if not f.exists():
        print(f'{f.name}: not there')
        continue
    r = json.loads(f.read_text())
    print(ksw.headline(r))
    if not days:
        continue
    for sym, c in r['candles'].items():
        print(f"  {sym}: ready {c['ready']}  points apart {c['diff']}")
    print(f"  live: {r['live']}")
    for s in r['strategies']:
        for x in s['rows']:
            if x['status'] != 'same':
                print(f"  ST{s['n']}{' +' + str(len(s['also'])) if s['also'] else ''} {s['title']}: {x['status']}"
                      f"  live candles {x['fyers']}  stream {x['stream']}")
    for e in r['errors']:
        print('  not compared', e)
