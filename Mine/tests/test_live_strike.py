"""The live strike pick: the strike whose premium is nearest the setting."""
from trading_app.service.live_strike import ladder_width, pick_strike


def test_pick_strike_walks_to_the_premium_nearest_200():
    prem = {24000: 260.0, 24050: 228.0, 24100: 199.0, 24150: 172.0, 24200: 148.0}
    asked = []

    def quote(k):
        asked.append(k)
        return prem.get(k)
    got = pick_strike(quote, 24010.0, 50, 'CE', 200)
    assert got == {'strike': 24100, 'premium': 199.0} and 24200 not in asked
    pe = {24000: 150.0, 23950: 132.0, 24050: 176.0, 24100: 205.0, 24150: 236.0}
    assert pick_strike(lambda k: pe.get(k), 24010.0, 50, 'PE', 200)['strike'] == 24100
    assert pick_strike(lambda k: None, 24010.0, 50, 'CE') is None


def test_live_ladder_reaches_banknifty_far_strikes():
    """±13 strikes stopped BANKNIFTY's ≈500 pick at ATM + 13 (65700 CE ₹702 on 2026-12-01)."""
    assert ladder_width(26000, 50) == 21 and ladder_width(64400, 100) == 26 and ladder_width(20000, 50) == 16
    # a monotone CE chain: ₹1,000 at the money, ₹22 cheaper per 100 out → ≈500 is ~23 strikes out
    quote = lambda k: max(1.0, 1000 - (k - 64400) / 100 * 22)
    w = ladder_width(64400, 100)
    got = pick_strike(quote, 64400, 100, 'CE', 500, max_steps=w)
    assert abs(got['premium'] - 500) <= 11 and got['strike'] == 66700
