"""Market data. SimulationProvider = clearly-labelled SYNTHETIC prices (Black-Scholes on a random walk).
Real data: implement the same 4 methods against a licensed Indian broker/data API (see README)."""
import math, random, time
from datetime import date, timedelta
from engine import rt

STEP = {"NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "SENSEX": 100}
BASE = {"NIFTY": 24500.0, "BANKNIFTY": 53000.0, "FINNIFTY": 25000.0, "SENSEX": 80000.0}
TF = {"1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": 1440}
N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))

def bs(S, K, T, typ, iv=0.15, r=0.065):
    T = max(T, 1e-5); d1 = (math.log(S / K) + (r + iv * iv / 2) * T) / (iv * math.sqrt(T)); d2 = d1 - iv * math.sqrt(T)
    return S * N(d1) - K * math.exp(-r * T) * N(d2) if typ == "CE" else K * math.exp(-r * T) * N(-d2) - S * N(-d1)

class SimulationProvider:
    mode = "SIMULATION"
    label = "SIMULATED prices - not real market data"
    def __init__(self):
        rnd = random.Random(7); now = int(time.time() // 60 * 60)
        self.spot = dict(BASE); self.hist = {}
        for s in BASE:
            px, rows = BASE[s], []
            for i in range(600, 0, -1):
                o = px; px *= math.exp(rnd.gauss(0, 0.0004)); hi = max(o, px) * (1 + abs(rnd.gauss(0, .0002)))
                lo = min(o, px) * (1 - abs(rnd.gauss(0, .0002))); rows.append([now - i * 60, o, hi, lo, px])
            self.hist[s] = rows; self.spot[s] = px
    def expiries(self):
        d, out = date.today(), []
        while len(out) < 4:
            d += timedelta(days=1)
            if d.weekday() == 1: out.append(d.isoformat())  # placeholder: weekly Tuesday
        return out
    def tick(self):
        t = int(time.time() // 60 * 60)
        for s, rows in self.hist.items():
            self.spot[s] *= math.exp(random.gauss(0, 0.0003)); p = self.spot[s]
            if rows[-1][0] < t: rows.append([t, rows[-1][4], p, p, p])
            else: r = rows[-1]; r[2] = max(r[2], p); r[3] = min(r[3], p); r[4] = p
    def _T(self, expiry): return max((date.fromisoformat(expiry) - date.today()).days + 0.5, 0.01) / 365
    def quote(self, sym, expiry, strike, typ):
        ltp = max(rt(bs(self.spot[sym], strike, self._T(expiry), typ)), 0.05)
        half = max(0.05, rt(ltp * 0.005))
        return dict(ltp=ltp, bid=max(0.05, rt(ltp - half)), ask=rt(ltp + half), spot=self.spot[sym],
                    volume=None, oi=None)  # not available in simulation
    def chain(self, sym, expiry):
        S, st = self.spot[sym], STEP[sym]; atm = round(S / st) * st; rows = []
        for k in range(atm - 10 * st, atm + 11 * st, st):
            rows.append(dict(strike=k, atm=k == atm, CE=self.quote(sym, expiry, k, "CE"), PE=self.quote(sym, expiry, k, "PE")))
        return rows
    def candles(self, sym, expiry, strike, typ, tf):
        T = self._T(expiry); out = []
        f = (lambda S: bs(S, strike, T, typ))
        for t, o, h, l, c in self.hist[sym]:
            a, b = (h, l) if typ == "CE" else (l, h)
            vals = [f(o), f(a), f(b), f(c)]; out.append([t, vals[0], max(vals), min(vals), vals[3]])
        m = TF[tf] * 60; res = {}
        for t, o, h, l, c in out:
            k = t // m * m
            if k not in res: res[k] = [k, o, h, l, c]
            else: r = res[k]; r[2] = max(r[2], h); r[3] = min(r[3], l); r[4] = c
        return [dict(time=k, open=round(v[1], 2), high=round(v[2], 2), low=round(v[3], 2), close=round(v[4], 2))
                for k, v in sorted(res.items())]
