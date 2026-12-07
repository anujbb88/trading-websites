"""FastAPI server. Paper trading only: no broker order API is imported or called anywhere."""
import asyncio, json, os, pickle, sqlite3
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from engine import Account, LOT, START, CFG
from market import SimulationProvider, TF

DB = os.getenv("DB_PATH", "paper.db")          # SQLite by default (see README for PostgreSQL note)
con = sqlite3.connect(DB, check_same_thread=False)
con.execute("create table if not exists kv(k text primary key, v blob)")
feed = SimulationProvider()                     # swap for a licensed-data provider with the same interface
acc = Account()
r = con.execute("select v from kv where k='acc'").fetchone()
if r: acc.__dict__.update(pickle.loads(r[0]).__dict__)
def save(): con.execute("replace into kv values('acc',?)", (pickle.dumps(acc),)); con.commit()

def parse(c):
    s, e, k, t = c.split("|"); return s, e, int(k), t
def quote(c): return feed.quote(*parse(c))

async def loop():
    while True:
        feed.tick(); before = (len(acc.positions), len(acc.orders), len(acc.trades))
        for c in {p.symbol for p in acc.positions} | {o["symbol"] for o in acc.orders}:
            acc.on_tick(c, quote(c))
        if before != (len(acc.positions), len(acc.orders), len(acc.trades)) or any(p.trail_on for p in acc.positions): save()
        await asyncio.sleep(1)

@asynccontextmanager
async def life(_):
    t = asyncio.create_task(loop()); yield; t.cancel()
app = FastAPI(lifespan=life)

def state():
    qs = {p.symbol: quote(p.symbol) for p in acc.positions}
    un = acc.unrealized(qs); day0 = __import__("time").time() // 86400
    today = sum(t["net"] for t in acc.trades if t["closed"] // 86400 == day0)
    pos = [dict(p.__dict__, ltp=qs[p.symbol]["ltp"], pnl=round(p.d * (qs[p.symbol]["ltp"] - p.entry) * p.qty, 2)) for p in acc.positions]
    return dict(label="VIRTUAL MONEY - SIMULATED RESULTS DO NOT GUARANTEE REAL-MARKET PERFORMANCE",
                data_mode=feed.mode, data_label=feed.label, balance=round(acc.balance, 2), available=acc.available,
                used_margin=round(acc.used_margin, 2), realized=round(acc.realized, 2), unrealized=un,
                total_pnl=round(acc.realized + un, 2), today_pnl=round(today + un, 2), positions=pos,
                orders=acc.orders, trades=acc.trades[::-1][:200], stats=acc.stats())

class Order(BaseModel):
    contract: str; side: str; lots: int; type: str = "MARKET"
    price: float | None = None; trigger: float | None = None
    sl: float | None = None; target: float | None = None
    trail: float = 0; trail_pct: bool = False; trail_on: bool = False
class Mod(BaseModel):
    sl: float | None = None; target: float | None = None; clear_sl: bool = False; clear_target: bool = False
    trail: float | None = None; trail_on: bool | None = None; trail_pct: bool | None = None

@app.get("/api/meta")
def meta(): return dict(symbols=list(LOT), lots=LOT, expiries=feed.expiries(), timeframes=list(TF), charges=CFG, mode=feed.mode, label=feed.label)
@app.get("/api/chain")
def chain(symbol: str, expiry: str): return dict(spot=feed.spot[symbol], rows=feed.chain(symbol, expiry))
@app.get("/api/candles")
def candles(contract: str, tf: str = "5m"): return feed.candles(*parse(contract), tf)
@app.get("/api/state")
def get_state(): return state()
@app.post("/api/order")
def order(o: Order):
    if o.side not in ("BUY", "SELL") or o.type not in ("MARKET", "LIMIT", "SL", "SL-M"): raise HTTPException(400, "bad order")
    try: res = acc.place(o.contract, o.side, o.lots, quote(o.contract), o.type, o.price, o.trigger, o.sl, o.target, o.trail, o.trail_pct, o.trail_on)
    except ValueError as e: raise HTTPException(400, str(e))
    save(); return res
@app.post("/api/position/{pid}/modify")
def modify(pid: int, m: Mod):
    p = next((x for x in acc.positions if x.id == pid), None)
    if not p: raise HTTPException(404, "no such position")
    try: acc.modify(pid, sl=None if m.clear_sl else (m.sl if m.sl is not None else ...), target=None if m.clear_target else (m.target if m.target is not None else ...),
                    trail=m.trail, trail_on=m.trail_on, trail_pct=m.trail_pct, ltp=quote(p.symbol)["ltp"])
    except ValueError as e: raise HTTPException(400, str(e))
    save(); return state()
@app.post("/api/position/{pid}/exit")
def exit_(pid: int):
    p = next((x for x in acc.positions if x.id == pid), None)
    if not p: raise HTTPException(404, "no such position")
    q = quote(p.symbol); acc.close(p, acc._fill("SELL" if p.side == "BUY" else "BUY", q), "Manual Exit"); save(); return state()
@app.delete("/api/order/{oid}")
def cancel(oid: int):
    acc.orders = [o for o in acc.orders if o["id"] != oid]; save(); return state()
@app.post("/api/reset")
def reset(): acc.reset(); save(); return state()
@app.websocket("/ws")
async def ws(w: WebSocket):
    await w.accept()
    try:
        while True: await w.send_text(json.dumps(state(), default=str)); await asyncio.sleep(1)
    except Exception: pass
app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "..", "frontend"), html=True))
