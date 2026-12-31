"""The Backtest page's F&O stocks and lots come from the contract lists KiteService saves each day (scratch files here)."""
import os
import pickle
from datetime import date

import pytest

from trading_app.service import fno_contracts as fc
from trading_app.service.kite_order_services import KiteService

TODAY = date(2026, 12, 25)
index_lots = fc.index_lots            # conftest.py swaps the module's for fixed lots
DEC, JAN = date(2026, 12, 29), date(2027, 1, 25)
FILL = [f'S{i}' for i in range(fc.MIN_STOCKS)]


def _fut(name, expiry, lot, token):
    return {'name': name, 'instrument_type': 'FUT', 'expiry': expiry, 'lot_size': lot, 'instrument_token': token}


def _master(rows, source='kite'):
    nse = 0x102 if source == 'kite' else 'NSE:X'
    rows = [_fut(s, DEC, 10, nse) for s in FILL] + rows
    by_name = {}
    for r in rows:
        by_name.setdefault(r['name'].lower(), []).append(r)
    cash = '' if source == 'kite' else '-EQ'
    names = {r['name'] for r in rows} - {'NIFTYFPI', 'NIFTY', 'NIFTYNXT50', 'SENSEX', 'FOCIT'}
    return {'tokens_by_symbol': {n + cash: 1 for n in names}, 'nfo_by_name': by_name}


@pytest.fixture
def save(tmp_path, monkeypatch):
    monkeypatch.setattr(fc, 'CACHE_DIR', str(tmp_path))
    monkeypatch.setattr(fc, '_read', {})

    def _save(source, data, at):
        path = tmp_path / f'{source}_instruments_v3.pkl'
        path.write_bytes(data if isinstance(data, bytes) else pickle.dumps(data))
        os.utime(path, (at, at))
    return _save


def test_the_lot_is_the_nearest_contract_still_listed(save):
    save('kite', _master([_fut('TCS', JAN, 250, 0x202), _fut('TCS', DEC, 225, 0x102),
                          _fut('TCS', date(2026, 11, 24), 175, 0x302)]), 1000)
    assert fc.lot_sizes(TODAY)['TCS'] == 225
    assert fc.lot_sizes(DEC)['TCS'] == 225                    # still trading on its expiry day
    assert fc.lot_sizes(date(2026, 12, 30))['TCS'] == 250
    assert fc.near_future_token('TCS', TODAY) == 0x102
    assert fc.near_future_token('TCS', date(2026, 12, 30)) == 0x202


@pytest.mark.parametrize('source,nse,bse', [('kite', 0x102, 0x105), ('fyers', 'NSE:X', 'BSE:X')])
def test_only_nse_stocks_and_the_known_indices(save, source, nse, bse):
    save(source, _master([_fut('NIFTY', DEC, 65, nse), _fut('NIFTYNXT50', DEC, 25, nse), _fut('NIFTYFPI', DEC, 1100, nse),
                          _fut('FOCIT', DEC, 45, bse), _fut('RELIANCE', date(2026, 12, 28), 999, bse),
                          _fut('RELIANCE', DEC, 500, nse), _fut('SENSEX', DEC, 25, bse)], source), 1000)
    lots = fc.lot_sizes(TODAY)
    assert lots['RELIANCE'] == 500 and lots['SENSEX'] == 25 and lots['NIFTYNXT50'] == 25
    assert 'NIFTYFPI' not in lots and 'FOCIT' not in lots
    assert lots['FINNIFTY'] == 60                             # not in this list: the usual lot
    assert set(FILL) <= set(lots)


def test_the_list_saved_last_wins_and_a_new_one_is_picked_up(save):
    save('kite', _master([_fut('TECHM', DEC, 600, 0x102)]), 1000)
    save('fyers', _master([_fut('TECHM', DEC, 1200, 'NSE:X')], 'fyers'), 2000)
    assert fc.lot_sizes(TODAY)['TECHM'] == 1200
    save('kite', _master([_fut('TECHM', DEC, 1300, 0x102)]), 3000)
    assert fc.lot_sizes(TODAY)['TECHM'] == 1300
    assert fc.near_future_token('TECHM', TODAY) == 0x102       # Zerodha's own, never a Fyers symbol


@pytest.mark.parametrize('bad', [b'', b'half a pick', pickle.dumps({'tokens_by_symbol': {}, 'nfo_by_name': {}}),
                                 pickle.dumps({'tokens_by_symbol': {}})])
def test_a_bad_file_never_replaces_a_good_reading(save, bad):
    save('kite', _master([_fut('TECHM', DEC, 1200, 0x102)]), 1000)
    assert fc.lot_sizes(TODAY)['TECHM'] == 1200
    save('kite', bad, 2000)
    assert fc.lot_sizes(TODAY)['TECHM'] == 1200               # the last good reading
    fc._read.clear()                                           # after a restart: the other list
    save('fyers', _master([_fut('TECHM', DEC, 1200, 'NSE:X')], 'fyers'), 500)
    assert fc.lot_sizes(TODAY)['TECHM'] == 1200


def test_no_list_or_only_expired_contracts_is_an_error(save):
    with pytest.raises(FileNotFoundError):
        fc.lot_sizes(TODAY)
    assert fc.near_future_token('TECHM', TODAY) is None
    save('kite', _master([]), 1000)
    with pytest.raises(FileNotFoundError):
        fc.lot_sizes(date(2027, 6, 1))


def test_sensex_goes_from_20_to_25_with_its_january_contract(save):
    assert index_lots(TODAY)['SENSEX'] == 20 and index_lots(date(2027, 1, 1))['SENSEX'] == 25      # no list saved
    save('kite', _master([_fut('SENSEX', date(2026, 12, 31), 20, 0x105), _fut('SENSEX', date(2027, 1, 28), 25, 0x205)]), 1000)
    assert index_lots(date(2026, 12, 31))['SENSEX'] == 20      # the last day of the December contract
    assert index_lots(date(2027, 1, 1)) == {'NIFTY': 65, 'BANKNIFTY': 30, 'FINNIFTY': 60, 'MIDCPNIFTY': 120, 'SENSEX': 25}


@pytest.mark.usefixtures('retired_specs')
def test_every_backtest_lot_reads_it(monkeypatch):
    from trading_app.app.routes import api
    from trading_app.service import cpr_option_service as cos, live_backtest_defs as lbd, simple_trader_live_engine as sim
    monkeypatch.setattr(fc, 'index_lots', lambda today=None: index_lots(date(2027, 1, 4)))
    monkeypatch.setattr(fc, 'CACHE_DIR', '/nowhere')
    monkeypatch.setattr(fc, '_read', {})
    assert cos.lot_size('SENSEX') == 25 == api._bt_lot_value('SENSEX') and api._bt_lot_value('ABC') == 65
    sp = sim.SPECS[6]
    from trading_app.algo.simple_trader import simple_trader_algo as st
    row = lbd.spec_def(sp, st.settings('test-user', st.PROFILES[6]))
    assert row['lot'] == row['body']['lot_value'] == 25


class _Broker:
    """A data provider whose download is whatever the test says."""
    def __init__(self, answer):
        self.answer = answer

    def instruments(self, segment):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def service(tmp_path, monkeypatch):
    """KiteService with its cache folder in tmp_path: `_load_instruments` works its path out from `__file__`."""
    from trading_app.service import kite_order_services as kos
    (tmp_path / 'service').mkdir()
    (tmp_path / '.cache').mkdir()
    monkeypatch.setattr(kos, '__file__', str(tmp_path / 'service' / 'x.py'))
    monkeypatch.setattr(kos, '_global_instruments_cache', {'lock': kos.threading.Lock()})
    path = tmp_path / '.cache' / 'kite_instruments_v3.pkl'
    path.write_bytes(pickle.dumps({'tokens_by_symbol': {'A': 1}, 'tokens_by_name': {}, 'nfo_by_name': {},
                                   'segment_counts': {'NSE': 4, 'NFO': 4, 'BSE': 4, 'BFO': 4}}))
    svc = KiteService.__new__(KiteService)
    return svc, path


@pytest.mark.parametrize('answer', [[], None, ConnectionError('down')])
def test_a_failed_or_empty_download_leaves_the_saved_list(service, answer):
    svc, path = service
    before = path.read_bytes()
    svc.kite = _Broker(answer)
    svc._load_instruments('kite')
    assert path.read_bytes() == before


def test_a_good_download_replaces_it(service):
    svc, path = service
    svc.kite = _Broker([dict(_fut('TCS', DEC, 225, 0x102), tradingsymbol=f'TCS{i}') for i in range(4)])
    svc._load_instruments('kite')
    assert pickle.loads(path.read_bytes())['nfo_by_name']['tcs'][0]['lot_size'] == 225


def test_a_write_that_breaks_off_leaves_the_saved_list(service, monkeypatch):
    svc, path = service
    before = path.read_bytes()

    def half(data, f):
        f.write(b'half')
        raise OSError('disk full')
    monkeypatch.setattr(pickle, 'dump', half)
    with pytest.raises(OSError):
        KiteService._save_master(str(path), {})
    assert path.read_bytes() == before and os.listdir(path.parent) == [path.name]
