"""Paper-trading engine. All money logic lives here (server side). VIRTUAL MONEY ONLY."""
from dataclasses import dataclass, field, asdict
import time

# Lot sizes / charges are ESTIMATES. Verify against current NSE/BSE circulars and edit here.
LOT = {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60, "SENSEX": 20}
CFG = dict(brokerage=20.0, stt_sell=0.001, exch=0.0003503, sebi=0.000001,
           stamp_buy=0.00003, gst=0.18, slippage_pct=0.001, short_margin_pct=0.12, tick=0.05)
START = 50000.0

def rt(x): t = CFG["tick"]; return round(round(x / t) * t, 2)

def charges(side, price, qty):
    t = price * qty
    brk = CFG["brokerage"] if t > 0 else 0
    exch, sebi = t * CFG["exch"], t * CFG["sebi"]
    stt = t * CFG["stt_sell"] if side == "SELL" else 0
    stamp = t * CFG["stamp_buy"] if side == "BUY" else 0
    gst = (brk + exch + sebi) * CFG["gst"]
    return round(brk + exch + sebi + stt + stamp + gst, 2)

@dataclass
class Position:
    id: int; symbol: str; side: str; qty: int; entry: float
    sl: float | None = None; target: float | None = None
    trail: float = 0.0; trail_on: bool = False; trail_pct: bool = False
    margin: float = 0.0; entry_charges: float = 0.0
    opened: float = field(default_factory=time.time)
    log: list = field(default_factory=list)
    @property
    def d(self): return 1 if self.side == "BUY" else -1

class Account:
    def __init__(self):
        self.reset()
    def reset(self):
        self.balance = START; self.used_margin = 0.0; self.realized = 0.0
        self.positions: list[Position] = []; self.orders: list[dict] = []
        self.trades: list[dict] = []; self.nid = 1
    # ---- helpers
    @property
    def available(self): return round(self.balance - self.used_margin, 2)
    def unrealized(self, quotes):
        return round(sum(p.d * (quotes[p.symbol]["ltp"] - p.entry) * p.qty
                         for p in self.positions if p.symbol in quotes), 2)
    def _id(self): self.nid += 1; return self.nid - 1

    def _fill(self, side, q):  # market-order fill with slippage on the touch price
        s = CFG["slippage_pct"]
        return rt(q["ask"] * (1 + s)) if side == "BUY" else rt(q["bid"] * (1 - s))

    def place(self, symbol, side, lots, q, otype="MARKET", price=None, trigger=None,
              sl=None, target=None, trail=0.0, trail_pct=False, trail_on=False):
        lot = LOT[symbol.split("|")[0]]
        if lots < 1 or int(lots) != lots: raise ValueError("Lots must be a positive integer")
        qty = lots * lot
        if otype in ("LIMIT", "SL") and not price: raise ValueError("Price required")
        if otype in ("SL", "SL-M") and not trigger: raise ValueError("Trigger required")
        self._check_levels(side, sl, target, price or q["ltp"])
        o = dict(id=self._id(), symbol=symbol, side=side, qty=qty, type=otype, price=price,
                 trigger=trigger, sl=sl, target=target, trail=trail, trail_pct=trail_pct,
                 trail_on=trail_on, status="OPEN", ts=time.time(), spot=q.get("spot", 0))
        if otype == "MARKET": self._execute(o, self._fill(side, q), q)
        else:
            self._margin_for(o, price or trigger)  # reject up-front if funds are short
            self.orders.append(o)
        return o

    def _check_levels(self, side, sl, target, ref):
        d = 1 if side == "BUY" else -1
        if sl is not None and d * (ref - sl) <= 0: raise ValueError("Stop loss on wrong side of entry")
        if target is not None and d * (target - ref) <= 0: raise ValueError("Target on wrong side of entry")

    def _margin_for(self, o, px):
        if o["side"] == "BUY": return px * o["qty"]
        return CFG["short_margin_pct"] * o["spot"] * o["qty"] + 0  # simplified SPAN placeholder

    def _execute(self, o, px, q):
        m = self._margin_for(o, px); ch = charges(o["side"], px, o["qty"])
        # closing/netting: an opposite order against an open position of same symbol exits it
        opp = [p for p in self.positions if p.symbol == o["symbol"] and p.side != o["side"]]
        if opp:
            p = opp[0]
            if o["qty"] != p.qty: raise ValueError("Exit quantity must match open position quantity")
            o["status"] = "COMPLETE"; self.close(p, px, "Manual Exit"); return
        if m + ch > self.available:
            o["status"] = "REJECTED"; raise ValueError(f"Insufficient virtual funds: need {m+ch:.2f}, have {self.available:.2f}")
        self.balance -= ch; self.used_margin += m
        p = Position(self._id(), o["symbol"], o["side"], o["qty"], px, o["sl"], o["target"],
                     o["trail"], o["trail_on"], o["trail_pct"], m, ch)
        p.log.append(dict(ts=time.time(), event="ENTRY", price=px, sl=p.sl))
        self.positions.append(p); o["status"] = "COMPLETE"; o["fill"] = px

    def close(self, p, px, reason):
        exit_side = "SELL" if p.side == "BUY" else "BUY"
        ch = charges(exit_side, px, p.qty); gross = p.d * (px - p.entry) * p.qty
        self.balance += gross - ch; self.used_margin -= p.margin; self.realized += gross - ch - p.entry_charges
        self.positions.remove(p)
        p.log.append(dict(ts=time.time(), event="EXIT:" + reason, price=px, sl=p.sl))
        t = dict(id=p.id, symbol=p.symbol, side=p.side, qty=p.qty, entry=p.entry, exit=px,
                 gross=round(gross, 2), charges=round(ch + p.entry_charges, 2),
                 net=round(gross - ch - p.entry_charges, 2), reason=reason,
                 opened=p.opened, closed=time.time(), log=p.log)
        self.trades.append(t); return t

    def modify(self, pid, sl=..., target=..., trail=None, trail_on=None, trail_pct=None, ltp=None):
        p = next(x for x in self.positions if x.id == pid)
        ref = ltp or p.entry
        nsl = p.sl if sl is ... else sl; ntg = p.target if target is ... else target
        if nsl is not None and p.d * (ref - nsl) <= 0: raise ValueError("SL must be on the loss side of current price")
        if ntg is not None and p.d * (ntg - ref) <= 0: raise ValueError("Target must be on the profit side of current price")
        p.sl, p.target = nsl, ntg
        if trail is not None: p.trail = trail
        if trail_on is not None: p.trail_on = trail_on
        if trail_pct is not None: p.trail_pct = trail_pct
        p.log.append(dict(ts=time.time(), event="MODIFY", price=ref, sl=p.sl, target=p.target))
        return p

    # ---- tick processing: uses ONLY the current quote, never future data
    def on_tick(self, symbol, q):
        ltp = q["ltp"]
        for o in list(self.orders):
            if o["symbol"] != symbol: continue
            d = 1 if o["side"] == "BUY" else -1; px = None
            if o["type"] == "LIMIT" and d * (o["price"] - (q["ask"] if d == 1 else q["bid"])) >= 0:
                px = rt(min(o["price"], q["ask"]) if d == 1 else max(o["price"], q["bid"]))
            elif o["type"] in ("SL", "SL-M") and d * (ltp - o["trigger"]) >= 0:
                px = self._fill(o["side"], q) if o["type"] == "SL-M" else rt(
                    max(o["price"], q["ask"]) if d == 1 else min(o["price"], q["bid"]))
            if px:
                self.orders.remove(o)
                try: self._execute(o, px, q)
                except ValueError: o["status"] = "REJECTED"
                self.trades_orders_done = True
        for p in list(self.positions):
            if p.symbol != symbol: continue
            s = CFG["slippage_pct"]
            if p.sl is not None and p.d * (ltp - p.sl) <= 0:  # stop triggered; gap => fill at ltp
                raw = ltp if p.d * (ltp - p.sl) < 0 else p.sl
                px = rt(raw * (1 - s)) if p.d == 1 else rt(raw * (1 + s))
                self.close(p, px, "Trailing SL" if any(l["event"] == "TRAIL" for l in p.log) else "SL"); continue
            if p.target is not None and p.d * (ltp - p.target) >= 0:  # limit: gap gives better price
                self.close(p, rt(ltp if p.d * (ltp - p.target) > 0 else p.target), "Target"); continue
            if p.trail_on and p.trail > 0:
                dist = ltp * p.trail / 100 if p.trail_pct else p.trail
                new = rt(ltp - p.d * dist)
                if p.sl is None or p.d * (new - p.sl) > 0:  # never move backwards
                    p.sl = new; p.log.append(dict(ts=time.time(), event="TRAIL", price=ltp, sl=new))

    def stats(self):
        n = len(self.trades); w = [t["net"] for t in self.trades if t["net"] > 0]
        l = [t["net"] for t in self.trades if t["net"] <= 0]
        return dict(total_trades=n, win_rate=round(100 * len(w) / n, 1) if n else 0,
                    avg_profit=round(sum(w) / len(w), 2) if w else 0, avg_loss=round(sum(l) / len(l), 2) if l else 0)
