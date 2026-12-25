"""A harder test: settings for each year are chosen from EARLIER years only, on several coins, and compared with holding and with luck."""
import numpy as np

import backtest

GRID = {
    "sma": [[10, 30], [20, 50], [20, 100], [50, 100], [50, 200]],
    "trend": [[50], [100], [150], [200]],
    "rsi": [[14, 30, 55], [14, 30, 70], [7, 30, 70], [14, 40, 70]],
    "breakout": [[20, 10], [50, 25], [55, 20], [100, 50]],
}
DAY = 86_400_000
FIRST_YEAR = 2019
SHUFFLES = 500


def growth(pos, ret, cost):
    """Growth per day. pos[i] is what is owned from the open of day i, decided at the close before."""
    change = np.abs(np.diff(pos, prepend=0))
    return np.where(pos > 0, ret, 1.0) * (1 - cost) ** change


def year_slices(days):
    years = days.astype("datetime64[Y]").astype(int) + 1970
    edges = [0, *(np.flatnonzero(np.diff(years)) + 1), len(days)]
    return [(int(years[a]), int(a), int(b)) for a, b in zip(edges, edges[1:])]


def combine(parts, slices):
    """Every coin gets an equal share at the start of each year. parts: list of (first day index, growth per day)."""
    total, curve = 1.0, np.ones(slices[-1][2])
    by_year = {}
    for y, a, b in slices:
        lines = [np.cumprod(g[a - first: b - first]) for first, g in parts if first <= a]
        if not lines:
            continue
        line = np.mean(lines, axis=0)
        curve[a:b] = total * line
        total *= float(line[-1])
        by_year[y] = float(line[-1] - 1) * 100
    top = np.maximum.accumulate(np.maximum(curve, 1.0))
    return {"return": (total - 1) * 100, "drop": float((curve / top - 1).min() * 100), "years": by_year, "curve": curve}


def run(data: dict, fee: float, slip: float) -> dict:
    """data: coin -> finished daily candles."""
    cost = 1 - (1 - fee) * (1 - slip)
    coins = {}
    for id_, rows in data.items():
        ts = np.array([r[0] for r in rows])
        if len(rows) < 500 or (np.diff(ts) != DAY).any():
            continue
        o, c = np.array([r[1] for r in rows]), np.array([r[4] for r in rows])
        coins[id_] = {"rows": rows, "day": ts.astype("datetime64[ms]").astype("datetime64[D]"), "ret": np.append(o[1:], c[-1]) / o}
    if len(coins) < 2:
        raise ValueError("At least two coins with 500 days of history are needed")
    last = min(c["day"][-1] for c in coins.values())
    days = np.arange(np.datetime64(f"{FIRST_YEAR}-01-01"), last + 1)
    slices = year_slices(days)
    final = slices[-1][0]
    for c in coins.values():
        c["pos"] = {}
        for rule, grid in GRID.items():
            for p in grid:
                want, warm = backtest.wanted(c["rows"], rule, p)
                pos = np.array([0, *want[:-1]], float)
                pos[: warm + 1] = 0
                c["pos"][rule, tuple(p)] = pos, warm + 1

    def at(c, d):
        return int((d - c["day"][0]).astype(int))

    # a coin joins at the first new year by which it has a full year of history
    joined = {}
    for id_, c in coins.items():
        y = next((y for y in range(FIRST_YEAR, final + 1) if at(c, np.datetime64(f"{y}-01-01")) >= 365), None)
        if y:
            joined[id_] = y
    def line(positions):
        return [(int((np.datetime64(f"{joined[i]}-01-01") - days[0]).astype(int)), growth(p, coins[i]["oos"], cost)) for i, p in positions.items()]

    for id_ in joined:
        c = coins[id_]
        c["oos"] = c["ret"][at(c, np.datetime64(f"{joined[id_]}-01-01")): at(c, last) + 1]
    hold = combine(line({i: np.ones(len(coins[i]["oos"])) for i in joined}), slices)
    out, rng = [], np.random.default_rng(7)
    for rule, grid in GRID.items():
        chosen, picks = {i: [] for i in joined}, {}
        for y in range(FIRST_YEAR, final + 1):
            start, stop = np.datetime64(f"{y}-01-01"), min(np.datetime64(f"{y + 1}-01-01"), last + 1)
            live = [i for i in joined if joined[i] <= y]
            if not live:
                continue
            scores = []
            for p in grid:
                each = []
                for i in live:
                    c = coins[i]
                    pos, _ = c["pos"][rule, tuple(p)]
                    cut = at(c, start)
                    # the return of the day before is only complete at this year's first open, which is when we trade
                    each.append(np.log(growth(pos[:cut], c["ret"][:cut], cost)).sum())
                scores.append(np.median(each))
            best = grid[int(np.argmax(scores))]
            picks[y] = best
            for i in live:
                c = coins[i]
                chosen[i].append(c["pos"][rule, tuple(best)][0][at(c, start): at(c, stop - 1) + 1])
        pos = {i: np.concatenate(v) for i, v in chosen.items()}
        res = combine(line(pos), slices)
        lucky = []
        for k in rng.integers(30, len(days) - 30, SHUFFLES):
            lucky.append(combine(line({i: np.roll(p, k % len(p)) for i, p in pos.items()}), slices)["return"])
        single = []
        for i, p in pos.items():
            g, h = growth(p, coins[i]["oos"], cost).prod(), growth(np.ones(len(p)), coins[i]["oos"], cost).prod()
            single.append({"id": i, "return": float(g - 1) * 100, "hold": float(h - 1) * 100, "since": joined[i]})
        out.append({"rule": rule, "name": backtest.RULES[rule][0], "return": res["return"], "drop": res["drop"], "years": res["years"],
                    "beat_years": int(sum(res["years"][y] > hold["years"][y] for y in res["years"])), "luck": float(np.mean(np.array(lucky) < res["return"]) * 100),
                    "coins": single, "beat_coins": int(sum(s["return"] > s["hold"] for s in single)), "picks": picks,
                    "next": grid[int(np.argmax([np.median([np.log(growth(c["pos"][rule, tuple(p)][0], c["ret"], cost)).sum() for i, c in coins.items() if i in joined]) for p in grid]))],
                    "time_in": float(np.mean(np.concatenate(list(pos.values()))) * 100), "curve": res["curve"][::7].tolist()})
    return {"rules": out, "hold": {"return": hold["return"], "drop": hold["drop"], "years": hold["years"], "curve": hold["curve"][::7].tolist()},
            "days": [int(d.astype("datetime64[ms]").astype("int64")) for d in days[::7]], "from": str(days[0]), "to": str(days[-1]), "coins": len(joined), "cost": cost * 100}
