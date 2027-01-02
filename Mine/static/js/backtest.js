/**
 * backtest.js
 * Handles the UI logic for the backtester.
 */

// 🌙 Overnight Option Momentum: what each index starts with (btst_momentum_engine.INDEX, btst_momentum_data.SINCE)
const BM_INDEX = { NIFTY: { min: 50, max: 75, vix: 0, from: '2019-02-11' }, SENSEX: { min: 165, max: 245, vix: 5, from: '2024-05-27' } };
document.addEventListener('DOMContentLoaded', function() {
    const symbolSearch = document.getElementById('symbolSearch');
    const symbolList = document.getElementById('symbolList');
    const runBtn = document.getElementById('runBacktestBtn');
    const resultsArea = document.getElementById('resultsArea');
    const loading = document.getElementById('loading');
    
    let allSymbols = [];
    let selectedSymbol = 'NIFTY';
    let lotSizeBySymbol = {};   // populated from /api/backtest/symbols' lot_sizes

    // Tracks the in-flight 2nd-Candle optimise so a new/changed run cancels
    // the old one. Declared up top so cancelScOptimise() is safe to call
    // during init.
    let _scOptRun    = 0;     // generation token — only the latest run is honoured
    let _scOptAbort  = null;  // AbortController for the in-flight POST request
    // Same generation-token pattern for the 30-Min Fakeout optimise.
    let _tmfOptRun   = 0;
    let _wcbOptRun   = 0;
    let _tmfOptAbort = null;
    // The 30-Sec Option Breakout run is backgrounded on the server too, so it
    // needs the same generation token — switching strategy mid-fetch must stop
    // the poll rather than render a stale result under the new strategy's
    // column set.
    let _obRun       = 0;
    let _obAbort     = null;
    let _obOptRun    = 0;
    let _obOptAbort  = null;
    // True while a "Find Best Params" sweep owns the shared #loading card
    // (see _showOptLoader far below). Declared up here because the cancel*
    // helpers call _hideOptLoader() during init, before that block runs —
    // a `let` down there would still be in its temporal dead zone.
    let _optLoaderActive = false;

    // Initialize dates (default to Jan 1st 2017)
    const today = new Date();

    // Today in the browser's own timezone. toISOString() is UTC, which in IST
    // reads back as yesterday between 00:00 and 05:30.
    function localToday() {
        const d = new Date();
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    }

    // The latest session that has candles: today from 09:15 IST on a weekday,
    // else the weekday before (a holiday is not known here — it just lists none).
    function lastSessionLocal() {
        const ist = new Date(Date.now() + (330 + new Date().getTimezoneOffset()) * 60000);
        const d = new Date(ist.getFullYear(), ist.getMonth(), ist.getDate());
        if (ist.getHours() * 60 + ist.getMinutes() < 9 * 60 + 15) d.setDate(d.getDate() - 1);
        while (d.getDay() === 0 || d.getDay() === 6) d.setDate(d.getDate() - 1);
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    }

    // N days back, in the browser's own timezone — same reason as localToday().
    function daysAgoLocal(n) {
        const d = new Date();
        d.setDate(d.getDate() - n);
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    }

    document.getElementById('endDate').value = today.toISOString().split('T')[0];
    document.getElementById('startDate').value = '2017-01-01';

    // Ensure timeframe default is 60m (already set in HTML but double check)
    const intervalSelect = document.getElementById('interval');
    if (intervalSelect) intervalSelect.value = '60minute';

    // 1. Fetch Symbols
    async function fetchSymbols() {
        // Fallback common symbols in case API is slow
        allSymbols = ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'SENSEX', 'SBIN', 'RELIANCE', 'HDFCBANK'];

        try {
            const response = await fetch('/api/backtest/symbols');
            const data = await response.json();
            if (data.success) {
                // Combine indices and symbols, removing duplicates
                const fetched = [...data.indices, ...data.symbols];
                allSymbols = Array.from(new Set([...allSymbols, ...fetched]));
                if (data.lot_sizes) lotSizeBySymbol = data.lot_sizes;
                console.log('Loaded symbols:', allSymbols.length);
                // The page loads with NIFTY pre-selected before this fetch
                // resolves — re-apply now that real lot sizes are in.
                applyLotValueForSymbol(selectedSymbol);
                _fetchTmfSymbolDefaults();
                _populateCsSymbolDropdown(data.indices || [], data.symbols || []);
                _fetchEmaSymbolDefaults();
            } else {
                if (window.showNotification) window.showNotification('Error loading symbols: ' + data.error, 'error');
            }
        } catch (error) {
            console.error('Failed to fetch symbols:', error);
        }
    }

    // 🧱 CPR Stack Reversal's and Renko SuperTrend's Symbol box: the indices, then every F&O future stock (booked on its own ATM option).
    function _populateCsSymbolDropdown(indices, stocks) {
        ['csSymbol', 'rsSymbol'].forEach(id => _fillCsSymbols(document.getElementById(id), indices, stocks));
    }
    function _fillCsSymbols(sel, indices, stocks) {
        if (!sel) return;
        const current = sel.value || 'NIFTY';
        const idx = indices.filter(s => s !== 'NIFTYNXT50');
        const stk = stocks.filter(s => s !== 'NIFTYNXT50' && !idx.includes(s)).sort();
        sel.innerHTML = `<optgroup label="Indices">${idx.map(s => `<option value="${s}">${s}</option>`).join('')}</optgroup>`
            + `<optgroup label="F&amp;O stocks (${stk.length})">${stk.map(s => `<option value="${s}">${s}</option>`).join('')}</optgroup>`;
        sel.value = [...idx, ...stk].includes(current) ? current : 'NIFTY';
    }

    // Fills the TMF "Symbol" dropdown (defaults to "All Stocks", i.e. the
    // full scan) from the fixed TMF stock list — not every F&O stock.
    function _populateTmfSymbolDropdown(symbols) {
        const sel = document.getElementById('tmfSymbol');
        if (!sel) return;
        const current = sel.value;
        sel.innerHTML = '<option value="">All Stocks (full scan)</option>' +
            symbols.slice().sort().map(s => `<option value="${s}">${s}</option>`).join('');
        sel.value = current || '';
    }

    // The same per-stock best-combo table the backend applies server-side
    // (_TMF_SYMBOL_DEFAULTS in api.py) — fetched once so picking a symbol
    // can preview its combo in the form immediately, without a round trip.
    // Its keys are also the TMF strategy's entire stock universe (a fixed,
    // user-supplied list, not every F&O stock), so the same fetch fills
    // the Symbol dropdown.
    let _tmfSymbolDefaults = {};
    async function _fetchTmfSymbolDefaults() {
        try {
            const res = await fetch('/api/backtest/thirty-min-fakeout/symbol-defaults');
            const data = await res.json();
            if (data.success) {
                _tmfSymbolDefaults = data.defaults || {};
                _populateTmfSymbolDropdown(Object.keys(_tmfSymbolDefaults));
            }
        } catch (error) {
            console.error('Failed to fetch TMF symbol defaults:', error);
        }
    }

    // Per-symbol default Direction/Target for EMA Confluence Breakout
    // (EMA_SYMBOL_DEFAULTS in ema_symbol_universe.py) — fetched once so
    // picking a symbol in the shared Symbol box can preview its own
    // defaults immediately, same idea as the TMF table above.
    let _emaSymbolDefaults = {};
    async function _fetchEmaSymbolDefaults() {
        try {
            const res = await fetch('/api/backtest/ema-pullback/symbol-defaults');
            const data = await res.json();
            if (data.success) {
                _emaSymbolDefaults = data.defaults || {};
                applyEmaDefaultsForSymbol(selectedSymbol);
            }
        } catch (error) {
            console.error('Failed to fetch EMA symbol defaults:', error);
        }
    }

    // Applies symbol's own Direction/Target defaults to the EMA Confluence
    // Breakout fields — a display update only (like applyLotValueForSymbol).
    //
    // A symbol OUTSIDE the table gets no invented Both/5% any more. That table
    // is the strategy's whole universe: the live algo scans exactly those
    // stocks, so pre-filling plausible-looking settings for anything else let
    // the form run a real-looking backtest for a stock the strategy will never
    // trade. The fields are left untouched and the notice below says why —
    // and the server refuses the run regardless (see run_ema_pullback_backtest_api).
    window.applyEmaDefaultsForSymbol = function(symbol) {
        const note = document.getElementById('emaSymbolNote');
        const sym  = (symbol || '').toUpperCase();
        // "All Stocks" has no single Direction/Target to preview — every
        // stock uses its own row of the table server-side.
        // Literal, not the ALL_STOCKS const — that is declared further down the
        // file, so referencing it here would sit in its temporal dead zone.
        if (sym === 'ALL STOCKS') { if (note) note.style.display = 'none'; return; }

        const d = _emaSymbolDefaults[sym];
        if (!d) {
            if (note && sym) {
                note.textContent = `${sym} is not an EMA Confluence symbol — this strategy runs `
                    + `only on the ${Object.keys(_emaSymbolDefaults).length} stocks in its own `
                    + `universe (the same ones the live algo scans).`;
                note.style.display = '';
            } else if (note) {
                note.style.display = 'none';
            }
            return;
        }
        if (note) note.style.display = 'none';
        const dirSel   = document.getElementById('emaDirection');
        const tgtInput = document.getElementById('emaTargetPct');
        if (dirSel)   dirSel.value   = d.direction;
        if (tgtInput) tgtInput.value = d.target_pct;
    };

    // Picking a specific stock previews ITS OWN best combo in the Direction/
    // filter fields — purely a display update; the backend looks the combo
    // up by symbol itself whenever "Use Per-Stock Best Settings" is on, so
    // this just keeps what's shown in sync with what will actually run.
    // Switching back to "All Stocks" leaves the fields alone (each stock in
    // that scan gets its own combo server-side regardless of what's shown).
    const tmfSymbolSelect = document.getElementById('tmfSymbol');
    if (tmfSymbolSelect) {
        tmfSymbolSelect.addEventListener('change', () => {
            const sym = tmfSymbolSelect.value;
            const d = sym && _tmfSymbolDefaults[sym];
            if (!d) return;
            const dir = document.getElementById('tmfDirection');
            const entryBuf = document.getElementById('tmfUseEntryBuffer');
            const bodyFilt = document.getElementById('tmfUseBodyFilter');
            const c2Filt   = document.getElementById('tmfUseC2CloseFilter');
            if (dir) dir.value = d.direction;
            if (entryBuf) entryBuf.checked = !!d.use_entry_buffer;
            if (bodyFilt) bodyFilt.checked = !!d.use_body_filter;
            if (c2Filt) c2Filt.checked = !!d.use_c2_close_filter;
        });
    }

    // ── "All Stocks" (EMA Confluence Breakout only) ──────────────────────
    // A pseudo-symbol offered at the top of the shared Symbol box when EMA
    // Confluence Breakout is selected. Picking it runs the strategy over
    // EVERY stock in EMA_SYMBOL_DEFAULTS instead of one, each with its own
    // Direction/Target and sized off its own lot size server-side — so the
    // per-symbol form fields go read-only while it's active.
    const ALL_STOCKS = 'ALL STOCKS';
    function isEmaStrategy() {
        return (document.getElementById('strategySelect')?.value || '') === 'ema_pullback';
    }
    function isEmaAllMode() {
        return selectedSymbol === ALL_STOCKS && isEmaStrategy();
    }
    // Weekly CPR Breakout offers the same pseudo-symbol: every F&O future
    // stock, or the one picked in the Symbol box.
    function isWcbStrategy() {
        // 3 SuperTrend Touch too: every F&O stock + the NSE indices, or the one picked.
        return ['weekly_cpr_breakout', 'triple_st'].includes(document.getElementById('strategySelect')?.value || '');
    }

    // Kicked off only after ALL_STOCKS above exists — its completion callback
    // runs applyLotValueForSymbol(), which reads it.
    fetchSymbols();

    // ⛏️ Mine → 🎓 Simple Trader trades three indexes only (the user, 2026-12-31).
    const ST_ONE_SYMBOLS = ['NIFTY', 'BANKNIFTY', 'SENSEX'];
    const isSimpleTraderOne = () => { const o = document.getElementById('strategySelect')?.selectedOptions[0]; return !!o && (!!o.dataset.stOne || !!pfOwnSelected('stf')); };

    // 2. Searchable Dropdown Logic
    function renderDropdown(filterText = '') {
        const filter = (filterText || '').toUpperCase();
        // Show every matching symbol (not just the first 15) — the list
        // itself scrolls (#symbolList has max-height + overflow-y in CSS),
        // same as the Open Interest page's symbol dropdown.
        const pool = isSimpleTraderOne() ? ST_ONE_SYMBOLS : (isEmaStrategy() || isWcbStrategy()) ? [ALL_STOCKS, ...allSymbols] : allSymbols;
        const matches = pool.filter(s => {
            if (!filter) return true;
            return s.includes(filter);
        });

        if (matches.length > 0) {
            symbolList.innerHTML = matches.map(s => `<li class="symbol-item">${s}</li>`).join('');
            symbolList.classList.add('show');
        } else {
            symbolList.classList.remove('show');
        }
    }

    symbolSearch.addEventListener('input', function(e) {
        renderDropdown(e.target.value);
    });

    symbolSearch.addEventListener('focus', function(e) {
        this.value = ''; // Clear on focus per user request
        renderDropdown(''); // Show full list
    });

    symbolSearch.addEventListener('blur', function(e) {
        // Delay hiding to allow click event on list item to fire
        setTimeout(() => {
            symbolList.classList.remove('show');
            if (!this.value.trim() || (isSimpleTraderOne() && !ST_ONE_SYMBOLS.includes(this.value.trim().toUpperCase()))) {
                this.value = selectedSymbol;
            }
        }, 200);
    });

    symbolSearch.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') {
            symbolList.classList.remove('show');
            let val = e.target.value.trim().toUpperCase();
            if (isSimpleTraderOne()) val = ST_ONE_SYMBOLS.find(s => val && s.startsWith(val)) || '';
            if (val) {
                selectedSymbol = val;
                this.value = selectedSymbol;
                applyLotValueForSymbol(selectedSymbol);
                applyEmaDefaultsForSymbol(selectedSymbol);
                syncEmaAllStocksMode();
                applyTstSquareOffForSymbol(selectedSymbol);
                cancelScOptimise(); // stale: results would be for the old symbol
                this.blur();
            } else {
                this.blur();
            }
        }
    });

    symbolList.addEventListener('click', function(e) {
        if (e.target.classList.contains('symbol-item')) {
            selectedSymbol = e.target.textContent;
            symbolSearch.value = selectedSymbol;
            symbolList.classList.remove('show');
            applyLotValueForSymbol(selectedSymbol);
            applyEmaDefaultsForSymbol(selectedSymbol);
            syncEmaAllStocksMode();
            applyTstSquareOffForSymbol(selectedSymbol);
            cancelScOptimise(); // stale: results would be for the old symbol
        }
    });

    // Lot value (₹/pt) per symbol — the exchange's actual lot size for that
    // symbol's nearest F&O contract, fetched from /api/backtest/symbols
    // (see fetchSymbols above). Falls back to NIFTY's lot size (65) for a
    // symbol not yet loaded / not in the F&O universe.
    function lotValueForSymbol(symbol) {
        return lotSizeBySymbol[(symbol || '').toUpperCase()] || (window.INDEX_LOTS || {})[(symbol || '').toUpperCase()] || 65;
    }
    function applyLotValueForSymbol(symbol) {
        // "All Stocks" has no lot size of its own — the scan sizes each stock
        // by its own contract server-side, so leave the field showing whatever
        // the last real symbol had (it's greyed out in that mode anyway).
        if ((symbol || '').toUpperCase() === ALL_STOCKS) return;
        const lotValue = lotValueForSymbol(symbol);
        ['scLotValue', 'obLotValue', 'emaLotValue'].forEach(function(id) {
            const el = document.getElementById(id);
            if (el) el.value = lotValue;
        });
    }

    // Reveals the "Use Per-Stock Direction / Target" toggle while "All Stocks"
    // is selected, and greys out whichever fields that mode takes over:
    // Direction/Target come from each stock's own EMA_SYMBOL_DEFAULTS row
    // (unless the toggle is off), and the ₹/pt always from its own lot size.
    // Find Best Params is a single-symbol sweep, so it hides too.
    function syncEmaAllStocksMode() {
        const all      = isEmaAllMode();
        const perStock = document.getElementById('emaUseSymbolDefaults')?.checked ?? true;
        const note     = document.getElementById('emaAllStocksNote');
        const fields = [
            ['emaDirection', all && perStock, 'Each stock uses its own Direction from the per-stock defaults table'],
            ['emaTargetPct', all && perStock, 'Each stock uses its own Target % from the per-stock defaults table'],
            ['emaLotValue',  all,             'Each stock is sized by its own futures lot size'],
        ];
        fields.forEach(([id, off, why]) => {
            const el = document.getElementById(id);
            if (!el) return;
            el.disabled = off;
            el.title    = off ? why : '';
        });
        if (note) note.style.display = all ? '' : 'none';
        const optBtn = document.getElementById('runOptimiseBtn');
        if (optBtn && isEmaStrategy()) optBtn.style.display = all ? 'none' : '';
        updateEmaInvestment();
    }
    document.getElementById('emaUseSymbolDefaults')?.addEventListener('change', syncEmaAllStocksMode);

    // Seed lot values for the symbol selected on initial page load.
    applyLotValueForSymbol(selectedSymbol);
    applyEmaDefaultsForSymbol(selectedSymbol);

    // Close dropdown when clicking outside
    document.addEventListener('click', function(e) {
        if (!symbolSearch.contains(e.target) && !symbolList.contains(e.target)) {
            symbolList.classList.remove('show');
        }
    });

    // 2.5 Strategy Selection Logic
    const strategySelect = document.getElementById('strategySelect');

    // Simple Trader group — the Quantman run "BB PP ST RSI WR with SL NIFTY CE" on the ST + BB + RSI
    // engine: 3-min candles; BB(15, 3), Williams %R(14) > -30, RSI(14) > 70, SuperTrend(10, 2),
    // close above R1; buy the ≈250 current-week CE; exit on a close below SuperTrend; stop-loss 13 %
    // with TSL X 15 % / Y 10 %; 09:15-15:14, one transaction a day. Re-applied each time the strategy is picked.
    // Simple Trader strategies: 'simpler_trader' is #1; the rest each have their own engine.
    const SIMPLE_STRATS = ['simpler_trader', 'st_ema_rsi_cci', 'st_rsi_pp_bb', 'st_rsi_pp_bb_fut',
                           'st_rsi_cci_wr_pp_bb_fut', 'st_rsi_cpr_bb_sx', 'st_rsi_cpr_bb_wr_sx', 'st_all_indicators', 'st_touch_break'];

    // BANKNIFTY runs different numbers. Swept offline on 2019-04 → 2026-10 candles, priced on the 500 option
    // from the cached Breeze minutes (the page's own pricing): max drawdown ₹8.8k at 1 lot (65/pt) against
    // ₹20.4k for the previous BANKNIFTY row and ₹34.4k for the NIFTY numbers, net ₹2.87L, PF 5.6, 109 trades.
    // The 8 % stop does the most (6-13 % all sit under ₹11k here); 2024 was flat, so treat it as capital protection.
    const SIMPLER_BN = { rsi: 65, stLen: 14, stFactor: 1.5, bbLen: 20, bbMult: 3, wrLevel: -10, start: '10:30',
                         slPct: 8, tslX: 0, tslY: 0, premium: '500' };

    function applySimplerTraderPreset() {
        const isBn = ((symbolSearch && symbolSearch.value) || '').toUpperCase().includes('BANKNIFTY');
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        const on  = (id, v) => { const el = document.getElementById(id); if (el) el.checked = v; };
        set('sbrDirection', 'long');
        set('sbrHtf', 'off');
        ['sbrUseRsi', 'sbrUseBb', 'sbrUseSt', 'sbrUsePivot', 'sbrUseWr'].forEach(id => on(id, true));
        on('sbrGreen', false); on('sbrCompound', false);
        set('sbrRsi', 70); set('sbrRsiLen', 14);
        set('sbrStLen', 10); set('sbrStFactor', 2);
        set('sbrBbLen', 15); set('sbrBbMult', 3); set('sbrBbOffset', 0);
        set('sbrWrLen', 14); set('sbrWrLevel', -30);
        set('sbrSlPct', 13); set('sbrTslX', 15); set('sbrTslY', 10);
        set('sbrEntryStart', '09:15'); set('sbrEntryEnd', '15:14'); set('sbrExitCutoff', '15:14');
        set('sbrMaxTrades', 1);
        const prem = document.getElementById('sbrPremium');
        if (prem && [...prem.options].some(o => o.value === '250')) prem.value = '250';
        if (isBn) {
            set('sbrRsi', SIMPLER_BN.rsi);
            set('sbrStLen', SIMPLER_BN.stLen); set('sbrStFactor', SIMPLER_BN.stFactor);
            set('sbrBbLen', SIMPLER_BN.bbLen); set('sbrBbMult', SIMPLER_BN.bbMult);
            set('sbrWrLevel', SIMPLER_BN.wrLevel); set('sbrEntryStart', SIMPLER_BN.start);
            set('sbrSlPct', SIMPLER_BN.slPct); set('sbrTslX', SIMPLER_BN.tslX); set('sbrTslY', SIMPLER_BN.tslY);
            if (prem && [...prem.options].some(o => o.value === SIMPLER_BN.premium)) prem.value = SIMPLER_BN.premium;
        }
        const own = pfOwnSelected('st');            // a 📈 row of this strategy keeps its own numbers over the preset
        if (own) pfOwnApplySt(own);
    }

    // 📈 Highest return #1 (2026-12-10): a portfolio tab whose rows are Find Best Params rows, not copies of an entry on
    // this page, so each carries its own numbers — window.PF_OWN, read by the server off the live specs (pages._pf_own_rows).
    // Its options carry data-own = "<set id>:<row>"; ST Touch Break and ALL Indicators rows go through stbApplyRow /
    // saiApplyRow, a Simple Trader row fills that strategy's form here.
    function pfOwnSelected(kind) {
        const k = strategySelect?.selectedOptions[0]?.dataset.own;
        if (!k) return null;
        const [id, i] = k.split(':');
        const r = (((window.PF_OWN || {})[id] || {}).rows || [])[+i];
        return r && (!kind || r.kind === kind) ? r : null;
    }
    const PF_OWN_ST = {       // strategy → its form's id prefix and the fields named after the engine's arguments
        1: { p: 'sbr', ids: { rsi_level: 'Rsi', rsi_period: 'RsiLen' } },
        2: { p: 'sec', ids: { rsi_entry: 'RsiEntry', rsi_exit: 'RsiExit', rsi_period: 'RsiLen', cpr_narrow: 'CprNarrow' } },
        5: { p: 'scw', ids: { rsi_level: 'RsiLevel', rsi_period: 'RsiLen' } },
        7: { p: 'swx', sym: 'SENSEX', ids: { rsi_level: 'RsiLevel', rsi_cap: 'RsiCap', rsi_period: 'RsiLen', cpr_narrow: 'CprNarrow' } },
    };
    const PF_OWN_ST_IDS = { st_period: 'StLen', st_mult: 'StFactor', bb_period: 'BbLen', bb_mult: 'BbMult', ema_period: 'EmaLen',
        cci_period: 'CciLen', cci_level: 'CciLevel', wr_period: 'WrLen', wr_level: 'WrLevel', sl_pct: 'SlPct', tsl_x: 'TslX', tsl_y: 'TslY',
        entry_start: 'EntryStart', entry_end: 'EntryEnd', exit_cutoff: 'ExitCutoff', max_trades_per_day: 'MaxTrades' };
    const _pfOwnOn = new Set();                     // forms a 📈 row has filled
    function pfOwnOrReset(st) {                     // strategy 2 / 5 / 7 picked: the 📈 row's numbers, or the form's own again after one
        const own = pfOwnSelected('st'), p = PF_OWN_ST[st].p;
        if (own) { _pfOwnOn.add(p); pfOwnApplySt(own); return; }
        if (!_pfOwnOn.delete(p)) return;
        const r = { ...PF_OWN_ST_IDS, ...PF_OWN_ST[st].ids };
        [...Object.values(r), 'Premium'].forEach(id => { const el = document.getElementById(p + id); if (el) el.value = stbFactory(p + id); });
        const sym = PF_OWN_ST[st].sym || 'NIFTY', lot = document.getElementById('pcLotValue');
        selectedSymbol = sym;
        symbolSearch.value = sym;
        if (lot) lot.value = lotValueForSymbol(sym);
    }
    function pfOwnApplySt(r) {
        const t = r.t, f = PF_OWN_ST[r.st];
        if (!f) return;
        const el = k => document.getElementById(k);
        const set = (k, v) => { if (el(k)) el(k).value = v; };
        selectedSymbol = t.symbol;
        symbolSearch.value = t.symbol;
        set('interval', t.timeframe);
        Object.entries({ ...PF_OWN_ST_IDS, ...f.ids }).forEach(([k, id]) => { if (t[k] !== undefined) set(f.p + id, t[k]); });
        const prem = el(f.p + 'Premium');
        if (prem) {
            if (![...prem.options].some(o => o.value === String(t.premium))) prem.add(new Option(t.premium, t.premium));
            prem.value = String(t.premium);
        }
        if (el(f.p + 'PriceOptions')) el(f.p + 'PriceOptions').checked = true;
        if (el(f.p + 'Compound')) el(f.p + 'Compound').checked = false;
        set('pcLotValue', lotValueForSymbol(t.symbol));
        set('startDate', t.start);
    }

    // ST Touch Break: every symbol has its own default settings. The board's Default button keeps a row's
    // settings (and the premium / SL / TSL it was priced with) for the symbol on the page; selecting that
    // symbol again puts them back, and a symbol with none saved starts from the factory values.
    let _stbKey = null;                            // the symbol whose defaults are on the form (syncStbSymbol)
    const STB_DEFAULT_KEY = 'stbDefaultsBySymbol';
    const STB_DEFAULT_IDS = { st_period: 'stbStLen', st_mult: 'stbStFactor', modes: 'stbModes',
                              stop_mode: 'stbStopMode', min_wick_pct: 'stbMinWick', direction: 'stbDirection',
                              touch_tol_pct: 'stbTouchTol', min_body_pct: 'stbMinBody', outside_bar: 'stbOutside',
                              entry_start: 'stbEntryStart', entry_end: 'stbEntryEnd', exit_cutoff: 'stbExitCutoff',
                              max_trades_per_day: 'stbMaxTrades',
                              vwap_side: 'stbVwap', min_adx: 'stbMinAdx', target_rr: 'stbTargetRr',
                              breakeven_rr: 'stbBe', lock_to_rr: 'stbLock', trail_atr: 'stbTrail',
                              premium: 'stbPremium', sl_pct: 'stbSlPct', tsl_x: 'stbTslX', tsl_y: 'stbTslY' };
    function stbFactory(id) {                      // the value the page markup ships with
        const el = document.getElementById(id);
        if (!el) return undefined;
        if (el.tagName === 'SELECT') { const o = el.querySelector('option[selected]'); return o ? o.value : el.options[0]?.value; }
        if (el.type === 'checkbox') return el.defaultChecked;
        return el.defaultValue;
    }
    function stbAllDefaults() {
        try { return JSON.parse(localStorage.getItem(STB_DEFAULT_KEY) || '{}') || {}; } catch (e) { return {}; }
    }
    function stbSavedDefaults(sym) { return stbAllDefaults()[(sym || '').toUpperCase()] || null; }
    function stbApplyDefaults(vals) {
        Object.entries(STB_DEFAULT_IDS).forEach(([k, id]) => {
            const el = document.getElementById(id);
            if (!el || !vals || vals[k] === undefined || vals[k] === null) return;
            if (el.type === 'checkbox') el.checked = vals[k] === true || vals[k] === 'true'; else el.value = vals[k];
        });
    }
    // Put `sym`'s defaults on the form: factory values first, its symbol-specific lot / premium, then what was saved.
    function stbApplySymbol(sym, premiumBySymbol) {
        const factory = {};
        Object.entries(STB_DEFAULT_IDS).forEach(([k, id]) => { factory[k] = stbFactory(id); });
        factory.premium = premiumBySymbol[sym] || '0';                       // a stock is bought ATM
        stbApplyDefaults({ ...factory, ...(stbSavedDefaults(sym) || {}) });
        const lot = document.getElementById('pcLotValue');
        if (lot) { lot.value = lotValueForSymbol(sym); if (typeof updatePcInvestment === 'function') updatePcInvestment(); }
    }

    // The 🧲 ST Touch Break group's rows (pages._mine_live_tabs: the /algo sub-tabs — NIFTY 8-15, SENSEX 19-31,
    // BANKNIFTY 32-40 — and the rows they came from). Picking one fills the ordinary form, still editable: the row's
    // index, its premium (≈250 NIFTY, ≈500 SENSEX / BANKNIFTY), its VWAP side / breakeven / lock and the premium stop it
    // was priced with (none on the older rows), no trail. It wins over the symbol's saved default,
    // which syncStbSymbol would otherwise lay on top.
    function stbSelectedRow() {
        const own = pfOwnSelected('stb');
        if (own) return own.t;
        const n = strategySelect?.selectedOptions[0]?.dataset.stbRow;
        return n ? (window.MINE_LIVE_TABS || []).find(t => String(t.n) === n) || null : null;
    }
    function stbApplyRow(t) {
        const sym = t.symbol || 'NIFTY';
        selectedSymbol = sym;
        symbolSearch.value = sym;
        _stbKey = sym;
        stbApplyDefaults({ ...t, premium: t.premium || 250, sl_pct: t.sl_pct || 0, tsl_x: 0, tsl_y: 0 });
        const tf = document.getElementById('interval');
        if (tf) tf.value = t.timeframe;
        const start = document.getElementById('startDate');
        if (start) start.value = t.start || '2026-11-01';     // this group's start date
        const lot = document.getElementById('pcLotValue');
        if (lot) lot.value = lotValueForSymbol(sym);
    }

    // The 🌀 Hull Suite ★ group: the five rows the user ticked on the Hull Suite Find Best Params 🧩 Combined popup
    // (2026-12-05, NIFTY 2020-01-01 → 2026-12-05, ≈250, premium SL 25 %, 1 lot, option P&L net of brokerage — each re-run
    // equal to the board's trades and ₹: #11 656 · ₹2,97,136, #16 629 · ₹3,29,364, #21 575 · ₹3,11,601, #22 429 · ₹2,94,848,
    // #23 456 · ₹2,91,913). They run live on /algo → Hull Suite 1-5 (specs 16, 17, 18, 67, 68). They replaced the
    // 2026-11-26 rows #14 / #21 / #29 and their 14T / 21T / 29T exit re-tunes. Each is the hull_suite strategy, told apart
    // by data-hs-row; picking one fills the ordinary form (still editable) with that row's settings.
    const HS_ROW_COMMON = { slow_len: 300, fast_len: 20, pullback_bars: 12, rr: 0, max_risk: 0, trail_atr: 4, sl_pct: 25,
                            direction: 'both', entry_start: '09:45' };
    const HS_ROWS = [
        { ...HS_ROW_COMMON, n: 11, tab: 'NIFTY - Both - 5m - #11', timeframe: '5minute', medium_len: 100, max_wait: 5, slope_bars: 2,
          slow_slope: true, pullback_pct: 0.05, stop_mode: 'two_bar', stop_buffer: 15, breakeven_rr: 0.75, lock_to_rr: 0.25,
          entry_end: '12:30', exit_cutoff: '15:15', max_trades_per_day: 3 },
        { ...HS_ROW_COMMON, n: 16, tab: 'NIFTY - Both - 5m - #16', timeframe: '5minute', medium_len: 100, max_wait: 3, slope_bars: 2,
          slow_slope: true, pullback_pct: 0.05, stop_mode: 'two_bar', stop_buffer: 15, breakeven_rr: 1.5, lock_to_rr: 0,
          entry_end: '12:30', exit_cutoff: '14:30', max_trades_per_day: 2 },
        { ...HS_ROW_COMMON, n: 21, tab: 'NIFTY - Both - 15m - #21', timeframe: '15minute', medium_len: 50, max_wait: 5, slope_bars: 1,
          slow_slope: true, pullback_pct: 0.2, stop_mode: 'signal', stop_buffer: 10, breakeven_rr: 1, lock_to_rr: 0.5,
          entry_end: '14:30', exit_cutoff: '14:30', max_trades_per_day: 2 },
        { ...HS_ROW_COMMON, n: 22, tab: 'NIFTY - Both - 15m - #22', timeframe: '15minute', medium_len: 50, max_wait: 3, slope_bars: 1,
          slow_slope: true, pullback_pct: 0.1, stop_mode: 'signal', stop_buffer: 10, breakeven_rr: 1.5, lock_to_rr: 0.5,
          entry_end: '13:30', exit_cutoff: '14:30', max_trades_per_day: 2 },
        { ...HS_ROW_COMMON, n: 23, tab: 'NIFTY - Both - 15m - #23', timeframe: '15minute', medium_len: 50, max_wait: 5, slope_bars: 1,
          slow_slope: true, pullback_pct: 0.2, stop_mode: 'signal', stop_buffer: 10, breakeven_rr: 1.5, lock_to_rr: 0.5,
          entry_end: '13:30', exit_cutoff: '14:30', max_trades_per_day: 2 },
    ];
    const HS_ROW_IDS = { slow_len: 'hsSlow', medium_len: 'hsMedium', fast_len: 'hsFast', pullback_bars: 'hsPbBars',
        max_wait: 'hsMaxWait', rr: 'hsRr', slope_bars: 'hsSlope', slow_slope: 'hsSlowSlope', pullback_pct: 'hsPbPct',
        stop_mode: 'hsStopMode', stop_buffer: 'hsStopBuf', max_risk: 'hsMaxRisk', breakeven_rr: 'hsBe', lock_to_rr: 'hsLock', trail_atr: 'hsTrail', sl_pct: 'hsSlPct',
        prem_be_pct: 'hsPremBe', prem_lock_pct: 'hsPremLock', prev_range: 'hsPrevRange', today_range: 'hsTodayRange', vix_rise: 'hsVixRise',
        direction: 'hsDirection', entry_start: 'hsEntryStart', entry_end: 'hsEntryEnd', exit_cutoff: 'hsExitCutoff',
        max_trades_per_day: 'hsMaxTrades' };
    function hsSelectedRow() {
        const own = pfOwnSelected('hs');
        if (own) return own.t;
        const n = strategySelect?.selectedOptions[0]?.dataset.hsRow;
        return n ? HS_ROWS.find(t => String(t.n) === n) || null : null;
    }
    function hsApplyRow(t) {
        Object.entries(HS_ROW_IDS).forEach(([k, id]) => {
            const el = document.getElementById(id);
            if (!el) return;
            if (el.type === 'checkbox') el.checked = !!t[k]; else el.value = t[k] ?? 0;   // a row without lock / trail = off
        });
        const set = (id, v) => { const el = document.getElementById(id); if (!el) return;
                                 if (el.type === 'checkbox') el.checked = v; else el.value = v; };
        if (t.symbol) {                              // a 📈 row carries its own index
            selectedSymbol = t.symbol; symbolSearch.value = t.symbol;
            set('pcLotValue', lotValueForSymbol(t.symbol)); set('startDate', t.start);
            _pfOwnOn.add('hs');
        }
        set('hsPriceOptions', true); set('hsPremium', String(t.premium || 250)); set('hsCompound', false);
        set('hsCapital', 25000); set('hsPerLot', 25000);
        const tf = document.getElementById('interval');
        if (tf) tf.value = t.timeframe;
    }

    // The 🎓 ALL Indicators ★ group: the intraday rows the user ticked on the ALL Indicators Find Best Params board
    // (2026-12-06, NIFTY 2020-01-01 → 2026-12-06, ≈250 CE, premium SL 15 % + trail 15 / 10, 1 lot — each re-run equal to
    // the board's trades and ₹ to the rupee). They run live on /algo → ALL Indicators 1-4 (specs 70-73). The 1-hour /
    // 1-day (positional) rows and timeframes were removed on 2026-12-07 at the user's ask. Each is the st_all_indicators
    // strategy, told apart by data-sai-row; picking one fills the form (still editable). `gates` is the board's label;
    // CPR off = narrow 0. Board: trades · net ₹.
    const SAI_ROWS = [
        { n: 'm1', tab: 'NIFTY - Buy - 1m - #1', timeframe: 'minute', gates: 'ST+RSI+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 1.5,
          bb_period: 20, bb_mult: 3, rsi_level: 70, wr_level: -30, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '13:00', max_trades_per_day: 5, exit_cutoff: '15:14', board: '206 · ₹82,655' },
        { n: 'm2', tab: 'NIFTY - Buy - 1m - #2', timeframe: 'minute', gates: 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', st_period: 7, st_mult: 1.5,
          bb_period: 20, bb_mult: 3, rsi_level: 70, wr_level: -30, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', board: '297 · ₹1,20,303' },
        { n: 't1', tab: 'NIFTY - Buy - 3m - #1', timeframe: '3minute', gates: 'ST+BB+%R+PP+CPR', st_period: 7, st_mult: 2,
          bb_period: 15, bb_mult: 3, wr_level: -40, cpr_narrow: 0.2, stop_mode: 'touch',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', board: '251 · ₹2,17,022' },
        { n: 't3', tab: 'NIFTY - Buy - 3m - #3', timeframe: '3minute', gates: 'ST+BB+%R+PP+CPR', st_period: 7, st_mult: 2,
          bb_period: 15, bb_mult: 3, wr_level: -40, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', board: '248 · ₹2,08,043' },
        // The 2026-12-07 board (after the board was priced as BACKTEST and each row's premium stop fitted on the option):
        // the 15 rows the user ticked — 1m #1-#5, 3m #1-#6, 5m #1, 15m #1 #4 #5. 1m #1 / #2 are m1 / m2 above (same rule
        // and stop), so 13 are new. Backtest only (no /algo tab): `backtestOnly`. Each carries its own SL / TSL.
        { n: 'm3', tab: 'NIFTY - Buy - 1m - #3', timeframe: 'minute', gates: 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', st_period: 7, st_mult: 1.5,
          bb_period: 20, bb_mult: 3, rsi_level: 70, wr_level: -30, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 3, exit_cutoff: '15:14', board: '296 · ₹1,20,179', backtestOnly: true },
        { n: 'm4', tab: 'NIFTY - Buy - 1m - #4', timeframe: 'minute', gates: 'ST+RSI+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 1.5,
          bb_period: 20, bb_mult: 3, rsi_level: 70, wr_level: -30, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', board: '298 · ₹1,19,446', backtestOnly: true },
        { n: 'm5', tab: 'NIFTY - Buy - 1m - #5', timeframe: 'minute', gates: 'ST+RSI+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 1.5,
          bb_period: 20, bb_mult: 3, rsi_level: 70, wr_level: -30, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 3, exit_cutoff: '15:14', board: '297 · ₹1,19,322', backtestOnly: true },
        { n: 'c1', tab: 'NIFTY - Buy - 3m - #1 · SL 12', timeframe: '3minute', gates: 'ST+BB+%R+PP+CPR', st_period: 7, st_mult: 2,
          wr_level: -30, stop_mode: 'close', bb_period: 15, bb_mult: 3, cpr_narrow: 0.2, entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5, board: '242 · ₹2,04,895', backtestOnly: true },
        { n: 'c2', tab: 'NIFTY - Buy - 3m - #2 · SL 12', timeframe: '3minute', gates: 'ST+BB+%R+PP+CPR', st_period: 7, st_mult: 2,
          wr_level: -40, stop_mode: 'close', bb_period: 15, bb_mult: 3, cpr_narrow: 0.2, entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5, board: '248 · ₹2,07,517', backtestOnly: true },
        { n: 'c3', tab: 'NIFTY - Buy - 3m - #3 · SL 12', timeframe: '3minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 2,
          wr_level: -40, cci_level: 150, stop_mode: 'close', bb_period: 15, bb_mult: 3, cpr_narrow: 0.2, entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5, board: '245 · ₹2,06,256', backtestOnly: true },
        { n: 'c4', tab: 'NIFTY - Buy - 3m - #4 · SL 12', timeframe: '3minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 2,
          wr_level: -30, cci_level: 150, stop_mode: 'close', bb_period: 15, bb_mult: 3, cpr_narrow: 0.2, entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5, board: '239 · ₹2,03,634', backtestOnly: true },
        { n: 'c5', tab: 'NIFTY - Buy - 3m - #5 · SL 12', timeframe: '3minute', gates: 'ST+BB+%R+PP+CPR', st_period: 7, st_mult: 2,
          wr_level: -40, stop_mode: 'touch', bb_period: 15, bb_mult: 3, cpr_narrow: 0.2, entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5, board: '251 · ₹1,88,301', backtestOnly: true },
        { n: 'c6', tab: 'NIFTY - Buy - 3m - #6 · SL 12', timeframe: '3minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 2,
          wr_level: -40, cci_level: 150, stop_mode: 'touch', bb_period: 15, bb_mult: 3, cpr_narrow: 0.2, entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5, board: '248 · ₹1,81,278', backtestOnly: true },
        { n: 'f1', tab: 'NIFTY - Buy - 5m - #1 · SL 12', timeframe: '5minute', gates: 'ST+%R+EMA+PP+CPR', st_period: 14, st_mult: 2.5,
          wr_level: -20, cpr_narrow: 0.2, stop_mode: 'close', entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5,
          exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5, board: '712 · ₹2,99,290', backtestOnly: true },
        { n: 'q1', tab: 'NIFTY - Buy - 15m - #1 · SL 10', timeframe: '15minute', gates: 'ST+RSI+%R+CCI+PP', st_period: 7, st_mult: 2,
          rsi_level: 55, wr_level: -20, cci_level: 100, cpr_narrow: 0, stop_mode: 'touch', entry_start: '10:30', entry_end: '15:14',
          max_trades_per_day: 2, exit_cutoff: '15:00', sl_pct: 10, tsl_x: 10, tsl_y: 5, board: '697 · ₹2,36,337', backtestOnly: true },
        { n: 'q4', tab: 'NIFTY - Buy - 15m - #4 · SL 10', timeframe: '15minute', gates: 'ST+RSI+%R+CCI+PP', st_period: 7, st_mult: 2,
          rsi_level: 55, wr_level: -20, cci_level: 100, cpr_narrow: 0, stop_mode: 'touch', entry_start: '10:30', entry_end: '15:14',
          max_trades_per_day: 1, exit_cutoff: '15:00', sl_pct: 10, tsl_x: 10, tsl_y: 5, board: '580 · ₹2,02,124', backtestOnly: true },
        { n: 'q5', tab: 'NIFTY - Buy - 15m - #5 · SL 15', timeframe: '15minute', gates: 'ST+RSI+%R+CCI+PP', st_period: 10, st_mult: 2,
          rsi_level: 55, wr_level: -20, cci_level: 0, cpr_narrow: 0, stop_mode: 'touch', entry_start: '10:30', entry_end: '15:14',
          max_trades_per_day: 3, exit_cutoff: '15:00', sl_pct: 15, tsl_x: 10, tsl_y: 5, board: '749 · ₹2,21,574', backtestOnly: true },
        // A BANKNIFTY board (2026-12-07 evening, 2020-01-01 → 2026-12-07, ≈500 monthly, lot 30 — the 18:01 Find Best Params):
        // the 14 rows the user ticked — 1m #1-#5, 2m #1 #3, 3m #1-#5 and its ★ Default, 15m #1. `symbol` / `premium` / `lot`
        // set the form's symbol, Option Premium and Lot Value (a row without them is NIFTY ≈250, lot 65).
        { n: 'b1', tab: 'BANKNIFTY - Buy - 1m - #1', symbol: 'BANKNIFTY', premium: 500, timeframe: 'minute', gates: 'ST+BB+EMA+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 3.5, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 2, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '159 · ₹82,961', backtestOnly: true },
        { n: 'b2', tab: 'BANKNIFTY - Buy - 1m - #2', symbol: 'BANKNIFTY', premium: 500, timeframe: 'minute', gates: 'ST+BB+EMA+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 3.5, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '161 · ₹82,246', backtestOnly: true },
        { n: 'b3', tab: 'BANKNIFTY - Buy - 1m - #3', symbol: 'BANKNIFTY', premium: 500, timeframe: 'minute', gates: 'ST+BB+EMA+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 3.5, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '14:30', max_trades_per_day: 2, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '150 · ₹81,729', backtestOnly: true },
        { n: 'b4', tab: 'BANKNIFTY - Buy - 1m - #4', symbol: 'BANKNIFTY', premium: 500, timeframe: 'minute', gates: 'ST+BB+EMA+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 3.5, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 2, exit_cutoff: '15:00', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '153 · ₹81,267', backtestOnly: true },
        { n: 'b5', tab: 'BANKNIFTY - Buy - 1m - #5', symbol: 'BANKNIFTY', premium: 500, timeframe: 'minute', gates: 'ST+BB+EMA+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 3.5, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '14:30', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '151 · ₹80,993', backtestOnly: true },
        { n: 'd1', tab: 'BANKNIFTY - Buy - 2m - #1', symbol: 'BANKNIFTY', premium: 500, timeframe: '2minute', gates: 'ST+RSI+BB+CCI+PP', st_period: 7, st_mult: 2, bb_period: 15, bb_mult: 2.5, rsi_level: 70, cci_level: 150, cpr_narrow: 0, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '513 · ₹3,39,701', backtestOnly: true },
        { n: 'd3', tab: 'BANKNIFTY - Buy - 2m - #3', symbol: 'BANKNIFTY', premium: 500, timeframe: '2minute', gates: 'ST+RSI+BB+CCI+PP', st_period: 7, st_mult: 1.5, bb_period: 15, bb_mult: 2.5, rsi_level: 70, cci_level: 150, cpr_narrow: 0, stop_mode: 'close',
          entry_start: '10:00', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '335 · ₹2,10,442', backtestOnly: true },
        { n: 'e1', tab: 'BANKNIFTY - Buy - 3m - #1', symbol: 'BANKNIFTY', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+PP', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 2.5, rsi_level: 70, cpr_narrow: 0, stop_mode: 'touch',
          entry_start: '09:30', entry_end: '14:30', max_trades_per_day: 5, exit_cutoff: '15:00', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '281 · ₹2,41,636', backtestOnly: true },
        { n: 'e2', tab: 'BANKNIFTY - Buy - 3m - #2', symbol: 'BANKNIFTY', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+PP', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 2.5, rsi_level: 70, cpr_narrow: 0, stop_mode: 'touch',
          entry_start: '10:00', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:00', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '294 · ₹2,59,545', backtestOnly: true },
        { n: 'e3', tab: 'BANKNIFTY - Buy - 3m - #3', symbol: 'BANKNIFTY', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+PP', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 2.5, rsi_level: 70, cpr_narrow: 0, stop_mode: 'touch',
          entry_start: '10:00', entry_end: '15:14', max_trades_per_day: 2, exit_cutoff: '15:00', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '288 · ₹2,56,146', backtestOnly: true },
        { n: 'e4', tab: 'BANKNIFTY - Buy - 3m - #4', symbol: 'BANKNIFTY', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+PP', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 2.5, rsi_level: 70, cpr_narrow: 0, stop_mode: 'touch',
          entry_start: '10:00', entry_end: '14:30', max_trades_per_day: 5, exit_cutoff: '15:00', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '264 · ₹2,45,896', backtestOnly: true },
        { n: 'e5', tab: 'BANKNIFTY - Buy - 3m - #5', symbol: 'BANKNIFTY', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+PP', st_period: 7, st_mult: 1.5, bb_period: 20, bb_mult: 2.5, rsi_level: 70, cpr_narrow: 0, stop_mode: 'touch',
          entry_start: '10:30', entry_end: '14:30', max_trades_per_day: 5, exit_cutoff: '15:00', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '252 · ₹2,29,582', backtestOnly: true },
        { n: 'es', tab: 'BANKNIFTY - Buy - 3m - ★ Default', symbol: 'BANKNIFTY', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', st_period: 10, st_mult: 2, bb_period: 20, bb_mult: 2, rsi_level: 60, wr_level: -30, cci_level: 100, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '585 · ₹2,67,449', backtestOnly: true },
        { n: 'g1', tab: 'BANKNIFTY - Buy - 15m - #1', symbol: 'BANKNIFTY', premium: 500, timeframe: '15minute', gates: 'ST+RSI+CCI+EMA+CPR', st_period: 7, st_mult: 1.5, rsi_level: 65, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 1, exit_cutoff: '15:00', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '306 · ₹2,39,582', backtestOnly: true },
        // A SENSEX board (2026-12-07 night, ≈500 weekly, lot 20): the 16 rows the user ticked — 1m #1-#6, 2m #1 #3 #5,
        // 3m #1 #3 #6 and its ★ Default, 5m #1 #3 #5.
        { n: 's1', tab: 'SENSEX - Buy - 1m - #1', symbol: 'SENSEX', premium: 500, timeframe: 'minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 14, st_mult: 1.5, bb_period: 15, bb_mult: 3.5, wr_level: -30, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '46 · ₹27,815', backtestOnly: true },
        { n: 's2', tab: 'SENSEX - Buy - 1m - #2', symbol: 'SENSEX', premium: 500, timeframe: 'minute', gates: 'ST+BB+PP+CPR', st_period: 7, st_mult: 2.5, bb_period: 20, bb_mult: 3.5, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 15, tsl_x: 10, tsl_y: 5,
          board: '77 · ₹59,073', backtestOnly: true },
        { n: 's3', tab: 'SENSEX - Buy - 1m - #3', symbol: 'SENSEX', premium: 500, timeframe: 'minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 2.5, bb_period: 20, bb_mult: 3.5, wr_level: -40, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'touch',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 15, tsl_x: 10, tsl_y: 5,
          board: '73 · ₹48,212', backtestOnly: true },
        { n: 's4', tab: 'SENSEX - Buy - 1m - #4', symbol: 'SENSEX', premium: 500, timeframe: 'minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 2.5, bb_period: 20, bb_mult: 3.5, wr_level: -40, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'touch',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 2, exit_cutoff: '15:14', sl_pct: 15, tsl_x: 10, tsl_y: 5,
          board: '72 · ₹47,393', backtestOnly: true },
        { n: 's5', tab: 'SENSEX - Buy - 1m - #5', symbol: 'SENSEX', premium: 500, timeframe: 'minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 10, st_mult: 2, bb_period: 20, bb_mult: 3.5, wr_level: -20, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '54 · ₹32,118', backtestOnly: true },
        { n: 's6', tab: 'SENSEX - Buy - 1m - #6', symbol: 'SENSEX', premium: 500, timeframe: 'minute', gates: 'ST+BB+%R+CCI+PP+CPR', st_period: 10, st_mult: 3, bb_period: 20, bb_mult: 3.5, wr_level: -30, cci_level: 0, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '68 · ₹44,189', backtestOnly: true },
        { n: 'w1', tab: 'SENSEX - Buy - 2m - #1', symbol: 'SENSEX', premium: 500, timeframe: '2minute', gates: 'ST+RSI+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 15, bb_mult: 3, rsi_level: 65, wr_level: -30, cci_level: 150, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 2, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '68 · ₹47,527', backtestOnly: true },
        { n: 'w3', tab: 'SENSEX - Buy - 2m - #3', symbol: 'SENSEX', premium: 500, timeframe: '2minute', gates: 'ST+RSI+BB+%R+CCI+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 15, bb_mult: 3, rsi_level: 65, wr_level: -30, cci_level: 100, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 2, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '69 · ₹46,993', backtestOnly: true },
        { n: 'w5', tab: 'SENSEX - Buy - 2m - #5', symbol: 'SENSEX', premium: 500, timeframe: '2minute', gates: 'ST+RSI+BB+%R+PP+CPR', st_period: 7, st_mult: 1.5, bb_period: 15, bb_mult: 3, rsi_level: 65, wr_level: -30, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 2, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '70 · ₹46,720', backtestOnly: true },
        { n: 'u1', tab: 'SENSEX - Buy - 3m - #1', symbol: 'SENSEX', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', st_period: 14, st_mult: 2, bb_period: 15, bb_mult: 3, rsi_level: 65, wr_level: -30, cci_level: 150, cpr_narrow: 0.2, stop_mode: 'touch',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '64 · ₹63,623', backtestOnly: true },
        { n: 'u3', tab: 'SENSEX - Buy - 3m - #3', symbol: 'SENSEX', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', st_period: 14, st_mult: 2, bb_period: 15, bb_mult: 3, rsi_level: 65, wr_level: -40, cci_level: 150, cpr_narrow: 0.2, stop_mode: 'touch',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '71 · ₹66,443', backtestOnly: true },
        { n: 'u6', tab: 'SENSEX - Buy - 3m - #6', symbol: 'SENSEX', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', st_period: 14, st_mult: 2, bb_period: 15, bb_mult: 3, rsi_level: 65, wr_level: -40, cci_level: 150, cpr_narrow: 0.2, stop_mode: 'touch',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 1, exit_cutoff: '15:14', sl_pct: 12, tsl_x: 10, tsl_y: 5,
          board: '66 · ₹56,049', backtestOnly: true },
        { n: 'us', tab: 'SENSEX - Buy - 3m - ★ Default', symbol: 'SENSEX', premium: 500, timeframe: '3minute', gates: 'ST+RSI+BB+%R+CCI+EMA+PP+CPR', st_period: 10, st_mult: 2, bb_period: 20, bb_mult: 2, rsi_level: 60, wr_level: -30, cci_level: 100, cpr_narrow: 0.2, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 15, tsl_x: 15, tsl_y: 10,
          board: '295 · ₹38,277', backtestOnly: true },
        { n: 'v1', tab: 'SENSEX - Buy - 5m - #1', symbol: 'SENSEX', premium: 500, timeframe: '5minute', gates: 'ST+BB+%R+CCI+EMA+PP', st_period: 14, st_mult: 1.5, bb_period: 20, bb_mult: 3, wr_level: -30, cci_level: 150, cpr_narrow: 0, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '114 · ₹56,884', backtestOnly: true },
        { n: 'v3', tab: 'SENSEX - Buy - 5m - #3', symbol: 'SENSEX', premium: 500, timeframe: '5minute', gates: 'ST+BB+%R+CCI+EMA+PP', st_period: 10, st_mult: 1.5, bb_period: 20, bb_mult: 3, wr_level: -30, cci_level: 150, cpr_narrow: 0, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '114 · ₹55,922', backtestOnly: true },
        { n: 'v5', tab: 'SENSEX - Buy - 5m - #5', symbol: 'SENSEX', premium: 500, timeframe: '5minute', gates: 'ST+BB+%R+CCI+EMA+PP', st_period: 10, st_mult: 2, bb_period: 20, bb_mult: 3, wr_level: -20, cci_level: 150, cpr_narrow: 0, stop_mode: 'close',
          entry_start: '09:15', entry_end: '15:14', max_trades_per_day: 5, exit_cutoff: '15:14', sl_pct: 10, tsl_x: 10, tsl_y: 5,
          board: '103 · ₹61,400', backtestOnly: true },
    ];
    const SAI_GATE = { st: 'ST', rsi: 'RSI', bb: 'BB', wr: '%R', cci: 'CCI', ema: 'EMA', pivot: 'PP' };
    const SAI_ROW_IDS = { st_period: 'saiStLen', st_mult: 'saiStFactor', bb_period: 'saiBbLen', bb_mult: 'saiBbMult',
        rsi_level: 'saiRsiLevel', wr_level: 'saiWrLevel', cci_level: 'saiCciLevel', cpr_narrow: 'saiCprNarrow',
        stop_mode: 'saiStopMode', entry_start: 'saiEntryStart', entry_end: 'saiEntryEnd', exit_cutoff: 'saiExitCutoff',
        max_trades_per_day: 'saiMaxTrades' };
    // The page's own numbers for what a row does not set (its gate is off).
    const SAI_ROW_DEFAULTS = { st_period: 10, st_mult: 2, bb_period: 20, bb_mult: 2, rsi_level: 60, wr_level: -30, cci_level: 100,
        cpr_narrow: 0.2, stop_mode: 'close', entry_start: '09:15', entry_end: '15:14', exit_cutoff: '15:14', max_trades_per_day: 5 };
    function saiSelectedRow() {
        const own = pfOwnSelected('sai') || pfOwnSelected('stf');
        if (own) return own.t;
        const n = strategySelect?.selectedOptions[0]?.dataset.saiRow;
        return n ? SAI_ROWS.find(t => String(t.n) === n) || null : null;
    }
    function saiApplyRow(t) {
        const set = (id, v) => { const el = document.getElementById(id); if (!el) return;
                                 if (el.type === 'checkbox') el.checked = !!v; else el.value = v; };
        const tf = document.getElementById('interval');
        if (tf) tf.value = t.timeframe;
        Object.entries(SAI_ROW_IDS).forEach(([k, id]) => set(id, t[k] ?? SAI_ROW_DEFAULTS[k]));
        const on = t.gates.split('+');
        Object.entries(SAI_GATE).forEach(([g, label]) => set('saiUse' + g[0].toUpperCase() + g.slice(1), on.includes(label)));
        if (!on.includes('CPR')) set('saiCprNarrow', 0);           // CPR off = narrow 0, as the board ran it
        set('saiRsiLen', 14); set('saiWrLen', 14); set('saiCciLen', 20); set('saiEmaLen', 200); set('saiRsiCap', 85);
        // the row's index: NIFTY ≈250 / lot 65 unless it names another (the BANKNIFTY rows: ≈500, lot 30)
        selectedSymbol = t.symbol || 'NIFTY';
        if (symbolSearch) symbolSearch.value = selectedSymbol;
        set('pcLotValue', lotValueForSymbol(selectedSymbol));
        set('saiPriceOptions', true); set('saiPremium', String(t.premium || 250));
        set('saiSlPct', t.sl_pct ?? 15); set('saiTslX', t.tsl_x ?? 15); set('saiTslY', t.tsl_y ?? 10);   // the row's own stop
        set('saiCompound', false);
        set('startDate', '2020-01-01');
    }
    window.BT_SAI_ROWS = SAI_ROWS;

    // ⛏️ Mine → 🎓 Simple Trader: the boxes ALL Indicators does not have (Backtest/simple_trader_full_engine.py).
    // window.ST_FULL is the server saying it reads them; without it they stay hidden and are not sent.
    const ST_FULL_IDS = { direction: 'saiDirection', exit_on: 'saiExitOn', rsi_exit: 'saiRsiExit', pivots: 'saiPivots',
        htf: 'saiHtf', bb_offset: 'saiBbOffset', require_green: 'saiGreen', use_future: 'saiFuture',
        avg5: 'saiAvg5', prem_be_pct: 'saiPremBe', prem_lock_pct: 'saiPremLock',
        stop_after_win: 'saiStopWin', max_prev_range: 'saiMaxPrev', min_ema_atr: 'saiMinEma' };
    // Those from avg5 on came later (2026-12-31): hidden and not sent until the server reads them (window.ST_FULL 2, 3).
    const ST_FULL2 = { avg5: 'off', prem_be_pct: 0, prem_lock_pct: 0 }, ST_FULL3 = { stop_after_win: false, max_prev_range: 0, min_ema_atr: 0 };
    const stFull2 = () => window.ST_FULL >= 2, stFull3 = () => window.ST_FULL >= 3;
    // What the form opens with (once a page load): both sides, a PE only under the 5-day average, the profit lock,
    // and the three rules that skip weaker trades.
    let stFullOpened = false;
    function stFullOpen() {
        document.querySelectorAll('[data-st-full2]').forEach(el => { el.style.display = stFull2() ? '' : 'none'; });
        document.querySelectorAll('[data-st-full3]').forEach(el => { el.style.display = stFull3() ? '' : 'none'; });
        if (stFullOpened || !stFull2()) return;
        stFullOpened = true;
        const start = { saiDirection: 'both', saiAvg5: 'pe', saiPremBe: 8, saiPremLock: 1, ...(stFull3() ? { saiStopWin: true, saiMaxPrev: 1.3, saiMinEma: 1.75 } : {}) };
        Object.entries(start).forEach(([id, v]) => { const el = document.getElementById(id); if (el) { if (v === true) el.checked = true; else el.value = v; } });
    }
    // ⛏️ Mine → 🎓 Simple Trader itself, or one of the 🎓 group's rows (they are its Find Best Params rows).
    const stFullOn = () => !!(window.ST_FULL && (strategySelect?.selectedOptions[0]?.dataset.stOne || pfOwnSelected('stf')));
    function stFullPayload() {
        if (!stFullOn()) return {};
        // Find Best Params counts this ₹ on every trade: the Slippage box of the Combined popups. BACKTEST does not read it.
        const out = { full: true, slippage: window.BtSlip ? window.BtSlip() : 0 };
        Object.entries(ST_FULL_IDS).forEach(([k, id]) => {
            const el = document.getElementById(id);
            if (!el || (k in ST_FULL2 && !stFull2()) || (k in ST_FULL3 && !stFull3())) return;
            out[k] = el.type === 'checkbox' ? el.checked : el.type === 'number' ? (parseFloat(el.value) || 0) : el.value;
        });
        return out;
    }
    function stFullApply(r) {
        r = { ...ST_FULL2, ...ST_FULL3, ...r };      // a row from before these boxes had them off
        Object.entries(ST_FULL_IDS).forEach(([k, id]) => {
            const el = document.getElementById(id);
            if (!el || r[k] === undefined) return;
            if (el.type === 'checkbox') el.checked = !!r[k]; else el.value = r[k];
        });
        stFullNote();
    }
    // What a row or a run has set beyond ALL Indicators, in words.
    function stFullText(r) {
        if (!r.full) return '';
        return [{ short: 'Buy PE', both: 'CE + PE' }[r.direction] || 'Buy CE',
            r.avg5 === 'pe' ? 'PE under 5-day average' : r.avg5 === 'both' ? '5-day average side' : '',
            r.prem_be_pct ? `lock +${r.prem_lock_pct}% at +${r.prem_be_pct}%` : '',
            r.stop_after_win ? 'stop after a win' : '', r.max_prev_range ? `not after a day over ${r.max_prev_range}× range` : '',
            r.min_ema_atr ? `${r.min_ema_atr} ATR from EMA 20` : '',
            r.exit_on === 'rsi' ? `exit RSI ${r.rsi_exit}` : r.exit_on === 'both' ? `exit SuperTrend or RSI ${r.rsi_exit}` : '',
            r.pivots === 'demark' ? 'Demark' : '', r.htf && r.htf !== 'off' ? `${r.htf} trend` : '',
            r.bb_offset ? `BB offset ${r.bb_offset}` : '', r.require_green ? 'green candle' : '',
            r.use_future ? 'NIFTY future' : ''].filter(Boolean).join(', ');
    }
    // The boxes are written for a CE; say what a PE is asked for.
    function stFullNote() {
        const el = document.getElementById('saiMirrorNote');
        if (!el) return;
        const n = (id) => parseFloat(document.getElementById(id)?.value) || 0;
        const on = (k) => document.getElementById('saiUse' + k)?.checked;
        const below = [on('St') && 'SuperTrend', on('Ema') && 'the EMA', on('Bb') && 'the lower band', on('Pivot') && 'S1'].filter(Boolean);
        const asks = [on('Rsi') && `RSI ${100 - n('saiRsiCap')} to ${100 - n('saiRsiLevel')}`, on('Cci') && `CCI below ${-n('saiCciLevel')}`,
            on('Wr') && `%R below ${-100 - n('saiWrLevel')}`, below.length && `a close below ${below.join(', ')}`].filter(Boolean);
        el.textContent = document.getElementById('saiDirection')?.value === 'long' || !asks.length ? '' : `A PE needs the mirror: ${asks.join('; ')}.`;
    }
    document.getElementById('stSaiParamsRow')?.addEventListener('input', stFullNote);

    // The 🟢 3 SuperTrend ★ group: seven rows the user ticked on the 3 SuperTrend Touch Find Best Params 🧩 Combined popup
    // (2026-12-02, SENSEX 2020-01-01 → 2026-12-02, intraday, option P&L net of brokerage, 1 lot). All seven are the board's
    // 5-minute rows (each re-run equal to the board's trades and ₹). Each is the triple_st strategy, told apart by
    // data-tst-row; picking one fills the ordinary form (still editable). They run live on /algo → 3 SuperTrend (SENSEX specs 54-60, NIFTY 61).
    const TST_ROWS = [
        { n: 2,  tab: 'SENSEX - Both - 5m - #2',  direction: 'both', tol_pct: 0.1, min_wick_pct: 0,  color: 'match', confirm_days: 1, break_days: 1, buffer_pct: 0.02, rr: 'none' },
        { n: 21, tab: 'SENSEX - Both - 5m - #21', direction: 'both', tol_pct: 0,   min_wick_pct: 0,  color: 'match', confirm_days: 0, break_days: 2, buffer_pct: 0.05, rr: 3 },
        { n: 24, tab: 'SENSEX - Both - 5m - #24', direction: 'both', tol_pct: 0,   min_wick_pct: 40, color: 'any',   confirm_days: 0, break_days: 2, buffer_pct: 0.05, rr: 3 },
        { n: 31, tab: 'SENSEX - Sell - 5m - #31', direction: 'sell', tol_pct: 0,   min_wick_pct: 0,  color: 'match', confirm_days: 0, break_days: 2, buffer_pct: 0,    rr: 'none' },
        { n: 34, tab: 'SENSEX - Sell - 5m - #34', direction: 'sell', tol_pct: 0,   min_wick_pct: 0,  color: 'match', confirm_days: 0, break_days: 1, buffer_pct: 0,    rr: 'none' },
        { n: 37, tab: 'SENSEX - Sell - 5m - #37', direction: 'sell', tol_pct: 0,   min_wick_pct: 0,  color: 'match', confirm_days: 0, break_days: 2, buffer_pct: 0.05, rr: 3 },
        { n: 40, tab: 'SENSEX - Sell - 5m - #40', direction: 'sell', tol_pct: 0,   min_wick_pct: 0,  color: 'match', confirm_days: 0, break_days: 1, buffer_pct: 0,    rr: 3 },
        // 2026-12-03, the NIFTY board (2020-01-01 → 2026-12-03, ≈250): row #2, 3-minute with VWAP side + ADX > 20 on —
        // re-run equal to its 1,855 trades (2,980 with the filters off). Live: /algo 3 SuperTrend → NIFTY 1 (spec 61).
        // `n` is the option's id (SENSEX has a #2 too); `symbol` / `timeframe` / the filters default to SENSEX 5m, off.
        { n: 'N2', tab: 'NIFTY - Both - 3m - #2', symbol: 'NIFTY', timeframe: '3minute', vwap_side: true, min_adx: 20,
          direction: 'both', tol_pct: 0.1, min_wick_pct: 0, color: 'match', confirm_days: 0, break_days: 2, buffer_pct: 0.02, rr: 3 },
        // 2026-12-04, the BANKNIFTY board (2020-01-01 → 2026-12-04, ≈500 monthly, VWAP side + ADX > 20, square-off 14:15):
        // the five ticked rows — all 3-minute (re-run with direction sell against the board's trade counts). Live: /algo
        // 3 SuperTrend → BANKNIFTY 1-5 (specs 62-66). `square_off` defaults to 15:15 (every earlier row).
        { n: 'B12', tab: 'BANKNIFTY - Both - 3m - #12', symbol: 'BANKNIFTY', timeframe: '3minute', vwap_side: true, min_adx: 20, square_off: '14:15',
          direction: 'both', tol_pct: 0.1, min_wick_pct: 0,  color: 'match', confirm_days: 2, break_days: 1, buffer_pct: 0.02, rr: 3 },
        { n: 'B25', tab: 'BANKNIFTY - Sell - 3m - #25', symbol: 'BANKNIFTY', timeframe: '3minute', vwap_side: true, min_adx: 20, square_off: '14:15',
          direction: 'sell', tol_pct: 0.1, min_wick_pct: 40, color: 'any',   confirm_days: 2, break_days: 1, buffer_pct: 0.05, rr: 3 },
        { n: 'B26', tab: 'BANKNIFTY - Sell - 3m - #26', symbol: 'BANKNIFTY', timeframe: '3minute', vwap_side: true, min_adx: 20, square_off: '14:15',
          direction: 'sell', tol_pct: 0.1, min_wick_pct: 40, color: 'any',   confirm_days: 1, break_days: 1, buffer_pct: 0.05, rr: 3 },
        { n: 'B27', tab: 'BANKNIFTY - Sell - 3m - #27', symbol: 'BANKNIFTY', timeframe: '3minute', vwap_side: true, min_adx: 20, square_off: '14:15',
          direction: 'sell', tol_pct: 0.1, min_wick_pct: 25, color: 'any',   confirm_days: 1, break_days: 1, buffer_pct: 0.05, rr: 3 },
        { n: 'B29', tab: 'BANKNIFTY - Sell - 3m - #29', symbol: 'BANKNIFTY', timeframe: '3minute', vwap_side: true, min_adx: 20, square_off: '14:15',
          direction: 'sell', tol_pct: 0.1, min_wick_pct: 40, color: 'any',   confirm_days: 2, break_days: 1, buffer_pct: 0.05, rr: 2 },
    ];
    // Each index numbers its own rows, as /algo's 3 SuperTrend sub-tabs do (SENSEX 1-7, NIFTY 1, BANKNIFTY 1-5).
    const tstSerial = t => TST_ROWS.filter(r => (r.symbol || 'SENSEX') === (t.symbol || 'SENSEX')).indexOf(t) + 1;
    // The 🧩 Combined popups (backtest_combined.js) build their chips from these, so a new row joins them by itself.
    window.BT_HS_ROWS = HS_ROWS;
    window.BT_TST_ROWS = TST_ROWS;
    function tstSelectedRow() {
        const n = strategySelect?.selectedOptions[0]?.dataset.tstRow;
        return n ? TST_ROWS.find(t => String(t.n) === n) || null : null;
    }
    function tstApplyRow(t) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        set('tstTimeframe', t.timeframe || '5minute');
        applyTstTimeframe(false);
        selectedSymbol = t.symbol || 'SENSEX';
        symbolSearch.value = selectedSymbol;
        set('tstDirection', t.direction);
        set('tstTol', String(t.tol_pct));
        set('tstWick', String(t.min_wick_pct));
        set('tstGap', 'skip');
        set('tstBuffer', String(t.buffer_pct));
        set('tstBreakDays', String(t.break_days));
        set('tstColor', t.color);
        set('tstConfirm', String(t.confirm_days));
        set('tstRr', String(t.rr));
        set('tstVwap', String(!!t.vwap_side));    // the row's trend filters (the SENSEX rows were priced without them)
        set('tstMinAdx', String(t.min_adx || 0));
        set('tstSquareOff', t.square_off || '15:15');   // the row's square-off, as priced and run live (BANKNIFTY 14:15)
        set('tstLots', '1');
        set('startDate', '2020-01-01');           // the board's range
        const end = document.getElementById('endDate');
        if (end) end.value = localToday();
    }

    // The strategies that show the Order Delay box (window.BtDelay): their options are priced on candle closes. 3 SuperTrend: intraday only.
    const ORDER_DELAY = new Set(['simpler_trader', 'st_ema_rsi_cci', 'st_rsi_pp_bb', 'st_rsi_pp_bb_fut', 'st_rsi_cci_wr_pp_bb_fut', 'st_rsi_cpr_bb_sx',
        'st_rsi_cpr_bb_wr_sx', 'st_all_indicators', 'st_touch_break', 'hull_suite', 'triple_st', 'cpr_stack', 'renko_supertrend', 'hilega_milega', 'ma_htf']);
    function updateStrategyView() {
        if (!strategySelect) return;

        // Switching strategy abandons any in-flight 2nd-Candle optimise run.
        if (typeof cancelScOptimise === 'function') cancelScOptimise();
        if (typeof cancelObRun === 'function') cancelObRun();
        if (typeof cancelObOptimise === 'function') cancelObOptimise();

        const intervalSelect = document.getElementById('interval');
        const startDateInput = document.getElementById('startDate');
        const mainInputsRow  = document.getElementById('mainInputsRow');
        const today = new Date();
        const val   = strategySelect.value;

        // Reset all rows
        const smParamsRow   = document.getElementById('swingMomentumParamsRow');
        const scParamsRow   = document.getElementById('secondCandleParamsRow');
        const scLotRow      = document.getElementById('secondCandleLotRow');
        const scOptPanel    = document.getElementById('secondCandleOptimisePanel');
        const obParamsRow   = document.getElementById('optionBreakoutParamsRow');
        const obLotRow      = document.getElementById('optionBreakoutLotRow');
        const obOptPanel    = document.getElementById('optionBreakoutOptimisePanel');
        const expParamsRow  = document.getElementById('expiryBreakoutParamsRow');
        const tmfParamsRow  = document.getElementById('thirtyMinFakeoutParamsRow');
        const tmfOptPanel   = document.getElementById('thirtyMinFakeoutOptimisePanel');
        const emaParamsRow  = document.getElementById('emaPullbackParamsRow');
        const emaLotRow     = document.getElementById('emaPullbackLotRow');
        const emaOptPanel   = document.getElementById('emaOptimisePanel');
        // The shared Lots / Lot Value row (Pivot Confluence's until it was removed).
        const pcLotRow      = document.getElementById('pivotConfluenceLotRow');
        const wcbParamsRow  = document.getElementById('weeklyCprBreakoutParamsRow');
        const tstParamsRow  = document.getElementById('tripleStParamsRow');
        if (tstParamsRow)  tstParamsRow.style.display  = 'none';
        const ictParamsRow  = document.getElementById('indexContribParamsRow');
        if (ictParamsRow)  ictParamsRow.style.display  = 'none';
        const rvParamsRow   = document.getElementById('rsiVwapParamsRow');
        if (rvParamsRow)   rvParamsRow.style.display   = 'none';
        const csParamsRow   = document.getElementById('cprStackParamsRow');
        if (csParamsRow)   csParamsRow.style.display   = 'none';
        { const _ip = document.getElementById('ictOptimisePanel'); if (_ip) _ip.style.display = 'none'; }
        { const _rp = document.getElementById('rvOptimisePanel'); if (_rp) _rp.style.display = 'none'; }
        { const _cp = document.getElementById('csOptimisePanel'); if (_cp) _cp.style.display = 'none'; }
        ['renkoStParamsRow', 'rsOptimisePanel', 'btstMomentumParamsRow', 'bmOptimisePanel', 'rangeBreakHaParamsRow', 'hrbOptimisePanel', 'oneMinScalpParamsRow', 'mscOptimisePanel'].forEach(id => { const el = document.getElementById(id); if (el) el.style.display = 'none'; });
        const sbrParamsRow  = document.getElementById('stBbRsiParamsRow');
        if (sbrParamsRow)  sbrParamsRow.style.display  = 'none';
        { const _sr = document.getElementById('simplerStatsRow'); if (_sr) _sr.style.display = 'none'; }
        const hmParamsRow   = document.getElementById('hilegaMilegaParamsRow');
        if (hmParamsRow)   hmParamsRow.style.display   = 'none';
        const mhParamsRow   = document.getElementById('maHtfParamsRow');
        if (mhParamsRow)   mhParamsRow.style.display   = 'none';
        const hsParamsRow   = document.getElementById('hullSuiteParamsRow');
        if (hsParamsRow)   hsParamsRow.style.display   = 'none';
        const omParamsRow   = document.getElementById('oiMomentumParamsRow');
        if (omParamsRow)   omParamsRow.style.display   = 'none';
        const secParamsRow  = document.getElementById('stEmaParamsRow');
        if (secParamsRow)  secParamsRow.style.display  = 'none';
        const srpParamsRow  = document.getElementById('stRppParamsRow');
        if (srpParamsRow)  srpParamsRow.style.display  = 'none';
        const srfParamsRow  = document.getElementById('stRpfParamsRow');
        if (srfParamsRow)  srfParamsRow.style.display  = 'none';
        const scwParamsRow  = document.getElementById('stRcwParamsRow');
        if (scwParamsRow)  scwParamsRow.style.display  = 'none';
        const scxParamsRow  = document.getElementById('stScxParamsRow');
        if (scxParamsRow)  scxParamsRow.style.display  = 'none';
        const swxParamsRow  = document.getElementById('stSwxParamsRow');
        if (swxParamsRow)  swxParamsRow.style.display  = 'none';
        const saiParamsRow  = document.getElementById('stSaiParamsRow');
        if (saiParamsRow)  saiParamsRow.style.display  = 'none';
        const stbParamsRow  = document.getElementById('stTbParamsRow');
        if (stbParamsRow)  stbParamsRow.style.display  = 'none';
        // 1-Hour / 1-Day exist for Hilega Milega only (which offers nothing shorter); other strategies do not offer them.
        document.querySelectorAll('#interval option[data-hm]').forEach(o => o.remove());
        document.querySelectorAll('#interval option').forEach(o => { o.hidden = false; o.disabled = false; });
        if (wcbParamsRow)  wcbParamsRow.style.display  = 'none';
        const osParamsRow   = document.getElementById('optionSellingParamsRow');
        if (osParamsRow)   osParamsRow.style.display   = 'none';
        const crParamsRow   = document.getElementById('callRatioParamsRow');
        if (crParamsRow)   crParamsRow.style.display   = 'none';
        const crResultsEl   = document.getElementById('crResults');
        if (crResultsEl)   crResultsEl.style.display   = 'none';
        const dcParamsRow   = document.getElementById('doubleCalendarParamsRow');
        if (dcParamsRow)   dcParamsRow.style.display   = 'none';
        const dcFillsBox    = document.getElementById('dcFillsBox');
        if (dcFillsBox)    dcFillsBox.style.display    = 'none';
        const crOptPanel    = document.getElementById('callRatioOptimisePanel');
        if (crOptPanel)    crOptPanel.style.display    = 'none';
        const dcOptPanel    = document.getElementById('doubleCalendarOptimisePanel');
        if (dcOptPanel)    dcOptPanel.style.display    = 'none';
        const osOptPanel    = document.getElementById('optionSellingOptimisePanel');
        const sbrOptPanel   = document.getElementById('stBbRsiOptimisePanel');
        if (sbrOptPanel)   sbrOptPanel.style.display   = 'none';
        if (osOptPanel)    osOptPanel.style.display    = 'none';
        if (smParamsRow)   smParamsRow.style.display   = 'none';
        if (scParamsRow)   scParamsRow.style.display   = 'none';
        if (scLotRow)      scLotRow.style.display      = 'none';
        if (scOptPanel)    scOptPanel.style.display    = 'none';
        if (obParamsRow)   obParamsRow.style.display   = 'none';
        if (obLotRow)      obLotRow.style.display      = 'none';
        if (obOptPanel)    obOptPanel.style.display    = 'none';
        if (expParamsRow)  expParamsRow.style.display  = 'none';
        if (tmfParamsRow)  tmfParamsRow.style.display  = 'none';
        if (tmfOptPanel)   tmfOptPanel.style.display   = 'none';
        if (emaParamsRow)  emaParamsRow.style.display  = 'none';
        if (emaLotRow)     emaLotRow.style.display     = 'none';
        if (emaOptPanel)   emaOptPanel.style.display   = 'none';
        if (pcLotRow)      pcLotRow.style.display      = 'none';
        // Restore symbol/date/interval visibility (hidden for some strategies)
        const symFg      = document.getElementById('mainSymbolFg');
        const intFg      = document.getElementById('mainIntervalFg');
        const startDateFg = document.getElementById('startDateFg');
        const endDateFg   = document.getElementById('endDateFg');
        if (symFg) symFg.style.display = '';
        if (intFg) intFg.style.display = '';
        if (startDateFg) startDateFg.style.display = '';
        if (endDateFg)   endDateFg.style.display   = '';

        // Order Delay: the strategies whose options are priced by attach_option_legs / attach_positional_legs on candle closes
        const delayFg = document.getElementById('orderDelayFg');
        if (delayFg) delayFg.style.display = ORDER_DELAY.has(val) ? '' : 'none';

        const optBtn         = document.getElementById('runOptimiseBtn');
        const smGoLiveBtn    = document.getElementById('smGoLiveBtn');
        if (optBtn)       optBtn.style.display       = (val === 'swing_momentum' || val === 'second_candle' || val === 'option_breakout' || val === 'thirty_min_fakeout' || val === 'ema_pullback' || val === 'weekly_cpr_breakout' || val === 'triple_st' || val === 'index_contrib' || val === 'range_break_ha' || val === 'rsi_vwap' || val === 'btst_momentum' || val === 'cpr_stack' || val === 'renko_supertrend' || val === 'atm_straddle' || val === 'call_ratio' || val === 'double_calendar' || val === 'one_min_scalp' || val === 'hilega_milega' || val === 'ma_htf' || val === 'hull_suite' || val === 'oi_momentum' || SIMPLE_STRATS.includes(val)) ? '' : 'none';
        if (smGoLiveBtn)  smGoLiveBtn.style.display  = (val === 'swing_momentum') ? '' : 'none';

        // Hide optimise result panels when switching strategies
        const smOptPanel  = document.getElementById('smOptimisePanel');
        if (smOptPanel)  smOptPanel.style.display  = 'none';
        const wcbOptPanel = document.getElementById('weeklyCprBreakoutOptimisePanel');
        if (wcbOptPanel) wcbOptPanel.style.display = 'none';
        const tstOptPanel = document.getElementById('tripleStOptimisePanel');
        if (tstOptPanel) tstOptPanel.style.display = 'none';
        const omOptPanel = document.getElementById('omOptimisePanel');
        if (omOptPanel) omOptPanel.style.display = 'none';

        if (mainInputsRow) {
            mainInputsRow.classList.remove('form-row-5','form-row-6','form-row-7');
            mainInputsRow.classList.add('form-row-4');
            mainInputsRow.style.display = '';
        }

        if (val === 'second_candle') {
            if (scParamsRow) scParamsRow.style.display = 'grid';
            if (scLotRow)    scLotRow.style.display    = 'grid';
            // Base timeframe is selectable: 30second (~1 month of Fyers history)
            // or 1-minute and above (~10 years).
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '30second';
            if (startDateInput) startDateInput.value = '2017-01-01';
            updateScInvestment();

        } else if (val === 'option_breakout') {
            if (obParamsRow) obParamsRow.style.display = 'grid';
            if (obLotRow)    obLotRow.style.display    = 'grid';
            // No timeframe picker: the rule IS a 30-second rule. Its "2nd
            // candle" is 09:15:30–09:16:00, and on any other bar size that
            // phrase names a different window — so a coarser bar would be a
            // different strategy, not a cheaper version of this one. The server
            // pins it too (_OB_INTERVAL); the select is still set so an earlier
            // strategy's choice can't leak into a shared payload.
            if (intFg) intFg.style.display = 'none';
            if (intervalSelect) intervalSelect.value = '30second';
            // The Start/End dates are the only thing that decides how much is
            // run. Two weeks by default: enough sessions to read, cheap enough
            // to be quick on a cold cache.
            const obEnd = document.getElementById('endDate');
            if (startDateInput) startDateInput.value = daysAgoLocal(14);
            if (obEnd)          obEnd.value          = localToday();
            updateObInvestment();

        } else if (val === 'expiry_breakout') {
            if (expParamsRow) expParamsRow.style.display = 'grid';
            // Pure filter — no symbol picking: scans every F&O stock over
            // the selected Start/End Date range and Timeframe.
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            // Defaults to the latest session only — today once the market has
            // opened, else the last weekday (before 09:15 today has no candles
            // and the scan was coming back empty). The range is still editable,
            // and a wider one lists every past signal in it.
            const endDateInput = document.getElementById('endDate');
            if (startDateInput) startDateInput.value = lastSessionLocal();
            if (endDateInput)   endDateInput.value   = lastSessionLocal();

        } else if (val === 'thirty_min_fakeout') {
            if (tmfParamsRow) tmfParamsRow.style.display = 'grid';
            // Pure filter — no symbol picking: scans every F&O futures
            // stock/index. Always fetches 1-minute candles server-side —
            // the interval picker doesn't apply to this strategy.
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            const endDateInput = document.getElementById('endDate');
            if (startDateInput) startDateInput.value = '2017-01-01';
            if (endDateInput)   endDateInput.value   = localToday();

        } else if (val === 'swing_momentum') {
            if (smParamsRow) smParamsRow.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = '2017-01-01';

        } else if (val === 'ema_pullback') {
            if (emaParamsRow) emaParamsRow.style.display = 'grid';
            if (emaLotRow)    emaLotRow.style.display    = 'grid';
            // Daily-candle-only strategy — no intraday Timeframe to pick.
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = '2017-01-01';
            updateEmaInvestment();

        } else if (val === 'simpler_trader') {
            // Index signal, ≈250 CE leg; lots/lot value reuse the Pivot Confluence boxes.
            // The Symbol box keeps whatever the last strategy left in it
            // (Weekly CPR Breakout parks ALL STOCKS there): this one trades one symbol —
            // an index, or an F&O stock on its ATM option.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (sbrParamsRow) sbrParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) {
                // 1 Hour: _sbr_load_bars resamples the stored minutes to any width, anchored on 09:15.
                if (![...intervalSelect.options].some(o => o.value === '60minute')) {
                    const opt = new Option('1 Hour', '60minute');
                    opt.dataset.hm = '1';       // removed again on the next strategy switch
                    intervalSelect.add(opt);
                }
                intervalSelect.value = '3minute';
            }
            if (startDateInput) startDateInput.value = '2020-01-01';
            if (val === 'simpler_trader') applySimplerTraderPreset();
            updatePcInvestment();

        } else if (val === 'hilega_milega') {
            // Index signal; optional CE/PE leg. Lots / lot value reuse the Pivot Confluence boxes.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (hmParamsRow) hmParamsRow.style.display = 'grid';
            if (pcLotRow)    pcLotRow.style.display    = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) {
                [['60minute', '1 Hour'], ['day', '1 Day']].forEach(([v, label]) => {
                    if (![...intervalSelect.options].some(o => o.value === v)) {
                        const opt = new Option(label, v);
                        opt.dataset.hm = '1';
                        intervalSelect.add(opt);
                    }
                });
                // A positional system: the talk uses the hourly chart (held two-three days) or the daily.
                [...intervalSelect.options].forEach(o => {
                    const ok = o.value === '60minute' || o.value === 'day';
                    o.hidden = !ok; o.disabled = !ok;
                });
                intervalSelect.value = '60minute';
            }
            if (startDateInput) startDateInput.value = '2022-01-01';
            updatePcInvestment();

        } else if (val === 'st_ema_rsi_cci') {
            // Index signal, ≈250 PE leg with a premium SL / TSL; lots / lot value reuse the Pivot Confluence boxes.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (secParamsRow) secParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '3minute';
            if (startDateInput) startDateInput.value = '2020-01-01';
            pfOwnOrReset(2);
            updatePcInvestment();

        } else if (val === 'st_rsi_pp_bb') {
            // Index signal, ≈250 CE leg with a premium SL / TSL; lots / lot value reuse the Pivot Confluence boxes.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (srpParamsRow) srpParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '3minute';
            if (startDateInput) startDateInput.value = '2020-01-01';
            updatePcInvestment();

        } else if (val === 'st_rsi_pp_bb_fut') {
            // NIFTY future signal on 5-minute candles, ≈250 CE leg with a premium SL / TSL.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (srfParamsRow) srfParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '5minute';
            if (startDateInput) startDateInput.value = '2020-01-01';
            updatePcInvestment();

        } else if (val === 'st_rsi_cci_wr_pp_bb_fut') {
            // NIFTY future signal on 3-minute candles, ≈250 CE leg with a premium SL / TSL.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (scwParamsRow) scwParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '3minute';
            if (startDateInput) startDateInput.value = '2020-01-01';
            pfOwnOrReset(5);
            updatePcInvestment();

        } else if (val === 'st_rsi_cpr_bb_sx') {
            // SENSEX index signal on 5-minute candles, ≈500 CE leg with a premium SL / TSL.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS || symbolSearch.value.toUpperCase() !== 'SENSEX') {
                selectedSymbol = 'SENSEX';
                symbolSearch.value = 'SENSEX';
            }
            if (scxParamsRow) scxParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            const lotVal = document.getElementById('pcLotValue');
            if (lotVal) lotVal.value = lotValueForSymbol('SENSEX');
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '5minute';
            if (startDateInput) startDateInput.value = '2023-10-24';
            updatePcInvestment();

        } else if (val === 'st_rsi_cpr_bb_wr_sx') {
            // SENSEX index signal on 5-minute candles, ≈500 CE leg (ST + RSI band + %R + narrow Traditional CPR + BB) with a premium SL / TSL.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS || symbolSearch.value.toUpperCase() !== 'SENSEX') {
                selectedSymbol = 'SENSEX';
                symbolSearch.value = 'SENSEX';
            }
            if (swxParamsRow) swxParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            const lotVal = document.getElementById('pcLotValue');
            if (lotVal) lotVal.value = lotValueForSymbol('SENSEX');
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '5minute';
            if (startDateInput) startDateInput.value = '2023-10-24';
            pfOwnOrReset(7);
            updatePcInvestment();

        } else if (val === 'st_all_indicators') {
            // NIFTY index signal on 3-minute candles, ≈250 CE leg; every Simple Trader indicator in one rule.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (saiParamsRow) saiParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '3minute';
            if (startDateInput) startDateInput.value = '2020-01-01';
            const saiRow = saiSelectedRow();
            if (saiRow) saiApplyRow(saiRow);
            const full = stFullOn(), fullBlock = document.getElementById('saiFullBlock');
            if (fullBlock) fullBlock.style.display = full ? '' : 'none';
            // Simple Trader in ⛏️ Mine: 3 and 5 minutes only (the user, 2026-12-31); put back on the next strategy switch.
            if (intervalSelect && full) [...intervalSelect.options].forEach(o => {
                o.hidden = o.disabled = !['3minute', '5minute'].includes(o.value);
            });
            if (isSimpleTraderOne() && !ST_ONE_SYMBOLS.includes((symbolSearch.value || '').trim().toUpperCase())) selectedSymbol = symbolSearch.value = 'NIFTY';
            if (full) stFullOpen();
            const ownFull = pfOwnSelected('stf');
            if (ownFull) { stFullApply(ownFull.t); stFullOpened = false; }      // the row's own boxes; ⛏️ Mine's entry opens on its own again
            stFullNote();
            updatePcInvestment();

        } else if (val === 'st_touch_break') {
            // Index signal in POINTS on any timeframe (3-minute by default); lots / lot value reuse the Pivot Confluence boxes.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (stbParamsRow) stbParamsRow.style.display = 'grid';
            if (pcLotRow)     pcLotRow.style.display     = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '3minute';
            if (startDateInput) startDateInput.value = '2020-01-01';
            const stbRow = stbSelectedRow();
            if (stbRow) stbApplyRow(stbRow);
            const one = !!strategySelect?.selectedOptions[0]?.dataset.stbOne;
            const rb = document.getElementById('stbRowBlock'), rp = document.getElementById('stbRowPick');
            if (rb) rb.style.display = one ? '' : 'none';             // a 🏆 / ⭐ row is one fixed row: no picker
            if (rp && stbRow) rp.value = String(stbRow.n);
            updatePcInvestment();

        } else if (val === 'ma_htf') {
            // Index signal; optional CE/PE leg. Lots / lot value reuse the Pivot Confluence boxes.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (mhParamsRow) mhParamsRow.style.display = 'grid';
            if (pcLotRow)    pcLotRow.style.display    = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '3minute';
            if (startDateInput) startDateInput.value = '2024-01-01';
            updatePcInvestment();

        } else if (val === 'hull_suite') {
            // Index signal on a 5-minute chart; optional CE/PE leg. Lots / lot value reuse the Pivot Confluence boxes.
            if (!symbolSearch.value || symbolSearch.value.toUpperCase() === ALL_STOCKS) {
                selectedSymbol = 'NIFTY';
                symbolSearch.value = 'NIFTY';
            }
            if (hsParamsRow) hsParamsRow.style.display = 'grid';
            if (pcLotRow)    pcLotRow.style.display    = 'grid';
            if (intFg) intFg.style.display = '';
            if (intervalSelect) intervalSelect.value = '5minute';
            if (startDateInput) startDateInput.value = '2020-01-01';
            const hsRow = hsSelectedRow();
            if (!(hsRow && hsRow.symbol) && _pfOwnOn.delete('hs')) {      // after a 📈 row: its index and numbers go
                Object.values(HS_ROW_IDS).forEach(id => {
                    const el = document.getElementById(id);
                    if (el && el.type === 'checkbox') el.checked = el.defaultChecked; else if (el) el.value = stbFactory(id);
                });
                selectedSymbol = 'NIFTY'; symbolSearch.value = 'NIFTY';
                const hp = document.getElementById('hsPremium'), hl = document.getElementById('pcLotValue');
                if (hp) hp.value = '250';
                if (hl) hl.value = lotValueForSymbol('NIFTY');
            }
            if (hsRow) hsApplyRow(hsRow);
            updatePcInvestment();

        } else if (val === 'oi_momentum') {
            // NIFTY only: the five strikes around ATM and their OI come from Breeze option minutes.
            selectedSymbol = 'NIFTY';
            if (symbolSearch) symbolSearch.value = 'NIFTY';
            if (omParamsRow) omParamsRow.style.display = 'grid';
            if (pcLotRow)    pcLotRow.style.display    = 'grid';
            if (intervalSelect) intervalSelect.value = '5minute';
            if (startDateInput) startDateInput.value = '2026-01-01';
            updatePcInvestment();

        } else if (val === 'cpr_stack') {
            // Index + timeframe are the row's own boxes.
            if (csParamsRow) csParamsRow.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = '2023-01-01';   // stock option candles (Breeze / Stockmojo) start Jan 2023
        } else if (val === 'renko_supertrend') {
            // Symbol + timeframe are the row's own boxes.
            const rsRow = document.getElementById('renkoStParamsRow');
            if (rsRow) rsRow.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = '2020-01-01';
        } else if (val === 'btst_momentum') {
            // The weekly options are picked by the rule; its own Index box, no shared Symbol / Timeframe box.
            const row = document.getElementById('btstMomentumParamsRow');
            if (row) row.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = BM_INDEX[document.getElementById('bmSymbol')?.value || 'NIFTY'].from;
            window.BmLiveRow?.();
        } else if (val === 'rsi_vwap') {
            // NIFTY + its CE / PE, 5-minute candles fixed by the rule: no Symbol / Timeframe box.
            if (rvParamsRow) rvParamsRow.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = '2025-01-01';
        } else if (val === 'range_break_ha') {
            // F&O stocks off the Fyers 1-minute store; the rule (or My list) picks them, so no Symbol / Timeframe box.
            const row = document.getElementById('rangeBreakHaParamsRow');
            if (row) row.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = '2025-01-01';
        } else if (val === 'one_min_scalp') {
            // NIFTY and its weekly options, 1-minute candles: fixed by the rule, so no Symbol / Timeframe box. India VIX minutes start in 2020.
            const row = document.getElementById('oneMinScalpParamsRow');
            if (row) row.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = document.getElementById('mscSymbol')?.value === 'NIFTY' ? '2020-01-01' : '2024-05-27';
            window.MscLiveRow?.();
        } else if (val === 'index_contrib') {
            // NIFTY's 50 stocks, read off the Fyers 1-minute store; the rule picks the stocks, so no Symbol / Timeframe box.
            if (ictParamsRow) ictParamsRow.style.display = 'grid';
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            if (startDateInput) startDateInput.value = '2025-01-01';
        } else if (val === 'triple_st') {
            if (tstParamsRow) tstParamsRow.style.display = 'grid';
            // The page's own Timeframe box is not used: the row's Timeframe picks 3 / 5 / 15
            // minutes (an index, NIFTY by default) or Daily (every F&O stock).
            if (intFg) intFg.style.display = 'none';
            applyTstTimeframe();
            const tstRow = tstSelectedRow();
            if (tstRow) tstApplyRow(tstRow);
        } else if (val === 'weekly_cpr_breakout') {
            if (wcbParamsRow) wcbParamsRow.style.display = 'grid';
            // The shared Symbol box, with ALL STOCKS (every F&O future stock)
            // first and selected by default, as EMA Confluence Breakout does.
            // The timeframe is fixed by the rule — a first HOUR read off
            // 1-minute bars — so the Timeframe picker does not apply.
            if (intFg) intFg.style.display = 'none';
            selectedSymbol = ALL_STOCKS;
            symbolSearch.value = ALL_STOCKS;
            // 2017 to today — as far back as the 1-minute store reaches.
            const wcbEnd = document.getElementById('endDate');
            if (startDateInput) startDateInput.value = '2017-01-01';
            if (wcbEnd) wcbEnd.value = localToday();
        } else if (val === 'atm_straddle') {
            if (osParamsRow) osParamsRow.style.display = 'grid';
            // NIFTY only, on a fixed 1-minute basis: no Symbol / Timeframe.
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            selectedSymbol = 'NIFTY';
            symbolSearch.value = 'NIFTY';
            // A year back by default — ICICI's expired-contract candles do not reach further reliably.
            const osEnd = document.getElementById('endDate');
            const osStart = new Date(); osStart.setFullYear(osStart.getFullYear() - 1);
            if (startDateInput) startDateInput.value = osStart.toISOString().slice(0, 10);
            if (osEnd) osEnd.value = localToday();
        } else if (val === 'double_calendar') {
            if (dcParamsRow) dcParamsRow.style.display = 'grid';
            // NIFTY only, monthly options on 5-minute premiums: no Symbol / Timeframe.
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            selectedSymbol = 'NIFTY';
            symbolSearch.value = 'NIFTY';
            const dcEnd = document.getElementById('endDate');
            const dcStart = new Date(); dcStart.setFullYear(dcStart.getFullYear() - 1);
            if (startDateInput) startDateInput.value = dcStart.toISOString().slice(0, 10);
            if (dcEnd) dcEnd.value = localToday();
        } else if (val === 'call_ratio') {
            if (crParamsRow) crParamsRow.style.display = 'grid';
            // NIFTY only, monthly options on 1-minute premiums: no Symbol / Timeframe.
            if (symFg) symFg.style.display = 'none';
            if (intFg) intFg.style.display = 'none';
            selectedSymbol = 'NIFTY';
            symbolSearch.value = 'NIFTY';
            const crEnd = document.getElementById('endDate');
            const crStart = new Date(); crStart.setFullYear(crStart.getFullYear() - 1);
            if (startDateInput) startDateInput.value = crStart.toISOString().slice(0, 10);
            if (crEnd) crEnd.value = localToday();
        }

        // "All Stocks" only exists for EMA Confluence Breakout — every other
        // strategy backtests one symbol, so switching away falls back to the
        // default rather than posting a symbol the backend can't resolve.
        if (val !== 'ema_pullback' && val !== 'weekly_cpr_breakout' && val !== 'triple_st' && selectedSymbol === ALL_STOCKS) {
            selectedSymbol = 'NIFTY';
            symbolSearch.value = selectedSymbol;
            applyLotValueForSymbol(selectedSymbol);
            applyEmaDefaultsForSymbol(selectedSymbol);
        }
        syncEmaAllStocksMode();
    }

    // Investment display: ₹50,000 per lot. Defined BEFORE the initial
    // updateStrategyView() call below — whichever strategy is the default
    // `selected` option in the HTML calls its own update*Investment()
    // immediately on load, so these must already exist by then.
    window.updateScInvestment = function() {
        const lots  = Math.max(1, parseInt(document.getElementById('scLots')?.value || 1));
        const total = lots * 50000;
        const el = document.getElementById('scInvestmentDisplay');
        if (el) el.textContent = '₹' + total.toLocaleString('en-IN');
    };

    // 30-Sec Option Breakout investment display
    window.updateObInvestment = function() {
        const lots  = Math.max(1, parseInt(document.getElementById('obLots')?.value || 1));
        const total = lots * 50000;
        const el = document.getElementById('obInvestmentDisplay');
        if (el) el.textContent = '₹' + total.toLocaleString('en-IN');
    };

    // Investment display for the shared Lots row (pcLots — Pivot Confluence's, since removed)
    window.updatePcInvestment = function() {
        const lots  = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
        const total = lots * 50000;
        const el = document.getElementById('pcInvestmentDisplay');
        if (el) el.textContent = '₹' + total.toLocaleString('en-IN');
    };

    // EMA Confluence Breakout investment display
    // `actual` is the average ₹ a completed run actually deployed per entry
    // (futures fill × lots × lot size) — the real figure, once there is one.
    window.updateEmaInvestment = function(actual) {
        const lots  = Math.max(1, parseInt(document.getElementById('emaLots')?.value || 1));
        const total = lots * 50000;
        const el = document.getElementById('emaInvestmentDisplay');
        if (!el) return;
        // Across All Stocks each entry is lots × THAT stock's lot size ×
        // its own price, so there's no single figure to show up front —
        // the results' Net P&L card reports the real average per entry.
        if (isEmaAllMode()) { el.textContent = 'varies by stock'; return; }
        el.textContent = '₹' + Math.round(actual || total).toLocaleString('en-IN');
    };

    // ── Status filter: narrows the strategy dropdown to one maturity bucket ──
    const strategyStatusSelect = document.getElementById('strategyStatusSelect');
    // "live" is every strategy that also runs as a live algo thread — the
    // Candle Breakout (paper-only since 2026-09-15, but still a running
    // thread), 30-Min Fakeout, Swing Momentum (Go Live / Live Watch) and EMA
    // Confluence, and ST + BB + RSI (3 index algos, paper by default). A strategy is in exactly one bucket: when one goes live,
    // MOVE it here rather than copying it. st_touch_break has a group of its own, whose options are its saved
    // rows — all with that same value, so everything keyed on strategySelect.value treats them as the one
    // strategy, told apart by data-stb-row. It has no plain entry (removed from Mine 2026-11-06).
    // 2026-12-09, the user: "remove the 3 SuperTrend, Hull Suite, All Indicators group and its strategy. ST Touch Break group
    // all option keep it as a strategy inside the Mine group … remove this group too". So no row group is in the box any
    // more: ST Touch Break is one entry in ✅ Success (⛏️ Mine until 2026-12-17), the 🌀 / 🟢 / 🎓 ★ rows in none. Their options are
    // still built — the 🏆 / ⭐ groups clone the 🟢 / 🎓 / 🧲 ones and the Combined popups read the row lists.
    const ROW_GROUP_KEY = {};
    const MINE_GROUP = 'mine';
    const STB_GROUP = 'success';          // the group that lists 🧲 ST Touch Break (its option is a row option, so it is let through by name)
    const isRowOption = opt => !!(opt && (opt.dataset.stbRow || opt.dataset.hsRow || opt.dataset.tstRow || opt.dataset.saiRow || opt.dataset.pf || opt.dataset.stOne));
    // 🏆 All-round #1 / ⭐ Best score #1 (2026-12-09, the user: "create a backtest group for All-round #1 and Best Score #1
    // and list all the strategy"): the /algo portfolio tabs' sets, in their serial order. Each row is the backtest entry its
    // copy was made from (simple_trader_live_engine AR1_SOURCES / _AR1_NEW / BS1_ROWS): a 🧲 Touch
    // Break row (its spec number), a 🟢 3 SuperTrend row or a 🎓 ALL Indicators row (live specs 66 = B29, 57 = 31, 58 = 34,
    // 60 = 40, 70 = m1, 71 = m2). The option is a clone of that entry plus data-pf, so picking it fills the form exactly as
    // the original does. Keep in step with the server's lists if a set changes.
    const PF_ST = ['', 'simpler_trader', 'st_ema_rsi_cci', 'st_rsi_pp_bb', 'st_rsi_pp_bb_fut', 'st_rsi_cci_wr_pp_bb_fut', 'st_rsi_cpr_bb_sx', 'st_rsi_cpr_bb_wr_sx'];
    const PF_SETS = {
        ar1: { group: 'pf_ar1', title: '🏆 All-round #1', icon: '🏆', rows: [
            ...[10, 14, 34, 35, 37, 38, 39, 40, 19, 25, 29].map(n => ({ stb: n })),
            ...['B29', 31, 34, 40].map(n => ({ tst: n })),
            ...['m1', 'm2', 'm3', 'c2', 'c5', 'b3', 'b4', 'd1', 'd3', 'e2', 'e3', 'e4', 'g1', 's1', 's2', 's5', 's6', 'w1'].map(n => ({ sai: n })),
        ] },
        bs1: { group: 'pf_bs1', title: '⭐ Best score #1', icon: '⭐', rows: [
            ...[10, 34, 37, 39, 19, 25, 29].map(n => ({ stb: n })),
            ...['B29', 34, 40].map(n => ({ tst: n })),
            ...['m1', 'm2', 'c2', 'c3', 'b1', 'b3', 'd1', 'e2', 'e3', 'e4', 'g1', 's2', 's3', 's5', 's6'].map(n => ({ sai: n })),
        ] },
    };
    // …and the sets with numbers of their own (📈 Highest return #1), in their /algo tab's order
    Object.entries(window.PF_OWN || {}).forEach(([id, s]) => {
        if (PF_SETS[id]) {          // 🏆 / ⭐ (2027-01-01): their 🎓 Simple Trader rows come from the live specs, ahead of the list above
            PF_SETS[id].rows.unshift(...s.rows.map((r, i) => ({ own: r, i })));
            PF_SETS[id].maxOpen = s.max_open || 0;
            return;
        }
        // 'simple' fills the 🎓 Simple Trader group itself (2026-12-31: the live tab's eight rows, in place of strategies 1-7)
        PF_SETS[id] = { group: id === 'simple' ? 'simpler' : 'pf_' + id, title: s.title, icon: id === 'simple' ? '🎓' : s.title.split(' ')[0], maxOpen: s.max_open || 0, rows: s.rows.map((r, i) => ({ own: r, i })) };
    });
    window.BT_PF_SETS = PF_SETS; window.BT_PF_ST = PF_ST;     // 🧩 Combined (backtest_combined.js) builds 🏆 / ⭐ popups on these
    const PF_GROUP = Object.fromEntries(Object.entries(PF_SETS).map(([id, s]) => [s.group, id]));
    const STRATEGY_STATUS = {
        simpler: ['simpler_trader', 'st_ema_rsi_cci', 'st_rsi_pp_bb', 'st_rsi_pp_bb_fut', 'st_rsi_cci_wr_pp_bb_fut', 'st_rsi_cpr_bb_sx', 'st_rsi_cpr_bb_wr_sx'],
        mine:    ['second_candle', 'oi_momentum', 'index_contrib', 'rsi_vwap', 'double_calendar', 'range_break_ha'],
        live:    ['thirty_min_fakeout', 'swing_momentum', 'ema_pullback', 'atm_straddle'],
        success: ['option_breakout', 'expiry_breakout', 'triple_st', 'hull_suite', 'cpr_stack', 'st_all_indicators', 'st_touch_break'],   // the last five moved from mine 2026-12-17
        testing: ['renko_supertrend', 'weekly_cpr_breakout', 'hilega_milega', 'ma_htf', 'call_ratio'],
    };
    // Keep every <option> node around — filtering re-appends from this list, so
    // switching status back restores the original labels and order.
    if (strategySelect) {
        // Numbered as /algo's ST Touch Break sub-tabs are (each index from 1): the same list, so the same serial.
        (window.MINE_LIVE_TABS || []).forEach((t, i) => {
            const opt = new Option(`🧲 ${t.serial || i + 1}. ${t.tab}`, 'st_touch_break');
            opt.dataset.stbRow = t.n;
            strategySelect.appendChild(opt);
        });
        // Its group (STB_GROUP) lists ST Touch Break ONCE (2026-12-09, the user: "ST Touch Break as a strategy name and merge it all into
        // single with options"): this option, whose data-stb-row is the row picked in the form's Row box (#stbRowPick).
        // The per-row options above stay built, unlisted — 🏆 / ⭐ clone them.
        const stbRows = window.MINE_LIVE_TABS || [];
        if (stbRows.length) {
            const one = new Option('🧲 ST Touch Break', 'st_touch_break');
            one.dataset.stbRow = stbRows[0].n;
            one.dataset.stbOne = '1';
            one.title = `${stbRows.length} rows (NIFTY · BANKNIFTY · SENSEX) — pick one in the Row box`;
            strategySelect.appendChild(one);
            const pick = document.getElementById('stbRowPick');
            if (pick) {
                const bySym = {};
                stbRows.forEach((t, i) => (bySym[t.symbol || 'NIFTY'] = bySym[t.symbol || 'NIFTY'] || []).push([t, i]));
                pick.innerHTML = Object.entries(bySym).map(([sym, rs]) => `<optgroup label="${sym}">` + rs.map(([t, i]) =>
                    `<option value="${t.n}">${t.serial || i + 1}. ${String(t.tab).replace(/&/g, '&amp;').replace(/</g, '&lt;')}</option>`).join('') + '</optgroup>').join('');
                pick.value = String(stbRows[0].n);
                pick.addEventListener('change', () => {
                    const o = strategySelect.selectedOptions[0];
                    if (!o || !o.dataset.stbOne) return;
                    o.dataset.stbRow = pick.value;
                    const t = stbSelectedRow();
                    if (t) { stbApplyRow(t); if (typeof updatePcInvestment === 'function') updatePcInvestment(); }
                });
            }
        }
        HS_ROWS.forEach((t, i) => {
            const opt = new Option(`🌀 ${i + 1}. ${t.tab}`, 'hull_suite');
            opt.dataset.hsRow = t.n;
            strategySelect.appendChild(opt);
        });
        TST_ROWS.forEach(t => {
            const opt = new Option(`🟢 ${tstSerial(t)}. ${t.tab}`, 'triple_st');
            opt.dataset.tstRow = t.n;
            strategySelect.appendChild(opt);
        });
        SAI_ROWS.forEach((t, i) => {
            const opt = new Option(`🎓 ${i + 1}. ${t.tab}`, 'st_all_indicators');
            opt.dataset.saiRow = t.n;
            opt.title = `Board: ${t.board} (${t.symbol || 'NIFTY'} 2020-01-01 →, ≈${t.premium || 250}, lot ${{ BANKNIFTY: 30, SENSEX: 20 }[t.symbol] || 65}, SL ${t.sl_pct ?? 15} % / TSL ${t.tsl_x ?? 15}-${t.tsl_y ?? 10}, 1 lot)`;
            strategySelect.appendChild(opt);
        });
    }
    // The group itself, after 🧲 ST Touch Break in the status box (added here so the template needs no change).
    // Every backtest that also runs as an algo on /algo carries a marker on its label, and its tooltip names the
    // tab (2026-11-26). Paper or live is that tab's own toggle; the marker only says the algo exists there.
    // The plain Hull Suite entry is not marked: only its three ★ rows run.
    const LIVE_ALGO_MARK = '  ⚡ LA';            // LA = Live Algo (the tooltip spells out the /algo tab)
    const ON_ALGO = {
        thirty_min_fakeout: '30-Min Fakeout', swing_momentum: 'Swing Momentum (Live Watch)', ema_pullback: 'EMA Confluence', atm_straddle: 'ATM Straddle',
    };                  // Simple Trader 1-7 left /algo on 2026-12-31 (the tab trades the 🎓 group's rows now)
    if (strategySelect) {
        [...strategySelect.options].forEach(opt => {
            let tab = null;
            // The 🧲 ST Touch Break, 🌀 Hull Suite, 🟢 3 SuperTrend and 🎓 ALL Indicators rows left /algo on 2026-12-08
            // (their copies trade on the 🏆 / ⭐ tabs): they are backtest rows only, so they carry no ⚡ LA.
            if (opt.dataset.stbRow || opt.dataset.hsRow || opt.dataset.tstRow || opt.dataset.saiRow) tab = null;
            else tab = ON_ALGO[opt.value] || null;
            if (!tab || opt.dataset.liveAlgo) return;
            opt.dataset.liveAlgo = tab;
            opt.text += LIVE_ALGO_MARK;
            opt.title = `Runs live on /algo → ${tab}`;
        });
    }
    // (the 🧲 / 🌀 / 🟢 / 🎓 groups' ⚡ "every entry is a live algo" mark went with their /algo tabs, 2026-12-08)
    // 🏆 / ⭐ groups: clone each row's own entry (built above), label it with the tab's serial, family and name.
    if (strategySelect && strategyStatusSelect) {
        const plain = [...strategySelect.options];
        const find = r => r.st ? plain.find(o => o.value === PF_ST[r.st] && !isRowOption(o))
            : r.stb ? plain.find(o => o.dataset.stbRow === String(r.stb) && !o.dataset.stbOne)
            : r.tst ? plain.find(o => o.dataset.tstRow === String(r.tst))
            : plain.find(o => o.dataset.saiRow === String(r.sai));
        const family = r => r.st ? 'Simple Trader' : r.stb ? 'ST Touch Break' : r.tst ? '3 SuperTrend' : 'ALL Indicators';
        const name = (r, o) => r.st ? o.text.replace(/^\S+\s+\d+\.\s*/, '').replace(LIVE_ALGO_MARK, '').trim()
            : r.stb ? ((window.MINE_LIVE_TABS || []).find(t => String(t.n) === String(r.stb)) || {}).tab || o.text
            : r.tst ? (TST_ROWS.find(t => String(t.n) === String(r.tst)) || {}).tab || o.text
            : (SAI_ROWS.find(t => String(t.n) === String(r.sai)) || {}).tab || o.text;
        let after = [...strategyStatusSelect.options].find(o => o.value === MINE_GROUP);
        Object.entries(PF_SETS).forEach(([id, set]) => {
            set.rows.forEach((r, i) => {
                if (r.own) {
                    const o = new Option(`${set.icon} ${i + 1}. ${r.own.family} · ${r.own.t.tab}`,
                        { stb: 'st_touch_break', sai: 'st_all_indicators', stf: 'st_all_indicators', hs: 'hull_suite' }[r.own.kind] || PF_ST[r.own.st]);
                    o.dataset.pf = id;
                    o.dataset.own = `${id}:${r.i}`;
                    o.title = `${set.title} row ${i + 1} — trades live on /algo → ${set.title} with these numbers`;
                    strategySelect.appendChild(o);
                    return;
                }
                const src = find(r);
                if (!src) { console.warn('[backtest] no entry for', set.title, i + 1, r); return; }
                const o = src.cloneNode(true);
                delete o.dataset.liveAlgo;
                o.dataset.pf = id;
                o.selected = false;
                o.text = `${set.icon} ${i + 1}. ${family(r)} · ${name(r, src)}`;
                o.title = `${set.title} row ${i + 1} — the same backtest as ${src.text.replace(LIVE_ALGO_MARK, '')}; trades live on /algo → ${set.title}`;
                strategySelect.appendChild(o);
            });
            if (![...strategyStatusSelect.options].some(o => o.value === set.group)) {
                const g = new Option(`${set.title}`, set.group);
                if (after) after.after(g); else strategyStatusSelect.appendChild(g);
                after = g;
            }
        });
    }
    // 🌙 Overnight Momentum (2026-12-24): the NIFTY + SENSEX pair the /algo tab of that name trades (service/overnight_momentum_set.py), one entry
    // an index: the strategy's only place since its ⛏️ Mine entry went (same day). Picking one fills the form for BOTH, so 🧩 Combined runs this pair.
    const BM_LIVE = window.BM_LIVE && (window.BM_LIVE.rows || []).length ? window.BM_LIVE : null;
    if (BM_LIVE && strategySelect && strategyStatusSelect) {
        PF_GROUP.overnight = 'ovn';
        BM_LIVE.rows.forEach((r, i) => {
            const p = r.params, o = new Option(`🌙 ${i + 1}. ${r.symbol} · up ${p.rise_pct} %, stop ${p.sl_pct} %, sold ${p.sell_at}`, 'btst_momentum');
            o.dataset.pf = 'ovn';
            o.dataset.bmRow = r.symbol;
            o.title = `Trades live on /algo → ${BM_LIVE.name}`;
            strategySelect.appendChild(o);
        });
        const last = [...strategyStatusSelect.options].filter(o => /^pf_/.test(o.value)).pop() || [...strategyStatusSelect.options].find(o => o.value === MINE_GROUP);
        last.after(new Option(BM_LIVE.name, 'overnight'));
    }
    // ⚡ 1-Min Scalping (2026-12-26): the NIFTY + SENSEX pair the /algo → Selling tab trades (service/one_min_scalp_set.py): the strategy's
    // only place since its ⛏️ Mine entry went (2026-12-27). The page opens on 🧱 Renko SuperTrend again (2027-01-02: the two `selected` options in backtest.html). 🧩 Combined there runs this pair as one account (algo_backtest_popup.js, the live tab's 🧪 Backtest).
    const MSC_LIVE = window.MSC_LIVE && (window.MSC_LIVE.rows || []).length ? window.MSC_LIVE : null;
    if (MSC_LIVE && strategySelect && strategyStatusSelect) {
        PF_GROUP.scalping = 'msc';
        MSC_LIVE.rows.forEach((r, i) => {
            const p = r.params, o = new Option(`⚡ ${i + 1}. ${r.symbol} · sell, RSI ${p.rsi_lo} / ${p.rsi_hi}, stop ${p.sl_pct} %, ${p.target_pct ? `target ${p.target_pct} %` : 'no target'}, out ${p.square_off}`, 'one_min_scalp');
            o.dataset.pf = 'msc';
            o.dataset.mscRow = r.symbol;
            o.title = `Trades on /algo → Selling → ${MSC_LIVE.name}`;
            strategySelect.appendChild(o);
        });
        const all = [...strategyStatusSelect.options], last = all.find(o => o.value === 'overnight') || all.filter(o => /^pf_/.test(o.value)).pop() || all.find(o => o.value === MINE_GROUP);
        last.after(new Option(MSC_LIVE.name, 'scalping'));
    }
    // 🎓 Simple Trader in ⛏️ Mine (2026-12-31, the user: one strategy with every option of the Simple Trader group, no strategy list): the
    // ALL Indicators strategy, whose form has every indicator of strategies 1-7, each with its own switch. ✅ Success still lists it by its own name.
    if (strategySelect) {
        const one = new Option('🎓 Simple Trader', 'st_all_indicators');
        one.dataset.stOne = '1';
        one.title = 'Every Simple Trader indicator in one rule: untick the ones you do not want';
        strategySelect.appendChild(one);
    }
    const _allStrategyOptions = strategySelect
        ? Array.from(strategySelect.options)
        : [];

    function applyStrategyStatusFilter() {
        if (!strategySelect || !strategyStatusSelect) return;
        const allowed = STRATEGY_STATUS[strategyStatusSelect.value] || [];
        const prev    = strategySelect.value;
        const prevRow = isRowOption(strategySelect.selectedOptions[0]);
        const rowKey  = ROW_GROUP_KEY[strategyStatusSelect.value];
        const pf      = PF_GROUP[strategyStatusSelect.value];

        strategySelect.innerHTML = '';
        _allStrategyOptions
            .filter(opt => pf ? opt.dataset.pf === pf
                : opt.dataset.stOne ? strategyStatusSelect.value === MINE_GROUP
                : rowKey ? !!opt.dataset[rowKey] && !opt.dataset.pf
                : (!isRowOption(opt) || (strategyStatusSelect.value === STB_GROUP && opt.dataset.stbOne))
                  && allowed.includes(opt.value))
            .forEach(opt => strategySelect.appendChild(opt));

        if (!strategySelect.options.length) return;
        // Selection survives only if the strategy is still in the bucket;
        // otherwise fall back to the first one and rebuild the form for it.
        // A row group always opens on its first row (it fills the form), and leaving one rebuilds the plain form.
        if (allowed.includes(prev) && !rowKey && !pf && !prevRow) {
            strategySelect.value = prev;
        } else {
            strategySelect.selectedIndex = 0;
            updateStrategyView();
        }
    }

    if (strategyStatusSelect) {
        strategyStatusSelect.addEventListener('change', applyStrategyStatusFilter);
        applyStrategyStatusFilter();
    }

    // ST + BB + RSI "Option Premium ≈" choices follow the symbol: NIFTY-sized by default,
    // BANKNIFTY centred on 500, SENSEX on 800. The symbol box is also set from code
    // (no event), so a light poll catches every change.
    const SBR_PREMIUMS = {
        DEFAULT:   { list: [150, 200, 250, 300], def: 250 },
        BANKNIFTY: { list: [300, 400, 500, 600], def: 500 },
        SENSEX:    { list: [500, 650, 800, 1000], def: 800 },
    };
    let _sbrPremiumKey = null;
    function syncSbrPremium() {
        const sel = document.getElementById('sbrPremium');
        if (!sel || !symbolSearch) return;
        const sym = (symbolSearch.value || '').toUpperCase();
        const key = sym.includes('BANKNIFTY') ? 'BANKNIFTY' : sym.includes('SENSEX') ? 'SENSEX' : 'DEFAULT';
        if (key === _sbrPremiumKey) return;
        _sbrPremiumKey = key;
        const cfg = SBR_PREMIUMS[key];
        sel.innerHTML = cfg.list.map(v => `<option value="${v}"${v === cfg.def ? ' selected' : ''}>${v}</option>`).join('');
        if (strategySelect && strategySelect.value === 'simpler_trader') applySimplerTraderPreset();
    }
    syncSbrPremium();
    setInterval(syncSbrPremium, 400);

    // ALL Indicators: the symbol sets the lot size and the option's premium — NIFTY 250,
    // BANKNIFTY / SENSEX 500 (FINNIFTY / MIDCPNIFTY follow NIFTY), any stock ATM. Runs when
    // the symbol (or the strategy) changes, so a hand-edited Lot Value or premium sticks.
    const SAI_PREMIUM = { NIFTY: '250', FINNIFTY: '250', MIDCPNIFTY: '250', BANKNIFTY: '500', SENSEX: '500' };
    let _saiKey = null;
    function syncSaiSymbol() {
        if (!strategySelect || strategySelect.value !== 'st_all_indicators' || !symbolSearch) { _saiKey = null; return; }
        const sym = (symbolSearch.value || '').trim().toUpperCase();
        if (!sym || sym === ALL_STOCKS || sym === _saiKey) return;
        _saiKey = sym;
        const lot = document.getElementById('pcLotValue');
        if (lot) { lot.value = lotValueForSymbol(sym); if (typeof updatePcInvestment === 'function') updatePcInvestment(); }
        const prem = document.getElementById('saiPremium');
        if (prem) prem.value = SAI_PREMIUM[sym] || '0';
    }
    setInterval(syncSaiSymbol, 400);

    // 🎓 Simple Trader's form for its 🧩 Combined popup (backtest_simple_combined.js). `payload`: what Find Best Params sends for
    // that index. The boxes the search walks itself are sent at their opening values, so a USE does not make the popup's results stale.
    const ST_ONE_SWEPT = { st_period: 'saiStLen', st_mult: 'saiStFactor', rsi_level: 'saiRsiLevel', bb_period: 'saiBbLen', bb_mult: 'saiBbMult',
        wr_level: 'saiWrLevel', cci_level: 'saiCciLevel', cpr_narrow: 'saiCprNarrow', stop_mode: 'saiStopMode', sl_pct: 'saiSlPct', tsl_x: 'saiTslX',
        tsl_y: 'saiTslY', entry_start: 'saiEntryStart', entry_end: 'saiEntryEnd', exit_cutoff: 'saiExitCutoff', max_trades_per_day: 'saiMaxTrades' };
    const openingValue = (el) => el.tagName === 'SELECT' ? ([...el.options].find(o => o.defaultSelected) || el.options[0]).value
        : el.type === 'number' ? parseFloat(el.defaultValue) : el.defaultValue;
    window.SimpleTraderForm = {
        on: () => !!strategySelect?.selectedOptions[0]?.dataset.stOne, symbols: ST_ONE_SYMBOLS,
        payload(symbol) {
            const shown = ['loading', 'resultsArea', 'btTradesSection', 'btRightPlaceholder', 'periodBreakdownSection', 'stBbRsiOptimisePanel']
                .map(id => document.getElementById(id)).filter(Boolean).map(el => [el, el.style.display]);
            let cap = null;
            window._btCapture = (c) => { cap = c; };
            try { runBtn.click(); } finally { window._btCapture = null; }
            shown.forEach(([el, d]) => { el.style.display = d; });
            try { _hideOptLoader(); } catch (e) { /* none showing */ }
            if (!cap || !cap.payload.full) throw new Error('the Simple Trader settings could not be read');
            const p = { ...cap.payload, strategy: 'st_all_indicators', symbol, interval: '3minute', premium: +SAI_PREMIUM[symbol], price_options: true,
                        lot_value: lotValueForSymbol(symbol), compounding: false };
            Object.entries(ST_ONE_SWEPT).forEach(([k, id]) => { p[k] = openingValue(document.getElementById(id)); });
            Object.keys(p).filter(k => k.startsWith('use_') && k !== 'use_future').forEach(k => { p[k] = true; });
            if ('prem_be_pct' in p) Object.assign(p, { prem_be_pct: 8, prem_lock_pct: 1 });
            return p;
        },
        apply(symbol, row, swept, start, end) {
            selectedSymbol = symbolSearch.value = symbol;
            syncSaiSymbol();
            const s = document.getElementById('startDate'), e = document.getElementById('endDate');
            if (s) s.value = start;
            if (e) e.value = end;
            applySbrStrategyResult('st_all_indicators', swept)(row);
        },
    };

    // ST Touch Break: the symbol sets the lot and the premium — NIFTY 250, BANKNIFTY 500, SENSEX 500,
    // a stock is bought ATM (0) — and brings that symbol's saved defaults. All stay editable; re-set only when the symbol changes.
    const STB_PREMIUM = { NIFTY: '250', FINNIFTY: '250', MIDCPNIFTY: '250', BANKNIFTY: '500', SENSEX: '500' };
    function syncStbSymbol() {
        if (!strategySelect || strategySelect.value !== 'st_touch_break' || !symbolSearch) { _stbKey = null; return; }
        const sym = (symbolSearch.value || '').trim().toUpperCase();
        if (!sym || sym === ALL_STOCKS || sym === _stbKey) return;
        _stbKey = sym;
        stbApplySymbol(sym, STB_PREMIUM);
    }
    setInterval(syncStbSymbol, 400);

    // Hull Suite: the symbol sets the Option Premium ≈ box (its choices and default — NIFTY 250, BANKNIFTY 300,
    // SENSEX 500) and the Lot Value (the symbol's lot size). Re-set only when the symbol changes, so a hand-picked
    // premium or lot sticks; a 🌀 ★ row (NIFTY) still sets its own 250.
    const HS_PREMIUMS = {
        DEFAULT:   { list: [150, 200, 250, 300], def: 250 },
        BANKNIFTY: { list: [200, 250, 300, 400, 500], def: 300 },
        SENSEX:    { list: [300, 400, 500, 650, 800], def: 500 },
    };
    let _hsKey = null;
    function syncHsSymbol() {
        if (!strategySelect || strategySelect.value !== 'hull_suite' || !symbolSearch) { _hsKey = null; return; }
        const sym = (symbolSearch.value || '').trim().toUpperCase();
        if (!sym || sym === ALL_STOCKS || sym === _hsKey) return;
        _hsKey = sym;
        const cfg = HS_PREMIUMS[sym.includes('BANKNIFTY') ? 'BANKNIFTY' : sym.includes('SENSEX') ? 'SENSEX' : 'DEFAULT'];
        const prem = document.getElementById('hsPremium');
        if (prem) prem.innerHTML = cfg.list.map(v => `<option value="${v}"${v === cfg.def ? ' selected' : ''}>${v}</option>`).join('');
        const lot = document.getElementById('pcLotValue');
        if (lot && lotSizeBySymbol[sym]) { lot.value = lotValueForSymbol(sym); if (typeof updatePcInvestment === 'function') updatePcInvestment(); }
        else if (lot && !Object.keys(lotSizeBySymbol).length) _hsKey = null;   // lot sizes not loaded yet: next poll
    }
    setInterval(syncHsSymbol, 400);

    // Simple Trader group: the symbol sets the Lot Value (its lot size) and, for strategies 2-5, the Option Premium ≈
    // box — BANKNIFTY ≈500, SENSEX ≈800, everything else NIFTY-sized (250). #1 (sbrPremium), ALL Indicators and ST
    // Touch Break set their own premium above; the two SENSEX strategies pin their symbol and lot. Re-set only when the
    // strategy or symbol changes, so a hand-picked premium or lot sticks.
    const ST_GROUP_PREMIUM_IDS = { st_ema_rsi_cci: 'secPremium', st_rsi_pp_bb: 'srpPremium',
                                   st_rsi_pp_bb_fut: 'srfPremium', st_rsi_cci_wr_pp_bb_fut: 'scwPremium' };
    const ST_GROUP_PREMIUMS = {
        DEFAULT:   { list: [150, 200, 250, 300], def: 250 },
        BANKNIFTY: { list: [250, 300, 400, 500, 600], def: 500 },
        SENSEX:    { list: [500, 650, 800, 1000], def: 800 },
    };
    let _stGroupKey = null;
    function syncStGroupSymbol() {
        const strat = strategySelect ? strategySelect.value : '';
        if (!SIMPLE_STRATS.includes(strat) || strat === 'st_rsi_cpr_bb_sx' || strat === 'st_rsi_cpr_bb_wr_sx' || !symbolSearch) {
            _stGroupKey = null; return;
        }
        const sym = (symbolSearch.value || '').trim().toUpperCase();
        const key = `${strat}|${sym}`;
        if (!sym || sym === ALL_STOCKS || key === _stGroupKey) return;
        if (!lotSizeBySymbol[sym] && !Object.keys(lotSizeBySymbol).length) return;   // lot sizes not loaded yet: next poll
        _stGroupKey = key;
        const lot = document.getElementById('pcLotValue');
        if (lot) { lot.value = lotValueForSymbol(sym); if (typeof updatePcInvestment === 'function') updatePcInvestment(); }
        const prem = document.getElementById(ST_GROUP_PREMIUM_IDS[strat]);
        if (prem) {
            const cfg = ST_GROUP_PREMIUMS[sym.includes('BANKNIFTY') ? 'BANKNIFTY' : sym.includes('SENSEX') ? 'SENSEX' : 'DEFAULT'];
            prem.innerHTML = cfg.list.map(v => `<option value="${v}"${v === cfg.def ? ' selected' : ''}>${v}</option>`).join('');
            prem.value = String(cfg.def);
        }
    }
    setInterval(syncStGroupSymbol, 400);

    if (strategySelect) {
        strategySelect.addEventListener('change', updateStrategyView);
        strategySelect.addEventListener('change', () => document.getElementById('osCheckNote')?.remove());   // the straddle's own note
        // Set initial state
        updateStrategyView();
    }


    // ── Backtest logic popup (💡 Logic button, explains the selected strategy) ──
    const BT_LOGIC = {
        second_candle: { sub: 'Index breakout of the 2nd 30-second candle', steps: [
            ['Range', 'Take the 2nd 30-second candle of the day (09:15:30–09:16:00). Its High and Low are the range.'],
            ['Entry', 'Price goes above the High → BUY. Price goes below the Low → SELL. Only the first breakout of the day is taken.'],
            ['Stop', 'The opposite end of that candle (Low for a BUY, High for a SELL).'],
            ['Target', 'Entry plus the chosen ratio × risk (default 1 : 3).'],
            ['Exit', 'Stop, target, or the cut-off time (default 15:25) — whichever comes first. One trade per day.']],
            note: 'Signals are always on the index. With the option P&L switch, profit is shown on a modelled CE/PE premium instead of index points.' },
        option_breakout: { sub: 'Same idea, but on the option\'s own candles', steps: [
            ['Strike', 'At the open, pick the strike nearest to NIFTY\'s open. Watch both its CE and its PE.'],
            ['Range', 'Each option\'s own 2nd 30-second candle gives its High and Low.'],
            ['Entry', 'When that option\'s premium breaks above its candle High, BUY it at the High. CE and PE are independent — both can trade on one day.'],
            ['Stop / Target', 'Stop = candle Low minus a small buffer (₹1). Target = entry + ratio × risk.'],
            ['Exit', 'Stop, target, cut-off time or end of day. Each option trades at most once a day.']],
            note: 'All prices and P&L are real option premiums (needs a Breeze login for old dates).' },
        expiry_breakout: { sub: 'Monthly expiry-day High/Low breakout on 1-hour candles', steps: [
            ['Levels', 'Take the High and Low of each monthly expiry day.'],
            ['Signal (BUY)', 'A 1-hour candle touches the expiry High and CLOSES above it, touches at least one of the 20/50/100/200 EMAs, and closes above all four.'],
            ['Signal (SELL)', 'The exact mirror: closes below the expiry Low and below all four EMAs.'],
            ['Entry', 'At the open of the next 1-hour candle.'],
            ['Stop / Target', 'Stop is the expiry Low (BUY) or High (SELL). Target uses your chosen ratio.'],
            ['Repeat', 'After an exit, scanning starts again — a cycle can have several trades.']] },
        thirty_min_fakeout: { sub: 'Opening 30-minute fake breakout that reverses', steps: [
            ['Setup (SELL)', 'Candle 1 green; candle 2 green and closes above candle 1\'s High. Candle 3 pokes above candle 2\'s High but closes back below it (a fakeout), without closing too deep and with a dominant upper wick.'],
            ['Entry', 'After 10:45, SELL when price breaks below candle 3\'s Low (minus a 0.05 % buffer).'],
            ['Stop', 'Candle 3\'s High.'],
            ['Target', 'The day\'s low (backtest-only; known in hindsight).'],
            ['BUY side', 'Exact mirror image: red, red, then a fake break below that closes back above.'],
            ['Exit', 'Stop, target, or cut-off (default 15:18).']] },
        swing_momentum: { sub: 'Monthly momentum stock portfolio', steps: [
            ['Rank', 'Rank every stock in the chosen index by average momentum over 3, 6 and 9 months.'],
            ['Buy', 'Hold the Top N stocks, equal weight.'],
            ['Rebalance', 'On each weekly/monthly/quarterly date, sell stocks that fell below the exit rank and buy the new leaders.'],
            ['Result', 'Portfolio value, CAGR and max drawdown over time. Optional monthly top-up money.']] },
        ema_pullback: { sub: 'Daily candle that touches all four EMAs', steps: [
            ['Signal', 'A daily candle whose range touches EMA 20, 50, 100 and 200 at once. Green = BUY setup, red = SELL setup.'],
            ['Entry', 'Break of that candle\'s High (BUY) or Low (SELL) on a later day. A newer signal replaces an unfilled older one.'],
            ['Stop', 'The signal candle\'s opposite end.'],
            ['Target', 'A % of the entry price (default 5 %).'],
            ['Filter', 'Optionally skip trades where the target pays less than the stop risks.']] },
        simpler_trader: { sub: 'Quantman "BB PP ST RSI WR with SL" — long NIFTY CE, 3-minute candles', steps: [
            ['Entry rule', 'On a closed 3-min candle ALL must hold: close above SuperTrend(10, 2), RSI(14) above 70, close above R1 of the traditional day pivots, close above the upper Bollinger Band (15 candles, multiplier 3), and Williams %R(14) above -30.'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week CE whose premium is nearest 250.'],
            ['Exit', 'A candle closes below SuperTrend, the option\'s stop-loss or trailing stop is hit, or the 15:14 square-off.'],
            ['Stop-loss', '13% under the entry premium; trailing: for every 15% (X) the premium rises, the stop moves up 10% (Y) of the entry premium.'],
            ['Limit', 'Trade window 09:15-15:14, one transaction per day.']] },
        st_rsi_pp_bb: { sub: 'Quantman "ST RSI PP BB with SL" — long NIFTY CE, 3-minute candles on the index', steps: [
            ['Entry rule', 'On a closed 3-min candle of the NIFTY index ALL must hold: close above SuperTrend(10, 2.3), RSI(14) above 70, close above R1 of the traditional day pivots, and close above the upper Bollinger Band (15 candles, multiplier 3).'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week CE whose premium is nearest 250.'],
            ['Exit', 'A candle closes below SuperTrend, the option\'s stop-loss or trailing stop is hit, or the 15:14 square-off.'],
            ['Stop-loss', '15% under the entry premium; trailing: for every 15% (X) the premium rises, the stop moves up 10% (Y) of the entry premium.'],
            ['Re-entry', 'If the option\'s own stop ends a trade, the next candle that still signals buys again (Next Minute).'],
            ['Limit', 'Trade window 09:31-15:14, up to 5 transactions a day, one open at a time.']] },
        st_rsi_pp_bb_fut: { sub: 'Quantman "ST RSI PP BB with SL NIFTY Fut CE" — long NIFTY CE, 5-minute candles on the future', steps: [
            ['Entry rule', 'On a closed 5-min candle of the NIFTY future ALL must hold: close above SuperTrend(10, 1.8), RSI(20) above 68, close above R1 of the traditional day pivots, close above the upper Bollinger Band (20 candles, multiplier 3.3), and close above the candle\'s own open.'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week CE whose premium is nearest 250.'],
            ['Exit', 'A candle closes below SuperTrend, the option\'s stop-loss or trailing stop is hit, or the 15:14 square-off.'],
            ['Stop-loss', '13% under the entry premium; trailing: for every 13% (X) the premium rises, the stop moves up 10% (Y) of the entry premium.'],
            ['Re-entry', 'If the option\'s own stop ends a trade, the next candle that still signals buys again (Next Minute).'],
            ['Limit', 'Trade window 09:15-15:14, up to 5 transactions a day, one open at a time.']] },
        st_rsi_cpr_bb_sx: { sub: 'Quantman "ST RSI CPR BB with SL Sensex CE" — long SENSEX CE, 5-minute candles on the index', steps: [
            ['Entry rule', 'On a closed 5-min candle of the SENSEX index ALL must hold: close above SuperTrend(10, 1.5), RSI(14) above 70, close above R1 of today\'s Demark CPR, that CPR not wide (width under 0.35 %), and close above the upper Bollinger Band (20 candles, multiplier 2.5).'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week SENSEX CE whose premium is nearest 500.'],
            ['Exit', 'A candle closes below SuperTrend, the option\'s stop-loss or trailing stop is hit, or the 15:14 square-off.'],
            ['Stop-loss', '17% under the entry premium; trailing: for every 15% (X) the premium rises, the stop moves up 10% (Y) of the entry premium.'],
            ['Re-entry', 'If the option\'s own stop ends a trade, the next candle that still signals buys again (Next Minute).'],
            ['Limit', 'Trade window 09:15-15:14, up to 5 transactions a day, one open at a time.']] },
        st_touch_break: { sub: 'DEFAULT: SuperTrend(10, 2), BUY (CE) only, Bounce setup, stop when a candle closes under the line — any timeframe, any day', steps: [
            ['Trend', 'SuperTrend(10, 2) under the price (green line) is an uptrend. The default takes BUY only, so only uptrends are traded, and the order is the current-week CE at the strike nearest the premium.'],
            ['Touch candle', 'Any closed candle in that uptrend whose LOW reaches the SuperTrend line while it still CLOSES above it — a long lower wick tagging the line.'],
            ['Entry (Bounce)', 'The NEXT candle trades above the touch candle\'s HIGH, i.e. the move leaves the line to the upside. BUY at that level (the open if it gaps over it), priced on the option at the minute the level was crossed.'],
            ['Exit / stop', 'There is no target. The trade rides the trend until a candle CLOSES below the SuperTrend line (the flip) — out at that close. A trade whose entry candle itself closes under the line is out at that close, and anything still open leaves at the 15:14 square-off.'],
            ['Option stop', 'The option\'s own stop-loss / trailing stop (off by default) can end the trade sooner. The next setup after that minute is then taken again (up to Max Trades / Day, default 5).'],
            ['Other settings', 'Direction Both adds the mirror SELL (PE) on downtrend lines. Setups: Through takes a break of the touch candle\'s far side on which the SuperTrend flips (a long as a downtrend turns); Bounce + Through takes both. Stop "touch" exits as soon as price trades through the previous line. Min wick % / min break-body % (off) are the "long wick" and "strong candle" filters; the body filter reads the break candle\'s close, so it is a study filter.'],
            ['Chart below', 'An illustration of the rule on any session — it opens on the latest day with a signal and uses the symbol, timeframe and settings on the page (Find Best Params\' Default button saves a row as your page default). Orange ● = touch candle, ▲ = entry, ▼ = exit with its index points. Pick any other day from the boxes above the chart.']] },
        st_all_indicators: { sub: 'ALL Simple Trader indicators in one rule — long NIFTY CE, 3-minute candles on the index', steps: [
            ['Entry rule', 'On a closed 3-min candle of the NIFTY index ALL the ticked indicators must agree: close above SuperTrend(10, 2) and EMA(200), RSI(14) between 60 and 85, CCI(20) above 100, Williams %R(14) above -30, close above the upper Bollinger Band(20, 2), close above R1 of today\'s Traditional pivots, and that CPR narrow (width under 0.2 %). Untick an indicator to drop it from the rule.'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week CE whose premium is nearest 250.'],
            ['Exit', 'A candle closes below SuperTrend (Stop: flip), or — Stop: touched — the index trades through the previous candle\'s SuperTrend line, sold that minute; else the option\'s stop-loss or trailing stop, or the 15:14 square-off. With SuperTrend unticked only the stops and the square-off end a trade.'],
            ['Stop-loss', '15% under the entry premium; trailing: for every 15% (X) the premium rises, the stop moves up 10% (Y) of the entry premium.'],
            ['Re-entry', 'If the option\'s own stop ends a trade, the next candle that still signals buys again (Next Minute).'],
            ['Limit', 'Trade window 09:15-15:14, up to 5 transactions a day, one open at a time.']] },
        simple_trader_full: { sub: 'Every option of Simple Trader 1-7 in one rule', steps: [
            ['Entry rule', 'On a closed candle ALL the ticked indicators must agree. For a CE: close above SuperTrend and the EMA, RSI between its two levels, CCI and Williams %R above theirs, close above the upper Bollinger Band and above R1, and a CPR narrower than its limit. A PE is the exact mirror.'],
            ['5-day average', 'PE only: a PE is bought only while NIFTY closes under its average close of the last 5 sessions. CE and PE: a CE also needs a close over it.'],
            ['Extra filters', 'Off unless set: the higher-timeframe SuperTrend must agree, and the candle must close the trade\'s way.'],
            ['Entry', 'At the NEXT candle\'s open: buy the CE or PE whose premium is nearest the Option Premium box.'],
            ['Exit', 'SuperTrend (its flip or its touch), RSI back through the exit level, or whichever comes first; else the option\'s stop-loss, trailing stop or profit lock (once it is up the first %, the stop rests at the second), or the square-off.'],
            ['Re-entry', 'If the option\'s own stop ends a trade, the next candle that still signals buys again.'],
            ['Limit', 'The Window boxes and Max Entries / Day; one trade open at a time.']] },
        st_rsi_cpr_bb_wr_sx: { sub: 'Quantman "ST RSI CPR BB WR with SL SX2 CE" — long SENSEX CE, 5-minute candles on the index', steps: [
            ['Entry rule', 'On a closed 5-min candle of the SENSEX index ALL must hold: close above SuperTrend(10, 1.5), RSI(14) above 68 and below 80, Williams %R(14) above -10, close above R1 of today\'s Traditional CPR, that CPR narrow (width under 0.2 %), and close above the upper Bollinger Band (20 candles, multiplier 2.5).'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week SENSEX CE whose premium is nearest 500.'],
            ['Exit', 'A candle closes below SuperTrend, the option\'s stop-loss or trailing stop is hit, or the 15:14 square-off.'],
            ['Stop-loss', '15% under the entry premium; trailing: for every 15% (X) the premium rises, the stop moves up 10% (Y) of the entry premium.'],
            ['Re-entry', 'If the option\'s own stop ends a trade, the next candle that still signals buys again (Next Minute).'],
            ['Limit', 'Trade window 09:15-15:14, up to 5 transactions a day, one open at a time.']] },
        st_rsi_cci_wr_pp_bb_fut: { sub: 'Quantman "ST RSI CCI WR PP BB With SL NIFTY Fut CE" — long NIFTY CE, 3-minute candles on the future', steps: [
            ['Entry rule', 'On a closed 3-min candle of the NIFTY future ALL must hold: close above SuperTrend(10, 2), RSI(14) above 78, CCI(20) above 280, Williams %R(14) above -15, close above R1 of the traditional day pivots, and close above the upper Bollinger Band (20 candles, multiplier 3).'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week CE whose premium is nearest 250.'],
            ['Exit', 'A candle closes below SuperTrend, the option\'s stop-loss is hit, or the 15:14 square-off.'],
            ['Stop-loss', '15% under the entry premium; no trailing stop on this run.'],
            ['Re-entry', 'If the option\'s own stop ends a trade, the next candle that still signals buys again (Next Minute).'],
            ['Limit', 'Trade window 09:15-15:14, up to 5 transactions a day, one open at a time.']] },
        st_ema_rsi_cci: { sub: 'Quantman "ST EMA RSI CCI WR CPR BB with SL" — short NIFTY PE, 3-minute candles', steps: [
            ['Entry rule', 'On a closed 3-min candle ALL must hold: close below SuperTrend(10, 2) and EMA(200), RSI(20) below 30, CCI(20) below -200, Williams %R(14) below -85, close below the lower Bollinger Band(20, 2), close below S1 of today\'s CPR, and that CPR is narrow (width under 0.2 %).'],
            ['Entry', 'At the NEXT candle\'s open: buy 1 lot of the current-week PE whose premium is nearest 250.'],
            ['Exit', 'A candle closes with RSI(20) above 45, the option\'s stop-loss or trailing stop is hit, or the 15:14 square-off.'],
            ['Stop-loss', '15 % under the entry premium; trailing: for every 5 % (X) the premium rises, the stop moves up 5 % (Y) of the entry premium.'],
            ['Limit', 'Trade window 09:15-15:14, up to 5 transactions a day, one open at a time.']] },
        hilega_milega: { sub: 'RSI(9) with a green EMA(3) and red volume-weighted MA(21) on the RSI', steps: [
            ['Bull zone', 'RSI above 50, the red line above 50 and under the RSI. (Bear zone is the mirror.)'],
            ['Signal', 'Once the zone turns on, the first candle that closes beyond the previous candle\'s High (long) / Low (short) within the window.'],
            ['Entry', 'Next candle\'s open.'],
            ['Stop', 'The signal candle\'s Low (long) / High (short), usually on a candle CLOSE.'],
            ['Exit', 'Stop, optional target, red line leaving the zone (or RSI dropping to green line), or the square-off unless positional.']] },
        ma_htf: { sub: '11/21 moving-average cross, only with the higher-timeframe trend', steps: [
            ['Cross', 'Fast SMMA(11) crosses slow SMMA(21).'],
            ['Filter', 'Only take it if price is on the same side of the higher-timeframe MA(21).'],
            ['Confirm', 'Within a few candles, a candle closes beyond all three lines with the cross still intact. Otherwise the move is skipped as already run.'],
            ['Entry', 'Next candle\'s open (not before 09:30).'],
            ['Exit', 'Fixed stop in points, opposite cross, or square-off. Optional trailing stop and partial booking.']] },
        hull_suite: { sub: 'Three Hull MAs: 200 trend, 100 pullback, 50 trigger — trade the candle break', steps: [
            ['Lines', 'Hull MA 200 (trend), 100 (pullback) and 50 (trigger) on the chart\'s close (5-minute by default).'],
            ['Agree', 'Long only when the medium and fast lines are rising and price is above the slow one (and, by default, the slow line rising too). If the lines disagree the market is flat: no trade. Shorts mirror.'],
            ['Pullback', 'In the last few candles price came back near the medium (100) line.'],
            ['Signal', 'The first candle to close above all three lines (below, for a short).'],
            ['Entry', 'When price breaks that candle\'s High (long) / Low (short) within the next few candles; trading through the stop first cancels it.'],
            ['Exit', 'Stop at the signal candle\'s other end, target 1.5 × that risk, or the 15:15 square-off. Fills are walked on 1-minute bars.']] },
        oi_momentum: { sub: 'Buy the slightly-ITM NIFTY CE / PE when its candle, the premiums and the OI all agree (Prabhakaran Sir)', steps: [
            ['Strikes', 'At 09:20 (first 5-minute candle closed) the NIFTY close, rounded to 100, is ATM. The day watches ATM −200 … +200 (five strikes) and trades the CE one strike at/below the close and the PE at/above it. Fixed for the day; the first candle is ignored.'],
            ['Premium', 'The five calls\' premiums added up, % change since 09:20, and the same for the puts. Buying the CE needs calls ≥ +5 % and puts ≤ −5 % (the PE the reverse). Both rising = no trade.'],
            ['OI', 'Open interest added since 09:20 on the five strikes: for a CE buy the puts\' share of it must be ≥ 55 % (calls\' share for a PE buy). A side being unwound counts the other way.'],
            ['Candle', 'On the option\'s own 5-minute chart the candle that just closed is green, its upper wick ≤ 40 % of its range, its range ≤ 3 × ATR(14) (his setting with VIX up; 1.5 when quiet, 0 in the box = by VIX), above SuperTrend (5, 1.5) and VWAP, closes above the previous candle\'s high, and 2 of the last 3 candles did the same.'],
            ['Direction', 'His index-contributor check: a CE only while NIFTY trades above yesterday\'s close, a PE only while below (Index side box). Once a trade of the day has won, no new trade that day (Stop after a win box).'],
            ['Filters', 'India VIX ≥ 10; signal candle closes by 14:45. S/R Blocker: no entry with a previous-day high/low (either option) or today\'s open within 1 ATR above — by default switched on once a trade of the day misses its target. A second trade on a side needs a pullback candle first.'],
            ['Entry', 'At the open of the next candle, on the option (1-minute bars from ICICI Breeze, OI included).'],
            ['Exit', 'Fixed stop = fill − 3 × ATR(14) of the 5-minute candles. Trailing stop = fixed stop + (highest high of the 5-minute candles completed since entry − fill): it moves only after a candle closes and never down. Target = fill + (VIX − 10) × 70 % × the 5-minute ATR(14), capped at 200 pts (15 when VIX < 13), pulled 10 under a previous-day high/low of either option in the way. At 95 % of the target the stop jumps to 90 %. Square-off 15:15. All on a touch.']] },
        cpr_stack: { sub: 'Three CPRs touching (or very near), the current one narrow → a close through R1 + the previous high (S1 + low), SuperTrend stop', steps: [
            ['CPR', '5 min reads the DAILY CPRs, 1 hour the WEEKLY CPRs. Each from the period before: pivot = (H + L + C) ÷ 3, BC = (H + L) ÷ 2, TC = 2 × pivot − BC. Width = |TC − BC| ÷ pivot.'],
            ['Stack', 'The current CPR (today\'s on 5 min, this week\'s on 1 hour) touches the previous one and the previous one touches the one before — the zones overlap or sit within Very near % of each other. Today\'s width is below Narrow %, the other two any width. Exclude if more than 3: the CPR before them touching as well (4+ in a row) skips the day.'],
            ['Entry', 'Breakout (default): on a day the stack qualifies, a candle CLOSING above both R1 (2 × pivot − previous low) and the previous high → BUY the CE; below both S1 (2 × pivot − previous high) and the previous low → SELL, i.e. buy the PE. The candle before closed on the near side. 5 min: the daily R1 / S1 and the previous DAY\'s high / low. 1 hour: the weekly R1 / S1 and the previous WEEK\'s high / low. With "SuperTrend on the trade\'s side" a BUY also needs the close above the SuperTrend line (SELL below).'],
            ['Reversal (Entry box)', 'The first rule, kept as a choice. BUY: a candle coming from above the CPR (the one before closed above it) trades into it and closes back above the top. SELL: from below, trades up into it and closes back under the bottom. With "SuperTrend on the trade\'s side", a BUY needs the close above the SuperTrend line, a SELL below.'],
            ['Timing', 'At that candle\'s close (5 min or 1 hour candles), first signal from Entries from to Entries until, Trades a day at most, one at a time.'],
            ['Exit', 'SL: a candle closing beyond SuperTrend (10, 3) on the same candles. Optional target R:R × (entry − the line at entry), touched on 1-minute bars. 5 min: square-off 15:15. 1 hour is POSITIONAL: no square-off, held across days until the SuperTrend stop or the target; the option is bought on an expiry at least one session away and rolled to the next one if the trade is still on at expiry. Entry and exit are on the symbol\'s own option: CE for a BUY, PE for a SELL — ≈₹250 (NIFTY) / ≈₹500 (BANKNIFTY, SENSEX), the ATM strike for the other indices and every F&O stock. ₹ = premium points × lot × lots − brokerage.']] },
        renko_supertrend: { sub: 'SuperTrend worked out on Renko bricks, traded on the normal candles at real prices', steps: [
            ['Bricks', 'Built from the closes of the 3 or 5-minute candles. A new brick prints when a close is one full brick beyond the last one; turning round takes two. Brick size = Brick % of the previous session\'s close (0.1 % ≈ 25 NIFTY points), fixed before the day starts. Moves smaller than a brick change nothing.'],
            ['SuperTrend', 'The usual SuperTrend, but its length counts bricks and its high / low are the brick\'s two ends. The line moves only when a brick prints.'],
            ['Entry', 'At the close of the candle that turns SuperTrend: green → BUY the CE, red → SELL, i.e. buy the PE. With "Flip + pullback" also when the bricks turn back to the trend\'s colour after going against it. The fill is that candle\'s close, never the brick\'s own price.'],
            ['Entry filters (optional)', 'Yesterday\'s range: BUY only above yesterday\'s high, SELL only below its low. Max ADX: only while ADX(14) on 5-minute candles is under the box, so a trend just starting. 5-day stretch: skip a BUY when yesterday already closed over its 5-day average (a SELL when under). A skipped signal uses none of the day\'s trades.'],
            ['Exit', 'SuperTrend turning against the trade, or that many bricks in a row against it (if set), at a candle\'s close. An optional target in bricks is touched on 1-minute bars, an optional stop is read on the option\'s premium. Lock: once the option is up that %, its stop moves just over the buy price, so a good trade does not end as a loss. Majority of 5 sets: five sets of bricks, started a fifth of a brick apart, and the trade follows what at least three of them say. Brick start: each brick stands on the one before, so another starting level changes them all; Find Best Params runs five and ranks on the middle result. Square-off 15:15. A turn can close one trade and open the opposite one at the same close.'],
            ['Booked on', 'The symbol\'s own option: ≈₹250 (NIFTY) / ≈₹500 (BANKNIFTY, SENSEX), the ATM strike for the others. ₹ = premium points × lot × lots − brokerage. Trades with no option candles yet are left out and counted in the message.']] },
        rsi_vwap: { sub: 'SMA 6 / VWAP and RSI 14 / its EMA touching on NIFTY, the CE and the PE at once, 09:20-15:00', steps: [
            ['Charts', 'NIFTY index, the CE and the PE on 5-minute candles, each with SMA 6, VWAP, RSI 14 and the RSI\'s smoothing line (EMA 14). The lines run over the previous session too, as on TradingView. The index has no volume, so its VWAP is the equal-weight session average.'],
            ['Strikes', 'The first 5-minute candle\'s close (09:15-09:19): the CE is the 100 below it, the PE the 100 above — 25,880 → 25800 CE and 25900 PE — on the running weekly.'],
            ['Touch', 'SMA 6 and VWAP cross (or are within Touch %), and RSI and its MA cross (or are within RSI touch points), on the same candle or one candle apart — on ALL three charts. Checked at the close of every candle from Signal from (09:20, buy at 09:25) to Signal until (15:00, buy at 15:05); the first close where all three agree is the trade.'],
            ['Which option', 'Auto: the one turning up at that close — its close above its SMA 6 and its RSI above its MA. Both or neither → no trade that day.'],
            ['Entry', 'At the open of the next minute, on the option (1-minute bars from ICICI Breeze; the running weekly from Kite / Fyers).'],
            ['Exit', 'A 5-minute option candle closing below its SMA 6 (at that close). A fixed stop 20 points under the fill that trails: each +20 points of best premium lifts it 20 (+20 → cost, +40 → +20 …), touched on 1-minute bars, a gap at the open. Square-off 15:15. ₹ = premium points × lot × lots − brokerage.']] },
        btst_momentum: { sub: 'NIFTY or SENSEX weekly option that is up in the morning, carried overnight and sold the next session (from Sanket Thakar, Upsurge Club)', steps: [
            ['Idea', 'NIFTY has gained mostly between one day\'s close and the next day\'s open, not during the day. So an option that is already running is bought and carried to the next morning.'],
            ['Pick', 'At 09:20, on the weekly expiry: the CE and the PE whose premium is nearest ₹62.5. It must be between ₹50 and ₹75, else that side is not traded that day. Nothing is bought yet. SENSEX (not in the video) uses ₹165 to ₹245: its options cost about 3.3 times as much for the same distance.'],
            ['Buy', 'Whichever option goes up enough on that price before 10:30: 50 % on NIFTY (₹60 → bought at ₹90), 20 % on SENSEX. The video buys at 50 % at any time that day. Both can be bought on the same day. If neither rises that much there is no trade.'],
            ['Stop loss', '50 % under the buy price (₹90 → ₹45), that day and the next morning. An opening price already under the stop is the price it is sold at.'],
            ['Exit', 'No target. Sold on the next session whatever the price: 09:20 on NIFTY, 11:15 on SENSEX (09:25 in the video).'],
            ['Expiry day', 'The video does not say. An option expiring today cannot be sold tomorrow, so SENSEX takes next week\'s option and NIFTY does not trade that day. The box can also take the expiring one and sell it at the close.'],
            ['Filters', 'Not from the video, set 0 to switch off. When the option reaches its buy price, the buy is skipped if the index is still more than 1 % below yesterday\'s high (CE) or above yesterday\'s low (PE), or more than 0.5 % on the wrong side of its 5-day average. That side is then done for the day. Such buys are mostly a short bounce against the move.'],
            ['VIX', 'Not from the video. The buy is also skipped while India VIX is more than 5 % above its 10-day average: options are then dear and often fall back.'],
            ['Both', '🧩 Combined runs NIFTY and SENSEX, each on its own settings, and shows each alone and both as one account.'],
            ['Big winner', 'Not from the video. An option already up 150 % at 15:25 is sold then instead of being carried: that profit was given back overnight more often than it grew. This is only a few trades a year.'],
            ['Costs', 'Slippage 0.5 % on the buy and again on the sale, as in the video, then brokerage. ₹ = premium points × lot × lots. Prices are 5-minute bars from ICICI; days whose prices are not saved yet are left out and counted.']] },
        range_break_ha: { sub: 'The first 10 minutes set the range; a breakout is bought only after two confirmations (Raj Arora, Upsurge Club)', steps: [
            ['Idea', 'The first minutes swing both ways and hit stops on both sides. So nothing is bought at 09:15: wait to see how far buyers and sellers got, then join the side that goes further.'],
            ['Stocks', 'The video uses a shortlist: pre-market gainers and losers, news, or five to ten favourites that move a lot. Here: the 3 F&O stocks that opened furthest from yesterday\'s close, up or down, or your own list.'],
            ['Range', 'The highest and lowest price of the first 10 minutes, 09:15 to 09:25.'],
            ['Signal candle', 'The first 5-minute Heikin-Ashi candle that closes outside the range: above for a buy, below for a sell. If a later 5-minute candle closes back inside, it is cancelled.'],
            ['Confirmation', 'A 1-minute Heikin-Ashi candle that closes beyond the signal candle\'s high (buy) or low (sell).'],
            ['Entry', 'When the price trades just past that 1-minute candle (0.04 %, ₹1 on a ₹2,600 stock). One trade a stock a day. If the stop is hit before the entry, wait for a new signal candle.'],
            ['Stop loss', 'Just past the other end of the signal candle. That distance is 1R.'],
            ['Exit', 'At 1R profit the stop moves to cost, at 2R to 1R, at 3R to 2R, and so on. No fixed target (box). Square-off 15:15.'],
            ['Option', 'Everything is read on the stock\'s own chart. The order is its ATM call for a buy and ATM put for a sell, at the prices of those minutes. Trades with no option price are left out and counted.'],
            ['Not in the video', 'How to rank the gainers and losers, the last entry time and the square-off time. Booking half at 1R is mentioned there but not built here, nor are the extra filters of the paid course.'],
            ['Costs', '₹ = option points × lot × lots, less brokerage. With "Price on Options" off: stock points × lot, less futures charges. No slippage in either.']] },
        one_min_scalp: { sub: 'Sell a NIFTY weekly option when a 1-minute dip or bounce runs against the trend (Darshan Rathod, Lemonn)', steps: [
            ['Idea', 'NIFTY is above its 200-minute average but has just dipped hard: the dip usually ends, so a put is sold. Below the average after a sharp bounce, a call is sold. The option also loses value with time, which helps the seller.'],
            ['Sell a put', 'On NIFTY\'s 1-minute chart, one candle closes with the price above SMA 200, RSI 14 under 35 and ADX over 15.'],
            ['Sell a call', 'The mirror: price below SMA 200, RSI over 65, ADX over 15.'],
            ['Strike', '100 points in the money from the nearest 50: the call 100 below, the put 100 above. One option, no hedge.'],
            ['Expiry', 'Puts sold on Friday, Monday or Tuesday and calls sold on Monday or Tuesday use next week\'s expiry; other days use this week\'s. Those days fit a Tuesday expiry. Before September 2025, when NIFTY expired on Thursday, the same number of days before expiry is used.'],
            ['Stop loss', '10 % above the price sold at (sold at ₹100 → ₹110). Once the option has fallen 20 % (₹80), the stop moves to the price sold at.'],
            ['Target', '40 % below the price sold at (₹60). RSI reaching the other side is not an exit.'],
            ['Time', 'In the video: first trade at 09:30, none after 15:00, everything closed at 15:24.'],
            ['Sell, Buy or both', 'The video only sells. Buy takes the same signal by buying the other option, also 100 points in the money: a call after a dip above the average, a put after a bounce below it. Stop, target, cost and trail are then percentages of the price paid. Sell + Buy does both at every signal, each with one position at a time. The extra filters were chosen on selling.'],
            ['Extra filters', 'The Settings box switches between these and the video\'s own numbers. Six boxes are not from the video; 0 turns one off. Then Trail by: after the stop is at cost it follows the option down, so part of a bigger gain is kept. Max Loss: the stop is never more than 50 points away. Min Distance from SMA: NIFTY must be clearly on one side of the average. Min Day Range: NIFTY must already have moved half of a usual day. Wait After a Loss: 15 minutes without a new sale. Skip If VIX Is Up: no sale while India VIX is higher than 8 minutes ago, because options are getting dearer. The last sale is also earlier (14:45) and the close later (15:28).'],
            ['Index', 'The video trades NIFTY only. SENSEX runs the same rule on SENSEX weekly options (from 27 May 2024; 300 points in the money, stop at most 165 points). Both runs the two as one account, each with one position at a time, so capital is counted twice.'],
            ['Not in the video', 'One position at a time. After an exit the next candle that still qualifies sells again; the Trade Again box can ask for a new RSI cross instead. The option is sold at the open of the minute after the signal. A minute that touches both stop and target counts as the stop.'],
            ['Risk', 'A sold option can lose more than the stop says when price jumps past it: the fill is then the next price traded.'],
            ['Costs', '₹ = option points × lot × lots, less brokerage. Slippage is 0 unless you set it, and with this many small trades it matters a lot. Prices are ICICI\'s 1-minute candles; days not saved yet are left out and counted.']] },
        index_contrib: { sub: 'NIFTY Index Contribution at 09:20 → the top 5 stocks of the winning side, bought on their ATM options', steps: [
            ['Points', 'Each NIFTY 50 stock\'s points = its weight in the index × (price − its 09:15 candle close) — the Index Contributors page\'s Intraday mode. Weights are fitted on the 4 sessions before each week. A day with any NIFTY stock missing its minutes is skipped.'],
            ['Side', 'At Decide at (09:20 = stockmojo\'s 9:20 reading, the 09:20 minute\'s close included, so decided at 09:21:00): green line (sum of positive points) on top → the positive side, CE; red line on top → the negative side, PE. Min lead = the gap needed, else no trade that day.'],
            ['Stocks', 'The top 5 contributors of that side by points.'],
            ['Entry', 'Each stock\'s first 5-minute candle of the day (09:15-09:19) is the reference; the rest of the next candle, 09:21-09:24 (from the decision on), must trade above its high (CE) / below its low (PE) — filled at that level on the 1-minute bar that crossed it, or at that minute\'s open if it is already past. No break, no trade.'],
            ['Exit', 'On the OPTION PREMIUM (default; "SL / Target on"): SL 10 % under / target 20 % over the premium bought (1 : 2), touched on the option\'s own 1-minute bars, the stop first when one bar reaches both. Or the close of a strong stock candle against the trade (body ≥ 60 % of its range and ≥ 0.1 % of price), or 15:15. "Stock price" puts SL / target on the stock instead (0.5 % / 1 %).'],
            ['Option', 'Booked on the stock\'s ATM CE / PE bought at the entry minute and sold at the exit minute (ICICI option minutes; only cached ones in market hours). ₹ = premium points × lot × lots − brokerage.']] },
        triple_st: { sub: 'Daily rejection candle off SuperTrend (10,3) (10,3.5) (10,4)', steps: [
            ['Trend', 'All three SuperTrends green (BUY) or all three red (SELL), on daily candles.'],
            ['Touch', 'The day\'s low reaches a green line (high reaches a red line), within the touch tolerance, and the day closes beyond all three lines — any candle shape.'],
            ['Signal candle', 'The touch candle if it is strong the trade\'s way (red / green, or a wick into the line ≥ Min Rejection Wick %); otherwise the next such candle (Signal Candle box) that still closes beyond all three lines.'],
        ['Entry', 'Only when a later day trades above the signal candle\'s high (BUY) / below its low (SELL), within Break Within days — past it by Breakout Buffer % (0.5 % default), filled at that buffered level. A day that opens already past it is skipped (or taken at the open, if chosen). No break, no trade. If the entry day closes beyond ANY of the three lines (one turns colour), the trade is out at that close. One trade per stock at a time: a signal while that stock\'s trade is open is ignored.'],
            ['Exit', 'A daily close beyond the (10,4) line — it trails with the trend — or, with a ratio picked, the R:R target. One trade per symbol at a time.']] },
        weekly_cpr_breakout: { sub: 'Stock opens inside weekly CPR, then breaks the first-hour candle', steps: [
            ['Setup', 'The day opens inside the weekly CPR; the CPR is narrow; the first hour is a decent-sized candle that is not already at weekly R3/S3.'],
            ['Direction', 'Red first-hour candle → SELL, green → BUY.'],
            ['Entry', 'After 10:15, when price breaks the first-hour candle\'s High (BUY) or Low (SELL).'],
            ['Stop / Target', 'Stop = candle\'s other end. Target = ratio × the candle\'s range.'],
            ['Exit', 'Stop (wins if both touched in one bar), target, or 15:20. One trade per stock per day.']] },
        atm_straddle: { sub: 'NIFTY ATM short straddle — monthly or weekly', steps: [
            ['Entry', 'Once a month on the Entry Day (last Friday by default; last Mon–Thu or the day after the monthly expiry can be picked) at 15:15 (the session before it if that day is a holiday): SELL the ATM CE and the ATM PE (strike nearest the spot) of NEXT month\'s expiry.'],
            ['Weekly', 'With Expiry = Weekly: once a WEEK on the Entry Day (Mon–Fri, or the session after each weekly expiry), SELL the ATM CE + PE of the first weekly expiry after that day. NIFTY weeklies exist from 11-Feb-2019. Skip one-night trades: no trade in a week whose expiry is the very next session.'],
            ['Target', 'Both legs bought back together once the straddle is up 5% of the premium collected (CE + PE sold).'],
            ['Stop', 'Both legs bought back together once it is down 5% of the premium collected.'],
            ['Check', 'Exit Check sets how often Target, Stop and Profit Lock are read: 1 minute, 3 minutes or 5 minutes, on that span\'s closing price. Find Best Params runs its whole sweep on each of these charts, with its own best rows (≈ = some bars not fetched yet); set to 5 minutes it runs that one only.'],
            ['Fill', 'At that close\'s real prices, so a fast move books past the level. A session\'s first prints are wild, so nothing is read until Open Settle seconds after 09:15 (60 by default). On 5 minutes: at the level itself; if a session opens already past it (an overnight gap), at that open.'],
            ['Adjustment', 'Optional. When NIFTY\'s 5-minute close is the chosen points away from the centre (the sold strike, then the last adjustment\'s ATM): roll the profit leg to the new ATM, re-centre both legs there, or buy the losing side there as a hedge (once a side), or hedge and roll together — up to Max Adjustments a month, never on expiry day. Target / Stop stay on the first premium collected.'],
            ['Wings', 'Optional. Buy the CE Wings points above and the PE Wings points below the sold strike at the entry (an iron fly). The loss is capped at the wing width less the credit; Target / Stop / Lock are % of the net credit.'],
            ['Profit lock', 'Optional. Once the trade is up Lock At % of the premium, a stop rests at Lock To % (0 = break-even) — a winner cannot become a loss.'],
            ['Exit', 'A position trade — no exit time. Only if neither level is hit by expiry does it close at the expiry day\'s last close.']] },
        double_calendar: { sub: 'NIFTY monthly put calendar + call diagonal, held for weeks (The Option School)', steps: [
            ['Entry', 'First session of the month at 09:30. SELL this month\'s CE near 0.38 delta and PE near 0.20 delta; BUY next month\'s CE and PE at the same strikes. 5 lots each. The video sells a 0.30 put and buys the call 100 points higher.'],
            ['Idea', 'The sold month loses value faster than the bought one, so the position earns while NIFTY stays between the two breakevens. In the video the call is bought 100 higher, for more room on the way down.'],
            ['Months left out', 'Not in the video. No trade when this month\'s option volatility is under 0.98 × next month\'s (it would sell the cheaper one and buy the dearer one), or when India VIX is under 13 (too little premium). The volatility rule was chosen on 2022–26 and also held on 2019–21; VIX was rarely under 13 in those earlier years, so that rule is less proven. Set a box to 0 to turn it off.'],
            ['Part booking', 'Off. In the video 2 of the 5 lots are closed at +4% of capital.'],
            ['Decay', 'A sold option down to ₹20 is left alone. The video buys it back and sells one 200 points nearer the market, once a side, then closes that side: set Then to Roll it nearer.'],
            ['Breakeven crossed', 'The trade is held, so a big move can cost more: there is no stop. Set the box to Exit to close there. The two breakevens come from the prices at the entry and are worked out again after a part booking or a roll. The video only calls them "adjustment points" and keeps its rule to the paid course.'],
            ['Exit', 'Everything at +4% of capital (the video: 6%), or 15:15 one session before the sold month\'s expiry (the video holds to the expiry day itself, which needs about three times the margin). The video gives no stop loss; the Stop % box is off.'],
            ['Capital', 'Highest broker margin + max drawdown. Margin follows today\'s Zerodha rules at each month\'s NIFTY, about ₹1 lakh a lot at 25,300. On the sold month\'s expiry day the bought options no longer count as a hedge and it is about three times that. Place the two buys first: selling first needs far more.'],
            ['Reading', 'The rules are read on every 5-minute close. The video reads them once a day at 09:30.']] },
        call_ratio: { sub: 'NIFTY monthly 1:2 call ratio with a far hedge, zero adjustment', steps: [
            ['Entry', 'Last Friday of the month at 15:16, on NEXT month\'s expiry: BUY 1 CE 300 pts above the ATM, SELL 2 CE 300 above that, BUY 1 CE 1,000 above the sold strike.'],
            ['Strikes', 'If NIFTY falling to zero would leave more than 1% of capital as credit, the strikes are too close — move all three out 100 pts and check again. A downside debit above 1% is not traded.'],
            ['Target / Stop', '+2.5% / −3% of the capital on the position\'s mark-to-market.'],
            ['Spot exit', 'Out as soon as NIFTY closes at or above the bought strike — beyond it the extra sold call is naked.'],
            ['Exit', 'Otherwise closed 5 sessions before expiry. Nothing is adjusted in between.']] },
    };
    // ── ST Touch Break: the Logic popup's chart (one session, SuperTrend line, entries / exits) ──

    // Entry → exit drawn as a dashed segment between the two fills, plus the two prices as tags on the
    // right-hand axis (never on the candles, where the old text labels landed on top of them). Only the
    // first few trades get axis tags so a busy day does not stack them.
    function btgDrawTrades(chart, cs, legs) {
        legs.forEach((g, i) => {
            if (g.t1 > g.t0) {
                const seg = chart.addSeries(LightweightCharts.LineSeries, { color: g.win ? '#16a34a' : '#dc2626', lineWidth: 1,
                    lineStyle: LightweightCharts.LineStyle ? LightweightCharts.LineStyle.Dashed : 2,
                    priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
                seg.setData([{ time: g.t0, value: g.p0 }, { time: g.t1, value: g.p1 }]);
            }
            if (i < 3) {
                cs.createPriceLine({ price: g.p0, color: '#2563eb', lineVisible: false, axisLabelVisible: true, title: 'Entry' });
                cs.createPriceLine({ price: g.p1, color: g.win ? '#16a34a' : '#dc2626', lineVisible: false, axisLabelVisible: true, title: 'Exit' });
            }
        });
    }
    let _stbLogicChart = null;
    function stbLogicChartDestroy() {
        if (_stbLogicChart) { try { _stbLogicChart.chart.remove(); } catch (e) { /* already gone */ } _stbLogicChart = null; }
    }
    function stbLogicChartHtml() {
        return '<div style="padding:0 20px 16px;">'
            + '<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:4px 0 8px;font-size:12.5px;">'
            + '<b id="stbLcTitle">Chart</b>'
            + '<select id="stbLcDays" title="Sessions in the last month where this rule took a trade" style="height:26px;"></select>'
            + '<input type="date" id="stbLcDate" style="height:26px;">'
            + '<span id="stbLcInfo" style="opacity:.75;"></span></div>'
            + '<div id="stbLcChart" style="height:380px;width:100%;position:relative;border:1px solid var(--oip-border);border-radius:8px;overflow:hidden;"></div>'
            + '<div style="display:flex;flex-wrap:wrap;gap:14px;margin-top:8px;font-size:11.5px;opacity:.8;">'
            + '<span><span style="color:#f59e0b">●</span> touch candle</span>'
            + '<span><span style="color:#2563eb">▲</span> entry</span>'
            + '<span><span style="color:#16a34a">▼</span> exit (green = win, <span style="color:#dc2626">red</span> = loss)</span></div>'
            + '<div id="stbLcTrades" style="margin-top:8px;font-size:12.5px;line-height:1.7;"></div></div>';
    }
    async function stbLogicChartLoad(date) {
        const info = document.getElementById('stbLcInfo'), box = document.getElementById('stbLcChart');
        if (!box) return;
        const val = (id, d) => document.getElementById(id)?.value || d;
        const num = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
        let sym = (document.getElementById('symbolSearch')?.value || 'NIFTY').trim().toUpperCase();
        if (!sym || sym === 'ALL STOCKS') sym = 'NIFTY';
        const body = { symbol: sym, interval: val('interval', '3minute'),
            direction: val('stbDirection', 'long'), modes: val('stbModes', 'bounce'),
            stop_mode: val('stbStopMode', 'close'), outside_bar: val('stbOutside', 'close'),
            st_period: num('stbStLen', 10), st_mult: num('stbStFactor', 2),
            touch_tol_pct: num('stbTouchTol', 0), min_wick_pct: num('stbMinWick', 0), min_body_pct: num('stbMinBody', 0),
            entry_start: val('stbEntryStart', '09:15'), entry_end: val('stbEntryEnd', '15:14'),
            exit_cutoff: val('stbExitCutoff', '15:15'), max_trades_per_day: num('stbMaxTrades', 5),
            vwap_side: document.getElementById('stbVwap')?.checked ?? false, min_adx: num('stbMinAdx', 0),
            target_rr: num('stbTargetRr', 0), breakeven_rr: num('stbBe', 0), lock_to_rr: num('stbLock', 0),
            trail_atr: num('stbTrail', 0) };
        if (date) body.date = date;
        if (info) info.textContent = 'Loading ' + sym + ' candles…';
        let j;
        try {
            const r = await fetch('/api/backtest/st-touch-break/chart', { method: 'POST',
                headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
            j = await r.json();
        } catch (e) { j = { success: false, error: String(e) }; }
        if (!document.getElementById('stbLcChart')) return;            // popup closed meanwhile
        stbLogicChartDestroy();
        if (!j.success) { box.innerHTML = ''; if (info) info.textContent = j.error || 'Could not load the chart'; return; }

        const dayEl = document.getElementById('stbLcDays'), dateEl = document.getElementById('stbLcDate');
        dayEl.innerHTML = '<option value="">Signal days…</option>'
            + (j.trade_days || []).map(d => `<option value="${d}"${d === j.date ? ' selected' : ''}>${d}</option>`).join('');
        dateEl.value = j.date;
        dayEl.onchange = () => { if (dayEl.value) stbLogicChartLoad(dayEl.value); };
        dateEl.onchange = () => { if (dateEl.value) stbLogicChartLoad(dateEl.value); };
        const p = j.params || {};
        document.getElementById('stbLcTitle').textContent = `${j.symbol} ${j.interval.replace('minute', ' min')} · ${j.date}`;
        if (info) info.textContent = `SuperTrend(${p.st[0]}, ${p.st[1]}) · ${p.direction} · ${p.modes} · stop on ${p.stop_mode} — your page settings`;

        const dark = getComputedStyle(document.body).backgroundColor.match(/\d+/g)?.slice(0, 3).reduce((a, b) => a + +b, 0) < 384;
        const txt = dark ? '#cbd5e1' : '#334155', grid = dark ? 'rgba(148,163,184,.12)' : 'rgba(100,116,139,.15)';
        const chart = LightweightCharts.createChart(box, {
            width: box.clientWidth, height: 380,
            layout: { background: { color: 'transparent' }, textColor: txt },
            grid: { vertLines: { color: grid }, horzLines: { color: grid } },
            timeScale: { timeVisible: true, secondsVisible: false, borderColor: grid },
            rightPriceScale: { borderColor: grid, scaleMargins: { top: 0.12, bottom: 0.16 } },
        });
        const cs = chart.addSeries(LightweightCharts.CandlestickSeries, {
            upColor: '#16a34a', downColor: '#dc2626', borderUpColor: '#16a34a', borderDownColor: '#dc2626',
            wickUpColor: '#16a34a', wickDownColor: '#dc2626' });
        cs.setData(j.candles);
        const ls = chart.addSeries(LightweightCharts.LineSeries, { lineWidth: 2, priceLineVisible: false, lastValueVisible: false,
            crosshairMarkerVisible: false });
        // one colour per point: green while the line is under price (up), red above it (down); a flip leaves a gap-free join
        ls.setData(j.line.map(x => ({ time: x.time, value: x.value, color: x.trend === 1 ? '#16a34a' : '#dc2626' })));

        const times = j.candles.map(c => c.time);
        const snap = (t) => { let lo = 0, hi = times.length - 1, ans = times[0];
            while (lo <= hi) { const m = (lo + hi) >> 1; if (times[m] <= t) { ans = times[m]; lo = m + 1; } else hi = m - 1; } return ans; };
        const fmt = (n) => Number(n).toLocaleString('en-IN', { maximumFractionDigits: 2 });
        const marks = [];
        (j.trades || []).forEach((t, i) => {
            const long = t.type === 'Long';
            if (t.signal_t) marks.push({ time: snap(t.signal_t), position: long ? 'belowBar' : 'aboveBar', shape: 'circle', color: '#f59e0b' });
            marks.push({ time: snap(t.entry_t), position: long ? 'belowBar' : 'aboveBar', shape: long ? 'arrowUp' : 'arrowDown',
                         color: '#2563eb' });
            marks.push({ time: snap(t.exit_t), position: long ? 'aboveBar' : 'belowBar', shape: long ? 'arrowDown' : 'arrowUp',
                         color: (t.pnl || 0) >= 0 ? '#16a34a' : '#dc2626' });
        });
        marks.sort((a, b) => a.time - b.time);
        if (LightweightCharts.createSeriesMarkers) LightweightCharts.createSeriesMarkers(cs, marks);
        btgDrawTrades(chart, cs, (j.trades || []).map(t => ({ t0: snap(t.entry_t), p0: t.entry_price,
            t1: snap(t.exit_t), p1: t.exit_price, win: (t.pnl || 0) >= 0 })));
        chart.timeScale().fitContent();
        _stbLogicChart = { chart };
        const rows = document.getElementById('stbLcTrades');
        rows.innerHTML = (j.trades || []).length
            ? (j.trades || []).map(t => `<div>${t.type === 'Long' ? '🟢' : '🔴'} <b>${t.setup}</b> ${t.entry_time.slice(11, 16)} @ ${fmt(t.entry_price)} → `
                + `${t.exit_time.slice(11, 16)} @ ${fmt(t.exit_price)} · <b class="${(t.pnl || 0) >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(t.pnl || 0) >= 0 ? '+' : ''}${fmt(t.pnl || 0)} pts</b> · ${t.exit_reason || ''}</div>`).join('')
            : '<div style="opacity:.75;">No trade on this session with these settings — pick another from “Signal days”.</div>';
    }
    function stbLogicChartInit() { stbLogicChartLoad(null); }

    // ── Generic Logic chart: every strategy but ST Touch Break (its own, above) ──
    // Candles come from /api/backtest/logic-chart; the entries / exits are the page's last run (lastData),
    // so the picture is the result the Logic text explains. Strategies priced on an option's own candles
    // or run as a portfolio have no index chart to draw on.
    const BT_LOGIC_NO_CHART = {
        option_breakout: 'trades on the option’s own candles, not the index',
        atm_straddle: 'a two-leg monthly straddle, not a single chart',
        btst_momentum: 'trades on the option’s own prices, not the index',
        one_min_scalp: 'sells the option and exits on the option’s own price, not the index',
        double_calendar: 'a four-leg monthly option position, not a single chart',
        call_ratio: 'a three-leg monthly option position, not a single chart',
        swing_momentum: 'a monthly stock portfolio, not a single chart',
    };
    const BT_LOGIC_DAILY = ['ema_pullback', 'hilega_milega', 'weekly_cpr_breakout', 'triple_st'];
    const BT_LOGIC_INTERVAL = { expiry_breakout: '60minute', thirty_min_fakeout: '5minute', second_candle: 'minute' };
    function btgInterval(key) {
        if (BT_LOGIC_DAILY.includes(key)) return 'day';
        return BT_LOGIC_INTERVAL[key] || (document.getElementById('interval')?.value || '5minute');
    }
    const btgDir  = (t) => String(t.direction || t.type || '').toLowerCase();
    const btgLong = (t) => ['buy', 'long'].includes(btgDir(t));
    const btgEpoch = (str) => {
        const m = String(str || '').match(/(\d{4})-(\d{2})-(\d{2})[ T]?(\d{2})?:?(\d{2})?/);
        return m ? Date.UTC(+m[1], +m[2] - 1, +m[3], +(m[4] || 9), +(m[5] || 15)) / 1000 : null;
    };

    // No run on the page yet (or it belongs to another strategy): ask the strategy's own run for its
    // signals over the last couple of weeks, with the page's own settings and index points only. The run
    // button's payload is read through the same capture hook Find Best Params uses, so the filters match;
    // the button's side effects on the results panel are put back straight after.
    const BT_LOGIC_SAMPLE = ['second_candle', 'ma_htf', 'hull_suite', 'hilega_milega',
        'simpler_trader', 'st_ema_rsi_cci', 'st_rsi_pp_bb', 'st_rsi_pp_bb_fut', 'st_rsi_cci_wr_pp_bb_fut',
        'st_rsi_cpr_bb_sx', 'st_rsi_cpr_bb_wr_sx', 'st_all_indicators'];
    function btgCapture(key) {
        if (!BT_LOGIC_SAMPLE.includes(key) || typeof runBtn === 'undefined' || !runBtn) return null;
        const ids = ['loading', 'resultsArea', 'btTradesSection', 'btRightPlaceholder', 'periodBreakdownSection'];
        const snap = ids.map(id => { const el = document.getElementById(id); return [el, el && el.style.display]; });
        let cap = null;
        window._btCapture = (c) => { cap = c; };
        try { runBtn.click(); } finally { window._btCapture = null; }
        snap.forEach(([el, d]) => { if (el) el.style.display = d; });
        try { _hideOptLoader(); } catch (e) { /* none showing */ }
        return cap;
    }
    // the indicator settings the rule is judged on, as the page has them
    const BT_IND_KEYS = ['st_period', 'st_mult', 'rsi_period', 'rsi_level', 'rsi_cap', 'bb_period', 'bb_mult',
        'wr_period', 'wr_level', 'cci_period', 'cci_level', 'ema_period', 'cpr_narrow'];
    function btgIndParams(cap) {
        const out = {};
        if (cap) BT_IND_KEYS.forEach(k => { if (cap.payload[k] != null) out[k] = cap.payload[k]; });
        return out;
    }
    async function btgSampleTrades(key, cap) {
        if (!cap) return null;
        const iso = (d) => d.toISOString().slice(0, 10);
        const end = new Date();
        // a strict rule can go weeks without a signal: widen the look-back until one turns up
        for (const days of (btgInterval(key) === 'day' ? [150, 700] : [14, 120, 500])) {
            const start = new Date(end.getTime() - days * 86400000);
            // index points only: never set off the background option pricing (price_options / option_pnl)
            const body = { ...cap.payload, start_date: iso(start), end_date: iso(end), price_options: false, option_pnl: false };
            const r = await fetch(cap.endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body) });
            const j = await r.json();
            if (!(j.success && Array.isArray(j.trades))) return null;
            if (j.trades.length) return j.trades;
        }
        return [];
    }

    // The indicators the rule reads, drawn the way a chart platform would: price-scale ones over the candles
    // (SuperTrend, Bollinger, EMA, the day's pivot / R1 / S1 and CPR), oscillators in their own panes under
    // them (RSI, Williams %R, CCI) with the rule's own threshold marked.
    function btgDrawIndicators(chart, cs, ind) {
        if (!ind) return;
        const L = LightweightCharts, line = (color, w, pane, extra) => chart.addSeries(L.LineSeries,
            { color, lineWidth: w, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, ...extra }, pane);
        const cfg = ind.cfg || {}, legend = [];
        if (ind.st) {
            const s = line('#16a34a', 2, 0);
            s.setData(ind.st.map(x => ({ time: x.time, value: x.value, color: x.trend === 1 ? '#16a34a' : '#dc2626' })));
            legend.push(`<span style="color:#16a34a">━</span> SuperTrend ${cfg.st.join(', ')}`);
        }
        if (ind.bb_up) {
            [['bb_up', 1], ['bb_lo', 1], ['bb_mid', 0]].forEach(([k, solid]) =>
                line('#2563eb', 1, 0, { lineStyle: solid ? 0 : 2 }).setData(ind[k]));
            legend.push(`<span style="color:#2563eb">━</span> Bollinger ${cfg.bb.join(', ')}`);
        }
        if (ind.ema) {
            line('#f59e0b', 1, 0).setData(ind.ema);
            legend.push(`<span style="color:#f59e0b">━</span> EMA ${cfg.ema}`);
        }
        const lv = ind.levels || {};
        const tag = (price, title, color) => cs.createPriceLine({ price, color, lineWidth: 1, lineStyle: 2,
            axisLabelVisible: true, title });
        ['R1', 'P', 'S1'].forEach(k => { if (lv[k] != null) tag(lv[k], k, '#9333ea'); });
        if (cfg.cpr && lv.TC != null) { tag(lv.TC, 'TC', '#0d9488'); tag(lv.BC, 'BC', '#0d9488'); }
        if (lv.R1 != null) legend.push('<span style="color:#9333ea">┄</span> Pivot · R1 · S1 (prev. day)');
        let pane = 1;
        const osc = (key, color, title, marks) => {
            if (!ind[key]) return;
            const s = line(color, 1, pane, { priceLineVisible: false, title });
            s.setData(ind[key]);
            marks.forEach(([price, c2]) => s.createPriceLine({ price, color: c2, lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: '' }));
            legend.push(`<span style="color:${color}">━</span> ${title}`);
            try { chart.panes()[pane].setStretchFactor(0.3); } catch (e) { /* older build: default split */ }
            pane++;
        };
        if (cfg.rsi) osc('rsi', '#7c3aed', `RSI ${cfg.rsi[0]}`,
            [[cfg.rsi[1], '#16a34a'], ...(cfg.rsi[2] ? [[+cfg.rsi[2], '#dc2626']] : [])]);
        if (cfg.wr) osc('wr', '#0891b2', `Williams %R ${cfg.wr[0]}`, [[cfg.wr[1], '#16a34a']]);
        if (cfg.cci) osc('cci', '#db2777', `CCI ${cfg.cci[0]}`, [[cfg.cci[1], '#16a34a']]);
        const el = document.getElementById('btgLcLegend');
        if (el) el.innerHTML = legend.map(x => `<span>${x}</span>`).join('');
    }
    function btgChartHtml(key) {
        if (BT_LOGIC_NO_CHART[key]) {
            return '<div style="padding:4px 20px 16px;font-size:12.5px;opacity:.75;">No chart for this strategy — it is '
                + BT_LOGIC_NO_CHART[key] + '. Its trades are in the table below the results.</div>';
        }
        return '<div style="padding:0 20px 16px;">'
            + '<div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:4px 0 8px;font-size:12.5px;">'
            + '<b id="btgLcTitle">Chart</b>'
            + '<select id="btgLcDays" title="Sessions where this run took a trade" style="height:26px;"></select>'
            + '<span id="btgLcInfo" style="opacity:.75;"></span></div>'
            + '<div id="btgLcLegend" style="display:flex;flex-wrap:wrap;gap:12px;margin-bottom:6px;font-size:11.5px;opacity:.9;"></div>'
            + '<div id="btgLcChart" style="height:380px;width:100%;position:relative;border:1px solid var(--oip-border);border-radius:8px;overflow:hidden;"></div>'
            + '<div style="display:flex;flex-wrap:wrap;gap:14px;margin-top:8px;font-size:11.5px;opacity:.8;">'
            + '<span><span style="color:#2563eb">▲</span> entry</span>'
            + '<span><span style="color:#16a34a">▼</span> exit (green = win, <span style="color:#dc2626">red</span> = loss)</span></div>'
            + '<div id="btgLcTrades" style="margin-top:8px;font-size:12.5px;line-height:1.7;"></div></div>';
    }
    async function btgChartLoad(key, date) {
        if (BT_LOGIC_NO_CHART[key]) return;
        const info = document.getElementById('btgLcInfo'), box = document.getElementById('btgLcChart');
        if (!box) return;
        const interval = btgInterval(key), daily = interval === 'day';
        let all = ((lastData && lastDataKey === key && lastData.trades) || []);
        let sampled = false;
        const cap = btgCapture(key);
        const indParams = btgIndParams(cap);
        if (!all.length) {
            if (info) info.textContent = 'Looking for this strategy’s latest signals…';
            try { all = (await btgSampleTrades(key, cap)) || []; sampled = all.length > 0; } catch (e) { all = []; }
            if (!document.getElementById('btgLcChart')) return;            // popup closed meanwhile
        }
        all = all.filter(t => t.entry_time && t.exit_time && t.entry_price != null);
        const dayEl = document.getElementById('btgLcDays'), rows = document.getElementById('btgLcTrades');
        const fmt = (n) => Number(n).toLocaleString('en-IN', { maximumFractionDigits: 2 });
        const days = [...new Set(all.map(t => String(t.entry_time).slice(0, 10)))].sort().reverse().slice(0, 60);
        date = date || days[0] || null;
        dayEl.style.display = days.length ? '' : 'none';
        dayEl.innerHTML = days.map(d => `<option value="${d}"${d === date ? ' selected' : ''}>${d}</option>`).join('');
        dayEl.onchange = () => btgChartLoad(key, dayEl.value);
        const first = all.find(t => String(t.entry_time).slice(0, 10) === date) || all[0] || {};
        let sym = (first.symbol || document.getElementById('symbolSearch')?.value || 'NIFTY').trim().toUpperCase();
        if (!sym || sym === 'ALL STOCKS') sym = 'NIFTY';
        if (info) info.textContent = 'Loading ' + sym + ' candles…';
        let j;
        try {
            const r = await fetch('/api/backtest/logic-chart', { method: 'POST',
                headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ symbol: sym, interval, date, params: indParams }) });
            j = await r.json();
        } catch (e) { j = { success: false, error: String(e) }; }
        if (!document.getElementById('btgLcChart')) return;            // popup closed meanwhile
        stbLogicChartDestroy();
        if (!j.success) { box.innerHTML = ''; if (info) info.textContent = j.error || 'Could not load the chart'; return; }
        document.getElementById('btgLcTitle').textContent = `${j.symbol} ${daily ? 'daily' : j.interval.replace('minute', ' min').replace(/^ min$/, '1 min')} · ${j.date}`;
        if (info) info.textContent = !all.length ? 'no signal found in the last 500 days with the page’s settings — latest session shown'
            : (sampled ? 'recent signals with your page settings (index points)' : 'this run’s trades on the chart');

        const dark = getComputedStyle(document.body).backgroundColor.match(/\d+/g)?.slice(0, 3).reduce((a, b) => a + +b, 0) < 384;
        const txt = dark ? '#cbd5e1' : '#334155', grid = dark ? 'rgba(148,163,184,.12)' : 'rgba(100,116,139,.15)';
        const nPanes = ['rsi', 'wr', 'cci'].filter(k => j.indicators && j.indicators[k]).length;
        box.style.height = (380 + nPanes * 110) + 'px';
        const chart = LightweightCharts.createChart(box, {
            width: box.clientWidth, height: box.clientHeight,
            layout: { background: { color: 'transparent' }, textColor: txt },
            grid: { vertLines: { color: grid }, horzLines: { color: grid } },
            timeScale: { timeVisible: !daily, secondsVisible: false, borderColor: grid },
            rightPriceScale: { borderColor: grid, scaleMargins: { top: 0.12, bottom: 0.16 } },
        });
        const cs = chart.addSeries(LightweightCharts.CandlestickSeries, {
            upColor: '#16a34a', downColor: '#dc2626', borderUpColor: '#16a34a', borderDownColor: '#dc2626',
            wickUpColor: '#16a34a', wickDownColor: '#dc2626' });
        cs.setData(j.candles);
        btgDrawIndicators(chart, cs, j.indicators);
        const times = j.candles.map(c => c.time);
        const snap = (t) => { let lo = 0, hi = times.length - 1, ans = times[0];
            while (lo <= hi) { const m = (lo + hi) >> 1; if (times[m] <= t) { ans = times[m]; lo = m + 1; } else hi = m - 1; } return ans; };
        const lo = times[0], hi = times[times.length - 1] + 86400;
        const shown = all.filter(t => (t.symbol || sym).toUpperCase() === j.symbol || !t.symbol).filter(t => {
            const e = btgEpoch(t.entry_time);
            return e != null && (daily ? e >= lo && e <= hi : String(t.entry_time).slice(0, 10) === j.date);
        });
        const marks = [];
        shown.forEach(t => {
            const long = btgLong(t), win = (t.pnl || 0) >= 0;
            marks.push({ time: snap(btgEpoch(t.entry_time)), position: long ? 'belowBar' : 'aboveBar',
                         shape: long ? 'arrowUp' : 'arrowDown', color: '#2563eb' });
            const x = btgEpoch(t.exit_time);
            if (x != null) marks.push({ time: snap(x), position: long ? 'aboveBar' : 'belowBar',
                         shape: long ? 'arrowDown' : 'arrowUp', color: win ? '#16a34a' : '#dc2626' });
        });
        marks.sort((a, b) => a.time - b.time);
        if (LightweightCharts.createSeriesMarkers) LightweightCharts.createSeriesMarkers(cs, marks);
        btgDrawTrades(chart, cs, shown.filter(t => btgEpoch(t.exit_time) != null).map(t => ({
            t0: snap(btgEpoch(t.entry_time)), p0: +t.entry_price, t1: snap(btgEpoch(t.exit_time)), p1: +t.exit_price,
            win: (t.pnl || 0) >= 0 })));
        chart.timeScale().fitContent();
        _stbLogicChart = { chart };
        const clock = (s) => daily ? String(s).slice(0, 10) : String(s).slice(11, 16);
        rows.innerHTML = shown.length
            ? shown.map(t => `<div>${btgLong(t) ? '🟢' : '🔴'} <b>${btgLong(t) ? 'BUY' : 'SELL'}</b> ${clock(t.entry_time)} @ ${fmt(t.entry_price)} → `
                + `${clock(t.exit_time)} @ ${fmt(t.exit_price)} · <b class="${(t.pnl || 0) >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(t.pnl || 0) >= 0 ? '+' : ''}${fmt(t.pnl || 0)}</b> · ${t.exit_reason || t.result || ''}</div>`).join('')
            : `<div style="opacity:.75;">${all.length ? 'No trade from this run in the chart window.' : 'Nothing to mark here — run the backtest over a longer range to find signals.'}</div>`;
    }

    const btLogicBtn   = document.getElementById('btLogicBtn');
    const btLogicModal = document.getElementById('btLogicModal');
    if (btLogicBtn && btLogicModal && strategySelect) {
        document.body.appendChild(btLogicModal);
        const esc = (t) => String(t).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
        let prevOverflow = '';
        const closeLogic = () => {
            btLogicModal.style.display = 'none';
            document.body.style.overflow = prevOverflow;
            stbLogicChartDestroy();
        };
        btLogicBtn.addEventListener('click', () => {
            const key  = strategySelect.value;
            const info = key === 'st_all_indicators' && stFullOn() ? BT_LOGIC.simple_trader_full : BT_LOGIC[key];
            const name = strategySelect.options[strategySelect.selectedIndex]?.textContent || key;
            document.getElementById('btLogicTitle').textContent = name + ' — Logic';
            document.getElementById('btLogicSub').textContent = info ? info.sub : '';
            document.getElementById('btLogicBody').innerHTML = info
                ? '<ol style="margin:0;padding-left:20px;line-height:1.6;font-size:14px;">'
                    + info.steps.map(s => `<li style="margin-bottom:8px;"><b>${esc(s[0])}:</b> ${esc(s[1])}</li>`).join('')
                    + '</ol>'
                    + (info.note ? `<div style="margin-top:10px;font-size:12.5px;opacity:.8;">ℹ️ ${esc(info.note)}</div>` : '')
                : '<p>No explanation written for this strategy yet.</p>';
            const box = btLogicModal.querySelector('.bt-modal-box');
            if (box) box.style.width = 'min(920px, 100%)';
            stbLogicChartDestroy();
            if (key === 'st_touch_break') {
                document.getElementById('btLogicBody').insertAdjacentHTML('beforeend', stbLogicChartHtml());
                stbLogicChartInit();
            } else if (info) {
                document.getElementById('btLogicBody').insertAdjacentHTML('beforeend', btgChartHtml(key));
                btgChartLoad(key, null);
            }
            btLogicModal.style.display = 'flex';
            prevOverflow = document.body.style.overflow;
            document.body.style.overflow = 'hidden';
        });
        document.getElementById('btLogicClose').addEventListener('click', closeLogic);
        btLogicModal.addEventListener('click', (e) => { if (e.target === btLogicModal) closeLogic(); });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && btLogicModal.style.display !== 'none') closeLogic();
        });
    }

    // ── 30-Min Opening Fakeout: Rule popup ─────────────────────────────
    const tmfRuleTrigger = document.getElementById('tmfRuleTrigger');
    const tmfRuleModal   = document.getElementById('tmfRuleModal');
    const tmfRuleClose   = document.getElementById('tmfRuleModalClose');
    if (tmfRuleTrigger && tmfRuleModal) {
        // Re-parent to <body> so the overlay's `position:fixed` is always
        // relative to the real viewport — safe against any ancestor ever
        // gaining a transform/filter/contain, which would otherwise turn
        // "fixed" into "fixed relative to that ancestor" and let the popup
        // scroll away with the page instead of staying put on screen.
        document.body.appendChild(tmfRuleModal);

        let _tmfPrevBodyOverflow = '';
        const openTmfRule = () => {
            tmfRuleModal.style.display = 'flex';
            // Lock background scroll while open so the page underneath can't
            // scroll out from under the overlay.
            _tmfPrevBodyOverflow = document.body.style.overflow;
            document.body.style.overflow = 'hidden';
        };
        const closeTmfRule = () => {
            tmfRuleModal.style.display = 'none';
            document.body.style.overflow = _tmfPrevBodyOverflow;
        };
        tmfRuleTrigger.addEventListener('click', openTmfRule);
        if (tmfRuleClose) tmfRuleClose.addEventListener('click', closeTmfRule);
        tmfRuleModal.addEventListener('click', (e) => { if (e.target === tmfRuleModal) closeTmfRule(); });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && tmfRuleModal.style.display !== 'none') closeTmfRule();
        });
    }

    // ── EMA Confluence Breakout: Rule popup ──────────────────────────────
    const emaRuleTrigger = document.getElementById('emaRuleTrigger');
    const emaRuleModal   = document.getElementById('emaRuleModal');
    const emaRuleClose   = document.getElementById('emaRuleModalClose');
    if (emaRuleTrigger && emaRuleModal) {
        document.body.appendChild(emaRuleModal);
        let _emaPrevBodyOverflow = '';
        const openEmaRule = () => {
            emaRuleModal.style.display = 'flex';
            _emaPrevBodyOverflow = document.body.style.overflow;
            document.body.style.overflow = 'hidden';
        };
        const closeEmaRule = () => {
            emaRuleModal.style.display = 'none';
            document.body.style.overflow = _emaPrevBodyOverflow;
        };
        emaRuleTrigger.addEventListener('click', openEmaRule);
        if (emaRuleClose) emaRuleClose.addEventListener('click', closeEmaRule);
        emaRuleModal.addEventListener('click', (e) => { if (e.target === emaRuleModal) closeEmaRule(); });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && emaRuleModal.style.display !== 'none') closeEmaRule();
        });
    }

    // 30-Min Opening Fakeout investment display
    // 3. Run Backtest
    runBtn.addEventListener('click', async function() {
        const _strat = strategySelect ? strategySelect.value : '';
        if (_strat === 'expiry_breakout') {
            await runExpiryScan();
            return;
        }
        // Backgrounded on the server — see the endpoint's own note. It reports
        // progress instead of blocking, so it cannot ride the shared
        // fetch-and-render path below.
        if (_strat === 'option_breakout') {
            await runOptionBreakout();
            return;
        }
        if (_strat === 'atm_straddle') {
            await runOptionSelling();
            return;
        }
        if (_strat === 'double_calendar') {
            await runDoubleCalendar();
            return;
        }
        if (_strat === 'call_ratio') {
            await runCallRatio();
            return;
        }
        // Also backgrounded: every F&O stock, minutes on a cold cache.
        if (_strat === 'weekly_cpr_breakout') {
            await runWeeklyCprBreakout();
            return;
        }
        if (_strat === 'triple_st') {
            await runTripleSt();
            return;
        }
        if (_strat === 'range_break_ha') {
            await runRangeBreakHa();
            return;
        }
        if (_strat === 'one_min_scalp') {
            await runOneMinScalp();
            return;
        }
        if (_strat === 'index_contrib') {
            await runIndexContrib();
            return;
        }
        if (_strat === 'cpr_stack') {
            await runCprStack();
            return;
        }
        if (_strat === 'renko_supertrend') {
            await runRenkoSt();
            return;
        }
        if (_strat === 'btst_momentum') {
            await runBtstMomentum();
            return;
        }
        if (_strat === 'rsi_vwap') {
            await runRsiVwap();
            return;
        }
        const symbol = symbolSearch.value.toUpperCase();
        if (_strat !== 'swing_momentum' && _strat !== 'thirty_min_fakeout' && !symbol) {
            window.showNotification('Please select a symbol', 'warning');
            return;
        }

        const payload = {
            symbol: symbol,
            start_date: document.getElementById('startDate').value,
            end_date: document.getElementById('endDate').value,
            interval: document.getElementById('interval').value,
        };

        _hideOptLoader();                 // drop any optimiser progress text first
        loading.style.display = 'flex';   // flex so the loader card centres (see .bt-loading)
        resultsArea.style.display = 'none';
        const btTradesSec   = document.getElementById('btTradesSection');
        const btPlaceholder = document.getElementById('btRightPlaceholder');
        const periodSec     = document.getElementById('periodBreakdownSection');
        const smOptPanel    = document.getElementById('smOptimisePanel');
        const tmfOptPanel2  = document.getElementById('thirtyMinFakeoutOptimisePanel');
        if (btTradesSec)    btTradesSec.style.display    = 'none';
        if (btPlaceholder)  btPlaceholder.style.display  = 'none';
        if (periodSec)      periodSec.style.display      = 'none';
        // Keep the Candle Breakout "Best Params" panels visible
        // across a backtest run, but collapse their grids so the results take focus.
        setCollapsed(document.querySelector('#secondCandleOptimisePanel .opt-header'), true);
        setCollapsed(document.querySelector('#optionBreakoutOptimisePanel .opt-header'), true);
        if (smOptPanel)     smOptPanel.style.display     = 'none';
        if (tmfOptPanel2)   tmfOptPanel2.style.display   = 'none';

        try {
            const strat = strategySelect ? strategySelect.value : '';
            let endpoint = null;

            // 2nd 30-Sec Candle breakout
            if (strat === 'second_candle') {
                endpoint = '/api/backtest/second-candle';
                payload.interval     = document.getElementById('interval')?.value || '30second';
                payload.candle_index = parseInt(document.getElementById('scCandleIndex')?.value || 2);
                payload.rr_ratio     = parseFloat(document.getElementById('scRrRatio')?.value || 3);
                const exitTime = (document.getElementById('scExitTime')?.value || '15:25').split(':');
                payload.exit_hour    = parseInt(exitTime[0] || 15);
                payload.exit_minute  = parseInt(exitTime[1] || 25);
                const dir = document.getElementById('scDirection')?.value || 'both';
                payload.enable_long  = dir !== 'short';
                payload.enable_short = dir !== 'long';
                // P&L basis: unticked = NIFTY index points, ticked = the
                // premium of the CE/PE leg the live algo would have bought.
                payload.option_pnl   = document.getElementById('scOptionPnl')?.checked ?? false;
                // Ticked: each leg is priced from the contract's recorded candles in the
                // background (strike nearest ₹250 at entry, as the live algo picks it).
                payload.premium      = 250;
                // ₹ sizing of the option legs: the Lots box, or compounding from the balance.
                payload.lots          = Math.max(1, parseInt(document.getElementById('scLots')?.value || 1));
                payload.lot_value     = Math.max(1, parseFloat(document.getElementById('scLotValue')?.value || 65));
                payload.compounding   = document.getElementById('scCompound')?.checked ?? false;
                payload.start_capital = parseFloat(document.getElementById('scCapital')?.value || 25000);
                payload.per_lot       = parseFloat(document.getElementById('scPerLot')?.value || 0);
            }

            // SuperTrend + BB + RSI + R1, bought as the ≈250 CE; exit on SuperTrend break
            if (strat === 'simpler_trader') {
                endpoint = '/api/backtest/st-bb-rsi';
                // An index buys its ≈premium weekly option; an F&O stock buys the ATM monthly one
                // (the server prices it and ignores the premium box). ALL STOCKS is not one symbol.
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                payload.interval      = document.getElementById('interval')?.value || '3minute';
                payload.premium       = parseFloat(document.getElementById('sbrPremium')?.value || 250);
                payload.price_options = document.getElementById('sbrPriceOptions')?.checked ?? true;
                payload.rsi_period    = parseInt(document.getElementById('sbrRsiLen')?.value || 14);
                payload.st_period     = parseInt(document.getElementById('sbrStLen')?.value || 10);
                payload.st_mult       = parseFloat(document.getElementById('sbrStFactor')?.value || 2);
                payload.bb_period     = parseInt(document.getElementById('sbrBbLen')?.value || 20);
                payload.bb_mult       = parseFloat(document.getElementById('sbrBbMult')?.value || 2);
                payload.bb_offset     = parseInt(document.getElementById('sbrBbOffset')?.value || 0);
                payload.direction     = document.getElementById('sbrDirection')?.value || 'both';
                payload.htf           = document.getElementById('sbrHtf')?.value || 'off';
                payload.lots          = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value     = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding   = document.getElementById('sbrCompound')?.checked ?? false;
                payload.start_capital = parseFloat(document.getElementById('sbrCapital')?.value || 25000);
                payload.per_lot       = parseFloat(document.getElementById('sbrPerLot')?.value || 0);
                payload.require_green = document.getElementById('sbrGreen')?.checked ?? false;
                payload.use_rsi       = document.getElementById('sbrUseRsi')?.checked ?? true;
                payload.use_bb        = document.getElementById('sbrUseBb')?.checked ?? true;
                payload.use_st        = document.getElementById('sbrUseSt')?.checked ?? true;
                payload.use_pivot     = document.getElementById('sbrUsePivot')?.checked ?? true;
                payload.use_wr        = document.getElementById('sbrUseWr')?.checked ?? false;
                payload.wr_period     = parseInt(document.getElementById('sbrWrLen')?.value || 14);
                payload.wr_level      = parseFloat(document.getElementById('sbrWrLevel')?.value ?? -30);
                payload.sl_pct        = parseFloat(document.getElementById('sbrSlPct')?.value || 0);
                payload.tsl_x         = parseFloat(document.getElementById('sbrTslX')?.value || 0);
                payload.tsl_y         = parseFloat(document.getElementById('sbrTslY')?.value || 0);
                payload.rsi_level     = parseFloat(document.getElementById('sbrRsi')?.value || 70);
                payload.rsi_lower     = parseFloat(document.getElementById('sbrRsiLower')?.value || 30);
                payload.entry_start   = document.getElementById('sbrEntryStart')?.value || '09:15';
                payload.entry_end     = document.getElementById('sbrEntryEnd')?.value || '15:14';
                payload.exit_cutoff   = document.getElementById('sbrExitCutoff')?.value || '15:14';
                payload.max_trades_per_day = parseInt(document.getElementById('sbrMaxTrades')?.value || 2);
            }

            // ST + EMA + RSI + CCI + WR + CPR + BB: short index signal, bought as the ≈250 PE with a premium SL / TSL
            if (strat === 'st_ema_rsi_cci') {
                endpoint = '/api/backtest/st-ema-rsi-cci';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const sev = (id, d) => document.getElementById(id)?.value || d;
                const sen = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = sev('interval', '3minute');
                payload.premium        = parseFloat(sev('secPremium', 250));
                payload.price_options  = document.getElementById('secPriceOptions')?.checked ?? true;
                payload.direction      = sev('secDirection', 'short');
                payload.st_period      = sen('secStLen', 10);
                payload.st_mult        = sen('secStFactor', 2);
                payload.ema_period     = sen('secEmaLen', 200);
                payload.rsi_period     = sen('secRsiLen', 20);
                payload.rsi_entry      = sen('secRsiEntry', 30);
                payload.rsi_exit       = sen('secRsiExit', 45);
                payload.cci_period     = sen('secCciLen', 20);
                payload.cci_level      = sen('secCciLevel', -200);
                payload.wr_period      = sen('secWrLen', 14);
                payload.wr_level       = sen('secWrLevel', -85);
                payload.bb_period      = sen('secBbLen', 20);
                payload.bb_mult        = sen('secBbMult', 2);
                payload.cpr_narrow     = sen('secCprNarrow', 0.2);
                payload.use_cpr_narrow = document.getElementById('secUseCprNarrow')?.checked ?? true;
                payload.sl_pct         = sen('secSlPct', 0);
                payload.tsl_x          = sen('secTslX', 0);
                payload.tsl_y          = sen('secTslY', 0);
                payload.entry_start    = sev('secEntryStart', '09:15');
                payload.entry_end      = sev('secEntryEnd', '15:14');
                payload.exit_cutoff    = sev('secExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(sev('secMaxTrades', 5));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding    = document.getElementById('secCompound')?.checked ?? false;
                payload.start_capital  = sen('secCapital', 25000);
                payload.per_lot        = sen('secPerLot', 0);
            }

            // ST + RSI + PP + BB: long index signal, bought as the ≈250 CE with a premium SL / TSL
            if (strat === 'st_rsi_pp_bb') {
                endpoint = '/api/backtest/st-rsi-pp-bb';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const sev = (id, d) => document.getElementById(id)?.value || d;
                const sen = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = sev('interval', '3minute');
                payload.premium        = parseFloat(sev('srpPremium', 250));
                payload.price_options  = document.getElementById('srpPriceOptions')?.checked ?? true;
                payload.direction      = 'long';
                payload.st_period      = sen('srpStLen', 10);
                payload.st_mult        = sen('srpStFactor', 2.3);
                payload.rsi_period     = sen('srpRsiLen', 14);
                payload.rsi_level      = sen('srpRsiLevel', 70);
                payload.bb_period      = sen('srpBbLen', 15);
                payload.bb_mult        = sen('srpBbMult', 3);
                payload.sl_pct         = sen('srpSlPct', 0);
                payload.tsl_x          = sen('srpTslX', 0);
                payload.tsl_y          = sen('srpTslY', 0);
                payload.entry_start    = sev('srpEntryStart', '09:31');
                payload.entry_end      = sev('srpEntryEnd', '15:14');
                payload.exit_cutoff    = sev('srpExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(sev('srpMaxTrades', 5));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding    = document.getElementById('srpCompound')?.checked ?? false;
                payload.start_capital  = sen('srpCapital', 25000);
                payload.per_lot        = sen('srpPerLot', 0);
            }

            // ST + RSI + PP + BB + green candle: long NIFTY-future signal, bought as the ≈250 CE with a premium SL / TSL
            if (strat === 'st_rsi_pp_bb_fut') {
                endpoint = '/api/backtest/st-rsi-pp-bb-fut';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const sev = (id, d) => document.getElementById(id)?.value || d;
                const sen = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = sev('interval', '5minute');
                payload.premium        = parseFloat(sev('srfPremium', 250));
                payload.price_options  = document.getElementById('srfPriceOptions')?.checked ?? true;
                payload.direction      = 'long';
                payload.require_green  = document.getElementById('srfGreen')?.checked ?? true;
                payload.st_period      = sen('srfStLen', 10);
                payload.st_mult        = sen('srfStFactor', 1.8);
                payload.rsi_period     = sen('srfRsiLen', 20);
                payload.rsi_level      = sen('srfRsiLevel', 68);
                payload.bb_period      = sen('srfBbLen', 20);
                payload.bb_mult        = sen('srfBbMult', 3.3);
                payload.sl_pct         = sen('srfSlPct', 0);
                payload.tsl_x          = sen('srfTslX', 0);
                payload.tsl_y          = sen('srfTslY', 0);
                payload.entry_start    = sev('srfEntryStart', '09:15');
                payload.entry_end      = sev('srfEntryEnd', '15:14');
                payload.exit_cutoff    = sev('srfExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(sev('srfMaxTrades', 5));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding    = document.getElementById('srfCompound')?.checked ?? false;
                payload.start_capital  = sen('srfCapital', 25000);
                payload.per_lot        = sen('srfPerLot', 0);
            }

            // ST + RSI + CPR (Demark) + BB: long SENSEX-index signal, bought as the ≈500 CE with a premium SL / TSL
            if (strat === 'st_rsi_cpr_bb_sx') {
                endpoint = '/api/backtest/st-rsi-cpr-bb-sx';
                payload.symbol = 'SENSEX';
                selectedSymbol = 'SENSEX';
                symbolSearch.value = 'SENSEX';
                const sev = (id, d) => document.getElementById(id)?.value || d;
                const sen = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = sev('interval', '5minute');
                payload.premium        = parseFloat(sev('scxPremium', 500));
                payload.price_options  = document.getElementById('scxPriceOptions')?.checked ?? true;
                payload.direction      = 'long';
                payload.st_period      = sen('scxStLen', 10);
                payload.st_mult        = sen('scxStFactor', 1.5);
                payload.rsi_period     = sen('scxRsiLen', 14);
                payload.rsi_level      = sen('scxRsiLevel', 70);
                payload.bb_period      = sen('scxBbLen', 20);
                payload.bb_mult        = sen('scxBbMult', 2.5);
                payload.cpr_wide       = sen('scxCprWide', 0.35);
                payload.sl_pct         = sen('scxSlPct', 0);
                payload.tsl_x          = sen('scxTslX', 0);
                payload.tsl_y          = sen('scxTslY', 0);
                payload.entry_start    = sev('scxEntryStart', '09:15');
                payload.entry_end      = sev('scxEntryEnd', '15:14');
                payload.exit_cutoff    = sev('scxExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(sev('scxMaxTrades', 5));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || lotValueForSymbol('SENSEX'));
                payload.compounding    = document.getElementById('scxCompound')?.checked ?? false;
                payload.start_capital  = sen('scxCapital', 25000);
                payload.per_lot        = sen('scxPerLot', 0);
            }

            // ST + RSI + WR + CPR (Traditional, narrow) + BB (SX2): long SENSEX-index signal, bought as the ≈500 CE with a premium SL / TSL
            if (strat === 'st_rsi_cpr_bb_wr_sx') {
                endpoint = '/api/backtest/st-rsi-cpr-bb-wr-sx';
                payload.symbol = 'SENSEX';
                selectedSymbol = 'SENSEX';
                symbolSearch.value = 'SENSEX';
                const sev = (id, d) => document.getElementById(id)?.value || d;
                const sen = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = sev('interval', '5minute');
                payload.premium        = parseFloat(sev('swxPremium', 500));
                payload.price_options  = document.getElementById('swxPriceOptions')?.checked ?? true;
                payload.direction      = 'long';
                payload.st_period      = sen('swxStLen', 10);
                payload.st_mult        = sen('swxStFactor', 1.5);
                payload.rsi_period     = sen('swxRsiLen', 14);
                payload.rsi_level      = sen('swxRsiLevel', 68);
                payload.rsi_cap        = sen('swxRsiCap', 80);
                payload.wr_period      = sen('swxWrLen', 14);
                payload.wr_level       = sen('swxWrLevel', -10);
                payload.bb_period      = sen('swxBbLen', 20);
                payload.bb_mult        = sen('swxBbMult', 2.5);
                payload.cpr_narrow     = sen('swxCprNarrow', 0.2);
                payload.sl_pct         = sen('swxSlPct', 0);
                payload.tsl_x          = sen('swxTslX', 0);
                payload.tsl_y          = sen('swxTslY', 0);
                payload.entry_start    = sev('swxEntryStart', '09:15');
                payload.entry_end      = sev('swxEntryEnd', '15:14');
                payload.exit_cutoff    = sev('swxExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(sev('swxMaxTrades', 5));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || lotValueForSymbol('SENSEX'));
                payload.compounding    = document.getElementById('swxCompound')?.checked ?? false;
                payload.start_capital  = sen('swxCapital', 25000);
                payload.per_lot        = sen('swxPerLot', 0);
            }

            // ALL Simple Trader indicators: long NIFTY-index signal, bought as the ≈250 CE with a premium SL / TSL
            if (strat === 'st_all_indicators') {
                endpoint = '/api/backtest/st-all-indicators';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const sev = (id, d) => document.getElementById(id)?.value || d;
                const sen = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = sev('interval', '3minute');
                payload.premium        = parseFloat(sev('saiPremium', 250));
                payload.price_options  = document.getElementById('saiPriceOptions')?.checked ?? true;
                payload.direction      = 'long';
                payload.st_period      = sen('saiStLen', 10);
                payload.st_mult        = sen('saiStFactor', 2);
                payload.rsi_period     = sen('saiRsiLen', 14);
                payload.rsi_level      = sen('saiRsiLevel', 60);
                payload.rsi_cap        = sen('saiRsiCap', 85);
                payload.wr_period      = sen('saiWrLen', 14);
                payload.wr_level       = sen('saiWrLevel', -30);
                payload.bb_period      = sen('saiBbLen', 20);
                payload.bb_mult        = sen('saiBbMult', 2);
                payload.cci_period     = sen('saiCciLen', 20);
                payload.cci_level      = sen('saiCciLevel', 100);
                payload.ema_period     = sen('saiEmaLen', 200);
                ['St', 'Rsi', 'Bb', 'Wr', 'Cci', 'Ema', 'Pivot'].forEach(k => {
                    payload['use_' + k.toLowerCase()] = document.getElementById('saiUse' + k)?.checked ?? true;
                });
                payload.cpr_narrow     = sen('saiCprNarrow', 0.2);
                payload.stop_mode      = sev('saiStopMode', 'close');
                payload.sl_pct         = sen('saiSlPct', 0);
                payload.tsl_x          = sen('saiTslX', 0);
                payload.tsl_y          = sen('saiTslY', 0);
                payload.entry_start    = sev('saiEntryStart', '09:15');
                payload.entry_end      = sev('saiEntryEnd', '15:14');
                payload.exit_cutoff    = sev('saiExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(sev('saiMaxTrades', 5));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding    = document.getElementById('saiCompound')?.checked ?? false;
                payload.start_capital  = sen('saiCapital', 25000);
                payload.per_lot        = sen('saiPerLot', 0);
                Object.assign(payload, stFullPayload());
            }

            // ST + RSI + CCI + WR + PP + BB: long NIFTY-future signal, bought as the ≈250 CE with a premium SL / TSL
            if (strat === 'st_rsi_cci_wr_pp_bb_fut') {
                endpoint = '/api/backtest/st-rsi-cci-wr-pp-bb-fut';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const sev = (id, d) => document.getElementById(id)?.value || d;
                const sen = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = sev('interval', '3minute');
                payload.premium        = parseFloat(sev('scwPremium', 250));
                payload.price_options  = document.getElementById('scwPriceOptions')?.checked ?? true;
                payload.direction      = 'long';
                payload.st_period      = sen('scwStLen', 10);
                payload.st_mult        = sen('scwStFactor', 2);
                payload.rsi_period     = sen('scwRsiLen', 14);
                payload.rsi_level      = sen('scwRsiLevel', 78);
                payload.cci_period     = sen('scwCciLen', 20);
                payload.cci_level      = sen('scwCciLevel', 280);
                payload.wr_period      = sen('scwWrLen', 14);
                payload.wr_level       = sen('scwWrLevel', -15);
                payload.bb_period      = sen('scwBbLen', 20);
                payload.bb_mult        = sen('scwBbMult', 3);
                payload.sl_pct         = sen('scwSlPct', 0);
                payload.tsl_x          = sen('scwTslX', 0);
                payload.tsl_y          = sen('scwTslY', 0);
                payload.entry_start    = sev('scwEntryStart', '09:15');
                payload.entry_end      = sev('scwEntryEnd', '15:14');
                payload.exit_cutoff    = sev('scwExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(sev('scwMaxTrades', 5));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding    = document.getElementById('scwCompound')?.checked ?? false;
                payload.start_capital  = sen('scwCapital', 25000);
                payload.per_lot        = sen('scwPerLot', 0);
            }

            // ST Touch Break: index points only
            if (strat === 'st_touch_break') {
                endpoint = '/api/backtest/st-touch-break';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const tbv = (id, d) => document.getElementById(id)?.value || d;
                const tbn = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = tbv('interval', '3minute');
                payload.direction      = tbv('stbDirection', 'long');
                payload.modes          = tbv('stbModes', 'bounce');
                payload.stop_mode      = tbv('stbStopMode', 'close');
                payload.outside_bar    = tbv('stbOutside', 'close');
                payload.st_period      = tbn('stbStLen', 10);
                payload.st_mult        = tbn('stbStFactor', 2);
                payload.touch_tol_pct  = tbn('stbTouchTol', 0);
                payload.min_wick_pct   = tbn('stbMinWick', 0);
                payload.min_body_pct   = tbn('stbMinBody', 0);
                payload.entry_start    = tbv('stbEntryStart', '09:15');
                payload.entry_end      = tbv('stbEntryEnd', '15:14');
                payload.exit_cutoff    = tbv('stbExitCutoff', '15:15');
                payload.max_trades_per_day = tbn('stbMaxTrades', 5);
                payload.vwap_side      = document.getElementById('stbVwap')?.checked ?? false;
                payload.min_adx        = tbn('stbMinAdx', 0);
                payload.target_rr      = tbn('stbTargetRr', 0);
                payload.breakeven_rr   = tbn('stbBe', 0);
                payload.lock_to_rr     = tbn('stbLock', 0);
                payload.trail_atr      = tbn('stbTrail', 0);
                payload.premium        = parseFloat(tbv('stbPremium', 250));
                payload.price_options  = document.getElementById('stbPriceOptions')?.checked ?? true;
                payload.sl_pct         = tbn('stbSlPct', 0);
                payload.max_loss       = tbn('stbMaxLoss', 5000);
                payload.tsl_x          = tbn('stbTslX', 0);
                payload.tsl_y          = tbn('stbTslY', 0);
                payload.compounding    = document.getElementById('stbCompound')?.checked ?? false;
                payload.start_capital  = tbn('stbCapital', 25000);
                payload.per_lot        = tbn('stbPerLot', 0);
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
            }

            // MA Cross + HTF: index signal, optionally priced on the CE/PE
            if (strat === 'ma_htf') {
                endpoint = '/api/backtest/ma-htf';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const mhv = (id, d) => document.getElementById(id)?.value || d;
                const mhn = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = mhv('interval', '3minute');
                payload.premium        = parseFloat(mhv('mhPremium', 250));
                payload.price_options  = document.getElementById('mhPriceOptions')?.checked ?? true;
                payload.positional     = document.getElementById('mhPositional')?.checked ?? false;
                payload.roll           = mhv('mhRoll', 'same');
                payload.min_sessions   = parseInt(mhv('mhMinSessions', 5));
                payload.direction      = mhv('mhDirection', 'both');
                payload.fast_len       = parseInt(mhv('mhFast', 11));
                payload.slow_len       = parseInt(mhv('mhSlow', 21));
                payload.htf_minutes    = parseInt(mhv('mhHtfMin', 15));
                payload.htf_len        = parseInt(mhv('mhHtfLen', 21));
                payload.htf_type       = mhv('mhHtfType', 'sma');
                payload.htf_calc       = mhv('mhHtfCalc', 'live');
                payload.confirm_bars   = mhn('mhConfirm', 1);
                payload.max_wait       = mhn('mhMaxWait', 5);
                payload.sl_points      = mhn('mhSl', 35);
                payload.partial_pct    = mhn('mhPartialPct', 0);
                payload.partial_points = mhn('mhPartialPts', 0);
                payload.exit_on_cross  = document.getElementById('mhExitCross')?.checked ?? true;
                payload.trail_points   = mhn('mhTrail', 0);
                payload.trail_start    = mhn('mhTrailStart', 0);
                payload.adx_min        = mhn('mhAdx', 0);
                payload.chop_lookback  = mhn('mhChopLb', 0);
                payload.chop_max       = mhn('mhChopMax', 2);
                payload.day_bias       = document.getElementById('mhDayBias')?.checked ?? false;
                payload.entry_start    = mhv('mhEntryStart', '09:30');
                payload.entry_end      = mhv('mhEntryEnd', '14:30');
                payload.exit_cutoff    = mhv('mhExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(mhv('mhMaxTrades', 2));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding    = document.getElementById('mhCompound')?.checked ?? false;
                payload.start_capital  = mhn('mhCapital', 25000);
                payload.per_lot        = mhn('mhPerLot', 0);
            }

            // Hull Suite: index signal, optionally priced on the CE/PE
            if (strat === 'hull_suite') {
                endpoint = '/api/backtest/hull-suite';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const hsv = (id, d) => document.getElementById(id)?.value || d;
                const hsn = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
                payload.interval       = hsv('interval', '5minute');
                payload.premium        = parseFloat(hsv('hsPremium', 250));
                payload.price_options  = document.getElementById('hsPriceOptions')?.checked ?? true;
                payload.direction      = hsv('hsDirection', 'both');
                payload.slow_len       = parseInt(hsv('hsSlow', 200));
                payload.medium_len     = parseInt(hsv('hsMedium', 100));
                payload.fast_len       = parseInt(hsv('hsFast', 50));
                payload.slope_bars     = parseInt(hsv('hsSlope', 2));
                payload.slow_slope     = document.getElementById('hsSlowSlope')?.checked ?? true;
                payload.pullback_bars  = hsn('hsPbBars', 12);
                payload.pullback_pct   = hsn('hsPbPct', 0.1);
                payload.max_wait       = hsn('hsMaxWait', 3);
                payload.stop_mode      = hsv('hsStopMode', 'signal');
                payload.stop_buffer    = hsn('hsStopBuf', 0);
                payload.max_risk       = hsn('hsMaxRisk', 0);
                payload.rr             = hsn('hsRr', 1.5);
                payload.breakeven_rr   = hsn('hsBe', 0);
                payload.lock_to_rr     = hsn('hsLock', 0);
                payload.trail_atr      = hsn('hsTrail', 0);
                payload.sl_pct         = hsn('hsSlPct', 0);
                payload.prem_be_pct    = hsn('hsPremBe', 0);
                payload.prem_lock_pct  = hsn('hsPremLock', 0);
                payload.prev_range     = hsn('hsPrevRange', 0);
                payload.today_range    = hsn('hsTodayRange', 0);
                payload.vix_rise       = hsn('hsVixRise', 0);
                payload.entry_start    = hsv('hsEntryStart', '09:20');
                payload.entry_end      = hsv('hsEntryEnd', '14:30');
                payload.exit_cutoff    = hsv('hsExitCutoff', '15:15');
                payload.max_trades_per_day = parseInt(hsv('hsMaxTrades', 2));
                payload.lots           = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value      = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding    = document.getElementById('hsCompound')?.checked ?? false;
                payload.start_capital  = hsn('hsCapital', 25000);
                payload.per_lot        = hsn('hsPerLot', 0);
            }

            // Hilega Milega: index signal, optionally priced on the CE/PE
            if (strat === 'hilega_milega') {
                endpoint = '/api/backtest/hilega-milega';
                if (!payload.symbol || payload.symbol === ALL_STOCKS) {
                    payload.symbol = 'NIFTY';
                    selectedSymbol = 'NIFTY';
                    symbolSearch.value = 'NIFTY';
                }
                const hmv = (id, d) => document.getElementById(id)?.value || d;
                payload.interval      = hmv('interval', '60minute');
                payload.premium       = parseFloat(hmv('hmPremium', 250));
                payload.price_options = document.getElementById('hmPriceOptions')?.checked ?? true;
                payload.direction     = hmv('hmDirection', 'both');
                payload.rsi_period    = parseInt(hmv('hmRsiLen', 9));
                payload.green_len     = parseInt(hmv('hmGreenLen', 3));
                payload.red_len       = parseInt(hmv('hmRedLen', 21));
                payload.mid           = parseFloat(hmv('hmMid', 50));
                payload.arm_bars      = parseInt(hmv('hmArmBars', 5));
                payload.min_gap       = parseFloat(document.getElementById('hmMinGap')?.value || 0);
                payload.exit_mode     = hmv('hmExitMode', 'green');
                payload.entry_mode    = hmv('hmEntryMode', 'either');
                payload.pb_band       = parseFloat(document.getElementById('hmPbBand')?.value || 10);
                payload.chop_lookback = parseInt(document.getElementById('hmChop')?.value || 12);
                payload.htf           = hmv('hmHtf', 'off');
                payload.rr            = parseFloat(document.getElementById('hmRr')?.value || 0);
                payload.sl_on_close   = document.getElementById('hmSlOnClose')?.checked ?? true;
                payload.entry_start   = hmv('hmEntryStart', '10:15');
                payload.entry_end     = hmv('hmEntryEnd', '15:14');
                payload.exit_cutoff   = hmv('hmExitCutoff', '15:14');
                payload.max_trades_per_day = parseInt(hmv('hmMaxTrades', 1));
                payload.positional    = document.getElementById('hmPositional')?.checked ?? true;
                payload.roll          = hmv('hmRoll', 'same');
                payload.min_sessions  = parseInt(document.getElementById('hmMinSessions')?.value ?? 5);
                payload.lots          = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value     = parseFloat(document.getElementById('pcLotValue')?.value || 65);
                payload.compounding   = document.getElementById('hmCompound')?.checked ?? false;
                payload.start_capital = parseFloat(document.getElementById('hmCapital')?.value || 25000);
                payload.per_lot       = parseFloat(document.getElementById('hmPerLot')?.value || 0);
            }

            // 30-Min Opening Fakeout breakdown/breakout
            if (strat === 'thirty_min_fakeout') {
                endpoint = '/api/backtest/thirty-min-fakeout';
                // payload.symbol defaults to the shared (hidden-for-TMF) Symbol
                // search field's stale value — override with the TMF dropdown's
                // choice, or clear it entirely for a full universe scan.
                payload.symbol = document.getElementById('tmfSymbol')?.value || '';
                payload.direction = document.getElementById('tmfDirection')?.value || 'both';
                const exitTime = (document.getElementById('tmfExitTime')?.value || '15:18').split(':');
                payload.exit_hour   = parseInt(exitTime[0] || 15);
                payload.exit_minute = parseInt(exitTime[1] || 18);
                payload.use_entry_buffer   = document.getElementById('tmfUseEntryBuffer')?.checked ?? true;
                payload.use_body_filter    = document.getElementById('tmfUseBodyFilter')?.checked ?? true;
                payload.use_c2_close_filter = document.getElementById('tmfUseC2CloseFilter')?.checked ?? true;
                payload.use_symbol_defaults = document.getElementById('tmfUseSymbolDefaults')?.checked ?? true;
                payload.use_sl_risk_filter = document.getElementById('tmfUseSlRiskFilter')?.checked ?? true;
                payload.sl_risk_max = parseFloat(document.getElementById('tmfSlRiskMax')?.value || '5000') || 5000;
            }

            // EMA Confluence Breakout
            if (strat === 'ema_pullback') {
                endpoint = '/api/backtest/ema-pullback';
                // With "All Stocks" the backend scans every symbol in
                // EMA_SYMBOL_DEFAULTS. use_symbol_defaults on (the default)
                // runs each on its OWN Direction/Target from that table; off
                // applies the two fields below to every stock instead. There
                // is no "symbol missing from the table" case any more — that
                // table IS the universe, and the server refuses anything
                // outside it. For a SINGLE symbol these two fields are its own
                // prefilled row unless the user has deliberately changed them,
                // and omitting them makes the server use that row too. Lots is
                // what sizes each stock (× its own lot size) into ₹.
                payload.direction   = document.getElementById('emaDirection')?.value || 'both';
                payload.target_pct  = Math.max(1, parseFloat(document.getElementById('emaTargetPct')?.value || 5));
                payload.lots        = Math.max(1, parseInt(document.getElementById('emaLots')?.value || 1));
                payload.use_symbol_defaults = document.getElementById('emaUseSymbolDefaults')?.checked ?? true;
                // Applies to every stock — the per-stock table carries
                // Direction/Target only, not this gate.
                payload.require_rr  = document.getElementById('emaRequireRR')?.checked ?? false;
            }

            // Swing Momentum: different endpoint + payload
            if (strat === 'swing_momentum') {
                endpoint = '/api/backtest/swing-momentum';
                payload.index          = document.getElementById('smIndex')?.value || 'NIFTY 500';
                payload.rebalance_freq = document.getElementById('smRebalFreq')?.value || 'monthly';
                payload.investment     = parseFloat(document.getElementById('smInvestment')?.value || '100000');
                payload.top_n          = parseInt(document.getElementById('smTopN')?.value || '10');
                payload.exit_rank      = parseInt(document.getElementById('smExitRank')?.value || '50');
                payload.monthly_add    = parseFloat(document.getElementById('smMonthlyAdd')?.value || '0');
            }

            // OI + Premium Momentum: everything runs in the background (Breeze option minutes, OI included)
            if (strat === 'oi_momentum') {
                endpoint = '/api/backtest/oi-momentum';
                payload.symbol = 'NIFTY';
                Object.assign(payload, window.omPayload());
                payload.lots               = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
                payload.lot_value          = parseFloat(document.getElementById('pcLotValue')?.value || 65);
            }

            Object.assign(payload, window.BtDelay.of(endpoint));

            // Find Best Params asks for the payload this strategy's run would post, so the
            // sweep reads exactly the filters the page has set — nothing is sent.
            if (endpoint && window._btCapture) {
                const cb = window._btCapture;
                window._btCapture = null;
                cb({ endpoint, payload });
                return;
            }

            if (!endpoint) {
                window.showNotification('Pick a strategy first', 'warning');
                return;
            }

            const response = await fetch(endpoint, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            });

            let data = await response.json();

            // Simple Trader / Hilega / MA: signals come back at once, the option legs are
            // priced in the background (Breeze, paced) and polled here.
            if (data.success && data.task_id && (strat === 'second_candle' || strat === 'simpler_trader' || strat === 'hilega_milega' || strat === 'ma_htf' || strat === 'hull_suite' || strat === 'oi_momentum' || strat === 'st_ema_rsi_cci' || strat === 'st_rsi_pp_bb' || strat === 'st_rsi_pp_bb_fut' || strat === 'st_rsi_cci_wr_pp_bb_fut' || strat === 'st_rsi_cpr_bb_sx' || strat === 'st_rsi_cpr_bb_wr_sx' || strat === 'st_all_indicators' || strat === 'st_touch_break')) {
                const taskId = data.task_id;
                const t0 = Date.now();
                while (true) {
                    const _ldr = strat === 'oi_momentum' ? 'Reading the five strikes\' option minutes (OI, premium)'
                        : 'Pricing the ≈' + payload.premium + ' option legs';
                    _showOptLoader(_ldr, 'starting…');
                    await new Promise(r => setTimeout(r, 2000));
                    const st = await (await fetch(`/api/backtest/st-bb-rsi/status/${taskId}`)).json();
                    if (st.status === 'running') {
                        const p = st.progress || {};
                        const secs = st.elapsed || Math.round((Date.now() - t0) / 1000);
                        // Breeze caps requests app-wide, so a cold run is steady: remaining ≈ pace so far × what is left
                        const left = (p.done > 0 && p.total > p.done) ? Math.round(secs / p.done * (p.total - p.done)) : 0;
                        const eta  = left >= 90 ? ` · ~${Math.round(left / 60)} min left` : (left > 0 ? ` · ~${left}s left` : '');
                        _showOptLoader(_ldr,
                            `${p.done || 0} / ${p.total || 0} ${strat === 'oi_momentum' ? 'sessions' : 'trades'} · ${secs}s${eta}`);
                        continue;
                    }
                    data = st;
                    break;
                }
                _hideOptLoader();
            }

            if (data.success) {
                if (data.warning) window.showNotification(data.warning, 'warning');
                if (data.ran && data.ran.strategy === 'st_all_indicators') {
                    const r = data.ran, p = r.params;
                    const off = Object.keys(p.on).filter(k => !p.on[k]);
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · ST ${p.st.join('/')}, RSI ${p.rsi[0]}-${p.rsi[2]}, CCI >${p.cci[1]}, EMA ${p.ema}, %R >${p.wr[1]}, BB ${p.bb.join('/')}, `
                        + `CPR ${p.cpr_narrow ? 'narrow <' + p.cpr_narrow + '%' : 'any'}, SL ${p.sl_pct}% TSL ${p.tsl.join('/')}%`
                        + (off.length ? ` · OFF: ${off.join(', ')}` : '')
                        + (p.full ? ` · ${stFullText(p)}` : '')
                        + (p.positional ? ' · POSITIONAL (carried across sessions until the SuperTrend turns or the premium SL / TSL is hit)' : ''), 'info');
                } else if (data.ran && data.ran.strategy === 'st_rsi_cpr_bb_wr_sx') {
                    const r = data.ran, p = r.params;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · ST ${p.st.join('/')}, RSI ${p.rsi[0]}-${p.rsi[2]}, %R ${p.wr[0]} >${p.wr[1]}, BB ${p.bb.join('/')}, `
                        + `CPR ${p.cpr_narrow ? 'narrow <' + p.cpr_narrow + '%' : 'any'}, SL ${p.sl_pct}% TSL ${p.tsl.join('/')}%`, 'info');
                } else if (data.ran && data.ran.strategy === 'st_rsi_cpr_bb_sx') {
                    const r = data.ran, p = r.params;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · ST ${p.st.join('/')}, RSI ${p.rsi[0]} >${p.rsi[1]}, BB ${p.bb.join('/')}, `
                        + `CPR ${p.cpr_wide ? '<' + p.cpr_wide + '%' : 'any'}, SL ${p.sl_pct}% TSL ${p.tsl.join('/')}%`, 'info');
                } else if (data.ran && (data.ran.strategy === 'st_rsi_pp_bb' || data.ran.strategy === 'st_rsi_pp_bb_fut')) {
                    const r = data.ran, p = r.params;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · ST ${p.st.join('/')}, RSI ${p.rsi[0]} >${p.rsi[1]}, BB ${p.bb.join('/')}, `
                        + `SL ${p.sl_pct}% TSL ${p.tsl.join('/')}%`, 'info');
                } else if (data.ran && data.ran.strategy === 'st_rsi_cci_wr_pp_bb_fut') {
                    const r = data.ran, p = r.params;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · ST ${p.st.join('/')}, RSI ${p.rsi[0]} >${p.rsi[1]}, CCI ${p.cci[0]} >${p.cci[1]}, `
                        + `%R ${p.wr[0]} >${p.wr[1]}, BB ${p.bb.join('/')}, SL ${p.sl_pct}% TSL ${p.tsl.join('/')}%`, 'info');
                } else if (data.ran && data.ran.strategy === 'st_ema_rsi_cci') {
                    const r = data.ran, p = r.params;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · ST ${p.st.join('/')}, EMA ${p.ema}, RSI ${p.rsi[0]} <${p.rsi[1]} exit >${p.rsi[2]}, `
                        + `CCI ${p.cci[0]} <${p.cci[1]}, %R ${p.wr[0]} <${p.wr[1]}, BB ${p.bb.join('/')}, `
                        + `CPR ${p.use_cpr_narrow ? '<' + p.cpr_narrow + '%' : 'any'}, SL ${p.sl_pct}% TSL ${p.tsl.join('/')}%`, 'info');
                } else if (data.ran && data.ran.strategy === 'st_touch_break') {
                    const r = data.ran, p = r.params;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · ST ${p.st.join('/')}, ${p.modes}, ${p.direction}, stop: ${p.stop_mode}, SL ${p.sl_pct}% TSL ${p.tsl.join('/')}%`
                        + (p.min_wick_pct ? `, wick ≥${p.min_wick_pct}%` : '') + (p.min_body_pct ? `, body ≥${p.min_body_pct}%` : ''), 'info');
                } else if (data.ran && data.ran.strategy === 'ma_htf') {
                    const r = data.ran;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · SMMA ${r.params.fast_len}/${r.params.slow_len}, `
                        + `HTF ${r.params.htf_type.toUpperCase()} ${r.params.htf_len} on ${r.params.htf_minutes}m, `
                        + `stop ${r.params.sl_points}`, 'info');
                } else if (data.ran && data.ran.strategy === 'oi_momentum') {
                    const r = data.ran, p = r.params, one = r.one_short || {};
                    const near = Object.entries(one).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([k, v]) => `${k} ${v}`).join(', ');
                    window.showNotification(
                        `NIFTY ${r.start_date} → ${r.end_date} · ${r.days} of ${r.sessions} sessions read · ${r.index_signals} trades · `
                        + `wick ≤${p.max_upper_wick_pct}%, range ≤${p.max_range_atr}×ATR, premium ±${p.prem_pct}%, OI ≥${p.oi_share_pct}%, `
                        + `S/R ${p.sr_block}, stop ${p.sl_atr}×ATR, target ${p.target_pct}% · one condition short: ${near || '—'}`, 'info');
                } else if (data.ran && data.ran.strategy === 'hull_suite') {
                    const r = data.ran, p = r.params, su = r.setups || {};
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} trades from ${su.signals ?? '?'} signal candles `
                        + `(${su.expired ?? 0} never broke, ${su.invalidated ?? 0} stopped first) · `
                        + `HMA ${p.slow_len}/${p.medium_len}/${p.fast_len}, pullback ${p.pullback_bars ? p.pullback_bars + ' bars ≤' + p.pullback_pct + '%' : 'off'}, `
                        + `target ${p.rr ? p.rr + 'R' : 'none'}`, 'info');
                } else if (data.ran && data.ran.strategy === 'hilega_milega') {
                    const r = data.ran;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars · `
                        + `${r.index_signals} signals · RSI ${r.params.rsi_period}, green ${r.params.green_len}, red ${r.params.red_len}, `
                        + `entry ${r.params.entry_mode}, armed ${r.params.arm_bars}, exit: ${r.params.exit_mode}`, 'info');
                } else if (data.ran) {
                    const r = data.ran;
                    window.showNotification(
                        `${r.symbol} ${r.interval} (${r.data_source}) · ${r.start_date} → ${r.end_date} · ${r.bars} bars `
                        + `(${r.first_bar.slice(0, 10)} … ${r.last_bar.slice(0, 10)}) · `
                        + `${r.index_signals} signals · RSI ${r.params.rsi_period} >${r.params.rsi_level} / <${r.params.rsi_lower}, `
                        + `ST ${r.params.st.join('/')}, BB ${r.params.bb.join('/')}`, 'info');
                }
                // Otherwise the gate is invisible: the run just shows fewer
                // trades with nothing saying why.
                const rrSkipped = data.summary?.rr_skipped || 0;
                if (payload.require_rr && rrSkipped) {
                    window.showNotification(
                        `R:R filter skipped ${rrSkipped} breakout${rrSkipped === 1 ? '' : 's'} worse than 1:1`,
                        'info');
                }
                displayResults(data);
            } else {
                window.showNotification(data.error || 'Backtest failed', 'error');
            }
        } catch (error) {
            console.error('Backtest error:', error);
            window.showNotification('An error occurred during backtest', 'error');
        } finally {
            loading.style.display = 'none';
            // If the run produced no results (error/failure), restore the idle prompt.
            if (resultsArea.style.display !== 'block') {
                const ph = document.getElementById('btRightPlaceholder');
                if (ph) ph.style.display = '';
            }
        }
    });

    // The 30-Sec Option Breakout run and sweep share one progress line. The
    // wait is Breeze, paced at 1.5 requests/s for the whole app, so the line
    // says what has actually been asked for and how long the rest should take
    // at the pace so far — a cold year is minutes, a cached one seconds, and
    // without the estimate both looked hung.
    function _obProgressLine(data) {
        const elapsed = data.elapsed || 0;
        const total = data.legs_total || 0;
        const done  = data.legs_done  || 0;
        const reqs  = data.requests   || 0;
        let line = `${elapsed}s elapsed`;
        if (!total) return line + ' · starting…';
        line += ` · ${done}/${total} contracts`;
        if (done >= 3 && done < total) {
            const left = Math.round(elapsed / done * (total - done));
            line += ` · ≈ ${left >= 90 ? Math.round(left / 60) + ' min' : left + 's'} left`;
        }
        if (reqs) line += ` · ${reqs} Breeze req${elapsed ? ' @ ' + (reqs / elapsed).toFixed(1) + '/s' : ''}`;
        if (data.stage) line += ` · ${data.stage}`;
        return line;
    }

    // ── NIFTY Monthly ATM Straddle — start + poll ──────────────────────
    // Two contracts a month (CE + PE at the ATM), each one cached Breeze
    // 5-minute fetch over its life; polled like the call ratio. Own result
    // panel — a row is one month's straddle.
    let _osRun = 0;
    function _osPayload() {
        const num = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
        return {
            start_date:  document.getElementById('startDate')?.value,
            end_date:    document.getElementById('endDate')?.value,
            cadence:     document.getElementById('osCadence')?.value || 'weekly',
            skip_one_night: document.getElementById('osSkipOneNight')?.value === 'true',
            exit_check:  document.getElementById('osExitCheck')?.value || '1m',
            open_settle_secs: Math.max(0, num('osOpenSettle', 60)),
            entry_day:   document.getElementById('osEntryDay')?.value || 'monday',
            entry_time:  document.getElementById('osEntryTime')?.value || '15:15',
            target_pct:  num('osTarget', 50),
            stop_pct:    num('osStop', 25),
            adjust:      document.getElementById('osAdjust')?.value || 'roll_untested',
            adjust_pts:  num('osAdjustPts', 200),
            max_adjust:  Math.max(1, parseInt(document.getElementById('osMaxAdjust')?.value || 2)),
            wings:       Math.max(0, num('osWings', 0)),
            lock_at:     Math.max(0, num('osLockAt', 0)),
            lock_to:     Math.max(0, num('osLockTo', 0)),
            lots:        Math.max(1, parseInt(document.getElementById('osLots')?.value || 1)),
            compounding: !!document.getElementById('osCompound')?.checked,
            start_capital:   num('osCapital', 250000),
            capital_per_lot: num('osPerLot', 250000),
        };
    }

    async function runOptionSelling() {
        const title = 'Running NIFTY Monthly ATM Straddle';
        const payload = _osPayload();
        const myRun = ++_osRun;
        resultsArea.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader(title, 'Starting…');
        try {
            const resp = await fetch('/api/backtest/option-selling', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 2000));
                if (myRun !== _osRun) return;
                data = await (await fetch(`/api/backtest/option-selling/status/${taskId}`)).json();
                if (myRun !== _osRun) return;
                if (data.status !== 'running') break;
                _showOptLoader(title, _crProgress(data.progress || {}, data, 'months'));
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            renderOptionSelling(data);
        } catch (err) {
            if (myRun !== _osRun) return;
            _hideOptLoader();
            console.error('Monthly Straddle error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // The straddle's trade grid — one row per month, skipped and open months included.
    function _osTradeCols() {
        const prem = v => (v == null ? '—' : Number(v).toFixed(2));
        const pct = v => (v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%');
        return [
            { key: 'date', label: 'Entry', sortable: true },
            { key: 'expiry', label: 'Expiry', sortable: true },
            { key: 'spot', label: 'Spot', sortable: true, format: v => (v == null ? '—' : Number(v).toFixed(2)) },
            { key: 'strike', label: 'Strike', sortable: true, format: v => v ?? '—' },
            { key: 'ce_entry', label: 'CE Sold', sortable: true, format: prem },
            { key: 'ce_exit', label: 'CE Out', sortable: true, format: prem },
            { key: 'pe_entry', label: 'PE Sold', sortable: true, format: prem },
            { key: 'pe_exit', label: 'PE Out', sortable: true, format: prem },
            { key: 'premium', label: 'Premium', sortable: true, format: prem },
            { key: 'wings', label: 'Wings', sortable: false, format: v => v || '—' },
            { key: 'exit_time', label: 'Exit', sortable: true, format: v => (v ? v.replace('T', ' ').slice(0, 19) : '—') },
            { key: 'sessions_held', label: 'Days', sortable: true, format: v => v ?? '—' },
            { key: 'exit_reason', label: 'Outcome', sortable: true },
            { key: 'adjust_count', label: 'Adj', sortable: true,
              format: (v, r) => (!v ? '—' : `${v} → CE ${r.ce_exit_strike ?? '—'} / PE ${r.pe_exit_strike ?? '—'}`),
              title: (v, r) => (r.adjustments || []).join('\n') },
            { key: 'trough_pct', label: 'Worst', sortable: true, format: pct, tone: DataGrid.sign },
            { key: 'pnl', label: 'Points', sortable: true, format: prem, tone: DataGrid.sign },
            { key: 'pnl_pct', label: 'P&L %', sortable: true, format: pct, tone: DataGrid.sign },
            { key: 'lots', label: 'Lots', sortable: true, format: v => v ?? '—' },
            { key: 'capital', label: 'Capital', sortable: true, format: v => (v == null ? '—' : DataGrid.inr(v)) },
            { key: 'pnl_rupees', label: 'Net P&L', sortable: true, format: v => (v == null ? '—' : DataGrid.inr(v)), tone: DataGrid.sign },
        ];
    }

    // Rendered through the shared results area (the Simple Trader card layout, equity curve,
    // P&L breakdown, Trade History): the server's ₹ are per trade already (server_rupees), the
    // curves read the CLOSED months, and the grid lists every month.
    function renderOptionSelling(data) {
        const s = data.summary || {};
        const rows = data.trades || [];
        const closed = rows.filter(r => r.status === 'traded' && r.pnl != null);
        let cum = 0, peak = 0, ddPts = 0;
        [...closed].sort((a, b) => String(a.entry_time).localeCompare(String(b.entry_time))).forEach(r => {
            cum += Number(r.pnl); peak = Math.max(peak, cum); ddPts = Math.max(ddPts, peak - cum);
        });
        const lots = s.lots || 1;
        displayResults({
            ...data,
            trades: closed,
            os_rows: rows,
            is_straddle: true,
            summary: {
                ...s,
                server_rupees: true,
                total_pnl: closed.reduce((a, r) => a + Number(r.pnl), 0),
                max_drawdown: ddPts,
                max_lots_used: s.max_lots_used ?? lots,
                start_capital: s.start_capital ?? lots * 50000,
            },
        });
        if (!rows.length) window.showNotification(s.last_breeze_error
            ? `No months could be priced — ICICI Breeze said: ${s.last_breeze_error}. Its history service may be down; retry later.`
            : 'No entry days in this range', 'warning');
        if (s.breeze_errors) window.showNotification(
            `${s.breeze_errors} ICICI request${s.breeze_errors === 1 ? '' : 's'} failed (${s.last_breeze_error}) — affected months may be skipped or mis-priced`, 'warning');
        if (s.exit_check !== '5m' && s.trades_unchecked) window.showNotification(
            `${s.trades_unchecked} trade${s.trades_unchecked === 1 ? '' : 's'} had bars without ${s.exit_check} data (${s.second_requests}/${s.second_budget} requests used) and read the 5-minute close there. Run it again to carry on — what was fetched is cached.`, 'warning');
        // A figure with bars still on closes moves as data arrives: say so beside it, not only in a toast.
        let note = document.getElementById('osCheckNote');
        if (!note && resultsArea) {
            note = document.createElement('div');
            note.id = 'osCheckNote';
            note.style.cssText = 'margin:0 0 10px;padding:8px 12px;border:1px solid #f59e0b;border-radius:6px;font-size:12px;';
            resultsArea.prepend(note);
        }
        if (note) {
            note.style.display = s.bars_unchecked ? '' : 'none';
            note.textContent = s.bars_unchecked
                ? `≈ Not final: ${s.bars_unchecked} of ${s.bars_unchecked + s.bars_checked} bars across ${s.trades_unchecked} trades have no ${s.exit_check} data yet and read the 5-minute close. These figures will move until a run has them all, so they can differ from a board or Saved row. Each run fetches more (${s.second_requests}/${s.second_budget} requests this time).`
                : '';
        }
    }

    // ── NIFTY Monthly Double Calendar — start + poll ───────────────────
    // One position a month (Backtest/double_calendar_engine.py), on the call ratio's task table, status route and panel.
    let _dcRun = 0;
    function _dcPayload() {
        const val = id => document.getElementById(id)?.value;
        const num = (id, d) => { const v = parseFloat(val(id)); return Number.isFinite(v) ? v : d; };
        return {
            start_date: val('startDate'), end_date: val('endDate'),
            entry_day: val('dcEntryDay'), entry_time: val('dcEntryTime'), exit_time: val('dcExitTime'), check: val('dcCheck'),
            call_delta: num('dcCallDelta', 0.38), put_delta: num('dcPutDelta', 0.20), call_shift: num('dcCallShift', 0),
            partial_pct: num('dcPartial', 0), partial_lots_pct: num('dcPartialLots', 40),
            target_pct: num('dcTarget', 4), stop_pct: num('dcStop', 0),
            decay_px: num('dcDecay', 20), decay_action: val('dcDecayAction'), roll_pts: num('dcRollPts', 200), max_rolls: num('dcMaxRolls', 1),
            on_breach: val('dcBreach'), exit_sessions_before_expiry: num('dcExitBefore', 1),
            min_iv_ratio: num('dcIvRatio', 0), min_vix: num('dcMinVix', 0),
            lots: num('dcLots', 5), capital_per_lot: num('dcCapital', 100000), slippage: num('dcSlippage', 0),
        };
    }

    async function runDoubleCalendar() {
        const title = 'Running NIFTY Monthly Double Calendar';
        const myRun = ++_dcRun;
        const stale = () => myRun !== _dcRun || strategySelect?.value !== 'double_calendar';
        ['resultsArea', 'crResults', 'btTradesSection', 'periodBreakdownSection'].forEach(id => {
            const el = document.getElementById(id);
            if (el) el.style.display = 'none';
        });
        _showOptLoader(title, 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/double-calendar', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(_dcPayload()),
            })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 2000));
                if (stale()) break;
                data = await (await fetch(`/api/backtest/call-ratio/status/${taskId}`)).json();
                if (stale() || data.status !== 'running') break;
                _showOptLoader(title, _crProgress(data.progress || {}, data, 'months'));
            }
            if (myRun !== _dcRun) return;
            _hideOptLoader();
            if (stale()) return;
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            renderDoubleCalendar(data);
        } catch (err) {
            if (myRun !== _dcRun) return;
            _hideOptLoader();
            console.error('Double Calendar error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    function renderDoubleCalendar(data) {
        const s = data.summary || {}, rows = data.trades || [];
        const inr = v => (v >= 0 ? '+' : '−') + '₹' + Math.abs(Math.round(v)).toLocaleString('en-IN');
        const pct = v => (v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%');
        const num = d => v => (v == null ? '—' : Number(v).toFixed(d));
        const time = v => (v ? v.replace('T', ' ').slice(0, 16) : '—');
        const card = (lbl, text, accent, sub, tone) => `<div class="stat-card ${accent}">
            <span class="stat-card__lbl">${lbl}</span><span class="stat-card__val ${tone || ''}">${text}</span><small>${sub}</small></div>`;
        const tone = v => (v >= 0 ? 'stat-val-green' : 'stat-val-red');
        const rs = v => '₹' + Math.round(v || 0).toLocaleString('en-IN');
        const reasons = Object.entries(s.exit_reasons || {}).map(([k, v]) => `${k} ${v}`).join(' · ');
        document.getElementById('crStats').innerHTML = [
            card('Months Traded', String(s.total_trades || 0), 'ac-blue',
                 `${s.filtered_months ? `${s.filtered_months} left out by the entry filters · ` : ''}${(s.skipped_months || 0) - (s.filtered_months || 0)} not priced · ${s.open_trades || 0} open · of ${s.months_scanned || 0}${s.no_vix ? ` · ${s.no_vix} without a VIX figure` : ''}`),
            card('Win Rate', `${(s.win_rate || 0).toFixed(1)}%`, 'ac-green', `${s.wins || 0} W / ${s.losses || 0} L`),
            card('Net P&L', inr(s.total_pnl_rupees || 0), 'ac-blue',
                 `${pct(s.total_pnl_pct)} of ₹${Math.round(s.capital || 0).toLocaleString('en-IN')} · avg ${pct(s.avg_pnl_pct)} / month`,
                 tone(s.total_pnl_rupees || 0)),
            card('Profit Factor', String(s.profit_factor ?? 0), 'ac-blue',
                 `avg win ${inr(s.avg_win_rupees || 0)} · avg loss −₹${Math.round(s.avg_loss_rupees || 0).toLocaleString('en-IN')}`),
            card('Max Drawdown', '−₹' + Math.round(s.max_drawdown_rupees || 0).toLocaleString('en-IN'), 'ac-red',
                 `worst month ${inr(s.worst_rupees || 0)}`, 'stat-val-red'),
            card('Capital Needed', rs(s.capital_needed), 'ac-blue',
                 `highest margin ${rs(Math.max(s.margin || 0, s.margin_expiry || 0))} + max drawdown ${rs(s.max_drawdown_rupees)}`),
            card('Broker Margin', rs(s.margin), 'ac-blue', s.margin_expiry
                 ? `<b>${rs(s.margin_expiry)} on expiry day</b> (${s.expiry_months} month${s.expiry_months === 1 ? '' : 's'}) · set Exit Sessions Before Expiry to 1 to avoid it`
                 : 'never held into the sold expiry day'),
            card('Return a Year', pct(s.return_year), 'ac-blue', 'net P&L a year ÷ capital needed', tone(s.return_year || 0)),
            card('Exits', reasons || '—', 'ac-blue',
                 `${s.part_booked || 0} part booked · ${s.rolled || 0} rolled · ${s.lots} × ${s.lot_size}`),
        ].join('');
        const leg = (k, label) => [
            { key: `${k}_strike`, label, sortable: true, format: v => v ?? '—' },
            { key: `${k}_entry`, label: `${label} ₹`, sortable: true, format: num(2) },
        ];
        // What was done between the entry and the exit (the exit has its own column)
        rows.forEach(r => { r.steps = (r.events || []).slice(0, -1).map(e => `${e.time.slice(5, 16).replace('T', ' ')} ${e.what}`).join(' · '); });
        DataGrid.mountSortable('crGrid', {
            rows,
            columns: [
                { key: 'date', label: 'Entry', sortable: true },
                { key: 'spot', label: 'Spot', sortable: true, format: num(2) },
                { key: 'vix', label: 'VIX', sortable: true, format: num(1) },
                { key: 'iv_ratio', label: 'Vol. Sold ÷ Bought', sortable: true, format: num(2) },
                { key: 'expiry', label: 'Sold Expiry', sortable: true },
                ...leg('sc', 'Sell CE'), ...leg('sp', 'Sell PE'),
                { key: 'far_expiry', label: 'Bought Expiry', sortable: true },
                ...leg('bc', 'Buy CE'), ...leg('bp', 'Buy PE'),
                { key: 'margin', label: 'Margin ₹', sortable: true, format: v => (v ? rs(v) : '—') },
                { key: 'margin_expiry', label: 'Expiry-day Margin ₹', sortable: true, format: v => (v ? rs(v) : '—') },
                { key: 'be_low', label: 'Lower BE', sortable: true, format: num(0) },
                { key: 'be_high', label: 'Upper BE', sortable: true, format: num(0) },
                { key: 'steps', label: 'On the way', sortable: false, format: v => v || '—' },
                { key: 'exit_time', label: 'Exit', sortable: true, format: time },
                { key: 'exit_spot', label: 'Exit Spot', sortable: true, format: num(2) },
                { key: 'sessions_held', label: 'Days', sortable: true, format: v => v ?? '—' },
                { key: 'exit_reason', label: 'Outcome', sortable: true },
                { key: 'trough_pct', label: 'Worst', sortable: true, format: pct, tone: DataGrid.sign },
                { key: 'pnl_pct', label: 'P&L %', sortable: true, format: pct, tone: DataGrid.sign },
                { key: 'pnl_rupees', label: 'Net P&L', sortable: true, format: v => (v == null ? '—' : DataGrid.inr(v)), tone: DataGrid.sign },
            ],
            empty: s.last_breeze_error
                ? `No months could be priced — ICICI Breeze said: ${s.last_breeze_error}. Retry later.`
                : 'No entry days in this range',
            defaultSort: { key: 'date', dir: 'desc' },
        });
        DataGrid.mountSortable('dcFillsGrid', {
            rows: rows.flatMap(r => (r.fills || []).map(f => ({ ...f, month: r.date }))),
            columns: [
                { key: 'month', label: 'Trade', sortable: true },
                { key: 'leg', label: 'Leg', sortable: true },
                { key: 'strike', label: 'Strike', sortable: true },
                { key: 'expiry', label: 'Expiry', sortable: true },
                { key: 'lots', label: 'Lots', sortable: true },
                { key: 'entry_time', label: 'In', sortable: true, format: time },
                { key: 'entry', label: 'In ₹', sortable: true, format: num(2) },
                { key: 'exit_time', label: 'Out', sortable: true, format: time },
                { key: 'exit', label: 'Out ₹', sortable: true, format: num(2) },
                { key: 'why', label: 'Why', sortable: true },
                { key: 'pnl', label: 'P&L (before charges)', sortable: true, format: v => DataGrid.inr(v), tone: DataGrid.sign },
            ],
            empty: 'No trades', defaultSort: { key: 'month', dir: 'desc' },
        });
        document.getElementById('dcFillsBox').style.display = '';
        document.getElementById('crResults').style.display = '';
        if (s.breeze_errors) window.showNotification(
            `${s.breeze_errors} ICICI request${s.breeze_errors === 1 ? '' : 's'} failed (${s.last_breeze_error}) — affected months may be skipped or mis-priced`, 'warning');
    }

    // ── NIFTY Monthly Call Ratio — start + poll ────────────────────────
    // One position a month; three CE contracts priced session by session
    // (one Breeze request each, disk-cached) only until the trade exits.
    let _crRun = 0;
    async function runCallRatio() {
        const title = 'Running NIFTY Monthly Call Ratio';
        const payload = _crPayload();
        const myRun = ++_crRun;
        resultsArea.style.display = 'none';
        const crRes = document.getElementById('crResults');
        if (crRes) crRes.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader(title, 'Starting…');
        try {
            const resp = await fetch('/api/backtest/call-ratio', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 2000));
                if (myRun !== _crRun) return;
                data = await (await fetch(`/api/backtest/call-ratio/status/${taskId}`)).json();
                if (myRun !== _crRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader(title, _crProgress(p, data, 'months'));
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            renderCallRatio(data);
        } catch (err) {
            if (myRun !== _crRun) return;
            _hideOptLoader();
            console.error('Call Ratio error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // "3 / 12 months · 14 contracts (ICICI, 2.1 s each) · 41s" — the per-contract
    // time is what says whether a slow run is Breeze being slow.
    function _crProgress(p, data, unit) {
        if (p.stage && p.stage !== 'pricing' && p.stage !== 'scoring') return `${p.stage} · ${data.elapsed || 0}s`;
        const per = p.contracts ? ` (ICICI, ${(p.breeze_seconds / p.contracts).toFixed(1)} s each)` : '';
        return `${p.done || 0} / ${p.total || 0} ${unit} · ${p.contracts || 0} contracts${per}`
            + (p.stage === 'scoring' ? ' · scoring' : '') + ` · ${data.elapsed || 0}s`;
    }

    function renderCallRatio(data) {
        const s = data.summary || {};
        const inr = v => (v >= 0 ? '+' : '−') + '₹' + Math.abs(Math.round(v)).toLocaleString('en-IN');
        const card = (lbl, val, cls, sub) => `<div class="stat-card ${cls || ''}">
            <span class="stat-card__lbl">${lbl}</span>
            <span class="stat-card__val ${val.cls || ''}">${val.text ?? val}</span>
            ${sub ? `<small>${sub}</small>` : ''}</div>`;
        const tone = v => ({ text: inr(v), cls: v >= 0 ? 'stat-val-green' : 'stat-val-red' });
        const pct = v => (v == null ? '—' : (v >= 0 ? '+' : '') + Number(v).toFixed(2) + '%');
        const reasons = Object.entries(s.exit_reasons || {}).map(([k, v]) => `${k} ${v}`).join(' · ');
        const stats = document.getElementById('crStats');
        if (stats) stats.innerHTML = [
            card('Months Traded', String(s.total_trades || 0), 'ac-blue',
                 `${s.skipped_months || 0} skipped · ${s.open_trades || 0} open · of ${s.months_scanned || 0}`),
            card('Win Rate', `${(s.win_rate || 0).toFixed(1)}%`, 'ac-green', `${s.wins || 0} W / ${s.losses || 0} L`),
            card('Net P&L', tone(s.total_pnl_rupees || 0), 'ac-blue',
                 `${pct(s.total_pnl_pct)} of ₹${Math.round(s.capital || 0).toLocaleString('en-IN')} · avg ${pct(s.avg_pnl_pct)} / month`),
            card('Profit Factor', String(s.profit_factor ?? 0), 'ac-blue',
                 `avg win ${inr(s.avg_win_rupees || 0)} · avg loss −₹${Math.round(s.avg_loss_rupees || 0).toLocaleString('en-IN')}`),
            card('Max Drawdown', { text: '−₹' + Math.round(s.max_drawdown_rupees || 0).toLocaleString('en-IN'), cls: 'stat-val-red' }, 'ac-red',
                 `avg ${s.avg_sessions_held || 0} sessions held`),
            card('Exits', reasons || '—', 'ac-blue', `${s.sets}×(1:2:1) × ${s.lot_size}`),
        ].join('');
        const prem = v => (v == null ? '—' : Number(v).toFixed(2));
        const leg = (k, label) => [
            { key: `${k}_strike`, label: `${label}`, sortable: true, format: v => v ?? '—' },
            { key: `${k}_entry`, label: `${label} In`, sortable: true, format: prem },
            { key: `${k}_exit`, label: `${label} Out`, sortable: true, format: prem },
        ];
        DataGrid.mountSortable('crGrid', {
            rows: data.trades || [],
            columns: [
                { key: 'date', label: 'Entry', sortable: true },
                { key: 'expiry', label: 'Expiry', sortable: true },
                { key: 'spot', label: 'Spot', sortable: true, format: v => (v == null ? '—' : Number(v).toFixed(2)) },
                ...leg('buy', 'Buy'), ...leg('sell', 'Sell ×2'), ...leg('hedge', 'Hedge'),
                { key: 'credit_pct', label: 'Downside %', sortable: true, format: pct, tone: DataGrid.sign },
                { key: 'exit_time', label: 'Exit', sortable: true, format: v => (v ? v.replace('T', ' ').slice(0, 16) : '—') },
                { key: 'sessions_held', label: 'Days', sortable: true, format: v => v ?? '—' },
                { key: 'exit_reason', label: 'Outcome', sortable: true },
                { key: 'trough_pct', label: 'Worst', sortable: true, format: pct, tone: DataGrid.sign },
                { key: 'pnl_pct', label: 'P&L %', sortable: true, format: pct, tone: DataGrid.sign },
                { key: 'pnl_rupees', label: 'Net P&L', sortable: true, format: v => (v == null ? '—' : DataGrid.inr(v)), tone: DataGrid.sign },
            ],
            empty: s.last_breeze_error
                ? `No months could be priced — ICICI Breeze said: ${s.last_breeze_error}. Its history service may be down; retry later.`
                : 'No entry days in this range',
            defaultSort: { key: 'date', dir: 'desc' },
        });
        const crRes = document.getElementById('crResults');
        if (crRes) crRes.style.display = '';
        if (s.breeze_errors) window.showNotification(
            `${s.breeze_errors} ICICI request${s.breeze_errors === 1 ? '' : 's'} failed (${s.last_breeze_error}) — affected months may be skipped or mis-priced`, 'warning');
    }

    // ── Weekly CPR Breakout — start + poll ─────────────────────────────
    // Two Fyers daily requests per stock plus whatever 1-minute tail is not on
    // disk yet: a minute or two warm, several cold. The server answers with a
    // task id; this polls it and shows how many stocks are done.
    let _wcbRun = 0;
    async function runWeeklyCprBreakout() {
        const payload = {
            // ALL STOCKS -> '' (every F&O future stock); anything else is
            // that one stock.
            symbol:     selectedSymbol === ALL_STOCKS ? '' : (selectedSymbol || '').toUpperCase(),
            start_date: document.getElementById('startDate')?.value,
            end_date:   document.getElementById('endDate')?.value,
            direction:  document.getElementById('wcbDirection')?.value || 'both',
            rr_ratio:   parseFloat(document.getElementById('wcbRrRatio')?.value || 1.5),
            exit_time:  document.getElementById('wcbExitTime')?.value || '15:20',
            max_cpr_ratio: document.getElementById('wcbMaxRatio')?.value || '0.5',
            basis:      document.getElementById('wcbBasis')?.value || 'option',
            signal:     document.getElementById('wcbSignal')?.value || 'candle',
            candle_type: document.getElementById('wcbCandleType')?.value || 'all',
            // 0 is meaningful — it turns the range filter off.
            min_range_pct: parseFloat(document.getElementById('wcbMinRange')?.value ?? 1.6),
            lots:       Math.max(1, parseInt(document.getElementById('wcbLots')?.value || 1)),
        };
        const myRun = ++_wcbRun;
        resultsArea.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader('Running Weekly CPR Breakout', 'Starting…');
        try {
            const resp = await fetch('/api/backtest/weekly-cpr-breakout', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 2000));
                if (myRun !== _wcbRun) return;             // superseded
                data = await (await fetch(`/api/backtest/weekly-cpr-breakout/status/${taskId}`)).json();
                if (myRun !== _wcbRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Running Weekly CPR Breakout',
                    `${p.done || 0} / ${p.total || 0} stocks`
                    + (payload.basis === 'option' ? ` · ${p.priced || 0} option legs priced (ICICI)` : '')
                    + ` · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            const s = data.summary || {};
            if (s.unpriced) window.showNotification(
                `${s.unpriced} trade${s.unpriced === 1 ? '' : 's'} left out — no ICICI option candles for the strike`, 'info');
            if (s.symbols_no_data) window.showNotification(
                `${s.symbols_no_data} stock${s.symbols_no_data === 1 ? '' : 's'} had no Fyers data for this range`, 'info');
            displayResults(data);
        } catch (err) {
            if (myRun !== _wcbRun) return;
            _hideOptLoader();
            console.error('Weekly CPR Breakout error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // ── 3 SuperTrend Touch — timeframe switch ───────────────────────────
    // Intraday (3/5/15m): NIFTY, both sides, 0.05 % buffer (0.5 % is ~130 NIFTY points), from
    // 2025 (each trade is an option leg priced off ICICI). Daily: ALL STOCKS, Buy only, 0.5 %,
    // from 2018, with the ₹ per trade / Max Open / grow-with-profit boxes.
    // A declaration, not a const: updateStrategyView() runs on load (line ~1256), before this line.
    function tstIntraday() { return (document.getElementById('tstTimeframe')?.value || '5minute') !== 'day'; }
    function applyTstTimeframe(resetDates = true) {
        const intra = tstIntraday();
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        document.querySelectorAll('#tripleStParamsRow .tst-daily-only')
            .forEach(el => { el.style.display = intra ? 'none' : ''; });
        document.querySelectorAll('#tripleStParamsRow .tst-intraday-only')
            .forEach(el => { el.style.display = intra ? '' : 'none'; });
        set('tstDirection', intra ? 'both' : 'buy');
        set('tstBuffer', intra ? '0.05' : '0.5');
        if (intra) {
            if (!selectedSymbol || selectedSymbol === ALL_STOCKS) { selectedSymbol = 'NIFTY'; symbolSearch.value = 'NIFTY'; }
            applyTstSquareOffForSymbol(selectedSymbol);
        } else {
            selectedSymbol = ALL_STOCKS; symbolSearch.value = ALL_STOCKS;
        }
        if (!resetDates) return;
        const startEl = document.getElementById('startDate');
        if (startEl) startEl.value = intra ? '2025-01-01' : '2018-01-01';
        const end = document.getElementById('endDate');
        if (end) end.value = localToday();
    }
    document.getElementById('tstTimeframe')?.addEventListener('change', () => applyTstTimeframe(true));
    // 3 SuperTrend intraday Square-off (entries stop there too): 14:15 on BANKNIFTY, 15:15 elsewhere.
    // BANKNIFTY 3m 2020-26, the board's top row: 15:15 → 14:15 = win 38.3 → 42.9 %, net ₹3.93 L → ₹4.41 L,
    // DD ₹64.8 k → ₹40.7 k, in both halves; NIFTY / SENSEX lose net at 14:15, so they keep 15:15.
    function applyTstSquareOffForSymbol(sym) {
        const el = document.getElementById('tstSquareOff');
        if (el) el.value = String(sym || '').toUpperCase() === 'BANKNIFTY' ? '14:15' : '15:15';
    }

    // ── 3 SuperTrend Touch — start + poll ──────────────────────────────
    // Daily bars only, from the Fyers disk store: seconds warm, a few minutes cold.
    let _tstRun = 0;
    // Intraday trend filters (VWAP side, Min ADX): sent with the backtest AND Find Best Params,
    // whose board is swept under them (they are not swept themselves).
    function tstTrendFilters() {
        return {
            vwap_side: (document.getElementById('tstVwap')?.value || 'true') === 'true',
            min_adx:   Math.max(0, parseFloat(document.getElementById('tstMinAdx')?.value ?? 20) || 0),
            square_off: document.getElementById('tstSquareOff')?.value || '15:15',
        };
    }
    async function runTripleSt() {
        const rr = document.getElementById('tstRr')?.value || 'none';
        const payload = {
            timeframe:    document.getElementById('tstTimeframe')?.value || '5minute',
            symbol:       selectedSymbol === ALL_STOCKS ? '' : (selectedSymbol || '').toUpperCase(),
            start_date:   document.getElementById('startDate')?.value,
            end_date:     document.getElementById('endDate')?.value,
            direction:    document.getElementById('tstDirection')?.value || 'buy',
            tol_pct:      parseFloat(document.getElementById('tstTol')?.value ?? 0.1),
            min_wick_pct: parseFloat(document.getElementById('tstWick')?.value ?? 25),
            entry:        'break',            // the only entry: the break of the signal candle
            gap:          document.getElementById('tstGap')?.value || 'skip',
            buffer_pct:   Math.max(0, parseFloat(document.getElementById('tstBuffer')?.value ?? 0.5) || 0),
            break_days:   parseInt(document.getElementById('tstBreakDays')?.value || 2),
            color:        document.getElementById('tstColor')?.value || 'any',
            confirm_days: parseInt(document.getElementById('tstConfirm')?.value ?? 1),
            rr:           rr === 'none' ? null : parseFloat(rr),
            ...tstTrendFilters(),
            capital:      Math.max(0, parseFloat(document.getElementById('tstCapital')?.value ?? 10000) || 0),
            max_open:     Math.max(0, parseInt(document.getElementById('tstMaxOpen')?.value ?? 10) || 0),
            compound:     (document.getElementById('tstCompound')?.value || 'true') === 'true',
            lots:         Math.max(1, parseInt(document.getElementById('tstLots')?.value || 1)),
        };
        const myRun = ++_tstRun;
        resultsArea.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader('Running 3 SuperTrend Touch', 'Starting…');
        try {
            const resp = await fetch('/api/backtest/triple-supertrend', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...payload, ...window.BtDelay.of('triple-supertrend') }),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _tstRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _tstRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Running 3 SuperTrend Touch',
                    `${p.done || 0} / ${p.total || 0} ${p.unit || 'symbols'}${p.unit ? ' priced (ICICI)' : ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            const s = data.summary || {};
            if (s.symbols_no_data) window.showNotification(
                `${s.symbols_no_data} symbol${s.symbols_no_data === 1 ? '' : 's'} had no Fyers data for this range`, 'info');
            if (s.warning) window.showNotification(s.warning, 'info');
            if (s.unaffordable) window.showNotification(
                `${s.unaffordable} trade${s.unaffordable === 1 ? '' : 's'} skipped — one share cost more than ₹${Math.round(s.capital).toLocaleString('en-IN')}`, 'info');
            displayResults(data);
        } catch (err) {
            if (myRun !== _tstRun) return;
            _hideOptLoader();
            console.error('3 SuperTrend Touch error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // ── 🧮 Index Contribution Top 5 — start + poll (polled on the 3 SuperTrend status route) ──
    let _ictRun = 0;
    async function runIndexContrib() {
        const payload = ictPayload();
        const myRun = ++_ictRun;
        resultsArea.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader('Running Index Contribution Top 5', 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/index-contrib', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _ictRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _ictRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Running Index Contribution Top 5', `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            const s = data.summary || {};
            if (s.warning) window.showNotification(s.warning, 'info');
            window.showNotification(`${s.sessions || 0} sessions: ${s.long_days || 0} green-on-top, ${s.short_days || 0} red-on-top · weight fit R² ${s.fit_r2 ?? '—'}`, 'info');
            displayResults(data);
        } catch (err) {
            if (myRun !== _ictRun) return;
            _hideOptLoader();
            console.error('Index Contribution error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // ── 🧱 CPR Stack Reversal — start + poll (polled on the 3 SuperTrend status route) ──
    let _csRun = 0;
    function csPayload() {
        const v = (id, d) => { const el = document.getElementById(id); return el && el.value !== '' ? el.value : d; };
        const ck = (id, d) => { const el = document.getElementById(id); return el ? el.checked : d; };
        return {
            start_date: document.getElementById('startDate')?.value, end_date: document.getElementById('endDate')?.value,
            symbol: v('csSymbol', 'NIFTY'), timeframe: v('csTimeframe', '5minute'), entry_rule: v('csEntry', 'break'),
            near_pct: parseFloat(v('csNear', 0.1)), narrow_pct: parseFloat(v('csNarrow', 0.15)),
            exclude_more: ck('csExclude', true), tol_pct: parseFloat(v('csTol', 0.02)), direction: v('csDirection', 'both'),
            st_agree: ck('csStAgree', true), st_period: parseInt(v('csStPeriod', 10)), st_mult: parseFloat(v('csStMult', 3)),
            rr: parseFloat(v('csRr', 0)), entry_start: v('csFrom', '09:20'), entry_end: v('csUntil', '14:30'),
            square_off: v('csSquare', '15:15'), max_trades: parseInt(v('csMax', 1)), ...window.BtDelay.of('cpr-stack'),
            lots: Math.max(1, parseInt(v('csLots', 1))),
        };
    }
    async function runCprStack() {
        const payload = csPayload();
        const myRun = ++_csRun;
        resultsArea.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader('Running CPR Stack Reversal', 'Reading candles…');
        try {
            let data = await (await fetch('/api/backtest/cpr-stack', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _csRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _csRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Running CPR Stack Reversal', `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            const s = data.summary || {};
            if (s.no_trades) window.showNotification(`No trades — ${s.no_trades}`, 'warning');
            if (s.warning) window.showNotification(s.warning, 'info');
            window.showNotification(`${s.qualified_days || 0} of ${s.sessions || 0} sessions had 3 CPRs touching with a narrow one`
                + ` (not narrow ${s.not_narrow || 0} · not touching ${s.not_touching || 0} · more than 3 ${s.more_than_3 || 0})`, 'info');
            displayResults(data);
        } catch (err) {
            if (myRun !== _csRun) return;
            _hideOptLoader();
            console.error('CPR Stack error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // ── 🧱 CPR Stack Reversal ⚡ Find Best Params ──
    // The page's symbol, dates, CPR period, entry window, square-off and lots are the rule; the server walks every
    // SWEEP_GRID combo on 5 min AND 1 hour, prices each unique trade on its CE / PE once and ranks on Score. USE fills the boxes.
    let _csOptRun = 0;
    async function runCsOptimise() {
        const payload = csPayload();
        const myRun = ++_csOptRun;
        const panel = document.getElementById('csOptimisePanel');
        _showOptLoader('CPR Stack Reversal — Find Best Params', 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/cpr-stack/optimise', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Find Best Params failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _csOptRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _csOptRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('CPR Stack Reversal — Find Best Params', `${(p.done || 0).toLocaleString('en-IN')} / ${(p.total || 0).toLocaleString('en-IN')} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Find Best Params failed');
            renderCsBoard(data);
            if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
        } catch (err) {
            if (myRun !== _csOptRun) return;
            _hideOptLoader();
            console.error('CPR Stack optimise error:', err);
            window.showNotification(err.message || 'Find Best Params failed', 'error');
        }
    }
    function renderCsBoard(data) {
        const m = data.meta || {};
        const rows = [...(data.star ? [{ ...data.star, _star: true }] : []), ...(data.rows || [])];
        // One grid per timeframe (the user, 2026-12-14): 5 min / daily CPR and 1 hour / weekly CPR positional,
        // each ranked on its own; ★ sits in the page timeframe's grid.
        const TFS = [['5minute', '5 min · daily CPR · intraday'], ['60minute', '1 hour · weekly CPR · positional']];
        const byTf = Object.fromEntries(TFS.map(([tf]) => [tf, rows.filter(r => (r.timeframe || '5minute') === tf)]));
        const meta = document.getElementById('csOptMeta');
        if (meta) {
            const esc = v => String(v ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
            const num = v => (v || 0).toLocaleString('en-IN');
            const day = v => {
                const d = new Date(`${v}T00:00:00`);
                return isNaN(d) ? (v || '—') : d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) + ` ’${v.slice(2, 4)}`;
            };
            const rev = m.entry_rule === 'reversal';
            const facts = [
                ['Symbol', m.symbol, `${num(m.sessions)} sessions`],
                ['Period', `${day(m.start)} → ${day(m.end)}`, 'in-sample'],
                ['Entry', rev ? 'Reversal' : 'Breakout', rev ? 'off the CPR' : 'R1 + prev high / S1 + prev low'],
                ['Entry window', `${m.entry_start} – ${m.entry_end}`, `5 min out by ${m.square_off} · 1 hour held`],
                ['Priced on', `${m.premium ? '≈₹' + m.premium : 'ATM'} CE / PE`, `${m.lots} lot × ${m.lot} · after brokerage`],
                ['Settings tried', num(data.combos), `${num(data.tested)} distinct with ≥ ${m.min_trades} trades (1 hour ≥ ${(m.min_trades_by_tf || {})['60minute'] || 4})`],
            ];
            const warns = [
                data.no_trades && `<b>No trades.</b> ${esc(data.no_trades)}`,
                data.star_reason && `<b>★ Your page settings found no trade.</b> ${esc(data.star_reason)}`,
                m.unpriced && `<b>${num(m.unpriced)} trades had no option candles</b>, so they are booked on the stock / index price × lot.`
                    + (m.cache_only ? ' Market hours read saved candles only: Recalculate after 15:45.' : ''),
            ].filter(Boolean);
            meta.className = 'opt-facts-wrap';
            meta.innerHTML = `<span class="opt-facts">${facts.map(([k, v, sub]) =>
                    `<span class="opt-fact"><span class="opt-fact__k">${k}</span><b class="opt-fact__v">${esc(v)}</b><span class="opt-fact__s">${esc(sub)}</span></span>`).join('')}</span>`
                + warns.map(w => `<span class="opt-warn"><i>⚠</i><span>${w}</span></span>`).join('')
                + '<span class="opt-foot">RBI-day entries are left out, as in BACKTEST. Rows with under 90 % of trades priced on the option are listed last.</span>';
        }
        const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
        const sgn = v => v == null ? '—' : (v >= 0 ? '+₹' : '−₹') + R(v);
        const yn = v => v ? 'on' : 'off';
        const cols = [
            { key: '_use', label: 'Use', render: (_, r) => `<button class="btn-recalculate cs-use" data-i="${rows.indexOf(r)}">USE</button>` },
            { key: '_rank', label: '#', render: (_, r) => {
                  if (r._star) return '★';
                  const g = byTf[r.timeframe || '5minute'];
                  return String(g.indexOf(r) + (g.some(x => x._star) ? 0 : 1));
              },
              title: (_, r) => r._star ? 'The page\'s own settings (as BACKTEST runs them)' : '' },
            { key: 'timeframe', label: 'TF · CPR', sortable: true, format: v => v === '60minute' ? '1h · weekly · pos' : '5m · daily' },
            { key: 'near_pct', label: 'Near %', sortable: true }, { key: 'narrow_pct', label: 'Narrow <%', sortable: true },
            { key: 'exclude_more', label: 'Excl >3', sortable: true, format: yn },
            { key: 'tol_pct', label: 'Tol %', sortable: true },
            { key: 'direction', label: 'Dir', sortable: true },
            { key: 'st_agree', label: 'ST side', sortable: true, format: yn },
            { key: 'st_period', label: 'ST', sortable: true, format: (v, r) => `${v} / ${r.st_mult}` },
            { key: 'rr', label: 'R:R', sortable: true, format: v => +v ? v : 'none' },
            { key: 'max_trades', label: '/day', sortable: true },
            { key: 'score', label: 'Score', align: 'right', strong: true, sortable: true, thTitle: '(Net ÷ Max DD) × (Win % ÷ 50), on the option ₹' },
            { key: 'trades', label: 'Trades', align: 'right', sortable: true },
            { key: 'win', label: 'Win %', align: 'right', sortable: true },
            { key: 'net', label: 'Net ₹', align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'dd', label: 'Max DD ₹', align: 'right', sortable: true, format: v => v ? '−₹' + R(v) : '₹0', tone: v => v ? 'neg' : '' },
            _capGridCol(rows, r => r.dd, '. Option prices not known are estimated'),
            { key: 'worst', label: 'Worst ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'pf', label: 'PF', align: 'right', sortable: true, format: v => v == null ? '—' : v },
            { key: 'h1', label: '1st half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: 'The first half of the row\'s trades' },
            { key: 'h2', label: '2nd half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'priced', label: 'Opt priced', align: 'right', thTitle: 'Trades priced on the option / trades — the rest are booked on the stock (index) price × lot' },
            { key: 'same', label: 'Same', align: 'right', sortable: true, format: v => v == null ? '—' : v,
              thTitle: 'How many swept settings booked exactly these trades' },
            { key: '_save', label: '🔖', thTitle: 'Save this row to 🔖 Saved',
              render: (_, r) => {
                  const on = !!(window.BtSaved && window.BtSaved.has(csSavedEntry(r, m).key));
                  return `<button type="button" class="os-save-btn cs-save" data-i="${rows.indexOf(r)}" style="border:0;background:none;cursor:pointer;font-size:16px;line-height:1;color:#d4a017"`
                      + ` title="${on ? 'Saved — click to remove from 🔖 Saved' : 'Save this row to 🔖 Saved'}">${on ? '★' : '☆'}</button>`;
              } },
        ];
        const grid = document.getElementById('csOptGrid');
        const minOf = tf => (m.min_trades_by_tf || {})[tf] || (tf === '60minute' ? 4 : (m.min_trades || 8));
        grid.innerHTML = TFS.map(([tf, title]) => {
            const n = byTf[tf].filter(r => !r._star).length;
            return `<div class="cs-tf-board" style="margin:10px 0 18px">
                <div style="font-weight:600;margin:0 0 6px">${title} <small style="font-weight:400;opacity:.7">· ${n} row${n === 1 ? '' : 's'} (≥ ${minOf(tf)} trades)</small></div>
                <div class="cs-tf-grid" data-tf="${tf}" style="max-height:340px;overflow:auto;overscroll-behavior:contain"></div></div>`;
        }).join('');
        TFS.forEach(([tf]) => DataGrid.mountSortable(grid.querySelector(`.cs-tf-grid[data-tf="${tf}"]`), {
            columns: cols.filter(c => c.key !== 'timeframe'), rows: byTf[tf],
            empty: `No ${tf === '60minute' ? '1 hour' : '5 min'} combination reached ${minOf(tf)} trades`
                + (data.no_trades ? '' : (tf === '60minute' ? ' — weekly CPRs stack only a few times a year; try a longer range' : '')),
            rowClass: r => r._star ? 'opt-star-row' : '' }));
        grid.onclick = e => {
            const b = e.target.closest('.cs-use');
            if (b) { e.preventDefault(); b.blur(); applyCsRow(rows[+b.dataset.i], true); return; }
            const sv = e.target.closest('.cs-save');
            if (!sv || !window.BtSaved) return;
            const entry = csSavedEntry(rows[+sv.dataset.i], m);
            const on = window.BtSaved.toggle(entry);
            sv.textContent = on ? '★' : '☆';
            sv.title = on ? 'Saved — click to remove from 🔖 Saved' : 'Save this row to 🔖 Saved';
            window.showNotification(`${on ? 'Saved to' : 'Removed from'} 🔖 Saved: ${entry.tag} · ${entry.label}`, on ? 'success' : 'info');
        };
    }
    // 🔖 A CPR Stack board row as the Saved list keeps it (window.BtSaved): its settings, the board's symbol,
    // entry rule and range, and its figures; keyed on all of them.
    const _CS_SAVE_KEYS = ['timeframe', 'near_pct', 'narrow_pct', 'exclude_more', 'tol_pct', 'direction', 'st_agree',
                           'st_period', 'st_mult', 'rr', 'max_trades'];
    function csSavedEntry(r, m) {
        const tf = r.timeframe === '60minute' ? '1h weekly' : '5m daily';
        const label = `${tf} · near ${r.near_pct} · narrow <${r.narrow_pct}${r.exclude_more ? ' · excl >3' : ''}`
            + ` · ${r.direction}${r.st_agree ? ' · ST side' : ''} · ST ${r.st_period}/${r.st_mult}`
            + `${+r.rr ? ` · ${r.rr} R` : ''} · ${r.max_trades}/day`;
        const params = {};
        Object.entries(r).forEach(([k, v]) => { if (!k.startsWith('_') && (v === null || typeof v !== 'object')) params[k] = v; });
        Object.assign(params, { symbol: m.symbol, entry_rule: m.entry_rule || 'break', lots: m.lots,
                                total_trades: r.trades, win_rate: r.win, profit_factor: r.pf, net_rs: r.net, max_dd_rs: r.dd });
        return {
            key: ['cpr_stack', m.symbol, m.entry_rule || 'break', ..._CS_SAVE_KEYS.map(k => r[k] ?? ''), m.start, m.end].join('|'),
            strategy: 'cpr_stack', direction: null, swept: [],
            board: '🧱 CPR Stack', tag: `${m.symbol} · ${m.entry_rule === 'reversal' ? 'reversal' : 'breakout'}`, label,
            title: `${label} · net ₹${Math.round(r.net || 0).toLocaleString('en-IN')} · max DD ₹${Math.round(r.dd || 0).toLocaleString('en-IN')}`
                + ` · ${r.trades} trades · option-priced ${r.priced || '—'}`,
            symbol: m.symbol, start_date: m.start, end_date: m.end, params,
        };
    }
    function applyCsRow(r, run = false) {
        const set = (id, val) => { const el = document.getElementById(id); if (el != null && val != null) el.value = String(val); };
        const chk = (id, val) => { const el = document.getElementById(id); if (el) el.checked = !!val; };
        set('csSymbol', r.symbol); set('csEntry', r.entry_rule); set('csLots', r.lots);   // a 🔖 Saved row carries these
        set('csTimeframe', r.timeframe); set('csNear', r.near_pct); set('csNarrow', r.narrow_pct); chk('csExclude', r.exclude_more);
        set('csTol', r.tol_pct); set('csDirection', r.direction); chk('csStAgree', r.st_agree);
        set('csStPeriod', r.st_period); set('csStMult', r.st_mult); set('csRr', r.rr); set('csMax', r.max_trades);
        // No scroll (the board stays where it is) — the row's BACKTEST runs at once; its results open below the board.
        if (run) { window.showNotification('Settings filled — running BACKTEST on this row', 'success'); runCprStack(); }
    }
    window.applyCsRow = applyCsRow;          // the 🔖 Saved list's USE
    window.runCprStack = runCprStack;
    document.getElementById('csRecalcOptBtn')?.addEventListener('click', () => runCsOptimise());
    // Weekly CPRs (1 hour) are far wider and further apart than daily ones: picking the timeframe sets the
    // Very near / Narrow below boxes to that timeframe's defaults (cpr_stack_engine.TF_PAGE_DEFAULTS).
    document.getElementById('csTimeframe')?.addEventListener('change', e => {
        const d = { '5minute': [0.1, 0.15], '60minute': [0.5, 1.0] }[e.target.value];
        if (!d) return;
        const near = document.getElementById('csNear'), nar = document.getElementById('csNarrow');
        if (near) near.value = d[0];
        if (nar) nar.value = d[1];
    });

    // ── 🧱 Renko SuperTrend — run and ⚡ Find Best Params, both polled on the 3 SuperTrend status route ──
    let _rsRun = 0;
    function rsPayload() {
        const v = (id, d) => { const el = document.getElementById(id); return el && el.value !== '' ? el.value : d; };
        return {
            ...window.BtDelay.of('renko-supertrend'),
            start_date: document.getElementById('startDate')?.value, end_date: document.getElementById('endDate')?.value,
            symbol: v('rsSymbol', 'NIFTY'), timeframe: v('rsTimeframe', '5minute'),
            brick: parseFloat(v('rsBrick', 0.1)), brick_unit: v('rsBrickUnit', 'pct'),
            st_period: parseInt(v('rsStPeriod', 10)), st_mult: parseFloat(v('rsStMult', 3)), entry_rule: v('rsEntry', 'flip'),
            direction: v('rsDirection', 'both'), exit_bricks: parseInt(v('rsExitBricks', 0)), target_bricks: parseFloat(v('rsTarget', 0)),
            day_range: v('rsDayRange', '0') === '1', max_adx: parseFloat(v('rsMaxAdx', 0)), fresh: v('rsFresh', '0') === '1',
            sl_pct: parseFloat(v('rsSlPct', 0)), shift: parseInt(v('rsShift', 0), 10), vote: v('rsVote', '1') === '1', be_pct: parseFloat(v('rsBePct', 0)), lock_pct: parseFloat(v('rsLockPct', 3)), entry_start: v('rsFrom', '09:20'), entry_end: v('rsUntil', '14:30'),
            square_off: v('rsSquare', '15:15'), max_trades: parseInt(v('rsMax', 3)), lots: Math.max(1, parseInt(v('rsLots', 1))),
        };
    }
    // The finished answer, or null when a newer run took over (or the strategy was changed) meanwhile.
    async function _rsFetch(url, title) {
        const myRun = ++_rsRun;
        const stale = () => myRun !== _rsRun;
        _showOptLoader(title, 'Reading candles…');
        try {
            let data = await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify(rsPayload()) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || `${title} failed`);
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (stale()) return null;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (stale()) return null;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader(title, `${p.total ? `${(p.done || 0).toLocaleString("en-IN")} / ${p.total.toLocaleString("en-IN")} ` : ""}${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            if (!data.success || data.status === 'error') throw new Error(data.error || `${title} failed`);
            _hideOptLoader();
            return data;
        } catch (err) {
            if (stale()) return null;
            _hideOptLoader();
            console.error('Renko SuperTrend error:', err);
            window.showNotification(err.message || `${title} failed`, 'error');
            return null;
        }
    }
    async function runRenkoSt() {
        resultsArea.style.display = 'none';
        ['btTradesSection', 'periodBreakdownSection'].forEach(id => { const el = document.getElementById(id); if (el) el.style.display = 'none'; });
        const data = await _rsFetch('/api/backtest/renko-supertrend', 'Running Renko SuperTrend');
        if (!data) return;
        if (data.summary?.warning) window.showNotification(data.summary.warning, 'warning');
        if (!(data.trades || []).length) window.showNotification('No trades with these settings', 'warning');
        displayResults(data);
    }
    async function runRsOptimise() {
        const data = await _rsFetch('/api/backtest/renko-supertrend/optimise', 'Renko SuperTrend — Find Best Params');
        if (!data) return;
        renderRsBoard(data);
        const panel = document.getElementById('rsOptimisePanel');
        if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
    }
    function renderRsBoard(data) {
        const m = data.meta || {};
        const rows = [...(data.star ? [{ ...data.star, _star: true }] : []), ...(data.rows || [])];
        // Capital and return a year exactly as the 🧩 Combined popup's 💰 panel reads them, from the row's own trades.
        rows.forEach(r => {
            if (!(r.book || []).length || !window.BtCapitalNeeder) return;
            const c = window.BtCapitalNeeder([r.book.map(e => ({ entry: e[0], exit: e[1], prem: e[4], lots: e[6], lotSize: m.lot, nb: e[9] }))]).parts([0]);
            const y = window.BtYearReturn(c.net, c.peak + c.dd, m.start, m.end);
            Object.assign(r, { capital: c.peak + c.dd, cap_peak: c.peak, year_x: y ? y.x : null, year_rs: y ? y.perYear : null });
        });
        const n = v => (v || 0).toLocaleString('en-IN');
        const meta = document.getElementById('rsOptMeta');
        if (meta) meta.textContent = `${m.symbol} · ${m.start} → ${m.end} (${n(m.sessions)} sessions, in-sample) · ${n(m.tried)} settings tried on 3 and 5 min`
            + ` · best ${m.top || 15} of each (≥ ${m.min_trades} trades) priced on ${m.premium ? '≈₹' + m.premium : 'ATM'} CE / PE, ${m.lots} lot × ${m.lot}, after brokerage`
            + ` · trades follow the majority of 5 brick sets · each row run from 5 brick starts, ranked on and showing the middle one · premium stop and lock fitted per row · entries ${m.entry_start}–${m.entry_end}, out by ${m.square_off}`
            + (m.start !== m.asked_start ? ` · ⚠ ICICI has ${m.symbol} option prices only from ${m.start}, so it starts there` : '')
            + (m.unpriced ? ` · ⚠ ${n(m.unpriced)} of ${n(m.legs)} trades have no option candles${m.pending ? `, ${n(m.pending)} of them not fetched yet: Recalculate to fetch more (rows marked ⏳ will change)` : ' at ICICI and are left out, here and in BACKTEST'}` : '');
        const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
        const sgn = v => v == null ? '—' : (v >= 0 ? '+₹' : '−₹') + R(v);
        const cols = [
            { key: '_use', label: 'Use', render: (_, r) => `<button class="btn-recalculate rs-use" data-i="${rows.indexOf(r)}">USE</button>` },
            { key: '_rank', label: '#', render: (_, r) => r._star ? '★' : String(rows.indexOf(r) + (data.star ? 0 : 1)),
              title: (_, r) => r._star ? 'The page\'s own settings (as BACKTEST runs them)' : '' },
            { key: 'timeframe', label: 'TF', sortable: true, format: v => ({ minute: '1m', '3minute': '3m', '5minute': '5m' }[v] || v) },
            { key: 'brick', label: 'Brick', sortable: true, format: (v, r) => `${v}${r.brick_unit === 'pts' ? ' pts' : ' %'}` },
            { key: 'st_period', label: 'ST', sortable: true, format: (v, r) => `${v} / ${r.st_mult}` },
            { key: 'entry_rule', label: 'Entry', sortable: true, format: v => v === 'trend' ? 'flip + pullback' : 'flip' },
            { key: 'direction', label: 'Dir', sortable: true },
            { key: 'exit_bricks', label: 'Exit bricks', sortable: true, format: v => +v ? v : 'off' },
            { key: 'target_bricks', label: 'Target', sortable: true, format: v => +v ? `${v} bricks` : 'none' },
            { key: 'max_trades', label: '/day', sortable: true },
            { key: 'day_range', label: 'Range', sortable: true, format: v => v ? 'beyond' : 'any', thTitle: 'Entry beyond yesterday\'s high (BUY) / low (SELL)' },
            { key: 'max_adx', label: 'ADX', sortable: true, format: v => +v ? `< ${v}` : 'any', thTitle: 'ADX(14) on 5-minute candles' },
            { key: 'fresh', label: 'Stretch', sortable: true, format: v => v ? 'skip' : 'any', thTitle: 'Skip when yesterday already closed on the trade\'s side of its 5-day average' },
            { key: 'sl_pct', label: 'SL %', sortable: true, format: v => +v ? v : 'off', thTitle: 'Premium stop-loss, fitted per row on the option (25, 30 or 35, or the page\'s own)' },
            { key: 'be_pct', label: 'Lock', sortable: true, format: (v, r) => +v ? `+${v} → +${r.lock_pct} %` : 'off', thTitle: 'Once the option is up the first %, the stop moves to the second' },
            { key: 'score', label: 'Score', align: 'right', strong: true, sortable: true, thTitle: '(Net ÷ Max DD) × (Win % ÷ 50), on the option ₹, at the middle of the 5 brick starts. Every figure of the row is that start\'s.' },
            { key: 'score_lo', label: 'Score low–high', align: 'right', sortable: true, format: (v, r) => v == null ? '—' : `${v.toFixed(1)} – ${r.score_hi.toFixed(1)}`, thTitle: 'The same settings from the worst and the best of the 5 brick starts. Sorts on the low.' },
            { key: 'net_lo', label: 'Net low ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign,
              title: (_, r) => r.net_hi == null ? '' : `Net from ${sgn(r.net_lo)} to ${sgn(r.net_hi)}; max drawdown up to ₹${R(r.dd_hi)} over the 5 brick starts`, thTitle: 'Net ₹ from the worst of the 5 brick starts' },
            { key: 'trades', label: 'Trades', align: 'right', sortable: true, format: (v, r) => (r.pending ? '⏳ ' : '') + (r.cover < 1 ? String(r.priced).replace('/', 'of') : v),
              title: (_, r) => r.pending ? `${r.pending} trades of this row (all 5 brick starts) still have to be fetched, so its figures will change` : r.cover < 1 ? 'The others have no option candles at ICICI' : '',
              thTitle: '"31 of 76" = 31 trades have option prices and the row counts only those' },
            { key: 'win', label: 'Win %', align: 'right', sortable: true },
            { key: 'dd', label: 'Max DD ₹', align: 'right', sortable: true, format: v => v ? '−₹' + R(v) : '₹0', tone: v => v ? 'neg' : '' },
            { key: 'worst', label: 'Worst ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'pf', label: 'PF', align: 'right', sortable: true, format: v => v == null ? '—' : v },
            { key: 'capital', label: 'Capital ₹', align: 'right', sortable: true, format: v => v == null ? '—' : '₹' + R(v),
              title: (_, r) => r.capital == null ? '' : `Most premium open at once ₹${R(r.cap_peak)} + max drawdown ₹${R(r.capital - r.cap_peak)}`,
              thTitle: 'The most money this strategy needs: the most option premium open at once + its worst drawdown' },
            { key: 'year_x', label: 'Return a year', align: 'right', sortable: true, format: v => v == null ? '—' : `${Math.round(v * 100)} %`, tone: DataGrid.sign,
              title: (_, r) => r.year_rs == null ? '' : `${sgn(r.year_rs)} a year on ₹${R(r.capital)} (${r.year_x.toFixed(2)}×)`,
              thTitle: 'Average return a year: net ₹ ÷ the years tested ÷ Capital ₹. Profit is not reinvested.' },
            { key: 'h1', label: '1st half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: 'The first half of the row\'s trades. A row good in one half only is probably luck.' },
            { key: 'h2', label: '2nd half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'priced', label: 'Opt priced', align: 'right', thTitle: 'Trades priced on the option / trades. The figures count the priced ones only; rows under 90 % are listed last.' },
            { key: 'same', label: 'Same', align: 'right', sortable: true, format: v => v == null ? '—' : v, thTitle: 'How many tried settings booked exactly these trades' },
            // the grid pins its last column, so the figure that matters most goes there
            { key: 'net', label: 'Net ₹', align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign },
        ];
        const grid = document.getElementById('rsOptGrid');
        // 🧩 Combined reads the board from here: each row with the trades it booked.
        const asBoard = r => Object.assign(r, { entry_start: m.entry_start, entry_end: m.entry_end, square_off: m.square_off, lots: m.lots,
                                                total_trades: r.trades, win_rate: r.win, profit_factor: r.pf, net_rs: r.net, max_dd_rs: r.dd });
        grid._board = { results: (data.rows || []).map(asBoard), current: data.star ? asBoard(data.star) : null, strategy: 'renko_supertrend',
                        symbol: m.symbol, swept: RS_COMB_KEYS, start_date: m.start, end_date: m.end, cost_mult: m.lot, options: true };
        DataGrid.mountSortable(grid, { columns: cols, rows, empty: `No setting reached ${m.min_trades} trades — try a longer range`,
                                       rowClass: r => r._star ? 'opt-star-row' : '' });
        grid.onclick = e => {
            const b = e.target.closest('.rs-use');
            if (!b) return;
            e.preventDefault(); b.blur();
            applyRsRow(rows[+b.dataset.i], m);
        };
    }
    /** A board row (or a 🔖 Saved one) into the form, and its BACKTEST at once. `m`: the symbol, dates, window and lots it ran on. */
    function applyRsRow(r, m) {
            Object.entries({ rsSymbol: m.symbol, rsTimeframe: r.timeframe, rsBrickUnit: r.brick_unit, rsBrick: r.brick, rsStPeriod: r.st_period,
                             rsStMult: r.st_mult, rsEntry: r.entry_rule, rsDirection: r.direction, rsExitBricks: r.exit_bricks,
                             rsTarget: r.target_bricks, rsMax: r.max_trades, rsSlPct: r.sl_pct, rsBePct: r.be_pct, rsLockPct: r.lock_pct, rsShift: r.shift || 0, rsVote: r.vote ? 1 : 0,
                             rsDayRange: r.day_range ? 1 : 0, rsMaxAdx: r.max_adx, rsFresh: r.fresh ? 1 : 0, rsFrom: m.entry_start, rsUntil: m.entry_end,
                             rsSquare: m.square_off, rsLots: m.lots, startDate: m.start, endDate: m.end })
                .forEach(([id, val]) => { const el = document.getElementById(id); if (el && val != null) el.value = String(val); });
            window.showNotification(r.est ? 'This row is an estimate: BACKTEST uses real option prices, so its figures will differ.' : r.pending ? 'This row still lacks some option prices: BACKTEST fetches them, so its figures will differ. Recalculate the board afterwards.'
                : 'Settings filled — running BACKTEST on this row', r.est || r.pending ? 'warning' : 'success');
            runRenkoSt();
    }
    window.RsApplyRow = applyRsRow;             // 🏆 All symbols (renko_all_symbols.js)
    document.getElementById('rsRecalcOptBtn')?.addEventListener('click', () => runRsOptimise());
    // The same number means something else in the other unit: give each its own start value.
    document.getElementById('rsBrickUnit')?.addEventListener('change', e => {
        const el = document.getElementById('rsBrick');
        if (el) el.value = e.target.value === 'pts' ? 25 : 0.1;
    });

    // ── 🌙 Overnight Option Momentum (BTST) — start + poll (polled on the 3 SuperTrend status route) ──
    let _bmRun = 0;
    // Each index keeps its own settings: picking the other one puts this one's away and brings that one's back, or its start values
    // the first time. Lots, slippage and To are shared. 🧩 Combined (backtest_btst_combined.js) runs both sets.
    const BM_OWN = { mark_at: 'bmMark', premium_min: 'bmMin', premium_max: 'bmMax', rise_pct: 'bmRise', buy_until: 'bmUntil', sl_pct: 'bmSl', sell_at: 'bmSell',
                     side: 'bmSide', expiry_day: 'bmExpiry', near_day_pct: 'bmNear', avg5_pct: 'bmAvg5', vix_rise_pct: 'bmVix', book_pct: 'bmBook' };
    const bmStart = (symbol) => {
        const out = {}, x = BM_INDEX[symbol];
        Object.entries(BM_OWN).forEach(([k, id]) => { const el = document.getElementById(id); if (el) out[k] = el.options ? ([...el.options].find(o => o.defaultSelected) || el.options[0]).value : el.defaultValue; });
        return { ...out, premium_min: String(x.min), premium_max: String(x.max), vix_rise_pct: String(x.vix), start_date: x.from };
    };
    const bmKept = {};
    let bmShown = document.getElementById('bmSymbol')?.value || 'NIFTY';
    window.BmSettings = () => {
        const { start_date, end_date, ...now } = bmPayload(), settings = {}, since = {};
        Object.keys(BM_INDEX).forEach(symbol => {
            const { start_date: _, ...own } = bmKept[symbol] || bmStart(symbol);
            settings[symbol] = symbol === now.symbol ? now : { ...now, ...own, symbol };
            since[symbol] = BM_INDEX[symbol].from;
        });
        return { settings, since };
    };
    // The Combined popup's ⚡ Optimize: these become that index's settings, on the form if it is the one shown.
    window.BmApply = (symbol, own) => {
        const shown = document.getElementById('bmSymbol').value === symbol;
        if (!shown) bmKept[symbol] = { ...(bmKept[symbol] || bmStart(symbol)) };
        Object.entries(BM_OWN).forEach(([k, id]) => {
            if (own[k] == null) return;
            if (shown) document.getElementById(id).value = String(own[k]); else bmKept[symbol][k] = String(own[k]);
        });
    };
    // The 🌙 Overnight Momentum group: its row's settings on the form, the other index's kept beside them for 🧩 Combined.
    const bmShow = (symbol) => { const el = document.getElementById('bmSymbol'); if (el.value !== symbol) { el.value = symbol; el.dispatchEvent(new Event('change')); } };
    window.BmLiveRow = () => {
        const row = strategySelect?.selectedOptions[0]?.dataset.bmRow, live = window.BM_LIVE, start = document.getElementById('startDate');
        if (!row) return;
        live.rows.forEach(r => window.BmApply(r.symbol, r.params));
        bmShow(row);
        start.value = live.since;
        document.getElementById('bmLots').value = 1;
        document.getElementById('bmSlip').value = 0.5;
    };
    window.BmLiveRow();
    document.getElementById('bmSymbol')?.addEventListener('change', e => {
        const x = BM_INDEX[e.target.value];
        if (!x) return;
        const now = bmPayload();
        if (bmShown !== now.symbol) bmKept[bmShown] = Object.fromEntries([...Object.keys(BM_OWN), 'start_date'].map(k => [k, now[k]]));
        bmShown = now.symbol;
        const own = bmKept[bmShown] || bmStart(bmShown);
        Object.entries(BM_OWN).forEach(([k, id]) => { document.getElementById(id).value = own[k]; });
        document.getElementById('startDate').value = own.start_date;
        const panel = document.getElementById('bmOptimisePanel');      // the board on show is the other index's
        if (panel) panel.style.display = 'none';
    });
    function bmPayload() {
        const v = id => document.getElementById(id)?.value;
        return {
            symbol: v('bmSymbol'), start_date: v('startDate'), end_date: v('endDate'), mark_at: v('bmMark'), premium_min: v('bmMin'), premium_max: v('bmMax'),
            rise_pct: v('bmRise'), buy_until: v('bmUntil'), sl_pct: v('bmSl'), sell_at: v('bmSell'), side: v('bmSide'),
            expiry_day: v('bmExpiry'), slippage_pct: v('bmSlip'), lots: v('bmLots'),
            near_day_pct: v('bmNear') || 0, avg5_pct: v('bmAvg5') || 0, vix_rise_pct: v('bmVix') || 0, book_pct: v('bmBook') || 0,
        };
    }
    async function runBtstMomentum() {
        const payload = bmPayload();
        const myRun = ++_bmRun;
        const stale = () => myRun !== _bmRun || strategySelect?.value !== 'btst_momentum';
        resultsArea.style.display = 'none';
        ['btTradesSection', 'periodBreakdownSection'].forEach(id => { const el = document.getElementById(id); if (el) el.style.display = 'none'; });
        _showOptLoader('Running Overnight Option Momentum', 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/btst-momentum', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (stale()) { if (myRun === _bmRun) _hideOptLoader(); return; }
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (stale()) { if (myRun === _bmRun) _hideOptLoader(); return; }
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Running Overnight Option Momentum', `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            const s = data.summary || {};
            if (s.warning) window.showNotification(s.warning, 'info');
            displayResults(data);
        } catch (err) {
            if (stale()) return;
            _hideOptLoader();
            console.error('Overnight Option Momentum error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // ── 🌙 Overnight Option Momentum ⚡ Find Best Params ──
    // The page's pick time, premium range, slippage and lots are the rule; the server tries the rest. USE = the row's BACKTEST.
    async function runBmOptimise() {
        const payload = bmPayload();
        const myRun = ++_bmRun;                 // shared with BACKTEST: the newer one wins
        const stale = () => myRun !== _bmRun || strategySelect?.value !== 'btst_momentum';
        const title = 'Overnight Option Momentum: Find Best Params';
        const panel = document.getElementById('bmOptimisePanel');
        _showOptLoader(title, 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/btst-momentum/optimise', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Find Best Params failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (stale()) { if (myRun === _bmRun) _hideOptLoader(); return; }
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (stale()) { if (myRun === _bmRun) _hideOptLoader(); return; }
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader(title, `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Find Best Params failed');
            renderBmBoard(data);
            if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
        } catch (err) {
            if (stale()) return;
            _hideOptLoader();
            console.error('Overnight Option Momentum optimise error:', err);
            window.showNotification(err.message || 'Find Best Params failed', 'error');
        }
    }
    function renderBmBoard(data) {
        const m = data.meta || {};
        const n = v => (v || 0).toLocaleString('en-IN');
        const rows = [{ ...(data.star || {}), _star: true }, ...(data.rows || [])];
        rows.forEach(r => { const y = window.BtYearReturn && window.BtYearReturn(r.net, r.capital, m.start, m.end); r.year_x = y ? y.x : null; r.year_rs = y ? y.perYear : null; });
        const meta = document.getElementById('bmOptMeta');
        if (meta) meta.textContent = `${m.symbol} · ${m.start} → ${m.end} · ${n(m.sessions)} sessions · picked at ${m.mark_at}, ₹${m.premium_min}-${m.premium_max} (from the form)`
            + ` · slippage ${m.slippage_pct} % each side · ${m.lots} lot, after brokerage · ${n(data.combos)} settings, ${n(data.different)} different ones with ≥ ${data.min_trades} trades, ${n(data.profitable)} of them profitable`
            + ` · halves split at ${data.half}` + ((m.notes || []).length ? ' · ⚠ ' + m.notes.join(' · ') : '')
            + (m.symbol === 'SENSEX' ? ' · ⚠ A top row is not a promise: SENSEX option prices start in May 2024, too short a time to check one. Its leaders are all PE only, probably because the market suited PE in these years: on NIFTY, CE led in 2020-22 and PE after that. Prefer CE + PE rows with both halves in profit.'
                : ' · ⚠ A top row is not a promise: the best 20 NIFTY settings of 2019-22 were all CE only and then made about ₹61,000 in 2023-26, against ₹4,02,000 for this page\'s own settings. Look for CE + PE rows with both halves and the last year in profit.');
        const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
        const sgn = v => v == null ? '—' : (v >= 0 ? '+₹' : '−₹') + R(v);
        const cols = [
            { key: '_rank', label: '#', render: (_, r) => r._star ? '★' : String(rows.indexOf(r)), title: (_, r) => r._star ? 'The settings on the form now' : '' },
            { key: 'rise_pct', label: 'Buy when up', sortable: true, format: v => v + ' %' },
            { key: 'sl_pct', label: 'Stop', sortable: true, format: v => +v ? v + ' %' : 'none' },
            { key: 'sell_at', label: 'Sell at', sortable: true, thTitle: 'Next session' },
            { key: 'buy_until', label: 'Buy until', sortable: true },
            { key: 'side', label: 'Buy', sortable: true, format: v => ({ both: 'CE + PE', ce: 'CE', pe: 'PE' })[v] || v },
            { key: 'expiry_day', label: 'Expiry day', sortable: true, format: v => ({ next: 'next week', skip: 'no trade', same: 'same day' })[v] || v },
            { key: 'near_day_pct', label: 'Yesterday H/L', sortable: true, format: v => +v ? `≤ ${v} %` : 'off', thTitle: 'Filter: skip a buy while the index is still further than this from yesterday\'s high (CE) / low (PE)' },
            { key: 'avg5_pct', label: '5-day avg', sortable: true, format: v => +v ? `≤ ${v} %` : 'off', thTitle: 'Filter: skip a buy while the index is further than this on the wrong side of its 5-day average' },
            { key: 'vix_rise_pct', label: 'VIX', sortable: true, format: v => +v ? `≤ +${v} %` : 'off', thTitle: 'Filter: skip a buy while India VIX is further than this over its 10-day average' },
            { key: 'book_pct', label: 'Sell 15:25', sortable: true, format: v => +v ? `up ${v} %` : 'off', thTitle: 'An option up this much at 15:25 is sold then, not carried overnight' },
            { key: 'score', label: 'Score', align: 'right', strong: true, sortable: true, thTitle: '(Net ÷ Max DD) × (Win % ÷ 50)' },
            { key: 'trades', label: 'Trades', align: 'right', sortable: true },
            { key: 'win', label: 'Win %', align: 'right', sortable: true },
            { key: 'net', label: 'Net ₹', align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'dd', label: 'Max DD ₹', align: 'right', sortable: true, format: v => v ? '−₹' + R(v) : '₹0', tone: v => v ? 'neg' : '' },
            { key: 'worst', label: 'Worst ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'pf', label: 'PF', align: 'right', sortable: true },
            { key: 'capital', label: 'Capital ₹', align: 'right', sortable: true, format: v => v == null ? '—' : '₹' + R(v),
              title: (_, r) => `Most premium open at once ₹${R(r.premium_open)} + max drawdown ₹${R(r.dd)}`, thTitle: 'Most option premium open at once + max drawdown' },
            { key: 'year_x', label: 'Return a year', align: 'right', sortable: true, format: v => v == null ? '—' : Math.round(v * 100) + ' %',
              title: (_, r) => `${sgn(r.year_rs)} a year ÷ capital`, thTitle: 'Average net profit a year ÷ capital' },
            { key: 'h1', label: '1st half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'h2', label: '2nd half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'last_year', label: 'Last year ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: 'Trades of the last 365 days' },
            { key: 'years_up', label: 'Years +', align: 'right', sortable: true, format: (v, r) => `${v} of ${r.years}`, thTitle: 'Calendar years that made money' },
            { key: 'stops', label: 'Stopped', align: 'right', sortable: true },
            { key: '_use', label: 'Use', render: (_, r) => `<button class="btn-recalculate bm-use" data-i="${rows.indexOf(r)}">USE</button>` },
        ];
        const grid = document.getElementById('bmOptGrid');
        DataGrid.mountSortable(grid, { columns: cols, rows, empty: `No setting reached ${data.min_trades || 30} trades`, rowClass: r => r._star ? 'opt-star-row' : '' });
        grid.onclick = e => {
            const b = e.target.closest('.bm-use');
            if (!b) return;
            e.preventDefault(); b.blur();
            const r = rows[+b.dataset.i];
            Object.entries({ bmSymbol: m.symbol, bmMark: m.mark_at, bmMin: m.premium_min, bmMax: m.premium_max, bmSlip: m.slippage_pct, bmLots: m.lots, startDate: m.start, endDate: m.end,
                             bmRise: r.rise_pct, bmSl: r.sl_pct, bmSell: r.sell_at, bmUntil: r.buy_until, bmSide: r.side, bmExpiry: r.expiry_day,
                             bmNear: r.near_day_pct, bmAvg5: r.avg5_pct, bmVix: r.vix_rise_pct, bmBook: r.book_pct })
                .forEach(([id, val]) => { const el = document.getElementById(id); if (el && val != null) el.value = String(val); });
            bmShown = m.symbol;
            window.showNotification('Settings filled, running BACKTEST on this row', 'success');
            runBtstMomentum().then(() => { if (resultsArea.offsetParent) resultsArea.scrollIntoView({ behavior: 'smooth', block: 'start' }); });
        };
    }
    document.getElementById('bmRecalcOptBtn')?.addEventListener('click', () => runBmOptimise());

    // ── 📊 RSI VWAP Logic — start + poll (polled on the 3 SuperTrend status route) ──
    let _rvRun = 0;
    function rvPayload() {
        const v = (id, d) => { const el = document.getElementById(id); return el && el.value !== '' ? el.value : d; };
        return {
            start_date: document.getElementById('startDate')?.value, end_date: document.getElementById('endDate')?.value,
            start: v('rvStart', '09:20'), end: v('rvEnd', '15:00'), window: parseInt(v('rvWindow', 1)),
            charts: v('rvCharts', 'all'), side: v('rvSide', 'auto'),
            sma_len: parseInt(v('rvSma', 6)), rsi_len: parseInt(v('rvRsi', 14)), rsi_ma: v('rvRsiMa', 'ema'),
            rsi_ma_len: parseInt(v('rvRsiMaLen', 14)), touch_pct: parseFloat(v('rvTouch', 0.5)),
            index_touch_pct: parseFloat(v('rvIdxTouch', 0.02)), rsi_touch: parseFloat(v('rvRsiTouch', 1)),
            sma_exit: v('rvSmaExit', 'true') === 'true', sl_pts: parseFloat(v('rvSl', 20)),
            trail_step: parseFloat(v('rvTrail', 20)), target_pts: parseFloat(v('rvTarget', 0)),
            max_trades: parseInt(v('rvMax', 1)), square_off: v('rvSquare', '15:15'),
            lots: Math.max(1, parseInt(v('rvLots', 1))),
        };
    }
    async function runRsiVwap() {
        const payload = rvPayload();
        const myRun = ++_rvRun;
        resultsArea.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader('Running RSI VWAP Logic', 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/rsi-vwap', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Backtest failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _rvRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _rvRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Running RSI VWAP Logic', `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Backtest failed');
            const s = data.summary || {};
            if (s.warning) window.showNotification(s.warning, 'info');
            window.showNotification(`${s.sessions_loaded || 0} of ${s.sessions || 0} sessions read · ${s.signal_days || 0} with a signal`, 'info');
            displayResults(data);
        } catch (err) {
            if (myRun !== _rvRun) return;
            _hideOptLoader();
            console.error('RSI VWAP error:', err);
            window.showNotification(err.message || 'Backtest failed', 'error');
            const ph = document.getElementById('btRightPlaceholder');
            if (ph) ph.style.display = '';
        }
    }

    // ── 📊 RSI VWAP Logic ⚡ Find Best Params ──
    // The page's indicator lengths / Signal from / Buy / square-off are the rule; the server sweeps Signal until, touches
    // apart, the three touch distances, charts and the exits (one trade a day), ranked on Score. USE fills the boxes.
    let _rvOptRun = 0, _rvBoard = null;
    async function runRvOptimise() {
        const payload = rvPayload();
        const myRun = ++_rvOptRun;
        const panel = document.getElementById('rvOptimisePanel');
        _showOptLoader('RSI VWAP Logic — Find Best Params', 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/rsi-vwap/optimise', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Find Best Params failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _rvOptRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _rvOptRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('RSI VWAP Logic — Find Best Params', `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Find Best Params failed');
            renderRvBoard(data);
            if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
        } catch (err) {
            if (myRun !== _rvOptRun) return;
            _hideOptLoader();
            console.error('RSI VWAP optimise error:', err);
            window.showNotification(err.message || 'Find Best Params failed', 'error');
        }
    }
    function renderRvBoard(data) {
        _rvBoard = data;
        const m = data.meta || {};
        const rows = [{ ...(data.star || {}), _star: true }, ...(data.rows || [])];
        const meta = document.getElementById('rvOptMeta');
        if (meta) meta.textContent = `${m.start} → ${m.end} · ${m.sessions || 0} sessions · SMA ${m.sma_len} · RSI ${m.rsi_len} / ${String(m.rsi_ma || '').toUpperCase()} ${m.rsi_ma_len}`
            + ` · signal from ${m.start_candle || '—'} · buy ${m.side} · sq-off ${m.square_off} · ${(data.combos || 0).toLocaleString('en-IN')} combos, ${(data.tested || 0).toLocaleString('en-IN')} with ≥ ${m.min_trades} trades`
            + ` · one trade a day · ${m.lots} lot, after brokerage · RBI-day entries dropped, as BACKTEST · settings booking the same trades shown once (Same)`
            + ` · halves split at ${m.half}` + (m.notes && m.notes.length ? ' · ⚠ ' + m.notes.join(' · ') : '') + ' · in-sample';
        const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
        const sgn = v => v == null ? '—' : (v >= 0 ? '+₹' : '−₹') + R(v);
        const neg = v => v == null ? '—' : (v ? '−₹' + R(v) : '₹0');
        const off0 = v => (+v ? v : 'off');
        const cols = [
            { key: '_use', label: 'Use', render: (_, r) => `<button class="btn-recalculate rv-use" data-i="${rows.indexOf(r)}">USE</button>` },
            { key: '_rank', label: '#', render: (_, r) => r._star ? '★' : String(rows.indexOf(r)), title: (_, r) => r._star ? 'The page\'s own settings (as BACKTEST runs them)' : '' },
            { key: 'end', label: 'Until', sortable: true, thTitle: 'Signal until (the last candle close checked)' },
            { key: 'window', label: 'Apart', sortable: true, thTitle: 'Touches apart (candles)' },
            { key: 'touch_pct', label: 'Touch % opt', sortable: true }, { key: 'index_touch_pct', label: 'Touch % NIFTY', sortable: true,
              format: (v, r) => r.charts === 'options' ? '—' : v },
            { key: 'rsi_touch', label: 'RSI touch', sortable: true },
            { key: 'charts', label: 'Charts', sortable: true, format: v => v === 'all' ? 'NIFTY+CE+PE' : 'CE+PE' },
            { key: 'sl_pts', label: 'SL pts', sortable: true, format: off0 }, { key: 'trail_step', label: 'Trail', sortable: true, format: off0 },
            { key: 'target_pts', label: 'Target', sortable: true, format: off0 },
            { key: 'sma_exit', label: '< SMA', sortable: true, format: v => v ? 'on' : 'off' },
            { key: 'score', label: 'Score', align: 'right', strong: true, sortable: true, thTitle: '(Net ÷ Max DD) × (Win % ÷ 50)' },
            { key: 'trades', label: 'Trades', align: 'right', sortable: true },
            { key: 'win', label: 'Win %', align: 'right', sortable: true },
            { key: 'net', label: 'Net ₹', align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'dd', label: 'Max DD ₹', align: 'right', sortable: true, format: neg, tone: v => v ? 'neg' : '' },
            _capGridCol(rows, r => r.dd),
            { key: 'worst', label: 'Worst ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'pf', label: 'PF', align: 'right', sortable: true },
            { key: 'h1', label: '1st half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'h2', label: '2nd half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'same', label: 'Same', align: 'right', sortable: true, format: v => v == null ? '—' : v,
              thTitle: 'How many swept settings booked exactly these trades' },
            { key: 'trail_exits', label: 'Trail / SL / SMA / Tgt / Time',
              render: (_, r) => r._star ? '—' : `${r.trail_exits} / ${r.stops} / ${r.sma_exits} / ${r.targets} / ${r.time_exits}` },
        ];
        const grid = document.getElementById('rvOptGrid');
        DataGrid.mountSortable(grid, { columns: cols, rows, empty: `No combination reached ${m.min_trades || 10} trades`,
            rowClass: r => r._star ? 'opt-star-row' : '' });
        grid.onclick = e => { const b = e.target.closest('.rv-use'); if (b) applyRvRow(rows[+b.dataset.i]); };
    }
    function applyRvRow(r) {
        const set = (id, val) => { const el = document.getElementById(id); if (el != null && val != null) el.value = String(val); };
        set('rvEnd', r.end); set('rvWindow', r.window); set('rvTouch', r.touch_pct); set('rvIdxTouch', r.index_touch_pct);
        set('rvRsiTouch', r.rsi_touch); set('rvCharts', r.charts); set('rvSl', r.sl_pts); set('rvTrail', r.trail_step);
        set('rvTarget', r.target_pts); set('rvSmaExit', r.sma_exit ? 'true' : 'false');
        if (!r._star) set('rvMax', 1);
        window.showNotification('Settings filled — BACKTEST will read this row\'s figures (one trade a day)', 'success');
        document.getElementById('rsiVwapParamsRow')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    document.getElementById('rvRecalcOptBtn')?.addEventListener('click', () => runRvOptimise());

    // ── ⏱️ 10-Minute Range Breakout, Heikin-Ashi — BACKTEST + ⚡ Find Best Params (polled on the 3 SuperTrend status route) ──
    function hrbPayload() {
        const v = (id, d) => { const el = document.getElementById(id); return el && el.value !== '' ? el.value : d; };
        return {
            start_date: document.getElementById('startDate')?.value, end_date: document.getElementById('endDate')?.value,
            stocks: v('hrbStocks', 'movers'), top_n: parseInt(v('hrbTop', 3)), symbols: v('hrbList', ''), direction: v('hrbDir', 'both'),
            range_min: parseInt(v('hrbRange', 10)), candles: v('hrbCandles', 'ha'), confirm: v('hrbConfirm', 'true') === 'true',
            buffer_pct: parseFloat(v('hrbBuffer', 0.04)), trail: v('hrbTrail', 'step'), target_r: parseFloat(v('hrbTarget', 0)),
            max_risk_pct: parseFloat(v('hrbRisk', 0)), entry_until: v('hrbUntil', '15:00'), square_off: v('hrbSquare', '15:15'),
            price_options: !!document.getElementById('hrbOptions')?.checked, lots: Math.max(1, parseInt(v('hrbLots', 1))),
        };
    }
    function hrbStocksChanged() {
        const list = document.getElementById('hrbStocks')?.value === 'list';
        document.getElementById('hrbTopFg').style.display = list ? 'none' : '';
        document.getElementById('hrbListFg').style.display = list ? '' : 'none';
    }
    document.getElementById('hrbStocks')?.addEventListener('change', hrbStocksChanged);
    let _hrbRun = 0;
    /** Start `url` and poll it to its answer; null when another run (or another strategy) has taken over. */
    async function _hrbTask(url, title) {
        const myRun = ++_hrbRun;
        const stale = () => myRun !== _hrbRun || strategySelect?.value !== 'range_break_ha';
        _showOptLoader(title, 'Starting…');
        try {
            let data = await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(hrbPayload()) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || `${title} failed`);
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (stale()) { if (myRun === _hrbRun) _hideOptLoader(); return null; }
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader(title, `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            if (stale()) { if (myRun === _hrbRun) _hideOptLoader(); return null; }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || `${title} failed`);
            return data;
        } catch (err) {
            if (myRun !== _hrbRun) return null;
            _hideOptLoader();
            console.error(`${title}:`, err);
            window.showNotification(err.message || `${title} failed`, 'error');
            return null;
        }
    }
    async function runRangeBreakHa() {
        resultsArea.style.display = 'none';
        ['btTradesSection', 'periodBreakdownSection'].forEach(id => { const el = document.getElementById(id); if (el) el.style.display = 'none'; });
        const data = await _hrbTask('/api/backtest/range-break-ha', 'Running 10-Min Range Breakout');
        if (!data) {
            const ph = document.getElementById('btRightPlaceholder');
            if (ph && strategySelect?.value === 'range_break_ha') ph.style.display = '';
            return;
        }
        if (data.summary?.warning) window.showNotification(data.summary.warning, 'info');
        displayResults(data);
    }
    async function runHrbOptimise() {
        const data = await _hrbTask('/api/backtest/range-break-ha/optimise', '10-Min Range Breakout: Find Best Params');
        if (!data) return;
        renderHrbBoard(data);
        const panel = document.getElementById('hrbOptimisePanel');
        if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
    }
    function applyHrbRow(r) {
        const set = (id, val) => { const el = document.getElementById(id); if (el && val != null) el.value = String(val); };
        set('hrbRange', r.range_min); set('hrbCandles', r.candles); set('hrbConfirm', r.confirm); set('hrbDir', r.direction);
        if (r.top_n) set('hrbTop', r.top_n);
        set('hrbUntil', r.entry_until); set('hrbRisk', r.max_risk_pct); set('hrbTarget', r.target_r); set('hrbTrail', r.trail);
        const box = document.getElementById('hrbOptions'); if (box) box.checked = r.basis === 'stock_option';
        window.showNotification('Settings filled. BACKTEST will show this row\'s figures.', 'success');
        document.getElementById('rangeBreakHaParamsRow')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    function renderHrbBoard(data) {
        const m = data.meta || {}, opt = m.on_option;
        const rows = [{ ...(data.star || {}), _star: true }, ...(data.rows || [])];
        const meta = document.getElementById('hrbOptMeta');
        if (meta) meta.textContent = `${m.start} → ${m.end} · ${m.sessions || 0} days · ${m.movers ? 'top movers of ' + m.symbols + ' stocks' : m.symbols + ' names'}`
            + ` · ${(data.combos || 0).toLocaleString('en-IN')} settings tried on the stock's price · at least ${m.min_trades} trades · ${m.lots} lot · `
            + (opt ? 'the best 15 booked on their options and ranked on that' : 'stock price × lot after futures charges')
            + ' · no slippage' + (m.notes?.length ? ' · ⚠ ' + m.notes.join(' ') : '') + ' · chosen on these same dates, so expect less on new ones';
        const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
        const sgn = v => v == null ? '—' : (v >= 0 ? '+₹' : '−₹') + R(v);
        const TRAIL = { step: 'Steps up', cost: 'To cost', two_ha: 'Two candles', none: 'Fixed' };
        const cols = [
            { key: '_use', label: 'Use', render: (_, r) => `<button class="btn-recalculate hrb-use" data-i="${rows.indexOf(r)}">USE</button>` },
            { key: '_rank', label: '#', render: (_, r) => r._star ? '★' : String(rows.indexOf(r)), title: (_, r) => r._star ? 'The page\'s own settings' : r.same > 1 ? `${r.same} settings book these same trades` : '' },
            ...(m.movers ? [{ key: 'top_n', label: 'Movers', sortable: true }] : []),
            { key: 'direction', label: 'Side', sortable: true, format: v => ({ both: 'Both', long: 'Buy', short: 'Sell' }[v] || v) },
            { key: 'range_min', label: 'Range', sortable: true, format: v => `${v}m` },
            { key: 'candles', label: 'Candles', sortable: true, format: v => v === 'ha' ? 'Heikin-Ashi' : 'Normal' },
            { key: 'confirm', label: '1-min', sortable: true, format: v => v ? 'On' : 'Off' },
            { key: 'trail', label: 'Stop after 1R', sortable: true, format: v => TRAIL[v] || v },
            { key: 'target_r', label: 'Target', sortable: true, format: v => v ? `1 : ${v}` : 'None' },
            { key: 'max_risk_pct', label: 'Max stop %', sortable: true, format: v => v || 'Any' },
            { key: 'entry_until', label: 'Until', sortable: true },
            { key: 'score', label: 'Score', align: 'right', strong: true, sortable: true, thTitle: '(Net ÷ Max DD) × (Win % ÷ 50)' },
            { key: 'trades', label: 'Trades', align: 'right', sortable: true, render: (_, r) => opt && r.found !== r.trades ? `${r.waiting ? '⏳ ' : ''}${r.trades} of ${r.found}` : String(r.trades ?? '—'),
              title: (_, r) => r.waiting ? `${r.waiting} trades have an option price still to be read: this row can change` : opt ? 'Trades with an option price, of all this setting takes' : '' },
            { key: 'win', label: 'Win %', align: 'right', sortable: true },
            { key: 'net', label: 'Net ₹', align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'dd', label: 'Max DD ₹', align: 'right', sortable: true, format: v => v ? '−₹' + R(v) : '₹0', tone: v => v ? 'neg' : '' },
            _capGridCol(rows, r => r.dd, opt ? '' : '. On the stock\'s price: a fifth of its value (margin)'),
            { key: 'pf', label: 'PF', align: 'right', sortable: true },
            { key: 'avg', label: 'Avg ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'worst', label: 'Worst ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'targets', label: 'Target / Stop / Trailed / 15:15', render: (_, r) => `${r.targets} / ${r.stops} / ${r.trailed} / ${r.time_exits}` },
            { key: 'h1', label: '1st half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: `Before ${m.half}` },
            { key: 'h2', label: '2nd half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: `From ${m.half}` },
        ];
        const grid = document.getElementById('hrbOptGrid');
        DataGrid.mountSortable(grid, { columns: cols, rows, empty: `No setting reached ${m.min_trades} trades`, rowClass: r => r._star ? 'opt-star-row' : '' });
        grid.onclick = e => { const b = e.target.closest('.hrb-use'); if (b) applyHrbRow(rows[+b.dataset.i]); };
    }
    document.getElementById('hrbRecalcOptBtn')?.addEventListener('click', () => runHrbOptimise());

    // ── ⚡ 1-Minute Option Selling Scalp — BACKTEST + ⚡ Find Best Params (polled on the 3 SuperTrend status route) ──
    function mscPayload() {
        const v = (id, d) => { const el = document.getElementById(id); return el && el.value !== '' ? el.value : d; };
        return {
            start_date: document.getElementById('startDate')?.value, end_date: document.getElementById('endDate')?.value,
            symbol: v('mscSymbol', 'NIFTY'), action: v('mscAction', 'sell'), sma_len: parseInt(v('mscSma', 200)), rsi_len: parseInt(v('mscRsi', 14)), rsi_lo: parseFloat(v('mscRsiLo', 35)),
            rsi_hi: parseFloat(v('mscRsiHi', 65)), adx_len: 14, adx_min: parseFloat(v('mscAdx', 15)), side: v('mscSide', 'both'),
            trigger: v('mscTrigger', 'level'), itm_pts: parseInt(v('mscItm', 100)), expiry_rule: v('mscExpiry', 'video'),
            sl_pct: parseFloat(v('mscSl', 10)), target_pct: parseFloat(v('mscTarget', 40)), lock_pct: parseFloat(v('mscLock', 20)),
            trail_pct: parseFloat(v('mscTrail', 0)), max_loss_pts: parseFloat(v('mscMaxLoss', 0)), min_gap_pct: parseFloat(v('mscGap', 0)),
            min_range: parseFloat(v('mscRange', 0)), cooldown: parseInt(v('mscCool', 0)), vix_mins: parseInt(v('mscVix', 0)),
            entry_from: v('mscFrom', '09:30'), entry_until: v('mscUntil', '15:00'), square_off: v('mscSquare', '15:24'),
            slippage_pct: parseFloat(v('mscSlip', 0)), capital_per_lot: parseFloat(v('mscCapital', 200000)),
            lots: Math.max(1, parseInt(v('mscLots', 1))),
        };
    }
    let _mscRun = 0;
    /** Start `url` and poll it to its answer; null when another run (or another strategy) has taken over. */
    async function _mscTask(url, title) {
        const myRun = ++_mscRun;
        const stale = () => myRun !== _mscRun || strategySelect?.value !== 'one_min_scalp';
        _showOptLoader(title, 'Starting…');
        try {
            let data = await (await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(mscPayload()) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || `${title} failed`);
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (stale()) { if (myRun === _mscRun) _hideOptLoader(); return null; }
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader(title, `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            if (stale()) { if (myRun === _mscRun) _hideOptLoader(); return null; }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || `${title} failed`);
            return data;
        } catch (err) {
            if (myRun !== _mscRun) return null;
            _hideOptLoader();
            console.error(`${title}:`, err);
            window.showNotification(err.message || `${title} failed`, 'error');
            return null;
        }
    }
    async function runOneMinScalp() {
        resultsArea.style.display = 'none';
        ['btTradesSection', 'periodBreakdownSection'].forEach(id => { const el = document.getElementById(id); if (el) el.style.display = 'none'; });
        const data = await _mscTask('/api/backtest/one-min-scalp', 'Running 1-Min Scalping');
        if (!data) {
            const ph = document.getElementById('btRightPlaceholder');
            if (ph && strategySelect?.value === 'one_min_scalp') ph.style.display = '';
            return;
        }
        if (data.summary?.warning) window.showNotification(data.summary.warning, 'info');
        displayResults(data);
    }
    async function runMscOptimise() {
        const data = await _mscTask('/api/backtest/one-min-scalp/optimise', '1-Min Scalping: Find Best Params');
        if (!data) return;
        renderMscBoard(data);
        const panel = document.getElementById('mscOptimisePanel');
        if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
    }
    function applyMscRow(r) {
        document.getElementById('mscAction').value = r.action || 'sell';
        const set = (id, val) => { const el = document.getElementById(id); if (el && val != null) el.value = String(val); };
        set('mscRsiHi', r.rsi_hi); set('mscRsiLo', r.rsi_lo); set('mscAdx', r.adx_min); set('mscSide', r.side); set('mscTrigger', r.trigger);
        set('mscSl', r.sl_pct); set('mscTarget', r.target_pct); set('mscLock', r.lock_pct);
        set('mscTrail', r.trail_pct); set('mscMaxLoss', r.max_loss_pts); set('mscGap', r.min_gap_pct); set('mscRange', r.min_range); set('mscCool', r.cooldown); set('mscVix', r.vix_mins);
        set('mscPreset', 'own');
        window.showNotification('Settings filled. Press BACKTEST to see its trades.', 'success');
        document.getElementById('oneMinScalpParamsRow')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    // 🧩 Combined (backtest_msc_combined.js)
    window.MscForm = { payload: mscPayload, apply(symbol, row, also) {
        const el = document.getElementById('mscSymbol');
        if (el.value !== symbol) { el.value = symbol; el.dispatchEvent(new Event('change')); }
        document.getElementById('mscSlip').value = also.slippage_pct;
        applyMscRow(row);
    } };
    // Settings box: whole sets of numbers. 'improved' = the engine's own page settings (one_min_scalp_engine PAGE_FILTERS + PAGE_TIMES)
    const _MSC_VIDEO = { mscSma: 200, mscRsi: 14, mscRsiLo: 35, mscRsiHi: 65, mscAdx: 15, mscSide: 'both', mscTrigger: 'level', mscItm: 100, mscExpiry: 'video',
        mscSl: 10, mscTarget: 40, mscLock: 20, mscTrail: 0, mscMaxLoss: 0, mscGap: 0, mscRange: 0, mscCool: 0, mscVix: 0, mscFrom: '09:30', mscUntil: '15:00', mscSquare: '15:24' };
    const _MSC_IMPROVED = { ..._MSC_VIDEO, mscTrail: 20, mscMaxLoss: 50, mscGap: 0.05, mscRange: 0.5, mscCool: 15, mscVix: 8, mscUntil: '14:45', mscSquare: '15:28' };
    const _MSC_PRESETS = { improved: _MSC_IMPROVED, best: { ..._MSC_IMPROVED, mscAdx: 0, mscTrigger: 'cross', mscSl: 15, mscLock: 15, mscGap: 0 }, video: _MSC_VIDEO };
    document.getElementById('mscPreset')?.addEventListener('change', e => {
        for (const [id, val] of Object.entries(_MSC_PRESETS[e.target.value] || {})) { const el = document.getElementById(id); if (el) el.value = String(val); }
    });
    // The ⚡ 1-Min Scalping group: its row's settings on the form.
    const _MSC_BOX = { symbol: 'mscSymbol', action: 'mscAction', sma_len: 'mscSma', rsi_len: 'mscRsi', rsi_lo: 'mscRsiLo', rsi_hi: 'mscRsiHi', adx_min: 'mscAdx', side: 'mscSide', trigger: 'mscTrigger',
        itm_pts: 'mscItm', expiry_rule: 'mscExpiry', sl_pct: 'mscSl', target_pct: 'mscTarget', lock_pct: 'mscLock', trail_pct: 'mscTrail', max_loss_pts: 'mscMaxLoss', min_gap_pct: 'mscGap',
        min_range: 'mscRange', cooldown: 'mscCool', vix_mins: 'mscVix', entry_from: 'mscFrom', entry_until: 'mscUntil', square_off: 'mscSquare', slippage_pct: 'mscSlip' };
    window.MscLiveRow = () => {
        const row = strategySelect?.selectedOptions[0]?.dataset.mscRow, live = window.MSC_LIVE, box = id => document.getElementById(id), start = box('startDate');
        if (row) {
            const p = live.rows.find(r => r.symbol === row).params;
            for (const [k, id] of Object.entries(_MSC_BOX)) if (p[k] != null) box(id).value = String(p[k]);
            box('mscPreset').value = 'own';
            box('mscLots').value = 1;
            box('mscCapital').value = 200000;
            start.value = live.since;
        }
    };
    window.MscLiveRow();
    // SENSEX options have prices from 27 May 2024 only
    const _mscFrom = () => document.getElementById('mscSymbol')?.value === 'NIFTY' ? '2020-01-01' : '2024-05-27';
    document.getElementById('mscSymbol')?.addEventListener('change', () => { document.getElementById('startDate').value = _mscFrom(); });
    document.getElementById('oneMinScalpParamsRow')?.addEventListener('input', e => {
        if (e.target.id in _MSC_VIDEO) document.getElementById('mscPreset').value = 'own';       // changed by hand
    });
    function renderMscBoard(data) {
        const m = data.meta || {};
        const rows = [{ ...(data.star || {}), _star: true }, ...(data.rows || [])];
        const meta = document.getElementById('mscOptMeta');
        if (meta) meta.textContent = `${m.symbol === 'BOTH' ? 'NIFTY + SENSEX' : m.symbol} · ${m.start} → ${m.end} · ${m.loaded} of ${m.sessions} days, the same for every row · ${(data.combos || 0).toLocaleString('en-IN')} settings tried, `
            + `${(m.profitable || 0).toLocaleString('en-IN')} of ${(m.distinct || 0).toLocaleString('en-IN')} different ones made money · at least ${m.min_trades} trades · ${m.lots} lot · `
            + (m.slippage_pct ? `slippage ${m.slippage_pct} % each side` : 'no slippage') + (m.notes?.length ? ' · ⚠ ' + m.notes.join(' ') : '')
            + ' · chosen on these same dates, so expect less on new ones';
        const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
        const sgn = v => v == null ? '—' : (v >= 0 ? '+₹' : '−₹') + R(v);
        const off = v => v ? `${v} %` : 'Off';
        const cols = [
            { key: '_use', label: 'Use', render: (_, r) => `<button class="btn-recalculate msc-use" data-i="${rows.indexOf(r)}">USE</button>` },
            { key: '_rank', label: '#', render: (_, r) => r._star ? '★' : String(rows.indexOf(r)), title: (_, r) => r._star ? 'The page\'s own settings' : r.same > 1 ? `${r.same} settings book these same trades` : '' },
            { key: 'action', label: 'Action', sortable: true, format: v => ({ sell: 'Sell', buy: 'Buy', both: 'Sell + Buy' }[v] || v) },
            { key: 'side', label: 'Option', sortable: true, thTitle: 'PE sold or CE bought: index above the SMA. CE sold or PE bought: below it',
              format: (v, r) => v === 'both' ? 'Both' : r.action === 'both' ? (v === 'pe' ? 'Above SMA' : 'Below SMA') : (v === 'pe') === (r.action !== 'buy') ? 'PE' : 'CE' },
            { key: 'rsi_hi', label: 'RSI', sortable: true, format: (v, r) => `${r.rsi_lo} / ${v}` },
            { key: 'adx_min', label: 'ADX', sortable: true, format: v => v ? `> ${v}` : 'Any' },
            { key: 'trigger', label: 'Again', sortable: true, format: v => v === 'cross' ? 'New cross' : 'At once' },
            { key: 'sl_pct', label: 'Stop', sortable: true, format: off },
            { key: 'target_pct', label: 'Target', sortable: true, format: off },
            { key: 'lock_pct', label: 'To cost at', sortable: true, format: off },
            { key: 'trail_pct', label: 'Trail', sortable: true, format: off, thTitle: 'After the stop is at cost, it follows the option’s best price' },
            { key: 'max_loss_pts', label: 'Max loss', sortable: true, format: v => v ? `${v} pts` : 'Off', thTitle: 'The stop is never further than this' },
            { key: 'min_gap_pct', label: 'From SMA', sortable: true, format: v => v ? `> ${v} %` : 'Any', thTitle: 'How far NIFTY must be from the SMA' },
            { key: 'min_range', label: 'Day range', sortable: true, format: v => v ? `> ${v} ×` : 'Any', thTitle: 'How much NIFTY must have moved, against its usual day' },
            { key: 'cooldown', label: 'Wait', sortable: true, format: v => v ? `${v} min` : 'Off', thTitle: 'After a trade that made nothing' },
            { key: 'vix_mins', label: 'VIX', sortable: true, format: v => v ? `Not up in ${v} min` : 'Any', thTitle: 'No sale while India VIX is higher than this many minutes before' },
            { key: 'score', label: 'Score', align: 'right', strong: true, sortable: true, thTitle: '(Net ÷ Max DD) × (Win % ÷ 50)' },
            { key: 'trades', label: 'Trades', align: 'right', sortable: true },
            { key: 'win', label: 'Win %', align: 'right', sortable: true },
            { key: 'net', label: 'Net ₹', align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'dd', label: 'Max DD ₹', align: 'right', sortable: true, format: v => v ? '−₹' + R(v) : '₹0', tone: v => v ? 'neg' : '' },
            _capGridCol(rows, r => r.dd, '. Sold: the Capital per Lot box. Bought: the dearest option paid for'),
            { key: 'year_return', label: 'Return a year', align: 'right', sortable: true, format: v => v == null ? '—' : `${v} %`, tone: DataGrid.sign, thTitle: 'Net ₹ a year ÷ Capital ₹, on the days read' },
            { key: 'pf', label: 'PF', align: 'right', sortable: true },
            { key: 'avg', label: 'Avg ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: 'After brokerage. Slippage of 1 point costs ₹65 a lot' },
            { key: 'worst', label: 'Worst ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'targets', label: 'Target / Stop / At cost / Trailed / Time', render: (_, r) => `${r.targets} / ${r.stops} / ${r.at_cost} / ${r.trailed} / ${r.time_exits}` },
            { key: 'h1', label: '1st half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: `Before ${m.half}` },
            { key: 'h2', label: '2nd half ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign, thTitle: `From ${m.half}` },
        ];
        const grid = document.getElementById('mscOptGrid');
        DataGrid.mountSortable(grid, { columns: cols, rows, empty: `No setting reached ${m.min_trades} trades`, rowClass: r => r._star ? 'opt-star-row' : '' });
        grid.onclick = e => { const b = e.target.closest('.msc-use'); if (b) applyMscRow(rows[+b.dataset.i]); };
    }
    document.getElementById('mscRecalcOptBtn')?.addEventListener('click', () => runMscOptimise());
    document.getElementById('mscPairBtn')?.addEventListener('click', () => window.MscCombined?.open());

    // ── 🧮 Index Contribution ⚡ Find Best Params ──
    // The page's Decide at / Reference / Candle / Refit are the rule; the server sweeps the rest on stock ₹, re-prices
    // the leaders on the stock options and ranks on that (Score = net ÷ max DD × win % ÷ 50). USE fills the boxes.
    function ictPayload() {
        const v = (id, d) => { const el = document.getElementById(id); return el && el.value !== '' ? el.value : d; };
        return {
            start_date: document.getElementById('startDate')?.value, end_date: document.getElementById('endDate')?.value,
            decide_at: v('ictDecide', '09:20'), top_n: parseInt(v('ictTopN', 5)), min_lead: parseFloat(v('ictLead', 0)),
            direction: v('ictDir', 'both'), tf: parseInt(v('ictTf', 5)), ref: v('ictRef', 'open'),
            break_bars: parseInt(v('ictBreak', 1)), buffer_pct: parseFloat(v('ictBuffer', 0)),
            exit_on: v('ictExitOn', 'premium'),
            sl_pct: parseFloat(v('ictSl', 10)), target_pct: parseFloat(v('ictTarget', 20)),
            strong_exit: v('ictStrong', 'true') === 'true', strong_body_pct: parseFloat(v('ictBody', 60)),
            strong_min_pct: parseFloat(v('ictMinBody', 0.1)), square_off: v('ictSquare', '15:15'), refit: v('ictRefit', 'week'),
            price_options: !!document.getElementById('ictOptions')?.checked, lots: Math.max(1, parseInt(v('ictLots', 1))),
        };
    }
    // SL / Target on: the boxes' meaning (and a sensible default) follows it
    function ictExitOnChanged(reset) {
        const on = document.getElementById('ictExitOn')?.value || 'premium';
        const prem = on === 'premium';
        const sl = document.getElementById('ictSl'), tg = document.getElementById('ictTarget');
        const sll = document.getElementById('ictSlLbl'), tgl = document.getElementById('ictTargetLbl');
        if (sll) { sll.textContent = prem ? 'SL % (premium)' : 'SL % (stock)'; sll.title = prem ? 'Stop, % under the option premium bought' : 'Stop on the STOCK price, % from the fill'; }
        if (tgl) { tgl.textContent = prem ? 'Target % (premium)' : 'Target % (stock)'; tgl.title = prem ? 'Target, % over the option premium bought — 1 : 2 against the SL by default' : 'Target on the STOCK price — 1 : 2 against the SL by default'; }
        if (reset && sl && tg) { sl.value = prem ? 10 : 0.5; tg.value = prem ? 20 : 1; }
        if (prem) { const box = document.getElementById('ictOptions'); if (box) box.checked = true; }
    }
    document.getElementById('ictExitOn')?.addEventListener('change', () => ictExitOnChanged(true));
    document.getElementById('ictOptions')?.addEventListener('change', e => {
        const on = document.getElementById('ictExitOn');
        if (!e.target.checked && on && on.value === 'premium') {
            on.value = 'stock'; ictExitOnChanged(true);
            window.showNotification('SL / Target moved to the stock price — a premium exit needs option prices', 'info');
        }
    });
    function applyIctRow(r) {
        const set = (id, val) => { const el = document.getElementById(id); if (el != null && val != null) el.value = String(val); };
        if (r.basis) { set('ictExitOn', r.basis === 'premium' ? 'premium' : 'stock'); ictExitOnChanged(false); }
        set('ictTopN', r.top_n); set('ictLead', r.min_lead); set('ictDir', r.direction);
        set('ictBreak', r.break_bars); set('ictBuffer', r.buffer_pct); set('ictSl', r.sl_pct);
        set('ictTarget', +(r.sl_pct * r.rr).toFixed(4)); set('ictSquare', r.square_off);
        if (r.strong === 'off') set('ictStrong', 'false');
        else { const [b, m] = String(r.strong).split('/'); set('ictStrong', 'true'); set('ictBody', b); set('ictMinBody', m); }
        // the board row's basis: option ₹ when it was ranked on the option, else stock ₹ — so BACKTEST reads the same figures
        const onOpt = r.opt_trades != null || r.basis === 'premium';
        const box = document.getElementById('ictOptions'); if (box) box.checked = onOpt;
        window.showNotification(`Settings filled — BACKTEST will read the row's ${r.basis === 'premium' ? 'Net ₹ / Max DD ₹ (option, premium SL / target)' : onOpt ? 'Opt' : 'stock (Net ₹ / Max DD ₹)'} figures`
            + (onOpt ? '' : ' with "Price on options" off'), 'success');
        document.getElementById('indexContribParamsRow')?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    let _ictOptRun = 0;
    async function runIctOptimise() {
        const payload = ictPayload();
        const myRun = ++_ictOptRun;
        const panel = document.getElementById('ictOptimisePanel');
        _showOptLoader('Index Contribution — Find Best Params', 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/index-contrib/optimise', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Find Best Params failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _ictOptRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _ictOptRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Index Contribution — Find Best Params', `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Find Best Params failed');
            renderIctBoard(data);
            if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
        } catch (err) {
            if (myRun !== _ictOptRun) return;
            _hideOptLoader();
            console.error('Index Contribution optimise error:', err);
            window.showNotification(err.message || 'Find Best Params failed', 'error');
        }
    }
    const ICT_COLS_KEY = 'bt_ict_cols_v1';
    let _ictBoard = null;
    function _ictHidden() { try { return new Set(JSON.parse(localStorage.getItem(ICT_COLS_KEY) || '[]')); } catch (e) { return new Set(); } }
    function renderIctBoard(data) {
        _ictBoard = data;
        const m = data.meta || {};
        const rows = [{ ...(data.star || {}), _star: true }, ...(data.rows || [])];
        const prem = m.exit_on === 'premium';
        const optRows = rows.filter(r => r.opt_trades != null).length;
        const tried = (data.rows || []).filter(r => r.opt_priced != null);
        const covered = (data.rows || []).filter(r => r.covered).length;
        const meta = document.getElementById('ictOptMeta');
        if (meta) meta.textContent = `${m.start} → ${m.end} · ${m.sessions || 0} sessions · decide ${m.decide_at} · `
            + `${m.ref === 'open' ? '09:15 candle' : 'first candle from ' + m.decide_at} · ${m.tf}m · ${(data.combos || 0).toLocaleString('en-IN')} ${prem ? 'entry settings walked on the stock · ' : 'combos '}`
            + `${prem ? '' : '≥ 30 trades · '}${m.lots} lot · RBI-day entries dropped, as BACKTEST · `
            + (prem ? `SL / target on the PREMIUM: the best ${m.entries_priced || 0} entry settings (stock walk) × ${m.pairs || 0} premium SL / target pairs, `
                      + `booked on the option as BACKTEST books it — ${covered} of ${tried.length} rows have ≥ 90 % of legs priced (ranked first)`
               : optRows ? `ranked on the option (${optRows} of ${tried.length} re-priced rows had ≥ 90 % of legs)`
                         : 'ranked on the stock (no row had ≥ 90 % of its option legs priced)')
            + (m.notes && m.notes.length ? ' · ⚠ ' + m.notes.join(' · ') : '') + ' · in-sample';
        const R = v => Math.round(Math.abs(v || 0)).toLocaleString('en-IN');
        const sgn = v => v == null ? '—' : (v >= 0 ? '+₹' : '−₹') + R(v);
        const neg = v => v == null ? '—' : (v ? '−₹' + R(v) : '₹0');
        const dash = v => v == null ? '—' : v;
        const all = [
            { key: '_use', label: 'Use', fixed: true, render: (_, r) => `<button class="btn-recalculate ict-use" data-i="${rows.indexOf(r)}">USE</button>` },
            { key: '_rank', label: '#', fixed: true, render: (_, r) => r._star ? '★' : String(rows.indexOf(r)), title: (_, r) => r._star ? 'The page\'s own settings' : '' },
            { key: 'top_n', label: 'Top', sortable: true }, { key: 'min_lead', label: 'Lead', sortable: true },
            { key: 'direction', label: 'Side', sortable: true }, { key: 'break_bars', label: 'Break', sortable: true },
            { key: 'buffer_pct', label: 'Buf %', sortable: true }, { key: 'sl_pct', label: 'SL %', sortable: true },
            { key: 'target_pct', label: 'Tgt %', sortable: true }, { key: 'strong', label: 'Strong', sortable: true },
            { key: 'square_off', label: 'Sq-off', sortable: true },
            { key: 'opt_priced', label: 'Opt priced', opt: true, align: 'right', sortable: true,
              render: (_, r) => r.opt_priced == null ? '—' : `${r.opt_priced} / ${r.trades_n ?? r.trades}`,
              title: () => 'Trades whose option legs were found (cached option minutes only in market hours). Under 90 % the row is not ranked on the option.' },
            { key: 'opt_score', label: 'Opt Score', opt: true, align: 'right', strong: true, sortable: true, format: dash },
            { key: 'opt_trades', label: 'Opt trades', opt: true, align: 'right', sortable: true, format: dash },
            { key: 'opt_win', label: 'Opt win %', opt: true, align: 'right', sortable: true, format: dash },
            { key: 'opt_net', label: 'Opt net ₹', opt: true, align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'opt_dd', label: 'Opt Max DD ₹', opt: true, align: 'right', sortable: true, format: neg, tone: v => v ? 'neg' : '' },
            { key: 'opt_avg', label: 'Opt avg ₹', opt: true, align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'opt_worst', label: 'Opt worst ₹', opt: true, align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'score', label: 'Score', align: 'right', strong: true, sortable: true, thTitle: '(Net ÷ Max DD) × (Win % ÷ 50)' },
            { key: 'trades', label: 'Trades', align: 'right', sortable: true },
            { key: 'win', label: 'Win %', align: 'right', sortable: true },
            { key: 'net', label: prem ? 'Net ₹ (option)' : 'Net ₹', align: 'right', strong: true, sortable: true, format: sgn, tone: DataGrid.sign,
              thTitle: prem ? 'Option premium points × lot × lots − brokerage, exits at the premium SL / target — what BACKTEST shows for these boxes'
                            : 'Stock points × lot × lots − brokerage — what BACKTEST shows with "Price on options" off' },
            { key: 'dd', label: 'Max DD ₹', align: 'right', sortable: true, format: neg, tone: v => v ? 'neg' : '' },
            _capGridCol(rows, r => r.basis === 'stock_option' ? r.opt_dd : r.dd, '. Rows not priced on options: a fifth of the stock\'s value (margin)'),
            { key: 'avg', label: 'Avg ₹ / trade', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'worst', label: 'Worst ₹', align: 'right', sortable: true, format: sgn, tone: DataGrid.sign },
            { key: 'pf', label: 'PF', align: 'right', sortable: true },
            { key: 'targets', label: 'T / SL / Strong / Time', render: (_, r) => r._star ? '—' : `${r.targets} / ${r.stops} / ${r.strong_exits} / ${r.time_exits}` },
        ];
        const hidden = _ictHidden();
        // option columns: "Opt priced" whenever rows were priced; the Opt figures only where a row carries them
        const shown = all.filter(c => c.fixed || (!hidden.has(c.key)
            && !(c.opt && (c.key === 'opt_priced' ? !tried.length : !optRows))));
        const grid = document.getElementById('ictOptGrid');
        DataGrid.mountSortable(grid, { columns: shown, rows, empty: 'No combination reached 30 trades',
            rowClass: r => r._star ? 'opt-star-row' : '' });
        grid.onclick = e => { const b = e.target.closest('.ict-use'); if (b) applyIctRow(rows[+b.dataset.i]); };
        // ☰ Columns: tick to show / untick to hide; kept in this browser
        let menu = document.getElementById('ictColsMenu');
        const btn = document.getElementById('ictColsBtn');
        if (menu && btn) {
            menu.innerHTML = all.filter(c => !c.fixed).map(c =>
                `<label style="display:flex;gap:6px;align-items:center;white-space:nowrap;font-size:12px;padding:2px 0">`
                + `<input type="checkbox" data-k="${c.key}" ${hidden.has(c.key) ? '' : 'checked'}>${DataGrid.escape ? DataGrid.escape(c.label) : c.label}</label>`).join('')
                + `<div style="display:flex;gap:6px;margin-top:6px"><button type="button" class="btn-recalculate" data-all="1">Show all</button>`
                + `<button type="button" class="btn-recalculate" data-opt="1">Hide option cols</button></div>`;
            menu.onchange = e => {
                const k = e.target.dataset.k; if (!k) return;
                const h = _ictHidden(); e.target.checked ? h.delete(k) : h.add(k);
                localStorage.setItem(ICT_COLS_KEY, JSON.stringify([...h])); renderIctBoard(_ictBoard);
            };
            menu.onclick = e => {
                if (e.target.dataset.all) localStorage.setItem(ICT_COLS_KEY, '[]');
                else if (e.target.dataset.opt) localStorage.setItem(ICT_COLS_KEY, JSON.stringify([...new Set([..._ictHidden(), ...all.filter(c => c.opt).map(c => c.key)])]));
                else return;
                renderIctBoard(_ictBoard);
            };
            btn.onclick = e => { e.stopPropagation(); menu.style.display = menu.style.display === 'none' ? 'block' : 'none'; };
        }
    }
    document.addEventListener('click', e => {
        const menu = document.getElementById('ictColsMenu');
        if (menu && menu.style.display !== 'none' && !menu.contains(e.target) && e.target.id !== 'ictColsBtn') menu.style.display = 'none';
    });
    document.getElementById('ictRecalcOptBtn')?.addEventListener('click', () => runIctOptimise());

    // ── 30-Sec Option Breakout — start + poll ───────────────────────────
    // The server fetches one contract's premiums per Breeze request at 1.5
    // req/s, so a run is minutes, not seconds. It answers with a task id and
    // this walks it: every poll says which contract just landed, because a
    // silent three-minute spinner is indistinguishable from a hung request.

    function cancelObRun() {
        _obRun += 1;
        if (_obAbort) {
            try { _obAbort.abort(); } catch (e) { /* noop */ }
            _obAbort = null;
        }
        _hideOptLoader();
    }

    async function runOptionBreakout() {
        const symbol = symbolSearch.value.trim().toUpperCase();
        if (!symbol) { window.showNotification('Please select a symbol', 'warning'); return; }

        const payload = {
            symbol:       symbol,
            start_date:   document.getElementById('startDate')?.value,
            end_date:     document.getElementById('endDate')?.value,
            candle_index: parseInt(document.getElementById('obCandleIndex')?.value || 2),
            rr_ratio:     parseFloat(document.getElementById('obRrRatio')?.value || 2),
            // 0 is meaningful — it puts the stop exactly on the range low.
            sl_buffer:    parseFloat(document.getElementById('obSlBuffer')?.value ?? 1),
            legs:         document.getElementById('obLegs')?.value || 'both',
        };
        const obExit = (document.getElementById('obExitTime')?.value || '15:25').split(':');
        payload.exit_hour   = parseInt(obExit[0] || 15);
        payload.exit_minute = parseInt(obExit[1] || 25);

        const myRun = ++_obRun;
        resultsArea.style.display = 'none';
        const btTradesSec = document.getElementById('btTradesSection');
        const periodSec   = document.getElementById('periodBreakdownSection');
        if (btTradesSec) btTradesSec.style.display = 'none';
        if (periodSec)   periodSec.style.display   = 'none';
        _showOptLoader('Running option backtest', 'Naming the contracts…');

        try {
            _obAbort = new AbortController();
            const resp = await fetch('/api/backtest/option-breakout', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
                signal: _obAbort.signal,
            });
            const data = await resp.json();
            if (myRun !== _obRun) return;
            if (!data.success || !data.task_id) {
                _hideOptLoader();
                window.showNotification(data.error || 'Option backtest failed', 'error');
                return;
            }
            _pollOptionBreakout(data.task_id, Date.now(), myRun);
        } catch (err) {
            if (myRun !== _obRun) return;      // cancelled — not a failure
            console.error('Option breakout error:', err);
            _hideOptLoader();
            window.showNotification('Option backtest request failed', 'error');
        }
    }

    function _pollOptionBreakout(taskId, startMs, myRun) {
        // 30 sessions × 2 legs at ~33s a session is the worst case the Days
        // field allows; the cap sits well past it so a slow-but-alive run is
        // never mistaken for a dead one.
        const MAX_WAIT_MS = 45 * 60 * 1000;

        function tick() {
            if (myRun !== _obRun) return;      // cancelled / superseded
            if (Date.now() - startMs > MAX_WAIT_MS) {
                _hideOptLoader();
                window.showNotification(
                    'The option backtest is taking unusually long — it keeps running on '
                    + 'the server, and the sessions it already fetched are cached, so '
                    + 'running it again will be much faster.', 'warning');
                return;
            }

            fetch(`/api/backtest/option-breakout/status/${taskId}`)
                .then(r => r.json())
                .then(data => {
                    if (myRun !== _obRun) return;
                    if (data.status === 'running') {
                        _showOptLoader('Running option backtest', _obProgressLine(data));
                        setTimeout(tick, 2000);
                        return;
                    }
                    _obAbort = null;
                    _hideOptLoader();
                    if (!data.success || data.status === 'error') {
                        window.showNotification(data.error || 'Option backtest failed', 'error');
                        const ph = document.getElementById('btRightPlaceholder');
                        if (ph) ph.style.display = '';
                        return;
                    }
                    if (data.warning) window.showNotification(data.warning, 'warning');
                    displayResults(data);
                })
                .catch(err => {
                    if (myRun !== _obRun) return;
                    console.error('Option breakout poll error:', err);
                    setTimeout(tick, 3000);    // transient network error — retry
                });
        }

        setTimeout(tick, 1500);
    }

    // Every Find Best Params board shows its max drawdown in rupees: the
    // engine's points × ₹/pt (lot value) × lots, from that board's own lot boxes.
    // The sort key stays the points field — the multiplier is the same for every
    // row, so the order is unchanged.
    function _ddRsCell(pts, lots, lotValue) {
        if (pts == null) return '<span class="pnl-negative">—</span>';
        const v = Math.abs(pts) * (lotValue || 0) * (lots || 1);
        return `<span class="pnl-negative" title="${Math.abs(pts).toFixed(1)} pts × ₹${lotValue}/pt × ${lots} lot${lots === 1 ? '' : 's'}">-₹${Math.round(v).toLocaleString('en-IN')}</span>`;
    }
    function _pcOptMoney() {
        const lots     = Math.max(1, parseInt(document.getElementById('pcLots')?.value || 1));
        const lotValue = Math.max(1, parseFloat(document.getElementById('pcLotValue')?.value || 65));
        return { lots, lotValue };
    }

    // ── Capital ₹ on the Find Best Params boards (2026-12-25) ──
    // The 💰 panel's reading for one row: the most money open at once + the row's max drawdown. The server sends the first
    // as cap_peak (₹) or prem_peak (option points, × lot × lots here); a row with its trades (`book`) is read from those.
    const _CAP_TITLE = 'The money this row needs: the most ever open in its trades at once + its max drawdown';
    const _capSeen = new WeakMap();
    function _capNeed(r, lot, lots, dd) {
        let peak = r.cap_peak, loss = Math.abs(dd || 0);
        if (peak == null && r.prem_peak != null) peak = r.prem_peak * lot * lots;
        if (peak == null && (r.book || []).length && window.BtCapitalNeeder) {
            let c = _capSeen.get(r);
            if (!c || c.lot !== lot) {
                c = window.BtCapitalNeeder([r.book.map(e => ({ entry: e[0], exit: e[1], prem: e[4], lots: e[6], lotSize: lot, nb: e[9] }))]).parts([0]);
                c.lot = lot;
                _capSeen.set(r, c);
            }
            peak = c.peak; loss = c.dd;
        }
        return peak > 0 ? { peak, dd: loss, cap: peak + loss } : null;
    }
    const _capRs = v => '₹' + Math.round(v).toLocaleString('en-IN');
    const _capTip = c => `Most open at once ${_capRs(c.peak)} + max drawdown ${_capRs(c.dd)}`;
    // of(row) → _capNeed's answer. _CAP_COL for the boards on _mapLegacyOptColumns, _capGridCol for those with their own grid.
    const _CAP_COL = (of, none = 'Not known for this row: press Recalculate, or it has no option prices') => ({
        label: 'Capital ₹', key: 'capital_need', thTitle: _CAP_TITLE, sortValue: r => of(r)?.cap ?? -1,
        fmt: r => { const c = of(r); return c ? `<span title="${_capTip(c)}">${_capRs(c.cap)}</span>` : `<span title="${none}">—</span>`; },
    });
    const _capGridCol = (rows, dd, note = '') => {
        rows.forEach(r => { r._cap = _capNeed(r, 1, 1, dd(r)); r.capital_need = r._cap ? r._cap.cap : null; });
        return { key: 'capital_need', label: 'Capital ₹', align: 'right', sortable: true, format: v => v == null ? '—' : _capRs(v),
                 title: (_, r) => r._cap ? _capTip(r._cap) : '', thTitle: _CAP_TITLE + note };
    };

    // ── 30-Sec Option Breakout — Find Best Params ───────────────────────
    // Sweeps range candle # × SL:Target × SL buffer × legs on the one timeframe
    // this strategy has. The sessions are the same ones a plain run walks and
    // the server fetches them once, so the sweep costs what a run costs — the
    // premiums are the expensive part, the 144-combo grid is not.
    function _obOptMoney() {
        const lots     = Math.max(1, parseInt(document.getElementById('obLots')?.value     || 1));
        const lotValue = Math.max(1, parseFloat(document.getElementById('obLotValue')?.value || 65));
        return { lots, lotValue };
    }
    function _obOptBrokerage(r, lots) { return calcBrokeragePerTrade(lots) * (r.total_trades || 0); }
    function _obOptNetRs(r, lots, lotValue) { return (r.total_pnl || 0) * lotValue * lots - _obOptBrokerage(r, lots); }

    const OB_OPT_COLS = [
        { label: '#',             key: null,            fmt: (r, i) => i + 1 },
        { label: 'Candle',        key: 'candle_index',  fmt: r => r.candle_index },
        { label: 'Legs',          key: 'legs',          fmt: r => `<span style="white-space:nowrap">${r.legs}</span>` },
        { label: 'SL:Target',     key: 'rr_ratio',      fmt: r => `1:${r.rr_ratio}` },
        // The parameter no other strategy here has: how far below the range
        // low the stop sits, in premium rupees.
        { label: 'Buffer (₹)',    key: 'sl_buffer',     fmt: r => (r.sl_buffer ?? 0).toFixed(1) },
        { label: 'Trades',        key: 'total_trades',  fmt: r => r.total_trades },
        { label: 'Win%',          key: 'win_rate',      fmt: r => `${r.total_trades > 0 ? ((r.wins / r.total_trades) * 100).toFixed(0) : '0'}%` },
        { label: 'Net P&L (pts)', key: 'total_pnl',     fmt: r => `<span class="${r.total_pnl >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(r.total_pnl >= 0 ? '+' : '') + r.total_pnl.toFixed(1)} pts</span>` },
        { label: 'Net P&L (₹)',   key: 'net_pnl_inr',   fmt: r => { const { lots, lotValue } = _obOptMoney(); const v = _obOptNetRs(r, lots, lotValue); return `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(v >= 0 ? '+' : '') + '₹' + Math.round(v).toLocaleString('en-IN')}</span>`; } },
        { label: 'Brokerage (₹)', key: 'brokerage_inr', fmt: r => { const { lots } = _obOptMoney(); const b = _obOptBrokerage(r, lots); return `<span class="pnl-negative">-₹${Math.round(b).toLocaleString('en-IN')}</span>`; } },
        { label: 'Prof. Factor',  key: 'profit_factor', fmt: r => (r.profit_factor || 0).toFixed(2) },
        { label: 'Max DD (₹)',    key: 'max_drawdown',  fmt: r => { const { lots, lotValue } = _obOptMoney(); return _ddRsCell(r.max_drawdown, lots, lotValue); } },
        _CAP_COL(r => { const { lots, lotValue } = _obOptMoney(); return _capNeed(r, lotValue, lots, (r.max_drawdown || 0) * lotValue * lots); }),
        { label: '',              key: null,            fmt: () => '' },   // Use button
    ];

    function applyObOptResult(r) {
        const candle   = document.getElementById('obCandleIndex');
        const rr       = document.getElementById('obRrRatio');
        const buffer   = document.getElementById('obSlBuffer');
        const legs     = document.getElementById('obLegs');
        if (candle) candle.value = r.candle_index;
        if (rr)     rr.value     = r.rr_ratio;
        if (buffer) buffer.value = r.sl_buffer;
        if (legs) legs.value = r.legs === 'CE only' ? 'ce' : (r.legs === 'PE only' ? 'pe' : 'both');
        if (window.showNotification) {
            window.showNotification(
                `Applied: candle ${r.candle_index} · 1:${r.rr_ratio}`
                + ` · buffer ₹${r.sl_buffer} · ${r.legs}`
                + `  ·  Win% ${((r.wins / r.total_trades) * 100).toFixed(0)}%`, 'success');
        }
    }

    function renderObOptResults(data) {
        const panel     = document.getElementById('optionBreakoutOptimisePanel');
        const metaEl    = document.getElementById('obOptMeta');
        const recalcBtn = document.getElementById('obRecalcOptBtn');

        if (metaEl) {
            // The session window is the headline here in a way it is not on the
            // other boards: this one describes a handful of named days, so a
            // combo's rank means nothing without knowing how few.
            let meta = `${data.combos_kept ?? 0} of ${data.total_combos_tested} combos`
                     + ` · ${data.symbol} · 30 second`;
            if (data.days_scanned) meta += ` · ${data.days_scanned} sessions`;
            if (data.sessions)     meta += ` (${data.sessions})`;
            meta += ' · option premium basis';
            if (data.from_cache && data.cached_at) meta += ` · cached ${data.cached_at}`;
            metaEl.textContent = meta;
        }

        _mountSingleOptGrid('obOptGrid', data.results || [], OB_OPT_COLS,
            'total_pnl', applyObOptResult, {
                win_rate: r => r.total_trades ? r.wins / r.total_trades : 0,
                net_pnl_inr: r => { const { lots, lotValue } = _obOptMoney(); return _obOptNetRs(r, lots, lotValue); },
                brokerage_inr: r => { const { lots } = _obOptMoney(); return _obOptBrokerage(r, lots); },
            });

        if (panel)     panel.style.display     = '';
        if (recalcBtn) recalcBtn.style.display = '';
        if (data.best) applyObOptResult(data.best);
    }

    function cancelObOptimise() {
        _obOptRun += 1;
        if (_obOptAbort) {
            try { _obOptAbort.abort(); } catch (e) { /* noop */ }
            _obOptAbort = null;
        }
        _hideOptLoader();
    }

    async function runObOptimise(recalculate) {
        const symbol = symbolSearch.value.trim().toUpperCase();
        if (!symbol) { window.showNotification('Please select a symbol', 'warning'); return; }

        const panel     = document.getElementById('optionBreakoutOptimisePanel');
        const recalcBtn = document.getElementById('obRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        _showOptLoader('Finding best params…', 'Naming the contracts…');

        const myRun = ++_obOptRun;
        const obExit = (document.getElementById('obExitTime')?.value || '15:25').split(':');
        try {
            _obOptAbort = new AbortController();
            const resp = await fetch('/api/backtest/option-breakout/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    symbol,
                    start_date:  document.getElementById('startDate')?.value,
                    end_date:    document.getElementById('endDate')?.value,
                    legs:        document.getElementById('obLegs')?.value || 'both',
                    exit_hour:   parseInt(obExit[0] || 15),
                    exit_minute: parseInt(obExit[1] || 25),
                    recalculate,
                }),
                signal: _obOptAbort.signal,
            });
            const data = await resp.json();
            if (myRun !== _obOptRun) return;
            // A cached board comes back finished, with no task to poll.
            if (data.success && data.status === 'complete') {
                _obOptFinish(data, activeBtn, origText);
                return;
            }
            if (!data.success || !data.task_id) {
                _obOptFinish(null, activeBtn, origText);
                window.showNotification(data.error || 'Optimisation failed', 'error');
                return;
            }
            _pollObOptimise(data.task_id, Date.now(), myRun, activeBtn, origText);
        } catch (err) {
            if (myRun !== _obOptRun) return;      // cancelled — not a failure
            console.error('Option breakout optimise error:', err);
            _obOptFinish(null, activeBtn, origText);
            window.showNotification('Optimisation request failed', 'error');
        }
    }

    function _obOptFinish(data, activeBtn, origText) {
        _obOptAbort = null;
        if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
        _hideOptLoader();
        if (!data) return;
        // A board built on fewer sessions than were asked for is not a shorter
        // answer, it is a different one — say so instead of letting the meta
        // line's session count pass unnoticed.
        if (data.warning) window.showNotification(data.warning, 'warning');
        renderObOptResults(data);
    }

    function _pollObOptimise(taskId, startMs, myRun, activeBtn, origText) {
        // A warm sweep is seconds and a cold one over a long range is minutes;
        // the ceiling sits well clear of the worst case either way.
        const MAX_WAIT_MS = 45 * 60 * 1000;

        function tick() {
            if (myRun !== _obOptRun) return;      // cancelled / superseded
            if (Date.now() - startMs > MAX_WAIT_MS) {
                _obOptFinish(null, activeBtn, origText);
                window.showNotification(
                    'The sweep is taking unusually long — it keeps running on the server '
                    + 'and caches its result, so running it again will load the finished '
                    + 'board.', 'warning');
                return;
            }

            fetch(`/api/backtest/option-breakout/optimise/status/${taskId}`)
                .then(r => r.json())
                .then(data => {
                    if (myRun !== _obOptRun) return;
                    if (data.status === 'running') {
                        _showOptLoader('Finding best params…', _obProgressLine(data));
                        setTimeout(tick, 2000);
                        return;
                    }
                    if (!data.success || data.status === 'error') {
                        _obOptFinish(null, activeBtn, origText);
                        window.showNotification(data.error || 'Optimisation failed', 'error');
                        return;
                    }
                    _obOptFinish(data, activeBtn, origText);
                })
                .catch(err => {
                    if (myRun !== _obOptRun) return;
                    console.error('Option breakout optimise poll error:', err);
                    setTimeout(tick, 3000);       // transient network error — retry
                });
        }

        setTimeout(tick, 1500);
    }

    const obRecalcBtn = document.getElementById('obRecalcOptBtn');
    if (obRecalcBtn) obRecalcBtn.addEventListener('click', () => runObOptimise(true));

    // ── Monthly Expiry Breakout — FILTER mode ───────────────────────────
    // No symbol/dates/SL/Target: scans every F&O stock's 1-hour candles
    // from Jan 1 (this year) to today for a touch-then-close-beyond the
    // stock's current monthly-expiry High/Low — same rule as
    // filters/expiry_hl_scanner.py, applied across the whole range
    // instead of just the latest candle.
    async function runExpiryScan() {
        const expiryResultsArea = document.getElementById('expiryScanResultsArea');
        const btPlaceholder     = document.getElementById('btRightPlaceholder');

        loading.style.display = 'flex';
        resultsArea.style.display = 'none';
        if (expiryResultsArea) expiryResultsArea.style.display = 'none';
        if (btPlaceholder)     btPlaceholder.style.display     = 'none';

        const payload = {
            start_date: document.getElementById('startDate')?.value,
            end_date:   document.getElementById('endDate')?.value,
            timeframe:  document.getElementById('expiryTimeframe')?.value || '60minute',
            ema_touch:  document.getElementById('expiryEmaTouch')?.value || 'touch',
        };

        try {
            const response = await fetch('/api/backtest/expiry-breakout/scan', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });
            const data = await response.json();

            if (data.success) {
                renderExpiryScanResults(data);
            } else {
                window.showNotification(data.error || 'Scan failed', 'error');
            }
        } catch (error) {
            console.error('Expiry breakout scan error:', error);
            window.showNotification('An error occurred during the scan', 'error');
        } finally {
            loading.style.display = 'none';
            if (!expiryResultsArea || expiryResultsArea.style.display !== 'block') {
                if (btPlaceholder) btPlaceholder.style.display = '';
            }
        }
    }

    function renderExpiryScanResults(data) {
        const buy  = data.buy  || [];
        const sell = data.sell || [];
        const all  = [...buy, ...sell];

        // One grid of every signal, grouped by candle timestamp (date + time,
        // latest first) so all the stocks that broke out on the same candle sit
        // together, with BUY and SELL split inside each group. On the 'day'
        // timeframe the candle time is midnight, so the header shows the date
        // alone. Group headers are click-to-collapse.
        function renderRows(rows) {
            if (rows.length === 0) {
                return '<tr><td colspan="5" style="text-align:center;padding:16px;">No signals in this range' + (document.getElementById('endDate')?.value > lastSessionLocal() && document.getElementById('startDate')?.value > lastSessionLocal() ? ` — no session has traded in it yet; the last one was ${lastSessionLocal()}` : '') + '</td></tr>';
            }
            const groups = new Map();
            for (const r of rows) {
                const key = (r.time || '').replace('T', ' ').slice(0, 16);
                if (!groups.has(key)) groups.set(key, []);
                groups.get(key).push(r);
            }
            const sortedGroups = [...groups.entries()].sort((a, b) => b[0].localeCompare(a[0]));

            const signalRow = (r, groupId) => `
                <tr data-group-body="${groupId}">
                    <td><a href="https://in.tradingview.com/chart/?symbol=NSE:${r.symbol}" target="_blank" rel="noopener noreferrer" class="expiry-symbol-link">${r.symbol}</a></td>
                    <td>${r.expiry_date || ''}</td>
                    <td>${Number(r.price).toFixed(2)}</td>
                    <td class="pnl-positive">${Number(r.expiry_high).toFixed(2)}</td>
                    <td class="pnl-negative">${Number(r.expiry_low).toFixed(2)}</td>
                </tr>`;

            const sideBlock = (sideRows, groupId, label) => {
                if (!sideRows.length) return '';
                const subHeader = `
                    <tr data-group-body="${groupId}" class="expiry-side-hdr">
                        <td colspan="5">
                            ${label} <span class="expiry-group-count">(${sideRows.length})</span>
                        </td>
                    </tr>`;
                return subHeader + sideRows.map(r => signalRow(r, groupId)).join('');
            };

            return sortedGroups.map(([candleTime, groupRows], gi) => {
                const groupId = `eg-${gi}`;
                const label = candleTime.endsWith(' 00:00') ? candleTime.slice(0, 10) : candleTime;
                const bySymbol = (a, b) => a.symbol.localeCompare(b.symbol);
                const groupBuy  = groupRows.filter(r => r.direction === 'BUY').sort(bySymbol);
                const groupSell = groupRows.filter(r => r.direction === 'SELL').sort(bySymbol);
                const header = `
                    <tr class="expiry-group-hdr" data-group="${groupId}" onclick="window.toggleExpiryGroup(this)">
                        <td colspan="5">
                            <span class="expiry-group-chev">▾</span>
                            ${label}
                            <span class="expiry-group-count">(${groupRows.length})</span>
                        </td>
                    </tr>`;
                return header
                     + sideBlock(groupBuy,  groupId, '🟢 BUY')
                     + sideBlock(groupSell, groupId, '🔴 SELL');
            }).join('');
        }

        const body  = document.getElementById('expiryScanBody');
        const count = document.getElementById('expiryScanCount');
        if (body)  body.innerHTML   = renderRows(all);
        if (count) count.textContent = `(${all.length} — ${buy.length} BUY, ${sell.length} SELL)`;

        const expiryResultsArea = document.getElementById('expiryScanResultsArea');
        if (expiryResultsArea) expiryResultsArea.style.display = 'block';
    }

    // Collapse/expand one candle-timestamp group in the scan results grid.
    window.toggleExpiryGroup = function(headerRow) {
        const groupId = headerRow.dataset.group;
        const rows = headerRow.parentElement.querySelectorAll(`tr[data-group-body="${groupId}"]`);
        if (!rows.length) return;
        const willHide = rows[0].style.display !== 'none';
        rows.forEach(r => { r.style.display = willHide ? 'none' : ''; });
        const chev = headerRow.querySelector('.expiry-group-chev');
        if (chev) chev.textContent = willHide ? '▸' : '▾';
    };

    // Brokerage per round-trip trade (entry + exit) for NIFTY, by lot count
    function calcBrokeragePerTrade(lots) {
        const lookup = { 1: 103, 2: 158, 3: 213, 4: 268, 5: 330 };
        if (lots <= 5) return lookup[Math.max(1, Math.floor(lots))] || 103;
        return 330 + (Math.floor(lots) - 5) * 62;
    }

    // EMA Confluence Breakout trades monthly FUTURES, so the NIFTY options
    // table above does not apply to it: flat ₹1,000 per ORDER, independent of
    // lot count. An entry and an exit are two orders, and every carry-forward
    // roll adds two more (book the near contract, open the far one) — which is
    // why the server sends back summary.total_brokerage off the real order
    // count rather than letting this multiply by trades. Mirrors
    // _EMA_BROKERAGE_PER_ORDER in app/routes/api.py; the fallback below only
    // runs against a response from before futures pricing shipped.
    const EMA_BROKERAGE_PER_ORDER = 1000;

    // Is the Candle Breakout run booked on the option premium? The ₹/pt box
    // applies to either basis, so this only labels the figures and asks the
    // server for the matching leaderboard.
    function _scOptionBasis() {
        return document.getElementById('scOptionPnl')?.checked ?? false;
    }

    let lastData = null;
    let lastDataKey = '';        // the strategy `lastData` belongs to — the Logic chart must not draw another's trades

    function displayResults(data) {
        _displayResultsCore(data);
        applySimplerTraderStats(data);
    }

    // Simple Trader's extra cards, in the Quantman run's own terms: ₹ = premium points × lots × lot
    // size (gross, before brokerage), a streak is unbroken wins/losses (a flat trade breaks both),
    // and Drawdown Days counts the trading days from the equity peak to the trough of the deepest drawdown.
    function applySimplerTraderStats(data) {
        const row  = document.getElementById('simplerStatsRow');
        const isSt = strategySelect && (strategySelect.value === 'simpler_trader' || strategySelect.value === 'st_touch_break' || strategySelect.value === 'st_ema_rsi_cci' || strategySelect.value === 'st_rsi_pp_bb' || strategySelect.value === 'st_rsi_pp_bb_fut' || strategySelect.value === 'st_rsi_cci_wr_pp_bb_fut' || strategySelect.value === 'st_rsi_cpr_bb_sx' || strategySelect.value === 'st_rsi_cpr_bb_wr_sx' || strategySelect.value === 'st_all_indicators' || strategySelect.value === 'atm_straddle');
        const setSub = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
        if (row) row.style.display = 'none';
        // Simple Trader's first row: Wins + Losses merge into one card and Net Outcome goes.
        const show = (id, on) => { const el = document.getElementById(id); if (el) el.style.display = on ? '' : 'none'; };
        show('statWinsCard', !isSt); show('statLossesCard', !isSt); show('statOutcomeCard', !isSt);
        show('statWinLossCard', isSt);
        const r1 = document.getElementById('resultsRow1');
        if (r1) r1.style.gridTemplateColumns = '';
        // Simple Trader is two rows of six: Profit Factor and Net P&L move up beside Total P&L, and the
        // streak and max cards slot in before CAGR. Any other strategy puts every card back where it was.
        const card = id => document.getElementById(id)?.closest('.stat-card');
        const rtp = document.getElementById('rtpStatsRow');
        const pf = card('statProfitFactor'), net = card('statNetRs'), cagr = card('statCagr');
        const streak = card('statWinStreak'), maxpl = card('statMaxProfit');
        if (r1 && rtp && row && pf && net && cagr && streak && maxpl) {
            if (isSt) {
                r1.appendChild(pf); r1.appendChild(net);
                rtp.insertBefore(streak, cagr); rtp.insertBefore(maxpl, cagr);
            } else {
                rtp.insertBefore(pf, rtp.firstChild);
                rtp.insertBefore(net, cagr);
                row.appendChild(streak); row.appendChild(maxpl);
            }
        }
        if (isSt) {
            const t = id => document.getElementById(id)?.textContent || '0';
            const wEl = document.getElementById('statWinLossW'), lEl = document.getElementById('statWinLossL');
            if (wEl) wEl.textContent = t('statWins');
            if (lEl) lEl.textContent = t('statLosses');
        }
        if (!isSt) { setSub('statAvgWinSub', 'pts per win'); setSub('statAvgLossSub', 'pts per loss'); return; }
        const trades = ((data && data.trades) || []).filter(t => t.pnl != null)
            .slice().sort((a, b) => String(a.entry_time).localeCompare(String(b.entry_time)));
        if (!trades.length || !row) return;
        const lotVal = Math.max(1, parseFloat(document.getElementById('pcLotValue')?.value || 65));
        const rs = t => t.gross_pnl_rupees != null ? Number(t.gross_pnl_rupees) : Number(t.pnl) * lotVal * (t.lots || 1);
        const inr = v => (v < 0 ? '-' : '') + '₹' + Math.round(Math.abs(v)).toLocaleString('en-IN');
        const vals = trades.map(rs);
        const wins = vals.filter(v => v > 0), losses = vals.filter(v => v < 0);

        const avgW = wins.length ? wins.reduce((a, b) => a + b, 0) / wins.length : null;
        const avgL = losses.length ? losses.reduce((a, b) => a + b, 0) / losses.length : null;
        const awEl = document.getElementById('statAvgWin'), alEl = document.getElementById('statAvgLoss');
        if (awEl) awEl.textContent = avgW != null ? '+' + inr(avgW) : '—';
        if (alEl) alEl.textContent = avgL != null ? inr(avgL) : '—';
        setSub('statAvgWinSub', 'points × lots × lot size');
        setSub('statAvgLossSub', 'points × lots × lot size');

        let w = 0, l = 0, maxW = 0, maxL = 0, cum = 0, peak = 0, peakIdx = -1, ddMax = 0, ddDays = 0;
        vals.forEach((v, i) => {
            if (v > 0) { w++; l = 0; } else if (v < 0) { l++; w = 0; } else { w = l = 0; }
            maxW = Math.max(maxW, w); maxL = Math.max(maxL, l);
            cum += v;
            if (cum > peak) { peak = cum; peakIdx = i; }
            if (peak - cum > ddMax) {
                ddMax = peak - cum;
                ddDays = new Set(trades.slice(peakIdx + 1, i + 1).map(t => String(t.entry_time).slice(0, 10))).size;
            }
        });
        const best = Math.max(...vals), worst = Math.min(...vals);
        const bestT = trades[vals.indexOf(best)], worstT = trades[vals.indexOf(worst)];
        const set = (id, txt) => { const el = document.getElementById(id); if (el) el.textContent = txt; };
        set('statMaxDDDates', ddDays + ' drawdown day' + (ddDays === 1 ? '' : 's') + ' (peak to trough)');
        set('statWinStreak', String(maxW));
        set('statLossStreak', String(maxL));
        set('statMaxProfit', '+' + inr(best));
        set('statMaxLoss', inr(worst));
        set('statMaxProfitSub', String(bestT.entry_time).slice(0, 10));
        set('statMaxLossSub', String(worstT.entry_time).slice(0, 10));
    }

    function _displayResultsCore(data) {
        lastData = data;
        lastDataKey = strategySelect ? strategySelect.value : '';
        window._btLastRun = { key: lastDataKey, data };      // read by oi_momentum_chart.js (its Trade days list)
        // RSI Breakout hides this row for itself (its own stat cards live in
        // #crResults instead) — every other strategy's own render restores it.
        const resultsRow1El = document.getElementById('resultsRow1');
        if (resultsRow1El) resultsRow1El.style.display = '';
        const { summary } = data;
        const isSM   = strategySelect && strategySelect.value === 'swing_momentum';
        const isSc   = strategySelect && strategySelect.value === 'second_candle';
        // 30-Min Fakeout scans many symbols at once, each already sized
        // server-side to ~₹1,00,000/entry — no Lots/Lot Value input needed
        // here, just a ₹ unit on the Row 1 Total P&L card instead of
        // "points". Row 1 shows GROSS (summary.total_gross_pnl_rupees);
        // the Net P&L (₹) card subtracts brokerage to get the real figure
        // (matches summary.total_pnl_rupees / per-trade t.pnl_rupees, both
        // already net).
        const isTmf  = strategySelect && strategySelect.value === 'thirty_min_fakeout';
        const isEma  = strategySelect && strategySelect.value === 'ema_pullback';
        // EMA Confluence Breakout's "All Stocks" run comes back shaped like the
        // TMF scan — many symbols, each trade already sized to ₹ server-side —
        // so it takes the same ₹ cards/columns instead of the points ones.
        const isEmaAll = !!(isEma && summary && summary.multi_symbol);
        // Weekly CPR Breakout runs every F&O future stock, each trade sized
        // server-side (lots × that stock's lot size) — the same ₹ cards.
        // 3 SuperTrend Touch is laid out the same way (multi-symbol, sized server-side).
        const isTst  = strategySelect && strategySelect.value === 'triple_st';
        const isWcb  = strategySelect && (strategySelect.value === 'weekly_cpr_breakout' || isTst || strategySelect.value === 'index_contrib' || strategySelect.value === 'range_break_ha' || strategySelect.value === 'one_min_scalp' || strategySelect.value === 'rsi_vwap' || strategySelect.value === 'btst_momentum' || strategySelect.value === 'cpr_stack' || strategySelect.value === 'renko_supertrend');
        const isMultiSymbol = isTmf || isEmaAll || isWcb;
        // The strategies on the shared pcLots row are single-symbol and points-based too.
        const isPc   = strategySelect && (strategySelect.value === 'st_touch_break' || strategySelect.value === 'simpler_trader' || strategySelect.value === 'st_ema_rsi_cci' || strategySelect.value === 'st_rsi_pp_bb' || strategySelect.value === 'st_rsi_pp_bb_fut' || strategySelect.value === 'st_rsi_cci_wr_pp_bb_fut' || strategySelect.value === 'st_rsi_cpr_bb_sx' || strategySelect.value === 'st_rsi_cpr_bb_wr_sx' || strategySelect.value === 'st_all_indicators' || strategySelect.value === 'hilega_milega' || strategySelect.value === 'ma_htf' || strategySelect.value === 'hull_suite' || strategySelect.value === 'oi_momentum' || strategySelect.value === 'atm_straddle');
        // 30-Sec Option Breakout is single-symbol and points-based as well, but
        // its points are PREMIUM points of a real contract — so Lot Value here
        // is the lot size, not a ₹/index-point conversion.
        const isOb   = strategySelect && strategySelect.value === 'option_breakout';
        // 2nd-candle / Option Breakout / the pcLots strategies / EMA Pullback share the ₹ cards, each reading its own lot inputs.
        const moneyLotsId    = isSc ? 'scLots'     : (isOb ? 'obLots'     : (isPc ? 'pcLots'     : 'emaLots'));
        const moneyLotValId  = isSc ? 'scLotValue' : (isOb ? 'obLotValue' : (isPc ? 'pcLotValue' : 'emaLotValue'));

        // Candle Breakout booked on the option premium: the ₹ cards below are
        // unchanged (Lot Value ₹/pt multiplies either basis) — this only
        // relabels the points as premium points and shows the leg that was
        // priced.
        const isScOption = !!(isSc && summary.pnl_basis === 'option');
        lastData.is_multi_symbol = isMultiSymbol;

        // A single-symbol EMA run is sized on the CONTRACT's own lot size
        // server-side, so show that back in the Lot Value box rather than
        // leaving a hand-typed number next to ₹ figures it no longer drives.
        if (isEma && !isEmaAll && summary.lot_size) {
            const lotValEl = document.getElementById('emaLotValue');
            if (lotValEl) lotValEl.value = summary.lot_size;
            if (window.updateEmaInvestment) window.updateEmaInvestment(summary.capital_per_trade);
        }

        if (isSM) {
            lastData.is_swing_momentum = true;
            _displaySwingMomentumResults(data);
            return;
        }

        // Restore any stat card labels that swing_momentum may have changed
        _restoreSmStatLabels();

        // ── Row 1: always-visible cards ────────────────────────────
        document.getElementById('statTotalTrades').textContent = summary.total_trades ?? 0;
        document.getElementById('statWins').textContent        = summary.wins   ?? 0;
        document.getElementById('statLosses').textContent      = summary.losses ?? 0;

        document.getElementById('statWinRate').textContent = summary.total_trades > 0
            ? ((summary.wins / summary.total_trades) * 100).toFixed(1) + '%'
            : '0%';

        // For the multi-symbol scans this is the GROSS figure (before
        // brokerage) — the dedicated Net P&L (₹) card below is what actually
        // subtracts it. Points would be meaningless summed across symbols.
        const rsTotal = isMultiSymbol || !!summary.server_rupees;
        const pnl    = isMultiSymbol ? (summary.total_gross_pnl_rupees ?? 0)
                     : (summary.server_rupees ? (summary.total_gross_pnl_rupees ?? 0) : (summary.total_pnl ?? 0));
        const pnlEl  = document.getElementById('statTotalPnl');
        pnlEl.textContent = (pnl >= 0 ? '+' : '') + (rsTotal ? '₹' + Math.round(pnl).toLocaleString('en-IN') : pnl.toFixed(2));
        pnlEl.className   = 'stat-card__val ' + (pnl >= 0 ? 'stat-val-green' : 'stat-val-red');
        const pnlUnitEl = document.getElementById('statTotalPnlUnit');
        if (pnlUnitEl) pnlUnitEl.textContent = summary.server_rupees
            ? `total profit, before brokerage · ${Number(summary.total_pnl).toFixed(2)} premium pts`
            : isMultiSymbol
            ? `gross, before brokerage · ${summary.total_trades || 0} entries`
            : ((isScOption || isOb) ? 'option premium points' : 'points');

        const outcomeEl = document.getElementById('statOutcome');
        outcomeEl.textContent = pnl >= 0 ? 'PROFIT' : 'LOSS';
        outcomeEl.className   = 'stat-card__val ' + (pnl >= 0 ? 'stat-val-green' : 'stat-val-red');

        // ── Row 2: per-trade cards (points strategies) ─────────────
        const rtpRow = document.getElementById('rtpStatsRow');
        if ((isSc || isOb || isPc || (isEma && !isEmaAll)) && rtpRow) {
            rtpRow.style.display = '';

            document.getElementById('statProfitFactor').textContent =
                summary.profit_factor != null ? summary.profit_factor : '—';

            const avgWinEl  = document.getElementById('statAvgWin');
            const avgLossEl = document.getElementById('statAvgLoss');
            if (avgWinEl)  avgWinEl.textContent  = summary.avg_win  != null ? '+' + Number(summary.avg_win).toFixed(1)  + ' pts' : '—';
            if (avgLossEl) avgLossEl.textContent = summary.avg_loss != null ? '-' + Math.abs(Number(summary.avg_loss)).toFixed(1) + ' pts' : '—';

            const dd      = summary.max_drawdown ?? 0;
            const vLots   = Math.max(1, parseInt(document.getElementById(moneyLotsId)?.value     || 1));
            const vLotVal = Math.max(1, parseFloat(document.getElementById(moneyLotValId)?.value || 65));
            const ddPtsEl = document.getElementById('statMaxDDPts');
            const ddEl    = document.getElementById('statMaxDD');
            if (ddPtsEl) ddPtsEl.textContent = dd.toFixed(1) + ' pts';
            if (ddEl)    ddEl.textContent    = '₹' + Math.round(
                (isEma && summary.max_drawdown_rupees != null)
                    ? Math.abs(summary.max_drawdown_rupees)
                    : summary.server_rupees && summary.max_drawdown_rupees != null
                        ? Math.abs(summary.max_drawdown_rupees)
                        : Math.abs(dd) * vLotVal * vLots).toLocaleString('en-IN');

            const ddDatesEl = document.getElementById('statMaxDDDates');
            if (ddDatesEl) ddDatesEl.textContent = '';

            // EMA Confluence is sized server-side now — Lots × the contract's
            // own lot size, priced on the future, with the carry-forward rolls
            // and their brokerage already counted. Reading it off the Lot Value
            // box would quietly disagree with the trades table below it.
            const emaServerRs    = (isEma && summary.futures_priced) || !!summary.server_rupees;
            const totalBrokerage = emaServerRs
                ? (summary.total_brokerage || 0)
                : (isEma ? EMA_BROKERAGE_PER_ORDER * 2 : calcBrokeragePerTrade(vLots)) * (summary.total_trades || 0);
            const netRs = emaServerRs
                ? (summary.total_pnl_rupees || 0)
                : pnl * vLotVal * vLots - totalBrokerage;
            const netEl   = document.getElementById('statNetRs');
            if (netEl) {
                netEl.textContent = (netRs >= 0 ? '+' : '') + '₹' + Math.round(netRs).toLocaleString('en-IN');
                netEl.className   = 'stat-card__val ' + (netRs >= 0 ? 'stat-val-green' : 'stat-val-red');
            }
            const netSubEl = document.getElementById('statNetRsSub');
            if (netSubEl) {
                let sub = 'brok: ₹' + Math.round(totalBrokerage).toLocaleString('en-IN');
                if (summary.server_rupees) {
                    sub = `gross ₹${Math.round(summary.total_gross_pnl_rupees).toLocaleString('en-IN')} − brokerage ₹${Math.round(summary.total_brokerage).toLocaleString('en-IN')}`;
                    sub += summary.compounding
                        ? ` · compounding ₹${Math.round(summary.start_capital).toLocaleString('en-IN')} → ₹${Math.round(summary.final_balance).toLocaleString('en-IN')} · up to ${summary.max_lots_used} lots`
                        : ` · ${summary.max_lots_used} lot${summary.max_lots_used === 1 ? '' : 's'} a trade`;
                } else if (emaServerRs) {
                    sub += ` · ${summary.total_orders || 0} orders`;
                    if (summary.total_rolls) sub += ` (incl. ${summary.total_rolls} roll${summary.total_rolls > 1 ? 's' : ''})`;
                    sub += ` · ${summary.qty || 0} qty/entry`;
                }
                netSubEl.textContent = sub;
            }

            // Candle Breakout: say which basis the pts above are on. On the
            // option basis every "pts" on this screen is a PREMIUM point of a
            // modelled leg, so the model's assumptions belong next to them
            // rather than only in the checkbox's tooltip.
            // 30-Sec Option Breakout: say what the run actually covered. The
            // day count is the headline number here in a way it is nowhere else
            // — the range asks for sessions and a cold run may not afford all
            // of them, and without this the table would just look short.
            if (isOb) {
                // The sizing the trades table's ₹ columns price against —
                // frozen here so they keep agreeing with the cards above even
                // if the Lots boxes are edited before the next run.
                lastData.ob_money = { lots: vLots, lotValue: vLotVal };
                const subtitle = document.getElementById('btSubtitle');
                if (subtitle) {
                    const legs = summary.legs_with_data ?? 0;
                    let sub = 'P&L basis: option premium (recorded ATM CE/PE candles, not modelled)'
                        + `  ·  ${summary.days_scanned ?? 0} session${summary.days_scanned === 1 ? '' : 's'}`
                        + `  ·  ${legs}/${summary.legs_scanned ?? 0} contracts with data`
                        + `  ·  ${summary.both_legs_days ?? 0} day${summary.both_legs_days === 1 ? '' : 's'} both legs fired`;
                    // Why the run was quick, and — the day it is not — why not.
                    // The rule usually decides inside the first fifteen minutes,
                    // so it buys a fraction of each session; a figure near the
                    // maximum means the legs ran late and really were read in full.
                    if (summary.slices_max) {
                        const pct = Math.round(100 - (summary.slices_bought * 100 / summary.slices_max));
                        sub += `  ·  read ${summary.slices_bought}/${summary.slices_max}`
                             + ` session slices (${pct}% skipped)`;
                    }
                    subtitle.textContent = sub;
                }
            }

            if (isSc) {
                const subtitle = document.getElementById('btSubtitle');
                if (subtitle) {
                    subtitle.textContent = isScOption
                        ? `P&L basis: option premium  ·  strike priced nearest ₹${summary.premium || 250} at entry`
                          + '  ·  nearest weekly expiry  ·  recorded 1-minute option candles (ICICI)'
                          + '  ·  entry/exit read at the minute the index traded the level'
                        : 'P&L basis: NIFTY index points';
                }
            }
        } else if (isMultiSymbol && rtpRow) {
            // Every field here is already sized server-side (TMF: ~₹1,00,000
            // per entry; EMA All Stocks: Lots × each stock's own lot size) —
            // no Lots/Lot Value inputs to read, unlike the isSc branch
            // above.
            rtpRow.style.display = '';

            document.getElementById('statProfitFactor').textContent =
                summary.profit_factor_rupees != null ? summary.profit_factor_rupees : '—';

            const avgWinEl  = document.getElementById('statAvgWin');
            const avgLossEl = document.getElementById('statAvgLoss');
            if (avgWinEl)  avgWinEl.textContent  = summary.avg_win_rupees  != null ? '+₹' + Math.round(summary.avg_win_rupees).toLocaleString('en-IN') : '—';
            if (avgLossEl) avgLossEl.textContent = summary.avg_loss_rupees != null ? '-₹' + Math.round(Math.abs(summary.avg_loss_rupees)).toLocaleString('en-IN') : '—';

            const dd      = summary.max_drawdown_rupees ?? 0;
            const ddPtsEl = document.getElementById('statMaxDDPts');
            const ddEl    = document.getElementById('statMaxDD');
            if (ddPtsEl) ddPtsEl.textContent = '₹';
            if (ddEl)    ddEl.textContent    = '₹' + Math.round(Math.abs(dd)).toLocaleString('en-IN');

            const ddDatesEl = document.getElementById('statMaxDDDates');
            if (ddDatesEl) ddDatesEl.textContent = '';

            // Net P&L = gross P&L (the Row 1 Total P&L card, before
            // brokerage) minus total brokerage — matches summary.total_pnl_rupees,
            // which the backend already computes the same way per-trade.
            const totalBrok = summary.total_brokerage || 0;
            const netRsTmf  = pnl - totalBrok;
            const netEl = document.getElementById('statNetRs');
            if (netEl) {
                netEl.textContent = (netRsTmf >= 0 ? '+' : '') + '₹' + Math.round(netRsTmf).toLocaleString('en-IN');
                netEl.className   = 'stat-card__val ' + (netRsTmf >= 0 ? 'stat-val-green' : 'stat-val-red');
            }
            const netSubEl = document.getElementById('statNetRsSub');
            if (netSubEl) {
                let sub = `brok: ₹${Math.round(totalBrok).toLocaleString('en-IN')} · ~₹${Math.round(summary.capital_per_trade || 100000).toLocaleString('en-IN')}/entry`;
                // The EMA scan's per-entry figure is an average across very
                // differently priced stocks, so say how many actually traded.
                if (isEmaAll || isWcb) sub += ` · ${summary.symbols_with_trades || 0}/${summary.symbols_scanned || 0} stocks`;
                if (isTst && summary.timeframe) sub += ` · ${summary.timeframe.replace('minute', 'm')} candles · ${summary.targets || 0} target / ${summary.stops || 0} ST stop / ${summary.invalid_exits || 0} invalid / ${summary.time_exits || 0} square-off ${summary.square_off || "15:15"}`
                    + (summary.pnl_basis === 'option' ? ` · ${summary.premium ? '≈₹' + summary.premium : 'ATM'} CE/PE, ${summary.lots} lot${summary.lots > 1 ? 's' : ''}` : ' · index points × lot');
                else if (isTst) sub += ` · ${summary.targets || 0} target / ${summary.stops || 0} ST stop / ${summary.invalid_exits || 0} invalid same day / ${summary.time_exits || 0} open · avg ${summary.avg_days_held || 0} days, ${summary.avg_pnl_pct || 0}% a trade`
                    + (summary.sizing === 'capital' ? ` · ≤ ₹${Math.round(summary.capital).toLocaleString('en-IN')} a trade` : '')
                    + (!summary.max_open ? ' · no position cap'
                        : summary.compound
                            ? ` · positions ${summary.max_open} → ${summary.end_slots} (₹${Math.round(summary.start_equity).toLocaleString('en-IN')} → ₹${Math.round(summary.end_equity).toLocaleString('en-IN')}; fewest ${summary.min_slots}, most ${summary.max_slots}; ${summary.skipped_cap || 0} skipped)`
                            : ` · ≤ ${summary.max_open} open at once (${summary.skipped_cap || 0} skipped)`);
                else if (isWcb) sub += ` · ${summary.targets || 0} target / ${summary.stops || 0} SL / ${summary.time_exits || 0} time`;
                if (isWcb && summary.pnl_basis === 'stock_option') sub += ' · ATM option P&L';
                if (strategySelect.value === 'range_break_ha') sub += ` · ${summary.trailed || 0} trailed out · avg ${summary.avg_r || 0}R on the stock`
                    + (summary.pnl_basis === 'stock' ? ' · stock price × lot, futures charges' : '');
                if (strategySelect.value === 'btst_momentum') sub = `brok: ₹${Math.round(totalBrok).toLocaleString('en-IN')} · ~₹${Math.round(summary.capital_per_trade || 0).toLocaleString('en-IN')} a buy${summary.booked ? ` · ${summary.booked} sold at 15:25` : ''}`
                    + ` · ${summary.time_exits || 0} sold next morning / ${summary.stops || 0} stopped (${summary.stops_same_day || 0} the same day) · ${summary.sessions_loaded || 0} of ${summary.sessions || 0} days read`
                    + ` · capital ≈ ₹${Math.round(summary.capital_needed || 0).toLocaleString('en-IN')} (premium open at once + max drawdown)`
                    + (summary.filtered ? ` · ${summary.filtered} buys skipped by the filters` : '');
                if (strategySelect.value === 'one_min_scalp') sub = `brok: ₹${Math.round(totalBrok).toLocaleString('en-IN')}`
                    + (summary.action === 'both' ? ' · ' + Object.entries(summary.by_action || {}).map(([a, r]) => `${a === 'BUY' ? 'bought' : 'sold'}: ${r.trades} trades, ${r.net < 0 ? '−' : ''}₹${Math.round(Math.abs(r.net)).toLocaleString('en-IN')}`).join(' / ') : '')
                    + ` · ${summary.targets || 0} target / ${summary.stops || 0} stopped / ${summary.at_cost || 0} out at cost / ${summary.trailed || 0} trailed out / ${summary.time_exits || 0} at ${summary.square_off}`
                    + ` · ${summary.avg_minutes_held || 0} min a trade · ${summary.sessions_loaded || 0} of ${summary.sessions || 0} days read`
                    + (summary.slippage_pct ? ` · slippage ${summary.slippage_pct} % each side` : ' · no slippage')
                    + ` · by year: ${Object.entries(summary.years || {}).map(([y, v]) => `${y} ${v < 0 ? '−' : ''}₹${Math.round(Math.abs(v)).toLocaleString('en-IN')}`).join(', ') || '—'}`;
                netSubEl.textContent = sub;
            }

            const cagrEl    = document.getElementById('statCagr');
            const cagrSubEl = document.getElementById('statCagrSub');
            if (cagrEl) {
                const cagr = summary.cagr_pct;
                cagrEl.textContent = cagr != null ? (cagr >= 0 ? '+' : '') + cagr.toFixed(1) + '%' : '—';
                cagrEl.className   = 'stat-card__val ' + (cagr != null && cagr >= 0 ? 'stat-val-green' : 'stat-val-red');
            }
            if (cagrSubEl) cagrSubEl.textContent = strategySelect.value === 'one_min_scalp'
                ? `a year on ₹${Math.round(summary.capital_per_trade || 0).toLocaleString('en-IN')}, not compounded` : 'annualized, on capital-per-trade';
        } else {
            if (rtpRow) rtpRow.style.display = 'none';
        }

        // Equity curve + period breakdown
        // TMF / Swing Momentum have no Lots box — TMF's trades carry their own
        // ₹ (directRupees below) and SM isn't money-scaled here, so the
        // fallbacks are inert.
        const lots2     = (isSc || isOb || isPc || isEma)
            ? Math.max(1, parseInt(document.getElementById(moneyLotsId)?.value      || 1))
            : 1;
        const lotValue2 = (isSc || isOb || isPc || isEma)
            ? Math.max(1, parseFloat(document.getElementById(moneyLotValId)?.value  || 65))
            : 65;
        const isMoney     = isSc || isOb || isPc || isTmf || isEma || isWcb;
        // Each multi-symbol trade already carries its own sized pnl_rupees —
        // renderEquityCurve/groupByPeriod use that directly when present,
        // ignoring lots2/lotValue2.
        // A single-symbol EMA run is sized server-side too now, so its trades
        // carry their own pnl_rupees — same as a multi-symbol scan's, and read
        // directly rather than re-derived from the Lots / Lot Value boxes.
        const directRupees = isMultiSymbol || !!(isEma && summary.futures_priced) || !!summary.server_rupees;
        const investment2 = summary.server_rupees
            ? summary.start_capital
            : (isMultiSymbol || (isEma && summary.capital_per_trade))
                ? (summary.capital_per_trade || 100000)
                : lots2 * 50000;
        renderEquityCurve(data.trades, isMoney, lots2, lotValue2, investment2);

        // Store for period tab re-renders
        _periodTrades   = data.trades;
        _periodIsMoney    = isMoney;
        _periodLots     = lots2;
        _periodLotValue = lotValue2;
        _periodUseDirectRupees = directRupees;
        const activePeriod = document.querySelector('.period-tab.active')?.dataset.period || 'monthly';
        renderPeriodBreakdown(data.trades, isMoney, lots2, lotValue2, activePeriod, directRupees);

        renderTable();
        resultsArea.style.display = 'block';
        const btTradesSec2   = document.getElementById('btTradesSection');
        const btPlaceholder2 = document.getElementById('btRightPlaceholder');
        if (btTradesSec2)   btTradesSec2.style.display   = '';
        if (btPlaceholder2) btPlaceholder2.style.display = 'none';
    }

    // ── Chart theming ─────────────────────────────────────────────────
    // Same text/grid tones as OIP_CHART_THEMES (oi_profile.js) — the app's
    // established pattern for theming a chart library that can't read CSS
    // custom properties directly.
    const BT_CHART_THEME = {
        light:  { tick: '#374151', grid: 'rgba(15, 23, 42, 0.05)',   gridZero: 'rgba(15, 23, 42, 0.25)' },
        dark:   { tick: '#94a3b8', grid: 'rgba(255, 255, 255, 0.06)', gridZero: 'rgba(255, 255, 255, 0.25)' },
        forest: { tick: '#6ba88f', grid: 'rgba(16, 185, 129, 0.08)', gridZero: 'rgba(16, 185, 129, 0.3)' },
        cream:  { tick: '#7c7267', grid: 'rgba(180, 83, 9, 0.06)',   gridZero: 'rgba(180, 83, 9, 0.3)' },
        ocean:  { tick: '#475569', grid: 'rgba(2, 132, 199, 0.06)',  gridZero: 'rgba(2, 132, 199, 0.3)' },
    };
    function _btChartColors() {
        return BT_CHART_THEME[window.AppTheme.getActiveTheme()] || BT_CHART_THEME.ocean;
    }

    // ── Equity Curve ────────────────────────────────────────────────
    let _equityChart = null;
    let _lastEquityArgs = null;   // cached args so a theme switch can redraw in place
    let _lastSmEquityArgs = null;

    function renderEquityCurve(trades, isMoney, lots, lotValue, investment) {
        const section = document.getElementById('equityCurveSection');
        if (!section || !trades || trades.length === 0) {
            if (section) section.style.display = 'none';
            return;
        }
        _lastEquityArgs = { trades, isMoney, lots, lotValue, investment };
        _lastSmEquityArgs = null;
        const chartColors = _btChartColors();

        // Sort by entry time chronologically
        const sorted = [...trades].sort((a, b) => new Date(a.entry_time) - new Date(b.entry_time));

        const totalInvestment = investment != null ? investment : lots * 50000;

        // Start point = total investment
        const labels       = ['Start'];
        const chartData    = [totalInvestment];
        const tooltipDates = [''];
        const pointColors  = ['#2962ff'];

        let portfolio = totalInvestment;
        sorted.forEach((t, idx) => {
            const tradeRs = (t.pnl_rupees != null)
                ? t.pnl_rupees
                : (isMoney ? Math.round((t.pnl || 0) * lotValue * lots) : (t.pnl || 0));
            portfolio += tradeRs;
            labels.push('T' + (idx + 1));
            chartData.push(Math.round(portfolio));
            pointColors.push(tradeRs >= 0 ? '#00c853' : '#ff1744');
            tooltipDates.push(t.entry_time ? String(t.entry_time).replace('T', ' ').slice(0, 16) : '');
        });

        const finalValue = chartData[chartData.length - 1];
        const diff       = finalValue - totalInvestment;
        const isProfit   = diff >= 0;
        const lineColor  = isProfit ? '#2962ff' : '#ff1744';
        const fillColor  = isProfit ? 'rgba(41,98,255,0.07)' : 'rgba(255,23,68,0.06)';

        // Badge: show net change + return %
        const finalEl = document.getElementById('equityCurveFinalPnl');
        if (finalEl) {
            const pct = ((diff / totalInvestment) * 100).toFixed(1);
            finalEl.textContent =
                (diff >= 0 ? '+' : '') + '₹' + Math.abs(diff).toLocaleString('en-IN') +
                '  (' + (diff >= 0 ? '+' : '') + pct + '%)';
            finalEl.style.color = isProfit ? '#00c853' : '#ff1744';
        }

        // Y-axis: compact ₹ labels (K / L)
        const fmtY = v => {
            if (Math.abs(v) >= 100000) return '₹' + (v / 100000).toFixed(1) + 'L';
            if (Math.abs(v) >= 1000)   return '₹' + (v / 1000).toFixed(0)   + 'K';
            return '₹' + v;
        };

        // Destroy previous chart instance
        if (_equityChart) { _equityChart.destroy(); _equityChart = null; }

        const ctx = document.getElementById('equityCurveChart');
        if (!ctx) return;

        _equityChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels,
                datasets: [{
                    label: 'Portfolio Value',
                    data: chartData,
                    borderColor: lineColor,
                    backgroundColor: fillColor,
                    fill: true,
                    tension: 0.25,
                    pointRadius: 0,
                    pointHoverRadius: 4,
                    pointHoverBackgroundColor: pointColors,
                    pointHoverBorderColor: pointColors,
                    borderWidth: 2,
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            title: (items) => {
                                const i = items[0].dataIndex;
                                if (i === 0) return 'Starting capital';
                                return `Trade ${i}  ·  ${tooltipDates[i]}`;
                            },
                            label: (item) => {
                                const v   = item.raw;
                                const chg = v - totalInvestment;
                                return [
                                    '  Value: ₹' + Math.round(v).toLocaleString('en-IN'),
                                    '  P&L:   ' + (chg >= 0 ? '+' : '') + '₹' + Math.round(chg).toLocaleString('en-IN'),
                                ];
                            }
                        }
                    }
                },
                scales: {
                    x: {
                        ticks: { maxTicksLimit: 15, color: chartColors.tick, font: { size: 11 }, autoSkip: true },
                        grid:  { color: chartColors.grid },
                    },
                    y: {
                        ticks: { color: chartColors.tick, font: { size: 11 }, callback: fmtY },
                        grid:  { color: chartColors.grid },
                    }
                }
            }
        });

        section.style.display = '';
    }

    // ── Period P&L Breakdown ─────────────────────────────────────────
    let _periodChart = null;
    let _periodTrades = [];
    let _periodIsMoney = false;
    let _periodLots = 1;
    let _periodLotValue = 75;
    let _periodUseDirectRupees = false;

    function getWeekKey(date) {
        const d = new Date(date);
        d.setHours(0, 0, 0, 0);
        d.setDate(d.getDate() - d.getDay() + 1); // Monday
        return d.toISOString().slice(0, 10);
    }

    function groupByPeriod(trades, period) {
        const groups = {};
        trades.forEach(t => {
            const d = new Date(t.entry_time);
            let key;
            if      (period === 'daily')   key = d.toISOString().slice(0, 10);
            else if (period === 'weekly')  key = getWeekKey(d);
            else if (period === 'monthly') key = `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}`;
            else if (period === 'quarterly')  key = `${d.getFullYear()}-Q${Math.floor(d.getMonth() / 3) + 1}`;
            else if (period === 'halfyearly') key = `${d.getFullYear()}-H${d.getMonth() < 6 ? 1 : 2}`;
            else                           key = `${d.getFullYear()}`;
            if (!groups[key]) groups[key] = { pnl: 0, pnlRupees: 0, wins: 0, losses: 0 };
            groups[key].pnl       += (t.pnl || 0);
            groups[key].pnlRupees += (t.pnl_rupees != null ? t.pnl_rupees : (t.pnl || 0));
            if ((t.pnl || 0) > 0) groups[key].wins++;
            else                  groups[key].losses++;
        });
        return groups;
    }

    // Compact number formatter for bar labels
    function fmtCompact(v, isMoney) {
        const abs  = Math.abs(v);
        const sign = v >= 0 ? '+' : '−';
        if (isMoney) {
            if (abs >= 100000) return sign + '₹' + (abs / 100000).toFixed(1) + 'L';
            if (abs >= 1000)   return sign + '₹' + (abs / 1000).toFixed(1) + 'K';
            return sign + '₹' + abs;
        }
        return (v >= 0 ? '+' : '') + v.toFixed(1);
    }

    // Custom plugin: draw value labels on top/bottom of each bar
    const barValueLabelPlugin = {
        id: 'barValueLabels',
        afterDatasetsDraw(chart, _, opts) {
            const { ctx, data } = chart;
            const meta = chart.getDatasetMeta(0);
            ctx.save();
            ctx.font = '600 9px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif';
            ctx.textAlign = 'center';
            meta.data.forEach((bar, i) => {
                const v = data.datasets[0].data[i];
                if (v == null) return;
                const text = opts.fmt(v);
                ctx.fillStyle = v >= 0 ? '#16a34a' : '#dc2626';
                if (v >= 0) {
                    ctx.textBaseline = 'bottom';
                    ctx.fillText(text, bar.x, bar.y - 3);
                } else {
                    ctx.textBaseline = 'top';
                    ctx.fillText(text, bar.x, bar.y + 3);
                }
            });
            ctx.restore();
        }
    };

    function renderPeriodBreakdown(trades, isMoney, lots, lotValue, period, useDirectRupees) {
        const section = document.getElementById('periodBreakdownSection');
        const chartColors = _btChartColors();
        if (!section || !trades || trades.length === 0) {
            if (section) section.style.display = 'none';
            return;
        }

        const groups = groupByPeriod(trades, period);
        const keys   = Object.keys(groups).sort();

        const labels = keys.map(k => {
            if (period === 'monthly') {
                const [y, m] = k.split('-');
                return new Date(+y, +m - 1).toLocaleString('default', { month: 'short', year: '2-digit' });
            }
            if (period === 'weekly')  return 'W ' + k.slice(5);
            if (period === 'daily')   return k.slice(5);   // MM-DD
            if (period === 'quarterly' || period === 'halfyearly') {
                const [y, p] = k.split('-');               // 2026-Q3 → "Q3 '26"
                return `${p} '${y.slice(2)}`;
            }
            return k;
        });

        const values = keys.map(k => {
            if (useDirectRupees) return Math.round(groups[k].pnlRupees);
            const raw = groups[k].pnl;
            return isMoney ? Math.round(raw * lotValue * lots) : Math.round(raw * 100) / 100;
        });

        const meta = keys.map(k => groups[k]);  // { pnl, wins, losses }

        const bgColors  = values.map(v => v >= 0 ? 'rgba(34,197,94,.20)'  : 'rgba(239,68,68,.20)');
        const brdColors = values.map(v => v >= 0 ? 'rgba(34,197,94,.90)'  : 'rgba(239,68,68,.90)');

        const canvas = document.getElementById('periodBreakdownChart');
        if (!canvas) return;
        if (_periodChart) { _periodChart.destroy(); _periodChart = null; }

        // Give every bar a minimum pixel width so long histories (e.g. Daily
        // over years) scroll horizontally instead of squeezing into
        // illegible slivers — the wrap has overflow-x:auto, the inner div
        // is what actually grows past it.
        const inner = document.getElementById('periodChartInner');
        if (inner) {
            const MIN_BAR_PX = 34;
            const wrapWidth  = inner.parentElement.clientWidth;
            inner.style.minWidth = Math.max(wrapWidth, keys.length * MIN_BAR_PX) + 'px';
        }

        const fmt = v => fmtCompact(v, isMoney);

        _periodChart = new Chart(canvas.getContext('2d'), {
            type: 'bar',
            plugins: [barValueLabelPlugin],
            data: {
                labels,
                datasets: [{
                    data: values,
                    backgroundColor: bgColors,
                    borderColor:     brdColors,
                    borderWidth:  1.5,
                    borderRadius: 4,
                    borderSkipped: false,
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                layout: { padding: { top: 18, bottom: 4 } },
                plugins: {
                    legend: { display: false },
                    barValueLabels: { fmt },
                    tooltip: {
                        callbacks: {
                            title: ctx => labels[ctx[0].dataIndex],
                            label: ctx => {
                                const i  = ctx.dataIndex;
                                const v  = values[i];
                                const g  = meta[i];
                                const tr = g.wins + g.losses;
                                const wr = tr > 0 ? ((g.wins / tr) * 100).toFixed(0) : 0;
                                return [
                                    ' P&L: ' + (v >= 0 ? '+' : '') + (isMoney
                                        ? '₹' + Math.abs(v).toLocaleString('en-IN')
                                        : v + ' pts'),
                                    ` Trades: ${tr}  (${g.wins}W / ${g.losses}L)`,
                                    ` Win Rate: ${wr}%`,
                                ];
                            }
                        },
                        padding: 10,
                        displayColors: false,
                    }
                },
                scales: {
                    x: {
                        grid: { display: false },
                        ticks: { font: { size: 9, weight: '500' }, color: chartColors.tick }
                    },
                    y: {
                        grid: {
                            color: ctx => ctx.tick.value === 0
                                ? chartColors.gridZero
                                : chartColors.grid,
                            lineWidth: ctx => ctx.tick.value === 0 ? 1.5 : 1,
                        },
                        ticks: {
                            font: { size: 9 }, color: chartColors.tick,
                            callback: v => {
                                if (v === 0) return '0';
                                const abs = Math.abs(v);
                                const s   = v < 0 ? '−' : '';
                                if (isMoney) {
                                    if (abs >= 100000) return s + '₹' + (abs/100000).toFixed(1) + 'L';
                                    if (abs >= 1000)   return s + '₹' + (abs/1000).toFixed(0) + 'K';
                                    return s + '₹' + abs;
                                }
                                return s + abs;
                            }
                        }
                    }
                }
            }
        });
        section.style.display = '';
    }

    // Period tab wiring
    document.querySelectorAll('.period-tab').forEach(btn => {
        btn.addEventListener('click', () => {
            document.querySelectorAll('.period-tab').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            renderPeriodBreakdown(_periodTrades, _periodIsMoney, _periodLots, _periodLotValue, btn.dataset.period, _periodUseDirectRupees);
        });
    });

    // Redraw whichever charts are on screen when the app theme changes —
    // Chart.js bakes colors into its config at creation time, so a CSS
    // variable swap alone doesn't repaint an existing canvas.
    window.addEventListener('themechanged', () => {
        if (_lastEquityArgs) {
            const a = _lastEquityArgs;
            renderEquityCurve(a.trades, a.isMoney, a.lots, a.lotValue, a.investment);
        } else if (_lastSmEquityArgs) {
            const a = _lastSmEquityArgs;
            _renderSmEquityCurve(a.curve, a.investment);
        }
        if (_periodTrades && _periodTrades.length) {
            const activePeriod = document.querySelector('.period-tab.active')?.dataset.period || 'monthly';
            renderPeriodBreakdown(_periodTrades, _periodIsMoney, _periodLots, _periodLotValue, activePeriod, _periodUseDirectRupees);
        }
    });

    const TRADES_COLS = [
        { key: 'entry_time', label: 'Entry Time', sortable: true,
          // Dates sort chronologically, not lexically — same fix DataGrid's
          // numeric-aware compare already gives every other date column.
          sortValue: t => new Date(t.entry_time).getTime(),
          format: v => formatDate(v) },
        { label: 'Type', sortable: true,
          sortValue: t => t.direction || t.type || '-',
          render: (_, t) => {
              const dir = t.direction || t.type || '-';
              const isLong = dir === 'BUY' || dir === 'Long' || dir === 'long';
              return DataGrid.badge(dir, isLong ? 'pos' : 'neg');
          } },
        { key: 'entry_price', label: 'Entry Price', sortable: true,
          format: v => (v || 0).toFixed(2) },
        { key: 'exit_time', label: 'Exit Time', sortable: true,
          sortValue: t => new Date(t.exit_time).getTime(),
          format: v => formatDate(v) },
        { key: 'exit_price', label: 'Exit Price', sortable: true,
          format: v => (v || 0).toFixed(2) },
        { label: 'Result', sortable: true,
          sortValue: t => t.exit_reason || t.result || '-',
          format: (_, t) => t.exit_reason || t.result || '-' },
        { key: 'pnl', label: 'P&L', sortable: true, strong: true,
          format: v => (v || 0).toFixed(2), tone: DataGrid.sign },
    ];

    // Weekday of the entry — read off the entry date itself, so it sorts with it.
    const DAY_COL = { label: 'Day', sortable: true,
        sortValue: t => new Date(t.entry_time).getTime(),
        format: (_, t) => {
            const d = new Date(t.entry_time);
            return isNaN(d) ? '--' : d.toLocaleDateString('en-IN', { weekday: 'short' });
        } };

    // The multi-symbol scans (30-Min Fakeout across every F&O futures
    // stock/index, EMA Confluence Breakout across All Stocks) size every
    // entry server-side — Symbol/Quantity columns the single-symbol
    // strategies don't need, SL/Target Price columns (both engines return
    // sl_price/target_price per trade), and a ₹-sized P&L instead of the
    // generic raw-points column.
    const MULTI_SYMBOL_TRADES_COLS = [
        { key: 'symbol', label: 'Symbol', sortable: true },
        ...TRADES_COLS.slice(0, -1),
        { key: 'sl_price', label: 'SL Price', sortable: true,
          format: v => (v || 0).toFixed(2) },
        { key: 'target_price', label: 'Target Price', sortable: true,
          format: v => (v || 0).toFixed(2) },
        { key: 'qty', label: 'Quantity', sortable: true },
        { key: 'sl_risk_rupees', label: 'SL Risk (₹)', sortable: true,
          format: v => '₹' + Math.round(v || 0).toLocaleString('en-IN') },
        { key: 'brokerage', label: 'Brokerage (₹)', sortable: true,
          format: v => '-₹' + Math.round(v || 0).toLocaleString('en-IN') },
        { key: 'pnl_rupees', label: 'P&L (₹)', sortable: true, strong: true,
          format: v => '₹' + Math.round(v || 0).toLocaleString('en-IN'), tone: DataGrid.sign },
    ];

    // 🧮 Index Contribution Top 5 booked on the stock's ATM option: entry and exit ARE the option — its contract,
    // the premium bought and sold at, its points and ₹. The stock's own move (which the break, SL % and target %
    // are read on) rides at the end, its SL / target on hover.
    // 📊 RSI VWAP Logic: the Index Contribution option columns, the stock read as NIFTY
    const RV_COLS_LAST = { label: 'NIFTY entry → exit', sortable: true, sortValue: t => t.stock_pnl || 0,
        format: (_, t) => `${(+t.entry_price || 0).toFixed(2)} → ${(+t.exit_price || 0).toFixed(2)}`,
        title: (_, t) => `NIFTY move ${(+(t.stock_pnl ?? 0)).toFixed(2)} pts · signal candle ${t.signal_candle || '—'} · best premium ${t.best_premium ?? '—'}`
            + (t.touches ? ' · touches ' + Object.entries(t.touches).map(([k, v]) => `${k} SMA/VWAP ${v.sma_vwap}, RSI/MA ${v.rsi_ma}`).join('; ') : '') };
    const ICT_OPTION_COLS = [
        { key: 'symbol', label: 'Stock', sortable: true, strong: true },
        TRADES_COLS[1],
        { label: 'Option', sortable: true, sortValue: t => `${t.symbol} ${t.option_type || ''}${t.strike || 0}`,
          render: (_, t) => DataGrid.badge(`${t.symbol || ''} ${t.strike ?? '—'} ${t.option_type || ''}`.trim(),
                                           t.option_type === 'PE' ? 'neg' : 'pos'),
          title: (_, t) => t.expiry ? `Expiry ${t.expiry}` : '' },
        { key: 'expiry', label: 'Expiry', sortable: true, format: v => v || '—' },
        TRADES_COLS[0],
        { key: 'entry_premium', label: 'Option Entry ₹', sortable: true, strong: true, format: v => v == null ? '—' : (+v).toFixed(2) },
        { key: 'exit_time', label: 'Exit Time', sortable: true, sortValue: t => new Date(t.exit_time).getTime(), format: v => formatDate(v) },
        { key: 'exit_premium', label: 'Option Exit ₹', sortable: true, strong: true, format: v => v == null ? '—' : (+v).toFixed(2) },
        { label: 'Exit', sortable: true, sortValue: t => t.exit_reason || '-', format: (_, t) => t.exit_reason || t.result || '-' },
        { key: 'pnl', label: 'Option P&L (pts)', sortable: true, format: v => (v || 0).toFixed(2), tone: DataGrid.sign },
        { key: 'qty', label: 'Quantity', sortable: true },
        { key: 'sl_risk_rupees', label: 'Premium Paid (₹)', sortable: true, format: v => '₹' + Math.round(v || 0).toLocaleString('en-IN') },
        { key: 'brokerage', label: 'Brokerage (₹)', sortable: true, format: v => '-₹' + Math.round(v || 0).toLocaleString('en-IN') },
        { key: 'pnl_rupees', label: 'P&L (₹)', sortable: true, strong: true,
          format: v => '₹' + Math.round(v || 0).toLocaleString('en-IN'), tone: DataGrid.sign },
        { label: 'Stock entry → exit', sortable: true, sortValue: t => t.stock_pnl || 0,
          format: (_, t) => `${(+t.entry_price || 0).toFixed(2)} → ${(+t.exit_price || 0).toFixed(2)}`,
          title: (_, t) => `Stock move ${(+(t.stock_pnl ?? 0)).toFixed(2)} pts`
              + (t.sl_price != null ? ` · stock SL ${t.sl_price} · target ${t.target_price}` : ' · SL / target on the premium')
              + ` · rank ${t.rank ?? '—'} (${t.points ?? '—'} index pts at the decision)` },
    ];
    const HRB_COLS_LAST = { ...ICT_OPTION_COLS[ICT_OPTION_COLS.length - 1],
        title: (_, t) => `Range ${t.range_low} to ${t.range_high} · signal candle ${t.signal_candle}${t.confirm_candle ? ' · confirmed ' + t.confirm_candle : ''}`
            + ` · stop ${t.sl_price} (${t.risk_pct} %) · ${t.r}R · opened ${t.gap_pct > 0 ? '+' : ''}${t.gap_pct} % from yesterday's close, mover #${t.rank}` };
    const HRB_OPTION_COLS = [...ICT_OPTION_COLS.slice(0, -1), HRB_COLS_LAST];
    const RV_OPTION_COLS = [{ ...ICT_OPTION_COLS[0], label: 'Index' }, ...ICT_OPTION_COLS.slice(1, -1), RV_COLS_LAST];

    // 🌙 Overnight Option Momentum: the option's own prices, from the pick at 09:20 to the sale next morning
    const BM_OPTION_COLS = [
        ...ICT_OPTION_COLS.slice(2, 4),
        { key: 'mark_premium', label: 'Picked at ₹', sortable: true, format: v => (+v || 0).toFixed(2),
          title: (_, t) => `Buy order at ${t.trigger} · stop ${t.stop_premium ?? 'none'} · highest while held ${t.best_premium}`
              + (t.unclear ? ' · the 5-minute bar it was bought in also touched the stop; which came first is not known' : '') },
        ...ICT_OPTION_COLS.slice(4, -1),
        { label: 'NIFTY entry → exit', sortable: true, sortValue: t => t.stock_pnl || 0,
          format: (_, t) => `${(+t.entry_price || 0).toFixed(2)} → ${(+t.exit_price || 0).toFixed(2)}` },
    ];

    // ⚡ 1-Minute Option Scalp: a SELL's entry is the price received, a BUY's the price paid
    const MSC_OPTION_COLS = [
        ...ICT_OPTION_COLS.slice(2, 5),
        { key: 'action', label: 'Action', sortable: true, render: v => DataGrid.badge(v || 'SELL', v === 'BUY' ? 'pos' : 'neg') },
        { ...ICT_OPTION_COLS[5], label: 'Entry ₹',
          title: (_, t) => `Signal candle ${t.signal_candle}: ${t.symbol} ${t.entry_price}, SMA ${t.sma}, RSI ${t.rsi}, ADX ${t.adx} · stop ${t.sl_price ?? 'none'} · target ${t.target_price ?? 'none'}` },
        ICT_OPTION_COLS[6],
        { ...ICT_OPTION_COLS[7], label: 'Exit ₹' },
        ...ICT_OPTION_COLS.slice(8, 11),
        { ...ICT_OPTION_COLS[11], label: 'Premium (₹)' },
        ...ICT_OPTION_COLS.slice(12, -1),
        { label: 'Index entry → exit', sortable: true, sortValue: t => t.stock_pnl || 0,
          format: (_, t) => `${(+t.entry_price || 0).toFixed(2)} → ${(+t.exit_price || 0).toFixed(2)}` },
    ];

    // Weekly CPR Breakout booked on the stock's option: the Entry/Exit Price
    // columns stay the STOCK's (the signal), these show the contract bought
    // and its premiums, and the stock's own move beside the option P&L.
    const WCB_OPTION_COLS = [
        { key: 'option', label: 'Option', sortable: true },
        { key: 'entry_premium', label: 'Entry Prem', sortable: true,
          format: v => (v || 0).toFixed(2) },
        { key: 'exit_premium', label: 'Exit Prem', sortable: true,
          format: v => (v || 0).toFixed(2) },
        { key: 'stock_pnl', label: 'Stock P&L', sortable: true,
          format: v => (v || 0).toFixed(2), tone: DataGrid.sign },
    ];

    // 3 SuperTrend Touch on 3/5/15-minute candles is booked on the CE (BUY) / PE (SELL) nearest ≈₹250 (NIFTY) / ≈₹500 (BANKNIFTY, SENSEX):
    // Entry / Exit Price stay the INDEX's (the signal and the SuperTrend exit are read there),
    // these show the contract, the premium it was bought and sold at, and both results.
    const TST_OPTION_COLS = [
        { label: 'Option', sortable: true,
          sortValue: t => `${t.option_type || ''}${t.strike || 0}`,
          render: (_, t) => t.priced_on === 'underlying' ? DataGrid.badge('STOCK / INDEX price', '')
                             : DataGrid.badge(`${t.strike || '—'} ${t.option_type || ''}`.trim(),
                                           t.option_type === 'PE' ? 'neg' : 'pos'),
          title: (_, t) => t.priced_on === 'underlying' ? 'No option candles for this trade: booked on the underlying\'s own entry → exit × lot'
                             : (t.expiry ? `expiry ${t.expiry}` : '') },
        { key: 'entry_premium', label: 'Option Entry', sortable: true, strong: true,
          format: v => v == null ? '—' : (v || 0).toFixed(2),
          title: (_, t) => `bought at ${formatDate(t.entry_time)}` },
        { key: 'exit_premium', label: 'Option Exit', sortable: true, strong: true,
          format: v => v == null ? '—' : (v || 0).toFixed(2),
          title: (_, t) => `sold at ${formatDate(t.exit_time)}` },
        { key: 'pnl', label: 'Option P&L (pts)', sortable: true,
          format: v => (v || 0).toFixed(2), tone: DataGrid.sign },
        { key: 'index_pnl', label: 'Index P&L (pts)', sortable: true,
          format: v => (v || 0).toFixed(2), tone: DataGrid.sign },
    ];

    // Candle Breakout run on the option basis. The index Entry/Exit Price
    // columns above still apply — the signal, SL and Target are index levels —
    // so these say which leg was priced against them and what it cost, and keep
    // the index result visible next to the premium P&L the row is booked on.
    // Entry / Exit Strike: the contract bought and the one sold. They differ
    // only on a positional trade rolled to the ≈premium strike (Hilega Milega's
    // Roll To box); a one-contract trade carries just `strike`, used for both.
    const _optLeg = (t, end) => {
        const k = t[`${end}_strike`] ?? t.strike;
        return k ? `${k} ${t.option_type || ''}`.trim() : '—';
    };
    const SC_OPTION_COLS = [
        { label: 'Entry Strike', sortable: true,
          sortValue: t => Number(t.entry_strike ?? t.strike) || 0,
          format: (_, t) => _optLeg(t, 'entry'),
          title: (_, t) => (t.entry_expiry || t.expiry) ? `expiry ${t.entry_expiry || t.expiry}` : '' },
        { label: 'Exit Strike', sortable: true,
          sortValue: t => Number(t.exit_strike ?? t.strike) || 0,
          format: (_, t) => _optLeg(t, 'exit'),
          title: (_, t) => [(t.exit_expiry || t.expiry) ? `expiry ${t.exit_expiry || t.expiry}` : '',
                            t.rolls ? `${t.rolls} roll${t.rolls === 1 ? '' : 's'}: `
                                + (t.legs || []).map(g => `${g.strike} (${g.expiry})`).join(' → ') : '']
                           .filter(Boolean).join('  ·  ') },
        { key: 'expiry', label: 'Expiry', sortable: true,
          format: v => v || '—' },
        { key: 'entry_premium', label: 'Entry Prem', sortable: true,
          format: v => (v || 0).toFixed(2),
          title: (_, t) => t.option_entry_time ? `read at ${t.option_entry_time}` : '' },
        { key: 'exit_premium', label: 'Exit Prem', sortable: true,
          format: v => (v || 0).toFixed(2),
          title: (_, t) => t.option_exit_time ? `read at ${t.option_exit_time}` : '' },
        { key: 'index_pnl', label: 'Index P&L', sortable: true,
          format: v => (v || 0).toFixed(2), tone: DataGrid.sign },
    ];

    // 30-Sec Option Breakout is option-native: every price on a row is a
    // PREMIUM, so the generic Entry/Exit Price columns are relabelled rather
    // than joined by a second pair. The Type column goes too — both legs are
    // BOUGHT, so "Long" on every row says nothing — and the leg that replaces
    // it carries the same bullish/bearish colour Type used to: a CE is the
    // upside bet, a PE the downside one. The tail turns those premium points
    // into money at the run's own sizing: gross ₹, the round-trip brokerage,
    // and the net the row actually banked.
    const OB_TRADES_COLS = [
        TRADES_COLS[0],                                     // Entry Time
        { label: 'Strike', sortable: true,
          sortValue: t => `${t.option_type || ''}${t.strike || 0}`,
          render: (_, t) => DataGrid.badge(
              `${t.strike || '—'} ${t.option_type || ''}`.trim(),
              t.option_type === 'PE' ? 'neg' : 'pos'),
          // Where the strike came from, which is the one input the row cannot
          // show: the session open picked it off the ladder.
          title: (_, t) => (t.spot_open ? `Open ${t.spot_open}` : '')
                         + (t.expiry ? `  ·  expiry ${t.expiry}` : '') },
        { ...TRADES_COLS[2], label: 'Entry Prem' },
        TRADES_COLS[3],                                     // Exit Time
        { ...TRADES_COLS[4], label: 'Exit Prem' },
        { key: 'sl_price', label: 'SL', sortable: true,
          format: v => (v || 0).toFixed(2) },
        { key: 'target_price', label: 'Target', sortable: true,
          format: v => (v || 0).toFixed(2) },
        TRADES_COLS[5],                                     // Result
        { ...TRADES_COLS[6], label: 'P&L (Points)' },
        { label: 'P&L (₹)', sortable: true,
          sortValue: t => _obRowMoney(t).gross,
          format: (_, t) => DataGrid.inr(_obRowMoney(t).gross),
          tone:   (_, t) => DataGrid.sign(_obRowMoney(t).gross) },
        { label: 'Brokerage (₹)', sortable: true,
          sortValue: t => _obRowMoney(t).brokerage,
          format: (_, t) => '-₹' + Math.round(_obRowMoney(t).brokerage).toLocaleString('en-IN'),
          title: 'Flat NIFTY round-trip charge (entry + exit) for the lot count in the Lots box' },
        { label: 'Final P&L (₹)', sortable: true, strong: true,
          sortValue: t => _obRowMoney(t).net,
          format: (_, t) => DataGrid.inr(_obRowMoney(t).net),
          tone:   (_, t) => DataGrid.sign(_obRowMoney(t).net) },
    ];

    // What one row's premium points are worth in money. The sizing comes from
    // the run that produced the table (frozen into `lastData.ob_money` when the
    // ₹ cards were filled) rather than from whatever the Lots boxes hold
    // now — a re-sort must not quietly reprice the table against cards that
    // still read the old lot count. Brokerage is the flat NIFTY round trip for
    // that lot count, the same charge the Net P&L card and the optimiser board
    // subtract, so Final P&L is the only figure here a broker statement matches.
    function _obRowMoney(t) {
        const { lots, lotValue } = (lastData && lastData.ob_money) || _obOptMoney();
        const gross     = (Number(t.pnl) || 0) * lotValue * lots;
        const brokerage = calcBrokeragePerTrade(lots);
        return { gross, brokerage, net: gross - brokerage };
    }

    // EMA Confluence books its money on the monthly future, so Entry/Exit
    // Price above are the CONTRACT's — these say which contract that was, how
    // many times the position was carried forward, and what those extra orders
    // cost. `contract` differs from `exit_contract` exactly when it rolled.
    const EMA_FUTURES_COLS = [
        // Plain text only: DataGrid escapes whatever `format` returns (markup
        // belongs in `render`), and the note this cell carries is a tooltip,
        // which the grid puts on the cell itself via `title`.
        { label: 'Contract', sortable: true,
          sortValue: t => t.contract || '',
          format: (_, t) => {
              const months = t.rolls ? `${t.contract} → ${t.exit_contract}` : (t.contract || '—');
              // A trade whose contract history had a hole — or whose contract
              // predates a corporate action the spot series is adjusted for —
              // is priced on the spot scale end to end rather than mixing the
              // two, so say so: its P&L would otherwise read as the future's.
              return t.futures_priced === false ? `${months} · spot` : months;
          },
          title: (_, t) => t.futures_priced === false
              ? 'Priced on the spot scale — no usable futures history for this contract '
                + '(the broker serves none, or its quotes predate a corporate action '
                + 'the daily series is adjusted for)'
              : '' },
        { key: 'rolls', label: 'Rolls', sortable: true,
          format: v => v || 0 },
        { key: 'brokerage', label: 'Brokerage (₹)', sortable: true,
          format: v => '-₹' + Math.round(v || 0).toLocaleString('en-IN') },
        { key: 'pnl_rupees', label: 'P&L (₹)', sortable: true, strong: true,
          format: v => '₹' + Math.round(v || 0).toLocaleString('en-IN'), tone: DataGrid.sign },
    ];

    // A carried-forward EMA trade is ONE setup but several round trips — the
    // near contract is booked out and the far one opened at each roll. The row
    // above shows the setup (first entry, last exit, total P&L), which on its
    // own reads as a single fill at prices that never connect; this is the
    // breakdown behind it, one line per contract actually held.
    const _LEG_TONE = { TARGET: 'pos', SL: 'neg', ROLL: 'info', DATA_END: 'warn' };

    function _emaLegsDetail(t) {
        if (!t || !Array.isArray(t.legs) || t.legs.length < 2) return '';
        const esc = DataGrid.escape;
        const px  = v => Number(v ?? 0).toFixed(2);
        const pts = v => (Number(v) >= 0 ? '+' : '') + Number(v ?? 0).toFixed(2);
        const rs  = v => (Number(v) >= 0 ? '+₹' : '-₹')
                       + Math.abs(Math.round(v || 0)).toLocaleString('en-IN');
        const tone = v => Number(v) >= 0 ? 'dg-pos' : 'dg-neg';
        // A roll that cost nothing is not a gain — a spot-priced trade has no
        // spread at all, and colouring its 0.00 green reads as one.
        const rollTone = v => Number(v) === 0 ? 'dg-muted' : tone(v);

        // "01/10 → 23/10/2025", with the year carried only by the end date when
        // both fall in the same one. One column instead of two, and the eye
        // reads a holding period rather than two unrelated dates.
        const parts = v => String(v ?? '').slice(0, 10).split('-');
        const held = (from, to) => {
            const a = parts(from), b = parts(to);
            if (a.length < 3 || b.length < 3) return '—';
            const end = `${b[2]}/${b[1]}/${b[0]}`;
            return (a[0] === b[0] ? `${a[2]}/${a[1]}` : `${a[2]}/${a[1]}/${a[0]}`) + ' → ' + end;
        };

        // What a roll actually cost. Held continuously the trade would have
        // made sign×(last exit − first entry); each roll books out at the near
        // contract's price and back in at the far one's, and that gap is the
        // difference. It is the number this breakdown exists to show, and it
        // appears nowhere else in the UI.
        const sign = (t.type === 'Short' || t.direction === 'SELL') ? -1 : 1;
        const rollDelta = (leg, i) => i === 0
            ? null
            : -sign * (Number(leg.entry_price) - Number(t.legs[i - 1].exit_price));

        let rollTotal = 0;
        const rows = t.legs.map((leg, i) => {
            const delta = rollDelta(leg, i);
            if (delta !== null) rollTotal += delta;
            const reason = String(leg.reason || '');
            return `<tr>
              <td class="dg-legs-contract">${esc(leg.contract)}</td>
              <td class="dg-legs-held">${esc(held(leg.entry_date, leg.exit_date))}</td>
              <td class="dg-legs-num">${esc(px(leg.entry_price))}</td>
              <td class="dg-legs-num">${esc(px(leg.exit_price))}</td>
              <td class="dg-legs-why">${DataGrid.badge(reason, _LEG_TONE[reason] || 'neutral')}</td>
              <td class="dg-legs-num ${delta === null ? 'dg-muted' : rollTone(delta)}">${
                  delta === null ? '—' : esc(pts(delta))}</td>
              <td class="dg-legs-num ${tone(leg.pnl)}">${esc(pts(leg.pnl))}</td>
              <td class="dg-legs-num ${tone(leg.pnl_rupees)}">${esc(rs(leg.pnl_rupees))}</td>
            </tr>`;
        }).join('');

        // Every order is ₹1,000 — entry, exit, and both legs of every roll — so
        // the foot reconciles leg P&L → gross → the net figure the parent row
        // shows, which is the sum a reader opens this to check. The labels sit
        // in the badge column, hard against their own numbers, rather than
        // stranded at the far left behind a wide colspan.
        const orders = t.orders || t.legs.length * 2;
        const gross  = Number(t.gross_pnl_rupees ?? 0);
        const net    = Number(t.pnl_rupees ?? 0);
        const chain  = t.legs.map(l => esc(l.contract))
                             .join('<span class="dg-legs-arrow">→</span>');

        return `<div class="dg-legs-wrap">
            <div class="dg-legs-hdr">
              <span class="dg-legs-chain">${chain}</span>
              <span class="dg-legs-meta">${t.rolls} roll${t.rolls === 1 ? '' : 's'}
                · qty ${(Number(t.qty) || 0).toLocaleString('en-IN')}
                · ${orders} orders × ₹${EMA_BROKERAGE_PER_ORDER.toLocaleString('en-IN')}</span>
            </div>
            <table class="dg-legs">
              <thead><tr>
                <th>Contract</th><th>Held</th>
                <th class="dg-legs-num">In</th><th class="dg-legs-num">Out</th>
                <th class="dg-legs-why">Closed</th>
                <th class="dg-legs-num" title="What the roll cost: booked out of the near contract and back into the far one at that session's prices">Roll</th>
                <th class="dg-legs-num">Pts</th><th class="dg-legs-num">P&amp;L</th>
              </tr></thead>
              <tbody>${rows}</tbody>
              <tfoot>
                <tr class="dg-legs-total">
                  <td colspan="4"></td>
                  <td class="dg-legs-why">Total</td>
                  <td class="dg-legs-num ${rollTone(rollTotal)}">${esc(pts(rollTotal))}</td>
                  <td class="dg-legs-num ${tone(t.pnl)}">${esc(pts(t.pnl))}</td>
                  <td class="dg-legs-num ${tone(gross)}">${esc(rs(gross))}</td>
                </tr>
                <tr class="dg-legs-net">
                  <td colspan="7">less ₹${Math.round(t.brokerage || 0).toLocaleString('en-IN')} brokerage</td>
                  <td class="dg-legs-num ${tone(net)}">${esc(rs(net))}</td>
                </tr>
              </tfoot>
            </table>
        </div>`;
    }

    function renderTable() {
        if (!lastData || !lastData.trades) return;
        if (lastData.is_swing_momentum) { _renderSmTable(lastData.trades); return; }
        if (lastData.is_straddle) {
            DataGrid.mountSortable('tradesGrid', {
                rows: lastData.os_rows || [], columns: _osTradeCols(),
                empty: 'No entry days in this range', defaultSort: { key: 'date', dir: 'desc' },
            });
            return;
        }

        const multi = !!lastData.is_multi_symbol;
        const futures = !!(lastData.summary && lastData.summary.futures_priced);
        let columns = multi ? MULTI_SYMBOL_TRADES_COLS : TRADES_COLS;
        // The multi-symbol column set already carries qty/brokerage/₹ P&L, so
        // it only needs the contract pair spliced in ahead of them.
        if (multi && lastData.summary && lastData.summary.timeframe && lastData.summary.pnl_basis === 'option') {
            // 3 SuperTrend intraday: the index columns renamed, the option leg after them, then
            // Quantity, Premium Paid, Brokerage, ₹ P&L.
            const idx = c => (c.key === 'entry_price' ? { ...c, label: 'Index Entry' }
                : c.key === 'exit_price' ? { ...c, label: 'Index Exit' } : c);
            columns = [...columns.slice(0, -4).map(idx), ...TST_OPTION_COLS,
                       columns[columns.length - 4],
                       { ...columns[columns.length - 3], label: 'Premium Paid (₹)' },
                       ...columns.slice(-2)];
        } else if (multi && lastData.summary && lastData.summary.pnl_basis === 'stock_option'
                   && strategySelect && strategySelect.value === 'index_contrib') {
            columns = ICT_OPTION_COLS;
        } else if (multi && lastData.summary && lastData.summary.pnl_basis === 'stock_option'
                   && strategySelect && strategySelect.value === 'range_break_ha') {
            columns = HRB_OPTION_COLS;
        } else if (multi && lastData.summary && lastData.summary.pnl_basis === 'stock_option'
                   && strategySelect && strategySelect.value === 'one_min_scalp') {
            columns = MSC_OPTION_COLS;
        } else if (multi && lastData.summary && lastData.summary.pnl_basis === 'stock_option'
                   && strategySelect && strategySelect.value === 'rsi_vwap') {
            columns = RV_OPTION_COLS;
        } else if (multi && lastData.summary && lastData.summary.pnl_basis === 'stock_option'
                   && strategySelect && strategySelect.value === 'btst_momentum') {
            columns = BM_OPTION_COLS;
        } else if (multi && lastData.summary && lastData.summary.pnl_basis === 'stock_option') {
            // Option legs go in ahead of Quantity; "SL Risk" on a bought
            // option is the premium paid, so it is relabelled.
            columns = [...columns.slice(0, -4), ...WCB_OPTION_COLS,
                       columns[columns.length - 4],
                       { ...columns[columns.length - 3], label: 'Premium Paid (₹)' },
                       ...columns.slice(-2)];
        } else if (futures) {
            columns = multi
                ? [...columns.slice(0, -4), EMA_FUTURES_COLS[0], EMA_FUTURES_COLS[1], ...columns.slice(-4)]
                : [...columns, ...EMA_FUTURES_COLS];
        } else if (!multi && lastData.summary && lastData.summary.pnl_basis === 'option_premium') {
            // Option-native run — its own column set entirely, not a splice.
            columns = OB_TRADES_COLS;
        } else if (!multi && lastData.summary && lastData.summary.pnl_basis === 'option') {
            // Leg / premiums / index P&L go in front of the P&L column, which
            // stays last and is now the premium's.
            const pnlCol = columns[columns.length - 1];
            // A 30-second run reads both premiums at the SECOND the index
            // crossed the level (option_bars '1s'): show that time, as live
            // does (09:16:16 rather than the 09:16:00 bar it fell in).
            const atSecond = (key, secKey) => col => col.key !== key ? col : {
                ...col,
                format: (v, t) => (t.option_bars === '1s' && t[secKey] && v)
                    ? formatDate(`${String(v).slice(0, 10)}T${t[secKey]}`) : formatDate(v) };
            columns = columns.map(atSecond('entry_time', 'option_entry_time'))
                             .map(atSecond('exit_time', 'option_exit_time'));
            columns = [columns[0], DAY_COL, ...columns.slice(1, -1), ...SC_OPTION_COLS,
                       { ...pnlCol, label: 'Opt P&L' },
                       ...(lastData.summary.server_rupees ? [
                           { key: 'lots', label: 'Lots', sortable: true },
                           { key: 'gross_pnl_rupees', label: 'Total P&L (₹)', sortable: true,
                             format: DataGrid.inr, tone: DataGrid.sign },
                           { key: 'brokerage', label: 'Brokerage (₹)', sortable: true,
                             format: DataGrid.inr },
                           { key: 'pnl_rupees', label: 'Net P&L (₹)', sortable: true, strong: true,
                             format: DataGrid.inr, tone: DataGrid.sign },
                           ...(lastData.summary.compounding ? [
                               { key: 'balance_after', label: 'Balance (₹)', sortable: true,
                                 format: DataGrid.inr }] : []),
                       ] : [])];
        }
        DataGrid.mountSortable('tradesGrid', {
            rows: lastData.trades,
            columns,
            empty: 'No trades generated',
            defaultSort: multi ? { key: 'symbol', dir: 'asc' } : { key: 'exit_time', dir: 'desc' },
            // Only rolled trades get one; a single-contract trade's row
            // already tells the whole story.
            detail: futures ? _emaLegsDetail : undefined,
        });
    }

    function formatDate(dateStr) {
        if (!dateStr) return '--';
        const d = new Date(dateStr);
        return d.toLocaleString();
    }

    // ── Expand / collapse ────────────────────────────────────────────
    // Any element carrying [data-collapse="<selector>"] becomes a clickable
    // header that toggles the matching element (searched inside its parent,
    // then document-wide). A ▾/▸ chevron reflects state. Idempotent — safe to
    // call repeatedly, including on dynamically-rendered content.
    function initCollapsibles(root) {
        (root || document).querySelectorAll('[data-collapse]').forEach(h => {
            if (h._collapseWired) return;
            h._collapseWired = true;
            h.classList.add('collapsible-h');
            // Resolve the target once (searched inside the parent, then
            // document-wide). Persisted elements keep this reference valid.
            const sel = h.dataset.collapse;
            const target = (h.parentElement && h.parentElement.querySelector(sel))
                         || document.querySelector(sel);
            const chev = document.createElement('span');
            chev.className = 'collapse-chev';
            // Chevron reflects the *initial* state, so a section that starts
            // collapsed (has .collapsed-hide in markup) shows ▸.
            chev.textContent = (target && target.classList.contains('collapsed-hide')) ? '▸' : '▾';
            // Nest the chevron inside the heading (or the header itself when
            // there's no heading) so it stays beside the title instead of being
            // pushed apart by a space-between header layout.
            const anchor = h.querySelector('h2, h3, h4, h5') || h;
            anchor.insertBefore(chev, anchor.firstChild);
            h.addEventListener('click', (e) => {
                // Ignore clicks on interactive controls living in the header.
                if (e.target.closest('button, a, input, select')) return;
                if (!target) return;
                const collapsed = target.classList.toggle('collapsed-hide');
                chev.textContent = collapsed ? '▸' : '▾';
            });
        });
    }
    initCollapsibles();

    // Programmatically collapse/expand a [data-collapse] header, keeping its
    // chevron in sync with the toggle handler wired in initCollapsibles().
    function setCollapsed(header, collapse) {
        if (!header) return;
        const sel = header.dataset.collapse;
        const target = (header.parentElement && header.parentElement.querySelector(sel))
                     || document.querySelector(sel);
        if (!target) return;
        target.classList.toggle('collapsed-hide', collapse);
        const chev = header.querySelector('.collapse-chev');
        if (chev) chev.textContent = collapse ? '▸' : '▾';
    }

    // ── Shared per-timeframe optimiser grid ────────────────────────────
    // The Candle Breakout optimisers each produce a best-combos grid
    // per timeframe, with the same shape: an old-style column list of
    // {label, key, fmt(r)}, a "Use this row" button, and the best row
    // highlighted while sorted by ₹ P&L descending (the default). This is
    // that grid, built once from DataGrid.mountSortable, so both call it
    // instead of carrying their own copy of the sort/highlight/click-wiring.
    //
    // `legacyCols`: the existing SC_OPT_COLS shape — kept as-is
    // rather than rewritten as DataGrid columns, since each cell's fmt(r)
    // already reads whatever fields (including derived ₹ ones) it needs.
    // `spec`: { idPrefix, derivedSort: {key: row=>comparable},
    //           applyFn(row), stateStore } — stateStore is the caller's own
    //           `_scOptGroupsByTf`-shaped object, kept alive so any other code
    //           reading it afterwards (there is none today, but the shape
    //           mirrors the pre-DataGrid version) still finds `.displayed`.
    function _mapLegacyOptColumns(legacyCols, spec) {
        return legacyCols.map((c, idx) => {
            if (c.label === '#') {
                return { label: '#', render: (_, r, i) => spec.ownIndex ? c.fmt(r, i) : i + 1 };
            }
            if (c.label === '') {
                // The "Use this row" button. `i` is this row's position in the
                // CURRENTLY DISPLAYED (sorted) order, which is exactly what the
                // container's onSorted keeps in stateStore[tf].displayed — so
                // the click handler can look the row back up by that same index.
                return { label: '', cellClass: 'opt-td-use',
                    render: (_, r, i) => `<button class="btn-opt-use" data-idx="${i}">Use</button>`
                        + (spec.withDefault ? ` <button class="btn-opt-def" data-idx="${i}" title="Make this row the default settings for this symbol">Default</button>` : '') };
            }
            const col = { key: c.key, label: c.label, sortable: !!c.key,
                render: (_, r) => c.fmt(r) };
            if (spec.derivedSort && spec.derivedSort[c.key]) col.sortValue = spec.derivedSort[c.key];
            else if (c.sortValue) col.sortValue = c.sortValue;
            if (c.thTitle) col.thTitle = c.thTitle;
            return col;
        });
    }

    function _renderOptTfGrids(container, groups, legacyCols, spec) {
        Object.keys(spec.stateStore).forEach(k => delete spec.stateStore[k]);
        if (!container) return;

        container.innerHTML = groups.map((g, gi) => `
            <div class="opt-tf-block">
                <div class="opt-tf-title" data-collapse=".opt-table-wrap">${g.tf_label}
                    <span>best ${g.count ?? (g.results || []).length} of ${g.total}${g.from ? ` · sessions ${g.from} → ${g.to}` : ''}</span>
                </div>
                <div class="opt-table-wrap collapsed-hide">
                    ${g.note ? `<div class="opt-tf-note" style="font-size:12px;color:var(--text-secondary,#64748b);padding:6px 10px;">${String(g.note).replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]))}</div>` : ''}
                    <div id="${spec.idPrefix}-${gi}"></div>
                </div>
            </div>`).join('') || '<div class="opt-tf-title">No timeframe produced enough trades.</div>';

        const columns = _mapLegacyOptColumns(legacyCols, spec);

        groups.forEach((g, gi) => {
            const grid = document.getElementById(`${spec.idPrefix}-${gi}`);
            if (!grid) return;
            const tfState = { displayed: (g.results || []).slice(), sortState: null, gridEl: grid };
            spec.stateStore[g.tf_label] = tfState;

            DataGrid.mountSortable(grid, {
                rows: g.results || [],
                columns,
                empty: 'No combos passed the filter.',
                defaultSort: { key: spec.defaultSortKey || 'net_pnl_inr', dir: 'desc' },
                // Highlight the leading row only while it's genuinely the
                // ₹-P&L leader — i.e. still sorted net_pnl_inr desc, matching
                // the pre-DataGrid `highlightBest` behaviour. A ★ Default row
                // (the page's own settings, Hull Suite) is marked as on the single grid.
                rowClass: (row, i) => {
                    const st = tfState.sortState;
                    const isLeader = st && st.key === (spec.defaultSortKey || 'net_pnl_inr') && st.dir === 'desc';
                    return [(i === 0 && isLeader) ? 'opt-best' : '', row && row._current ? 'opt-default' : ''].join(' ').trim();
                },
                onSorted: (rows, sortState) => {
                    tfState.displayed = rows;
                    tfState.sortState = sortState;
                },
            });

            // "Use" buttons: one delegated listener per grid, survives re-render.
            // Must look `tfState` up fresh via spec.stateStore[g.tf_label] on
            // every click rather than close over this call's `tfState` — a
            // later re-render (e.g. re-running "Find Best Params") replaces
            // spec.stateStore[g.tf_label] with a brand-new object (line above),
            // and this listener is only wired once, so a captured `tfState`
            // would go stale and "Use" would apply rows from the previous run.
            if (!grid.dataset.optUseWired) {
                grid.dataset.optUseWired = '1';
                const tfLabel = g.tf_label;
                grid.addEventListener('click', (e) => {
                    const btn = e.target.closest('.btn-opt-use');
                    if (!btn) return;
                    const idx = parseInt(btn.dataset.idx, 10);
                    const current = spec.stateStore[tfLabel];
                    const row = current && current.displayed[idx];
                    if (row) spec.applyFn(row);
                });
            }
        });

        initCollapsibles(container);
    }

    // ── Single-grid Optimise (Swing Momentum, EMA Confluence) ─────────
    // A single (non-per-timeframe) sortable results grid. Same # /
    // best-row-highlight / Use-button shape as the
    // per-timeframe grids in _renderOptTfGrids, just without the grouping.
    function _mountSingleOptGrid(gridId, rows, legacyCols, defaultSortKey, applyFn, derivedSort, defaultFn) {
        const grid = document.getElementById(gridId);
        if (!grid) return;
        let columns = _mapLegacyOptColumns(legacyCols, { derivedSort: derivedSort || {}, withDefault: !!defaultFn })
            // SM has no live-algo concept here — drop the column rather
            // than render one that's permanently off.
            .filter(c => c.label !== 'Live');
        // The Best Params boards honour the ☰ Columns chooser; '#' and the Use/Default
        // column are never hideable. Re-mounting keeps the sort (DataGrid holds it per element).
        if (grid.closest('#stBbRsiOptimisePanel')) {
            grid._colLabels = columns.map(c => c.label).filter(_optColHideable);
            grid._remount = () => _mountSingleOptGrid(gridId, rows, legacyCols, defaultSortKey, applyFn, derivedSort, defaultFn);
            const hidden = _optHiddenCols();
            columns = columns.filter(c => !(_optColHideable(c.label) && hidden.has(c.label)));
        }
        // `_displayed` lives on the grid element itself, not a closure-local
        // var — the "Use" click listener below is wired only once (guarded by
        // optUseWired) and survives every later re-render (e.g. re-running
        // "Find Best Params"), so it must always read whatever the CURRENT
        // render's rows are rather than closing over the first render's array.
        grid._displayed = rows.slice();
        grid._defaultFn = defaultFn;
        grid._applyFn = applyFn;            // read by the once-wired click listener below, so a later board (another strategy) applies with ITS function
        let sortState = null;
        DataGrid.mountSortable(grid, {
            rows, columns, empty: 'No combos passed the filter.',
            defaultSort: { key: defaultSortKey, dir: 'desc' },
            rowClass: (row, i) => {
                const isLeader = sortState && sortState.key === defaultSortKey && sortState.dir === 'desc';
                return [(i === 0 && isLeader) ? 'opt-best' : '', row && row._current ? 'opt-default' : ''].join(' ').trim();
            },
            onSorted: (r, st) => { grid._displayed = r; sortState = st; },
        });
        if (!grid.dataset.optUseWired) {
            grid.dataset.optUseWired = '1';
            grid.addEventListener('click', (e) => {
                const defBtn = e.target.closest('.btn-opt-def');
                if (defBtn) {
                    const dr = grid._displayed[parseInt(defBtn.dataset.idx, 10)];
                    if (dr && grid._defaultFn) grid._defaultFn(dr);
                    return;
                }
                const btn = e.target.closest('.btn-opt-use');
                if (!btn) return;
                const row = grid._displayed[parseInt(btn.dataset.idx, 10)];
                if (row && grid._applyFn) grid._applyFn(row);
            });
        }
    }

    // ── EMA Confluence Breakout Optimise (Find Best Params) ─────────────────
    // Only two real free params — Direction and Target % — so a single flat
    // grid (no per-timeframe grouping) sweeping both, same shape as SM's.
    // The sweep is ranked on NET ₹ now — futures fills, carry-forward rolls and
    // ₹1,000 per order — so the money columns are the ones that decide, and
    // Win% is the net-of-cost one (a combo that wins on points and loses on
    // brokerage is not a winner). Points stay visible beside them.
    const _emaRs = v => `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(v >= 0 ? '+' : '') + '₹' + Math.round(v || 0).toLocaleString('en-IN')}</span>`;
    const EMA_OPT_COLS = [
        { label: '#',             key: null,            fmt: (r, i) => i + 1 },
        { label: 'Direction',     key: 'direction',      fmt: r => r.direction === 'both' ? 'Buy & Sell' : (r.direction === 'long' ? 'Buy only' : 'Sell only') },
        { label: 'Target %',      key: 'target_pct',     fmt: r => `${r.target_pct}%` },
        { label: 'Trades',        key: 'total_trades',   fmt: r => r.total_trades },
        { label: 'Win%',          key: 'win_rate',       fmt: r => `${r.win_rate != null ? r.win_rate.toFixed(0) : '0'}%` },
        { label: 'Net P&L (₹)',   key: 'total_pnl_rupees', fmt: r => r.total_pnl_rupees != null ? _emaRs(r.total_pnl_rupees) : '—' },
        { label: 'Brokerage (₹)', key: 'total_brokerage',  fmt: r => r.total_brokerage != null ? `<span class="pnl-negative">-₹${Math.round(r.total_brokerage).toLocaleString('en-IN')}</span>` : '—' },
        { label: 'Rolls',         key: 'rolls',          fmt: r => r.rolls != null ? r.rolls : '—' },
        { label: 'Net P&L (pts)', key: 'total_pnl',      fmt: r => `<span class="${r.total_pnl >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(r.total_pnl >= 0 ? '+' : '') + r.total_pnl.toFixed(1)} pts</span>` },
        { label: 'Prof. Factor',  key: 'profit_factor',  fmt: r => (r.profit_factor || 0).toFixed(2) },
        { label: 'Max DD (₹)',    key: 'max_drawdown_rupees', fmt: r => r.max_drawdown_rupees != null ? `<span class="pnl-negative">-₹${Math.round(Math.abs(r.max_drawdown_rupees)).toLocaleString('en-IN')}</span>` : _ddRsCell(r.max_drawdown, Math.max(1, parseInt(document.getElementById('emaLots')?.value || 1)), Math.max(1, parseFloat(document.getElementById('emaLotValue')?.value || 65))) },
        { label: '',              key: null,            fmt: () => '' },
    ];

    function applyEmaOptResult(r) {
        const direction = document.getElementById('emaDirection');
        const target    = document.getElementById('emaTargetPct');
        if (direction) direction.value = r.direction;
        if (target)    target.value    = r.target_pct;
        if (window.showNotification) {
            window.showNotification(
                `Applied: ${direction ? direction.options[direction.selectedIndex].text : r.direction}  ·  Target ${r.target_pct}%  ·  Win% ${((r.wins / r.total_trades) * 100).toFixed(0)}%`, 'success'
            );
        }
    }

    function renderEmaOptResults(data) {
        const panel     = document.getElementById('emaOptimisePanel');
        const metaEl    = document.getElementById('emaOptMeta');
        const recalcBtn = document.getElementById('emaRecalcOptBtn');

        if (metaEl) {
            let meta = `${data.total_combos_tested} combos · ${data.symbol}`;
            if (data.futures_priced) {
                meta += ` · futures, ${data.lots || 1} lot × ${data.lot_size || 1}`
                      + ` · ₹${(data.brokerage_per_order || 1000).toLocaleString('en-IN')}/order`;
            }
            if (data.from_cache && data.cached_at) meta += ` · cached ${data.cached_at}`;
            metaEl.textContent = meta;
        }

        _mountSingleOptGrid('emaOptGrid', data.results || [],
            EMA_OPT_COLS,
            data.futures_priced ? 'total_pnl_rupees' : 'total_pnl',
            applyEmaOptResult, {});

        if (panel)     panel.style.display     = '';
        if (recalcBtn) recalcBtn.style.display = '';
        if (data.best) applyEmaOptResult(data.best);
    }

    async function runEmaOptimise(recalculate) {
        const symbol = symbolSearch.value.trim().toUpperCase();
        if (!symbol) { window.showNotification('Please select a symbol', 'warning'); return; }
        if (symbol === ALL_STOCKS) {
            // The sweep ranks one symbol's Direction/Target combos; across the
            // universe each stock already carries its own best-known combo.
            window.showNotification('Find Best Params runs on a single symbol — pick one instead of All Stocks.', 'warning');
            return;
        }

        const panel     = document.getElementById('emaOptimisePanel');
        const recalcBtn = document.getElementById('emaRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        _showOptLoader('Finding best params…', 'Sweeping direction / target combos…');

        try {
            const resp = await fetch('/api/backtest/ema-pullback/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    symbol,
                    start_date: document.getElementById('startDate').value,
                    end_date:   document.getElementById('endDate').value,
                    recalculate,
                    // The gate rejects more setups the smaller the target, so
                    // the sweep has to score under the same rule as the run.
                    require_rr: document.getElementById('emaRequireRR')?.checked ?? false,
                    // …and it ranks on ₹, so it has to be sized like the run too.
                    lots: Math.max(1, parseInt(document.getElementById('emaLots')?.value || 1)),
                })
            });
            const data = await resp.json();
            if (!data.success) { window.showNotification(data.error || 'Optimisation failed', 'error'); return; }
            renderEmaOptResults(data);
        } catch (err) {
            console.error('EMA Confluence Breakout optimise error:', err);
            window.showNotification('Optimisation request failed', 'error');
        } finally {
            if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
            _hideOptLoader();
        }
    }

    const emaRecalcBtn = document.getElementById('emaRecalcOptBtn');
    if (emaRecalcBtn) emaRecalcBtn.addEventListener('click', () => runEmaOptimise(true));

    // ── Candle Breakout Optimise (Find Best Params) — one grid per timeframe ───
    // Position sizing for the 2nd-Candle grid's ₹ columns, from its lot inputs
    // (defaults: 1 lot × 65 ₹/pt — the NIFTY value, same as the result cards).
    function _scOptMoney() {
        const lots     = Math.max(1, parseInt(document.getElementById('scLots')?.value    || 1));
        const lotValue = Math.max(1, parseFloat(document.getElementById('scLotValue')?.value || 65));
        return { lots, lotValue };
    }
    function _scOptBrokerage(r, lots) { return calcBrokeragePerTrade(lots) * (r.total_trades || 0); }
    function _scOptNetRs(r, lots, lotValue) { return (r.total_pnl || 0) * lotValue * lots - _scOptBrokerage(r, lots); }

    // Column spec for the per-timeframe grids (one per timeframe, with the
    // 2nd-candle params). `key` (when set) is the field the column sorts on.
    const SC_OPT_COLS = [
        { label: '#',             key: null,            fmt: (r, i) => i + 1 },
        { label: 'Candle',        key: 'candle_index',  fmt: r => r.candle_index },
        { label: 'Dir',           key: 'direction',     fmt: r => `<span style="white-space:nowrap">${r.direction}</span>` },
        { label: 'SL:Target',     key: 'rr_ratio',      fmt: r => `1:${r.rr_ratio}` },
        { label: 'Trades',        key: 'total_trades',  fmt: r => r.total_trades },
        { label: 'Win%',          key: 'win_rate',      fmt: r => `${r.total_trades > 0 ? ((r.wins / r.total_trades) * 100).toFixed(0) : '0'}%` },
        { label: 'Net P&L (pts)', key: 'total_pnl',     fmt: r => `<span class="${r.total_pnl >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(r.total_pnl >= 0 ? '+' : '') + r.total_pnl.toFixed(1)} pts</span>` },
        { label: 'Net P&L (₹)',   key: 'net_pnl_inr',   fmt: r => { const { lots, lotValue } = _scOptMoney(); const v = _scOptNetRs(r, lots, lotValue); return `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(v >= 0 ? '+' : '') + '₹' + Math.round(v).toLocaleString('en-IN')}</span>`; } },
        { label: 'Brokerage (₹)', key: 'brokerage_inr', fmt: r => { const { lots } = _scOptMoney(); const b = _scOptBrokerage(r, lots); return `<span class="pnl-negative">-₹${Math.round(b).toLocaleString('en-IN')}</span>`; } },
        { label: 'Prof. Factor',  key: 'profit_factor', fmt: r => (r.profit_factor || 0).toFixed(2) },
        { label: 'Max DD (₹)',    key: 'max_drawdown',  fmt: r => { const { lots, lotValue } = _scOptMoney(); return _ddRsCell(r.max_drawdown, lots, lotValue); } },
        _CAP_COL(r => { const { lots, lotValue } = _scOptMoney(); return _capNeed(r, lotValue, lots, (r.max_drawdown || 0) * lotValue * lots); }, 'Needs an OPT P&L board: press Recalculate'),
        { label: '',              key: null,            fmt: () => '' },   // Use button
    ];

    // Every board shows BOTH bases side by side: index points and the option
    // leg's premium points (the engine's Black-Scholes model — USE a row and
    // BACKTEST with OPT P&L ticked to read the real option candles). The basis
    // the board was ranked on owns the `net_pnl_inr` key, so its ₹ column is
    // the default sort.
    function _scPtsCell(v) {
        if (v == null) return '—';
        return `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(v >= 0 ? '+' : '') + v.toFixed(1)} pts</span>`;
    }
    function _scInrCell(v) {
        if (v == null) return '—';
        return `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(v >= 0 ? '+' : '') + '₹' + Math.round(v).toLocaleString('en-IN')}</span>`;
    }
    function _scNetOf(r, field) {
        const pts = field === 'total_pnl' ? r.total_pnl : r[field];
        if (pts == null) return null;
        const { lots, lotValue } = _scOptMoney();
        return pts * lotValue * lots - _scOptBrokerage(r, lots);
    }
    function _scOptCols(isOpt) {
        const idxPts = r => r.index_pnl != null ? r.index_pnl : (isOpt ? null : r.total_pnl);
        const optPts = r => r.option_pnl != null ? r.option_pnl : (isOpt ? r.total_pnl : null);
        // On an OPT P&L board the order is the option, so the brokerage is the
        // option's: the index ₹ there is its points × ₹/pt × lots, BEFORE
        // brokerage. Until 2026-11-14 it had the option's brokerage taken off
        // too, and a row with +2,609.8 index pts read −₹60,359 beside the
        // option's +₹62,154 (2,233 trades × ₹103) — the minus came from the
        // costs, not the index. On an index board the index ₹ stays net: it is
        // that board's own ranking.
        const idxNet = r => {
            const v = idxPts(r);
            if (v == null) return null;
            if (!isOpt) return _scNetOf({ ...r, x: v }, 'x');
            const { lots, lotValue } = _scOptMoney();
            return v * lotValue * lots;
        };
        const optNet = r => { const v = optPts(r); return v == null ? null : _scNetOf({ ...r, x: v }, 'x'); };
        const pnlCols = [
            { label: 'Index P&L (pts)', key: 'index_pnl',  fmt: r => _scPtsCell(idxPts(r)) },
            { label: isOpt ? 'Index P&L (₹, gross)' : 'Index P&L (₹, net)',
              key: isOpt ? 'index_net_inr' : 'net_pnl_inr', fmt: r => _scInrCell(idxNet(r)) },
            { label: 'Opt P&L (pts)',   key: 'option_pnl', fmt: r => _scPtsCell(optPts(r)) },
            { label: 'Opt P&L (₹, net)', key: isOpt ? 'net_pnl_inr' : 'option_net_inr', fmt: r => _scInrCell(optNet(r)) },
        ];
        const derived = {
            index_pnl:      r => idxPts(r) ?? -Infinity,
            option_pnl:     r => optPts(r) ?? -Infinity,
            index_net_inr:  r => idxNet(r) ?? -Infinity,
            option_net_inr: r => optNet(r) ?? -Infinity,
            net_pnl_inr:    r => (isOpt ? optNet(r) : idxNet(r)) ?? -Infinity,
        };
        const cols = [];
        SC_OPT_COLS.forEach(c => {
            if (c.key === 'total_pnl') cols.push(...pnlCols);
            else if (c.key !== 'net_pnl_inr') cols.push(c);
        });
        return { cols, derived };
    }

    let _scOptGroupsByTf = {};

    function renderScOptResults(data) {
        const panel     = document.getElementById('secondCandleOptimisePanel');
        const container = document.getElementById('scOptGrids');
        const metaEl    = document.getElementById('scOptMeta');
        const recalcBtn = document.getElementById('scRecalcOptBtn');

        // The board's own basis (an older cached board has none: the checkbox it was asked with)
        const isOpt = data.pnl_basis ? data.pnl_basis !== 'index' : _scOptionBasis();

        if (metaEl) {
            let meta = `${data.total_combos_tested} combos · ${data.symbol} · ${data.interval}`;
            meta += data.pnl_basis === 'option'
                ? ' · ranked on option P&L · every row booked on REAL option candles, as BACKTEST books it (the model only shortlists)'
                : ` · ranked on ${isOpt ? 'option' : 'index'} P&L · option premiums modelled (Black-Scholes) — USE a row, tick OPT P&L and BACKTEST for real option candles`;
            if (data.from_cache && data.cached_at) meta += ` · cached ${data.cached_at}`;
            metaEl.textContent = meta;
        }

        const { cols: scCols, derived: scDerived } = _scOptCols(isOpt);
        _renderOptTfGrids(container, data.timeframes || [], scCols, {
            idPrefix: 'scOptGrid',
            applyFn: applyScOptResult,
            stateStore: _scOptGroupsByTf,
            derivedSort: {
                win_rate: r => r.total_trades ? r.wins / r.total_trades : 0,
                brokerage_inr: r => { const { lots } = _scOptMoney(); return _scOptBrokerage(r, lots); },
                ...scDerived,
            },
        });

        if (panel)     panel.style.display     = '';
        if (recalcBtn) recalcBtn.style.display = '';
        if (data.best) applyScOptResult(data.best);
        // The 🧩 Combined popup (backtest_combined.js) offers these rows as its chips.
        window.BtScBoard = { data, isOpt, exit: document.getElementById('scExitTime')?.value || '15:25',
                             start: document.getElementById('startDate')?.value, end: document.getElementById('endDate')?.value };
        document.dispatchEvent(new CustomEvent('bt-sc-board'));
    }

    // Abort any running 2nd-Candle optimise (pending request + polling loop).
    function cancelScOptimise() {
        _scOptRun += 1;
        if (_scOptAbort) {
            try { _scOptAbort.abort(); } catch (e) { /* noop */ }
            _scOptAbort = null;
        }
        _hideOptLoader();
    }

    async function runScOptimise(recalculate) {
        const symbol = symbolSearch.value.trim().toUpperCase();
        if (!symbol) { window.showNotification('Please select a symbol', 'warning'); return; }

        const panel     = document.getElementById('secondCandleOptimisePanel');
        const recalcBtn = document.getElementById('scRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';

        cancelScOptimise();
        const myRun      = _scOptRun;
        const controller = new AbortController();
        _scOptAbort      = controller;
        _showOptLoader('Finding best params…', 'Sweeping candle / R:R combos across timeframes…');

        const exitTime = (document.getElementById('scExitTime')?.value || '15:25').split(':');
        try {
            const resp = await fetch('/api/backtest/second-candle/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal: controller.signal,
                body: JSON.stringify({
                    symbol,
                    start_date:  document.getElementById('startDate').value,
                    end_date:    document.getElementById('endDate').value,
                    exit_hour:   parseInt(exitTime[0] || 15),
                    exit_minute: parseInt(exitTime[1] || 25),
                    recalculate: recalculate,
                    option_pnl:  _scOptionBasis(),
                })
            });
            const data = await resp.json();
            if (myRun !== _scOptRun) return; // superseded
            if (!data.success) {
                window.showNotification(data.error || 'Optimisation failed', 'error');
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                _hideOptLoader();
                return;
            }
            if (data.from_cache) {
                _scOptAbort = null;
                _hideOptLoader();
                renderScOptResults(data);
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                return;
            }
            _pollScOptimise(data.task_id, activeBtn, origText, Date.now(), myRun);
        } catch (err) {
            if (err && err.name === 'AbortError') return;
            console.error('2nd Candle optimise error:', err);
            window.showNotification('Optimisation request failed', 'error');
            if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
            _hideOptLoader();
        }
    }

    function _pollScOptimise(taskId, activeBtn, origText, startMs, myRun) {
        // The 30s board on OPT P&L prices real option candles — minutes when
        // they are not on disk yet. The server keeps one run per board, so a
        // page that gives up and asks again rejoins it rather than restarting.
        const MAX_WAIT_MS = 30 * 60 * 1000;
        let stage = '';
        function tick() {
            if (myRun !== _scOptRun) return;
            const elapsed = Math.round((Date.now() - startMs) / 1000);
            if (activeBtn) activeBtn.textContent = (recalculate ? '' : '⏳ ') + `${elapsed}s…`;
            _showOptLoader('Finding best params…', stage ? `${stage} · ${elapsed}s elapsed` : `${elapsed}s elapsed`);
            if (Date.now() - startMs > MAX_WAIT_MS) {
                window.showNotification('Still running on the server — click Find Best Params again to rejoin it', 'error');
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                _hideOptLoader();
                return;
            }
            fetch(`/api/backtest/second-candle/optimise/status/${taskId}`)
                .then(r => r.json())
                .then(data => {
                    if (myRun !== _scOptRun) return;
                    if (data.status === 'running') { stage = data.stage || ''; setTimeout(tick, 2000); return; }
                    _scOptAbort = null;
                    if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                    _hideOptLoader();
                    if (!data.success || data.status === 'error') {
                        window.showNotification(data.error || 'Optimisation failed', 'error');
                        return;
                    }
                    renderScOptResults(data);
                })
                .catch(err => {
                    if (myRun !== _scOptRun) return;
                    console.error('2nd Candle poll error:', err);
                    setTimeout(tick, 3000);
                });
        }
        setTimeout(tick, 2000);
    }

    function applyScOptResult(r) {
        const ci  = document.getElementById('scCandleIndex');
        const rr  = document.getElementById('scRrRatio');
        const dir = document.getElementById('scDirection');
        const intervalSel = document.getElementById('interval');
        if (ci) ci.value = r.candle_index;
        if (rr) rr.value = r.rr_ratio;
        if (dir) dir.value = r.direction;
        // Winning timeframe → main interval dropdown, so a follow-up single
        // backtest reproduces the optimised run.
        if (intervalSel && r.interval) intervalSel.value = r.interval;
        if (window.showNotification) {
            const tfStr = r.tf_label ? `${r.tf_label} · ` : '';
            window.showNotification(
                `Applied: ${tfStr}Candle ${r.candle_index}  ·  1:${r.rr_ratio}  ·  ${r.direction}  ·  Win% ${((r.wins / r.total_trades) * 100).toFixed(0)}%`
                + (_scOptionBasis() ? '  ·  click BACKTEST to price every trade on the real option candles' : ''), 'success'
            );
        }
    }

    const scRecalcBtn = document.getElementById('scRecalcOptBtn');
    if (scRecalcBtn) scRecalcBtn.addEventListener('click', () => runScOptimise(true));

    // ── 30-Min Opening Fakeout Optimise ──────────────────────────────────
    // Sweeps Direction × SL/Target-Confirm × the 3 boolean pattern filters
    // (48 combos) across the full F&O stock universe — no per-symbol/
    // per-timeframe axis like 2nd-Candle, since this strategy always
    // scans every stock at a fixed 30-min-candle resolution. One flat
    // leaderboard, ranked by real ₹ Net P&L.
    const TMF_OPT_COLS = [
        { label: '#',              key: null,                  fmt: (r, i) => i + 1 },
        { label: 'Direction',      key: 'direction',           fmt: r => r.direction },
        { label: 'Entry Buffer',   key: 'use_entry_buffer',     fmt: r => r.use_entry_buffer ? 'On' : 'Off' },
        { label: 'Body Filter',    key: 'use_body_filter',      fmt: r => r.use_body_filter ? 'On' : 'Off' },
        { label: 'C2 Close',       key: 'use_c2_close_filter',  fmt: r => r.use_c2_close_filter ? 'On' : 'Off' },
        { label: 'Trades',         key: 'total_trades',         fmt: r => r.total_trades },
        { label: 'Win%',           key: 'win_rate',             fmt: r => `${r.win_rate ?? 0}%` },
        { label: 'Net P&L (₹)',    key: 'net_pnl_rupees',       fmt: r => `<span class="${r.net_pnl_rupees >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(r.net_pnl_rupees >= 0 ? '+' : '') + '₹' + Math.round(r.net_pnl_rupees).toLocaleString('en-IN')}</span>` },
        { label: 'Prof. Factor',   key: 'profit_factor_rupees', fmt: r => (r.profit_factor_rupees || 0).toFixed(2) },
        { label: 'Max DD (₹)',     key: 'max_drawdown_rupees',  fmt: r => `<span class="pnl-negative">₹${Math.round(r.max_drawdown_rupees || 0).toLocaleString('en-IN')}</span>` },
        _CAP_COL(r => _capNeed(r, 1, 1, r.max_drawdown_rupees), 'Press Recalculate'),
        { label: '',               key: null,                  fmt: () => '' },   // Use button
    ];

    function renderTmfOptResults(data) {
        const panel     = document.getElementById('thirtyMinFakeoutOptimisePanel');
        const metaEl    = document.getElementById('tmfOptMeta');
        const recalcBtn = document.getElementById('tmfRecalcOptBtn');

        if (metaEl) {
            let meta = `${data.total_combos_tested} combos · ${data.total} passed min-trades · ${data.symbols_used} stocks`;
            if (data.from_cache && data.cached_at) meta += ` · cached ${data.cached_at}`;
            metaEl.textContent = meta;
        }

        _mountSingleOptGrid('tmfOptGrid', data.results || [], TMF_OPT_COLS, 'net_pnl_rupees', applyTmfOptResult,
            { win_rate: r => r.total_trades ? r.wins / r.total_trades : 0 });

        if (panel)     panel.style.display     = '';
        if (recalcBtn) recalcBtn.style.display = '';
        if (data.best) applyTmfOptResult(data.best);
    }

    function cancelTmfOptimise() {
        _tmfOptRun += 1;
        if (_tmfOptAbort) {
            try { _tmfOptAbort.abort(); } catch (e) { /* noop */ }
            _tmfOptAbort = null;
        }
        _hideOptLoader();
    }

    // Progress card — shared by every "Find Best Params" sweep. Reuses the
    // #loading card (already sits right above #resultsArea in the DOM)
    // instead of cramming elapsed time/combo progress into the button text.
    // It is what a Recalculate run has for feedback at all: the Recalculate
    // buttons live INSIDE their results panel, which each run*Optimise()
    // hides while it works, so their own ⏳ label goes off-screen with it.
    // #resultsArea is deliberately left alone (not hidden) so a previous
    // run's stat cards stay visible with the loader stacked above them.
    function _showOptLoader(title, sub) {
        const loading    = document.getElementById('loading');
        const titleEl    = document.getElementById('btLoaderTitle');
        const subEl      = document.getElementById('btLoaderSub');
        const placeholder = document.getElementById('btRightPlaceholder');
        if (titleEl) titleEl.innerHTML = `${title}<span class="bt-dots"></span>`;
        if (subEl)   subEl.textContent = sub;
        if (loading) loading.style.display = 'flex';
        if (placeholder) placeholder.style.display = 'none';
        _optLoaderActive = true;
    }
    function _hideOptLoader() {
        // No-op unless an optimise run owns the card — a plain backtest drives
        // the same #loading element and must not have it pulled out from under
        // it by a cancel*Optimise() on some unrelated symbol/strategy change.
        if (!_optLoaderActive) return;
        _optLoaderActive = false;
        const loading = document.getElementById('loading');
        const titleEl = document.getElementById('btLoaderTitle');
        const subEl   = document.getElementById('btLoaderSub');
        if (loading) loading.style.display = 'none';
        // Restore the default text so a later plain "BACKTEST" run doesn't
        // show stale optimiser progress.
        if (titleEl) titleEl.innerHTML = 'Running backtest<span class="bt-dots"></span>';
        if (subEl)   subEl.textContent = 'Fetching candles & scanning signals';
    }

    async function runTmfOptimise(recalculate) {
        const panel     = document.getElementById('thirtyMinFakeoutOptimisePanel');
        const recalcBtn = document.getElementById('tmfRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        // Button just shows a simple, static loading state — the live
        // elapsed-time/progress count goes on the loader card instead.
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';

        cancelTmfOptimise();   // cancel any prior in-flight run (also clears its loader)
        _showOptLoader('Finding best params…', 'Fetching data for the full universe…');
        const myRun      = _tmfOptRun;
        const controller = new AbortController();
        _tmfOptAbort     = controller;

        const exitTime = (document.getElementById('tmfExitTime')?.value || '15:18').split(':');
        try {
            const resp = await fetch('/api/backtest/thirty-min-fakeout/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                signal: controller.signal,
                body: JSON.stringify({
                    symbol:             document.getElementById('tmfSymbol')?.value || '',
                    start_date:         document.getElementById('startDate').value,
                    end_date:           document.getElementById('endDate').value,
                    exit_hour:          parseInt(exitTime[0] || 15),
                    exit_minute:        parseInt(exitTime[1] || 18),
                    use_sl_risk_filter: document.getElementById('tmfUseSlRiskFilter')?.checked ?? true,
                    sl_risk_max:        parseFloat(document.getElementById('tmfSlRiskMax')?.value || '5000') || 5000,
                    recalculate,
                })
            });
            const data = await resp.json();
            if (myRun !== _tmfOptRun) return; // superseded
            if (!data.success) {
                window.showNotification(data.error || 'Optimisation failed', 'error');
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                _hideOptLoader();
                return;
            }
            if (data.from_cache) {
                _tmfOptAbort = null;
                _hideOptLoader();
                renderTmfOptResults(data);
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                return;
            }
            _pollTmfOptimise(data.task_id, activeBtn, origText, Date.now(), myRun);
        } catch (err) {
            if (err && err.name === 'AbortError') return;
            console.error('30-Min Fakeout optimise error:', err);
            window.showNotification('Optimisation request failed', 'error');
            if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
            _hideOptLoader();
        }
    }

    function _pollTmfOptimise(taskId, activeBtn, origText, startMs, myRun) {
        const MAX_WAIT_MS = 20 * 60 * 1000;   // full-universe x 48 combos — generous
        function tick() {
            if (myRun !== _tmfOptRun) return;
            const elapsed = Math.round((Date.now() - startMs) / 1000);
            if (Date.now() - startMs > MAX_WAIT_MS) {
                window.showNotification('Optimisation timed out — try a shorter date range', 'error');
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                _hideOptLoader();
                return;
            }
            fetch(`/api/backtest/thirty-min-fakeout/optimise/status/${taskId}`)
                .then(r => r.json())
                .then(data => {
                    if (myRun !== _tmfOptRun) return;
                    if (data.status === 'running') {
                        _showOptLoader('Finding best params…', `${elapsed}s elapsed · ${data.progress || 'starting…'}`);
                        setTimeout(tick, 2000);
                        return;
                    }
                    _tmfOptAbort = null;
                    if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                    _hideOptLoader();
                    if (!data.success || data.status === 'error') {
                        window.showNotification(data.error || 'Optimisation failed', 'error');
                        return;
                    }
                    renderTmfOptResults(data);
                })
                .catch(err => {
                    if (myRun !== _tmfOptRun) return;
                    console.error('30-Min Fakeout poll error:', err);
                    setTimeout(tick, 3000);
                });
        }
        setTimeout(tick, 2000);
    }

    // "Use" only populates the form fields with the row's combo — it never
    // triggers a backtest run itself. The user runs the backtest manually
    // once they're happy with the populated inputs.
    function applyTmfOptResult(r) {
        const dir = document.getElementById('tmfDirection');
        const entryBuf = document.getElementById('tmfUseEntryBuffer');
        const bodyFilt = document.getElementById('tmfUseBodyFilter');
        const c2Filt   = document.getElementById('tmfUseC2CloseFilter');
        if (dir) dir.value = r.direction;
        if (entryBuf) entryBuf.checked = !!r.use_entry_buffer;
        if (bodyFilt) bodyFilt.checked = !!r.use_body_filter;
        if (c2Filt) c2Filt.checked = !!r.use_c2_close_filter;
        if (window.showNotification) {
            window.showNotification(
                `Applied: ${r.direction}  ·  Win% ${r.win_rate}%  ·  Net ₹${Math.round(r.net_pnl_rupees).toLocaleString('en-IN')}`,
                'success'
            );
        }
    }

    const tmfRecalcBtn = document.getElementById('tmfRecalcOptBtn');
    if (tmfRecalcBtn) tmfRecalcBtn.addEventListener('click', () => runTmfOptimise(true));

    const optimiseBtn   = document.getElementById('runOptimiseBtn');
    if (optimiseBtn)  optimiseBtn.addEventListener('click', () => {
        const strat = strategySelect ? strategySelect.value : '';
        if (strat === 'swing_momentum') _runSmOptimise(false);
        else if (strat === 'second_candle') runScOptimise(false);
        else if (strat === 'option_breakout') runObOptimise(false);
        else if (strat === 'thirty_min_fakeout') runTmfOptimise(false);
        else if (strat === 'ema_pullback') runEmaOptimise(false);
        else if (strat === 'weekly_cpr_breakout') runWcbOptimise(false);
        else if (strat === 'triple_st') runTstOptimise(false);
        else if (strat === 'index_contrib') runIctOptimise();
        else if (strat === 'range_break_ha') runHrbOptimise();
        else if (strat === 'one_min_scalp') runMscOptimise();
        else if (strat === 'rsi_vwap') runRvOptimise();
        else if (strat === 'btst_momentum') runBmOptimise();
        else if (strat === 'cpr_stack') runCsOptimise();
        else if (strat === 'renko_supertrend') runRsOptimise();
        else if (strat === 'oi_momentum') runOmOptimise();
        else if (strat === 'atm_straddle') runOsOptimise(false);
        else if (strat === 'call_ratio') runCrOptimise(false);
        else if (strat === 'double_calendar') runDcOptimise(false);
        else if (strat === 'simpler_trader') runSbrOptimise(true);
        else if (strat === 'hilega_milega' || strat === 'ma_htf' || strat === 'hull_suite') runSbrOptimise(false, strat);
        else if (SIMPLE_STRATS.includes(strat)) runSbrOptimise(false, strat);
    });


    // ── Simple Trader — Find Best Params ────────────────────────────────
    let _sbrOptRun = 0;

    // Simple Trader board: the page's own filters stay as set; the numbers Quantman's
    // run picked by eye (RSI line, SuperTrend, BB, %R level, entry start) are swept.
    const SBR_SIMPLE_COLS = [
        { label: '#',          key: null,            fmt: (r, i) => r._current ? '★ Default' : i + 1 },
        { label: 'RSI >',      key: 'rsi_level',     fmt: r => r.rsi_level },
        { label: 'SuperTrend', key: 'st_mult',       fmt: r => `${r.st_period} / ${r.st_mult}` },
        { label: 'BB',         key: 'bb_mult',       fmt: r => `${r.bb_period} / ${r.bb_mult}` },
        { label: '%R >',       key: 'wr_level',      fmt: r => r.wr_level },
        { label: 'From',       key: 'entry_start',   fmt: r => r.entry_start },
        { label: 'Trades',     key: 'total_trades',  fmt: r => r.total_trades + (r.option ? ` <small>(option ${r.option.total_trades})</small>` : '') },
        { label: 'Win%',       key: 'win_rate',      fmt: r => `${(r.win_rate ?? 0).toFixed(0)}%` + (r.option ? ` <small>(option ${r.option.win_rate.toFixed(0)}%)</small>` : '') },
        { label: 'Total (pts)', key: 'total_pnl', fmt: r => `<span class="${r.total_pnl >= 0 ? 'pnl-positive' : 'pnl-negative'}">${r.total_pnl >= 0 ? '+' : ''}${(r.total_pnl ?? 0).toFixed(0)}</span>` },
        { label: 'Recent 30% (pts)', key: 'recent_pnl', fmt: r => `<span class="${r.recent_pnl >= 0 ? 'pnl-positive' : 'pnl-negative'}">${r.recent_pnl >= 0 ? '+' : ''}${(r.recent_pnl ?? 0).toFixed(0)}</span>` },
        { label: 'Prof. Factor', key: 'profit_factor', fmt: r => (r.profit_factor || 0).toFixed(2) + (r.option ? ` <b title="On the option with your SL / TSL — the figure the BACKTEST shows">(option ${r.option.profit_factor.toFixed(2)})</b>` : '') },
        { label: 'Index PF', key: 'index_pf', fmt: r => r.index_pf != null ? r.index_pf.toFixed(2) : '' },
        { label: 'Max DD (₹)', key: 'max_drawdown', fmt: r => { const { lots, lotValue } = _pcOptMoney(); return _ddRsCell(r.max_drawdown || 0, lots, lotValue); } },
        { label: '',           key: null,            fmt: () => '' },   // Use button
    ];

    // Strategy 1's swept knobs, in its board's column order (its payload carries no `swept`).
    const SBR_SIMPLE_SWEPT = ['rsi_level', 'st_period', 'st_mult', 'bb_period', 'bb_mult', 'wr_level', 'entry_start'];
    function applySbrSimpleResult(r) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        set('sbrRsi', r.rsi_level);
        set('sbrStLen', r.st_period);
        set('sbrStFactor', r.st_mult);
        set('sbrBbLen', r.bb_period);
        set('sbrBbMult', r.bb_mult);
        set('sbrWrLevel', r.wr_level);
        set('sbrEntryStart', r.entry_start);
        if (window.showNotification) window.showNotification(
            `Applied: RSI > ${r.rsi_level} · ST ${r.st_period}/${r.st_mult} · BB ${r.bb_period}/${r.bb_mult}`
            + ` · %R > ${r.wr_level} · from ${r.entry_start} — press BACKTEST to see it on the option`, 'success');
    }

    // Strategies 2-7: the swept names come back with the rows, so the board and the
    // "use this row" write-back are built from them. Input ids are <prefix><suffix>.
    const SBR_PARAM = {
        st_period:  ['ST len',     'StLen'],     st_mult:   ['ST ×',       'StFactor'],
        bb_period:  ['BB len',     'BbLen'],     bb_mult:   ['BB ×',       'BbMult'],
        rsi_level:  ['RSI >',      'RsiLevel'],  rsi_entry: ['RSI entry',  'RsiEntry'],
        rsi_exit:   ['RSI exit',   'RsiExit'],   wr_level:  ['%R',         'WrLevel'],
        cci_level:  ['CCI',        'CciLevel'],  cpr_wide:  ['CPR wide <', 'CprWide'],
        cpr_narrow: ['CPR narrow <', 'CprNarrow'],
        modes:      ['Setups',     'Modes'],     stop_mode: ['Stop',       'StopMode'],
        min_wick_pct: ['Min wick %', 'MinWick'],
        touch_tol_pct: ['Touch tol %', 'TouchTol'],   min_body_pct: ['Min body %', 'MinBody'],
        outside_bar:   ['Outside bar', 'Outside'],    entry_start:  ['From', 'EntryStart'],
        entry_end:     ['Until', 'EntryEnd'],         exit_cutoff:  ['Square-off', 'ExitCutoff'],
        max_trades_per_day: ['Trades/day', 'MaxTrades'],
        gates:      ['Indicators', ''],      timeframe: ['Timeframe', ''],
        // Hilega Milega (prefix 'hm')
        rsi_period: ['RSI len',    'RsiLen'],    red_len:   ['Red MA',     'RedLen'],
        arm_bars:   ['Arm bars',   'ArmBars'],   min_gap:   ['Min gap',    'MinGap'],
        entry_mode: ['Entry',      'EntryMode'], exit_mode: ['Exit',       'ExitMode'],
        rr:         ['Target R:R', 'Rr'],
        green_len:  ['Green EMA',  'GreenLen'],  pb_band:   ['PB band',    'PbBand'],
        chop_lookback: ['Sideways', 'Chop'],     htf:       ['Daily RSI',  'Htf'],
        sl_on_close: ['Stop on close', 'SlOnClose'], direction: ['Direction', 'Direction'],
        // MA Cross + HTF (prefix 'mh')
        fast_len:   ['Fast',       'Fast'],      slow_len:  ['Slow',       'Slow'],
        htf_minutes: ['HTF min',   'HtfMin'],    htf_len:   ['HTF len',    'HtfLen'],
        htf_type:   ['HTF type',   'HtfType'],   htf_calc:  ['HTF value',  'HtfCalc'],
        confirm_bars: ['Confirm',  'Confirm'],   max_wait:  ['Within',     'MaxWait'],
        sl_points:  ['Stop pts',   'Sl'],        exit_on_cross: ['Cross exit', 'ExitCross'],
        trail_points: ['Trail',    'Trail'],     partial_pct: ['Partial %', 'PartialPct'],
        adx_min:    ['ADX ≥',      'Adx'],       chop_max:  ['Max cross',  'ChopMax'],
        day_bias:   ['Day agrees', 'DayBias'],
    };
    // Where a strategy names the same field differently from the table above.
    const SBR_PARAM_BY = { ma_htf: { chop_lookback: ['Whipsaw', 'ChopLb'] },
        // Hull Suite (prefix 'hs'): fast_len / slow_len / max_wait / rr / stop_mode / session use the table above.
        hull_suite: { timeframe: ['Timeframe', ''], slow_len: ['Slow HMA', 'Slow'], medium_len: ['Medium HMA', 'Medium'], fast_len: ['Fast HMA', 'Fast'],
                      pullback_bars: ['Pullback bars', 'PbBars'], pullback_pct: ['Near %', 'PbPct'],
                      max_wait: ['Break within', 'MaxWait'], rr: ['Target R', 'Rr'],
                      slope_bars: ['Slope', 'Slope'], slow_slope: ['Slow agrees', 'SlowSlope'],
                      stop_buffer: ['Stop buf', 'StopBuf'], max_risk: ['Max risk', 'MaxRisk'],
                      breakeven_rr: ['BE at R', 'Be'], lock_to_rr: ['Lock at R', 'Lock'], trail_atr: ['ATR trail ×', 'Trail'],
                      prev_range: ['Prev day <', 'PrevRange'], today_range: ['Today >', 'TodayRange'], vix_rise: ['VIX rise <', 'VixRise'],
                      sl_pct: ['Prem SL %', 'SlPct'], prem_be_pct: ['Prem lock up %', 'PremBe'], prem_lock_pct: ['Prem lock at %', 'PremLock'] },
        // ALL Indicators (prefix 'sai'): each priced row's premium stop, fitted on the option (2026-12-07)
        st_all_indicators: { sl_pct: ['Prem SL %', 'SlPct'], tsl_x: ['TSL X %', 'TslX'], tsl_y: ['TSL Y %', 'TslY'],
                             prem_be_pct: ['Lock when up %', 'PremBe'], prem_lock_pct: ['Lock at %', 'PremLock'] },
        // ST Touch Break's 2026-12-05 boxes (prefix 'stb'): trend filter and exits in R
        st_touch_break: { sl_pct: ['Prem SL %', 'SlPct'], vwap_side: ['VWAP side', 'Vwap'], min_adx: ['Min ADX', 'MinAdx'], target_rr: ['Target R', 'TargetRr'],
                          breakeven_rr: ['BE at R', 'Be'], lock_to_rr: ['Lock at R', 'Lock'], trail_atr: ['ATR trail ×', 'Trail'] } };
    // ALL Indicators' boards search the timeframe too; the values are the Timeframe dropdown's own.
    const SBR_TF_LABEL = { minute: '1m', '2minute': '2m', '3minute': '3m', '5minute': '5m', '15minute': '15m',
                           '60minute': '1h', day: '1d' };
    const SBR_TF_NAME = { minute: '1 Minute', '2minute': '2 Minute', '3minute': '3 Minute', '5minute': '5 Minute',
                          '15minute': '15 Minute', '60minute': '1 Hour', day: '1 Day' };
    const SBR_TF_MIN = { minute: 1, '2minute': 2, '3minute': 3, '5minute': 5, '15minute': 15, '60minute': 60, day: 375 };
    const SBR_GATE_BOX = { st: 'St', rsi: 'Rsi', bb: 'Bb', wr: 'Wr', cci: 'Cci', ema: 'Ema', pivot: 'Pivot' };
    const SBR_PREFIX = { st_ema_rsi_cci: 'sec', st_rsi_pp_bb: 'srp', st_rsi_pp_bb_fut: 'srf',
                         st_rsi_cci_wr_pp_bb_fut: 'scw', st_rsi_cpr_bb_sx: 'scx', st_rsi_cpr_bb_wr_sx: 'swx', st_all_indicators: 'sai', st_touch_break: 'stb',
                         hilega_milega: 'hm', ma_htf: 'mh', hull_suite: 'hs' };

    function sbrStrategyCols(swept, rankBy, strategy) {
        const pnl = (v) => `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${v >= 0 ? '+' : ''}${(v ?? 0).toFixed(0)}</span>`;
        // ALL Indicators ranks on net P&L ÷ max drawdown: shown beside the figures it is sorted on.
        const retDd = strategy === 'st_all_indicators'
            ? [{ label: 'Return / DD', key: 'ret_dd', fmt: r => `<b title="Net P&L ÷ max drawdown">${(r.ret_dd ?? 0).toFixed(1)}</b>` },
               { label: 'Score', key: 'score', thTitle: '(net ÷ max drawdown) × (win % ÷ 50), after brokerage. Higher is better.',
                 fmt: r => `<b>${(r.score ?? 0).toFixed(1)}</b>` }]
            : rankBy === 'score'
            ? [{ label: 'Score', key: 'score',
                 fmt: r => `<b title="(net ÷ max DD) × (win % ÷ 50), after brokerage — the board's ranking">${(r.score ?? 0).toFixed(2)}</b>` },
               { label: 'Worst trade', key: 'worst_rs',
                 fmt: r => r.worst_rs != null ? `<span class="pnl-negative">₹${Math.round(r.worst_rs).toLocaleString('en-IN')}</span>` : '' }]
            : rankBy !== 'return_dd' ? [] : [{ label: 'Return / DD', key: 'ret_dd',
            fmt: r => `<b title="Net P&L ÷ max drawdown — the board's ranking">${(r.ret_dd ?? 0).toFixed(1)}</b>` }];
        return [
            { label: '#', key: null, fmt: (r, i) => r._current ? '★ Default' : i + 1 },
            ...swept.map(k => ({ label: (((SBR_PARAM_BY[strategy] || {})[k]) || SBR_PARAM[k] || [k])[0], key: k,
                                 fmt: k === 'timeframe' ? r => SBR_TF_LABEL[r[k]] || r[k] || '–'
                                    : r => typeof r[k] === 'boolean' ? (r[k] ? 'on' : 'off') : (r[k] ?? '–') })),
            { label: 'Trades', key: 'total_trades', fmt: r => r.total_trades },
            { label: 'Win%', key: 'win_rate', fmt: r => `${(r.win_rate ?? 0).toFixed(0)}%` },
            { label: 'Total (pts)', key: 'total_pnl', fmt: r => pnl(r.total_pnl) },
            { label: 'Recent 30% (pts)', key: 'recent_pnl', fmt: r => pnl(r.recent_pnl) },
            ...retDd,
            { label: 'Prof. Factor', key: 'profit_factor', fmt: r => (r.profit_factor || 0).toFixed(2) },
            { label: 'Index PF', key: 'index_pf', fmt: r => r.index_pf != null ? r.index_pf.toFixed(2) : '' },
            { label: 'Max DD (₹)', key: 'max_drawdown', fmt: r => { const { lots, lotValue } = _pcOptMoney(); return _ddRsCell(r.max_drawdown || 0, lots, lotValue); } },
            { label: '', key: null, fmt: () => '' },   // Use button
        ];
    }

    // Hull Suite's board, laid out as Candle Breakout's (SC_OPT_COLS / _scOptCols): the params,
    // Trades, Win%, index and option P&L each in points and ₹, brokerage, profit factor and the
    // ₹ drawdown, sorted on the option's net ₹ with the leader highlighted. Only the swept boxes
    // that differ between rows get a column — the walk leaves most of its 18 at the page's value,
    // and those are listed once in the meta line instead (Use still writes every one back).
    // On an option board the ₹ figures are the server's own (`rupee_card`: the run's books); a
    // board that fell back to index points has no option columns and nets its own brokerage.
    function hsOptCols(data, rows) {
        const isOpt = data.basis === 'option';
        const label = (k) => (((SBR_PARAM_BY.hull_suite || {})[k]) || SBR_PARAM[k] || [k])[0];
        const show  = (v, k) => k === 'timeframe' ? (SBR_TF_LABEL[v] || v || '–')
                              : typeof v === 'boolean' ? (v ? 'on' : 'off') : (v ?? '–');
        const swept = data.swept || [];
        // The day filters and the premium exit are six settings: two columns, or the results are pushed off the screen.
        const FILTERS = ['prev_range', 'today_range', 'vix_rise'], EXIT = ['sl_pct', 'prem_be_pct', 'prem_lock_pct'];
        const dayFilter = r => [r.prev_range ? `prev day <${r.prev_range}×` : '', r.today_range ? `today >${r.today_range}×` : '',
                                r.vix_rise ? `VIX <+${r.vix_rise}%` : ''].filter(Boolean).join(' · ') || '–';
        const premExit = r => [r.sl_pct ? `SL ${r.sl_pct}%` : '', r.prem_be_pct ? `lock +${r.prem_lock_pct}% at +${r.prem_be_pct}%` : '']
            .filter(Boolean).join(' · ') || '–';
        const any = ks => rows.some(r => ks.some(k => r[k]));
        const plain = swept.filter(k => !FILTERS.includes(k) && !EXIT.includes(k));
        const varies = plain.filter(k => new Set(rows.map(r => String(r[k]))).size > 1);
        const held   = plain.filter(k => !varies.includes(k) && rows.length && rows[0][k] !== undefined)
            .map(k => `${label(k)} ${show(rows[0][k], k)}`);
        const idxPts = r => isOpt ? (r.index_pnl ?? null) : r.total_pnl;
        const optPts = r => isOpt ? r.total_pnl : null;
        const brok   = r => isOpt ? (r.brokerage_rs ?? null)
                                  : calcBrokeragePerTrade(_pcOptMoney().lots) * (r.total_trades || 0);
        // On the option board the order is the option, so the index ₹ is gross (as Candle Breakout's).
        const idxRs  = r => { const v = idxPts(r); if (v == null) return null;
                              const { lots, lotValue } = _pcOptMoney(); return v * lotValue * lots - (isOpt ? 0 : brok(r)); };
        const optRs  = r => isOpt ? (r.net_rs ?? null) : null;
        const ddRs   = r => isOpt && r.max_dd_rs != null ? -Math.abs(r.max_dd_rs)
                            : (() => { const { lots, lotValue } = _pcOptMoney(); return -Math.abs(r.max_drawdown || 0) * lotValue * lots; })();
        const cols = [
            { label: '#', key: null, fmt: (r, i) => r._current ? '★' : i + 1 },
            ...varies.map(k => ({ label: label(k), key: k, fmt: r => show(r[k], k) })),
            ...(any(FILTERS) ? [{ label: 'Day filter', key: null,
                fmt: r => `<span title="Trades only when yesterday's range, today's range so far and India VIX are within these (× = of the 10-day average range)">${dayFilter(r)}</span>` }] : []),
            ...(isOpt && any(EXIT) ? [{ label: 'Premium exit', key: null,
                fmt: r => `<span title="Stop on the option's price, and the profit it locks once up that much">${premExit(r)}</span>` }] : []),
            // The board's order: (net ÷ max DD) × (win % ÷ 50), after costs (hull_suite_optimise.balanced_score).
            { label: 'Score', key: 'score', fmt: r => `<b title="(net P&L ÷ max drawdown) × (win % ÷ 50), after brokerage — the board's ranking">${(r.score ?? 0).toFixed(2)}</b>` },
            { label: 'Trades', key: 'total_trades', fmt: r => r.total_trades },
            { label: 'Win%', key: 'win_rate', fmt: r => `${(r.win_rate ?? 0).toFixed(0)}%` },
            ...(isOpt ? [
                { label: 'Opt P&L (pts)', key: 'option_pnl', fmt: r => _scPtsCell(optPts(r)) },
                { label: 'Opt P&L (₹, net)', key: 'net_pnl_inr', fmt: r => _scInrCell(optRs(r)) },
            ] : []),
            // Max DD, the worst trade and the profit factor sit beside the P&L they are read against; at the far right
            // Max DD was hidden under the USE column and Brokerage was read as it. The index's figures come last.
            { label: 'Max DD (₹)', key: 'max_drawdown', fmt: r => `<span class="pnl-negative">-₹${Math.round(Math.abs(ddRs(r))).toLocaleString('en-IN')}</span>`
                + ` <small style="color:var(--text-secondary,#64748b)">(${Math.abs(r.max_drawdown || 0).toFixed(1)} pts)</small>` },
            ...(isOpt ? [_CAP_COL(r => _capNeed(r, _pcOptMoney().lotValue, 1, 0))] : []),
            ...(isOpt ? [{ label: 'Worst trade (₹)', key: 'worst_rs',
                           fmt: r => r.worst_rs == null ? '—' : `<span class="pnl-negative">-₹${Math.abs(Math.round(r.worst_rs)).toLocaleString('en-IN')}</span>` }] : []),
            { label: 'Prof. Factor', key: 'profit_factor', fmt: r => (r.profit_factor || 0).toFixed(2) },
            { label: 'Brokerage (₹)', key: 'brokerage_inr', fmt: r => { const b = brok(r);
                return b == null ? '—' : `<span class="pnl-negative">-₹${Math.round(b).toLocaleString('en-IN')}</span>`; } },
            { label: 'Index P&L (pts)', key: 'index_pnl', fmt: r => _scPtsCell(idxPts(r)) },
            { label: isOpt ? 'Index P&L (₹, gross)' : 'Index P&L (₹, net)', key: isOpt ? 'index_net_inr' : 'net_pnl_inr',
              fmt: r => _scInrCell(idxRs(r)) },
            { label: '', key: null, fmt: () => '' },   // Use button
        ];
        const derived = {
            index_pnl:     r => idxPts(r) ?? -Infinity,
            option_pnl:    r => optPts(r) ?? -Infinity,
            index_net_inr: r => idxRs(r) ?? -Infinity,
            net_pnl_inr:   r => (isOpt ? optRs(r) : idxRs(r)) ?? -Infinity,
            brokerage_inr: r => brok(r) ?? 0,
            max_drawdown:  r => ddRs(r),
            timeframe:     r => SBR_TF_MIN[r.timeframe] ?? 0,
        };
        return { cols, derived, held };
    }

    // Hull Suite's board, one collapsible grid per timeframe (Candle Breakout's layout:
    // `_renderOptTfGrids`), each the best rows of that chart's own sweep with the page's settings
    // on that chart as ★. The columns are hsOptCols over every board's rows, so they line up.
    const _hsOptGroupsByTf = {};
    function renderHsTfBoards(data, gridId, metaEl, sameRow) {
        const container = document.getElementById(gridId);
        const isOpt = data.basis === 'option';
        const groups = data.tf_boards.map(b => {
            let rows = (b.results || []).slice();
            const cur = b.current;
            if (cur) {
                const hit = rows.findIndex(r => sameRow(r, cur));
                if (hit >= 0) rows[hit] = { ...rows[hit], _current: true };
                else rows = [{ ...cur, _current: true }, ...rows];
            }
            return { tf: b.timeframe, tf_label: SBR_TF_LABEL[b.timeframe] || b.timeframe, results: rows,
                     count: (b.results || []).length,          // the ranked rows; an added ★ is not one
                     total: b.qualified ?? (b.results || []).length,
                     from: data.start_date, to: data.end_date, note: b.option_error
                        ? `Option pricing unavailable (${b.option_error}); showing index points.` : '' };
        });
        const all = groups.flatMap(g => g.results);
        const { cols, derived, held } = hsOptCols({ ...data, swept: (data.swept || []).filter(k => k !== 'timeframe') }, all);
        if (metaEl) {
            const tfs = (data.timeframes || []).map(tf => SBR_TF_LABEL[tf] || tf).join(' / ');
            const cur = data.current;
            const inSweep = cur && (data.timeframes || []).includes(cur.timeframe);
            metaEl.textContent = `${data.total_combos_tested} combos · ${data.symbol} · multi-TF (${tfs}) · `
                + `${data.start_date} → ${data.end_date} · ranked on Score = (${isOpt ? 'option' : 'index'} net ÷ max DD) × (win % ÷ 50), after brokerage`
                + (isOpt ? ' · every row booked on REAL option candles, as BACKTEST books it (the index sweep only shortlists)'
                         : (data.option_error ? ` · option pricing unavailable (${data.option_error})` : ''))
                + ' · ★ = your current settings on that timeframe'
                + (cur && !inSweep ? ` · on your own ${SBR_TF_LABEL[cur.timeframe] || cur.timeframe}: ${cur.total_trades} trades, `
                       + `${(cur.win_rate ?? 0).toFixed(0)}% win, PF ${(cur.profit_factor || 0).toFixed(2)}` : '')
                + (held.length ? ` · same in every row: ${held.join(' · ')}` : '')
                // trades whose option candles Breeze has not served yet (a cold symbol): those rows are partial
                + (data.option_cache && data.option_cache.left
                    ? ` · ⚠ ${data.option_cache.left.toLocaleString('en-IN')} of ${data.option_cache.trades.toLocaleString('en-IN')} trades `
                      + `not priced yet (Breeze budget — ${data.option_cache.fetched} fetched this run, newest first); run again to carry on`
                    : '');
        }
        // The container is also the single-grid boards' element: its once-wired Use listener
        // must not apply a row of an older board, and ☰ Columns re-renders these grids instead.
        if (container) {
            container._applyFn = null;
            container._defaultFn = null;
            container._colLabels = cols.map(c => c.label).filter(_optColHideable);
            container._remount = () => renderHsTfBoards(data, gridId, metaEl, sameRow);
        }
        const hidden = _optHiddenCols();
        _renderOptTfGrids(container, groups, cols.filter(c => !(_optColHideable(c.label) && hidden.has(c.label))), {
            idPrefix: gridId + '-tf', ownIndex: true,
            applyFn: applySbrStrategyResult('hull_suite', data.swept || []),
            stateStore: _hsOptGroupsByTf, derivedSort: derived, defaultSortKey: 'score',
        });
        if (container) hsLaterCheck(container, groups, data);
        // Open the page's own timeframe's board (the rest stay folded, as Candle Breakout's).
        const page = groups.findIndex(g => g.tf === (data.current || {}).timeframe);
        const block = container && container.querySelectorAll('.opt-tf-block')[page >= 0 ? page : 0];
        const title = block && block.querySelector('.opt-tf-title');
        if (title && block.querySelector('.opt-table-wrap.collapsed-hide')) title.click();
    }

    // Under each board: the same search made without the newest years, and what the rows it chose made in those years
    // (hull_suite_optimise.later_check). These are other rows than the board's, which has seen every year.
    function hsLaterCheck(container, groups, data) {
        const later = data.later;
        if (!later) return;
        const label = (k) => (((SBR_PARAM_BY.hull_suite || {})[k]) || SBR_PARAM[k] || [k])[0];
        const day = d => new Date(d + 'T00:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
        const inr = v => `<span class="${v < 0 ? 'pnl-negative' : 'pnl-positive'}">${v < 0 ? '-' : '+'}₹${Math.abs(Math.round(v)).toLocaleString('en-IN')}</span>`;
        const loss = v => `<span class="pnl-negative">-₹${Math.abs(Math.round(v)).toLocaleString('en-IN')}</span>`;
        container.querySelectorAll('.opt-tf-block').forEach((block, gi) => {
            const box = document.createElement('div');
            box.className = 'opt-later';
            const b = (later.boards || []).find(x => x.timeframe === groups[gi].tf);
            block.querySelector('.opt-table-wrap').appendChild(box);
            if (!b || !b.rows.length) {
                box.innerHTML = '<div class="opt-later-head"><b>Later years check</b><span></span></div>';
                box.querySelector('span').textContent = later.note || 'No row to check on this timeframe.';
                return;
            }
            const n = b.rows.length, m = b.median;
            box.innerHTML = `<div class="opt-later-head"><b>Later years check: ${b.profitable} of ${n} rows made money after ${day(later.split)}</b>
                <span>These rows were chosen using only the days before ${day(later.split)}. "Later" is what they made from then to ${day(later.to)}.
                Middle row later: ${inr(m.net_rs)}, max drawdown ${loss(m.max_dd_rs)}, ${m.win_rate.toFixed(0)}% win.
                They are not the same rows as the board above.${later.left ? ` ${later.left.toLocaleString('en-IN')} trades have no option price yet.` : ''}</span></div><div class="opt-later-grid"></div>`;
            const rows = [...(b.current ? [{ ...b.current, _current: true }] : []), ...b.rows.map((r, i) => ({ ...r, _n: i + 1 }))];
            const SKIP = ['timeframe', 'sl_pct', 'prem_be_pct', 'prem_lock_pct'];
            const varies = Object.keys(b.rows[0]).filter(k => !SKIP.includes(k) && typeof b.rows[0][k] !== 'object'
                && new Set(b.rows.map(r => String(r[k]))).size > 1);
            const show = v => typeof v === 'boolean' ? (v ? 'on' : 'off') : v;
            const OFF = ['prev_range', 'today_range', 'vix_rise'];      // 0 = the filter is off
            const settings = r => [...varies.filter(k => r[k] || !OFF.includes(k)).map(k => `${label(k)} ${show(r[k])}`), r.sl_pct ? `Premium SL ${r.sl_pct}%` : '',
                                   r.prem_be_pct ? `lock +${r.prem_lock_pct}% at +${r.prem_be_pct}%` : ''].filter(Boolean).join(' · ');
            const col = (part, key, title, fmt) => ({ key: `${part}_${key}`, label: title, sortable: true,
                sortValue: r => r[part][key] ?? 0, render: (_, r) => fmt(r[part][key] ?? 0) });
            DataGrid.mountSortable(box.querySelector('.opt-later-grid'), {
                rows,
                columns: [
                    { key: '_n', label: '#', sortable: true, sortValue: r => r._current ? 0 : r._n, render: (_, r) => r._current ? '★' : r._n },
                    col('early', 'score', 'Early Score', v => v.toFixed(2)), col('early', 'net_rs', 'Early P&L (₹)', inr),
                    col('later', 'score', 'Later Score', v => `<b>${v.toFixed(2)}</b>`), col('later', 'net_rs', 'Later P&L (₹)', inr),
                    col('later', 'total_trades', 'Trades', v => v), col('later', 'win_rate', 'Win%', v => `${v.toFixed(0)}%`),
                    col('later', 'max_dd_rs', 'Max DD (₹)', loss), col('later', 'worst_rs', 'Worst trade (₹)', loss),
                    col('later', 'profit_factor', 'Prof. Factor', v => v.toFixed(2)),
                    { key: 'settings', label: 'Settings', sortable: false, render: (_, r) => r._current ? 'Your current settings' : settings(r) },
                    // the last column is the pinned one, as on the boards
                    { key: '_use', label: '', sortable: false, render: (_, r, i) => `<button class="btn-opt-use" data-idx="${i}">USE</button>` },
                ],
                onSorted: shown => { box._rows = shown; },
                rowClass: r => r._current ? 'opt-default' : '',
                defaultSort: { key: '_n', dir: 'asc' },
            });
            box.addEventListener('click', e => {
                const btn = e.target.closest('.btn-opt-use');
                const row = btn && (box._rows || rows)[parseInt(btn.dataset.idx, 10)];
                if (row) applySbrStrategyResult('hull_suite', data.swept || [])(row);
            });
        });
    }

    function applySbrStrategyResult(strategy, swept) {
        return (r) => {
            const pre = SBR_PREFIX[strategy];
            const parts = [];
            // a Hull Suite row saved before 2026-12-25 has none of these: off, not what the last row left in the boxes
            if (strategy === 'hull_suite') ['prev_range', 'today_range', 'vix_rise', 'prem_be_pct', 'prem_lock_pct'].forEach(k => {
                const el = document.getElementById(HS_ROW_IDS[k]);
                if (el && r[k] === undefined) el.value = 0;
            });
            swept.forEach(k => {
                if (k === 'timeframe' && r[k]) {
                    const sel = document.getElementById('interval');
                    if (sel && [...sel.options].some(o => o.value === r[k])) sel.value = r[k];
                    parts.push(`Timeframe ${SBR_TF_LABEL[r[k]] || r[k]}`);
                    return;
                }
                if (r[k] === undefined || k === 'gates') return;     // a gate that is off has no number
                const spec = (SBR_PARAM_BY[strategy] || {})[k] || SBR_PARAM[k];
                const el = document.getElementById(pre + (spec || [])[1]);
                if (el && el.type === 'checkbox') el.checked = !!r[k];
                else if (el) el.value = r[k];
                if (r[k] !== 0 || k !== 'cpr_narrow') parts.push(`${(spec || [k])[0]} ${typeof r[k] === 'boolean' ? (r[k] ? 'on' : 'off') : r[k]}`);
            });
            if (r.gates) {                                          // which indicators stay switched on
                Object.entries(SBR_GATE_BOX).forEach(([g, box]) => {
                    const el = document.getElementById(pre + 'Use' + box);
                    if (el) el.checked = !!r['use_' + g];
                });
                parts.unshift(`Indicators ${r.gates}`);
            }
            if (r.full && strategy === 'st_all_indicators') {
                stFullApply(r);
                parts.push(stFullText(r));
            }
            if (window.showNotification) window.showNotification(
                `Applied: ${parts.join(' · ')} — press BACKTEST to see it on the option`, 'success');
        };
    }

    // Boards past the template's three (ALL Indicators: one per timeframe) are built here, with the
    // same markup and id scheme; the 🧩 Combined popup finds them by their class.
    function sbrExtraBoards(n) {
        document.querySelectorAll('.sbr-extra-board').forEach(el => el.remove());
        const body = document.getElementById('sbrOptBody');
        const out = [];
        for (let i = 0; i < n && body; i++) {
            const id = `sbrOptX${i}`;
            const wrap = document.createElement('div');
            wrap.id = id + 'Board';
            wrap.className = 'sbr-extra-board';
            wrap.style.marginTop = '16px';
            wrap.dataset.grid = id + 'Grid';
            wrap.dataset.title = id + 'Title';
            wrap.innerHTML = `<div class="opt-header"><div style="display:flex;align-items:center;gap:8px;">`
                + `<h4 id="${id}Title" style="margin:0;"></h4></div><small id="${id}Meta"></small></div>`
                + `<div class="opt-table-wrap"><div id="${id}Grid"></div></div>`;
            body.appendChild(wrap);
            out.push({ grid: id + 'Grid', meta: id + 'Meta', title: id + 'Title' });
        }
        return out;
    }

    function renderSbrOptResults(data) {
        const panel   = document.getElementById('stBbRsiOptimisePanel');
        const title   = document.getElementById('sbrOptTitle');
        const posWrap = document.getElementById('sbrOptPosBoard');
        const thirdWrap = document.getElementById('sbrOptThirdBoard');
        if (thirdWrap) thirdWrap.style.display = 'none';
        sbrExtraBoards(0);
        if (data.direction_boards) {
            // ST Touch Break: one board per direction, each swept and ranked on its own trades.
            const DIR = { both: ['🔀 Both (BUY + SELL)', 'CE on a long setup · PE on a short one'],
                          long: ['📈 BUY only', 'CE'], short: ['📉 SELL only', 'PE'] };
            const slots = [['sbrOptGrid', 'sbrOptMeta', null], ['sbrOptPosGrid', 'sbrOptPosMeta', 'sbrOptPosTitle'],
                           ['sbrOptThirdGrid', 'sbrOptThirdMeta', 'sbrOptThirdTitle']];
            data.direction_boards.forEach((d, i) => {
                const [gridId, metaId, titleId] = slots[i];
                const b = { ...data.boards[d], symbol: data.symbol, start_date: data.start_date,
                            end_date: data.end_date,
                            interval: (data.boards[d].timeframes || []).map(tf => SBR_TF_LABEL[tf] || tf).join(' · ') || data.interval };
                const heading = `${DIR[d][0]}<br><small>${DIR[d][1]}</small>`;
                if (titleId) document.getElementById(titleId).innerHTML = heading;
                else if (title) title.innerHTML = '🧲 ST Touch Break Best Params · ' + heading;
                renderSbrBoard(b, gridId, document.getElementById(metaId));
            });
            if (posWrap) posWrap.style.display = '';
            if (thirdWrap) thirdWrap.style.display = '';
        } else if (data.boards && data.board_order) {
            // ALL Indicators: one board per timeframe (1m … 15m), each ranked on its own rows.
            const order = data.board_order.filter(tf => data.boards[tf]);
            const extra = sbrExtraBoards(Math.max(0, order.length - 1));
            order.forEach((tf, i) => {
                const b = data.boards[tf];
                const heading = `${b.positional ? '📅' : '⚡'} Best Params · ${SBR_TF_NAME[tf] || tf}`
                    + `<br><small>${b.positional ? 'Positional — carried across sessions' : 'Intraday'}</small>`;
                const slot = i === 0 ? { grid: 'sbrOptGrid', meta: 'sbrOptMeta', title: 'sbrOptTitle' } : extra[i - 1];
                document.getElementById(slot.title).innerHTML = heading;
                renderSbrBoard({ ...b, symbol: data.symbol, start_date: data.start_date, end_date: data.end_date,
                                 interval: SBR_TF_LABEL[tf] || tf }, slot.grid, document.getElementById(slot.meta));
            });
            if (posWrap) posWrap.style.display = 'none';
        } else if (data.boards) {
            // ALL Indicators before per-timeframe boards: one board per mode, its timeframes ranked together.
            const board = (b) => ({ ...b, symbol: data.symbol, start_date: data.start_date, end_date: data.end_date,
                                    interval: (b.timeframes || []).map(tf => SBR_TF_LABEL[tf] || tf).join(' · ') });
            if (title) title.innerHTML = '⚡ Intraday Best Params<br><small>1m · 2m · 3m · 5m · 15m</small>';
            renderSbrBoard(board(data.boards.intraday), 'sbrOptGrid', document.getElementById('sbrOptMeta'));
            renderSbrBoard(board(data.boards.positional), 'sbrOptPosGrid', document.getElementById('sbrOptPosMeta'));
            if (posWrap) posWrap.style.display = '';
        } else {
            if (title) title.textContent = data.strategy === 'st_touch_break' ? '🧲 ST Touch Break Best Params'
                : data.strategy === 'hilega_milega' ? '🌀 Hilega Milega Best Params'
                : data.strategy === 'ma_htf' ? '📈 MA Cross + HTF Best Params'
                : data.strategy === 'hull_suite' ? '〰️ Hull Suite Best Params' : '🚀 ST + BB + RSI Best Params';
            if (posWrap) posWrap.style.display = 'none';
            renderSbrBoard(data, 'sbrOptGrid', document.getElementById('sbrOptMeta'));
        }
        if (panel) panel.style.display = '';
    }

    function renderSbrBoard(data, gridId, metaEl) {
        const gridEl = document.getElementById(gridId);
        if (gridEl) gridEl._board = data;           // the 🧩 Combined popup's chips and cards read it
        const rankText = data.rank_by === 'return_dd'
            ? 'ranked on net P&L ÷ max drawdown (most profit for the drawdown taken), then net P&L'
            : data.rank_by === 'score' ? 'ranked on Score = (net ÷ max DD) × (win % ÷ 50), after brokerage' + (data.results?.[0]?.slippage ? ` and ₹${data.results[0].slippage} slippage a trade` : '')
            : 'ranked on profit factor, then lowest drawdown';
        if (data.timeframes && !data.timeframes.length) {
            if (metaEl) metaEl.textContent = 'No candles for these timeframes in the range.';
            _mountSingleOptGrid(gridId, [], sbrStrategyCols([]), 'profit_factor', () => {});
            return;
        }
        if (metaEl) metaEl.textContent =
            `${data.total_combos_tested} combos · ${data.qualified} with ≥ ${data.min_trades} trades`
            + (data.passed != null ? ` · ${data.passed} also win ≥ ${data.min_win}% on ≥ ${data.min_board_trades ?? 150} trades with a recent profit` : '') + ` · `
            + `${data.symbol} ${data.interval} · ${data.start_date} → ${data.end_date} · `
            + (data.basis === 'option'
                ? `the best index rows were re-priced on the option with your SL / TSL (${data.verified} checked) — these are the numbers BACKTEST shows; ${rankText}, `
                : (data.mode === 'simple' || data.mode === 'strategy'
                    ? `${rankText}, on index points, ` : 'ranked on index points, '))
            + `"recent" = since ${data.recent_from}`
            + (data.option_from ? ` · ${data.symbol} options are only priceable from ${data.option_from}, so the search ran from there, not ${data.asked_start}` : '');
        const simple = data.mode === 'simple';
        const strat  = data.mode === 'strategy';
        // Simple Trader / ALL Indicators: Return / DD, Score, Worst trade and Capital needed on every board, worked out
        // here from the row's own figures and trades when the server did not send them.
        const allInd = strat && data.strategy === 'st_all_indicators';
        const withFigures = (r) => {
            const net = r.net_rs ?? r.total_pnl ?? 0, dd = Math.abs(r.max_dd_rs ?? r.max_drawdown ?? 0);
            const ret = dd > 0 ? net / dd : net > 0 ? 999 : 0;
            const worst = (r.book || []).reduce((m, e) => e[9] == null ? m : Math.min(m, e[9]), 0);
            return { ...r, ret_dd: r.ret_dd ?? ret, score: r.score ?? (net > 0 ? ret * (r.win_rate || 0) / 50 : ret),
                     worst_rs: r.worst_rs ?? ((r.book || []).length ? worst : null) };
        };
        // Option-priced boards carry the results cards' own figures (same books as the run).
        const rsCols = data.basis !== 'option' ? [] : [
            { label: 'Win / Loss', key: 'wins', fmt: r => `${r.wins} / ${r.losses}` },
            { label: 'Total P&L (₹)', key: 'gross_rs', fmt: r => _rs(r.gross_rs || 0) },
            { label: 'Net P&L (₹)', key: 'net_rs', fmt: r => _rs(r.net_rs || 0) },
            ...(allInd && data.results?.some(r => r.slippage) ? [{ label: 'After slippage (₹)', key: 'slip_net', thTitle: `Net P&L less ₹${data.results.find(r => r.slippage).slippage} a trade (the Slippage box of the Combined popup). Score is worked out on this.`,
                            fmt: r => r.slip_net == null ? '—' : _rs(r.slip_net) }] : []),
            { label: 'Avg Win (₹)', key: 'avg_win_rs', fmt: r => _rs(r.avg_win_rs || 0) },
            { label: 'Avg Loss (₹)', key: 'avg_loss_rs', fmt: r => _rs(r.avg_loss_rs || 0) },
            ...(allInd ? [{ label: 'Worst trade (₹)', key: 'worst_rs', thTitle: 'The biggest loss on one trade, after brokerage.',
                            fmt: r => r.worst_rs == null ? '—' : _rs(r.worst_rs) }] : []),
            // As the card reads: rupees first, the same drawdown in premium points beside it.
            { label: 'Max DD', key: 'max_dd_rs', fmt: r => `<span class="pnl-negative">₹${Math.round(Math.abs(r.max_dd_rs || 0)).toLocaleString('en-IN')}</span> <small>(${Math.abs(r.max_drawdown || 0).toFixed(1)} pts)</small>` },
            { ..._CAP_COL(r => _capNeed(r, _pcOptMoney().lotValue, 1, 0)), ...(allInd ? { label: 'Capital needed (₹)' } : {}) },
        ];
        const withRs = (cols) => cols.length && rsCols.length
            ? [...cols.filter(c => c.key !== 'max_drawdown').slice(0, -1), ...rsCols, cols[cols.length - 1]] : cols;
        // The page's own settings, scored the same way, pinned as row ★ so the board can be
        // read against the run the user already trusts (the sweep has no SL/TSL, see note).
        const SAME_KEYS = ['rsi_level', 'st_period', 'st_mult', 'bb_period', 'bb_mult', 'wr_level',
                          'entry_start', 'cci_level', 'cpr_wide', 'cpr_narrow', 'rsi_entry', 'rsi_exit', 'gates', 'timeframe',
                          'rsi_period', 'red_len', 'arm_bars', 'min_gap', 'entry_mode', 'exit_mode', 'rr',
                          'green_len', 'pb_band', 'chop_lookback', 'htf', 'sl_on_close', 'direction',
                          'modes', 'stop_mode', 'min_wick_pct', 'touch_tol_pct', 'min_body_pct', 'outside_bar',
                          'entry_end', 'exit_cutoff', 'max_trades_per_day'];
        const sameRow = (r, c) => SAME_KEYS.every(k => r[k] === undefined || c[k] === undefined || String(r[k]) === String(c[k]));
        const cur = data.current;
        let rows = data.results || [];
        if (cur) {
            // The default (current page settings) is one row on the board: if the sweep already
            // holds that exact combination, flag it; otherwise add it, scored the same way.
            const same = (r) => sameRow(r, cur);
            const hit = rows.findIndex(same);
            if (hit >= 0) rows = rows.map((r, i) => i === hit ? { ...r, _current: true, rank: cur.rank, option: r.option } : r);
            else rows = [{ ...cur, _current: true }, ...rows];
        }
        if (allInd) rows = rows.map(withFigures);
        if (metaEl && cur) metaEl.textContent += ` · ★ Default (current settings): ${cur.total_trades} trades, `
            + `${cur.win_rate.toFixed(1)}% win, PF ${(cur.profit_factor || 0).toFixed(2)}, `
            + `${cur.total_pnl >= 0 ? '+' : ''}${(cur.total_pnl ?? 0).toFixed(0)} pts `
            + (data.basis === 'option' ? '(on the option) ' : '(index points) ')
            + (cur.rank ? `— #${cur.rank} of ${data.basis === 'option' ? data.verified : (data.passed ?? data.qualified)}`
                        : `— outside the quality filter (win < ${data.min_win ?? 50}%, under ${data.min_board_trades ?? 150} trades, no recent profit or a net loss)`);
        if (metaEl && data.option_error) metaEl.textContent += `. Option pricing unavailable (${data.option_error}); showing index points.`;
        if (data.strategy === 'hull_suite' && Array.isArray(data.tf_boards)) {
            renderHsTfBoards(data, gridId, metaEl, sameRow);
            return;
        }
        if (data.strategy === 'hull_suite') {
            const { cols, derived, held } = hsOptCols(data, rows);
            if (metaEl) {
                // Candle Breakout's meta line, then the ★ Default note and the boxes every row shares.
                const isOpt = data.basis === 'option';
                const tfs = (data.timeframes || []).map(tf => SBR_TF_LABEL[tf] || tf).join(' / ');
                metaEl.textContent = `${data.total_combos_tested} combos · ${data.symbol} · ${tfs || data.interval} · `
                    + `${data.start_date} → ${data.end_date} · ranked on Score = (${isOpt ? 'option' : 'index'} net ÷ max DD) × (win % ÷ 50), after brokerage`
                    + (isOpt ? ` · every row booked on REAL option candles, as BACKTEST books it (the index sweep only shortlists the best ${data.verified - 1})`
                             : (data.option_error ? ` · option pricing unavailable (${data.option_error})` : ''))
                    + (cur ? ` · ★ Default (current settings): ${cur.total_trades} trades, ${(cur.win_rate ?? 0).toFixed(0)}% win, `
                           + `PF ${(cur.profit_factor || 0).toFixed(2)}` : '')
                    + (held.length ? ` · same in every row: ${held.join(' · ')}` : '');
            }
            _mountSingleOptGrid(gridId, rows, cols, 'score',
                                applySbrStrategyResult(data.strategy, data.swept || []), derived, null);
            return;
        }
        _mountSingleOptGrid(gridId, rows,
                            withRs(strat ? sbrStrategyCols((data.swept || []).filter(k => k !== 'timeframe'
                                || (data.timeframes || []).length !== 1), data.rank_by, data.strategy) : SBR_SIMPLE_COLS),
                            strat && data.rank_by === 'return_dd' ? 'ret_dd'
                                : strat && data.rank_by === 'score' ? 'score' : ((simple || strat) ? 'profit_factor' : 'total_pnl'),
                            strat ? withDirection(applySbrStrategyResult(data.strategy, data.swept || []), data.direction)
                                  : applySbrSimpleResult,
                            { timeframe: r => SBR_TF_MIN[r.timeframe] ?? 0 },
                            strat && data.strategy === 'st_touch_break' ? withDirection(saveStbDefault, data.direction) : null);
    }

    // ☰ Columns: the Best Params boards' column chooser. One hidden set (by column label) for
    // every board, kept in this browser; ticking a box re-mounts each board without that column.
    const OPT_HIDDEN_COLS_KEY = 'btOptHiddenCols';
    function _optColHideable(label) { return !!label && label !== '#'; }
    function _optHiddenCols() {
        try { return new Set(JSON.parse(localStorage.getItem(OPT_HIDDEN_COLS_KEY) || '[]')); }
        catch (_) { return new Set(); }
    }
    function _saveOptHiddenCols(set) {
        try { localStorage.setItem(OPT_HIDDEN_COLS_KEY, JSON.stringify([...set])); } catch (_) { /* private window */ }
    }

    (function wireSbrColumns() {
        const btn   = document.getElementById('sbrOptColsBtn');
        const panel = document.getElementById('stBbRsiOptimisePanel');
        if (!btn || !panel) return;
        const grids = () => [...panel.querySelectorAll('[id$="Grid"]')].filter(g => g._remount);
        const sync = () => { btn.style.display = panel.style.display === 'none' ? 'none' : ''; };
        new MutationObserver(sync).observe(panel, { attributes: true, attributeFilter: ['style'] });
        sync();

        // Lives on <body>: main.css's .container has content-visibility:auto, which would
        // make position:fixed relative to it (same reason as the Combined popup).
        const pop = document.createElement('div');
        pop.className = 'opt-cols-pop';
        pop.style.display = 'none';
        document.body.appendChild(pop);

        const render = () => {
            const hidden = _optHiddenCols();
            const labels = [];
            grids().forEach(g => (g._colLabels || []).forEach(l => { if (!labels.includes(l)) labels.push(l); }));
            const esc = DataGrid.escape;
            pop.innerHTML = `<div class="opt-cols-hdr"><b>Columns</b>`
                + `<span><a href="#" data-all="1">Show all</a> · <a href="#" data-all="0">Hide all</a></span></div>`
                + (labels.length ? labels.map(l => `<label><input type="checkbox" value="${esc(l)}"${hidden.has(l) ? '' : ' checked'}> ${esc(l)}</label>`).join('')
                                 : '<small>Run Find Best Params first.</small>');
        };
        const apply = (hidden) => { _saveOptHiddenCols(hidden); grids().forEach(g => g._remount()); render(); };

        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            if (pop.style.display !== 'none') { pop.style.display = 'none'; return; }
            render();
            const r = btn.getBoundingClientRect();
            pop.style.display = '';
            pop.style.top = `${r.bottom + 4}px`;
            pop.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - pop.offsetWidth - 8))}px`;
        });
        pop.addEventListener('click', (e) => {
            e.stopPropagation();
            const a = e.target.closest('a[data-all]');
            if (!a) return;
            e.preventDefault();
            apply(a.dataset.all === '1' ? new Set()
                : new Set([...pop.querySelectorAll('input[type=checkbox]')].map(cb => cb.value)));
        });
        pop.addEventListener('change', (e) => {
            const cb = e.target.closest('input[type=checkbox]');
            if (!cb) return;
            const hidden = _optHiddenCols();
            if (cb.checked) hidden.delete(cb.value); else hidden.add(cb.value);
            apply(hidden);
        });
        document.addEventListener('click', () => { pop.style.display = 'none'; });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') pop.style.display = 'none'; });
    })();

    // 🧩 Combined: every option-priced row of this run as a tick chip (grouped by board), and the
    // ticked rows merged into one book under the same report as the Simple Trader "Combined" popup —
    // cards, equity curve, P&L breakdown, month by month, trade history. Each priced row carries its
    // own trades (`book`, BOOK_FIELDS in st_touch_break_optimise.py), so the book is the real one.
    const TST_COMB_LABEL = {
        direction: ['Direction'], tol_pct: ['Touch tol %'], min_wick_pct: ['Min wick %'], color: ['Colour'],
        confirm_days: ['Signal +days'], break_days: ['Break ≤ days'], buffer_pct: ['Buffer %'], rr: ['Target'],
    };
    const RS_COMB_KEYS = ['timeframe', 'brick', 'st_period', 'st_mult', 'entry_rule', 'direction', 'exit_bricks', 'target_bricks',
                          'max_trades', 'day_range', 'max_adx', 'fresh', 'sl_pct', 'be_pct', 'lock_pct', 'vote', 'shift'];
    const RS_COMB_LABEL = {
        timeframe: ['Timeframe'], brick: ['Brick'], st_period: ['ST len'], st_mult: ['ST ×'], entry_rule: ['Entry'], direction: ['Direction'],
        exit_bricks: ['Exit bricks'], target_bricks: ['Target bricks'], max_trades: ['Trades a day'], day_range: ['Beyond yesterday\'s range'],
        max_adx: ['Max ADX'], fresh: ['Skip 5-day stretch'], sl_pct: ['Premium SL %'], be_pct: ['Lock when up %'], lock_pct: ['Lock at %'], vote: ['Majority of 5 brick sets'], shift: ['Brick start (0-4)'],
    };
    // A Renko row in a few words: 5m 0.1 % 10/2 flip+pullback buy · x2 · 3/day · ADX<25 · SL 25 · lock 15→3
    const rsChip = r => [`${SBR_TF_LABEL[r.timeframe] || r.timeframe} ${r.brick}${r.brick_unit === 'pts' ? 'pt' : '%'} ${r.st_period}/${r.st_mult}`
            + ` ${r.entry_rule === 'trend' ? 'flip+pullback' : 'flip'} ${r.direction}`,
        +r.exit_bricks ? `exit ${r.exit_bricks}` : '', +r.target_bricks ? `target ${r.target_bricks}` : '', `${r.max_trades}/day`,
        r.day_range ? 'range' : '', +r.max_adx ? `ADX<${r.max_adx}` : '', r.fresh ? 'no stretch' : '',
        +r.sl_pct ? `SL ${r.sl_pct}` : 'no SL', +r.be_pct ? `lock ${r.be_pct}→${r.lock_pct}` : '', r.vote ? 'vote' : '', +r.shift ? `start ${+r.shift + 1}` : ''].filter(Boolean).join(' · ');
    (function wireSbrCombined() {
        const btn    = document.getElementById('sbrOptCombinedBtn');
        const modal  = document.getElementById('sbrOptCombinedModal');
        const chips  = document.getElementById('sbrCombChips');
        const note   = document.getElementById('sbrCombNote');
        const optBtn = document.getElementById('sbrCombOptimize');
        const basisSel = document.getElementById('sbrCombBasis');
        if (!btn || !modal || !chips || typeof window.BtCombinedReport !== 'function') return;
        // A contained ancestor (main.css's .container has content-visibility:auto) makes
        // position:fixed relative to IT, not the viewport — so the popup lives on <body>.
        document.body.appendChild(modal);
        // The button sits in the toolbar beside Find Best Params and follows the boards' panel.
        // … and the 3 SuperTrend Touch board's panel too.
        const panels = ['stBbRsiOptimisePanel', 'tripleStOptimisePanel', 'rsOptimisePanel']
            .map(id => document.getElementById(id)).filter(Boolean);
        if (panels.length) {
            const sync = () => { btn.style.display = panels.some(p => p.style.display !== 'none') ? '' : 'none'; };
            panels.forEach(p => new MutationObserver(sync).observe(p, { attributes: true, attributeFilter: ['style'] }));
            sync();
        }
        const BOARDS = [['sbrOptMainBoard', 'sbrOptGrid', 'sbrOptTitle'],
                        ['sbrOptPosBoard', 'sbrOptPosGrid', 'sbrOptPosTitle'],
                        ['sbrOptThirdBoard', 'sbrOptThirdGrid', 'sbrOptThirdTitle'],
                        ['tripleStOptimisePanel', 'tstOptGrid', 'tstOptTitle'],
                        ['rsOptimisePanel', 'rsOptGrid', 'rsOptTitle']];
        const BOARD_COLORS = ['#2563eb', '#dc2626', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777'];
        const slots = () => [...BOARDS, ...[...document.querySelectorAll('.sbr-extra-board')]
            .map(el => [el.id, el.dataset.grid, el.dataset.title])];
        const ROW_COLORS = ['#2563eb', '#dc2626', '#16a34a', '#d97706', '#7c3aed', '#0891b2', '#db2777',
                            '#65a30d', '#0f766e', '#9333ea', '#ea580c', '#475569'];
        const B = { entry: 0, exit: 1, side: 2, strike: 3, ep: 4, xp: 5, lots: 6, reason: 7, gross: 8, net: 9 };
        // A book entry's ₹ less the Slippage ₹/trade box (BtSlip, shared by every Combined popup).
        const slip = () => (window.BtSlip ? window.BtSlip() : 0);
        const eNet = (e) => (Number(e[B.net]) || 0) - slip(), eGross = (e) => (Number(e[B.gross]) || 0) - slip();
        const esc = (v) => String(v ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
        let boards = [], items = [], picks = new Set(), runKey = null;
        // ⚖ vs Live rows: the board's own group's live rows for its index, backtested on the board's dates and
        // shown as one more board — { for: the first board's data, board, failed }. Dropped when a new sweep lands.
        let liveBoard = null;
        const LIVE_STRATS = ['st_touch_break', 'hull_suite', 'triple_st'];
        // 🧩 + All groups: every row of 🎓 Simple Trader, 🧲 ST Touch Break, 🌀 Hull Suite ★ and 🟢 3 SuperTrend ★,
        // backtested on the board's dates and added as one board per group (`ext`), ticked so they merge with the rows
        // already ticked here — { for: the first board's data, boards, failed }. Dropped when a new sweep lands.
        let groupBoards = null;

        // The board's name is its heading's first line, without the panel's "… Best Params · " prefix.
        const nameOf = (titleId, i) => {
            const h = document.getElementById(titleId);
            const tmp = document.createElement('div');
            tmp.innerHTML = h ? (h.innerHTML.split(/<br\s*\/?>/i)[0] || '') : '';
            return tmp.textContent.replace(/^.*Best Params · /, '').trim() || `Board ${i + 1}`;
        };

        // Every row that carries its trades, in the board's own ranking (★ = the page's settings).
        function collect() {
            boards = slots().map(([wrapId, gridId, titleId], i) => {
                const wrap = document.getElementById(wrapId), grid = document.getElementById(gridId);
                if (!wrap || !grid || wrap.style.display === 'none' || !grid._board) return null;
                return { data: grid._board, color: BOARD_COLORS[i % BOARD_COLORS.length], name: nameOf(titleId, i) };
            }).filter(Boolean);
            const own = boards.slice();
            if (liveBoard && !(own.length && liveBoard.for === own[0].data)) liveBoard = null;
            if (liveBoard) boards.push(liveBoard.board);
            if (groupBoards && !(own.length && groupBoards.for === own[0].data)) groupBoards = null;
            if (groupBoards) groupBoards.boards.forEach(gb => boards.push(gb));
            items = [];
            boards.forEach(b => {
                if (b.live || b.ext) {
                    b.data.results.forEach(r => items.push({ r, b, tag: r._tag, label: r._label, title: r._label }));
                    return;
                }
                // Strategy 1 (no `strategy` on its payload) sweeps fixed knobs and sends no `swept`.
                const swept = b.data.swept || (b.data.strategy ? [] : SBR_SIMPLE_SWEPT);
                const renko = b.data.strategy === 'renko_supertrend';
                const label = (r) => renko ? rsChip(r) : swept.filter(k => r[k] !== undefined)
                    .map(k => k === 'timeframe' ? (SBR_TF_LABEL[r[k]] || r[k]) : r[k]).join(' / ')
                    + (r.full ? ` / ${stFullText(r)}` : '');
                // 3 SuperTrend rows name their own boxes (its keys are not SBR_PARAM's).
                const P = b.data.strategy === 'triple_st' ? TST_COMB_LABEL : renko ? RS_COMB_LABEL : SBR_PARAM;
                const title = (r) => swept.filter(k => r[k] !== undefined)
                    .map(k => `${(P[k] || [k])[0]} ${k === 'timeframe' ? (SBR_TF_LABEL[r[k]] || r[k]) : r[k]}`).join(' · ');
                (b.data.results || []).forEach((r, i) => {
                    if (Array.isArray(r.book) && r.book.length) items.push({ r, b, tag: `#${i + 1}`, label: label(r), title: title(r) });
                });
                const cur = b.data.current;
                const twin = (x) => (b.data.results || []).some(r => Array.isArray(r.book) && r.book.length === x.book.length
                    && r.net_rs === x.net_rs && r.book[0][0] === x.book[0][0]);   // the ★ row is often a ranked row too
                if (cur && Array.isArray(cur.book) && cur.book.length && !twin(cur))
                    items.push({ r: cur, b, tag: '★ Default', label: label(cur), title: title(cur) });
            });
            // An All groups row is named by itself (🧲 1. NIFTY - Both - 3m), not by its board.
            items.forEach((it, i) => { it.id = 'r' + i; it.name = it.b.ext ? `${it.tag} ${it.label}` : `${it.b.name} ${it.tag}`; });
            // A new sweep starts over on its best row: the first board's leader.
            const key = own.map(b => b.data);
            if (runKey === null || key.length !== runKey.length || key.some((d, i) => d !== runKey[i])) {
                runKey = key;
                picks = new Set(items.length ? [items[0].r] : []);
                optFront = []; optScale = null;         // the old sweep's combinations
                note.textContent = '';
                const out = document.getElementById('sbrCombOptOut');
                if (out) out.innerHTML = '';
            }
        }

        // 🔖 A row as the Saved list keeps it: the swept numbers and the board's figures, not its trades
        // (a 1,400-trade book is too big for localStorage many times over).
        function savedEntry(it) {
            const d = it.b.data, r = it.r, params = {};
            Object.entries(r).forEach(([k, v]) => {
                if (k !== 'book' && k !== 'option' && !k.startsWith('_') && (v === null || typeof v !== 'object')) params[k] = v;
            });
            const strategy = d.strategy || 'simpler_trader';
            return { key: [strategy, d.direction || '', d.symbol, it.label].join('|'),
                     strategy, direction: d.direction || null, swept: d.swept || (d.strategy ? [] : SBR_SIMPLE_SWEPT),
                     board: it.b.name, tag: it.tag, label: it.label, title: it.title,
                     symbol: d.symbol || 'NIFTY', start_date: d.start_date, end_date: d.end_date, params };
        }
        const saved = (it) => !!(window.BtSaved && window.BtSaved.has(savedEntry(it).key));

        const picked = () => items.filter(it => picks.has(it.r));
        let rowsCache = null;
        function rows() {
            if (rowsCache) return rowsCache;
            const gross = basisSel && basisSel.value === 'gross';
            const out = [];
            picked().forEach((it, k) => {
                it.color = ROW_COLORS[k % ROW_COLORS.length];
                it.r.book.forEach(e => {
                    const g = Number(e[B.gross]) || 0, nb = Number(e[B.net]) || 0, sl = slip();
                    // A 3 SuperTrend book names each trade's stock (field 10); the others are one index.
                    out.push({ sid: it.id, sname: it.name, color: it.color, symbol: e[10] || it.b.data.symbol || 'NIFTY',
                               side: e[B.side], strike: e[B.strike], entry: e[B.entry], exit: e[B.exit],
                               ep: e[B.ep], xp: e[B.xp], lots: e[B.lots], reason: e[B.reason],
                               gross: g, brok: g - nb, nb, slip: sl, net: (gross ? g : nb) - sl });
                });
            });
            out.sort((a, b) => a.entry.localeCompare(b.entry) || a.sid.localeCompare(b.sid));
            return (rowsCache = out);
        }
        const report = window.BtCombinedReport({
            box: document.getElementById('sbrCombReport'), rows, groupLabel: 'Row',
            basis: () => (basisSel && basisSel.value) || 'net', csvName: 'combined_best_params.csv',
            groups: () => picked().map(it => ({ id: it.id, name: it.name, color: it.color })),
            meta: () => `${picks.size} of ${items.length} rows`,
            empty: () => items.length ? 'Tick rows above — their trades merge into one book here.'
                : 'This run\'s rows carry no trades — run Find Best Params again (the rows are re-priced on the option with their trades).',
        });

        const foldedBlocks = new Set();     // board names collapsed with ▸ (default: every block expanded)
        const OWN = '__own';                // the outer group holding every timeframe board of this run
        function paintChips() {
            const block = (b) => {
                const mine = items.filter(it => it.b === b);
                if (!mine.length) return '';
                const n = mine.filter(it => picks.has(it.r)).length;
                const shut = foldedBlocks.has(b.name);
                return `<div class="sbr-comb-gl"><span class="bc-caret sbr-comb-fold" data-blockfold="${esc(b.name)}"
                        title="Expand / collapse this block">${shut ? '▸' : '▾'}</span><input type="checkbox" data-boxall="${esc(b.name)}" title="Select / unselect every row of this block"
                        ${n === mine.length ? 'checked' : ''}${n && n < mine.length ? ' data-mixed="1"' : ''}>
                    <i class="bc-dot" style="background:${b.color}"></i><span class="sbr-comb-fold" data-blockfold="${esc(b.name)}">${esc(b.name)}</span>
                    ${b.hint ? `<small>${esc(b.hint)} ·</small>` : ''}<small>${n} of ${mine.length} ticked</small>
                    <a href="#" data-all="${esc(b.name)}">all</a><a href="#" data-none="${esc(b.name)}">none</a></div>
                    <div class="bc-strats"${shut ? ' style="display:none"' : ''}>${mine.map(it => `<label class="bc-chip done" title="${esc(it.title)}">
                        <input type="checkbox" data-item="${it.id}" ${picks.has(it.r) ? 'checked' : ''}>
                        ${it.b.live || it.b.ext ? '' : `<button type="button" class="bc-save${saved(it) ? ' on' : ''}" data-save="${it.id}"
                                title="${saved(it) ? 'Saved — click to remove from 🔖 Saved' : 'Save this row to 🔖 Saved'}">${saved(it) ? '★' : '☆'}</button>`}
                        ${picks.has(it.r) ? `<i style="background:${it.color}"></i>` : ''}<b>${esc(it.tag)} · ${esc(it.label)}</b>
                        <span>${it.r.total_trades} trades · ₹${Math.round(it.r.net_rs || 0).toLocaleString('en-IN')}</span></label>`).join('')}</div>`;
            };
            // Every board of this run (1 Minute … 1 Day) sits in ONE outer group with its own ▾ and tick box; the
            // ⚖ live rows and the 🧩 All groups rows are blocks of their own after it.
            const own = boards.filter(b => !b.live && !b.ext), extra = boards.filter(b => b.live || b.ext);
            const ownItems = items.filter(it => own.includes(it.b));
            let html = '';
            if (ownItems.length) {
                const n = ownItems.filter(it => picks.has(it.r)).length, shut = foldedBlocks.has(OWN);
                html += `<div class="sbr-comb-outer"><div class="sbr-comb-gl sbr-comb-outer-h">
                        <span class="bc-caret sbr-comb-fold" data-blockfold="${OWN}" title="Expand / collapse every timeframe block">${shut ? '▸' : '▾'}</span>
                        <input type="checkbox" data-boxall="${OWN}" title="Select / unselect every row of every timeframe"
                            ${n === ownItems.length ? 'checked' : ''}${n && n < ownItems.length ? ' data-mixed="1"' : ''}>
                        <span class="sbr-comb-fold" data-blockfold="${OWN}">📊 Best Params · all timeframes</span>
                        <small>${own.length} block${own.length === 1 ? '' : 's'} · ${n} of ${ownItems.length} ticked</small>
                        <a href="#" data-all="${OWN}">all</a><a href="#" data-none="${OWN}">none</a></div>
                    <div class="sbr-comb-outer-b"${shut ? ' style="display:none"' : ''}>${own.map(block).join('')}</div></div>`;
            }
            html += extra.map(b => `<div class="sbr-comb-outer">${block(b)}</div>`).join('');
            chips.innerHTML = html;
            chips.querySelectorAll('input[data-mixed]').forEach(el => { el.indeterminate = true; });
        }
        function paint() {
            rowsCache = null;
            report.resetPage();
            rows();                      // assigns each ticked row its colour before the chips draw
            paintChips();
            report.paint();
            if (capOpen) paintCapital();
        }

        // 💰 Capital needed: what running the ticked rows live would take. An option BUY needs its full
        // premium in the account, and every ticked row is its own algo, so rows whose trades overlap hold
        // their premiums at the same time. The need is the most premium ever open at once (entry premium
        // × lots × TODAY's lot size, the Lot value box) plus the merged net book's worst drawdown, so that
        // after the worst losing run seen there is still the cash for that peak.
        const capBox = document.getElementById('sbrCombCapital');
        const capBtn = document.getElementById('sbrCombCapitalBtn');
        let capOpen = false;
        function capitalNeeded(list, lot) {
            const ev = [], perRow = [], days = new Map();       // 'YYYY-MM-DD' → { n, rows: Map(item → n) }
            list.forEach(it => {
                let max = 0, maxLots = 0;
                const mine = new Map();
                it.r.book.forEach(e => {
                    const ep = Number(e[B.ep]), lots = Math.max(1, Number(e[B.lots]) || 1);
                    if (!(ep > 0) || !e[B.entry]) return;
                    // Shares (3 SuperTrend: lots = quantity, cost_mult 1) or lots × the Lot value box.
                    const cost = ep * lots * (it.b.data.cost_mult || lot);
                    max = Math.max(max, cost); maxLots = Math.max(maxLots, lots);
                    ev.push({ t: e[B.entry], d: cost, it, open: true });
                    ev.push({ t: e[B.exit] || e[B.entry], d: -cost, it, open: false });
                    const day = String(e[B.entry]).slice(0, 10);
                    mine.set(day, (mine.get(day) || 0) + 1);
                    const dd = days.get(day) || { n: 0, rows: new Map() };
                    dd.n++; dd.rows.set(it, (dd.rows.get(it) || 0) + 1);
                    days.set(day, dd);
                });
                let rowDay = 0, rowDayAt = '';
                mine.forEach((n, d) => { if (n > rowDay) { rowDay = n; rowDayAt = d; } });
                perRow.push({ it, max, maxLots, trades: [...mine.values()].reduce((s, n) => s + n, 0),
                              days: mine.size, rowDay, rowDayAt });
            });
            // Trades per day across the ticked rows: how many days had 1, 2, 3, 4+ and the busiest one.
            const hist = [0, 0, 0, 0];
            let busy = null;
            days.forEach((v, d) => {
                hist[Math.min(v.n, 4) - 1]++;
                if (!busy || v.n > busy.n || (v.n === busy.n && d > busy.day)) busy = { day: d, ...v };
            });
            const perDay = { days: days.size, trades: [...days.values()].reduce((s, v) => s + v.n, 0), hist, busy,
                             multi: [...days.values()].filter(v => v.rows.size > 1).length };
            // At one minute an exit settles before an entry: the sale's premium is usable again intraday.
            ev.sort((a, b) => a.t < b.t ? -1 : a.t > b.t ? 1 : (a.open === b.open ? 0 : a.open ? 1 : -1));
            const open = new Map();
            let cur = 0, peak = 0, at = '', who = [], nOpen = 0, maxOpen = 0, maxOpenAt = '', peakN = 0;
            ev.forEach(x => {
                cur += x.d;
                nOpen += x.open ? 1 : -1;
                if (nOpen > maxOpen) { maxOpen = nOpen; maxOpenAt = x.t; }
                open.set(x.it, (open.get(x.it) || 0) + (x.open ? 1 : -1));
                if (x.open && cur > peak + 1e-6) {
                    peak = cur; at = x.t; peakN = nOpen;      // positions (trades) open at that moment
                    who = [...open].filter(([, n]) => n > 0).map(([k]) => k);
                }
            });
            // Largest single position of the ticked rows (a 3 SuperTrend trade is ≤ its ₹ per trade).
            const maxPos = Math.max(0, ...perRow.map(p => p.max));
            return { peak, at, who, perRow, perDay, maxOpen, maxOpenAt, peakN, maxPos, ...bookStats(list) };
        }
        // The years backtested: the boards' From → To, else the first to the last trade.
        function yearsOf(list) {
            const ents = [].concat(...list.map(it => it.r.book.map(e => String(e[B.entry] || '')))).filter(Boolean).sort();
            return [list.map(it => it.b && it.b.data && it.b.data.start_date).filter(Boolean).sort()[0] || ents[0],
                    list.map(it => it.b && it.b.data && it.b.data.end_date).filter(Boolean).sort().pop() || ents[ents.length - 1]];
        }
        // Net ₹ (after slippage) of the trades entered inside [from, to].
        const netIn = (list, [from, to]) => list.reduce((s, it) => s + it.r.book.reduce((a, e) => {
            const d = String(e[B.entry] || '').slice(0, 10);
            return d >= from && d <= to ? a + eNet(e) : a;
        }, 0), 0);
        function paintCapital() {
            if (!capBox) return;
            const list = picked();
            if (!list.length) { capBox.innerHTML = '<div class="bc-meta">Tick at least one row to see the capital it needs.</div>'; return; }
            const lot = Math.max(1, parseFloat(document.getElementById('pcLotValue')?.value) || 65);
            const c = capitalNeeded(list, lot);
            const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
            const total = c.peak + c.dd;
            const sumMax = c.perRow.reduce((s, p) => s + p.max, 0);
            const stamp = c.at ? c.at.replace('T', ' ') : '—';
            const grows = c.perRow.some(p => p.maxLots > 1);
            const d = c.perDay;
            const [yrFrom, yrTo] = yearsOf(list);
            const card = (l, v, s, cls = '') => `<div class="bc-card ${cls}"><div class="bc-card-l">${l}</div>`
                + `<div class="bc-card-v">${v}</div><div class="bc-card-s">${s}</div></div>`;
            // ⚡ Optimize's columns as cards: avg return a year, the same on the last 3 years, net ÷ DD, score, months +, balance.
            const gross = basisSel && basisSel.value === 'gross';
            const score = window.BtBookScore([].concat(...list.map(it => it.r.book.map(e => [String(e[B.entry] || ''), gross ? eGross(e) : eNet(e)])))
                .sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
            const optCards = window.BtYearReturnCard(card, inr, score.net, total, yrFrom, yrTo)
                + window.BtLast3YearsCard(card, inr, w3 => netIn(list, w3), total, yrFrom, yrTo)
                + window.BtScoreCards(card, inr, score, balanceNow(score));
            // 3 SuperTrend rows are STOCK trades (each ≤ the Investment / Trade box), not option premium.
            if (list.every(it => it.b.data.cost_mult && !it.b.data.options)) {
                capBox.innerHTML = stockCapitalHtml(c, list, inr, card, stamp, optCards);
                if (window.BtFoldH4) window.BtFoldH4(capBox);
                return;
            }
            capBox.innerHTML = '';
            capBox.insertAdjacentHTML('beforeend', `<h4>💰 Capital needed to run these ${list.length} row${list.length > 1 ? 's' : ''} live</h4>
                <div class="bc-cards">
                    ${card('Total capital needed', inr(total), 'premium peak + drawdown buffer', 'bc-total')}
                    ${card('① Premium open at once (peak)', inr(c.peak), `${stamp} · ${c.who.length} position${c.who.length === 1 ? '' : 's'} open`)}
                    ${card('② Drawdown buffer', inr(c.dd), 'worst fall of the merged net book')}
                    ${card('Net P&L of the book', `<span class="${c.net >= 0 ? 'bc-pos' : 'bc-neg'}">${inr(c.net)}</span>`,
                           total > 0 ? `${(c.net / total * 100).toFixed(0)} % on the capital needed` : '')}
                    ${optCards}
                    ${card('Days with a trade', d.days.toLocaleString('en-IN'), `${d.trades.toLocaleString('en-IN')} trades · ${d.days ? (d.trades / d.days).toFixed(2) : '0'} a day on average`)}
                    ${card('Busiest day', d.busy ? `${d.busy.n} trades` : '—', d.busy ? esc(d.busy.day) : '')}
                    ${card('Most open at once', `${c.maxOpen}`, c.maxOpenAt ? esc(c.maxOpenAt.replace('T', ' ')) : '')}
                    ${card('Days 2+ rows traded', d.multi.toLocaleString('en-IN'), d.days ? `${(d.multi / d.days * 100).toFixed(0)} % of trading days` : '')}
                </div>
                <ul class="bc-cap-why">
                    <li><b>Why ①:</b> an option buy is paid in full when it is placed — the broker blocks the whole premium
                        (entry premium × lots × lot size ${lot}). Each ticked row runs as its own algo, so when their trades
                        overlap they all hold premium together. Replaying every trade of the ticked rows, the most open at one
                        moment was <b>${inr(c.peak)}</b> at ${esc(stamp)}${c.who.length ? ` (${c.who.map(it => esc(it.name)).join(', ')})` : ''}.
                        Without that much free cash one of those entries is rejected for margin and the live book is no longer the backtest's.</li>
                    <li><b>Why ②:</b> the merged book once fell <b>${inr(c.dd)}</b> from a high before recovering (net of brokerage).
                        Money lost in that run is money no longer in the account, so the peak premium must still be affordable
                        after it — hence ① + ②.</li>
                    <li><b>Not just the sum:</b> the largest single trade of every ticked row added together is ${inr(sumMax)};
                        ① is ${sumMax > c.peak ? 'smaller because those rows never all held their biggest trade at the same moment'
                        : 'the same because those trades did overlap'}.</li>
                    <li><b>Assumes</b> today's lot size (${lot}, the Lot value box) and the lots each trade was booked with${grows
                        ? ' — some rows were booked with more than 1 lot (compounding), and those trades are counted at their booked size' : ' (1 lot)'};
                        a brokerage/charges allowance is already inside ② as the book is net. Option buying needs no SPAN margin
                        beyond the premium.</li>
                </ul>
                <div class="bc-scroll" style="margin-top:8px"><table class="bc-tbl">
                    <thead><tr><th>Trades that day</th><th>Days</th><th>Share of days</th></tr></thead>
                    <tbody>${['1', '2', '3', '4 or more'].map((l, i) => `<tr><td>${l}</td><td>${d.hist[i].toLocaleString('en-IN')}</td>`
                        + `<td>${d.days ? (d.hist[i] / d.days * 100).toFixed(1) : '0'} %</td></tr>`).join('')}</tbody>
                </table></div>`);
            if (window.BtFoldH4) window.BtFoldH4(capBox);
        }
        // The capital panel for stock rows: each trade buys ≤ ₹ per trade of one stock (delivery), and
        // a row takes many stocks at once — one open trade per stock — so the money needed is how many
        // stocks are held together × what each one cost, plus the drawdown.
        function stockCapitalHtml(c, list, inr, card, stamp, optCards) {
            const d = c.perDay;
            const per = inr(c.maxPos);
            return `<h4>💰 Capital needed to run these ${list.length} row${list.length > 1 ? 's' : ''} live — stock trades</h4>
                <div class="bc-cards">
                    ${card('Total capital needed', inr(c.peak + c.dd), 'money in stocks at the peak + drawdown buffer', 'bc-total')}
                    ${card('① Stocks held at once (peak ₹)', inr(c.peak), `${c.peakN} positions open · ${esc(stamp)}`)}
                    ${card('Most positions open at once', `${c.maxOpen}`, c.maxOpenAt ? `each ≤ ${per} · ${esc(c.maxOpenAt.replace('T', ' '))}` : '')}
                    ${card('② Drawdown buffer', inr(c.dd), 'worst fall of the merged net book')}
                    ${card('Net P&L of the book', `<span class="${c.net >= 0 ? 'bc-pos' : 'bc-neg'}">${inr(c.net)}</span>`,
                           c.peak + c.dd > 0 ? `${(c.net / (c.peak + c.dd) * 100).toFixed(0)} % on the capital needed` : '')}
                    ${optCards}
                </div>
                <ul class="bc-cap-why">
                    <li><b>Each entry</b> buys whole shares for at most ${per} (the Investment / Trade box), so no single position is bigger than that.</li>
                    <li><b>But many are open together:</b> a row takes one trade per stock, across every F&amp;O stock, and a trade is held
                        until a daily close beyond the (10,4) line — often weeks. At the peak, ${esc(stamp)}, <b>${c.peakN} stocks</b> were held at once
                        (${inr(c.peak)} in all${list.length > 1 ? ', across the ticked rows' : ''}); the most ever open together was <b>${c.maxOpen}</b>.
                        Without that much cash, later entries cannot be bought and the live book is no longer the backtest's.</li>
                    <li><b>② Drawdown:</b> the merged book once fell ${inr(c.dd)} from a high (net of charges), so the peak must still be
                        affordable after it — hence ① + ②.</li>
                    <li>To run with less money, lower Investment / Trade (each position shrinks) — the number of stocks held at once stays the same.</li>
                </ul>
                <h4 style="margin-top:14px">📅 Entries per day</h4>
                <div class="bc-cards">
                    ${card('Days with an entry', d.days.toLocaleString('en-IN'), `${d.trades.toLocaleString('en-IN')} entries · ${d.days ? (d.trades / d.days).toFixed(2) : '0'} a day on average`)}
                    ${card('Busiest day', d.busy ? `${d.busy.n} entries` : '—', d.busy ? esc(d.busy.day) : '')}
                </div>
                <div class="bc-scroll" style="margin-top:8px"><table class="bc-tbl">
                    <thead><tr><th>Entries that day</th><th>Days</th><th>Share of days</th></tr></thead>
                    <tbody>${['1', '2', '3', '4 or more'].map((l, i) => `<tr><td>${l}</td><td>${d.hist[i].toLocaleString('en-IN')}</td>`
                        + `<td>${d.days ? (d.hist[i] / d.days * 100).toFixed(1) : '0'} %</td></tr>`).join('')}</tbody>
                </table></div>`;
        }
        capBtn?.addEventListener('click', () => {
            capOpen = !capOpen;
            capBtn.classList.toggle('on', capOpen);
            if (capBox) capBox.style.display = capOpen ? '' : 'none';
            if (capOpen) { rows(); paintCapital(); }
        });

        // One book from several rows' trades, merged in entry order — on NET ₹, whatever the P&L box shows.
        function bookStats(list) {
            const all = [].concat(...list.map(it => it.r.book)).sort((a, b) => a[B.entry] < b[B.entry] ? -1 : a[B.entry] > b[B.entry] ? 1 : 0);
            let cum = 0, peak = 0, dd = 0;
            all.forEach(e => { cum += eNet(e); peak = Math.max(peak, cum); dd = Math.max(dd, peak - cum); });
            return { net: cum, dd, score: dd > 0 ? cum / dd : (cum > 0 ? Infinity : 0) };
        }

        // ⚡ Optimize: every combination of rows (a beam search when there are too many), on the P&L
        // box's basis. Kept: combinations whose merged book wins ≥ the Win % box. Listed: the ones no
        // other beats on both net and max drawdown, lowest drawdown first. Ticked: the Pick box's choice
        // (highest net by default) inside the Max DD box.
        // The template carries both; a server still serving the older template gets them from here.
        let optOut = document.getElementById('sbrCombOptOut');
        if (!optOut && note) {
            optOut = document.createElement('div');
            optOut.id = 'sbrCombOptOut';
            note.after(optOut);
        }
        let minWinIn = document.getElementById('sbrCombMinWin');
        if (!minWinIn && optBtn) {
            const lab = document.createElement('label');
            lab.title = 'Only combinations whose merged book wins at least this share of its trades are kept';
            lab.innerHTML = 'Win % ≥ <input type="number" id="sbrCombMinWin" value="40" min="0" max="100" step="1" style="width:52px">';
            optBtn.before(lab);
            minWinIn = lab.querySelector('input');
        }
        // Which qualifying combination is ticked: Balanced (default — net, drawdown and win rate scored
        // together), the highest net, the best net ÷ DD, the lowest DD or the highest win rate — inside the
        // Max DD box when it is filled.
        let pickSel = document.getElementById('sbrCombPick'), maxDDIn = document.getElementById('sbrCombMaxDD');
        if (!pickSel && optBtn) {
            const lab = document.createElement('label');
            lab.title = 'Which of the qualifying combinations Optimize ticks';
            lab.innerHTML = 'Pick <select id="sbrCombPick"><option value="balanced">Balanced</option><option value="net">Highest net</option>'
                + '<option value="ratio">Best score</option><option value="dd">Lowest DD</option>'
                + '<option value="win">Highest win %</option><option value="months">Most months positive</option></select>';
            optBtn.before(lab);
            pickSel = lab.querySelector('select');
        }
        if (!maxDDIn && optBtn) {
            const lab = document.createElement('label');
            lab.title = 'Only combinations whose max drawdown is at most this many ₹ (empty = any)';
            lab.innerHTML = 'Max DD ≤ ₹<input type="number" id="sbrCombMaxDD" min="0" step="1000" placeholder="any" style="width:90px">';
            optBtn.before(lab);
            maxDDIn = lab.querySelector('input');
            // A drawdown budget by default (₹1 L): net ÷ DD alone grows with every row added, so without
            // a cap the best ratio is always a big book with a lakhs-deep drawdown. Remembered per browser.
            const savedDD = localStorage.getItem('bt_comb_max_dd');
            maxDDIn.value = savedDD === null ? '100000' : savedDD;
            maxDDIn.addEventListener('change', () => localStorage.setItem('bt_comb_max_dd', maxDDIn.value || ''));
        }
        let optRunning = false, optFront = [];
        // The last search's Balance scale, for the 💰 panel's card: good only for the sweep, P&L basis and slippage it ran on.
        let optScale = null;
        const optStamp = () => [(basisSel && basisSel.value) || 'net', slip()].join('|');
        function balanceNow(s) {
            if (!optScale || !optFront.length || optScale.at !== optStamp()) return null;
            const hit = optFront.find(c => c.list.length === picks.size && c.list.every(it => picks.has(it.r)));
            return { bal: hit ? hit.bal : optScale.of(s, true), of: optScale.n, listed: !!hit };
        }
        const inr0 = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v)).toLocaleString('en-IN');
        // Rows with the same trades (a ★ Default that is also a ranked row, two settings that never
        // differ) are one candidate; a row that lost money on its own is left out.
        function candidates(list, gross) {
            const sig = new Set(), cand = [];
            let twins = 0, losers = 0;
            list.forEach(it => {
                const trades = it.r.book.map(e => [e[B.entry], gross ? eGross(e) : eNet(e)]);
                const net = trades.reduce((s, x) => s + x[1], 0);
                const k = trades.length + '|' + trades[0][0] + '|' + trades[trades.length - 1][0] + '|' + net.toFixed(2);
                if (sig.has(k)) { twins++; return; }
                sig.add(k);
                if (!(net > 0)) { losers++; return; }
                cand.push({ it, trades });
            });
            return { cand, twins, losers };
        }
        // Score = recovery factor (net ÷ max DD) × (win % ÷ 50) — the Find Best Params board's own
        // ranking: win rate and net up, drawdown down, in one number.
        const ratioOf = (c) => c.dd > 0 ? c.net / c.dd : Infinity;
        const scoreOf = (c) => ratioOf(c) * (c.wins / c.n * 100) / 50;
        // The marks on a front (lowest DD first) and the combination the Pick box ticks, inside the Max DD box.
        function pickFrom(front, capDD, mode) {
            const pool = front.filter(c => !(capDD > 0) || c.dd <= capDD);
            // Every mark is read inside the Max DD budget (the lowest DD is the front's first either way).
            const marks = pool.length ? pool : front;
            const best = marks.reduce((a, c) => scoreOf(c) > scoreOf(a) ? c : a);
            const lowDD = front[0], hiNet = marks.reduce((a, c) => c.net > a.net ? c : a);
            // Balance (0-100): each aim scaled 0 → 1 across the qualifying combinations — net (more is
            // better), max DD (less is better), win % (more is better), share of months positive (more is better,
            // since 2026-12-07) — and averaged with equal weight.
            const balOf = window.BtBalance(marks);
            front.forEach(c => { c.bal = balOf(c); });
            const top = (f) => pool.reduce((a, c) => f(c) > f(a) ? c : a);
            const chosen = !pool.length ? null
                : mode === 'ratio' ? top(scoreOf)
                : mode === 'dd' ? pool[0]
                : mode === 'win' ? top(c => c.win + c.net / 1e12)
                : mode === 'net' ? top(c => c.net)
                // most months positive; among equals the best score (net ÷ DD × win % ÷ 50)
                : mode === 'months' ? top(c => (c.upPct || 0) * 1e6 + Math.min(scoreOf(c), 1e5))
                : top(c => c.bal);
            const balTop = pool.length ? top(c => c.bal) : null;
            const hiWin = marks.reduce((a, c) => c.win > a.win ? c : a);
            const hiUp = marks.reduce((a, c) => (c.upPct || 0) * 1e6 + Math.min(scoreOf(c), 1e5)
                                              > (a.upPct || 0) * 1e6 + Math.min(scoreOf(a), 1e5) ? c : a);
            return { pool, chosen, best, lowDD, hiNet, hiWin, hiUp, balTop, balOf, scaled: marks.length };
        }
        async function optimize() {
            if (optRunning) return;
            if (optOut) optOut.innerHTML = '';
            if (!items.length) { note.textContent = 'No row of this run carries its trades — run Find Best Params again.'; return; }
            const gross = basisSel && basisSel.value === 'gross';
            const minWin = Math.max(0, Math.min(100, parseFloat(minWinIn && minWinIn.value) || 0));
            const { cand, twins, losers } = candidates(items, gross);
            if (!cand.length) { note.textContent = 'No row made a net profit — nothing to combine.'; return; }
            optRunning = true;
            optScale = null;
            const stamp = optStamp();
            if (optBtn) optBtn.disabled = true;
            let res;
            try {
                res = await window.BtCombSearch(cand, { minWin, onProgress: (d, of) => {
                    note.textContent = `⚡ Searching ${cand.length} rows… ${Math.round(d / of * 100)} %`;
                } });
            } finally {
                optRunning = false;
                if (optBtn) optBtn.disabled = false;
            }
            const how = (res.exhaustive ? `checked all ${res.combos.toLocaleString('en-IN')} combinations of ${cand.length} rows`
                       : `${cand.length} rows are too many to check every combination (2^${cand.length}); a beam search checked `
                         + `${res.evals.toLocaleString('en-IN')} of them`)
                + (twins ? ` · ${twins} duplicate row${twins > 1 ? 's' : ''} counted once` : '')
                + (losers ? ` · ${losers} losing row${losers > 1 ? 's' : ''} left out` : '');
            optFront = res.front.map(c => ({ ...c, list: c.idx.map(j => cand[j].it) }));
            if (!optFront.length) {
                note.textContent = `⚡ Optimize ${how}. None wins ${minWin} % of its trades: a merged book's win rate is the `
                    + `trade-weighted average of its rows', so it can never beat the best single row — here ${res.maxWin.toFixed(1)} %. `
                    + `Lower the Win % box to ${Math.floor(res.maxWin)} or below. Nothing was re-ticked.`;
                return;
            }
            const ratio = ratioOf, score = scoreOf;
            const capDD = parseFloat(maxDDIn && maxDDIn.value);
            const mode = (pickSel && pickSel.value) || 'balanced';
            const { pool, chosen, best, lowDD, hiNet, hiWin, hiUp, balTop, balOf, scaled } = pickFrom(optFront, capDD, mode);
            optScale = { at: stamp, of: balOf, n: scaled };
            const modeTxt = { balanced: 'the best balance of net, drawdown, win rate and positive months', net: 'the highest net',
                              ratio: 'the best score (net ÷ DD × win % ÷ 50)', dd: 'the lowest drawdown', win: 'the highest win rate',
                              months: 'the most months positive (then the best score)' }[mode];
            const upTxt = (c) => `${c.up}/${c.mo} months positive`;
            note.textContent = `⚡ Optimize ${how}. ${optFront.length} combination${optFront.length > 1 ? 's' : ''} win ≥ ${minWin} % `
                + `and are not beaten on net, drawdown, win rate AND positive months together by another — listed below, lowest drawdown first`
                + (capDD > 0 ? `; ${pool.length} of them have max DD ≤ ${inr0(capDD)} and every mark is chosen among those. ` : '. ')
                + (chosen ? `Ticked: ${modeTxt}${capDD > 0 ? ` with max DD ≤ ${inr0(capDD)}` : ''} — net ${inr0(chosen.net)}, `
                            + `DD ${inr0(chosen.dd)}, win ${(chosen.wins / chosen.n * 100).toFixed(1)} %, ${upTxt(chosen)}.`
                          : `None has a max DD ≤ ${inr0(capDD)} (the lowest is ${inr0(lowDD.dd)}) — raise the Max DD box. Nothing was re-ticked.`);
            // A long front is thinned for the table; the marked ones always stay.
            let show = optFront;
            if (show.length > 15) {
                const keep = new Set([best, lowDD, hiNet, hiWin, hiUp, chosen].filter(Boolean));
                [...optFront].sort((a, b) => b.bal - a.bal).slice(0, 5).forEach(c => keep.add(c));
                const step = (show.length - 1) / 11;
                for (let i = 0; i < 12; i++) keep.add(show[Math.round(i * step)]);
                show = show.filter(c => keep.has(c));
            }
            // 💰 Total capital needed of each listed set — the 💰 panel's own figure: the most premium open at once
            // (replaying every trade of the set) + the merged net book's worst drawdown.
            const capLot = Math.max(1, parseFloat(document.getElementById('pcLotValue')?.value) || 65);
            show.forEach(c => { if (c.cap === undefined) { const k = capitalNeeded(c.list, capLot); c.cap = k.peak + k.dd; } });
            // 📈 Avg return a year of each set — the 💰 panel's card: net ÷ the years backtested ÷ capital needed.
            const yrCell = (c) => {
                const [f, t] = yearsOf(c.list);
                const r = window.BtYearReturn ? window.BtYearReturn(c.net, c.cap, f, t) : null;
                return r ? `<span title="${inr0(r.perYear)} a year (net ÷ ${r.yrs.toFixed(1)} yrs) ÷ capital ${inr0(c.cap)}">${r.x.toFixed(2)}× · ${(r.x * 100).toFixed(0)} %</span>` : '–';
            };
            // …and on the last 3 years only (as of today, inside the boards' range): those trades' net ÷ those years ÷ capital.
            const yr3Cell = (c) => {
                const [f, t] = yearsOf(c.list);
                const w3 = window.BtLast3Years ? window.BtLast3Years(f, t) : null;
                if (!w3) return '–';
                const net3 = netIn(c.list, w3);
                const r = window.BtYearReturn(net3, c.cap, w3[0], w3[1]);
                return r ? `<span title="${inr0(net3)} net from ${w3[0]} to ${w3[1]} = ${inr0(r.perYear)} a year (÷ ${r.yrs.toFixed(1)} yrs) ÷ capital ${inr0(c.cap)}">${r.x.toFixed(2)}× · ${(r.x * 100).toFixed(0)} %</span>` : '–';
            };
            if (optOut) optOut.innerHTML = `<div class="bc-scroll" style="margin:0 0 10px"><table class="bc-tbl">
                <thead><tr><th></th><th title="How many strategies the set ticks — hover a count for their names">Rows</th><th>Trades</th><th>Win %</th><th>Net ₹</th><th>Max DD ₹</th><th title="💰 Total capital needed to run the set live: the most premium open at once + its drawdown buffer (as the 💰 panel)">Capital ₹</th><th title="Net ÷ the years backtested = P&amp;L a year, ÷ Capital ₹ — as the 💰 panel's Avg return a year card">Avg return a year</th><th title="The same on the last 3 years only (as of today): net of the trades entered since then ÷ those years ÷ Capital ₹">Return a year · last 3 yrs</th><th>Net ÷ DD</th><th title="Net ÷ max DD × win % ÷ 50 — the ⭐ mark">Score</th><th title="Months with a positive net, of the months the book traded in (the Month by month table)">Months +</th><th title="Net, max drawdown, win % and months positive each scaled 0-1 across the qualifying combinations, averaged">Balance</th><th></th></tr></thead>
                <tbody>${show.map(c => `<tr${c === chosen ? ' style="font-weight:600;background:rgba(22,163,74,.08)"' : ''}>
                    <td>${[c === chosen ? '✔ ticked' : '', c === balTop ? '🎯 balanced' : '', c === lowDD ? '🛡 lowest DD' : '',
                           c === best ? '⭐ best score' : '', c === hiNet ? '💰 highest net' : '',
                           c === hiWin ? '🏹 highest win %' : '', c === hiUp ? '🗓 most months +' : ''].filter(Boolean).join('<br>')}</td>
                    <td title="${c.list.map(it => esc(it.name + ' · ' + it.label)).join('\n')}" style="cursor:help">${c.list.length}</td>
                    <td>${c.n}</td><td>${(c.wins / c.n * 100).toFixed(1)}</td>
                    <td class="bc-pos">${inr0(c.net)}</td><td class="bc-neg">${inr0(c.dd)}</td><td>${inr0(c.cap)}</td><td>${yrCell(c)}</td><td>${yr3Cell(c)}</td>
                    <td>${ratio(c) === Infinity ? '∞' : ratio(c).toFixed(2)}</td><td>${score(c) === Infinity ? '∞' : score(c).toFixed(2)}</td><td title="${c.up} of ${c.mo} months">${c.mo ? `${c.up}/${c.mo} · ${(c.upPct || 0).toFixed(0)} %` : '–'}</td><td>${c.bal.toFixed(0)}</td>
                    <td><button type="button" class="bc-run" data-front="${optFront.indexOf(c)}">Tick these</button></td></tr>`).join('')}</tbody>
                </table></div>`;
            if (chosen) picks = new Set(chosen.list.map(it => it.r));
            paint();
        }
        optOut?.addEventListener('click', (e) => {
            const b = e.target.closest('[data-front]');
            const c = b && optFront[+b.dataset.front];
            if (!c) return;
            picks = new Set(c.list.map(it => it.r));
            paint();
        });

        // ⚖ vs Live rows — a popup of its own: EXISTING (the rows already live on /algo for this board's index — its group's
        // 🧲 / 🌀 / 🟢 rows, backtested on the board's dates exactly as they trade live, no premium stop) against NEW (the rows
        // ticked here, or a ⚡ best set). Every figure of the Combined report and of 💰 Capital needed side by side, the
        // change, which side is better, both equity curves, by year and month by month. The live rows are also added to this
        // popup as one more board, so ⚡ Optimize can search old and new together.
        let cmpBtn = document.getElementById('sbrCombCompare');
        if (!cmpBtn && optBtn) {
            cmpBtn = document.createElement('button');
            cmpBtn.type = 'button';
            cmpBtn.id = 'sbrCombCompare';
            cmpBtn.className = 'bc-run bc-run-alt';
            cmpBtn.textContent = '⚖ vs Live rows';
            cmpBtn.title = 'Compare the rows already live on /algo for this index (Existing) with the rows ticked here (New), '
                + 'figure by figure, on the board\'s dates';
            optBtn.after(cmpBtn);
        }
        let cmpRunning = false, cmpModal = null, cmpChart = null, cmpSrc = null;
        const cmpCache = new Map();        // the ⚡ best sets, by the boxes they were searched under
        const mainBoard = () => boards.find(b => !b.live && !b.ext);
        const liveItems = () => items.filter(it => it.b.live), newItems = () => items.filter(it => !it.b.live && !it.b.ext);
        function syncCmpBtn() {
            const d = mainBoard() && mainBoard().data;
            if (cmpBtn) cmpBtn.style.display = d && LIVE_STRATS.includes(d.strategy) && window.BtLiveRows ? '' : 'none';
        }
        const itName = (it) => it.b.live ? `Live ${it.tag}` : (boards.filter(b => !b.live).length > 1 ? it.name : it.tag);

        // Every figure of one side's merged book: the Combined report's cards (same definitions), its capital need,
        // and the book by year and by month.
        function cmpStats(list, gross, lot) {
            const rows = [];
            list.forEach(it => it.r.book.forEach(e => {
                const g = Number(e[B.gross]) || 0, nb = Number(e[B.net]) || 0, sl = slip();
                rows.push({ entry: String(e[B.entry] || ''), net: (gross ? g : nb) - sl, gross: g, nb, brok: g - nb, slip: sl, who: itName(it) });
            }));
            rows.sort((a, b) => a.entry < b.entry ? -1 : a.entry > b.entry ? 1 : 0);
            const s = { rows: list.length, n: rows.length, wins: 0, losses: 0, net: 0, gross: 0, brok: 0, gp: 0, gl: 0,
                        peak: 0, dd: 0, ddDays: 0, winStreak: 0, lossStreak: 0, best: null, worst: null,
                        months: new Map(), years: new Map(), days: new Map() };
            let w = 0, l = 0, cum = 0, peakIdx = -1;
            rows.forEach((r, i) => {
                s.net += r.net; s.gross += r.gross; s.brok += r.brok;
                if (r.net > 0) { s.wins++; s.gp += r.net; w++; l = 0; }
                else if (r.net < 0) { s.losses++; s.gl += -r.net; l++; w = 0; }
                else { w = l = 0; }
                s.winStreak = Math.max(s.winStreak, w); s.lossStreak = Math.max(s.lossStreak, l);
                cum += r.net;
                if (cum > s.peak) { s.peak = cum; peakIdx = i; }
                if (s.peak - cum > s.dd) {
                    s.dd = s.peak - cum;
                    s.ddDays = new Set(rows.slice(peakIdx + 1, i + 1).map(x => x.entry.slice(0, 10))).size;
                }
                if (!s.best || r.net > s.best.net) s.best = r;
                if (!s.worst || r.net < s.worst.net) s.worst = r;
                const add = (m, k) => { const v = m.get(k) || { net: 0, n: 0, wins: 0 }; v.net += r.net; v.n++; if (r.net > 0) v.wins++; m.set(k, v); };
                add(s.months, r.entry.slice(0, 7)); add(s.years, r.entry.slice(0, 4)); add(s.days, r.entry.slice(0, 10));
            });
            s.winRate = s.n ? s.wins / s.n * 100 : 0;
            s.pf = s.gl > 0 ? s.gp / s.gl : (s.gp > 0 ? Infinity : 0);
            s.avgWin = s.wins ? s.gp / s.wins : 0;
            s.avgLoss = s.losses ? -s.gl / s.losses : 0;
            s.ret = s.dd > 0 ? s.net / s.dd : null;
            s.score = s.dd > 0 ? s.net / s.dd * s.winRate / 50 : null;
            const pos = (m) => [...m.values()].filter(v => v.net > 0).length;
            s.upMonths = pos(s.months); s.upYears = pos(s.years); s.upDays = pos(s.days);
            s.worstMonth = Math.min(0, ...[...s.months.values()].map(v => v.net));
            s.worstDay = Math.min(0, ...[...s.days.values()].map(v => v.net));
            const c = list.length ? capitalNeeded(list, lot) : null;
            if (c) {
                s.capPeak = c.peak; s.capDD = c.dd; s.capTotal = c.peak + c.dd;
                s.capRet = s.capTotal > 0 ? c.net / s.capTotal * 100 : null;
                s.maxOpen = c.maxOpen; s.busy = c.perDay.busy; s.multiDays = c.perDay.multi;
            }
            s.curve = rows;
            return s;
        }

        // ⚡ best set of `list` under the popup's Win % / Pick / Max DD boxes. A set needs a real sample: at least 30
        // trades, or a quarter of all the rows' trades when they have fewer than 120 — else a single one-trade row with
        // no drawdown is "best" at an infinite score.
        async function bestSet(list, label, say) {
            const gross = basisSel && basisSel.value === 'gross';
            const minWin = Math.max(0, Math.min(100, parseFloat(minWinIn && minWinIn.value) || 0));
            const capDD = parseFloat(maxDDIn && maxDDIn.value);
            const mode = (pickSel && pickSel.value) || 'balanced';
            const key = [label, gross, minWin, capDD, mode, list.length, liveBoard && liveBoard.for === (mainBoard() || {}).data].join('|');
            if (cmpCache.has(key)) return cmpCache.get(key);
            const { cand } = candidates(list, gross);
            if (!cand.length) return { none: 'no row made a net profit' };
            const allN = cand.reduce((a, c) => a + c.trades.length, 0);
            const minN = Math.min(30, Math.ceil(allN / 4));
            const res = await window.BtCombSearch(cand, { minWin, onProgress: (k, of) =>
                say(`⚡ Searching the best set of ${esc(label)} (${cand.length} rows)… ${Math.round(k / of * 100)} %`) });
            const front = res.front.filter(c => c.n >= minN).map(c => ({ ...c, list: c.idx.map(j => cand[j].it) }));
            let out;
            if (!front.length) out = { none: `no set of ${minN}+ trades wins ${minWin} % (best single row ${res.maxWin.toFixed(1)} %)` };
            else {
                const { chosen } = pickFrom(front, capDD, mode);
                out = chosen ? { list: chosen.list } : { none: `no set has max DD ≤ ${inr0(capDD)}` };
            }
            cmpCache.set(key, out);
            return out;
        }

        function buildCmp() {
            cmpModal = document.createElement('div');
            cmpModal.className = 'bt-modal-overlay bc-overlay';
            cmpModal.style.display = 'none';
            cmpModal.innerHTML = `<div class="bt-modal-box bc-box">
                <div class="bt-modal-hdr">
                  <div class="bt-modal-hdr-text">
                    <div class="bt-modal-title">⚖ Existing vs New</div>
                    <div class="bt-modal-subtitle" id="sbrCmpSub"></div>
                  </div>
                  <div class="bc-dates">
                    <label title="The rows already live on /algo for this index">Existing <select id="sbrCmpOld">
                      <option value="all">All live rows</option><option value="best">Live rows · ⚡ best set</option></select></label>
                    <label title="What to compare them with">New <select id="sbrCmpNew">
                      <option value="ticked">Rows ticked in Best Params</option><option value="best">New rows · ⚡ best set</option>
                      <option value="mix">Live + new rows · ⚡ best set</option></select></label>
                  </div>
                  <button class="bt-modal-close" type="button" data-cmp-close>✕</button>
                </div>
                <div class="bt-modal-body bc-body" id="sbrCmpBody"></div>
              </div>`;
            document.body.appendChild(cmpModal);
            const close = () => {
                cmpModal.style.display = 'none';
                if (modal.style.display === 'none') document.body.style.overflow = '';
            };
            cmpModal.addEventListener('click', (e) => {
                if (e.target === cmpModal || e.target.closest('[data-cmp-close]')) close();
                const t = e.target.closest('[data-cmp-tick]');
                if (t && cmpModal._sides) {
                    const side = cmpModal._sides[t.dataset.cmpTick];
                    if (side && side.list) { picks = new Set(side.list.map(it => it.r)); paint(); close(); }
                }
            });
            // Esc closes this popup only, not the Best Params one underneath.
            window.addEventListener('keydown', (e) => {
                if (e.key === 'Escape' && cmpModal.style.display !== 'none') { e.stopPropagation(); close(); }
            }, true);
            cmpModal.querySelectorAll('select').forEach(sel => sel.addEventListener('change', () => paintCmp()));
        }

        async function compareLive() {
            if (cmpRunning) return;
            const main = mainBoard(), d = main && main.data;
            if (!cmpModal) buildCmp();
            const body = document.getElementById('sbrCmpBody');
            const say = (html) => { body.innerHTML = `<div class="bc-note" style="padding:14px">${html}</div>`; };
            cmpModal.style.display = 'flex';
            document.body.style.overflow = 'hidden';
            const src = d && window.BtLiveRows && window.BtLiveRows(d.strategy, d.symbol || 'NIFTY');
            if (!src) { say('This board\'s strategy has no rows live on /algo to compare with.'); return; }
            const sym = d.symbol || 'NIFTY', from = d.start_date, to = d.end_date;
            if (!from || !to) { say('This board carries no date range — run Find Best Params again.'); return; }
            cmpRunning = true;
            if (cmpBtn) { cmpBtn.disabled = true; cmpBtn.textContent = '⚖ Working…'; }
            try {
                if (!liveBoard || liveBoard.for !== d) {
                    say(`Backtesting the live ${esc(src.name)} ${esc(sym)} rows on ${esc(from)} → ${esc(to)}…`);
                    const got = await src.fetch(from, to, (i, n, def, prog) => say(`Backtesting the live ${esc(src.name)} `
                        + `${esc(sym)} rows on ${esc(from)} → ${esc(to)}: <b>${i + 1} of ${n}</b> · ${esc(def.name)}`
                        + (prog && prog.total ? ` · pricing ${prog.done}/${prog.total}` : '')
                        + '…<br><small>Each row is a full backtest, as on its own Combined popup; the next ⚖ reuses them.</small>'));
                    if (!got.length) { say(`${esc(src.name)} has no ${esc(sym)} rows live on /algo — nothing to compare with.`); return; }
                    const results = got.filter(g => g.status === 'done' && g.rows.length).map((g, i) => {
                        const book = g.rows.map(t => [t.entry, t.exit, t.side, t.strike, t.ep, t.xp, t.lots, t.reason, t.gross, t.nb]);
                        return { book, total_trades: book.length, net_rs: book.reduce((a, e) => a + (Number(e[9]) || 0), 0),
                                 _tag: '#' + ((g.name.match(/^(\d+)\./) || [])[1] || i + 1),
                                 _label: g.name.replace(/^\d+\.\s*/, ''), _from: g.from };
                    });
                    liveBoard = { for: d, failed: got.filter(g => g.status !== 'done'),
                                  board: { live: true, color: '#475569', name: `${src.name} live · ${sym}`,
                                           data: { strategy: d.strategy, symbol: sym, live: true, results } } };
                    cmpSrc = src;
                    const before = new Set(picks);
                    collect();
                    picks = before;                 // loading the live rows ticks nothing by itself
                    paint();
                }
                await paintCmp();
            } catch (e) {
                say(`⚖ Failed: ${esc(e.message || String(e))}`);
                console.error(e);
            } finally {
                cmpRunning = false;
                if (cmpBtn) { cmpBtn.disabled = false; cmpBtn.textContent = '⚖ vs Live rows'; }
            }
        }

        async function paintCmp() {
            if (!cmpModal || !liveBoard) return;
            const body = document.getElementById('sbrCmpBody');
            const say = (html) => { body.innerHTML = `<div class="bc-note" style="padding:14px">${html}</div>`; };
            const gross = basisSel && basisSel.value === 'gross';
            const lot = Math.max(1, parseFloat(document.getElementById('pcLotValue')?.value) || 65);
            const oldMode = document.getElementById('sbrCmpOld').value, newMode = document.getElementById('sbrCmpNew').value;
            const lv = liveItems(), nw = newItems();
            const O = oldMode === 'best' ? await bestSet(lv, 'live rows', say) : { list: lv };
            const N = newMode === 'ticked' ? { list: picked().filter(it => !it.b.live), none: 'nothing is ticked in Best Params — tick rows (or ⚡ Optimize), or pick a ⚡ best set above' }
                    : newMode === 'best' ? await bestSet(nw, 'new rows', say) : await bestSet(items, 'live + new rows', say);
            const d = liveBoard.for;
            document.getElementById('sbrCmpSub').textContent = `${liveBoard.board.name} · ${d.start_date} → ${d.end_date} · `
                + `${gross ? 'gross' : 'net of brokerage'} · ₹ at the lots each trade was booked × lot ${lot}`;
            const so = O.list && O.list.length ? cmpStats(O.list, gross, lot) : null;
            const sn = N.list && N.list.length ? cmpStats(N.list, gross, lot) : null;
            cmpModal._sides = { old: O, new: N };
            if (cmpChart) { cmpChart.destroy(); cmpChart = null; }
            if (!so || !sn) {
                say(`${!so ? `Existing: ${esc(O.none || 'no live row ran')}. ` : ''}${!sn ? `New: ${esc(N.none || 'no rows')}.` : ''}`);
                return;
            }
            const inr = (v, sign) => v == null ? '—' : (v < 0 ? '−₹' : (sign && v > 0 ? '+₹' : '₹')) + Math.abs(Math.round(v)).toLocaleString('en-IN');
            const num = (v, dp = 2) => v == null ? '—' : v === Infinity ? '∞' : v.toFixed(dp);
            const pct = (v) => v == null ? '—' : v.toFixed(1) + ' %';
            const of = (a, b) => `${a} / ${b}`;
            // [label, value(s), shown(s), better: +1 more is better, −1 less is better, 0 = not judged, delta(o, n) → text]
            const M = [
                ['Rows', s => s.rows, s => s.rows, 0],
                [gross ? 'Gross P&L' : 'Net P&L', s => s.net, s => inr(s.net, true), 1, 'inr'],
                [gross ? 'Net P&L' : 'Gross P&L', s => gross ? s.gross - s.brok : s.gross, s => inr(gross ? s.gross - s.brok : s.gross, true), 1, 'inr'],
                ['Brokerage', s => s.brok, s => inr(-s.brok), -1, 'inr'],
                ['Trades', s => s.n, s => s.n, 0, 'n'],
                ['Wins · losses', s => s.wins, s => `${s.wins} · ${s.losses}`, 0],
                ['Win rate', s => s.winRate, s => pct(s.winRate), 1, 'pp'],
                ['Profit factor', s => s.pf, s => num(s.pf), 1, 'x'],
                ['Max drawdown', s => s.dd, s => inr(-s.dd), -1, 'inr'],
                ['Drawdown days', s => s.ddDays, s => s.ddDays, -1, 'n'],
                ['Return ÷ drawdown', s => s.ret, s => num(s.ret), 1, 'x'],
                ['Score (net ÷ DD × win % ÷ 50)', s => s.score, s => num(s.score), 1, 'x'],
                ['Avg win', s => s.avgWin, s => inr(s.avgWin, true), 1, 'inr'],
                ['Avg loss', s => s.avgLoss, s => inr(s.avgLoss), 1, 'inr'],
                ['Avg per trade', s => s.n ? s.net / s.n : 0, s => inr(s.n ? s.net / s.n : 0, true), 1, 'inr'],
                ['Best trade', s => s.best.net, s => `${inr(s.best.net, true)}<br><small>${esc(s.best.entry.slice(0, 10))} · ${esc(s.best.who)}</small>`, 1, 'inr'],
                ['Worst trade', s => s.worst.net, s => `${inr(s.worst.net)}<br><small>${esc(s.worst.entry.slice(0, 10))} · ${esc(s.worst.who)}</small>`, 1, 'inr'],
                ['Worst day', s => s.worstDay, s => inr(s.worstDay), 1, 'inr'],
                ['Worst month', s => s.worstMonth, s => inr(s.worstMonth), 1, 'inr'],
                ['Win streak (best)', s => s.winStreak, s => s.winStreak, 1, 'n'],
                ['Loss streak (worst)', s => s.lossStreak, s => s.lossStreak, -1, 'n'],
                ['Positive days', s => s.days.size ? s.upDays / s.days.size * 100 : 0, s => `${of(s.upDays, s.days.size)} <small>(${pct(s.days.size ? s.upDays / s.days.size * 100 : 0)})</small>`, 1, 'pp'],
                ['Positive months', s => s.months.size ? s.upMonths / s.months.size * 100 : 0, s => `${of(s.upMonths, s.months.size)} <small>(${pct(s.months.size ? s.upMonths / s.months.size * 100 : 0)})</small>`, 1, 'pp'],
                ['Positive years', s => s.years.size ? s.upYears / s.years.size * 100 : 0, s => of(s.upYears, s.years.size), 1, 'pp'],
                ['💰 Total capital needed', s => s.capTotal, s => inr(s.capTotal), -1, 'inr'],
                ['① Premium open at once (peak)', s => s.capPeak, s => inr(s.capPeak), -1, 'inr'],
                ['② Drawdown buffer', s => s.capDD, s => inr(s.capDD), -1, 'inr'],
                ['Return on capital needed', s => s.capRet, s => pct(s.capRet), 1, 'pp'],
                ['Days with a trade', s => s.days.size, s => s.days.size, 0, 'n'],
                ['Busiest day', s => s.busy ? s.busy.n : 0, s => s.busy ? `${s.busy.n} trades<br><small>${esc(s.busy.day)}</small>` : '—', 0, 'n'],
                ['Most open at once', s => s.maxOpen, s => s.maxOpen, -1, 'n'],
            ];
            let oWins = 0, nWins = 0;
            const rowsHtml = M.map(([label, val, show, better, kind]) => {
                const a = val(so), b = val(sn);
                let dTxt = '', verdict = '', cls = '';
                if (kind && a != null && b != null && isFinite(a) && isFinite(b)) {
                    const dv = b - a;
                    if (Math.abs(dv) > 1e-9) {
                        dTxt = kind === 'inr' ? inr(dv, true) : kind === 'pp' ? `${dv > 0 ? '+' : '−'}${Math.abs(dv).toFixed(1)}`
                             : kind === 'x' ? `${dv > 0 ? '+' : '−'}${Math.abs(dv).toFixed(2)}` : `${dv > 0 ? '+' : ''}${dv}`;
                        if (better) {
                            const nb = better > 0 ? dv > 0 : dv < 0;
                            if (nb) nWins++; else oWins++;
                            verdict = nb ? '✓ New' : '✓ Existing';
                            cls = nb ? 'bc-pos' : 'bc-neg';
                        }
                    } else if (better) verdict = '=';
                } else if (better && (a === Infinity) !== (b === Infinity)) {
                    const nb = b === Infinity ? better > 0 : better < 0;
                    if (nb) nWins++; else oWins++;
                    verdict = nb ? '✓ New' : '✓ Existing'; cls = nb ? 'bc-pos' : 'bc-neg';
                }
                const bold = (label.startsWith('Score') || label.startsWith('Net P&L') || label === 'Max drawdown' || label === 'Win rate'
                              || label === 'Worst trade' || label.startsWith('💰')) ? ' style="font-weight:600"' : '';
                return `<tr${bold}><td>${label}</td><td class="r">${show(so)}</td><td class="r">${show(sn)}</td>`
                    + `<td class="r ${cls}">${dTxt}</td><td class="${cls}">${verdict}</td></tr>`;
            }).join('');

            // Verdict: the board's own ranking (Score), then the four the user ranks on.
            const sc = (s) => s.score == null ? (s.net > 0 ? Infinity : 0) : s.score;
            const newBetter = sc(sn) > sc(so);
            const why = [];
            const cmpTxt = (lab, a, b, f, hi) => why.push(`${lab} ${f(a)} → ${f(b)} ${(hi ? b > a : b < a) ? '✓' : (a === b ? '=' : '✗')}`);
            cmpTxt('net', so.net, sn.net, v => inr(v), true);
            cmpTxt('win', so.winRate, sn.winRate, v => v.toFixed(1) + ' %', true);
            cmpTxt('max DD', so.dd, sn.dd, v => inr(v), false);
            cmpTxt('worst trade', so.worst.net, sn.worst.net, v => inr(v), true);
            const verdict = `<div class="bc-note" style="font-size:14px;padding:8px 10px;border-radius:8px;background:${newBetter ? 'rgba(22,163,74,.10)' : 'rgba(37,99,235,.08)'}">`
                + (newBetter ? `<b>New is better</b> — Score ${num(sc(sn))} against ${num(sc(so))} for Existing`
                             : `<b>Existing is better</b> — Score ${num(sc(so))} against ${num(sc(sn))} for New: keep /algo as it is`)
                + ` · better on ${newBetter ? nWins : oWins} of ${nWins + oWins} measures (${newBetter ? 'Existing' : 'New'} on ${newBetter ? oWins : nWins}).`
                + `<br><small>${why.join(' · ')}</small></div>`;

            const warn = [];
            const lotsOf = (list) => [...new Set([].concat(...list.map(it => it.r.book.map(e => Number(e[B.lots]) || 1))))].sort().join('/');
            if (lotsOf(O.list) !== lotsOf(N.list)) warn.push(`Lots differ — Existing at ${lotsOf(O.list)}, New at ${lotsOf(N.list)} `
                + '(the Lots box changed since the sweep): compare Score, Win % and Profit factor, not rupees.');
            const late = O.list.filter(it => it.r._from && it.r._from > d.start_date);
            if (late.length) warn.push(`${late.length} live row${late.length > 1 ? 's start' : ' starts'} after ${esc(d.start_date)} (no option data before ${esc(late[0].r._from)}).`);
            if (liveBoard.failed.length) warn.push(`${liveBoard.failed.length} live row${liveBoard.failed.length > 1 ? 's' : ''} did not run and `
                + `${liveBoard.failed.length > 1 ? 'are' : 'is'} left out: ${liveBoard.failed.map(g => esc(g.name + (g.msg ? ' — ' + g.msg : ''))).join('; ')}`);
            if (N.list.some(it => !it.b.live && Number(it.r.sl_pct) > 0))
                warn.push('New rows carry a premium stop (Prem SL %); the live tabs run without one — trading a New row live needs that stop set on its /algo tab too.');
            warn.push('Both sides are in-sample for the sweep\'s dates: check a switch on dates the sweep did not use before changing /algo.');

            const sideList = (lab, x, mode) => `<div class="bc-panel" style="flex:1;min-width:280px"><h4>${lab}
                <small>${x.list.length} row${x.list.length > 1 ? 's' : ''}</small>
                <button type="button" class="bc-run bc-run-alt" style="float:right;padding:2px 8px" data-cmp-tick="${mode}" title="Tick exactly these rows in the Best Params popup">Tick these</button></h4>
                <div style="font-size:12px;line-height:1.6">${x.list.map(it => `<div><b>${esc(itName(it))}</b> · ${esc(it.label)} `
                    + `<small>${it.r.total_trades} trades · ${inr(it.r.net_rs)}</small></div>`).join('')}</div></div>`;

            // By year and month by month: Existing, New and the change on one grid.
            const ym = [...new Set([...so.months.keys(), ...sn.months.keys()])].sort();
            const years = [...new Set(ym.map(k => k.slice(0, 4)))];
            const mon = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
            const maxAbs = Math.max(1, ...ym.map(k => Math.max(Math.abs((so.months.get(k) || {}).net || 0), Math.abs((sn.months.get(k) || {}).net || 0))));
            const cellOf = (v, n) => {
                if (v == null) return '<td></td>';
                const a = 0.12 + 0.7 * Math.min(1, Math.abs(v) / maxAbs);
                return `<td style="background:${v >= 0 ? `rgba(22,163,74,${a})` : `rgba(220,38,38,${a})`}" title="${inr(v, true)}${n != null ? ` · ${n} trades` : ''}">`
                    + `${Math.abs(v) >= 1000 ? (v / 1000).toFixed(1) + 'k' : Math.round(v)}</td>`;
            };
            const dCell = (v) => v == null || Math.abs(v) < 0.5 ? '<td></td>'
                : `<td class="${v > 0 ? 'bc-pos' : 'bc-neg'}" title="New − Existing">${v > 0 ? '+' : '−'}${Math.abs(v) >= 1000 ? (Math.abs(v) / 1000).toFixed(1) + 'k' : Math.round(Math.abs(v))}</td>`;
            let heat = '<table class="bc-heat"><thead><tr><th></th><th></th>' + mon.map(m => `<th>${m}</th>`).join('') + '<th>Year</th><th>Trades</th><th>Win %</th></tr></thead><tbody>';
            years.forEach(y => {
                const line = (lab, s) => {
                    const yv = s.years.get(y);
                    let h = `<tr><th>${lab === 'Existing' ? y : ''}</th><td><small>${lab}</small></td>`;
                    for (let m = 1; m <= 12; m++) { const v = s.months.get(`${y}-${String(m).padStart(2, '0')}`); h += cellOf(v ? v.net : null, v && v.n); }
                    return h + `<td class="${yv && yv.net >= 0 ? 'bc-pos' : 'bc-neg'}"><b>${yv ? inr(yv.net, true) : '—'}</b></td>`
                        + `<td>${yv ? yv.n : 0}</td><td>${yv && yv.n ? (yv.wins / yv.n * 100).toFixed(1) : '—'}</td></tr>`;
                };
                heat += line('Existing', so) + line('New', sn);
                let dl = `<tr style="border-bottom:2px solid var(--oip-border,#e5e7eb)"><th></th><td><small>Change</small></td>`;
                for (let m = 1; m <= 12; m++) {
                    const k = `${y}-${String(m).padStart(2, '0')}`, a = so.months.get(k), b = sn.months.get(k);
                    dl += a || b ? dCell(((b || {}).net || 0) - ((a || {}).net || 0)) : '<td></td>';
                }
                const ya = (so.years.get(y) || {}).net || 0, yb = (sn.years.get(y) || {}).net || 0;
                heat += dl + `<td class="${yb - ya >= 0 ? 'bc-pos' : 'bc-neg'}"><b>${inr(yb - ya, true)}</b></td><td></td><td></td></tr>`;
            });
            heat += '</tbody></table>';

            body.innerHTML = `${verdict}
                <div style="display:flex;gap:10px;flex-wrap:wrap;margin:10px 0">
                  ${sideList('🧲 Existing — ' + (oldMode === 'best' ? 'live rows, ⚡ best set' : 'all live rows'), O, 'old')}
                  ${sideList('🆕 New — ' + ({ ticked: 'rows ticked in Best Params', best: 'new rows, ⚡ best set', mix: 'live + new, ⚡ best set' }[newMode]), N, 'new')}
                </div>
                ${warn.length ? `<div class="bc-note bc-warn">${warn.join('<br>')}</div>` : ''}
                <div class="bc-sec">Every figure <small>change = New − Existing; ✓ marks the better side</small></div>
                <div class="bc-scroll"><table class="bc-tbl">
                  <thead><tr><th>Measure</th><th class="r">🧲 Existing</th><th class="r">🆕 New</th><th class="r">Change</th><th>Better</th></tr></thead>
                  <tbody>${rowsHtml}</tbody></table></div>
                <div class="bc-sec">Equity curve <small>${gross ? 'gross' : 'net'} ₹ by trade date</small></div>
                <div class="bc-chart"><canvas id="sbrCmpEquity"></canvas></div>
                <section class="bc-panel bc-wide"><h4>By year and month by month <small>Existing, New and the change (New − Existing)</small></h4>
                  <div class="bc-scroll">${heat}</div></section>`;

            const cv = document.getElementById('sbrCmpEquity');
            if (cv && typeof Chart !== 'undefined') {
                const days = [...new Set([...so.days.keys(), ...sn.days.keys()])].sort();
                const series = (s) => { let c = 0; return days.map(dd => { c += (s.days.get(dd) || {}).net || 0; return Math.round(c); }); };
                cmpChart = new Chart(cv, {
                    type: 'line',
                    data: { labels: days, datasets: [
                        { label: '🧲 Existing', data: series(so), borderColor: '#475569', backgroundColor: 'rgba(71,85,105,.08)', fill: true, borderWidth: 2, pointRadius: 0, tension: 0.15 },
                        { label: '🆕 New', data: series(sn), borderColor: '#16a34a', backgroundColor: 'rgba(22,163,74,.10)', fill: true, borderWidth: 2, pointRadius: 0, tension: 0.15 }] },
                    options: { responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: 'index', intersect: false },
                        plugins: { legend: { position: 'bottom' }, tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${inr(c.parsed.y, true)}` } } },
                        scales: { x: { ticks: { maxTicksLimit: 10, font: { size: 10 } }, grid: { display: false } },
                                  y: { ticks: { callback: v => inr(v), font: { size: 10 } } } } },
                });
            }
        }
        cmpBtn?.addEventListener('click', compareLive);

        // 🧩 + All groups — backtest every row of the four groups on this board's dates, add them here (one board per
        // group, every index) and tick them, so the Combined book below is the ticked Best Params rows + all of them.
        let allBtn = document.getElementById('sbrCombAllGroups');
        if (!allBtn && optBtn) {
            allBtn = document.createElement('button');
            allBtn.type = 'button';
            allBtn.id = 'sbrCombAllGroups';
            allBtn.className = 'bc-run bc-run-alt';
            allBtn.textContent = '🧩 + All groups';
            allBtn.title = 'Backtest every row of 🎓 Simple Trader, 🧲 ST Touch Break, 🌀 Hull Suite ★ and 🟢 3 SuperTrend ★ '
                + 'on this board\'s dates and merge them with the rows ticked here (untick a group with its "none")';
            (cmpBtn || optBtn).after(allBtn);
        }
        let allRunning = false;
        async function addAllGroups() {
            if (allRunning) return;
            const main = mainBoard(), d = main && main.data;
            const src = window.BtAllGroupRows;
            const say = (html) => { note.innerHTML = html; };
            if (!src) { say('The All groups rows are not loaded on this page.'); return; }
            if (!d || !d.start_date || !d.end_date) { say('This board carries no date range — run Find Best Params again.'); return; }
            if (groupBoards && groupBoards.for === d) {
                // Already added for this board: tick every one of them again.
                groupBoards.boards.forEach(gb => items.filter(it => it.b === gb).forEach(it => picks.add(it.r)));
                paint();
                return;
            }
            const from = d.start_date, to = d.end_date;
            allRunning = true;
            allBtn.disabled = true;
            try {
                say(`🧩 Backtesting every row of the four groups on ${esc(from)} → ${esc(to)}…`);
                const got = await src.fetch(from, to, (i, n, def, prog) => {
                    allBtn.textContent = `🧩 ${i + 1} / ${n}…`;
                    say(`🧩 Backtesting every row of the four groups on ${esc(from)} → ${esc(to)}: <b>${i + 1} of ${n}</b> · `
                        + `${esc(def.group || '')} ${esc(def.name)}` + (prog && prog.total ? ` · pricing ${prog.done}/${prog.total}` : '')
                        + '…<br><small>Each row is a full backtest, as on 🧩 All groups; a row already run there on these dates is reused.</small>');
                });
                // ONE board for all four groups (its header tick box selects / unselects every row), in group order;
                // each chip names its group by its icon.
                const order = src.groups || [...new Set(got.map(g => g.group))];
                const rank = (g) => { const i = order.indexOf(g.group); return i < 0 ? order.length : i; };
                const mine = got.filter(g => g.status === 'done' && g.rows.length)
                    .map((g, i) => ({ g, i })).sort((a, b) => rank(a.g) - rank(b.g) || a.i - b.i).map(x => x.g);
                const results = mine.map((g, i) => {
                    const book = g.rows.map(t => [t.entry, t.exit, t.side, t.strike, t.ep, t.xp, t.lots, t.reason, t.gross, t.nb,
                                                  t.symbol || g.symbol]);   // field 10: the index, as rows() reads it
                    const icon = String(g.group || '').split(' ')[0];
                    return { book, total_trades: book.length, net_rs: book.reduce((a, e) => a + (Number(e[9]) || 0), 0),
                             _tag: '#' + (i + 1), _label: `${icon} ${g.name}`, _from: g.from };
                });
                const gbs = results.length ? [{ ext: true, color: '#475569',
                    name: '🧩 All groups', hint: 'Simple Trader · ST Touch Break · Hull Suite ★ · 3 SuperTrend ★ · ALL Indicators ★',
                    data: { symbol: 'NIFTY', ext: true, results } }] : [];
                const failed = got.filter(g => g.status !== 'done');
                groupBoards = { for: d, boards: gbs, failed };
                const before = new Set(picks);
                collect();
                picks = before;
                gbs.forEach(gb => items.filter(it => it.b === gb).forEach(it => picks.add(it.r)));
                paint();
                const n = results.length, ng = new Set(mine.map(g => g.group)).size;
                say(`🧩 Added ${n} row${n === 1 ? '' : 's'} from ${ng} group${ng === 1 ? '' : 's'} `
                    + `(${esc(from)} → ${esc(to)}) and ticked them with the Best Params rows already ticked.`
                    + (failed.length ? ` <span class="bc-warn">${failed.length} did not run and are left out: `
                        + `${failed.map(g => esc(g.name + (g.msg ? ' — ' + g.msg : ''))).join('; ')}</span>` : ''));
            } catch (e) {
                say(`🧩 Failed: ${esc(e.message || String(e))}`);
                console.error(e);
            } finally {
                allRunning = false;
                allBtn.disabled = false;
                allBtn.textContent = '🧩 + All groups';
            }
        }
        allBtn?.addEventListener('click', addAllGroups);

        const close = () => {
            if (modal.style.display === 'none') return;
            modal.style.display = 'none';
            document.body.style.overflow = '';
        };
        btn.addEventListener('click', () => {
            collect(); paint(); syncCmpBtn();
            modal.style.display = 'flex';
            document.body.style.overflow = 'hidden';
        });
        chips.addEventListener('change', (e) => {
            const box = e.target.dataset && e.target.dataset.boxall;
            if (box) {
                items.filter(it => box === OWN ? !it.b.live && !it.b.ext : it.b.name === box).forEach(it => e.target.checked ? picks.add(it.r) : picks.delete(it.r));
                paint();
                return;
            }
            const it = items.find(x => x.id === (e.target.dataset && e.target.dataset.item));
            if (!it) return;
            e.target.checked ? picks.add(it.r) : picks.delete(it.r);
            paint();
        });
        chips.addEventListener('click', (e) => {
            const sv = e.target.closest('[data-save]');
            if (sv) {                                   // inside the chip's <label>: must not tick the row too
                e.preventDefault();
                const it = items.find(x => x.id === sv.dataset.save);
                if (it && window.BtSaved) {
                    const on = window.BtSaved.toggle(savedEntry(it));
                    if (window.showNotification) window.showNotification(
                        on ? `Saved ${it.name} — open it from 🔖 Saved` : `Removed ${it.name} from 🔖 Saved`, on ? 'success' : 'info');
                    paintChips();
                }
                return;
            }
            const f = e.target.closest('[data-blockfold]');
            if (f) {
                const k = f.dataset.blockfold;
                foldedBlocks.has(k) ? foldedBlocks.delete(k) : foldedBlocks.add(k);
                paintChips();
                return;
            }
            const a = e.target.closest('[data-all],[data-none]');
            if (!a) return;
            e.preventDefault();
            const all = a.hasAttribute('data-all'), name = a.dataset.all || a.dataset.none;
            items.filter(it => name === OWN ? !it.b.live && !it.b.ext : it.b.name === name).forEach(it => all ? picks.add(it.r) : picks.delete(it.r));
            paint();
        });
        optBtn?.addEventListener('click', optimize);
        basisSel?.addEventListener('change', paint);
        if (window.BtSlipWire) window.BtSlipWire(document.getElementById('sbrCombSlip'), paint);
        document.getElementById('sbrOptCombinedClose')?.addEventListener('click', close);
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
        window._sbrCombinedClose = close;
    })();

    // 🔖 Saved: rows bookmarked from the Combined popup / Best Params boards. The list is the SERVER's
    // (/api/backtest/saved, service/saved_strategies.py); localStorage is this address's copy of it. Every sync
    // sends the copy and gets the merged list back, so rows only this browser holds are added, not lost
    // (localhost:5000 and 127.0.0.1:5000 are separate copies). USE applies the row the way its board's USE
    // does (direction included); ✕ removes it.
    (function wireBtSaved() {
        const KEY = 'bt_saved_strategies_v1';
        const GONE = 'bt_saved_removed_v1';          // removals the server has not been told of yet: key → ISO time
        const btn   = document.getElementById('btSavedBtn');
        const modal = document.getElementById('btSavedModal');
        const list  = document.getElementById('btSavedList');
        const count = document.getElementById('btSavedCount');
        const esc = (v) => String(v ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
        const mem = {};                              // what the browser refused to store, for this page view
        const read = (k, d) => { if (k in mem) return mem[k]; try { return JSON.parse(localStorage.getItem(k) || 'null') || d; } catch (e) { return d; } };
        const write = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); delete mem[k]; } catch (e) { mem[k] = v; } };
        const load = () => read(KEY, []);
        const repaint = () => { paintCount(); if (modal && modal.style.display !== 'none') paint(); };
        const paintCount = () => { if (count) { const n = load().length; count.textContent = n ? `(${n})` : ''; } };
        let syncing = null, again = false;
        function sync(changed = false) {
            if (syncing) { again = again || changed; return syncing; }
            syncing = (async () => {
                do {
                    again = false;
                    const items = load(), removed = read(GONE, {}), sent = JSON.stringify(items);
                    const resp = await fetch('/api/backtest/saved', {
                        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items, removed }) });
                    const data = await resp.json().catch(() => ({}));
                    if (!resp.ok || !data.success || !Array.isArray(data.items)) throw new Error(data.error || `HTTP ${resp.status}`);
                    const left = read(GONE, {});
                    Object.keys(removed).forEach(k => { if (left[k] === removed[k]) delete left[k]; });
                    // Saved or removed here (or in another tab) meanwhile: keep that and ask again.
                    if (JSON.stringify(load()) !== sent) again = true;
                    else { write(GONE, left); write(KEY, data.items); repaint(); }
                } while (again);
            })().catch(e => {                        // the copy here stays; the next change or page load sends it
                console.warn('[Saved] not synced:', e);
                if ((changed || again) && window.showNotification) window.showNotification(`🔖 Saved list kept in this browser only — the server did not take it (${e.message})`, 'error');
            }).finally(() => { syncing = null; });
            return syncing;
        }
        const store = (arr) => { write(KEY, arr); repaint(); sync(true); };
        const drop = (all, x) => { write(GONE, { ...read(GONE, {}), [x.key]: new Date().toISOString() }); store(all.filter(s => s !== x)); };
        // A row's key without the To date it ends in (CPR Stack and Straddle keys; the Combined popup's have no dates).
        const settingsOf = (x) => { const end = '|' + x.end_date; return x.key.endsWith(end) ? x.key.slice(0, -end.length) : x.key; };
        window.BtSaved = {
            has: (key) => load().some(x => x.key === key),
            toggle(entry) {
                const all = load(), x = all.find(s => s.key === entry.key);
                if (x) { drop(all, x); return false; }
                // The same settings saved up to another To date: this save takes that row's place.
                const now = new Date().toISOString(), me = settingsOf(entry), old = all.filter(s => settingsOf(s) === me);
                if (old.length) write(GONE, { ...read(GONE, {}), ...Object.fromEntries(old.map(s => [s.key, now])) });
                store([{ ...entry, id: 's' + Date.now().toString(36), saved_at: now }, ...all.filter(s => !old.includes(s))]);
                return true;
            },
        };
        sync();
        paintCount();
        if (!btn || !modal || !list) return;
        document.body.appendChild(modal);       // see wireSbrCombined: a contained ancestor breaks position:fixed

        const inr = (v) => (v < 0 ? '−₹' : '₹') + Math.abs(Math.round(v || 0)).toLocaleString('en-IN');
        const stratName = (v) => {
            const o = [...(document.getElementById('strategySelect')?.options || [])].find(x => x.value === v);
            return o ? o.textContent.trim() : v;
        };
        // The /algo Mine sub-tab running a saved row's numbers (pages._mine_live_tabs), else ''.
        const MINE_KEYS = ['timeframe', 'st_period', 'st_mult', 'modes', 'stop_mode', 'min_wick_pct', 'touch_tol_pct',
                           'min_body_pct', 'outside_bar', 'entry_start', 'entry_end', 'exit_cutoff', 'max_trades_per_day'];
        const same = (a, b) => (typeof b === 'number' ? Math.abs(Number(a) - b) < 1e-9 : String(a) === String(b));
        const liveTab = (x) => {
            if (x.strategy !== 'st_touch_break') return null;
            const p = x.params || {};
            return (window.MINE_LIVE_TABS || []).find(t => (x.direction || 'both') === t.direction
                && (x.symbol || 'NIFTY') === (t.symbol || 'NIFTY')
                && MINE_KEYS.every(k => p[k] != null && same(p[k], t[k]))
                // the keys swept since 2026-12-05: compared when the saved row has them
                && ['vwap_side', 'breakeven_rr', 'lock_to_rr'].every(k => p[k] == null || same(p[k], t[k] ?? 0))) || null;
        };
        function paint() {
            const all = load();
            if (!all.length) {
                list.innerHTML = '<div class="bc-empty">Nothing saved yet — click ☆ on a row in 🧩 Combined — Best Params, the ⚖️ Straddle or 🧱 CPR Stack Best Params.</div>';
                return;
            }
            list.innerHTML = `<div class="bc-scroll"><table class="bc-tbl bt-saved-tbl">
                <thead><tr><th></th><th>Strategy</th><th>Row</th><th>Live algo</th><th>Params</th><th>Trades</th><th>Win%</th><th>PF</th>
                    <th>Net P&amp;L</th><th>Max DD</th><th>Range</th><th>Saved</th></tr></thead>
                <tbody>${all.map(x => {
                    const p = x.params || {}, lt = liveTab(x);
                    // A part-checked straddle row: these figures were true of the data fetched when it was saved.
                    const ap = (p.sec_complete === false || p.complete === false) ? `<span title="Not final when saved: ${p.sec_bars_unchecked ?? p.bars_unchecked} bars had no ${p.exit_check} data yet and read the 5-minute close. A later backtest with more data will differ.">≈ </span>` : '';
                    return `<tr>
                        <td class="bt-saved-act"><button type="button" class="bt-saved-use" data-use="${esc(x.id)}">USE</button>
                            <button type="button" class="bt-saved-del" data-del="${esc(x.id)}" title="Remove from Saved">✕</button></td>
                        <td><small>${esc(stratName(x.strategy))}</small></td>
                        <td><b>${esc(x.board)} ${esc(x.tag)}</b></td>
                        <td>${lt ? `<span title="The 🧲 ST Touch Break row it matches (off /algo since 2026-12-08)">${lt.serial || window.MINE_LIVE_TABS.indexOf(lt) + 1}. ${esc(lt.tab)}</span>` : '<small>—</small>'}</td>
                        <td title="${esc(x.title)}">${esc(x.label)}</td>
                        <td>${p.total_trades ?? ''}</td>
                        <td>${p.win_rate != null ? ap + Number(p.win_rate).toFixed(0) + '%' : ''}</td>
                        <td>${p.profit_factor != null ? ap + Number(p.profit_factor).toFixed(2) : ''}</td>
                        <td class="${(p.net_rs || 0) >= 0 ? 'bc-pos' : 'bc-neg'}">${p.net_rs != null ? ap + inr(p.net_rs) : ''}</td>
                        <td class="bc-neg">${p.max_dd_rs != null ? ap + inr(-Math.abs(p.max_dd_rs)) : ''}</td>
                        <td><small>${esc(x.symbol)} ${esc(x.start_date)} → ${esc(x.end_date)}</small></td>
                        <td><small>${esc((x.saved_at || '').slice(0, 10))}</small></td>
                    </tr>`;
                }).join('')}</tbody></table></div>`;
        }
        function use(x) {
            const sel = document.getElementById('strategySelect');
            // A row of ⛏️ Mine → 🎓 Simple Trader goes back to that entry, not to ALL Indicators (the same value).
            const one = x.params && x.params.full && !stFullOn();
            if (one && strategyStatusSelect) {
                if (!window.ST_FULL) {
                    window.showNotification?.('This row needs the app restarted first: the running server does not read its settings', 'error');
                    return;
                }
                strategyStatusSelect.value = MINE_GROUP;
                strategyStatusSelect.dispatchEvent(new Event('change', { bubbles: true }));
                const o = [...sel.options].find(x => x.dataset.stOne);
                if (o) { o.selected = true; sel.dispatchEvent(new Event('change', { bubbles: true })); }
            } else if (sel && x.strategy && sel.value !== x.strategy) {
                // Filed under another group: go there first (the 🧲 group, for a Touch Break row).
                const groups = Object.keys(STRATEGY_STATUS).filter(g => STRATEGY_STATUS[g].includes(x.strategy));
                const group = groups[0];                       // st_touch_break and hull_suite → ✅ Success
                if (group && strategyStatusSelect && ![...sel.options].some(o => o.value === x.strategy)) {
                    strategyStatusSelect.value = group;
                    strategyStatusSelect.dispatchEvent(new Event('change', { bubbles: true }));
                }
                if (![...sel.options].some(o => o.value === x.strategy)) {      // Simple Trader 1-7: off the lists, but a saved row still opens
                    const plain = _allStrategyOptions.find(o => o.value === x.strategy && !isRowOption(o));
                    if (plain) sel.appendChild(plain);
                }
                if (![...sel.options].some(o => o.value === x.strategy)) {
                    if (window.showNotification) window.showNotification(`Strategy ${x.strategy} is not on this page any more`, 'error');
                    return;
                }
                sel.value = x.strategy;
                // A Touch Break row: the 🧲 option running these numbers if there is one, and the range it was saved on
                // (the group's own start date is a few days back, not the row's).
                if (x.strategy === 'st_touch_break') {
                    const lt = liveTab(x);
                    const opt = lt && ([...sel.options].find(o => o.dataset.stbRow === String(lt.n) && !o.dataset.stbOne)
                                       || [...sel.options].find(o => o.dataset.stbOne));
                    if (opt) { if (opt.dataset.stbOne) opt.dataset.stbRow = String(lt.n); opt.selected = true; }
                }
                sel.dispatchEvent(new Event('change', { bubbles: true }));
                if (x.strategy === 'st_touch_break' && x.start_date) {
                    const start = document.getElementById('startDate');
                    if (start) start.value = x.start_date;
                }
            }
            if (x.strategy === 'atm_straddle') applyStraddleOptResult(x.params || {});
            else if (x.strategy === 'triple_st') applyTstOptResult(x.params || {});
            else if (x.strategy === 'renko_supertrend') applyRsRow(x.params || {}, { ...x.params, symbol: x.symbol, start: x.start_date, end: x.end_date });
            else if (x.strategy === 'cpr_stack') {
                window.applyCsRow?.(x.params || {});
                const st = document.getElementById('startDate'), en = document.getElementById('endDate');
                if (st && x.start_date) st.value = x.start_date;
                if (en && x.end_date) en.value = x.end_date;
                window.runCprStack?.();             // as the board's USE: the saved row's BACKTEST at once
            }
            else if (x.strategy === 'simpler_trader') applySbrSimpleResult(x.params || {});
            else withDirection(applySbrStrategyResult(x.strategy, x.swept || []), x.direction)(x.params || {});
            close();
        }
        const close = () => {
            if (modal.style.display === 'none') return;
            modal.style.display = 'none';
            document.body.style.overflow = '';
        };
        btn.addEventListener('click', () => {
            window._sbrCombinedClose?.();
            paint();
            modal.style.display = 'flex';
            document.body.style.overflow = 'hidden';
            sync();                                  // rows saved at another address or browser
        });
        list.addEventListener('click', (e) => {
            const u = e.target.closest('[data-use]'), d = e.target.closest('[data-del]');
            if (!u && !d) return;
            const all = load();
            const x = all.find(s => s.id === (u || d).dataset[u ? 'use' : 'del']);
            if (!x) return;
            if (u) { use(x); return; }
            if (!confirm(`Remove ${x.board} ${x.tag} (${x.label}) from Saved?`)) return;
            drop(all, x);
        });
        document.getElementById('btSavedClose')?.addEventListener('click', close);
        modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });
        // Another tab saving or removing keeps this one's count honest.
        window.addEventListener('storage', (e) => { if (e.key === KEY) { paintCount(); if (modal.style.display !== 'none') paint(); } });
    })();

    // A direction board's Use / Default also sets the Direction box the board was swept for.
    function withDirection(fn, direction) {
        if (!direction) return fn;
        return (r) => {
            const el = document.getElementById('stbDirection');
            if (el) el.value = direction;
            fn({ ...r, direction });
        };
    }

    function saveStbDefault(r) {
        let sym = (symbolSearch?.value || 'NIFTY').trim().toUpperCase();
        if (!sym || sym === ALL_STOCKS) sym = 'NIFTY';
        const vals = {};
        Object.keys(STB_DEFAULT_IDS).forEach(k => { if (r[k] !== undefined && r[k] !== null) vals[k] = r[k]; });
        // what the board was priced with is the page's own, not part of the swept row
        ['premium', 'sl_pct', 'tsl_x', 'tsl_y'].forEach(k => {
            const el = document.getElementById(STB_DEFAULT_IDS[k]);
            if (el) vals[k] = el.value;
        });
        const all = stbAllDefaults();
        all[sym] = vals;
        try { localStorage.setItem(STB_DEFAULT_KEY, JSON.stringify(all)); } catch (e) { /* private mode: applies for this page view only */ }
        stbApplyDefaults(vals);
        const tfSel = document.getElementById('interval');
        if (r.timeframe && tfSel && [...tfSel.options].some(o => o.value === r.timeframe)) tfSel.value = r.timeframe;
        if (window.showNotification) window.showNotification(
            `${sym} default set: SuperTrend ${vals.st_period}/${vals.st_mult} · ${vals.modes} · stop ${vals.stop_mode} · min wick ${vals.min_wick_pct}% · ${r.timeframe ? (SBR_TF_LABEL[r.timeframe] || r.timeframe) + ' · ' : ''}premium ${vals.premium === '0' ? 'ATM' : vals.premium} — the page opens on these for ${sym}`, 'success');
    }

    async function runSbrOptimise(simple, strategy) {
        const optimBtn = document.getElementById('runOptimiseBtn');
        const origText = optimBtn ? optimBtn.textContent : '';
        const panel    = document.getElementById('stBbRsiOptimisePanel');
        window._sbrCombinedClose?.();
        if (optimBtn) { optimBtn.textContent = '⏳ Running…'; optimBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        const myRun = ++_sbrOptRun;
        const done = () => { if (optimBtn) { optimBtn.textContent = origText; optimBtn.disabled = false; } };
        _showOptLoader('Finding best params…', 'Starting…');
        const num = (id, d) => parseFloat(document.getElementById(id)?.value || d);
        try {
            let stratBody = null;
            if (strategy) {
                // The strategy's own run builds its payload; take it instead of posting it.
                let cap = null;
                window._btCapture = (c) => { cap = c; };
                runBtn.click();
                window._btCapture = null;
                if (!cap) throw new Error('Could not read this strategy\'s settings');
                stratBody = { ...cap.payload, strategy };
                if (strategy === 'hull_suite') stratBody.later_years = parseInt(document.getElementById('hsLaterYears')?.value || 0);
                _showOptLoader('Finding best params…', 'Starting…');   // the run's own start hid it
            }
            const resp = await fetch('/api/backtest/st-bb-rsi/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(stratBody || {
                    ...window.BtDelay.of('st-bb-rsi'),
                    symbol:     (symbolSearch.value || 'NIFTY').trim().toUpperCase(),
                    start_date: document.getElementById('startDate')?.value,
                    end_date:   document.getElementById('endDate')?.value,
                    interval:   document.getElementById('interval')?.value || '3minute',
                    rsi_period: parseInt(num('sbrRsiLen', 14)),
                    bb_period:  parseInt(num('sbrBbLen', 20)),
                    bb_offset:  parseInt(num('sbrBbOffset', 0)),
                    entry_end:  document.getElementById('sbrEntryEnd')?.value || '15:14',
                    exit_cutoff: document.getElementById('sbrExitCutoff')?.value || '15:14',
                    max_trades_per_day: parseInt(num('sbrMaxTrades', 2)),
                    ...(simple ? {
                        mode: 'simple',
                        direction:     document.getElementById('sbrDirection')?.value || 'long',
                        htf:           document.getElementById('sbrHtf')?.value || 'off',
                        require_green: document.getElementById('sbrGreen')?.checked ?? false,
                        use_rsi:   document.getElementById('sbrUseRsi')?.checked ?? true,
                        use_bb:    document.getElementById('sbrUseBb')?.checked ?? true,
                        use_st:    document.getElementById('sbrUseSt')?.checked ?? true,
                        use_pivot: document.getElementById('sbrUsePivot')?.checked ?? true,
                        use_wr:    document.getElementById('sbrUseWr')?.checked ?? false,
                        wr_period: parseInt(num('sbrWrLen', 14)),
                        wr_level:  num('sbrWrLevel', -30),
                        // the page's own numbers, scored as the ★ current row
                        rsi_level: num('sbrRsi', 70),
                        st_period: parseInt(num('sbrStLen', 10)),
                        st_mult:   num('sbrStFactor', 2),
                        bb_mult:   num('sbrBbMult', 2),
                        entry_start: document.getElementById('sbrEntryStart')?.value || '09:15',
                        lots: Math.max(1, parseInt(num('pcLots', 1))), lot_value: num('pcLotValue', 65),
                        compounding: document.getElementById('sbrCompound')?.checked ?? false,
                        start_capital: num('sbrCapital', 25000), per_lot: num('sbrPerLot', 0),
                        premium:   num('sbrPremium', 250),
                        price_options: document.getElementById('sbrPriceOptions')?.checked ?? true,
                        sl_pct: num('sbrSlPct', 0), tsl_x: num('sbrTslX', 0), tsl_y: num('sbrTslY', 0),
                    } : {}),
                }),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Optimisation failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 2000));
                if (myRun !== _sbrOptRun) return;
                data = await (await fetch(`/api/backtest/st-bb-rsi/optimise/status/${taskId}`)).json();
                if (myRun !== _sbrOptRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                const tfBoards = Object.keys(SBR_TF_LABEL);
                const where = tfBoards.includes(p.board)
                    ? `${SBR_TF_NAME[p.board]} (board ${tfBoards.indexOf(p.board) + 1} of ${tfBoards.length}) · `
                    : p.board ? `${p.board === 'positional' ? 'Positional' : 'Intraday'}`
                    + (p.timeframe ? ` ${SBR_TF_LABEL[p.timeframe] || p.timeframe}` : '') + ' · '
                    : (p.timeframe ? `${SBR_TF_LABEL[p.timeframe] || p.timeframe} · ` : '');
                _showOptLoader('Finding best params…', p.stage === 'fetching option candles'
                    ? `fetching option candles from Breeze (newest first) · ${p.done} / ${p.total} trades · ${data.elapsed || 0}s`
                    : p.stage === 'later years check'
                    ? `later years check · ${where}${p.done} / ${p.total} · ${data.elapsed || 0}s`
                    : p.stage === 'pricing'
                    ? `${where}pricing the best on the option · ${p.done} / ${p.total}${p.legs_total ? ` (row ${p.legs_done} / ${p.legs_total} legs)` : ''} · ${data.elapsed || 0}s`
                    : (p.total ? `${where}${p.done} / ${p.total} combos · ${data.elapsed || 0}s` : `reading candles · ${data.elapsed || 0}s`));
            }
            _hideOptLoader();
            done();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Optimisation failed');
            renderSbrOptResults(data);
        } catch (err) {
            if (myRun !== _sbrOptRun) return;
            _hideOptLoader();
            done();
            console.error('ST+BB+RSI optimise error:', err);
            window.showNotification(err.message || 'Optimisation failed', 'error');
        }
    }

    // ── NIFTY Monthly ATM Straddle — Find Best Params ──────────────────
    // Entry day × wings × adjustment × target % × stop % × profit lock (option_selling_engine.sweep_size()) on
    // /option-selling/optimise; the board is the top 100 by net plus the top 100 by net ÷ drawdown (ose.board).
    let _osOptRun = 0;
    const _OS_ENTRY_DAYS = {
        last_monday: 'Last Mon', last_tuesday: 'Last Tue', last_wednesday: 'Last Wed',
        last_thursday: 'Last Thu', last_friday: 'Last Fri', after_expiry: 'After expiry',
        monday: 'Mon', tuesday: 'Tue', wednesday: 'Wed', thursday: 'Thu', friday: 'Fri',
    };
    // The Entry Day box's choices follow the Expiry box (option_selling_engine.entry_rules).
    const _OS_ENTRY_CHOICES = {
        monthly: [['last_monday', 'Last Monday of month'], ['last_tuesday', 'Last Tuesday of month'],
                  ['last_wednesday', 'Last Wednesday of month'], ['last_thursday', 'Last Thursday of month'],
                  ['last_friday', 'Last Friday of month'], ['after_expiry', 'Day after monthly expiry']],
        weekly:  [['monday', 'Monday'], ['tuesday', 'Tuesday'], ['wednesday', 'Wednesday'],
                  ['thursday', 'Thursday'], ['friday', 'Friday'], ['after_expiry', 'Day after weekly expiry']],
    };
    function _osSetCadence(cadence, entryDay) {
        const cad = document.getElementById('osCadence');
        const sel = document.getElementById('osEntryDay');
        if (!sel) return;
        if (cad) cad.value = cadence;
        const skip = document.getElementById('osSkipOneNight');
        if (skip) { skip.disabled = cadence !== 'weekly'; if (cadence !== 'weekly') skip.value = 'false'; }
        const choices = _OS_ENTRY_CHOICES[cadence] || _OS_ENTRY_CHOICES.monthly;
        const keep = entryDay || sel.value;
        sel.innerHTML = choices.map(([v, l]) => `<option value="${v}">${l}</option>`).join('');
        sel.value = choices.some(([v]) => v === keep) ? keep : (cadence === 'weekly' ? 'friday' : 'last_friday');
    }
    document.getElementById('osCadence')?.addEventListener('change', e => _osSetCadence(e.target.value));

    const _OS_ADJUST = { none: 'None', roll_untested: 'Roll profit leg', recenter: 'Re-centre', hedge: 'Hedge',
                         hedge_roll: 'Hedge + roll' };
    // ≈ = some bars had no data on this row's chart yet and read the 5-minute close.
    const _osSec = (r, text) => (r.complete !== false ? text
        : `<span title="${r.bars_unchecked} bars had no finer data yet and read the 5-minute close. Run it again to carry on.">≈ ${text}</span>`);
    const _OS_CHECKS = { '1s': '1 second', '30s': '30 seconds', '1m': '1 minute', '3m': '3 minutes', '5m': '5 minutes' };
    const STRADDLE_OPT_COLS = [
        { label: '#',            key: null,             fmt: (r, i) => i + 1 },
        { label: 'Expiry',       key: 'cadence',        fmt: r => (r.cadence === 'weekly' ? 'Weekly' : 'Monthly') },
        { label: 'Entry Day',    key: 'entry_day',      fmt: r => _OS_ENTRY_DAYS[r.entry_day] || r.entry_day },
        { label: '1-Night',      key: 'skip_one_night', fmt: r => (r.cadence !== 'weekly' ? '—' : r.skip_one_night ? 'Skip' : 'Trade') },
        { label: 'Wings',        key: 'wings',          fmt: r => (r.wings ? `±${r.wings}` : '—') },
        { label: 'Adjustment',   key: 'adjust',         fmt: r => _OS_ADJUST[r.adjust] || r.adjust },
        { label: 'Adjust At',    key: 'adjust_pts',     fmt: r => (r.adjust === 'none' ? '—' : `${r.adjust_pts} pts`) },
        { label: 'Target',       key: 'target_pct',     fmt: r => `${r.target_pct}%` },
        { label: 'Stop',         key: 'stop_pct',       fmt: r => `${r.stop_pct}%` },
        { label: 'Lock',         key: 'lock_at',        fmt: r => (r.lock_at ? `${r.lock_at}% → ${r.lock_to}%` : '—') },
        { label: 'Exit Check',   key: 'exit_check',     fmt: r => _OS_CHECKS[r.exit_check || '5m'] },
        { label: 'Trades',       key: 'total_trades',   fmt: r => `${r.total_trades}${r.skipped ? ` <small>(${r.skipped} skip)</small>` : ''}` },
        { label: 'Win%',         key: 'win_rate',       fmt: r => _osSec(r, `${(r.win_rate ?? 0).toFixed(0)}%`) },
        { label: 'Net P&L (₹)',  key: 'net_pnl_rupees', fmt: r => _osSec(r, _rs(r.net_pnl_rupees)) },
        { label: 'Total % Prem', key: 'total_pct',      fmt: r => _osSec(r, _crPct(r.total_pct)) },
        { label: 'Avg / Trade',  key: 'avg_pct',        fmt: r => _osSec(r, _crPct(r.avg_pct)) },
        { label: 'Worst Trade',  key: 'worst_pct',      fmt: r => _osSec(r, _crPct(r.worst_pct)) },
        { label: 'Prof. Factor', key: 'profit_factor',  fmt: r => _osSec(r, (r.profit_factor || 0).toFixed(2)) },
        { label: 'Max DD (₹)',   key: 'max_drawdown_rupees', fmt: r => _osSec(r, `<span class="pnl-negative">₹${Math.round(Math.abs(r.max_drawdown_rupees || 0)).toLocaleString('en-IN')}</span>`) },
        { label: 'Net / DD',     key: 'net_dd',         fmt: r => _osSec(r, r.net_dd == null ? '—' : r.net_dd >= 999 ? '∞' : Number(r.net_dd).toFixed(2)) },
        { label: '🔖',           key: null,             fmt: r => {
            const on = !!(window.BtSaved && window.BtSaved.has(_osSavedEntry(r).key));
            return `<button type="button" class="os-save-btn" data-skey="${_osSavedEntry(r).key}"`
                + ` title="${on ? 'Saved — click to remove from 🔖 Saved' : 'Save this row to 🔖 Saved'}">${on ? '★' : '☆'}</button>`;
        } },
        { label: '',             key: null,             fmt: () => '' },   // Use button
    ];

    // 🔖 A straddle board row as the Saved list keeps it (window.BtSaved, localStorage): the swept
    // settings plus the board's figures, keyed on every setting and the range the board was run on.
    let _osOptRange = { start: '', end: '' };
    const _OS_SAVE_KEYS = ['cadence', 'entry_day', 'skip_one_night', 'wings', 'adjust', 'adjust_pts',
                           'target_pct', 'stop_pct', 'lock_at', 'lock_to', 'exit_check'];
    function _osSavedEntry(r) {
        const day = _OS_ENTRY_DAYS[r.entry_day] || r.entry_day;
        const adj = r.adjust && r.adjust !== 'none' ? `${_OS_ADJUST[r.adjust] || r.adjust} ${r.adjust_pts}` : 'No adj';
        const label = `${day}${r.skip_one_night ? ' (skip 1-night)' : ''} · ${r.wings ? `wings ±${r.wings} · ` : ''}${adj}`
            + ` · T${r.target_pct}/S${r.stop_pct}${r.lock_at ? ` · lock ${r.lock_at}→${r.lock_to}` : ''}${r.exit_check ? ` · ${_OS_CHECKS[r.exit_check]}` : ''}`;
        const params = {};
        Object.entries(r).forEach(([k, v]) => { if (v === null || typeof v !== 'object') params[k] = v; });
        Object.assign(params, { net_rs: r.net_pnl_rupees, max_dd_rs: r.max_drawdown_rupees });
        return {
            key: ['atm_straddle', ..._OS_SAVE_KEYS.map(k => r[k] ?? ''), _osOptRange.start, _osOptRange.end].join('|'),
            strategy: 'atm_straddle', direction: null, swept: [],
            board: '⚖️ Straddle', tag: r.cadence === 'weekly' ? 'Weekly' : 'Monthly', label,
            title: `${label} · net ₹${Math.round(r.net_pnl_rupees ?? 0).toLocaleString('en-IN')}`
                + ` · max DD ₹${Math.round(r.max_drawdown_rupees ?? 0).toLocaleString('en-IN')} · ${r.total_trades} trades`,
            symbol: 'NIFTY', start_date: _osOptRange.start, end_date: _osOptRange.end, params,
        };
    }
    document.getElementById('osOptGrid')?.addEventListener('click', (e) => {
        const b = e.target.closest('.os-save-btn');
        if (!b || !window.BtSaved) return;
        const grid = document.getElementById('osOptGrid');
        const row = (grid._displayed || []).find(r => _osSavedEntry(r).key === b.dataset.skey);
        if (!row) return;
        const on = window.BtSaved.toggle(_osSavedEntry(row));
        b.textContent = on ? '★' : '☆';
        b.title = on ? 'Saved — click to remove from 🔖 Saved' : 'Save this row to 🔖 Saved';
        if (window.showNotification) window.showNotification(
            `${on ? 'Saved to' : 'Removed from'} 🔖 Saved: ${_osSavedEntry(row).tag} · ${_osSavedEntry(row).label}`, on ? 'success' : 'info');
    });

    function applyStraddleOptResult(r) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        _osSetCadence(r.cadence || 'monthly', r.entry_day);
        set('osSkipOneNight', r.skip_one_night ? 'true' : 'false');
        set('osTarget', String(r.target_pct));
        set('osStop', String(r.stop_pct));
        set('osAdjust', r.adjust || 'none');
        if (r.adjust && r.adjust !== 'none') set('osAdjustPts', String(r.adjust_pts));
        set('osWings', String(r.wings || 0));
        set('osLockAt', String(r.lock_at || 0));
        set('osLockTo', String(r.lock_to || 0));
        if (r.exit_check) set('osExitCheck', ['1s', '30s'].includes(r.exit_check) ? '1m' : r.exit_check);   // a row saved before those went
        if (window.showNotification) window.showNotification(
            `Applied:${r.exit_check ? ` ${_OS_CHECKS[r.exit_check]} ·` : ''} ${r.cadence === 'weekly' ? 'Weekly' : 'Monthly'} · ${_OS_ENTRY_DAYS[r.entry_day] || r.entry_day}${r.skip_one_night ? ' (skip one-night)' : ''}${r.wings ? ` · wings ±${r.wings}` : ''} · ${_OS_ADJUST[r.adjust] || 'None'}`
            + `${r.adjust && r.adjust !== 'none' ? ` @ ${r.adjust_pts} pts` : ''} · target ${r.target_pct}% · stop ${r.stop_pct}% · `
            + `${r.lock_at ? `lock ${r.lock_at}% → ${r.lock_to}% · ` : ''}`
            + `Win% ${(r.win_rate ?? 0).toFixed(0)}%`
            + ((r.sec_complete === false || r.complete === false) ? ' · ≈ this row was part-read, so the backtest can differ' : ''), 'success');
    }

    function renderOsOptResults(data, stillRunning) {
        const panel     = document.getElementById('optionSellingOptimisePanel');
        const metaEl    = document.getElementById('osOptMeta');
        const recalcBtn = document.getElementById('osRecalcOptBtn');
        const apply = applyStraddleOptResult;
        if (metaEl) metaEl.textContent =
            `${data.total_combos_tested} combos · ${data.total} scored · Monthly ${data.months} months`
            + ` (≥ ${data.min_trades?.monthly ?? data.min_trades} closed) + Weekly ${data.weeks ?? 0} weeks`
            + ` (≥ ${data.min_trades?.weekly ?? '—'} closed)`
            + ` · every Expiry × Entry Day × wings × adjustment × profit lock · top by Net and by Net ÷ DD`
            + ` · ${data.lots}×${data.lot_size} · % of premium collected`
            + (data.summary?.breeze_errors ? ` · ${data.summary.breeze_errors} ICICI requests failed` : '')
            + (data.fine_rows ? ` · each chart swept on its own: ${(data.checks_done || []).join(', ')}, ${data.fine_complete} of ${data.fine_rows} finer rows have all their data, the rest are part-read (≈); 5-minute rows listed last; ${data.second_requests}/${data.second_budget} requests` : '');
        if (stillRunning && metaEl) metaEl.textContent = `Still sweeping: ${(data.checks_done || []).join(', ')} in so far, the rest follow. ` + metaEl.textContent;
        if (!stillRunning && data.fine_rows && data.fine_complete < data.fine_rows) window.showNotification(
            `${data.fine_rows - data.fine_complete} of ${data.fine_rows} finer rows are part-read (≈): the ${data.second_budget}-request limit was reached. Recalculate to carry on — what was fetched is cached.`, 'warning');
        const byOrder = (data.results || []).some(r => r.board_order != null);
        _mountSingleOptGrid('osOptGrid', data.results || [], STRADDLE_OPT_COLS, byOrder ? 'board_order' : 'net_pnl_rupees', apply);
        if (panel)     panel.style.display     = '';
        if (recalcBtn) recalcBtn.style.display = '';
        if (data.best && !stillRunning) apply(data.best);   // the form is not moved under someone reading a board in progress
    }

    async function runOsOptimise(recalculate) {
        const panel     = document.getElementById('optionSellingOptimisePanel');
        const recalcBtn = document.getElementById('osRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        resultsArea.style.display = 'none';
        const myRun = ++_osOptRun;
        const pl = _osPayload();
        _osOptRange = { start: pl.start_date || '', end: pl.end_date || '' };
        const done = () => { if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; } };
        _showOptLoader('Finding best params…', 'Starting…');
        try {
            const resp = await fetch('/api/backtest/option-selling/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ..._osPayload(), strategy: 'atm_straddle' }),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Optimisation failed');
            const taskId = data.task_id;
            let seen = 0;
            while (true) {
                await new Promise(r => setTimeout(r, 2500));
                if (myRun !== _osOptRun) return;
                data = await (await fetch(`/api/backtest/option-selling/optimise/status/${taskId}?seen=${seen}`)).json();
                if (myRun !== _osOptRun) return;
                if (data.status !== 'running') break;
                if (data.partial) {
                    seen = data.progress?.partial_seq || seen;
                    renderOsOptResults(data.partial, true);
                }
                _showOptLoader('Finding best params…', _crProgress(data.progress || {}, data, 'months'));
            }
            _hideOptLoader();
            done();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Optimisation failed');
            renderOsOptResults(data);
        } catch (err) {
            if (myRun !== _osOptRun) return;
            _hideOptLoader();
            done();
            console.error('Monthly Straddle optimise error:', err);
            window.showNotification(err.message || 'Optimisation failed', 'error');
        }
    }
    const osRecalcBtn = document.getElementById('osRecalcOptBtn');
    if (osRecalcBtn) osRecalcBtn.addEventListener('click', () => runOsOptimise(true));

    // ── NIFTY Monthly Call Ratio — Find Best Params ────────────────────
    // call_ratio_engine.SWEEP_GRID (34,560 combos) on the page's times, sets,
    // capital and max debit; polled on the backtest's own status route.
    let _crOptRun = 0;
    const _crPct = v => `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(v >= 0 ? '+' : '') + Number(v || 0).toFixed(2)}%</span>`;
    const CR_OPT_COLS = [
        { label: '#',            key: null,             fmt: (r, i) => i + 1 },
        { label: 'Entry Day',    key: 'entry_day',      fmt: r => r.entry_day === 'after_expiry' ? 'After expiry' : 'Last Fri' },
        { label: 'Min Dist',     key: 'min_distance',   fmt: r => r.min_distance },
        { label: 'Sell Gap',     key: 'ratio_gap',      fmt: r => r.ratio_gap },
        { label: 'Hedge Gap',    key: 'hedge_gap',      fmt: r => r.hedge_gap },
        { label: 'Max Credit',   key: 'max_credit_pct', fmt: r => `${r.max_credit_pct}%` },
        { label: 'Target',       key: 'target_pct',     fmt: r => `${r.target_pct}%` },
        { label: 'Stop',         key: 'stop_pct',       fmt: r => `${r.stop_pct}%` },
        { label: 'Exit Before',  key: 'exit_sessions_before_expiry', fmt: r => `${r.exit_sessions_before_expiry} d` },
        { label: 'Spot Exit',    key: 'spot_exit',      fmt: r => r.spot_exit ? 'Yes' : 'No' },
        { label: 'Months',       key: 'total_trades',   fmt: r => `${r.total_trades}${r.skipped ? ` <small>(${r.skipped} skip)</small>` : ''}` },
        { label: 'Win%',         key: 'win_rate',       fmt: r => `${(r.win_rate ?? 0).toFixed(0)}%` },
        { label: 'Net P&L (₹)',  key: 'net_pnl_rupees', fmt: r => _rs(r.net_pnl_rupees) },
        { label: 'Total %',      key: 'total_pct',      fmt: r => _crPct(r.total_pct) },
        { label: 'Avg / Month',  key: 'avg_pct',        fmt: r => _crPct(r.avg_pct) },
        { label: 'Worst Month',  key: 'worst_pct',      fmt: r => _crPct(r.worst_pct) },
        { label: 'Prof. Factor', key: 'profit_factor',  fmt: r => (r.profit_factor || 0).toFixed(2) },
        { label: 'Max DD (₹)',   key: 'max_drawdown_rupees', fmt: r => `<span class="pnl-negative">₹${Math.round(Math.abs(r.max_drawdown_rupees || 0)).toLocaleString('en-IN')}</span>` },
        { label: '',             key: null,             fmt: () => '' },   // Use button
    ];

    function applyCallRatioOptResult(r) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        set('crEntryDay', r.entry_day);
        set('crMinDistance', String(r.min_distance));
        set('crRatioGap', String(r.ratio_gap));
        set('crHedgeGap', String(r.hedge_gap));
        set('crMaxCredit', String(r.max_credit_pct));
        set('crTarget', String(r.target_pct));
        set('crStop', String(r.stop_pct));
        set('crExitBefore', String(r.exit_sessions_before_expiry));
        set('crSpotExit', r.spot_exit ? 'true' : 'false');
        if (window.showNotification) window.showNotification(
            `Applied: ${r.entry_day === 'after_expiry' ? 'after expiry' : 'last Friday'} · ${r.min_distance}/${r.ratio_gap}/${r.hedge_gap} · `
            + `credit ≤ ${r.max_credit_pct}% · target ${r.target_pct}% · stop ${r.stop_pct}% · exit ${r.exit_sessions_before_expiry} d before`, 'success');
    }

    function _crPayload() {
        const num = (id, d) => { const v = parseFloat(document.getElementById(id)?.value); return Number.isFinite(v) ? v : d; };
        return {
            start_date:  document.getElementById('startDate')?.value,
            end_date:    document.getElementById('endDate')?.value,
            entry_day:   document.getElementById('crEntryDay')?.value || 'last_friday',
            entry_time:  document.getElementById('crEntryTime')?.value || '15:16',
            exit_time:   document.getElementById('crExitTime')?.value || '15:15',
            min_distance: num('crMinDistance', 300),
            ratio_gap:   num('crRatioGap', 300),
            hedge_gap:   num('crHedgeGap', 1000),
            max_credit_pct: num('crMaxCredit', 1),
            max_debit_pct:  num('crMaxDebit', 1),
            target_pct:  num('crTarget', 2.5),
            stop_pct:    num('crStop', 3),
            exit_sessions_before_expiry: num('crExitBefore', 5),
            spot_exit:   document.getElementById('crSpotExit')?.value !== 'false',
            sets:        Math.max(1, parseInt(document.getElementById('crSets')?.value || 1)),
            capital_per_set: num('crCapital', 130000),
        };
    }

    async function runCrOptimise(recalculate) {
        const panel     = document.getElementById('callRatioOptimisePanel');
        const recalcBtn = document.getElementById('crRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        const myRun = ++_crOptRun;
        const done = () => { if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; } };
        _showOptLoader('Finding best params…', 'Starting…');
        try {
            const resp = await fetch('/api/backtest/call-ratio/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(_crPayload()),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Optimisation failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 2500));
                if (myRun !== _crOptRun) return;
                data = await (await fetch(`/api/backtest/call-ratio/status/${taskId}`)).json();
                if (myRun !== _crOptRun) return;
                if (data.status !== 'running') break;
                _showOptLoader('Finding best params…', _crProgress(data.progress || {}, data, 'months'));
            }
            _hideOptLoader();
            done();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Optimisation failed');
            const metaEl = document.getElementById('crOptMeta');
            const s = data.summary || {};
            if (metaEl) metaEl.textContent =
                `${(data.total_combos_tested || 0).toLocaleString('en-IN')} combos · ${data.total} scored (≥ ${data.min_trades} closed months)`
                + ` · ${data.months} expiries · ${data.sets}×(1:2:1) × ${data.lot_size} on ₹${Math.round(data.capital || 0).toLocaleString('en-IN')}`
                + ` · ${s.contracts_fetched || 0} contracts` + (s.breeze_errors ? ` · ${s.breeze_errors} ICICI requests failed` : '');
            _mountSingleOptGrid('crOptGrid', data.results || [], CR_OPT_COLS, 'net_pnl_rupees', applyCallRatioOptResult);
            if (panel)     panel.style.display     = '';
            if (recalcBtn) recalcBtn.style.display = '';
            if (data.best) applyCallRatioOptResult(data.best);
        } catch (err) {
            if (myRun !== _crOptRun) return;
            _hideOptLoader();
            done();
            console.error('Call Ratio optimise error:', err);
            window.showNotification(err.message || 'Optimisation failed', 'error');
        }
    }
    const crRecalcBtn = document.getElementById('crRecalcOptBtn');
    if (crRecalcBtn) crRecalcBtn.addEventListener('click', () => runCrOptimise(true));

    // ── NIFTY Monthly Double Calendar — Find Best Params ────────────────
    // double_calendar_engine.STRUCTURE_GRID × EXIT_GRID; every row is the backtest's own trades. Best 100 by Score, best 50 by net.
    let _dcOptRun = 0;
    const _DC_DECAY = { roll: 'Roll', close: 'Close side', none: 'Leave' };
    const DC_OPT_COLS = [
        { label: '#',             key: null,          fmt: (r, i) => r._current ? '★ Page' : i + 1 },
        { label: 'Entry',         key: 'entry_day',   fmt: r => r.entry_day === 'after_expiry' ? 'After expiry' : 'First session' },
        { label: 'Call Δ',        key: 'call_delta',  fmt: r => Number(r.call_delta).toFixed(2) },
        { label: 'Put Δ',         key: 'put_delta',   fmt: r => Number(r.put_delta).toFixed(2) },
        { label: 'Bought CE',     key: 'call_shift',  fmt: r => `+${r.call_shift}` },
        { label: 'Read',          key: 'check',       fmt: r => r.check === '5m' ? '5 min' : 'Daily' },
        { label: 'Breakeven',     key: 'on_breach',   fmt: r => r.on_breach === 'hold' ? 'Hold' : 'Exit' },
        { label: 'Low premium',   key: 'decay_action', fmt: r => _DC_DECAY[r.decay_action] || r.decay_action },
        { label: 'Part at',       key: 'partial_pct', fmt: r => r.partial_pct ? `${r.partial_pct}%` : 'Off' },
        { label: 'Target',        key: 'target_pct',  fmt: r => r.target_pct ? `${r.target_pct}%` : 'Off' },
        { label: 'Stop',          key: 'stop_pct',    fmt: r => r.stop_pct ? `${r.stop_pct}%` : 'Off' },
        { label: 'Exit before',   key: 'exit_sessions_before_expiry', fmt: r => `${r.exit_sessions_before_expiry} d` },
        { label: 'Vol. ratio ≥',  key: 'min_iv_ratio', fmt: r => r.min_iv_ratio ? Number(r.min_iv_ratio).toFixed(2) : 'Off' },
        { label: 'VIX ≥',         key: 'min_vix',     fmt: r => r.min_vix || 'Off' },
        { label: 'Months',        key: 'total_trades', fmt: r => `${r.total_trades} of ${r.months}` },
        { label: 'Win%',          key: 'win_rate',    fmt: r => `${(r.win_rate ?? 0).toFixed(1)}%` },
        { label: 'Net P&L (₹)',   key: 'net_pnl_rupees', fmt: r => _rs(r.net_pnl_rupees) },
        { label: 'Max DD (₹)',    key: 'max_drawdown_rupees', fmt: r => `<span class="pnl-negative">₹${Math.round(r.max_drawdown_rupees || 0).toLocaleString('en-IN')}</span>` },
        { label: 'Worst (₹)',     key: 'worst_rupees', fmt: r => _rs(r.worst_rupees) },
        { label: 'Capital (₹)',   key: 'capital_needed', fmt: r => '₹' + Math.round(r.capital_needed || 0).toLocaleString('en-IN') },
        { label: 'Return a year', key: 'return_year', fmt: r => _crPct(r.return_year) },
        { label: 'Prof. Factor',  key: 'profit_factor', fmt: r => (r.profit_factor || 0).toFixed(2) },
        { label: 'Score',         key: 'score',       fmt: r => Number(r.score).toFixed(2) },
        { label: '1st half (₹)',  key: 'net_first',   fmt: r => _rs(r.net_first) },
        { label: '2nd half (₹)',  key: 'net_second',  fmt: r => _rs(r.net_second) },
        { label: 'Years +',       key: 'years_up',    fmt: r => `${r.years_up} / ${r.years}` },
        { label: 'Same',          key: 'same',        fmt: r => r.same },
        { label: '',              key: null,          fmt: () => '' },   // Use button
    ];

    function applyDcOptResult(r) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = String(v); };
        set('dcEntryDay', r.entry_day);
        set('dcCallDelta', r.call_delta);
        set('dcPutDelta', r.put_delta);
        set('dcCallShift', r.call_shift);
        set('dcCheck', r.check);
        set('dcBreach', r.on_breach);
        set('dcDecayAction', r.decay_action);
        set('dcPartial', r.partial_pct);
        set('dcTarget', r.target_pct);
        set('dcStop', r.stop_pct);
        set('dcExitBefore', r.exit_sessions_before_expiry);
        set('dcIvRatio', r.min_iv_ratio ?? 0);
        set('dcMinVix', r.min_vix ?? 0);
        window.showNotification?.(`Applied: ${r.entry_day === 'after_expiry' ? 'after expiry' : 'first session'} · Δ ${r.call_delta} / ${r.put_delta} · `
            + `net ₹${Math.round(r.net_pnl_rupees).toLocaleString('en-IN')} · win ${(r.win_rate ?? 0).toFixed(0)}%`, 'success');
    }

    function renderDcBoard(data) {
        const s = data.summary || {};
        const day = d => d ? new Date(d + 'T00:00').toLocaleDateString('en-GB', { month: 'short', year: 'numeric' }) : '';
        const parts = [
            `${(data.total_combos_tested || 0).toLocaleString('en-IN')} settings · ${(data.total || 0).toLocaleString('en-IN')} different results with ≥ ${data.min_trades} closed months`,
            `${data.months} months from ${day(data.priced_from)}, 2nd half from ${day(data.middle)}`,
            `${data.lots} × ${data.lot_size} on ₹${Math.round(data.capital || 0).toLocaleString('en-IN')}`,
        ];
        if (data.months_left) parts.push(`⏳ ${data.months_left} older months not read yet: the ${data.budget.toLocaleString('en-IN')}-request limit was reached. Press Recalculate to go further back`);
        if (s.breeze_errors) parts.push(`⚠ ${s.breeze_errors} ICICI requests failed: ${s.last_breeze_error || ''}`);
        const meta = document.getElementById('dcOptMeta');
        if (meta) meta.textContent = parts.join(' · ');
        _mountSingleOptGrid('dcOptGrid', data.results || [], DC_OPT_COLS, 'score', applyDcOptResult);
        document.getElementById('doubleCalendarOptimisePanel').style.display = '';
        document.getElementById('dcRecalcOptBtn').style.display = '';
    }

    async function runDcOptimise(recalculate) {
        const btn = document.getElementById(recalculate ? 'dcRecalcOptBtn' : 'runOptimiseBtn');
        const text = btn.textContent;
        const myRun = ++_dcOptRun;
        const stale = () => myRun !== _dcOptRun || strategySelect?.value !== 'double_calendar';
        btn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; btn.disabled = true;
        document.getElementById('doubleCalendarOptimisePanel').style.display = 'none';
        _showOptLoader('Finding best params…', 'Starting…');
        try {
            let data = await (await fetch('/api/backtest/double-calendar/optimise', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(_dcPayload()),
            })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Optimisation failed');
            const taskId = data.task_id;
            do {
                await new Promise(r => setTimeout(r, 2500));
                if (stale()) return;
                data = await (await fetch(`/api/backtest/call-ratio/status/${taskId}`)).json();
                if (stale()) return;
                const p = data.progress || {};
                if (data.status === 'running') _showOptLoader('Finding best params…', !p.total ? `${p.stage || ''} · ${data.elapsed || 0}s`
                    : `${p.done || 0} of ${p.total} entry days, newest first · ${p.requests || 0} ICICI requests${p.stage === 'scoring' ? ' · scoring' : ''} · ${data.elapsed || 0}s`);
            } while (data.status === 'running');
            if (!data.success) throw new Error(data.error || 'Optimisation failed');
            renderDcBoard(data);
            if (data.best) applyDcOptResult(data.best);
        } catch (err) {
            if (stale()) return;
            console.error('Double Calendar optimise error:', err);
            window.showNotification(err.message || 'Optimisation failed', 'error');
        } finally {
            btn.textContent = text; btn.disabled = false;
            if (myRun === _dcOptRun) _hideOptLoader();
        }
    }
    document.getElementById('dcRecalcOptBtn')?.addEventListener('click', () => runDcOptimise(true));

    // ── Weekly CPR Breakout — Find Best Params ──────────────────────────
    // Sweeps Target × W CPR Width × Min 1H Range × Direction (192 combos)
    // over the Symbol box's stock(s) and the Start/End dates, scored on the
    // FUTURES basis (sweeping option legs would be tens of thousands of ICICI
    // requests). Ranked by net ₹; "Last 3 yrs" is the end of the range on its
    // own — a combo whose total comes from old years shows up there.
    const _rs = v => `<span class="${v >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(v >= 0 ? '+' : '') + '₹' + Math.round(v).toLocaleString('en-IN')}</span>`;
    const WCB_OPT_COLS = [
        { label: '#',              key: null,                   fmt: (r, i) => i + 1 },
        { label: 'Target',         key: 'rr_ratio',             fmt: r => `1 : ${r.rr_ratio}` },
        { label: 'W CPR Width',    key: 'max_cpr_ratio',        fmt: r => r.max_cpr_ratio === 'any' ? 'Any' : `≤ ${r.max_cpr_ratio}×` },
        { label: 'Min 1H Range',   key: 'min_range_pct',        fmt: r => r.min_range_pct ? `${r.min_range_pct}%` : 'Off' },
        { label: 'Direction',      key: 'direction',            fmt: r => r.direction === 'both' ? 'Buy & Sell' : (r.direction === 'buy' ? 'Buy' : 'Sell') },
        { label: 'Trades',         key: 'total_trades',         fmt: r => r.total_trades },
        { label: 'Win%',           key: 'win_rate',             fmt: r => `${r.win_rate ?? 0}%` },
        // Named after the backtest cards they match: "Total P&L" there is
        // gross (before brokerage), "Net P&L (₹)" is after it.
        { label: 'Total P&L (gross)', key: 'gross_pnl_rupees',  fmt: r => _rs(r.gross_pnl_rupees || 0) },
        { label: 'Net P&L (₹)',    key: 'net_pnl_rupees',       fmt: r => _rs(r.net_pnl_rupees) },
        { label: 'Avg / Trade',    key: 'avg_pnl_rupees',       fmt: r => _rs(r.avg_pnl_rupees) },
        { label: 'Prof. Factor',   key: 'profit_factor_rupees', fmt: r => (r.profit_factor_rupees || 0).toFixed(2) },
        { label: 'Max DD (₹)',     key: 'max_drawdown_rupees',  fmt: r => `<span class="pnl-negative">₹${Math.round(Math.abs(r.max_drawdown_rupees || 0)).toLocaleString('en-IN')}</span>` },
        { label: 'Last 3 yrs',     key: 'recent_net_rupees',    fmt: r => r.recent_trades
              ? `${_rs(r.recent_net_rupees)} <small>(${r.recent_trades} · ${r.recent_win_rate}%)</small>` : '—' },
        { label: '',               key: null,                   fmt: () => '' },   // Use button
    ];

    function renderWcbOptResults(data) {
        const panel     = document.getElementById('weeklyCprBreakoutOptimisePanel');
        const metaEl    = document.getElementById('wcbOptMeta');
        const recalcBtn = document.getElementById('wcbRecalcOptBtn');
        const basisTxt = data.basis === 'option'
            ? 'Stock option ₹ (ATM, ICICI premiums) — same as the backtest'
            : (data.basis_note === 'all_stocks'
                ? 'Futures ₹ — ALL STOCKS is scored on futures (pricing every option would be thousands of ICICI requests); "Use" switches P&L Basis to Futures so the backtest matches'
                : data.basis_note === 'sensex'
                    ? 'Futures ₹ — SENSEX options are on BSE, not priced'
                    : 'Futures ₹ — same as the backtest');
        if (metaEl) metaEl.textContent =
            `${data.total_combos_tested} combos · ${data.total} with ≥ ${data.min_trades} trades · `
            + `${data.symbols_used} stock${data.symbols_used === 1 ? '' : 's'} · ${basisTxt}`;
        // "Use" also sets the basis the sweep scored on, so the backtest of a
        // row reproduces that row.
        _wcbOptBasis = data.basis || 'futures';
        _mountSingleOptGrid('wcbOptGrid', data.results || [], WCB_OPT_COLS, 'net_pnl_rupees', applyWcbOptResult);
        if (panel)     panel.style.display     = '';
        if (recalcBtn) recalcBtn.style.display = '';
        if (data.best) applyWcbOptResult(data.best);
    }

    let _wcbOptBasis = 'futures';
    function applyWcbOptResult(r) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        set('wcbBasis', _wcbOptBasis);
        set('wcbRrRatio', String(r.rr_ratio));
        set('wcbMaxRatio', String(r.max_cpr_ratio));
        set('wcbMinRange', String(r.min_range_pct));
        set('wcbDirection', r.direction);
        if (window.showNotification) window.showNotification(
            `Applied: 1:${r.rr_ratio} · W CPR ${r.max_cpr_ratio === 'any' ? 'any' : '≤ ' + r.max_cpr_ratio + '×'}`
            + ` · 1H range ${r.min_range_pct ? '≥ ' + r.min_range_pct + '%' : 'off'} · ${r.direction}`
            + ` · ${_wcbOptBasis === 'option' ? 'option' : 'futures'} basis · Win% ${r.win_rate}%`, 'success');
    }

    // ── 3 SuperTrend Touch — Find Best Params ──────────────────────────
    // 2,400 combos (direction × touch tolerance × min wick × colour × entry × target) over
    // the backtest's universe and dates; a row's backtest reproduces it.
    let _tstOptRun = 0;
    const _tstPct = v => `${Number(v)}%`;
    const TST_OPT_COLS = [
        { label: '#',              key: null,                   fmt: (r, i) => i + 1 },
        { label: 'Timeframe',      key: 'timeframe',            fmt: r => r.timeframe ? r.timeframe.replace('minute', ' min') : 'Daily' },
        { label: 'Direction',      key: 'direction',            fmt: r => r.direction === 'both' ? 'Buy & Sell' : (r.direction === 'buy' ? 'Buy' : 'Sell') },
        { label: 'Touch Tol.',     key: 'tol_pct',              fmt: r => r.tol_pct ? _tstPct(r.tol_pct) : 'Exact' },
        { label: 'Min Wick',       key: 'min_wick_pct',         fmt: r => r.min_wick_pct ? `≥ ${_tstPct(r.min_wick_pct)}` : 'Any' },
        { label: 'Colour',         key: 'color',                fmt: r => r.color === 'match' ? 'Green / Red' : 'Any' },
        { label: 'Signal',         key: 'confirm_days',         fmt: r => r.confirm_days ? `Touch +${r.confirm_days}d` : 'Touch only' },
        { label: 'Break',          key: 'break_days',           fmt: r => _tstOptIntraday ? `≤ ${r.break_days} candle${r.break_days > 1 ? 's' : ''}` : `≤ ${r.break_days}d` },
        { label: 'Buffer',         key: 'buffer_pct',           fmt: r => r.buffer_pct ? `${r.buffer_pct}%` : '0' },
        { label: 'Target',         key: 'rr',                   fmt: r => r.rr === 'none' ? 'Trail (10,4)' : `1 : ${r.rr}` },
        { label: 'Trades',         key: 'total_trades',         fmt: r => r.total_trades },
        { label: 'Win%',           key: 'win_rate',             fmt: r => `${r.win_rate ?? 0}%` },
        { label: 'Total P&L (gross)', key: 'gross_pnl_rupees',  fmt: r => _rs(r.gross_pnl_rupees || 0) },
        { label: 'Net P&L (₹)',    key: 'net_pnl_rupees',       fmt: r => _rs(r.net_pnl_rupees) },
        { label: 'Avg / Trade',    key: 'avg_pnl_rupees',       fmt: r => _rs(r.avg_pnl_rupees) },
        { label: 'Prof. Factor',   key: 'profit_factor_rupees', fmt: r => (r.profit_factor_rupees || 0).toFixed(2) },
        { label: 'Max DD (₹)',     key: 'max_drawdown_rupees',  fmt: r => `<span class="pnl-negative">₹${Math.round(Math.abs(r.max_drawdown_rupees || 0)).toLocaleString('en-IN')}</span>` },
        _CAP_COL(r => _capNeed(r, 1, 1, r.max_drawdown_rupees), 'Daily: shown for the leading rows only'),
        { label: 'Net ÷ DD',       key: 'net_dd',               fmt: r => r.net_dd == null ? '—' : Number(r.net_dd).toFixed(2) },
        // Low DD AND high net: the lower of the row's net and low-DD percentiles (100 = best
        // on both); ★ = no row has more net for the same or less DD.
        { label: 'Low DD + Net',   key: 'bal_score',            fmt: r => r.bal_score == null ? '—'
              : `${r.frontier ? '<span title="Best net for this drawdown: no row earns more with the same or less DD" style="color:#d4a017;">★</span> ' : ''}${Number(r.bal_score).toFixed(0)}` },
        { label: 'Recent',         key: 'recent_net_rupees',    fmt: r => r.recent_trades
              ? `${_rs(r.recent_net_rupees)} <small>(${r.recent_trades} · ${r.recent_win_rate}%)</small>` : '—' },
        { label: '',               key: null,                   fmt: () => '' },   // Use button
    ];
    let _tstOptIntraday = false;

    function renderTstOptResults(data, rerank) {
        _tstOptIntraday = !!data.timeframe;
        const panel     = document.getElementById('tripleStOptimisePanel');
        const metaEl    = document.getElementById('tstOptMeta');
        const recalcBtn = document.getElementById('tstRecalcOptBtn');
        if (metaEl) metaEl.textContent =
            `${data.total_combos_tested} combos · ${data.total} with ≥ ${data.min_trades} trades · `
            + `${data.symbols_used} symbol${data.symbols_used === 1 ? '' : 's'} · `
            + (data.capital
                ? `up to ₹${Math.round(data.capital).toLocaleString('en-IN')} a trade, delivery charges`
                : `₹ at ${data.lots} lot${data.lots === 1 ? '' : 's'}, ₹300 a trade`)
            + (data.timeframe ? ` · ${data.symbol} on ${(data.timeframes || [data.timeframe]).map(t => t.replace('minute', 'm')).join(' / ')} candles, ${data.premium ? '≈₹' + data.premium : 'ATM'} CE/PE`
                + (data.unpriced ? ` · ${data.unpriced} trade${data.unpriced === 1 ? '' : 's'} had no option candles${data.unpriced_in_market ? ' (market hours: not fetched — re-run after 15:45)' : ''}` : '')
                : (data.max_open ? (data.compound ? ` · ${data.max_open} positions to start, growing with profit` : ` · ≤ ${data.max_open} positions open`) : ' · no position cap'))
            + ` · "Recent" = from ${data.recent_from}`
            + ' · in-sample: check a row on dates it was not swept on';
        const tstRank = document.getElementById('tstOptRank');
        const rankKey = tstRank ? tstRank.value : 'net';
        const frontierOnly = rankKey === 'frontier';
        const rows = frontierOnly ? (data.results || []).filter(r => r.frontier) : (data.results || []);
        _mountSingleOptGrid('tstOptGrid', rows, TST_OPT_COLS, 'net_pnl_rupees', applyTstOptResult);
        _applyTstRank(rankKey);
        _tstLastData = data;
        // 🧩 New Combined reads the board from here: the leading rows carry their trade books
        // (one row per stock trade, its own symbol in the book's 11th field).
        const tstGrid = document.getElementById('tstOptGrid');
        if (tstGrid) tstGrid._board = {
            results: (data.results || []).filter(r => Array.isArray(r.book) && r.book.length),
            strategy: 'triple_st', symbol: data.symbol || 'F&O stocks', cost_mult: 1, options: !!data.timeframe,
            swept: ['direction', 'tol_pct', 'min_wick_pct', 'color', 'confirm_days', 'break_days', 'buffer_pct', 'rr'],
            start_date: data.start_date, end_date: data.end_date,
        };
        if (panel)     panel.style.display     = '';
        if (recalcBtn) recalcBtn.style.display = '';
        if (data.best && !rerank) applyTstOptResult(data.best);
    }

    // Rank by: the board's sort presets ('Max profit' is the grid's own default).
    let _tstLastData = null;
    const _TST_RANKS = {
        net:      { key: 'net_pnl_rupees',      dir: 'desc' },
        balance:  { key: 'bal_score',           dir: 'desc' },
        frontier: { key: 'max_drawdown_rupees', dir: 'asc'  },
        low_dd:   { key: 'max_drawdown_rupees', dir: 'asc'  },
        net_dd:   { key: 'net_dd',              dir: 'desc' },
    };
    function _applyTstRank(rankKey) {
        const r = _TST_RANKS[rankKey] || _TST_RANKS.net;
        if (window.DataGrid && DataGrid.setSort) DataGrid.setSort('tstOptGrid', r.key, r.dir);
    }
    const tstRankSel = document.getElementById('tstOptRank');
    if (tstRankSel) {
        try { const v = localStorage.getItem('tst_opt_rank'); if (v && _TST_RANKS[v]) tstRankSel.value = v; } catch (_) {}
        tstRankSel.addEventListener('change', () => {
            try { localStorage.setItem('tst_opt_rank', tstRankSel.value); } catch (_) {}
            if (_tstLastData) renderTstOptResults(_tstLastData, true);
        });
    }

    function applyTstOptResult(r) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        // The row's timeframe first (its defaults), then the row's own settings over them;
        // the dates and symbol the board ran on are kept.
        if (r.timeframe && document.getElementById('tstTimeframe')?.value !== r.timeframe) {
            set('tstTimeframe', r.timeframe);
            applyTstTimeframe(false);
        }
        set('tstDirection', r.direction);
        set('tstTol', String(r.tol_pct));
        set('tstWick', String(r.min_wick_pct));
        set('tstGap', r.gap || 'skip');
        set('tstBuffer', String(r.buffer_pct ?? 0.5));
        set('tstBreakDays', String(r.break_days || 1));
        set('tstColor', r.color || 'any');
        set('tstConfirm', String(r.confirm_days ?? 1));
        set('tstRr', r.rr === 'none' ? 'none' : String(r.rr));
        if (r.timeframe) {
            set('tstVwap', r.vwap_side ? 'true' : 'false');
            set('tstMinAdx', String(r.min_adx || 0));
            set('tstSquareOff', r.square_off || '15:15');
        }
        if (window.showNotification) window.showNotification(
            `Applied: ${r.timeframe ? r.timeframe.replace('minute', ' min') + ' · ' : ''}${r.direction} · touch ${r.tol_pct ? r.tol_pct + '%' : 'exact'} · wick `
            + `${r.min_wick_pct ? '≥ ' + r.min_wick_pct + '%' : 'any'} · `
            + `break ≤ ${r.break_days}d, buffer ${r.buffer_pct ?? 0}% · `
            + `${r.color === 'match' ? 'green/red candle · ' : ''}`
            + `${r.rr === 'none' ? 'trail (10,4)' : '1:' + r.rr} · Win% ${r.win_rate}%`, 'success');
    }

    // ── OI + Premium Momentum — Find Best Params ───────────────────────
    // ★ Video = the page's settings (his rules); every other row is a grid over what he sets by hand
    // (target %, range × ATR, the S/R lines) and the two part-1 rules, then a one-box walk over the rest.
    let _omOptRun = 0;
    const _omYes = v => v ? 'On' : 'Off';
    const OM_SR = { after_fail: 'After a miss', on: 'Always', off: 'Off', vix: 'VIX < 13' };
    const OM_OPT_COLS = [
        { label: '#',            key: null,                  fmt: (r, i) => r._current ? '★ Page' : i + 1 },
        { label: 'Target %',     key: 'target_pct',          fmt: r => `${r.target_pct}%` },
        { label: 'Cap',          key: 'target_cap',          fmt: r => r.target_cap },
        { label: 'Basket',       key: 'basket',              fmt: r => r.basket === 'atm' ? 'ATM' : 'Parity' },
        { label: 'Exits',        key: 'exit_bars',           fmt: r => `${r.exit_bars || '5m'} · TSL ${r.tsl_exit || 'close'}` },
        { label: 'Min VIX',      key: 'min_vix',             fmt: r => r.min_vix },
        { label: 'Range × ATR',  key: 'max_range_atr',       fmt: r => r.max_range_atr ? `≤ ${r.max_range_atr}` : 'by VIX' },
        { label: 'S/R lines',    key: 'sr_block',            fmt: r => OM_SR[r.sr_block] || r.sr_block },
        { label: 'Index side',   key: 'index_side',          fmt: r => _omYes(r.index_side) },
        { label: 'Stop after win', key: 'stop_after_win',    fmt: r => _omYes(r.stop_after_win) },
        { label: 'Day goal',       key: 'day_goal_pts',      fmt: r => r.day_goal_pts ? `${r.day_goal_pts} pts` : 'any win' },
        { label: 'SL × ATR',     key: 'sl_atr',              fmt: r => r.sl_atr },
        { label: 'Trail',        key: 'trail',               fmt: r => r.trail === 'running' ? 'Every high' : r.trail === 'off' ? 'Off' : 'Equal move' },
        { label: 'Wick ≤',       key: 'max_upper_wick_pct',  fmt: r => `${r.max_upper_wick_pct}%` },
        { label: 'OI ≥',         key: 'oi_share_pct',        fmt: r => `${r.oi_share_pct}%` },
        { label: 'Premium ±',    key: 'prem_pct',            fmt: r => `${r.prem_pct}%` },
        { label: 'Momentum',     key: 'momentum_need',       fmt: r => `${r.momentum_need} of 3 · ${({ premium: 'premium %', high: 'higher high', close: 'close > close', close_high: 'close > high' })[r.momentum_rule] || r.momentum_rule}` },
        { label: 'Target pull',  key: 'sr_target',           fmt: r => r.sr_target === 'off' ? 'Off' : 'On' },
        { label: 'Near level',   key: 'sr_near',             fmt: r => r.sr_near === 'next' ? 'next level' : 'halfway' },
        { label: 'Trades',       key: 'total_trades',        fmt: r => r.total_trades },
        { label: 'Win%',         key: 'win_rate',            fmt: r => `${r.win_rate}%` },
        { label: 'Net P&L (₹)',  key: 'net_pnl_rupees',      fmt: r => _rs(r.net_pnl_rupees) },
        { label: 'Prof. Factor', key: 'profit_factor',       fmt: r => (r.profit_factor || 0).toFixed(2) },
        { label: 'Max DD (₹)',   key: 'max_drawdown_rupees', fmt: r => `<span class="pnl-negative">₹${Math.round(r.max_drawdown_rupees || 0).toLocaleString('en-IN')}</span>` },
        _CAP_COL(r => _capNeed(r, 1, 1, r.max_drawdown_rupees)),
        { label: 'Net ÷ DD',     key: 'net_dd',              fmt: r => r.net_dd == null ? '—' : Number(r.net_dd).toFixed(2) },
        { label: '1st half',     key: 'first_half_rupees',   fmt: r => _rs(r.first_half_rupees || 0) },
        { label: '2nd half',     key: 'second_half_rupees',  fmt: r => _rs(r.second_half_rupees || 0) },
        { label: '',             key: null,                  fmt: () => '' },   // Use button
    ];

    // The OI + Premium Momentum boxes as the routes read them — the run, Find Best Params and the 📈 Option Chart.
    window.omPayload = function () {
        const $ = (id) => document.getElementById(id);
        const v = (id, d) => $(id)?.value || d;
        const n = (id, d) => { const x = parseFloat($(id)?.value); return Number.isFinite(x) ? x : d; };
        return {
            direction: v('omDirection', 'both'), basket: v('omBasket', 'parity'),
            max_upper_wick_pct: n('omWick', 40), max_range_atr: n('omRangeAtr', 1.5),
            prem_pct: n('omPrem', 5), opp_prem_max: v('omOppPrem', '0'), oi_share_pct: n('omOi', 50),
            momentum_need: n('omMomNeed', 2), momentum_rule: v('omMomRule', 'premium'),
            skip_events: $('omSkipEvents')?.checked ?? false,
            sr_block: v('omSr', 'on'), sr_rule: v('omSrRule', 'afl'), sr_atr: n('omSrAtr', 1), sr_cap: n('omSrCap', 20), sr_pe_pts: n('omSrPe', 30),
            index_side: $('omIndexSide')?.checked ?? false, stop_after_win: $('omStopWin')?.checked ?? false,
            day_goal_pts: n('omDayGoal', 0), min_vix: n('omMinVix', 0),
            entry_start: v('omEntryStart', '09:25'), pe_entry_start: v('omPeEntryStart', '09:40'), entry_end: v('omEntryEnd', '14:50'), pe_sr_open: $('omPeSrOpen')?.checked ?? false,
            max_trades_per_day: n('omMaxTrades', 0), reentry: v('omReentry', 'red'), one_at_a_time: $('omOneAtATime')?.checked ?? false,
            sl_atr: n('omSlAtr', 1.5), sl_atr_tf: +v('omSlAtrTf', '5'),
            target_rule: v('omTargetRule', 'afl'), target_pct: n('omTargetPct', 100), target_cap: n('omTargetCap', 50),
            side_vix: n('omSideVix', 13), side_cap: n('omSideCap', 15),
            sr_target: $('omSrTarget')?.checked ?? false, sr_near: v('omSrNear', 'half'),
            lock_at: n('omLockAt', 95), lock_to: n('omLockTo', 90), trail: v('omTrail', 'candle'),
            tsl_exit: v('omTslExit', 'close'), exit_bars: v('omExitBars', '5m'), exit_cutoff: v('omCutoff', '15:15'),
        };
    };

    function applyOmOptResult(r) {
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
        const tick = (id, v) => { const el = document.getElementById(id); if (el) el.checked = !!v; };
        set('omTargetPct', r.target_pct);
        set('omRangeAtr', r.max_range_atr);
        set('omSr', r.sr_block);
        tick('omIndexSide', r.index_side);
        tick('omStopWin', r.stop_after_win);
        set('omDayGoal', r.day_goal_pts ?? 0);
        set('omSlAtr', r.sl_atr);
        set('omTrail', r.trail);
        set('omWick', r.max_upper_wick_pct);
        set('omOi', r.oi_share_pct);
        set('omPrem', r.prem_pct);
        set('omMomNeed', r.momentum_need);
        set('omMomRule', r.momentum_rule || 'premium');
        if (r.target_cap != null) set('omTargetCap', r.target_cap);
        if (r.tsl_exit) set('omTslExit', r.tsl_exit);
        if (r.exit_bars) set('omExitBars', r.exit_bars);
        if (r.basket) set('omBasket', r.basket);
        if (r.min_vix != null) set('omMinVix', r.min_vix);
        tick('omSrTarget', r.sr_target !== 'off');
        set('omSrNear', r.sr_near || 'half');
        if (window.showNotification) window.showNotification(
            `Applied${r._current ? ' ★ Page' : ''}: target ${r.target_pct}% · range ${r.max_range_atr ? '≤ ' + r.max_range_atr + ' × ATR' : 'by VIX'} · S/R ${OM_SR[r.sr_block] || r.sr_block}`
            + ` · ${r.total_trades} trades · Net ₹${Math.round(r.net_pnl_rupees).toLocaleString('en-IN')} — Run Backtest to see its trades`, 'success');
    }

    async function runOmOptimise() {
        const panel    = document.getElementById('omOptimisePanel');
        const optimBtn = document.getElementById('runOptimiseBtn');
        const origText = optimBtn ? optimBtn.textContent : '';
        if (optimBtn) { optimBtn.textContent = '⏳ Running…'; optimBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        const myRun = ++_omOptRun;
        const done = () => { if (optimBtn) { optimBtn.textContent = origText; optimBtn.disabled = false; } };
        try {
            // the page's own run builds the payload (every box); it is the ★ row
            let cap = null;
            window._btCapture = (c) => { cap = c; };
            runBtn.click();
            window._btCapture = null;
            if (!cap) throw new Error('Could not read the OI Momentum settings');
            _showOptLoader('Finding best params…', 'Starting…');
            let data = await (await fetch('/api/backtest/oi-momentum/optimise', {
                method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(cap.payload),
            })).json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Optimisation failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _omOptRun) return;
                data = await (await fetch(`/api/backtest/st-bb-rsi/status/${taskId}`)).json();
                if (myRun !== _omOptRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader(p.unit === 'combos' ? 'Finding best params…' : 'Reading the five strikes\' option minutes…',
                    `${p.done || 0} / ${p.total || 0} ${p.unit || ''} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            done();
            if (data.success === false) throw new Error(data.error || 'Optimisation failed');
            const meta = document.getElementById('omOptMeta');
            if (meta) meta.textContent = `${data.tested} combos · ${data.days} of ${data.sessions} sessions`
                + (data.missing ? ` (${data.missing} without option data yet)` : '')
                + ` · ${data.start_date} → ${data.end_date} · ₹ at ${data.lots} lot${data.lots === 1 ? '' : 's'} × ${data.lot_value}, brokerage a trade`
                + ` · ≥ ${data.min_trades} trades · halves split at ${data.split}`
                + ' · ★ Video = the page\'s settings · in-sample: a row good in only one half is luck';
            _mountSingleOptGrid('omOptGrid', data.results || [], OM_OPT_COLS, 'net_pnl_rupees', applyOmOptResult);
            if (panel) { panel.style.display = ''; panel.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
        } catch (err) {
            window._btCapture = null;
            if (myRun !== _omOptRun) return;
            _hideOptLoader();
            done();
            console.error('OI Momentum optimise error:', err);
            window.showNotification(err.message || 'Optimisation failed', 'error');
        }
    }

    async function runTstOptimise(recalculate) {
        const panel     = document.getElementById('tripleStOptimisePanel');
        const recalcBtn = document.getElementById('tstRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        const myRun = ++_tstOptRun;
        const done = () => { if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; } };
        _showOptLoader('Finding best params…', 'Starting…');
        try {
            const resp = await fetch('/api/backtest/triple-supertrend/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    timeframe:  document.getElementById('tstTimeframe')?.value || '5minute',
                    symbol:     selectedSymbol === ALL_STOCKS ? '' : (selectedSymbol || '').toUpperCase(),
                    start_date: document.getElementById('startDate')?.value,
                    end_date:   document.getElementById('endDate')?.value,
                    capital:    Math.max(0, parseFloat(document.getElementById('tstCapital')?.value ?? 10000) || 0),
                    max_open:   Math.max(0, parseInt(document.getElementById('tstMaxOpen')?.value ?? 10) || 0),
                    compound:   (document.getElementById('tstCompound')?.value || 'true') === 'true',
                    lots:       Math.max(1, parseInt(document.getElementById('tstLots')?.value || 1)),
                    ...tstTrendFilters(), ...window.BtDelay.of('triple-supertrend'),
                }),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Optimisation failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 1500));
                if (myRun !== _tstOptRun) return;
                data = await (await fetch(`/api/backtest/triple-supertrend/status/${taskId}`)).json();
                if (myRun !== _tstOptRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Finding best params…',
                    `${p.done || 0} / ${p.total || 0} ${p.unit || 'symbols · 5,760 combos each'} · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            done();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Optimisation failed');
            renderTstOptResults(data);
        } catch (err) {
            if (myRun !== _tstOptRun) return;
            _hideOptLoader();
            done();
            console.error('3 SuperTrend Touch optimise error:', err);
            window.showNotification(err.message || 'Optimisation failed', 'error');
        }
    }
    const tstRecalcBtn = document.getElementById('tstRecalcOptBtn');
    if (tstRecalcBtn) tstRecalcBtn.addEventListener('click', () => runTstOptimise(true));

    async function runWcbOptimise(recalculate) {
        const panel     = document.getElementById('weeklyCprBreakoutOptimisePanel');
        const recalcBtn = document.getElementById('wcbRecalcOptBtn');
        const optimBtn  = document.getElementById('runOptimiseBtn');
        const activeBtn = recalculate ? recalcBtn : optimBtn;
        const origText  = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + 'Running…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        const myRun = ++_wcbOptRun;
        const done = () => { if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; } };
        _showOptLoader('Finding best params…', 'Starting…');
        try {
            const resp = await fetch('/api/backtest/weekly-cpr-breakout/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    symbol:     selectedSymbol === ALL_STOCKS ? '' : (selectedSymbol || '').toUpperCase(),
                    start_date: document.getElementById('startDate')?.value,
                    end_date:   document.getElementById('endDate')?.value,
                    // Not swept — scored under the values the single run uses.
                    exit_time:  document.getElementById('wcbExitTime')?.value || '15:20',
                    lots:       Math.max(1, parseInt(document.getElementById('wcbLots')?.value || 1)),
                    basis:      document.getElementById('wcbBasis')?.value || 'option',
            signal:     document.getElementById('wcbSignal')?.value || 'candle',
            candle_type: document.getElementById('wcbCandleType')?.value || 'all',
                }),
            });
            let data = await resp.json();
            if (!data.success || !data.task_id) throw new Error(data.error || 'Optimisation failed');
            const taskId = data.task_id;
            while (true) {
                await new Promise(r => setTimeout(r, 2500));
                if (myRun !== _wcbOptRun) return;
                data = await (await fetch(`/api/backtest/weekly-cpr-breakout/optimise/status/${taskId}`)).json();
                if (myRun !== _wcbOptRun) return;
                if (data.status !== 'running') break;
                const p = data.progress || {};
                _showOptLoader('Finding best params…',
                    `${p.done || 0} / ${p.total || 0} stocks · 4 targets each · ${data.elapsed || 0}s`);
            }
            _hideOptLoader();
            done();
            if (!data.success || data.status === 'error') throw new Error(data.error || 'Optimisation failed');
            renderWcbOptResults(data);
        } catch (err) {
            if (myRun !== _wcbOptRun) return;
            _hideOptLoader();
            done();
            console.error('Weekly CPR Breakout optimise error:', err);
            window.showNotification(err.message || 'Optimisation failed', 'error');
        }
    }
    const wcbRecalcBtn = document.getElementById('wcbRecalcOptBtn');
    if (wcbRecalcBtn) wcbRecalcBtn.addEventListener('click', () => runWcbOptimise(true));

    // ── Swing Momentum Optimise ──────────────────────────────────────────
    const smRecalcOptBtn = document.getElementById('smRecalcOptBtn');
    if (smRecalcOptBtn) smRecalcOptBtn.addEventListener('click', () => _runSmOptimise(true));

    const smGoLiveBtnEl = document.getElementById('smGoLiveBtn');
    if (smGoLiveBtnEl) smGoLiveBtnEl.addEventListener('click', _smGoLiveFromForm);

    async function _runSmOptimise(recalculate) {
        const panel      = document.getElementById('smOptimisePanel');
        const recalcBtn  = document.getElementById('smRecalcOptBtn');
        const activeBtn  = recalculate ? recalcBtn : optimiseBtn;
        const origText   = activeBtn ? activeBtn.textContent : '';
        if (activeBtn) { activeBtn.textContent = (recalculate ? '' : '⏳ ') + '0s…'; activeBtn.disabled = true; }
        if (panel) panel.style.display = 'none';
        _showOptLoader('Finding best params…', 'Sweeping index / Top-N / exit-rank combos…');

        try {
            const resp = await fetch('/api/backtest/swing-momentum/optimise', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    start_date:     document.getElementById('startDate').value,
                    end_date:       document.getElementById('endDate').value,
                    investment:     parseFloat(document.getElementById('smInvestment')?.value || '100000'),
                    rebalance_freq: document.getElementById('smRebalFreq')?.value || 'monthly',
                    recalculate:    recalculate,
                })
            });
            const data = await resp.json();
            if (!data.success) {
                window.showNotification(data.error || 'Optimisation failed', 'error');
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                _hideOptLoader();
                return;
            }
            // Cached result comes back immediately — render straight away
            if (data.from_cache) {
                _hideOptLoader();
                _renderSmOptResults(data);
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                return;
            }
            // Long-running task: poll status endpoint until complete
            _pollSmOptimise(data.task_id, activeBtn, origText, Date.now());
        } catch (err) {
            console.error('SM Optimise error:', err);
            window.showNotification('Optimisation request failed', 'error');
            if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
            _hideOptLoader();
        }
    }

    function _pollSmOptimise(taskId, activeBtn, origText, startMs) {
        const MAX_WAIT_MS = 10 * 60 * 1000; // 10 min hard stop

        function tick() {
            const elapsed = Math.round((Date.now() - startMs) / 1000);
            if (activeBtn) activeBtn.textContent = (recalculate ? '' : '⏳ ') + `${elapsed}s…`;
            _showOptLoader('Finding best params…', `${elapsed}s elapsed`);

            if (Date.now() - startMs > MAX_WAIT_MS) {
                window.showNotification('Optimisation timed out — try a shorter date range', 'error');
                if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                _hideOptLoader();
                return;
            }

            fetch(`/api/backtest/swing-momentum/optimise/status/${taskId}`)
                .then(r => r.json())
                .then(data => {
                    if (data.status === 'running') {
                        setTimeout(tick, 2000);
                        return;
                    }
                    if (activeBtn) { activeBtn.textContent = origText; activeBtn.disabled = false; }
                    _hideOptLoader();
                    if (!data.success || data.status === 'error') {
                        window.showNotification(data.error || 'Optimisation failed', 'error');
                        return;
                    }
                    _renderSmOptResults(data);
                })
                .catch(err => {
                    console.error('SM poll error:', err);
                    setTimeout(tick, 3000); // retry on transient network error
                });
        }

        setTimeout(tick, 2000); // first check after 2s
    }

    const _SM_IDX_SHORT = {
        'NIFTY 500': 'Nifty 500', 'NIFTY 200': 'Nifty 200',
        'NIFTY SMALLCAP 250': 'SC 250', 'NIFTY SMALLCAP 500': 'SC 500',
        'NIFTY MICROCAP 250': 'MC 250', 'NIFTY LARGEMIDCAP 250': 'LMC 250',
        'NIFTY MIDSMALLCAP 400': 'MSC 400',
    };
    const SM_OPT_COLS = [
        { label: '#',          key: null,           fmt: (r, i) => i + 1 },
        { label: 'Index',      key: 'index',         fmt: r => `<span style="white-space:nowrap">${_SM_IDX_SHORT[r.index] || r.index}</span>` },
        { label: 'Top N',      key: 'top_n',         fmt: r => r.top_n },
        { label: 'Exit Rank',  key: 'exit_rank',     fmt: r => r.exit_rank },
        { label: 'Return %',   key: 'total_return_pct', fmt: r => `<span class="${r.total_return_pct >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(r.total_return_pct >= 0 ? '+' : '') + r.total_return_pct.toFixed(1)}%</span>` },
        { label: 'CAGR %',     key: 'cagr_pct',      fmt: r => `<span class="${r.cagr_pct >= 0 ? 'pnl-positive' : 'pnl-negative'}">${(r.cagr_pct >= 0 ? '+' : '') + r.cagr_pct.toFixed(1)}%</span>` },
        { label: 'Max DD %',   key: 'max_drawdown_pct', fmt: r => `<span class="pnl-negative">${r.max_drawdown_pct.toFixed(1)}%</span>` },
        { label: 'Score',      key: 'score',         fmt: r => r.score.toFixed(2) },
        { label: '',           key: null,            fmt: () => '' },
    ];

    function _renderSmOptResults(data) {
        const panel     = document.getElementById('smOptimisePanel');
        const metaEl    = document.getElementById('smOptMeta');
        const recalcBtn = document.getElementById('smRecalcOptBtn');

        if (metaEl) {
            const freqLabel = (data.rebalance_freq || 'monthly');
            const freqDisp  = freqLabel.charAt(0).toUpperCase() + freqLabel.slice(1);
            let meta = `3 indices · ${freqDisp} · ${data.total_combos_tested} combos · ${data.start_date} → ${data.end_date}`;
            if (data.from_cache && data.cached_at) meta += ` · cached ${data.cached_at}`;
            metaEl.textContent = meta;
        }

        // 'score' is the server's own composite ranking metric — sorting by it
        // descending reproduces the original "row 0 is the best combo" default,
        // since the server already returns results in that order.
        _mountSingleOptGrid('smOptGrid', data.results || [], SM_OPT_COLS, 'score', _applySmOptResult);

        if (panel) panel.style.display = '';
        if (recalcBtn) recalcBtn.style.display = '';
    }

    // Open the Go Live confirmation popup, pre-filled from the params form.
    function _smGoLiveFromForm() {
        const index      = (document.getElementById('smIndex')      || {}).value || 'NIFTY 500';
        const topN       = parseInt((document.getElementById('smTopN')       || {}).value) || 10;
        const exitRank   = parseInt((document.getElementById('smExitRank')   || {}).value) || 50;
        const freq       = (document.getElementById('smRebalFreq')  || {}).value || 'monthly';
        const investment = parseFloat((document.getElementById('smInvestment') || {}).value) || 100000;
        const monthlyAdd = parseFloat((document.getElementById('smMonthlyAdd') || {}).value) || 0;
        _smOpenGoLiveModal({ index, topN, exitRank, freq, investment, monthlyAdd });
    }

    function _smOpenGoLiveModal(p) {
        document.getElementById('smGoLiveModal')?.remove();

        const idxOpts = ['NIFTY 500', 'NIFTY 200', 'NIFTY SMALLCAP 250', 'NIFTY MICROCAP 250',
                         'NIFTY LARGEMIDCAP 250', 'NIFTY MIDSMALLCAP 400']
            .map(v => `<option value="${v}" ${v === p.index ? 'selected' : ''}>${v.replace('NIFTY ', 'Nifty ')}</option>`).join('');
        const freqOpts = ['monthly', 'weekly', 'quarterly']
            .map(v => `<option value="${v}" ${v === p.freq ? 'selected' : ''}>${v[0].toUpperCase() + v.slice(1)}</option>`).join('');

        const modal = document.createElement('div');
        modal.id = 'smGoLiveModal';
        modal.className = 'sm-gl-overlay';
        modal.innerHTML = `
<div class="sm-gl-box">
    <div class="sm-gl-hdr">
        <span class="sm-gl-title">🚀 Go Live — Swing Momentum</span>
        <button class="sm-gl-close" onclick="document.getElementById('smGoLiveModal').remove()">✕</button>
    </div>
    <div class="sm-gl-body">
        <div class="sm-gl-grid">
            <label class="sm-gl-field"><span>Investment (₹)</span>
                <input type="number" id="glInvestment" value="${p.investment}" step="10000" min="10000"></label>
            <label class="sm-gl-field"><span>Monthly SIP (₹)</span>
                <input type="number" id="glMonthlyAdd" value="${p.monthlyAdd}" step="1000" min="0" placeholder="0 = disabled"></label>
            <label class="sm-gl-field"><span>Index</span>
                <select id="glIndex">${idxOpts}</select></label>
            <label class="sm-gl-field"><span>Hold Top N</span>
                <input type="number" id="glTopN" value="${p.topN}" min="1" max="30"></label>
            <label class="sm-gl-field"><span>Exit if Rank &gt;</span>
                <input type="number" id="glExitRank" value="${p.exitRank}" min="11" max="200"></label>
            <label class="sm-gl-field"><span>Rebalance</span>
                <select id="glRebalFreq">${freqOpts}</select></label>
            <label class="sm-gl-field sm-gl-field-wide"><span>Default broker (optional)</span>
                <select id="glBroker"><option value="">None — choose later</option></select></label>
        </div>
        <div class="sm-gl-note" id="glBrokerNote">
            Go Live only saves this portfolio to <strong>Algo → Swing Momentum</strong> (tracked at
            current ranking prices). Place the real <strong>CNC MARKET</strong> orders later with the
            <strong>Place Orders</strong> button on the Live Algo screen. The broker picked here is just
            the default for that screen.
        </div>
        <div class="sm-gl-summary" id="glSummary" style="display:none"></div>
    </div>
    <div class="sm-gl-footer">
        <button class="sm-gl-btn sm-gl-cancel" onclick="document.getElementById('smGoLiveModal').remove()">Cancel</button>
        <button class="sm-gl-btn sm-gl-confirm" id="glConfirmBtn">Confirm &amp; Go Live</button>
    </div>
</div>`;
        modal.addEventListener('click', e => { if (e.target === modal) modal.remove(); });
        document.body.appendChild(modal);

        // Populate broker dropdown
        fetch('/api/available-brokers').then(r => r.json()).then(d => {
            const sel = document.getElementById('glBroker');
            if (!sel || !d || !d.brokers) return;
            d.brokers.filter(b => b.active !== false).forEach(b => {
                const opt  = document.createElement('option');
                opt.value  = b.instance_num;
                opt.dataset.type = b.broker_type || '';
                opt.dataset.name = b.name || b.broker_type || '';
                const conn = b.is_logged_in ? '' : ' — not connected';
                opt.textContent  = `${b.name || b.broker_type} (${(b.broker_type || '').toUpperCase()})${conn}`;
                opt.disabled = !b.is_logged_in;
                sel.appendChild(opt);
            });
        }).catch(() => {});

        document.getElementById('glConfirmBtn').addEventListener('click', _smSubmitGoLive);
    }

    function _smSubmitGoLive() {
        const index      = document.getElementById('glIndex').value;
        const topN       = parseInt(document.getElementById('glTopN').value) || 10;
        const exitRank   = parseInt(document.getElementById('glExitRank').value) || 50;
        const freq       = document.getElementById('glRebalFreq').value;
        const investment = parseFloat(document.getElementById('glInvestment').value) || 100000;
        const monthlyAdd = parseFloat(document.getElementById('glMonthlyAdd').value) || 0;

        const brokerSel  = document.getElementById('glBroker');
        const brokerOpt  = brokerSel.selectedOptions[0];
        const brokerInst = brokerSel.value;

        const idxLbl  = index.replace('NIFTY ', 'Nifty ');
        const freqLbl = freq.charAt(0).toUpperCase() + freq.slice(1);
        const label   = `${idxLbl} · ${freqLbl} · Top ${topN} · Exit >${exitRank}`;

        const payload = { index, top_n: topN, exit_rank: exitRank, rebalance_freq: freq,
                          investment, monthly_add: monthlyAdd, monthly_add_type: 'static',
                          label, start_date: '2025-01-01' };
        if (brokerInst) {
            payload.broker_instance = brokerInst;
            payload.broker_type     = brokerOpt?.dataset.type || '';
            payload.broker_name     = brokerOpt?.dataset.name || '';
        }

        const cbtn = document.getElementById('glConfirmBtn');
        cbtn.disabled = true;
        cbtn.textContent = 'Saving…';

        fetch('/api/algo/swing-momentum/configs', {
            method:  'POST',
            headers: { 'Content-Type': 'application/json' },
            body:    JSON.stringify(payload),
        })
        .then(r => r.json())
        .then(d => {
            if (!d.success) {
                cbtn.disabled = false; cbtn.textContent = 'Confirm & Go Live';
                window.showNotification('Failed to save config', 'error');
                return;
            }
            const bs = d.broker_summary;
            if (bs) {
                const sumEl = document.getElementById('glSummary');
                const cls   = bs.placed ? 'sm-gl-summary-ok' : 'sm-gl-summary-err';
                sumEl.className = 'sm-gl-summary ' + cls;
                sumEl.style.display = 'block';
                sumEl.innerHTML = bs.placed
                    ? `✅ Placed ${bs.placed} order${bs.placed > 1 ? 's' : ''} on ${bs.broker || 'broker'}` +
                      (bs.failed ? ` · ⚠ ${bs.failed} failed` : '') + '. Redirecting…'
                    : `⚠ ${bs.error || 'Order placement failed'}. Config saved as track-only.`;
            }
            window.showNotification('Saved to Algo → Swing Momentum', 'success');
            setTimeout(() => { window.location.href = '/algo#swing-momentum'; }, bs ? 1400 : 800);
        })
        .catch(() => {
            cbtn.disabled = false; cbtn.textContent = 'Confirm & Go Live';
            window.showNotification('Request failed', 'error');
        });
    }

    function _applySmOptResult(r) {
        if (!r) return;
        const idxEl  = document.getElementById('smIndex');
        const topNEl = document.getElementById('smTopN');
        const rankEl = document.getElementById('smExitRank');
        const freqEl = document.getElementById('smRebalFreq');
        if (idxEl  && r.index)         idxEl.value  = r.index;
        if (topNEl)                    topNEl.value = r.top_n;
        if (rankEl)                    rankEl.value = r.exit_rank;
        if (freqEl)                    freqEl.value = r.rebalance_freq;
        if (window.showNotification) {
            const freqLbl = r.rebalance_freq.charAt(0).toUpperCase() + r.rebalance_freq.slice(1);
            const idxLbl  = (r.index || '').replace('NIFTY ', 'Nifty ');
            window.showNotification(
                `Applied: ${idxLbl}  ·  ${freqLbl}  ·  Top ${r.top_n}  ·  Exit >${r.exit_rank}`, 'success'
            );
        }
    }

    // ── Swing Momentum Portfolio helpers ─────────────────────────────────────

    const _smOrigLabels = {};  // backup of stat card labels replaced by swing_momentum mode

    function _smSetCard(valId, newLbl, newVal, extraCls) {
        const valEl = document.getElementById(valId);
        if (!valEl) return;
        const lblEl = valEl.previousElementSibling;
        if (lblEl && lblEl.classList.contains('stat-card__lbl')) {
            if (!_smOrigLabels[valId]) _smOrigLabels[valId] = lblEl.textContent;
            lblEl.textContent = newLbl;
        }
        valEl.textContent = newVal;
        valEl.className   = 'stat-card__val' + (extraCls ? ' ' + extraCls : '');
    }

    function _restoreSmStatLabels() {
        Object.entries(_smOrigLabels).forEach(([id, lbl]) => {
            const el = document.getElementById(id);
            if (el && el.previousElementSibling) el.previousElementSibling.textContent = lbl;
        });
    }

    function _displaySwingMomentumResults(data) {
        const { summary, portfolio_curve } = data;
        const tr           = summary.total_return_pct;
        const totalInvested = summary.total_invested || summary.start_value;
        const hasSip        = summary.monthly_add > 0;

        // Row 1: repurpose standard stat cards
        _smSetCard('statTotalTrades', 'Rebalances',  summary.rebalance_count,    null);
        _smSetCard('statWins',        'Buy Trades',  summary.total_buy_trades,    null);
        _smSetCard('statLosses',      'Sell Trades', summary.total_sell_trades,   null);
        // Show total invested (= initial + SIP adds) instead of rotations in row-1 slot
        _smSetCard('statWinRate',
            hasSip ? 'Total Invested' : 'Rotations',
            hasSip ? '₹' + Math.round(totalInvested).toLocaleString('en-IN')
                   : String(summary.total_rotations),
            null);
        _smSetCard('statTotalPnl',    '₹ End Value',
            '₹' + Math.round(summary.end_value).toLocaleString('en-IN'),
            tr >= 0 ? 'stat-val-green' : 'stat-val-red');
        _smSetCard('statOutcome',     'Net Outcome', tr >= 0 ? 'PROFIT' : 'LOSS',
            tr >= 0 ? 'stat-val-green' : 'stat-val-red');

        // Row 2 (per-trade cards): hide
        const rtpRow = document.getElementById('rtpStatsRow');
        if (rtpRow) rtpRow.style.display = 'none';

        // Row 3 (SM-specific): show
        const smRow = document.getElementById('smStatsRow');
        if (smRow) smRow.style.display = '';
        const _s = (id, val, cls) => {
            const el = document.getElementById(id);
            if (!el) return;
            el.textContent = val;
            if (cls) el.className = 'stat-card__val ' + cls;
        };
        _s('smStatReturn',    (tr >= 0 ? '+' : '') + tr.toFixed(2) + '%',
            tr >= 0 ? 'stat-val-green' : 'stat-val-red');
        _s('smStatCagr',      (summary.cagr_pct >= 0 ? '+' : '') + summary.cagr_pct.toFixed(2) + '%',
            summary.cagr_pct >= 0 ? 'stat-val-green' : 'stat-val-red');
        _s('smStatMdd',       summary.max_drawdown_pct.toFixed(2) + '%', 'stat-val-red');
        // Always show rotations here (row 3) even when row-1 slot is repurposed
        _s('smStatRotations', String(summary.total_rotations), null);
        _s('smStatAvgHold',   summary.avg_holding_days + ' d', null);

        // Update Avg Hold label to show SIP amount when active
        const smAvgHoldLbl = document.querySelector('#smStatsRow .stat-card:last-child .stat-card__lbl');
        if (smAvgHoldLbl) smAvgHoldLbl.textContent = hasSip
            ? `SIP ₹${Math.round(summary.monthly_add).toLocaleString('en-IN')}/mo · Avg Hold`
            : 'Avg Hold (days)';

        // Equity curve from portfolio_curve — pass total_invested as basis
        _renderSmEquityCurve(portfolio_curve, totalInvested);

        // Period breakdown not applicable for SM
        const periodSec = document.getElementById('periodBreakdownSection');
        if (periodSec) periodSec.style.display = 'none';

        // Trades table
        _renderSmTable(data.trades);

        // Show result sections
        resultsArea.style.display = 'block';
        const btTradesSec   = document.getElementById('btTradesSection');
        const btPlaceholder = document.getElementById('btRightPlaceholder');
        if (btTradesSec)   btTradesSec.style.display   = '';
        if (btPlaceholder) btPlaceholder.style.display = 'none';
    }

    function _renderSmEquityCurve(curve, investment) {
        const section = document.getElementById('equityCurveSection');
        if (!section || !curve || !curve.length) {
            if (section) section.style.display = 'none';
            return;
        }
        _lastSmEquityArgs = { curve, investment };
        _lastEquityArgs = null;
        const chartColors = _btChartColors();

        const labels = curve.map(p => p.date.slice(0, 7));   // YYYY-MM
        const values = curve.map(p => p.value);
        const finalV = values[values.length - 1] || investment;
        const diff   = finalV - investment;
        const isProfit = diff >= 0;

        const finalEl = document.getElementById('equityCurveFinalPnl');
        if (finalEl) {
            const pct = investment ? ((diff / investment) * 100).toFixed(1) : '0';
            finalEl.textContent = (diff >= 0 ? '+' : '') + '₹' + Math.abs(Math.round(diff)).toLocaleString('en-IN') +
                '  (' + (diff >= 0 ? '+' : '') + pct + '%)';
            finalEl.style.color = isProfit ? '#00c853' : '#ff1744';
        }

        const fmtY = v => {
            const abs = Math.abs(v);
            if (abs >= 100000) return '₹' + (v / 100000).toFixed(1) + 'L';
            if (abs >= 1000)   return '₹' + (v / 1000).toFixed(0)   + 'K';
            return '₹' + v;
        };

        if (_equityChart) { _equityChart.destroy(); _equityChart = null; }
        const ctx = document.getElementById('equityCurveChart');
        if (!ctx) return;

        const lineColor = isProfit ? '#2962ff' : '#ff1744';
        const fillColor = isProfit ? 'rgba(41,98,255,0.07)' : 'rgba(255,23,68,0.06)';

        _equityChart = new Chart(ctx, {
            type: 'line',
            data: {
                labels,
                datasets: [{
                    label: 'Portfolio Value',
                    data: values,
                    borderColor: lineColor,
                    backgroundColor: fillColor,
                    fill: true,
                    tension: 0.3,
                    pointRadius: 3,
                    pointHoverRadius: 5,
                    pointBackgroundColor: lineColor,
                    borderWidth: 2,
                }]
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: 'index', intersect: false },
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            title: items => curve[items[0].dataIndex]?.date || '',
                            label: item => {
                                const v   = item.raw;
                                const pt  = curve[item.dataIndex];
                                const inv = (pt && pt.invested != null) ? pt.invested : investment;
                                const chg = v - inv;
                                const lines = [
                                    '  Value:    ₹' + Math.round(v).toLocaleString('en-IN'),
                                    '  P&L:      ' + (chg >= 0 ? '+' : '') + '₹' + Math.round(chg).toLocaleString('en-IN'),
                                ];
                                if (pt && pt.invested != null && pt.invested !== investment) {
                                    lines.splice(1, 0, '  Invested: ₹' + Math.round(inv).toLocaleString('en-IN'));
                                }
                                return lines;
                            }
                        }
                    }
                },
                scales: {
                    x: {
                        ticks: { maxTicksLimit: 15, color: chartColors.tick, font: { size: 11 }, autoSkip: true },
                        grid:  { color: chartColors.grid },
                    },
                    y: {
                        ticks: { color: chartColors.tick, font: { size: 11 }, callback: fmtY },
                        grid:  { color: chartColors.grid },
                    }
                }
            }
        });

        section.style.display = '';
    }

    const _fmtSmRs = v => '₹' + Math.abs(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const SM_TRADES_COLS = [
        { key: 'date', label: 'Date', sortable: true, format: v => v || '—' },
        { key: 'symbol', label: 'Symbol', sortable: true, strong: true, format: v => v || '—' },
        { key: 'action', label: 'Action', sortable: true,
          render: (v) => DataGrid.badge(v, v === 'BUY' ? 'pos' : 'neg') },
        { key: 'qty', label: 'Qty', sortable: true, format: v => v ?? 0 },
        { key: 'price', label: 'Price', sortable: true, format: v => _fmtSmRs(v || 0) },
        { key: 'investment', label: '₹ Value', sortable: true, format: v => _fmtSmRs(v || 0) },
        { key: 'reason', label: 'Reason', sortable: true, format: v => v || '—' },
        { key: 'rank', label: 'Rank', sortable: true, format: v => v != null ? v : '—' },
        { key: 'pnl', label: 'P&L', sortable: true, strong: true, tone: DataGrid.sign,
          format: v => v != null ? (v >= 0 ? '+' : '') + _fmtSmRs(v) : '—' },
    ];

    function _renderSmTable(trades) {
        DataGrid.mountSortable('tradesGrid', {
            rows: trades || [],
            columns: SM_TRADES_COLS,
            empty: 'No trades generated',
            // BUY/SELL tint: a translucent wash of the same tone as the Action
            // badge, so a long list reads by side at a glance.
            rowClass: t => t.action === 'BUY' ? 'sm-trade-buy' : 'sm-trade-sell',
        });
    }
});
