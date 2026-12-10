"""oi_history is read one symbol at a time, in time order, on a 5.9 GB file. Without an index each read
scanned all of it (6-9 s cold) and locked writers out past their 5 s wait: the 10 Dec 2026 "database is
locked" 500s on /notifications/read-all."""
import sqlite3

from trading_app.service.open_interest_service import OpenInterestService


def _service(path):
    svc = OpenInterestService.__new__(OpenInterestService)      # no brokers, no session: the schema only
    svc.db_path = str(path)
    svc._init_db_schema()
    return svc


def _plan(path, sql, args):
    with sqlite3.connect(str(path)) as conn:
        return ' | '.join(r[3] for r in conn.execute('EXPLAIN QUERY PLAN ' + sql, args))


def test_the_max_pain_and_latest_reads_use_the_index(tmp_path):
    db = tmp_path / 'oi.db'
    _service(db)
    max_pain = ('SELECT timestamp, max_pain FROM oi_history WHERE symbol = ? AND max_pain IS NOT NULL '
                'AND max_pain > 0 AND timestamp >= ? ORDER BY timestamp ASC LIMIT 2000')
    latest = 'SELECT * FROM oi_history WHERE symbol = ? ORDER BY timestamp DESC LIMIT 1'
    for sql, args in ((max_pain, ('NIFTY', '2026-12-04')), (latest, ('NIFTY',))):
        plan = _plan(db, sql, args)
        assert 'idx_oi_history_symbol_ts' in plan and 'SCAN' not in plan and 'TEMP B-TREE' not in plan, plan


def test_a_database_made_before_the_index_gets_it(tmp_path):
    db = tmp_path / 'oi.db'
    _service(db)
    with sqlite3.connect(str(db)) as conn:
        conn.execute('DROP INDEX idx_oi_history_symbol_ts')
        conn.execute("INSERT INTO oi_history (timestamp, symbol, max_pain) VALUES ('2026-12-10T09:16:00', 'NIFTY', 25000)")
    _service(db)
    with sqlite3.connect(str(db)) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'idx_oi_history_symbol_ts'").fetchone()
        assert conn.execute('SELECT max_pain FROM oi_history').fetchall() == [(25000.0,)]
