"""24/7 futures on stocks, indices and commodities from Hyperliquid. Public data only, no key.
A future follows the price of the stock. It is a different market from the stock exchange, and every panel says so."""
import asyncio
import json
import logging
import math
import time

import aiohttp
import websockets

log = logging.getLogger("terminal.perps")
NAME = "Hyperliquid 24/7 futures"
REST, WS = "https://api.hyperliquid.xyz/info", "wss://api.hyperliquid.xyz/ws"
DEX = "xyz"
SIZES = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000, "1w": 604_800_000}
# Yahoo symbol -> the future with another name that follows the same thing
SPECIAL = {
    "^GSPC": "SP500", "^NDX": "XYZ100", "^N225": "JP225", "^KS200": "KR200", "GC=F": "GOLD", "SI=F": "SILVER", "CL=F": "CL", "BZ=F": "BRENTOIL", "HG=F": "COPPER",
    "PL=F": "PLATINUM", "PA=F": "PALLADIUM", "NG=F": "NATGAS", "EURUSD=X": "EUR", "GBPUSD=X": "GBP", "JPY=X": "JPY",
}
TOO_FAR = 0.15          # a future this far from the stock's price is probably another company with the same letters
NOT_STOCKS = set("EWJ EWT EWY EWZ KORU KRE KSTR MAGS MUU SMH SOXL SOXS TLT TQQQ URNM VXX XBI XLE DRAM NCLD SNXX STRC".split())  # funds


class Hyper:
    """Looks like a ccxt exchange to market.py, so the same tape and order book code is used for coins and futures."""
    id = "hyperliquid"

    def __init__(self):
        self.markets: dict = {}
        self.at = 0
        self.lock = asyncio.Lock()
        self.http = None
        self.ws = None
        self.task = None
        self.queues: dict = {}
        self.waiting: dict = {}
        self.idle: dict = {}
        self.tops: dict = {}      # symbol -> best bid and ask, pushed live
        self.kept: set = set()    # symbols whose best prices are followed
        self.heard = 0.0          # when the live line last said anything
        self.count = 0

    async def post(self, body):
        if not self.http:
            self.http = aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver(), limit=8),
                                              timeout=aiohttp.ClientTimeout(total=12), raise_for_status=True)
        async with self.http.post(REST, json=body) as r:
            return await r.json()

    async def load(self, seconds=20):
        """All futures with price, price 24 hours ago and money traded."""
        async with self.lock:
            if time.time() - self.at > seconds:
                meta, ctx = await self.post({"type": "metaAndAssetCtxs", "dex": DEX})
                self.markets = {u["name"].split(":")[1]: {"price": float(c["markPx"]), "before": float(c["prevDayPx"] or 0), "value": float(c["dayNtlVlm"] or 0),
                                                          "tick": (step := tick(float(c["markPx"]), u["szDecimals"])), "precision": {"price": step}, "quote": "USD"}
                                for u, c in zip(meta["universe"], ctx) if not u.get("isDelisted") and c.get("markPx")}
                self.at = time.time()
        return self.markets

    # ---------- plain requests
    async def fetch_trades(self, symbol, since=None, limit=None):
        rows = [self._trade(t) for t in await self.post({"type": "recentTrades", "coin": f"{DEX}:{symbol}"})]
        rows.sort(key=lambda t: t["timestamp"])
        return rows[-limit:] if limit else rows

    async def fetch_order_book(self, symbol, limit=None):
        return self._book(await self.post({"type": "l2Book", "coin": f"{DEX}:{symbol}"}))

    async def fetch_ohlcv(self, symbol, tf, since=None, limit=None):
        now = int(time.time() * 1000)
        start = since or now - SIZES[tf] * min(limit or 1000, 5000)
        rows = await self.post({"type": "candleSnapshot", "req": {"coin": f"{DEX}:{symbol}", "interval": tf, "startTime": max(start, 1_500_000_000_000), "endTime": now}})
        return [self._candle(r) for r in rows if not since or r["t"] >= since]

    async def fetch_tickers(self, symbols):
        await self.load()
        out = {}
        for s in symbols:
            if m := self.markets.get(s):
                top, change = self.tops.get(s) or {}, m["price"] - m["before"] if m["before"] else None
                out[s] = {"last": m["price"], "change": change, "percentage": change / m["before"] * 100 if m["before"] else None, "open": m["before"] or None, "high": None, "low": None,
                          "bid": top.get("bid"), "ask": top.get("ask"), "baseVolume": m["value"] / m["price"], "timestamp": int(self.at * 1000)}
        return out

    @staticmethod
    def _candle(r):
        return [r["t"], *(float(r[k]) for k in "ohlcv"), r["n"]]  # the last number is how many trades it holds

    @staticmethod
    def _trade(t):
        return {"id": str(t["tid"]), "timestamp": t["time"], "side": "buy" if t["side"] == "B" else "sell", "price": float(t["px"]), "amount": float(t["sz"])}

    @staticmethod
    def _book(b):
        bids, asks = ([[float(x["px"]), float(x["sz"])] for x in side] for side in b["levels"])
        return {"bids": bids, "asks": asks}

    # ---------- live stream: one connection for everything
    def alive(self) -> bool:
        """The line answers a ping every 15 seconds, so silence means it is broken, not that nobody trades."""
        return self.ws is not None and time.monotonic() - self.heard < 40

    async def follow(self, symbols: set):
        """Keep the best bid and ask of these futures live."""
        if symbols and (not self.task or self.task.done()):
            self.task = asyncio.create_task(self._run())
        for s in symbols - self.kept:
            await self._send("subscribe", ("bbo", f"{DEX}:{s}"))
        for s in self.kept - symbols:
            self.tops.pop(s, None)
            await self._send("unsubscribe", ("bbo", f"{DEX}:{s}"))
        self.kept = set(symbols)

    async def watch_ohlcv(self, symbol, tf):
        return [self._candle(await self._next("candle", symbol, tf))]

    async def watch_trades(self, symbol):
        return [self._trade(t) for t in await self._next("trades", symbol)]

    async def watch_order_book(self, symbol):
        try:
            return self._book(await asyncio.wait_for(self._next("l2Book", symbol), 2))
        except TimeoutError:  # the stream sends quiet books rarely, so ask
            return await self.fetch_order_book(symbol)

    async def _next(self, kind, symbol, *size):
        key = (kind, f"{DEX}:{symbol}", *size)
        if not self.task or self.task.done():
            self.task = asyncio.create_task(self._run())
        if key not in self.queues:
            self.queues[key] = asyncio.Queue()
            await self._send("subscribe", key)
        self.waiting[key] = self.waiting.get(key, 0) + 1
        try:
            item = await self.queues[key].get()
        finally:
            self.waiting[key] -= 1
            self.idle[key] = time.monotonic()
        if isinstance(item, Exception):
            raise item
        return item

    async def _send(self, method, key):
        if self.ws:
            try:
                await self.ws.send(json.dumps({"method": method, "subscription": {"type": key[0], "coin": key[1], **({"interval": key[2]} if len(key) > 2 else {})}}))
            except websockets.ConnectionClosed:
                pass  # everything is subscribed again after reconnecting

    async def _care(self):
        """Keep the line open, and stop streams nobody listens to."""
        await asyncio.sleep(2)
        while True:
            for s in [s for s in self.kept if s not in self.tops]:   # the stream speaks only when a price changes: ask once for the first one
                try:
                    b = await self.fetch_order_book(s)
                except Exception as e:
                    log.warning("first price of %s: %r", s, e)
                    break
                if s in self.kept and s not in self.tops:
                    self.tops[s] = {"bid": b["bids"][0][0] if b["bids"] else None, "ask": b["asks"][0][0] if b["asks"] else None, "time": int(time.time() * 1000)}
            await self.ws.send('{"method":"ping"}')
            await asyncio.sleep(15)
            for key in [k for k in self.queues if not self.waiting.get(k) and time.monotonic() - self.idle.get(k, 0) > 30]:
                self.queues.pop(key)
                await self._send("unsubscribe", key)

    async def _run(self):
        delay = 1
        while True:
            care = None
            try:
                async with websockets.connect(WS, open_timeout=10, ping_interval=None, max_size=2**23) as ws:
                    self.ws, self.heard = ws, time.monotonic()
                    for key in [*self.queues, *(('bbo', f"{DEX}:{s}") for s in self.kept)]:
                        await self._send("subscribe", key)
                    care = asyncio.create_task(self._care())
                    while True:
                        m = json.loads(await asyncio.wait_for(ws.recv(), 40))  # a ping is answered every 15 seconds
                        delay, data, self.heard = 1, m.get("data"), time.monotonic()
                        if m.get("channel") not in ("trades", "l2Book", "bbo", "candle") or not data:
                            continue
                        self.count += 1
                        if m["channel"] == "bbo":
                            s = data["coin"].split(":")[1]
                            if s in self.kept:
                                b, a = data["bbo"]
                                self.tops[s] = {"bid": float(b["px"]) if b else None, "ask": float(a["px"]) if a else None, "time": data["time"]}
                            continue
                        key = ("trades", data[0]["coin"]) if m["channel"] == "trades" else ("candle", data["s"], data["i"]) if m["channel"] == "candle" else ("l2Book", data["coin"])
                        q = self.queues.get(key)
                        if q is not None:
                            if m["channel"] == "l2Book":
                                while not q.empty():
                                    q.get_nowait()
                            q.put_nowait(data)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("stream: %r", e)
                for key, q in self.queues.items():
                    if self.waiting.get(key):
                        q.put_nowait(ConnectionError("the live stream was cut"))
            finally:
                self.ws = None
                self.tops.clear()  # old bids and asks must not look live
                if care:
                    care.cancel()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 20)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if self.http:
            await self.http.close()


def tick(price: float, decimals: int) -> float:
    """Hyperliquid prices have at most 5 digits that count, and at most 6 minus the size decimals after the point."""
    return 10.0 ** -max(0, min(6 - decimals, 4 - math.floor(math.log10(price)))) if price > 0 else 0.01


hyper = Hyper()


async def twin(symbol: str, price: float | None) -> dict | None:
    """The future that follows this Yahoo symbol, or None. The prices must be close, so that equal letters are not mistaken for the same company."""
    markets = await hyper.load()
    name = SPECIAL.get(symbol, symbol)
    m = markets.get(name)
    if not m or not price:
        return None
    if abs(m["price"] / price - 1) > TOO_FAR:
        return None
    return {"id": f"hl:{name}", "symbol": name, "tick": m["tick"], "price": m["price"], "pct": (m["price"] / m["before"] - 1) * 100 if m["before"] else None,
            "value": m["value"], "at": int(hyper.at * 1000)}


_kinds: set = set()


async def kinds() -> set:
    """The futures that follow a single company."""
    global _kinds
    if not _kinds:
        _kinds = {n.split(":")[1] for n, kind in await hyper.post({"type": "perpCategories"}) if kind == "stocks" and n.startswith(DEX + ":")}
    return _kinds


async def breadth() -> dict:
    """Every stock future with its change over 24 hours."""
    markets, companies = await hyper.load(4), await kinds()
    rows = [{"symbol": s, "pct": (m["price"] / m["before"] - 1) * 100, "price": m["price"], "value": m["value"]}
            for s, m in markets.items() if s in companies and s not in NOT_STOCKS and m["before"] and m["value"] > 50_000]
    if len(rows) < 5:
        raise ValueError("too few stocks")
    return {"rows": sorted(rows, key=lambda r: -r["pct"]), "sp500": (markets["SP500"]["price"] / markets["SP500"]["before"] - 1) * 100 if "SP500" in markets else None}
