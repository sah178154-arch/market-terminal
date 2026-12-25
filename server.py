"""Local market terminal. Public market data only: no keys, no accounts, no orders."""
import asyncio
import json
import logging
import re
import secrets
import socket
import sys
import threading
import time
import urllib.request
import webbrowser
from contextlib import asynccontextmanager
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs

import ccxt.pro as ccxtpro
import uvicorn
from fastapi import Body, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

import analysts
import backtest
import bot
import extras
import robust
import filings
import history
import perps
import recorder
import market
import research
import stocks

ROOT = Path(__file__).parent
PORT = 8050
LOCAL = ("127.0.0.1", "::1")
TIMEFRAMES = ("1m", "5m", "15m", "1h", "4h", "1d", "1w")
EXCHANGES = ("binance", "okx", "bybit")  # tried in this order; the page names the one used
HISTORY = 1000
QUIET_SECONDS = 20  # no live message for this long: ask the exchange directly
log = logging.getLogger("terminal")

_exchanges: dict = {}
_locks: dict = {}
_feeds: dict = {}
_feed_count = 0
_quotes: dict = {}       # "yahoo:NVDA" -> last real quote and when it was received
_tried: dict = {}
_source_errors: dict = {}
_quote_locks: dict = {}
QUOTE_TTL = {"yahoo": 10_000}  # ms; crypto exchanges use 4 seconds
WATCHLIST = ROOT / "data" / "watchlist.json"
TABS = ("stocks", "indices", "crypto")
ID = re.compile(r"^(yahoo|binance|okx|bybit|hl):[A-Z0-9.^=/\-]{1,30}$")


def now_ms() -> int:
    return int(time.time() * 1000)


async def get_exchange(name: str):
    """Return the exchange with its market list loaded; raises if it cannot be reached."""
    if name == "hl":
        await perps.hyper.load(3600)
        return perps.hyper
    async with _locks.setdefault(name, asyncio.Lock()):
        if name not in _exchanges:
            _exchanges[name] = getattr(ccxtpro, name)({
                "enableRateLimit": True,
                "options": {"defaultType": "spot", "fetchMarkets": {"types": ["spot"]},
                            # one row per real order, not one per tiny partial fill
                            "watchTrades": {"name": "aggTrade"}, "watchOrderBookLimit": 5000, "fetchTradesMethod": "publicGetAggTrades"},
            })
        ex = _exchanges[name]
        if not ex.markets:
            await ex.load_markets()
        return ex


def match_market(ex, text: str):
    """'BTC', 'BTC/USDT' and 'BTCUSDT' all mean the same spot market."""
    wanted = {text, f"{text}/USDT"}
    for quote in ("USDT", "USDC"):
        if text.endswith(quote) and "/" not in text:
            wanted.add(f"{text[:-len(quote)]}/{quote}")
    for symbol in sorted(wanted):
        m = ex.markets.get(symbol)
        if m and m.get("spot") and m.get("active") is not False:
            return m
    return None


class Feed:
    """One live candle stream, shared by every open page that shows it."""
    POLL = None  # crypto is pushed to us live

    def __init__(self, ex, symbol: str, tf: str):
        self.ex, self.symbol, self.tf = ex, symbol, tf
        self.candles: dict[int, list] = {}
        self.received = None
        self.error = None
        self.queues: set[asyncio.Queue] = set()
        self.task = asyncio.create_task(self.run())

    async def load(self, full: bool):
        limit = HISTORY if full else 2
        return await self.ex.fetch_ohlcv(self.symbol, self.tf, limit=limit)

    def publish(self, msg: dict):
        for q in list(self.queues):
            if q.full():  # page is too slow: drop its backlog and resend everything
                while not q.empty():
                    q.get_nowait()
                msg = self.snapshot()
            q.put_nowait(msg)

    def snapshot(self) -> dict:
        rows = [self.candles[t] for t in sorted(self.candles)][-HISTORY:]
        return {"type": "history", "rows": rows, "received": self.received}

    def accept(self, rows, full=False):
        if full:
            self.candles = {}
        self.candles.update({r[0]: list(r[:6]) for r in rows})
        global _feed_count
        _feed_count += 1
        self.received, self.error = now_ms(), None
        self.publish(self.snapshot() if full else
                     {"type": "candles", "rows": [list(r[:6]) for r in rows], "received": self.received})

    async def run(self):
        delay, pending = 1, None
        while True:
            try:
                # A full reload after every failure, so an outage never leaves a hole.
                rows = await self.load(True)
                if not rows:
                    raise RuntimeError("the exchange returned no candles")
                self.accept(rows, full=True)
                delay = 1
                while True:
                    if self.POLL:
                        await asyncio.sleep(self.POLL)
                        if rows := await self.load(False):
                            self.accept(rows)
                        continue
                    pending = pending or asyncio.create_task(self.ex.watch_ohlcv(self.symbol, self.tf))
                    done, _ = await asyncio.wait({pending}, timeout=QUIET_SECONDS)
                    if done:
                        task, pending = pending, None
                        self.accept(task.result()[-2:])
                    else:
                        self.accept((await self.load(False))[-2:])
            except Exception as e:
                log.warning("%s %s %s: %r", self.ex and self.ex.id, self.symbol, self.tf, e)
                self.error = {"type": "down", "reason": type(e).__name__, "at": now_ms()}
                self.publish(self.error)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 15)
            finally:
                if pending:
                    pending.cancel()
                    pending = None


class StockFeed(Feed):
    """Yahoo has no free candle stream, so ask again every 15 seconds."""
    POLL = 15

    async def load(self, full: bool):
        return await asyncio.to_thread(stocks.candles, self.symbol, self.tf, full)


@asynccontextmanager
async def lifespan(_app):
    jobs = [asyncio.create_task(recorder.trades_loop(watch_coins)), asyncio.create_task(recorder.books_loop(watch_coins)), asyncio.create_task(paper.watch()), asyncio.create_task(market.moves_loop())]
    yield
    for job in jobs:
        job.cancel()
    await asyncio.gather(*jobs, return_exceptions=True)
    market.stop_all()
    for feed in _feeds.values():
        feed.task.cancel()
    await asyncio.gather(*(ex.close() for ex in [*_exchanges.values(), perps.hyper]), return_exceptions=True)


paper = bot.Bot(ROOT / "data" / "bot")
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
allowed_hosts = ["localhost", "127.0.0.1"]  # phone mode adds this computer's own Wi-Fi address


class PhoneKey:
    """Other devices must present the secret key from the start window. This computer does not need it."""

    def __init__(self, app, key=None):
        self.app, self.key = app, key

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or (scope.get("client") or ("",))[0] in LOCAL:
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        try:
            cookie = SimpleCookie(headers.get("cookie", "")).get("terminal-key")
        except Exception:
            cookie = None
        given = parse_qs(scope["query_string"].decode("latin-1")).get("key", [""])[0]
        ok = lambda v: bool(self.key and v) and secrets.compare_digest(v.encode(), self.key.encode())
        if cookie and ok(cookie.value):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await receive()
            return await send({"type": "websocket.close", "code": 1008})
        if ok(given):
            head = [(b"location", b"/"), (b"set-cookie", f"terminal-key={self.key}; HttpOnly; SameSite=Strict; Path=/; Max-Age=2592000".encode())]
            await send({"type": "http.response.start", "status": 303, "headers": head})
            return await send({"type": "http.response.body", "body": b""})
        await send({"type": "http.response.start", "status": 403, "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"Open the full link, with its key, from the start window on the computer."})




def read_watchlist() -> dict:
    try:
        return json.loads(WATCHLIST.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return json.loads((ROOT / "watchlist.default.json").read_text(encoding="utf-8"))


@app.get("/api/watchlist")
async def get_watchlist():
    return read_watchlist()


@app.put("/api/watchlist")
async def put_watchlist(new: dict = Body()):
    clean = {}
    for tab in TABS:
        items = new.get(tab)
        if not isinstance(items, list) or len(items) > 40:
            return JSONResponse({"error": "Each list holds at most 40 items"}, 400)
        if not all(isinstance(i, dict) and ID.match(str(i.get("id"))) for i in items):
            return JSONResponse({"error": "That is not a valid watchlist"}, 400)
        clean[tab] = [{"id": i["id"], "name": str(i.get("name", ""))[:40]} for i in items]
    WATCHLIST.parent.mkdir(exist_ok=True)
    tmp = WATCHLIST.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, indent=1), encoding="utf-8")
    tmp.replace(WATCHLIST)
    return clean


async def crypto_quotes(name: str, symbols: list[str]) -> dict:
    ex = await get_exchange(name)
    known = [s for s in symbols if s in ex.markets]
    if not known:
        return {}
    out = {}
    for sym, t in (await ex.fetch_tickers(known)).items():
        out[sym] = {
            "last": t["last"], "change": t["change"], "pct": t["percentage"], "prev": t["open"],
            "high": t["high"], "low": t["low"], "bid": t["bid"], "ask": t["ask"],
            "volume": t["baseVolume"], "time": t["timestamp"], "tick": ex.markets[sym]["precision"].get("price"),
            "currency": ex.markets[sym]["quote"], "state": "REGULAR", "delay": 0, "source": ex_name(name)}
    return out


async def refresh(source: str, symbols: list[str]):
    """Fetch quotes that are due. On failure keep the old ones, with their old times, and record the error."""
    async with _quote_locks.setdefault(source, asyncio.Lock()):
        now, ttl = now_ms(), QUOTE_TTL.get(source, 4000)
        due = [s for s in symbols if now - _tried.get(f"{source}:{s}", 0) > ttl]
        if not due:
            return
        for s in due:
            _tried[f"{source}:{s}"] = now
        try:
            got = await (asyncio.to_thread(stocks.quotes, due) if source == "yahoo" else crypto_quotes(source, due))
        except Exception as e:
            log.warning("quotes from %s: %r", source, e)
            _source_errors[source] = {"source": ex_name(source), "reason": type(e).__name__, "at": now_ms()}
            return
        _source_errors.pop(source, None)
        for s in due:
            _quotes[f"{source}:{s}"] = {**got[s], "received": now_ms()} if s in got else {"missing": True}


@app.get("/api/quotes")
async def quotes(ids: str):
    wanted = [i for i in dict.fromkeys(ids.split(",")) if ID.match(i)][:130]
    groups: dict = {}
    for i in wanted:
        source, symbol = i.split(":", 1)
        groups.setdefault(source, []).append(symbol)
    await asyncio.gather(*(refresh(s, syms) for s, syms in groups.items()))
    return {"quotes": {i: _quotes[i] for i in wanted if i in _quotes}, "live": live_rows(),
            "errors": [_source_errors[s] for s in groups if s in _source_errors]}


async def find_coin(text: str):
    down = []
    for name in EXCHANGES:
        try:
            ex = await get_exchange(name)
        except Exception as e:
            log.warning("%s unreachable: %r", name, e)
            down.append(ex_name(name))
            continue
        if m := match_market(ex, text):
            return {"id": f"{name}:{m['symbol']}", "exchange": name, "source": ex_name(name), "symbol": m["symbol"],
                    "name": m["base"], "tab": "crypto", "tick": m["precision"].get("price"),
                    "currency": m["quote"]}, down
    return None, down


async def find_stock(symbol: str):
    if not re.fullmatch(r"[A-Z0-9.^=\-]{1,20}", symbol):
        return None, []
    try:
        q = (await asyncio.to_thread(stocks.quotes, [symbol])).get(symbol)
    except Exception as e:
        log.warning("yahoo lookup %s: %r", symbol, e)
        return None, ["Yahoo Finance"]
    if not q:
        return None, []
    return {"id": f"yahoo:{symbol}", "exchange": "yahoo", "source": "Yahoo Finance", "symbol": symbol,
            "name": q["name"], "tab": q["tab"], "tick": q["tick"], "currency": q["currency"]}, []


async def find_future(name: str) -> dict | None:
    """Things only Hyperliquid has, for example companies that are not listed yet."""
    m = (await perps.hyper.load()).get(name)
    return m and {"id": f"hl:{name}", "exchange": "hl", "source": perps.NAME, "symbol": name, "name": f"{name} 24/7 future", "tick": m["tick"], "currency": "USD",
                  "tab": "stocks" if name in await perps.kinds() else "indices", "note": f"{name} is shown as a 24/7 future from Hyperliquid, not from a stock exchange"}


@app.get("/api/resolve")
async def resolve(q: str):
    """'NVDA', 'BTC', 'GOLD'. Add US for the stock or CRYPTO for the coin when both exist."""
    words = q.upper().split()
    if not words or len(q) > 40:
        return JSONResponse({"error": "Type a ticker, for example BTC or NVDA"}, 400)
    only = {"US": "stock", "EQUITY": "stock", "CRYPTO": "coin", "COIN": "coin", "LIVE": "future"}.get(words[-1]) if len(words) > 1 else None
    text = words[0]
    text = text if only else stocks.NAMES.get(text, text)
    if only == "future":
        try:
            return await find_future(text) or JSONResponse({"error": f"{text} is not a 24/7 future on Hyperliquid"}, 404)
        except Exception as e:
            return JSONResponse({"error": f"SOURCE DOWN: {perps.NAME} ({type(e).__name__})"}, 503)
    symbol = text if only else stocks.ALIASES.get(text, text)
    nothing = asyncio.sleep(0, (None, []))
    if only == "stock" or symbol != text:
        coin, coin_down = await nothing
        stock, stock_down = await find_stock(symbol)
    elif only == "coin":
        stock, stock_down = await nothing
        coin, coin_down = await find_coin(text)
    else:
        nothing.close()
        (coin, coin_down), (stock, stock_down) = await asyncio.gather(find_coin(text), find_stock(symbol))
    down = coin_down + stock_down
    saved = {i["id"] for tab in read_watchlist().values() for i in tab}
    pick = stock if stock and (not coin or (stock["id"] in saved and coin["id"] not in saved)) else coin
    if pick:
        note = ""
        if coin and stock and pick["id"] not in saved:
            note = (f"{text} is also a stock ({stock['name']}). For that, type {text} US" if pick is coin
                    else f"{text} is also a coin. For that, type {text} CRYPTO")
        if down:
            note = f"SOURCE DOWN: {', '.join(down)}. {note}"
        if pick is stock:
            try:  # so the page can open the live chart at once
                await asyncio.wait_for(twin_of(pick["id"]), 3)
            except Exception as e:
                log.warning("future of %s: %r", pick["id"], e)
        return {**pick, "note": note, "live": live_row(pick["id"])}
    try:
        if not only and (future := await find_future(text)):
            return future
    except Exception as e:
        log.warning("futures lookup: %r", e)
        down.append(perps.NAME)
    if down:
        return JSONResponse({"error": f"SOURCE DOWN: {', '.join(down)}. Could not look up {text}"}, 503)
    return JSONResponse({"error": f"{text} not found on Binance, OKX, Bybit, Yahoo Finance or Hyperliquid"}, 404)


def ex_name(name: str) -> str:
    return {"binance": "Binance", "okx": "OKX", "bybit": "Bybit", "yahoo": "Yahoo Finance", "hl": perps.NAME}[name]


@app.websocket("/ws/candles")
async def candles(ws: WebSocket, exchange: str, symbol: str, tf: str):
    await ws.accept()
    if tf not in TIMEFRAMES or not ID.match(f"{exchange}:{symbol}"):
        return await ws.close(1008)
    ex = None
    if exchange != "yahoo":
        try:
            ex = await get_exchange(exchange)
        except Exception as e:
            await ws.send_json({"type": "down", "reason": type(e).__name__, "at": now_ms()})
            return await ws.close(1013)
        if symbol not in ex.markets:
            return await ws.close(1008)

    key = (exchange, symbol, tf)
    if key not in _feeds:
        _feeds[key] = (Feed if ex else StockFeed)(ex, symbol, tf)
    feed = _feeds[key]
    queue: asyncio.Queue = asyncio.Queue(maxsize=200)
    feed.queues.add(queue)

    async def send():
        if feed.candles:
            await ws.send_json(feed.snapshot())
        if feed.error:
            await ws.send_json(feed.error)
        while True:
            await ws.send_json(await queue.get())

    async def wait_for_close():
        while True:
            await ws.receive_text()

    tasks = [asyncio.create_task(send()), asyncio.create_task(wait_for_close())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if not isinstance(t.exception(), (WebSocketDisconnect, type(None))):
                log.info("page connection ended: %r", t.exception())
    finally:
        for t in tasks:
            t.cancel()
        feed.queues.discard(queue)
        if not feed.queues and _feeds.get(key) is feed:
            del _feeds[key]
            feed.task.cancel()


_profiles: dict = {}


@app.get("/api/profile")
async def get_profile(id: str):
    if not ID.match(id):
        return JSONResponse({"error": "Unknown market"}, 400)
    source, symbol = id.split(":", 1)
    old = _profiles.get(id)
    if old and now_ms() - old["received"] < 20_000:
        return old
    try:
        if source == "yahoo":
            rows, minutes = await asyncio.to_thread(stocks.last_session, symbol)
            if not minutes:  # Yahoo's minute volume does not add up to the official volume: use the 24/7 future, under its own name
                t = await twin_of(id)
                if t:
                    return await get_profile(t["id"])
                return JSONResponse({"error": "NOT SHOWN: Yahoo's minute-by-minute volume does not add up to the "
                                              "official daily volume for " + symbol + ", and no 24/7 future follows it"}, 404)
            label = "Last session"
        else:
            ex, start, rows = await get_exchange(source), now_ms() - 86_400_000, []
            while len(rows) < 1440:
                since = rows[-1][0] + 1 if rows else start
                if source == "binance":  # its own answer also has the number of trades
                    raw = await ex.publicGetKlines({"symbol": ex.market(symbol)["id"], "interval": "1m", "startTime": since, "limit": 1000})
                    page = [[int(r[0]), *map(float, r[1:6]), int(r[8])] for r in raw]
                else:
                    page = await ex.fetch_ohlcv(symbol, "1m", since=since, limit=1000)
                if not page:
                    break
                rows += page
            label, minutes = "Last 24 hours", 1
    except Exception as e:
        log.warning("profile %s: %r", id, e)
        return JSONResponse({"error": f"SOURCE DOWN: {ex_name(source)} ({type(e).__name__})"}, 503)
    out = market.profile(rows, minutes=minutes)
    if not out:
        return JSONResponse({"error": f"{ex_name(source)} has no traded volume for {symbol}"}, 404)
    out["windows"][0]["name"] = label
    _profiles[id] = {**out, "label": label, "minutes": minutes, "source": ex_name(source), "received": now_ms()}
    return _profiles[id]


_cache: dict = {}
_cache_locks: dict = {}


async def cached(key, seconds, source, make):
    """Keep slow answers for a while. If the source fails, say so; an old answer is returned only with its old time and a warning."""
    async with _cache_locks.setdefault(key, asyncio.Lock()):
        old = _cache.get(key)
        if old and now_ms() - old["received"] < seconds * 1000:
            return old
        try:
            data = await make()
        except Exception as e:
            log.warning("%s: %r", key, e)
            down = f"SOURCE DOWN: {source} ({type(e).__name__})"
            return {**old, "stale": down} if old else JSONResponse({"error": down}, 503)
        if data is None:
            return JSONResponse({"error": f"{source} has nothing for this"}, 404)
        _cache[key] = {"data": data, "source": source, "received": now_ms()}
        return _cache[key]


@app.get("/api/heatmap")
async def heatmap(kind: str = "stocks"):
    if kind == "crypto":
        return await cached("coins", 30, "Binance", coin_rows)
    if kind == "live":
        got = await breadth()
        return {**got, "data": live_companies(got["data"]["rows"])} if isinstance(got, dict) else got
    return await cached("caps", 60, "Yahoo Finance", lambda: asyncio.to_thread(research.big_stocks))


async def coin_rows():
    return (await research.coins(await get_exchange("binance")))


def live_companies(rows: list) -> list:
    return sorted(({"id": f"hl:{r['symbol']}", "symbol": r["symbol"], "name": f"{r['symbol']} 24/7 future", "last": r["price"], "pct": r["pct"], "size": r["value"], "volume": r["value"],
                    "currency": "USD", "time": int(perps.hyper.at * 1000)} for r in rows), key=lambda r: -r["size"])


@app.get("/api/movers")
async def movers(kind: str = "stocks"):
    if kind == "live":
        got = await heatmap("live")
        if not isinstance(got, dict):
            return got
        rows = sorted((r for r in got["data"] if r["size"] > 300_000), key=lambda r: -r["pct"])
        return {**got, "data": {"up": rows[:20], "down": rows[::-1][:20], "rule": "24-hour change, over $300,000 traded"}}
    if kind != "crypto":
        return await cached("movers", 60, "Yahoo Finance", lambda: asyncio.to_thread(research.stock_movers))
    got = await heatmap("crypto")
    return {**got, "data": research.coin_movers(got["data"])} if isinstance(got, dict) else got


@app.get("/api/news")
async def news(id: str):
    if not ID.match(id):
        return JSONResponse({"error": "Unknown market"}, 400)
    source, symbol = id.split(":", 1)
    if source not in ("yahoo", "hl"):
        symbol = symbol.split("/")[0] + "-USD"
    return await cached(f"news:{symbol}", 180, "Yahoo Finance", lambda: asyncio.to_thread(research.news, symbol))


@app.get("/api/headlines")
async def headlines():
    return await cached("headlines", 60, "Newsrooms on Bluesky", research.headlines)


@app.get("/api/breadth")
async def breadth():
    return await cached("breadth", 4, perps.NAME, perps.breadth)


@app.get("/api/defi")
async def defi():
    return await cached("defi", 600, "DefiLlama", research.defi_overview)


@app.get("/api/defi/chain")
async def defi_chain(name: str):
    known = _cache.get("defi")
    if not known or name not in known["data"]["names"]:
        return JSONResponse({"error": f"DefiLlama does not list a chain called {name[:40]}"}, 404)
    return await cached(f"defi:{name}", 600, "DefiLlama", lambda: research.defi_chain(name))


SEC_TICKER = re.compile(r"^[A-Z0-9.\-]{1,12}$")


@app.get("/api/filings/{what}")
async def sec(what: str, who: str):
    who = who.strip().upper()
    make = {"results": filings.results, "insiders": filings.insiders, "fund": filings.fund}.get(what)
    if not make or not SEC_TICKER.match(who):
        return JSONResponse({"error": "Type a US stock ticker, for example NVDA"}, 400)
    return await cached(f"sec:{what}:{who}", 3600, "SEC EDGAR", lambda: asyncio.to_thread(make, who))


async def daily_for(id_: str):
    source = id_.split(":", 1)[0]
    ex = None if source == "yahoo" else await get_exchange(source)
    if ex and id_.split(":", 1)[1] not in ex.markets:
        raise ValueError("Unknown market")
    async with _cache_locks.setdefault(f"daily:{id_}", asyncio.Lock()):
        return await history.daily(id_, ex)


@app.get("/api/backtest/rules")
async def rules():
    return {k: {"name": n, "params": [{"name": a, "value": b, "min": c, "max": d} for a, b, c, d in ps]} for k, (n, ps) in backtest.RULES.items()}


@app.get("/api/backtest/freqtrade")
async def second_opinion(id: str, rule: str, p: str, fee: float = 0.1, slip: float = 0.05, years: float = 0):
    if id.split(":")[0] not in EXCHANGES:
        return JSONResponse({"error": "freqtrade only knows crypto exchanges, so it cannot check this market"}, 400)
    mine = await run_backtest(id, rule, p, fee, slip, years)
    if not isinstance(mine, dict):
        return mine
    rows, _ = await daily_for(id)
    params = [int(x) for x in p.split(",")]
    exchange, pair = id.split(":", 1)
    try:
        other = await extras.freqtrade(exchange, pair, rows, rule, params, backtest.wanted(rows, rule, params)[1], mine["from"], (fee + slip) / 100)
    except extras.Problem as e:
        return JSONResponse({"error": str(e)}, 503)
    return {"mine": {k: mine["mine"][k] for k in ("return", "drop", "trades")}, "freqtrade": other, "at": now_ms()}


@app.post("/api/pdf")
async def pdf_upload(request: Request, name: str = "report.pdf", first: int = 1, last: int = 20):
    if request.headers.get("content-type") != "application/pdf":  # also stops other websites from sending files here
        return JSONResponse({"error": "That file is not a PDF"}, 400)
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > extras.MAX_PDF:
            return JSONResponse({"error": "The PDF is larger than 40 MB"}, 413)
    try:
        return {"job": extras.start_pdf(name, bytes(body), first, last)}
    except extras.Problem as e:
        return JSONResponse({"error": str(e)}, 400)


@app.get("/api/pdf")
async def pdf_list():
    return {"reports": await asyncio.to_thread(extras.reports)}


@app.get("/api/pdf/{id_}")
async def pdf_state(id_: str):
    j = extras.jobs.get(id_)
    if j and j["state"] != "done":
        return {k: j.get(k) for k in ("state", "name", "error", "started")}
    data = await asyncio.to_thread(extras.report, id_)
    return {"state": "done", **data} if data else JSONResponse({"error": "That report does not exist"}, 404)


@app.get("/api/bot")
async def bot_view():
    return await asyncio.to_thread(paper.view)


@app.post("/api/bot/{what}")
async def bot_control(what: str, request: Request):
    if request.headers.get("content-type") != "application/json":  # other websites cannot send this without permission
        return JSONResponse({"error": "Not allowed"}, 400)
    act = {"start": paper.start, "stop": paper.stop, "again": paper.start_over}.get(what)
    if not act:
        return JSONResponse({"error": "Unknown command"}, 404)
    try:
        await act()
    except bot.Problem as e:
        return JSONResponse({"error": str(e)}, 409)
    except OSError as e:
        return JSONResponse({"error": f"The bot's files are busy ({type(e).__name__}). Try again"}, 503)
    return await asyncio.to_thread(paper.view)


@app.get("/api/recorder")
async def recording():
    try:
        return await asyncio.to_thread(recorder.totals)
    except Exception as e:
        return JSONResponse({"error": f"The recording file cannot be read ({type(e).__name__})"}, 503)


@app.get("/api/robust")
async def hard_test():
    async def make():
        data, down = {}, []
        for item in read_watchlist()["crypto"]:
            try:
                data[item["id"]] = (await daily_for(item["id"]))[0]
            except Exception as e:
                log.warning("hard test %s: %r", item["id"], e)
                down.append(item["id"])
        if len(data) < 2:
            raise ConnectionError("no price history")
        return {**await asyncio.to_thread(robust.run, data, 0.001, 0.0005), "down": down}
    coins = ",".join(i["id"] for i in read_watchlist()["crypto"])
    return await cached(f"robust:{coins}", 21600, "Binance", make)


@app.get("/api/backtest")
async def run_backtest(id: str, rule: str, p: str, fee: float = 0.1, slip: float = 0.05, years: float = 0, tf: str = "1d"):
    if not ID.match(id) or rule not in backtest.RULES or tf not in ("1d", *history.SIZES):
        return JSONResponse({"error": "Unknown market, rule or candle size"}, 400)
    spec = backtest.RULES[rule][1]
    try:
        params = [int(x) for x in p.split(",")]
        assert len(params) == len(spec) and all(lo <= v <= hi for v, (_, _, lo, hi) in zip(params, spec))
        assert 0 <= fee <= 5 and 0 <= slip <= 5 and 0 <= years <= 60
    except (ValueError, AssertionError):
        return JSONResponse({"error": "Check the settings: " + ", ".join(f"{n} must be {lo} to {hi}" for n, _, lo, hi in spec) + ", costs 0 to 5%"}, 400)
    if rule == "sma" and params[0] >= params[1]:
        return JSONResponse({"error": "Fast days must be smaller than slow days"}, 400)
    if rule == "rsi" and params[1] >= params[2]:
        return JSONResponse({"error": "The buy level must be below the sell level"}, 400)
    source = ex_name(id.split(":")[0])
    try:
        if tf == "1d":
            rows, fetched = await daily_for(id)
        else:
            async def make():
                ex = None if id.startswith("yahoo:") else await get_exchange(id.split(":")[0])
                return await history.small(id, tf, ex)
            got = await cached(f"small:{id}:{tf}", 60, source, make)
            if not isinstance(got, dict):
                return got
            if got.get("stale"):
                return JSONResponse({"error": got["stale"]}, 503)
            rows, fetched, years = got["data"], got["received"], 0
        if not rows:
            return JSONResponse({"error": f"{source} has no {tf} candles for this market"}, 404)
    except Exception as e:
        log.warning("history %s: %r", id, e)
        return JSONResponse({"error": f"SOURCE DOWN: {source} ({type(e).__name__})"}, 503)
    try:
        out = await asyncio.to_thread(backtest.run, rows, rule, params, fee / 100, slip / 100, years or None)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, 400)
    return {**out, "source": source, "received": fetched, "tf": tf, "adjusted": tf == "1d" and id.startswith("yahoo:")}


async def fact_sheet(id_: str) -> tuple[list, list]:
    source, symbol = id_.split(":", 1)
    facts, missing = [], []
    await refresh(source, [symbol])
    facts += analysts.from_quote(_quotes.get(id_))
    if not facts:
        missing.append("the price")
    try:
        rows, _ = await daily_for(id_)
        facts += analysts.from_history(rows, ex_name(source), time.strftime("%Y-%m-%d", time.gmtime(rows[-1][0] / 1000)))
    except Exception as e:
        log.warning("facts, history %s: %r", id_, e)
        missing.append("price history")
    if source == "yahoo" and _quotes.get(id_, {}).get("tab") == "stocks":
        got = await sec("results", symbol)
        extra = analysts.from_results(got["data"]) if isinstance(got, dict) else []
        if not extra:
            missing.append("company results")
        facts += extra
    elif source != "yahoo":
        book = market.books.get(id_)
        extra = analysts.from_flow(book and book.view(1), list(market.whales), id_, now_ms())
        if not extra:
            missing.append("order book and large trades")
        facts += extra
    return facts, missing


@app.get("/api/analysts")
async def desk(id: str):
    if not ID.match(id):
        return JSONResponse({"error": "Unknown market"}, 400)
    facts, missing = await fact_sheet(id)
    if not facts:
        return JSONResponse({"error": f"SOURCE DOWN: {ex_name(id.split(':')[0])}. The analysts have no numbers to quote"}, 503)
    return {"facts": facts, "missing": missing, "points": analysts.by_rules(facts), "at": now_ms(), "ai": await analysts.claude_ready()}


_ai_lock = asyncio.Lock()


@app.post("/api/analysts/ai")
async def desk_ai(body: dict = Body()):
    id_ = str(body.get("id"))
    if not ID.match(id_):
        return JSONResponse({"error": "Unknown market"}, 400)
    if _ai_lock.locked():
        return JSONResponse({"error": "The AI analysts are already writing"}, 429)
    async with _ai_lock:
        state = await analysts.claude_ready()
        if not state["ready"]:
            return JSONResponse({"error": state["why"]}, 503)
        facts, missing = await fact_sheet(id_)
        if len(facts) < 3:
            return JSONResponse({"error": "Too few numbers are available for a fair argument"}, 503)
        try:
            return {**await analysts.by_ai(id_.split(":")[1], facts), "facts": facts, "missing": missing, "at": now_ms()}
        except Exception as e:
            log.warning("ai analysts: %r", e)
            why = str(e) + (". Open a terminal, type claude, then /login" if "log" in str(e).lower() else "") if isinstance(e, analysts.AIProblem) else f"The AI analysts could not answer ({type(e).__name__})"
            return JSONResponse({"error": why}, 503)


_twins: dict = {}   # Yahoo id -> the future that follows it


def live_row(id_: str) -> dict | None:
    """The newest price of the future behind a Yahoo symbol (or of a future itself), with the time of that price."""
    fid = _twins.get(id_) or (id_ if id_.startswith("hl:") else None)
    symbol = fid and fid.split(":", 1)[1]
    m = fid and perps.hyper.markets.get(symbol)
    if not m:
        return None
    tape, top = market.tapes.get(fid), perps.hyper.tops.get(symbol) or {}
    last = tape.recent[-1] if tape and tape.recent else None
    at = int(perps.hyper.at * 1000)
    if last and last["time"] > at - 60_000:
        price, when = last["price"], last["time"]
    else:  # nobody traded for a while: the exchange's own current price
        price, when = m["price"], at
    return {"id": fid, "symbol": symbol, "tick": m["tick"], "last": price, "time": when, "prev": m["before"] or None, "value": m["value"], "bid": top.get("bid"), "ask": top.get("ask"),
            "down": bool((tape and tape.error) or (perps.hyper.heard and not perps.hyper.alive()) or now_ms() - at > 60_000)}


def live_rows() -> dict:
    ids = [*_twins, *(i for i in market.tapes if i.startswith("hl:"))]
    return {i: r for i in ids if (r := live_row(i))}


async def twin_of(id_: str) -> dict | None:
    """The 24/7 future that follows a stock, index or commodity from Yahoo."""
    q = _quotes.get(id_)
    if not q:
        await refresh("yahoo", [id_.split(":", 1)[1]])
        q = _quotes.get(id_) or {}
    t = await perps.twin(id_.split(":", 1)[1], q.get("last"))
    if t:
        _twins[id_] = t["id"]
    elif q.get("last"):
        _twins.pop(id_, None)
    return t


async def watch_coins(extra: str | None = None):
    """Follow trades of every coin in the watchlist, the futures of every stock in it, and the market on screen."""
    lists = read_watchlist()
    ids = [i["id"] for i in lists["crypto"]] + ([extra] if extra else [])
    try:
        others = [i["id"] for i in lists["stocks"] + lists["indices"]]
        ids += [i for i in others if i.startswith("hl:")]
        others = [i for i in others if i.startswith("yahoo:")]
        if missing := [i.split(":", 1)[1] for i in others if i not in _quotes]:
            await refresh("yahoo", missing)
        ids += [t["id"] for i in others if (t := await twin_of(i))]
    except Exception as e:  # keep what is already followed: the panels show that it is down
        log.warning("futures: %r", e)
        ids += [i for i in market.tapes if i.startswith("hl:")]
    wanted = {}
    for id_ in ids:
        name, symbol = id_.split(":", 1)
        try:
            ex = await get_exchange(name)
        except Exception:
            continue
        if symbol in ex.markets:
            wanted[id_] = (ex, symbol)
    if wanted:
        market.sync_tapes(wanted)
    await perps.hyper.follow({i.split(":", 1)[1] for i in market.tapes if i.startswith("hl:")})
    return wanted


@app.websocket("/ws/market")
async def market_socket(ws: WebSocket, id: str = ""):
    """Twice a second: order book and trades of the coin on screen, and large trades of all watched coins."""
    await ws.accept()
    stock = id if ID.match(id) and id.startswith("yahoo:") else None
    coin = id if ID.match(id) and not stock else None
    twin = {"state": "looking"}
    book = tape = None

    async def send():
        nonlocal book, tape, coin, twin
        n_trades = n_whales = n_moves = n_flow = -1
        checked, told = 0, {}
        while True:
            if now_ms() - checked > 15_000:
                if stock:
                    try:
                        t = await twin_of(stock)
                        twin = {"state": "ok", **t} if t else {"state": "none"}
                        coin = t["id"] if t else None
                    except Exception as e:
                        twin = {**twin, "state": "down", "reason": type(e).__name__}
                wanted, checked = await watch_coins(coin), now_ms()
                if coin in wanted and not book:
                    book = market.open_book(coin, *wanted[coin])
                    tape = market.tapes[coin]
                    tape.viewers += 1
            msg = {"type": "market", "at": now_ms(), "watched": sorted(market.tapes),
                   "whales": [w for w in market.whales if w["n"] > n_whales][-4000:],
                   "tapes": {i: {"received": t.received, "error": t.error, "gaps": t.gaps} for i, t in market.tapes.items()}}
            msg["moves"] = [m for m in market.moves if m["n"] > n_moves]
            if msg["moves"]:
                n_moves = msg["moves"][-1]["n"]
            msg["flow"] = [t for t in market.flow if t["n"] > n_flow][-80:]
            if msg["flow"]:
                n_flow = msg["flow"][-1]["n"]
            rows = live_rows()
            msg["live"] = {i: r for i, r in rows.items() if told.get(i) != r}
            msg["gone"] = [i for i in told if i not in rows]
            told = rows
            msg["count"] = market.count + perps.hyper.count + _feed_count
            if stock:
                msg["twin"] = twin
            if msg["whales"]:
                n_whales = msg["whales"][-1]["n"]
            if book:
                msg["book"] = book.view()
                msg["trades"] = [t for t in tape.recent if t["n"] > n_trades]
                if msg["trades"]:
                    n_trades = msg["trades"][-1]["n"]
            elif coin:
                msg["book"] = {"error": {"reason": "cannot reach the exchange", "at": now_ms()}}
            await ws.send_json(msg)
            await asyncio.sleep(0.5)

    async def wait_for_close():
        while True:
            await ws.receive_text()

    tasks = [asyncio.create_task(send()), asyncio.create_task(wait_for_close())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if not isinstance(t.exception(), (WebSocketDisconnect, type(None))):
                log.info("market connection ended: %r", t.exception())
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if book:
            market.close_book(book)
            tape.viewers -= 1


@app.get("/")
async def index():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})


class FreshFiles(StaticFiles):
    """The browser must ask whether a file changed, so an update is never half old and half new."""

    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r


app.mount("/static", FreshFiles(directory=ROOT / "static"))
app.mount("/lib/perspective", StaticFiles(directory=ROOT / "node_modules/@perspective-dev"))
app.mount("/lib/charts", StaticFiles(directory=ROOT / "node_modules/lightweight-charts/dist"))

def wifi_address() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # sends nothing: only asks Windows which address it would use
        return s.getsockname()[0]


def open_when_ready(url: str):
    for _ in range(120):
        try:
            urllib.request.urlopen(url, timeout=2).close()
            webbrowser.open(url)
            return
        except OSError:
            time.sleep(0.5)


def protect(key: str | None = None):
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)
    app.add_middleware(PhoneKey, key=key)


def main():
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    url, host, key = f"http://localhost:{PORT}", "127.0.0.1", None
    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", PORT)) == 0:
            print(f"Something is already running on port {PORT}. If it is the terminal, open {url}")
            if "--open" in sys.argv:
                webbrowser.open(url)
            return
    print(f"\n  MARKET TERMINAL   {url}\n  Paper trading only. Close this window to stop.\n")
    if "--phone" in sys.argv:
        key, host, address = secrets.token_urlsafe(12), "0.0.0.0", wifi_address()
        allowed_hosts.append(address)
        print(f"  ON YOUR PHONE, on the same Wi-Fi, open:\n  http://{address}:{PORT}/?key={key}\n  Anyone with this link on your Wi-Fi can use the terminal until you close this window.\n")
    protect(key)
    if "--open" in sys.argv:
        threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
    uvicorn.run(app, host=host, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
