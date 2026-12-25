"""Stock, index and futures data from Yahoo Finance through yfinance. Read only."""
from datetime import datetime, timezone

import yfinance as yf
from yfinance.data import YfData

yf.config.debug.hide_exceptions = False  # a failure must reach the page, never an empty chart
QUOTE_URL = "https://query1.finance.yahoo.com/v7/finance/quote"
ALIASES = {"GOLD": "GC=F", "SILVER": "SI=F", "OIL": "CL=F", "WTI": "CL=F", "BRENT": "BZ=F",
           "SPX": "^GSPC", "NASDAQ": "^IXIC", "DOW": "^DJI", "VIX": "^VIX", "FTSE": "^FTSE", "NIKKEI": "^N225", "NDX": "^NDX", "KOSPI": "^KS200",
           "NATGAS": "NG=F", "COPPER": "HG=F", "PLATINUM": "PL=F", "EUR": "EURUSD=X", "XAU": "GC=F", "XAG": "SI=F"}
NAMES = {"BITCOIN": "BTC", "ETHEREUM": "ETH", "NVIDIA": "NVDA", "TESLA": "TSLA", "APPLE": "AAPL", "MICROSOFT": "MSFT", "AMAZON": "AMZN", "GOOGLE": "GOOGL", "PALANTIR": "PLTR"}
# candle size -> (yahoo size, how far back at first, how far back when updating)
RANGES = {"1m": ("1m", "5d", "1d"), "5m": ("5m", "1mo", "1d"), "15m": ("15m", "1mo", "1d"),
          "1h": ("1h", "6mo", "1d"), "4h": ("4h", "1y", "5d"), "1d": ("1d", "5y", "5d"), "1w": ("1wk", "10y", "1mo")}
TABS = {"EQUITY": "stocks", "ETF": "stocks", "MUTUALFUND": "stocks"}


def quotes(symbols: list[str]) -> dict:
    raw = YfData().get_raw_json(QUOTE_URL, params={"symbols": ",".join(symbols), "formatted": "false"}, timeout=10)
    out = {}
    for q in raw["quoteResponse"]["result"]:
        if q.get("regularMarketPrice") is None:
            continue
        ms = q.get("regularMarketTime")
        is_open = q.get("marketState") == "REGULAR"  # after hours Yahoo leaves stale, even crossed, bids and asks
        out[q["symbol"]] = {
            "last": q["regularMarketPrice"], "change": q.get("regularMarketChange"),
            "pct": q.get("regularMarketChangePercent"), "prev": q.get("regularMarketPreviousClose"),
            "high": q.get("regularMarketDayHigh"), "low": q.get("regularMarketDayLow"),
            "bid": is_open and q.get("bid") or None, "ask": is_open and q.get("ask") or None, "volume": q.get("regularMarketVolume") or None,
            "time": ms * 1000 if ms else None, "tick": 10 ** -(q.get("priceHint") or 2),
            "currency": q.get("currency") or "", "state": q.get("marketState"),
            "delay": q.get("exchangeDataDelayedBy") or 0, "source": "Yahoo Finance",
            "name": q.get("shortName") or q["symbol"], "tab": TABS.get(q.get("quoteType"), "indices")}
    return out


def candles(symbol: str, tf: str, full: bool) -> list:
    size, first, update = RANGES[tf]
    df = yf.Ticker(symbol).history(period=first if full else update, interval=size, auto_adjust=False, timeout=10)
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    rows = []
    for t, o, h, l, c, v in zip(df.index, df.Open, df.High, df.Low, df.Close, df.Volume):
        if tf in ("1d", "1w"):  # keep the exchange's own calendar date
            t = datetime(t.year, t.month, t.day, tzinfo=timezone.utc)
        rows.append([int(t.timestamp() * 1000), float(o), float(h), float(l), float(c), float(v)])
    return rows if full else rows[-3:]


def last_session(symbol: str) -> tuple[list, int]:
    """Small candles of the most recent trading day, and their size in minutes.
    Yahoo's intraday volume is often wrong, so it is used only if it adds up to the official daily volume."""
    official = quotes([symbol]).get(symbol, {}).get("volume")
    for minutes in (1, 5):
        df = yf.Ticker(symbol).history(period="5d", interval=f"{minutes}m", auto_adjust=False, timeout=10).dropna(subset=["Close"])
        if not len(df) or not official:
            break
        df = df[df.index.date == df.index[-1].date()]
        if abs(df.Volume.sum() / official - 1) <= 0.10:
            return [[int(t.timestamp() * 1000), float(o), float(h), float(l), float(c), float(v)]
                    for t, o, h, l, c, v in zip(df.index, df.Open, df.High, df.Low, df.Close, df.Volume)], minutes
    return [], 0


def daily_adjusted(symbol: str) -> list:
    """All finished daily candles, adjusted for splits and dividends so that holding is treated fairly."""
    df = yf.Ticker(symbol).history(period="max", interval="1d", auto_adjust=True, timeout=20).dropna(subset=["Open", "Close"])
    df = df[(df.Open > 0) & (df.Close > 0)]
    q = quotes([symbol]).get(symbol)
    if len(df) and q and q["state"] == "REGULAR" and q["time"]:
        if df.index[-1].date() == datetime.fromtimestamp(q["time"] / 1000, df.index.tz).date():
            df = df.iloc[:-1]  # today is not finished
    return [[int(datetime(t.year, t.month, t.day, tzinfo=timezone.utc).timestamp() * 1000), float(o), float(h), float(l), float(c), float(v)]
            for t, o, h, l, c, v in zip(df.index, df.Open, df.High, df.Low, df.Close, df.Volume)]
