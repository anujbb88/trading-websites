import engine as e
from engine import Account
def q(l, spread=0.0): return dict(ltp=l, bid=l - spread, ask=l + spread, spot=24500)
e.CFG["slippage_pct"] = 0; S = "NIFTY|2026-12-15|24500|CE"

def test_trailing_example():
    a = Account(); a.place(S, "BUY", 1, q(100), sl=90, target=130, trail=5, trail_on=True)
    p = a.positions[0]; a.on_tick(S, q(110)); assert p.sl == 105
    a.on_tick(S, q(108)); assert p.sl == 105  # never backwards
    a.on_tick(S, q(115)); assert p.sl == 110
    a.on_tick(S, q(109)); assert not a.positions and a.trades[-1]["reason"] == "Trailing SL"
    assert a.trades[-1]["exit"] == 109  # price gapped through the 110 stop

def test_target_and_sl_and_gap():
    a = Account(); a.place(S, "BUY", 1, q(100), sl=90, target=130); a.on_tick(S, q(131))
    assert a.trades[-1]["reason"] == "Target" and a.trades[-1]["exit"] == 131  # gap-up fills better
    a.place(S, "BUY", 1, q(100), sl=90); a.on_tick(S, q(80))
    assert a.trades[-1]["reason"] == "SL" and a.trades[-1]["exit"] == 80  # gap-down fills at ltp, not 90

def test_funds_and_lots():
    a = Account()
    try: a.place(S, "BUY", 10, q(100)); assert False
    except ValueError as ex: assert "Insufficient" in str(ex)
    try: a.place(S, "BUY", 0, q(100)); assert False
    except ValueError: pass
    assert a.available == 50000

def test_pnl_and_charges_and_limit():
    a = Account(); a.place(S, "BUY", 1, q(100)); t = a.close(a.positions[0], 110, "Manual Exit")
    assert t["gross"] == 650 and t["net"] < t["gross"] and a.used_margin == 0
    a.place(S, "BUY", 1, q(100), otype="LIMIT", price=95); assert not a.positions
    a.on_tick(S, q(94, 0.5)); assert len(a.positions) == 1 and a.positions[0].entry <= 95

def test_short_trailing():
    a = Account()
    try: a.place(S, "SELL", 1, q(10)); assert False  # real-size NIFTY short needs far more than 50k margin
    except ValueError as ex: assert "Insufficient" in str(ex)
    sq = lambda l: dict(ltp=l, bid=l, ask=l, spot=3000)
    a.place(S, "SELL", 1, sq(10), sl=12); p = a.positions[0]; p.trail, p.trail_on = 1, True
    a.on_tick(S, sq(8)); assert p.sl == 9
    a.on_tick(S, sq(9.5)); assert not a.positions
if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"): f(); print("ok", n)
