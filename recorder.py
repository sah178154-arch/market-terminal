"""Keeps large trades and order book summaries on disk, so rules that use them can be tested later. Real data only: breaks are recorded too."""
import asyncio
import logging
import threading
import time
from pathlib import Path

import duckdb

import market

log = logging.getLogger("terminal.recorder")
DB = Path(__file__).parent / "data" / "recorder.duckdb"
FLOOR = 10_000            # dollars: smallest trade kept on disk
BOOK_EVERY = 300          # seconds between two book pictures of the same coin
DEPTH = {"binance": 5000, "okx": 400, "bybit": 200}
_lock = threading.Lock()
_con = None
state = {"error": None, "saved": None, "books": {}}
spans: dict = {}          # id -> [from, to, gaps seen]: time covered without a break


def _db():
    global _con
    if _con is None:
        DB.parent.mkdir(exist_ok=True)
        _con = duckdb.connect(str(DB))
        _con.execute("create table if not exists trades(id text, tid text, ts bigint, side text, price double, amount double, value double, primary key(id, tid))")
        _con.execute("create table if not exists books(id text, ts bigint, mid double, spread double, reach double, pct double, buy double, sell double, primary key(id, ts, pct))")
        _con.execute("create table if not exists covered(id text, since bigint, until bigint, primary key(id, since))")
    return _con


def _save(trades, covered):
    with _lock:
        con = _db()
        con.execute("begin")
        try:
            if trades:
                con.executemany("insert or ignore into trades values (?,?,?,?,?,?,?)", trades)
            for row in covered:
                con.execute("insert or replace into covered values (?,?,?)", row)
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise


def _save_book(id_, ts, b):
    rows = [(id_, ts, b["mid"], b["spread"], b["reach"], float(p), v["buy"], v["sell"]) for p, v in b["bands"].items() if v]
    with _lock:
        if rows:
            _db().executemany("insert or replace into books values (?,?,?,?,?,?,?,?)", rows)
    return len(rows)


def totals() -> dict:
    with _lock:
        con = _db()
        t = con.execute("select count(*), min(ts), max(ts) from trades").fetchone()
        b = con.execute("select count(*) from (select distinct id, ts from books)").fetchone()[0]
        c = con.execute("select id, sum(until - since), count(*) from covered group by id order by id").fetchall()
    return {"trades": t[0], "first": t[1], "last": t[2], "books": b, "covered": [{"id": i, "ms": int(ms), "parts": n} for i, ms, n in c],
            "floor": FLOOR, "every": BOOK_EVERY, "error": state["error"], "saved": state["saved"], "size": DB.stat().st_size if DB.exists() else 0}


def coverage() -> list:
    """Extend the time covered for every healthy stream. After a break a new stretch starts, so holes are never hidden."""
    now, out = market.now_ms(), []
    for id_, t in market.tapes.items():
        if t.error or not t.received or now - t.received > 60_000:
            spans.pop(id_, None)
            continue
        s = spans.get(id_)
        if not s or s[2] != len(t.gaps) or s[3] is not t or now - s[1] > 120_000:
            s = spans[id_] = [now, now, len(t.gaps), t]
        s[1] = now
        out.append((id_, s[0], s[1]))
    for id_ in [i for i in spans if i not in market.tapes]:
        spans.pop(id_)
    return out


async def trades_loop(watch):
    done = 0
    while True:
        await asyncio.sleep(15)
        try:
            await watch()
            fresh = [w for w in market.whales if w["n"] > done]
            rows = [(w["id"], str(w["tid"]), w["time"], w["side"], w["price"], w["amount"], w["value"]) for w in fresh if w["value"] >= FLOOR and w["tid"]]
            await asyncio.to_thread(_save, rows, coverage())
            done = fresh[-1]["n"] if fresh else done
            state.update(error=None, saved=market.now_ms())
        except Exception as e:
            log.warning("recorder: %r", e)
            state["error"] = f"Recording has a problem ({type(e).__name__}), trying again"


async def books_loop(watch):
    while True:
        started = time.monotonic()
        try:
            coins = await watch()
        except Exception:
            coins = {}
        coins = {i: c for i, c in coins.items() if not i.startswith("hl:")}  # futures books are only 20 levels deep: too little to test with
        for id_, (ex, symbol) in list(coins.items()):
            try:
                raw = await ex.fetch_order_book(symbol, limit=DEPTH.get(ex.id, 100))
                ts = market.now_ms()
                if raw["bids"] and raw["asks"]:
                    await asyncio.to_thread(_save_book, id_, ts, market.book_summary(raw["bids"], raw["asks"]))
                    state["books"][id_] = ts
            except Exception as e:
                log.warning("book picture %s: %r", id_, e)
            await asyncio.sleep(BOOK_EVERY / max(len(coins), 1) * 0.9)  # spread out, to stay far below the exchange's limits
        await asyncio.sleep(max(5, BOOK_EVERY - (time.monotonic() - started)))
