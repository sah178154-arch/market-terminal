"""Years of daily prices kept in a local DuckDB file, so repeat tests are instant."""
import asyncio
import threading
import time
from pathlib import Path

import duckdb
import pandas as pd

import stocks

DB = Path(__file__).parent / "data" / "prices.duckdb"
DAY = 86_400_000
SIZES = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000}
_lock = threading.Lock()
_con = None


def _db():
    global _con
    if _con is None:
        DB.parent.mkdir(exist_ok=True)
        try:
            _con = duckdb.connect(str(DB))
        except duckdb.IOException:  # another copy of the terminal has the file open: work from memory instead
            _con = duckdb.connect(":memory:")
        _con.execute("create table if not exists candles(id text, ts bigint, o double, h double, l double, c double, v double, primary key(id, ts))")
        _con.execute("create table if not exists fetched(id text primary key, fetched_at bigint)")
    return _con


def _read(id_):
    with _lock:
        rows = _db().execute("select ts,o,h,l,c,v from candles where id=? order by ts", [id_]).fetchall()
        at = _db().execute("select fetched_at from fetched where id=?", [id_]).fetchone()
    return [list(r) for r in rows], at[0] if at else 0


def _write(id_, rows, replace):
    df = pd.DataFrame(rows, columns=["ts", "o", "h", "l", "c", "v"])
    df.insert(0, "id", id_)
    with _lock:
        con = _db()
        con.execute("begin")
        try:
            if replace:
                con.execute("delete from candles where id=?", [id_])
            con.register("fresh", df)
            con.execute("insert or replace into candles select * from fresh")
            con.execute("insert or replace into fetched values (?,?)", [id_, int(time.time() * 1000)])
            con.execute("commit")
        except Exception:
            con.execute("rollback")
            raise


async def small(id_: str, tf: str, ex=None) -> list:
    """Up to 5,000 finished candles smaller than a day. Yahoo keeps fewer: see stocks.RANGES."""
    symbol, size, now = id_.split(":", 1)[1], SIZES[tf], int(time.time() * 1000)
    if ex is None:
        rows = await asyncio.to_thread(stocks.candles, symbol, tf, True)
    else:
        rows, since = [], now - size * 5000
        for _ in range(6):
            page = [r[:6] for r in await ex.fetch_ohlcv(symbol, tf, since=since, limit=1000) if not rows or r[0] > rows[-1][0]]
            rows += page
            if not page or page[-1][0] + size > now:
                break
            since = page[-1][0] + size
    return [r[:6] for r in rows if r[0] + size <= now]


async def daily(id_: str, ex=None) -> tuple[list, int]:
    """Finished daily candles, oldest first, and when they were last fetched. Raises if the source is down."""
    rows, at = await asyncio.to_thread(_read, id_)
    now = int(time.time() * 1000)
    if rows and now - at < 3_600_000:
        return rows, at
    symbol = id_.split(":", 1)[1]
    if ex is None:
        # dividends change past adjusted prices, so stocks are always fetched whole
        fresh = await asyncio.to_thread(stocks.daily_adjusted, symbol)
        replace = True
    else:
        since, fresh, replace = rows[-1][0] if rows else 1_483_228_800_000, [], False
        while True:
            page = await ex.fetch_ohlcv(symbol, "1d", since=since, limit=1000)
            page = [r[:6] for r in page if not fresh or r[0] > fresh[-1][0]]
            if not page:
                break
            fresh += page
            since = page[-1][0] + DAY
            if since > now:
                break
        if not fresh and not rows:
            fresh = [r[:6] for r in await ex.fetch_ohlcv(symbol, "1d", limit=1000)]
        fresh = [r for r in fresh if r[0] + DAY <= now]
    if fresh:
        await asyncio.to_thread(_write, id_, fresh, replace)
    return await asyncio.to_thread(_read, id_)
