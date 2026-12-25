"""Three analysts who may only use numbers from the terminal: one for, one against, one on risk.

Without an AI account the desk works by fixed rules. With Claude Code signed in on this computer it can also be
written by AI, and every number the AI writes is checked against the fact sheet before it is shown."""
import asyncio
import json
import re
import shutil
import tempfile

import backtest

AI_SECONDS = 150


class AIProblem(Exception):
    """A message from Claude Code that is worth showing as it is."""


def fact(key, label, value, text, source, time, side=None, why=""):
    return {"key": key, "label": label, "value": value, "text": text, "source": source, "time": time, "side": side, "why": why}


def pct(x):
    return f"{x:+.1f}%"


def money(x):
    for size, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(x) >= size:
            return f"{x / size:.2f}{unit}"
    return f"{x:.4g}" if abs(x) < 1 else f"{x:.2f}"


def from_quote(q):
    if not q or q.get("missing"):
        return []
    out = [fact("price", "Last price", q["last"], f"{q['last']:,.10g} {q['currency']}", q["source"], q["time"])]
    if q.get("pct") is not None:
        out.append(fact("change", "Latest change", q["pct"], pct(q["pct"]), q["source"], q["time"], "for" if q["pct"] > 0 else "against",
                        "The latest move is up" if q["pct"] > 0 else "The latest move is down"))
    return out


def from_history(rows, source, at):  # at: date of the last finished candle
    """Trend, momentum and swings, all from finished daily candles."""
    close = [r[4] for r in rows]
    out, last = [], close[-1] if close else None
    for days in (50, 200):
        avg = backtest.sma(close, days)[-1] if len(close) >= days else None
        if avg:
            gap = (last / avg - 1) * 100
            out.append(fact(f"avg{days}", f"Close against its {days}-day average", gap, pct(gap), source, at, "for" if gap > 0 else "against",
                            f"The last daily close is {'above' if gap > 0 else 'below'} its {days}-day average"))
    if len(close) > 15:
        r = backtest.rsi(close, 14)[-1]
        side = "risk" if r > 70 or r < 30 else "for" if r >= 50 else "against"
        why = ("The 14-day RSI is above 70, a level where rallies often pause" if r > 70 else "The 14-day RSI is below 30, a sign of heavy selling" if r < 30
               else "Recent gains outweigh recent losses (14-day RSI)" if r >= 50 else "Recent losses outweigh recent gains (14-day RSI)")
        out.append(fact("rsi", "14-day RSI", r, f"{r:.0f}", source, at, side, why))
    year = [r for r in rows if r[0] >= rows[-1][0] - 366 * 86_400_000] if rows else []
    if len(year) > 200:
        change = (last / year[0][4] - 1) * 100
        out.append(fact("year", "Change over one year", change, pct(change), source, at, "for" if change > 0 else "against", "The price is higher than a year ago" if change > 0 else "The price is lower than a year ago"))
        top = max(r[2] for r in year)
        off = (last / top - 1) * 100
        out.append(fact("off_high", "Distance from the one-year high", off, pct(off), source, at, "for" if off > -5 else "risk", "The price is close to its one-year high" if off > -5 else "This is how far the price has fallen from its one-year high"))
        peak, worst = 0, 0
        for c in (r[4] for r in year):
            peak = max(peak, c)
            worst = min(worst, c / peak - 1)
        out.append(fact("drop", "Worst fall in the past year", worst * 100, pct(worst * 100), source, at, "risk", "A holder over the past year sat through a fall of this size"))
        moves = [b[4] / a[4] - 1 for a, b in zip(year, year[1:])]
        mean = sum(moves) / len(moves)
        dev = (sum((m - mean) ** 2 for m in moves) / len(moves)) ** 0.5 * 100
        out.append(fact("swing", "Typical daily move", dev, f"{dev:.1f}%", source, at, "risk", "This is the size of a normal daily move over the past year, up or down"))
    return out


def from_results(r):
    out = []
    for row in (r or {}).get("table", []):
        p = row["quarter"] or row["year"]
        if row["name"] in ("Revenue", "Operating profit", "Net profit") and p and p["pct"] is not None:
            span = "latest quarter" if row["quarter"] else "latest year"
            up = p["pct"] > 0
            out.append(fact(row["name"].lower().replace(" ", "_"), f"{row['name']}, {span}, against a year earlier", p["pct"], pct(p["pct"]), f"SEC {p['form']}, period to {p['end']}",
                            p["filed"], "for" if up else "against", f"{row['name']} {'grew' if up else 'shrank'} against the same period a year earlier"))
    return out


def from_flow(book, whales, id_, now):
    out = []
    band = ((book or {}).get("bands") or {}).get("0.1")
    if band and band["buy"] + band["sell"]:
        share = band["buy"] / (band["buy"] + band["sell"]) * 100
        side = "for" if share > 55 else "against" if share < 45 else "risk"
        out.append(fact("book", "Buyers' share of the order book within 0.1%", share, f"{share:.0f}%", book_source(id_), book["received"], side,
                        "More money is waiting to buy than to sell near the price" if share > 55 else "More money is waiting to sell than to buy near the price" if share < 45 else "Buyers and sellers near the price are balanced, so the book gives no lead"))
    mine = [w for w in whales if w["id"] == id_ and w["value"] >= 10_000 and now - w["time"] < 3_600_000]
    if len(mine) >= 5:
        buy, sell = (sum(w["value"] for w in mine if w["side"] == s) for s in ("buy", "sell"))
        share = buy / (buy + sell) * 100
        out.append(fact("whales", "Buying share of recent trades over 10K dollars", share, f"{share:.0f}%", book_source(id_), mine[-1]["time"], "for" if share > 55 else "against" if share < 45 else "risk",
                        "Large trades lean towards buying" if share > 55 else "Large trades lean towards selling" if share < 45 else "Large trades are split evenly between buying and selling"))
    return out


def book_source(id_):
    return {"binance": "Binance", "okx": "OKX", "bybit": "Bybit"}.get(id_.split(":")[0], id_)


def by_rules(facts):
    return {side: [{"text": f"{f['why']}: {f['text']}.", "facts": [f["key"]]} for f in facts if f["side"] == side] for side in ("for", "against", "risk")}


# ---------- AI version
async def claude_ready() -> dict:
    exe = shutil.which("claude")
    if not exe:
        return {"ready": False, "why": "Claude Code is not installed on this computer"}
    try:
        p = await asyncio.create_subprocess_exec(exe, "auth", "status", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, stdin=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(p.communicate(), 20)
        ok = bool(json.loads(out).get("loggedIn"))
    except Exception:
        return {"ready": False, "why": "Could not check whether Claude Code is signed in"}
    return {"ready": ok, "why": "" if ok else "Claude Code is installed but not signed in on this computer"}


PROMPT = """You are a desk of three market analysts looking at {name}. Use ONLY the facts below.
- "for" argues the bullish case, "against" argues the bearish case and answers the first, "risk" says what could go wrong for either.
- Each analyst writes 2 to 4 short points in plain English. Every point must quote at least one number copied exactly from a fact and list that fact's key.
- Never write any number that is not in the facts. Do not calculate new numbers. Do not tell the reader to buy, sell or hold.
Reply with JSON only: {{"for":[{{"text":"...","facts":["key"]}}],"against":[...],"risk":[...]}}

FACTS
{facts}
"""


def check(reply: dict, facts: list) -> tuple[dict, int]:
    """Keep only points whose numbers all appear in the facts they cite."""
    known = {f["key"]: f for f in facts}
    number = re.compile(r"\d[\d,]*(?:\.\d+)?")
    clean = lambda s: {n.replace(",", "") for n in number.findall(s)}
    kept, dropped = {}, 0
    for side in ("for", "against", "risk"):
        kept[side] = []
        points = reply.get(side)
        for p in points if isinstance(points, list) else []:
            text, keys = (str(p.get("text", ""))[:500], p.get("facts")) if isinstance(p, dict) else ("", None)
            cited = [known[k] for k in keys if isinstance(k, str) and k in known] if isinstance(keys, list) else []
            values = set().union(*(clean(f["text"]) for f in cited)) if cited else set()
            allowed = values | (set().union(*(clean(f["label"]) for f in cited)) if cited else set())
            used = clean(text)
            if cited and used & values and used <= allowed:
                kept[side].append({"text": text, "facts": [f["key"] for f in cited]})
            else:
                dropped += 1
    return kept, dropped


async def by_ai(name: str, facts: list) -> dict:
    exe = shutil.which("claude")
    sheet = "\n".join(f"- key={f['key']} | {f['label']}: {f['text']} | {f['source']}" for f in facts)
    with tempfile.TemporaryDirectory() as empty:  # no project files, no tools, no saved chat
        p = await asyncio.create_subprocess_exec(
            exe, "-p", "--output-format", "json", "--model", "sonnet", "--tools", "", "--strict-mcp-config", "--no-session-persistence",
            cwd=empty, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, _ = await asyncio.wait_for(p.communicate(PROMPT.format(name=name, facts=sheet).encode()), AI_SECONDS)
        except (TimeoutError, asyncio.CancelledError):
            p.kill()
            raise
    answer = json.loads(out)
    text = answer.get("result") or ""
    if answer.get("is_error") or not text:
        raise AIProblem(f"Claude Code says: {' '.join(text.split())[:200] or 'no answer'}")
    kept, dropped = check(json.loads(text[text.index("{"):text.rindex("}") + 1]), facts)
    return {"points": kept, "dropped": dropped}
