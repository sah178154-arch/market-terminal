"""Live order books, trades and volume-at-price. Public data only."""
import asyncio
import logging
import time
from collections import deque

log = logging.getLogger("terminal.market")
QUIET_SECONDS = 20
WHALE_FLOOR = 1000          # smallest trade (in dollars) kept for the whale list
BANDS = (0.05, 0.1, 0.25, 0.5, 1.0)  # percent either side of the middle price

tapes: dict[str, "Tape"] = {}
books: dict[str, "Book"] = {}
whales: deque = deque(maxlen=20000)
moves: deque = deque(maxlen=50)      # sudden price moves, newest last
MOVE = {"hl": 0.4}                   # percent in one minute worth an alert; coins move more, so they need 1%
_seq = 0
count = 0                            # live messages handled, for the speed light on the page
flow: deque = deque(maxlen=300)      # trades of all stock futures together, small ones left out
FLOW_FLOOR = 50


def now_ms() -> int:
    return int(time.time() * 1000)


class Stream:
    """Keeps one live stream open, retries after failures and always knows whether it is healthy."""

    def __init__(self, id_: str, ex, symbol: str):
        self.id, self.ex, self.symbol = id_, ex, symbol
        self.received = None
        self.error = None
        self.viewers = 0
        self.task = asyncio.create_task(self.run())

    async def run(self):
        delay = 1
        while True:
            pending = asyncio.create_task(self.watch())
            try:
                await self.started()
                while True:
                    done, _ = await asyncio.wait({pending}, timeout=QUIET_SECONDS)
                    if done:
                        result = pending.result()
                        globals()["count"] += 1
                        pending = asyncio.create_task(self.watch())
                        self.accept(result)
                    else:
                        await self.check_quiet()
                    self.received, self.error, delay = now_ms(), None, 1
            except Exception as e:
                log.warning("%s %s: %r", type(self).__name__, self.id, e)
                self.error = {"reason": type(e).__name__, "at": now_ms()}
                await asyncio.sleep(delay)
                delay = min(delay * 2, 15)
            finally:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)

    async def started(self):
        pass


class Tape(Stream):
    """Every public trade of one coin."""

    def __init__(self, *a):
        self.recent: deque = deque(maxlen=60)
        self.seen: deque = deque(maxlen=3000)
        self.seen_set: set = set()
        self.last_ts = 0
        self.gaps: list = []
        super().__init__(*a)

    async def watch(self):
        return await self.ex.watch_trades(self.symbol)

    def quiet_is_fine(self):
        alive = getattr(self.ex, "alive", None)  # this exchange answers pings on the same line, so no extra request is needed
        return bool(alive and alive())

    async def started(self):
        """Fetch what was missed while away. If that cannot cover the whole break, record a gap."""
        back_since = self.last_ts
        if back_since:
            rows = await self.ex.fetch_trades(self.symbol, since=back_since, limit=1000)
            few = self.ex.id == "hyperliquid"  # gives only its last few trades: complete only if they reach back to the last one seen
            if len(rows) >= 1000 or (rows and rows[0]["timestamp"] - back_since > (0 if few else 60_000)):
                self.gaps = (self.gaps + [{"from": back_since, "to": now_ms()}])[-20:]
        else:
            rows = await self.ex.fetch_trades(self.symbol, limit=500)
        self.accept(rows)
        self.received, self.error = now_ms(), None

    async def check_quiet(self):
        if self.quiet_is_fine():
            return
        rows = await self.ex.fetch_trades(self.symbol, limit=5)
        # a trade from the last seconds may still be on its way through the stream
        if any(self.last_ts + 5000 < t["timestamp"] < now_ms() - 10_000 for t in rows):
            raise ConnectionError("the live stream stopped sending trades")

    def accept(self, trades):
        global _seq
        for t in sorted(trades, key=lambda t: t["timestamp"]):
            if t["id"] in self.seen_set:
                continue
            if len(self.seen) == self.seen.maxlen:
                self.seen_set.discard(self.seen[0])
            self.seen.append(t["id"])
            self.seen_set.add(t["id"])
            self.last_ts = max(self.last_ts, t["timestamp"])
            _seq += 1
            row = {"n": _seq, "tid": t["id"], "id": self.id, "time": t["timestamp"], "side": t["side"],
                   "price": t["price"], "amount": t["amount"], "value": t["price"] * t["amount"]}
            self.recent.append(row)
            if row["value"] >= FLOW_FLOOR and self.id.startswith("hl:"):
                flow.append(row)
            if row["value"] >= WHALE_FLOOR:
                whales.append(row)


class Book(Stream):
    """Live order book of the coin on screen."""

    def __init__(self, *a):
        self.book = None
        self.bounds = None  # Binance sends a snapshot of limited depth, then only changes: beyond it the book has holes
        super().__init__(*a)

    async def watch(self):
        return await self.ex.watch_order_book(self.symbol)

    async def started(self):
        if self.ex.id == "binance":
            b = await self.ex.fetch_order_book(self.symbol, limit=self.ex.options["watchOrderBookLimit"])
            self.bounds = (b["bids"][-1][0], b["asks"][-1][0]) if b["bids"] and b["asks"] else None

    async def check_quiet(self):
        rest = await self.ex.fetch_order_book(self.symbol, limit=5)
        if self.book and rest["bids"] and self.book["bids"] and rest["bids"][0][0] != self.book["bids"][0][0]:
            raise ConnectionError("the live order book stopped updating")

    def accept(self, book):
        self.book = book

    def view(self, levels=14) -> dict:
        out = {"received": self.received, "error": self.error}
        b = self.book
        if not b or not b["bids"] or not b["asks"]:
            return out
        return out | book_summary(b["bids"], b["asks"], levels, self.bounds)


def book_summary(bids, asks, levels=14, bounds=None) -> dict:
    """Money waiting on each side. A band the book does not fully reach is reported as None, never guessed."""
    mid = (bids[0][0] + asks[0][0]) / 2
    low, high = bounds or (bids[-1][0], asks[-1][0])
    reach = max(0, min(1 - low / mid, high / mid - 1) * 100)
    bands = {}
    for pct in BANDS:
        if pct > reach:
            bands[str(pct)] = None
            continue
        lo, hi = mid * (1 - pct / 100), mid * (1 + pct / 100)
        buy = sum(p * a for p, a, *_ in bids if p >= lo)
        sell = sum(p * a for p, a, *_ in asks if p <= hi)
        bands[str(pct)] = {"buy": buy, "sell": sell}
    seen = {"buy": sum(p * a for p, a, *_ in bids), "sell": sum(p * a for p, a, *_ in asks)}
    return {"seen": seen, "bids": [x[:2] for x in bids[:levels]], "asks": [x[:2] for x in asks[:levels]],
            "mid": mid, "spread": asks[0][0] - bids[0][0], "reach": reach, "bands": bands}


def sync_tapes(wanted: dict):
    """wanted: id -> (exchange, symbol). Start missing tapes, stop the ones nobody needs."""
    for id_, (ex, symbol) in wanted.items():
        if id_ not in tapes:
            tapes[id_] = Tape(id_, ex, symbol)
    for id_ in [i for i in tapes if i not in wanted and not tapes[i].viewers]:
        tapes.pop(id_).task.cancel()


def open_book(id_: str, ex, symbol: str) -> Book:
    if id_ not in books:
        books[id_] = Book(id_, ex, symbol)
    books[id_].viewers += 1
    return books[id_]


def close_book(book: Book):
    book.viewers -= 1
    if not book.viewers:
        books.pop(book.id, None)
        book.task.cancel()


async def moves_loop():
    """Every 5 seconds compare each last trade with the prices of the minute before."""
    past, n = {}, 0
    while True:
        await asyncio.sleep(5)
        now = now_ms()
        for id_, t in list(tapes.items()):
            if not t.recent or t.error or now - t.last_ts > 60_000:
                past.pop(id_, None)
                continue
            price, rows = t.recent[-1]["price"], [r for r in past.get(id_, []) if now - r[0] < 60_000]
            if len(rows) > 2:
                pct = (price / rows[0][1] - 1) * 100
                if abs(pct) >= MOVE.get(id_.split(":")[0], 1.0):
                    n += 1
                    moves.append({"n": n, "id": id_, "time": now, "pct": pct, "price": price})
                    rows = []
            past[id_] = [*rows, (now, price)]


def stop_all():
    for s in [*tapes.values(), *books.values()]:
        s.task.cancel()


def profile(rows: list, bins=26, minutes=1) -> dict | None:
    """VWAP rows and volume at each price, from small candles [ms, o, h, l, c, v]."""
    rows = [r for r in rows if r[5] > 0]
    if not rows:
        return None
    end = rows[-1][0] + 60_000 * minutes

    def window(name, start):
        part = [r for r in rows if r[0] >= start]
        vol = sum(r[5] for r in part)
        if not vol:
            return {"name": name, "vwap": None}
        typical = [((r[2] + r[3] + r[4]) / 3, r[5]) for r in part]
        value = sum(p * v for p, v in typical)
        vwap = value / vol
        dev = (sum(v * (p - vwap) ** 2 for p, v in typical) / vol) ** 0.5
        return {"name": name, "vwap": vwap, "volume": vol, "value": value, "dev": dev,
                "high": max(r[2] for r in part), "low": min(r[3] for r in part),
                "trades": sum(r[6] for r in part) if all(len(r) > 6 for r in part) else None}

    lo, hi = min(r[3] for r in rows), max(r[2] for r in rows)
    step = (hi - lo) / bins or 1
    up, down = [0.0] * bins, [0.0] * bins
    for _, o, h, l, c, v, *_n in rows:
        side = up if c >= o else down
        first, last = min(int((l - lo) / step), bins - 1), min(int((h - lo) / step), bins - 1)
        for i in range(first, last + 1):  # a candle's volume is spread evenly over its range
            a, b = max(l, lo + i * step), min(h, lo + (i + 1) * step)
            side[i] += v * ((b - a) / (h - l) if h > l else 1 / (last - first + 1))
    return {"windows": [window("All", rows[0][0]), window("Last hour", end - 3_600_000), window("Last 15 minutes", end - 900_000)],
            "bins": [{"price": lo + (i + .5) * step, "up": up[i], "down": down[i]} for i in range(bins)],
            "from": rows[0][0], "to": end, "last": rows[-1][4]}
