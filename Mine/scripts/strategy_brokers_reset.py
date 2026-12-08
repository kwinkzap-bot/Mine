"""One-time switch to "the brokers decide paper or live" (2026-12-08) — run it AFTER 15:45 IST,
right before the restart that loads the new code.

Under the new rule a strategy (spec n of the Simple Trader chassis) trades LIVE at every account carrying
``BROKER_<i>_ST<n>_ACTIVE=true``; ``ST<n>_MODE`` is no longer read. The env file still holds flags set when
MODE was the switch — Broker 1 is flagged on ~50 strategies of which only ST1-15 were live — so loading the
new code without this would put every flagged paper strategy live at once.

It turns EVERY ``BROKER_<i>_ST<n>_ACTIVE=true`` into ``false`` (the ``_LOTS`` values are kept, so a broker
re-added later starts from its old size) and comments out the dead ``ST<n>_MODE`` lines. Everything then
trades paper until a broker is assigned on /algo (🧾 Brokers, a tab's broker chips, or 🚀 Deploy on a
⚡ Optimize set). The file is backed up to ``scratch/Mine.env.bak-<date>-brokers`` first.

    PYTHONPATH=src ../.venv/bin/python scripts/strategy_brokers_reset.py           # dry run: list what changes
    PYTHONPATH=src ../.venv/bin/python scripts/strategy_brokers_reset.py --apply   # write it

Plain file work: it does not import the app.
"""

import os
import re
import shutil
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV = os.path.join(ROOT, 'env', 'Mine.env')
FLAG = re.compile(r'^(BROKER_\d+_ST\d+_ACTIVE)=(.*)$')
MODE = re.compile(r'^(ST\d+_MODE)=(.*)$')


def plan(lines):
    out, changes = [], []
    for line in lines:
        raw = line.rstrip('\n')
        m = FLAG.match(raw)
        if m and m.group(2).strip().lower() in ('true', '1', 'yes'):
            out.append(f'{m.group(1)}=false\n')
            changes.append(f'{m.group(1)}: {m.group(2).strip()} → false')
            continue
        m = MODE.match(raw)
        if m:
            out.append(f'# {raw}   # unread since 2026-12-08: the brokers decide paper / live\n')
            changes.append(f'{m.group(1)}={m.group(2).strip()} → commented out')
            continue
        out.append(line if line.endswith('\n') else line + '\n')
    return out, changes


def main(apply: bool) -> int:
    with open(ENV) as f:
        lines = f.readlines()
    out, changes = plan(lines)
    for c in changes:
        print(c)
    print(f'{len(changes)} change(s)' + ('' if apply else ' — dry run, nothing written (add --apply)'))
    if not apply or not changes:
        return 0
    bak = os.path.join(ROOT, 'scratch', f"Mine.env.bak-{datetime.now():%Y%m%d}-brokers")
    os.makedirs(os.path.dirname(bak), exist_ok=True)
    shutil.copy2(ENV, bak)
    tmp = ENV + '.tmp'
    with open(tmp, 'w') as f:
        f.writelines(out)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ENV)
    print(f'written; backup {bak}')
    return 0


if __name__ == '__main__':
    sys.exit(main('--apply' in sys.argv[1:]))
