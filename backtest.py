"""Paper test of a simple rule against just holding, with costs. Pure calculation, no orders."""
RULES = {
    "sma": ("Averages cross", [("Fast days", 20, 2, 200), ("Slow days", 50, 3, 400)]),
    "trend": ("Price above average", [("Average days", 200, 5, 400)]),
    "rsi": ("Buy weak, sell strong (RSI)", [("RSI days", 14, 2, 100), ("Buy below", 30, 1, 99), ("Sell above", 55, 1, 99)]),
    "breakout": ("Breakout", [("Buy at high of days", 50, 2, 400), ("Sell at low of days", 25, 2, 400)]),
}


def sma(x, n):
    out, total = [None] * len(x), 0.0
    for i, v in enumerate(x):
        total += v - (x[i - n] if i >= n else 0)
        if i >= n - 1:
            out[i] = total / n
    return out


def rsi(x, n):
    out, up, down = [None] * len(x), 0.0, 0.0
    for i in range(1, len(x)):
        d = x[i] - x[i - 1]
        if i <= n:
            up, down = up + max(d, 0) / n, down + max(-d, 0) / n
        else:
            up, down = (up * (n - 1) + max(d, 0)) / n, (down * (n - 1) + max(-d, 0)) / n
        if i >= n:
            out[i] = 100.0 if down == 0 else 100 - 100 / (1 + up / down)
    return out


def wanted(rows, rule, p) -> tuple[list, int]:
    """Position wanted after each candle has closed (1 = own it), and the first candle where the rule can speak."""
    close = [r[4] for r in rows]
    if rule == "sma":
        f, s = sma(close, p[0]), sma(close, p[1])
        return [int(a > b) if b is not None and a is not None else 0 for a, b in zip(f, s)], max(p[0], p[1]) - 1
    if rule == "trend":
        s = sma(close, p[0])
        return [int(c > b) if b is not None else 0 for c, b in zip(close, s)], p[0] - 1
    pos, out = 0, []
    if rule == "rsi":
        for v in rsi(close, p[0]):
            pos = pos if v is None else 1 if v < p[1] else 0 if v > p[2] else pos
            out.append(pos)
        return out, p[0]
    for i, c in enumerate(close):  # breakout: compare with earlier candles only
        if i >= p[0] and c > max(r[2] for r in rows[i - p[0]:i]):
            pos = 1
        elif i >= p[1] and c < min(r[3] for r in rows[i - p[1]:i]):
            pos = 0
        out.append(pos)
    return out, max(p[0], p[1])


def simulate(rows, want, start, fee, slip) -> dict:
    """Decide on a close, trade at the NEXT open. Costs are taken on every buy and sell, and all is sold at the end."""
    cash, units, paid, trades, held = 1.0, 0.0, 0.0, [], 0
    curve = []
    for i in range(start, len(rows)):
        o, c = rows[i][1], rows[i][4]
        if want[i - 1] and not units:
            paid = cash
            units, cash = cash * (1 - fee) / (o * (1 + slip)), 0.0
        elif not want[i - 1] and units:
            cash, units = units * o * (1 - slip) * (1 - fee), 0.0
            trades.append(cash / paid - 1)
        held += bool(units)
        curve.append([rows[i][0], cash + units * c])
    if units:
        cash = units * rows[-1][4] * (1 - slip) * (1 - fee)
        trades.append(cash / paid - 1)
        curve[-1][1] = cash
    peak, worst = 1.0, 0.0
    for _, v in curve:
        peak = max(peak, v)
        worst = min(worst, v / peak - 1)
    years = max((rows[-1][0] - rows[start][0]) / 31_557_600_000, 1e-9)
    end, half = curve[-1][1], curve[len(curve) // 2][1]
    return {"return": (end - 1) * 100, "yearly": (end ** (1 / years) - 1) * 100 if end > 0 and years >= 1 else None, "drop": worst * 100,
            "trades": len(trades), "wins": sum(t > 0 for t in trades) / len(trades) * 100 if trades else None,
            "time_in": held / len(curve) * 100, "first_half": (half - 1) * 100, "second_half": (end / half - 1) * 100, "curve": curve}


def run(rows, rule, params, fee, slip, years=None) -> dict:
    """fee and slip are fractions per trade side."""
    want, warm = wanted(rows, rule, params)
    start = warm + 1
    if years:
        cut = rows[-1][0] - years * 31_557_600_000
        start = max(start, next((i for i, r in enumerate(rows) if r[0] >= cut), start))
    if len(rows) - start < 30:
        raise ValueError(f"Not enough history: this rule needs {warm} candles first and only {len(rows)} exist")
    mine = simulate(rows, want, start, fee, slip)
    hold = simulate(rows, [1] * len(rows), start, fee, slip)
    free = simulate(rows, want, start, 0, 0)
    near = []
    for k in (0.8, 0.9, 1.1, 1.2):  # a rule that only works with one exact setting is luck
        q = [max(2, round(p * k)) for p in params] if rule != "rsi" else [max(2, round(params[0] * k)), *params[1:]]
        w, warm2 = wanted(rows, rule, q)
        if warm2 + 1 <= start and q != params:
            near.append(simulate(rows, w, start, fee, slip)["return"])
    return {"mine": mine, "hold": hold, "cost": free["return"] - mine["return"], "near": [min(near), max(near)] if near else None,
            "from": rows[start][0], "to": rows[-1][0], "candles": len(rows) - start}
