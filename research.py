"""Heatmap, movers, news (Yahoo Finance) and DeFi totals (DefiLlama). Read only."""
import asyncio
import logging
import re
import time
from datetime import datetime

import aiohttp
import yfinance as yf
from yfinance import EquityQuery as Q

LLAMA = "https://api.llama.fi"
NOT_COINS = {"USDC", "FDUSD", "TUSD", "DAI", "USDE", "USD1", "USDP", "BUSD", "EUR", "EURI", "AEUR", "XUSD", "BFUSD", "RLUSD", "PYUSD", "USDS", "U"}


def _stock_row(q):
    return {"id": f"yahoo:{q['symbol']}", "symbol": q["symbol"], "name": q.get("shortName") or q["symbol"],
            "last": q.get("regularMarketPrice"), "pct": q.get("regularMarketChangePercent"), "size": q.get("marketCap"),
            "volume": q.get("regularMarketVolume"), "currency": q.get("currency") or "USD", "time": (q.get("regularMarketTime") or 0) * 1000 or None}


def big_stocks() -> list:
    query = Q("and", [Q("eq", ["region", "us"]), Q("is-in", ["exchange", "NMS", "NYQ"]), Q("gt", ["intradaymarketcap", 5e10])])
    rows, seen = [], set()
    for q in yf.screen(query, sortField="intradaymarketcap", sortAsc=False, size=70)["quotes"]:
        name = " ".join((q.get("shortName") or q["symbol"]).lower().split()[:3])
        if name in seen or not q.get("marketCap") or q.get("regularMarketChangePercent") is None:
            continue  # a second share class of the same company would count it twice
        seen.add(name)
        rows.append(_stock_row(q))
    return rows[:50]


def stock_movers() -> dict:
    pick = lambda k: [_stock_row(q) for q in yf.screen(k, count=20)["quotes"] if q.get("regularMarketChangePercent") is not None]
    return {"up": pick("day_gainers"), "down": pick("day_losers"), "rule": "Yahoo's daily gainers and losers lists, US stocks"}


async def coins(ex) -> list:
    out = []
    for sym, t in (await ex.fetch_tickers()).items():
        m = ex.markets.get(sym)
        if not m or not m.get("spot") or m["quote"] != "USDT" or m["base"] in NOT_COINS or m.get("active") is False:
            continue
        if not t["quoteVolume"] or t["percentage"] is None or not t["last"]:
            continue
        out.append({"id": f"{ex.id}:{sym}", "symbol": m["base"], "name": m["base"], "last": t["last"], "pct": t["percentage"],
                    "size": t["quoteVolume"], "volume": t["quoteVolume"], "currency": "USDT", "time": t["timestamp"]})
    return sorted(out, key=lambda r: -r["size"])


def coin_movers(rows: list) -> dict:
    liquid = sorted((r for r in rows if r["size"] >= 5e6), key=lambda r: -r["pct"])
    return {"up": [r for r in liquid[:20] if r["pct"] > 0], "down": [r for r in liquid[::-1][:20] if r["pct"] < 0],
            "rule": "Coins on Binance with at least $5M traded in 24 hours"}


def news(symbol: str) -> list:
    out = []
    for n in yf.Ticker(symbol).news or []:
        c = n.get("content") or {}
        url = ((c.get("canonicalUrl") or {}).get("url") or (c.get("clickThroughUrl") or {}).get("url") or "")
        if not c.get("title") or not re.match(r"https?://", url):
            continue
        try:
            at = int(datetime.fromisoformat(c["pubDate"].replace("Z", "+00:00")).timestamp() * 1000)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        out.append({"title": c["title"], "publisher": (c.get("provider") or {}).get("displayName") or "Unknown", "url": url, "time": at})
    return sorted(out, key=lambda r: -r["time"])


async def llama(paths: list[str]) -> list:
    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver(), limit=6)
    async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=25), raise_for_status=True) as s:
        async def one(p):
            async with s.get(LLAMA + p) as r:
                return await r.json()
        return await asyncio.gather(*(one(p) for p in paths))


def _year(series: list) -> dict:
    rows = [[int(r["date"]), float(r["tvl"])] for r in series]
    cut = time.time() - 366 * 86400
    rows = [r for r in rows if r[0] >= cut]
    if not rows:
        return {"rows": [], "now": None, "year": None}
    full = rows[0][0] < time.time() - 355 * 86400  # younger chains have no value from a year ago
    return {"rows": rows, "now": rows[-1][1], "year": (rows[-1][1] / rows[0][1] - 1) * 100 if full and rows[0][1] else None,
            "month": (rows[-1][1] / rows[-31][1] - 1) * 100 if len(rows) > 31 and rows[-31][1] else None}


async def defi_overview() -> dict:
    total, chains, protocols = await llama(["/v2/historicalChainTvl", "/v2/chains", "/protocols"])
    top = sorted((c for c in chains if c.get("tvl")), key=lambda c: -c["tvl"])[:12]
    history = await llama([f"/v2/historicalChainTvl/{c['name'].replace(' ', '%20')}" for c in top])
    table = []
    for c, h in zip(top, history):
        y = _year(h)
        table.append({"name": c["name"], "tvl": c["tvl"], "month": y.get("month"), "year": y["year"]})
    keep = [p for p in protocols if p.get("tvl") and p.get("category") not in ("CEX", "Chain")]
    keep.sort(key=lambda p: -p["tvl"])
    return {"total": _year(total), "names": sorted(c["name"] for c in chains if (c.get("tvl") or 0) > 1e6), "chains": table,
            "protocols": [{"name": p["name"], "category": p.get("category"), "tvl": p["tvl"], "day": p.get("change_1d"),
                           "week": p.get("change_7d"), "slug": p.get("slug")} for p in keep[:20]]}


async def defi_chain(name: str) -> dict:
    return _year((await llama([f"/v2/historicalChainTvl/{name.replace(' ', '%20')}"]))[0])


NEWSROOMS = {"reuters.com": "REUTERS", "cnbc.com": "CNBC", "marketwatch.com": "MARKETWATCH", "wsj.com": "WSJ", "apnews.com": "AP",
             "techcrunch.com": "TECHCRUNCH", "businessinsider.com": "INSIDER", "axios.com": "AXIOS"}
MARKET_TOPICS = {
    "markets": "stock stocks share shares equities index indexes nasdaq dow s&p rally selloff investor investors trader traders",
    "economy": "economy economic recession inflation cpi gdp payrolls unemployment tariff tariffs trade rate rates fed ecb opec treasury treasuries yield yields bond bonds dollar currency",
    "companies": "earnings profit revenue guidance ipo merger acquisition buyback dividend layoffs billion trillion bank banks chip chips semiconductor semiconductors ai",
    "things": "oil crude gas gold silver copper bitcoin ether crypto stablecoin",
    "names": "nvidia apple microsoft amazon alphabet google meta tesla palantir coinbase spacex anthropic openai china",
}
MARKET_WORDS = re.compile(r"(?<!\w)(" + "|".join(sorted((re.escape(w) for t in MARKET_TOPICS.values() for w in t.split()), key=len, reverse=True)) + r")(?!\w)", re.I)


async def headlines() -> list:
    """Newest articles from the newsrooms' own public accounts. One silent newsroom does not stop the others."""
    connector = aiohttp.TCPConnector(resolver=aiohttp.ThreadedResolver(), limit=8)
    async with aiohttp.ClientSession(connector=connector, timeout=aiohttp.ClientTimeout(total=12), raise_for_status=True) as s:
        async def one(actor):
            async with s.get("https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed", params={"actor": actor, "limit": 30, "filter": "posts_no_replies"}) as r:
                return (await r.json())["feed"]
        feeds = await asyncio.gather(*(one(a) for a in NEWSROOMS), return_exceptions=True)
    if all(isinstance(f, BaseException) for f in feeds):
        raise feeds[0]
    out, seen, now = [], set(), time.time() * 1000
    for name, feed in zip(NEWSROOMS.values(), feeds):
        if isinstance(feed, BaseException):
            logging.getLogger("terminal").warning("headlines %s: %r", name, feed)
            continue
        for item in feed:
            link = (item["post"].get("embed") or {}).get("external") or {}
            title, url = (link.get("title") or "").strip(), link.get("uri") or ""
            if item.get("reason") or not title or not re.match(r"https?://", url) or title in seen:
                continue
            try:
                at = int(datetime.fromisoformat(item["post"]["record"]["createdAt"].replace("Z", "+00:00")).timestamp() * 1000)
            except (KeyError, TypeError, ValueError):
                continue
            if at <= now + 60_000:
                seen.add(title)
                out.append({"title": title, "publisher": name, "url": url, "time": at, "market": bool(MARKET_WORDS.search(title))})
    return sorted(out, key=lambda r: -r["time"])[:120]
