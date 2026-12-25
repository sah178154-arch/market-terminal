"""The paper bot: a tested rule on live prices with pretend money. It refuses to run in real mode or when any key is present."""
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

import talib.abstract as ta
from freqtrade.exceptions import OperationalException
from freqtrade.persistence import Trade

sys.path.insert(0, str(Path(__file__).parent))
from RuleCheck import JOB, RuleCheck  # noqa: E402

log = logging.getLogger("paperbot")
WORK = Path(JOB["work"])


def read(name, default):
    try:
        return json.loads((WORK / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write(name, data):
    tmp = WORK / (name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    for _ in range(20):  # Windows refuses to replace a file while someone is reading it
        try:
            return tmp.replace(WORK / name)
        except PermissionError:
            time.sleep(0.05)


def end_with_terminal():
    """The terminal holds the other end of this pipe. When the terminal closes, for any reason, so does the bot."""
    sys.stdin.buffer.read()
    os._exit(0)


class PaperBot(RuleCheck):
    order_types = {"entry": "market", "exit": "market", "stoploss": "market", "stoploss_on_exchange": False}
    allowed = False       # may it buy right now?
    reason = "Starting"
    sell_all = None

    def bot_start(self, **kwargs):
        ex = self.config["exchange"]
        if not self.config["dry_run"] or any(ex.get(k) for k in ("key", "secret", "password", "uid", "apiKey", "privateKey", "walletAddress")):
            raise OperationalException("This bot only works with pretend money and without keys")
        threading.Thread(target=end_with_terminal, daemon=True).start()

    def populate_indicators(self, df, metadata):
        df = super().populate_indicators(df, metadata)
        if JOB["rule"] == "trend":
            df["line"] = ta.SMA(df, timeperiod=JOB["params"][0])
        return df

    def bot_loop_start(self, current_time, **kwargs):
        now = int(time.time() * 1000)
        s = read("state.json", {})
        mode = read("control.json", {}).get("mode", "stop")
        pairs = self.dp.current_whitelist()
        try:
            prices = {p: float(self.dp.ticker(p)["last"]) for p in JOB["pairs"]}
        except Exception as e:  # no price, no judgement: buy nothing and say so
            self.allowed, self.reason = False, f"SOURCE DOWN: {JOB['exchange_name']} ({type(e).__name__})"
            log.warning("prices: %r", e)
            write("status.json", {**read("status.json", {}), "error": self.reason, "alive": now})
            return
        fee, stake, capital = JOB["fee"], self.config["stake_currency"], self.config["dry_run_wallet"]
        opened = Trade.get_open_trades()
        # what would be left if everything were sold now, with the costs of buying and of selling
        equity = capital + Trade.get_total_closed_profit() + sum(t.calc_profit(prices[t.pair]) for t in opened)
        day = current_time.strftime("%Y-%m-%d")
        if "started" not in s:
            s = {"started": now, "first": prices, "peak": equity, "halted": False}
        if s.get("day") != day:
            s.update(day=day, day_start=equity)
        s["peak"] = max(s["peak"], equity)
        today, fall = equity / s["day_start"] - 1, equity / s["peak"] - 1
        if fall <= -JOB["total_limit"] and not s["halted"]:
            s["halted"], s["halted_at"] = True, now
        if s["halted"]:
            self.allowed, self.sell_all, self.reason = False, "total loss limit", "TOTAL LOSS LIMIT REACHED, EVERYTHING IS SOLD"
        elif mode != "run":
            self.allowed, self.sell_all, self.reason = False, "stop button", "STOPPING, SELLING EVERYTHING"
        elif today <= -JOB["daily_limit"]:
            self.allowed, self.sell_all, self.reason = False, None, "DAILY LOSS LIMIT REACHED, NO NEW BUYS UNTIL TOMORROW (UTC)"
        else:
            self.allowed, self.sell_all, self.reason = True, None, "WATCHING"
        write("state.json", s)
        hold = capital * sum(prices[p] / s["first"][p] for p in JOB["pairs"]) / len(JOB["pairs"]) * (1 - fee) ** 2
        if now - s.get("logged", 0) >= 3_600_000 or not (WORK / "history.jsonl").exists():
            with open(WORK / "history.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps([now, round(equity, 2), round(hold, 2)]) + "\n")
            write("state.json", {**s, "logged": now})
        signals = {}
        for p in pairs:
            df, _ = self.dp.get_analyzed_dataframe(p, self.timeframe)
            if len(df):
                r = df.iloc[-1]
                signals[p] = {"candle": int(r["date"].timestamp() * 1000), "close": float(r["close"]), "own": bool(r["go"]), "line": float(r["line"]) if "line" in df else None}
        done = [t for t in Trade.get_trades_proxy(is_open=False)]
        stamp = lambda d: int(d.timestamp() * 1000) if d else None
        write("status.json", {
            "alive": now, "time": now, "error": None, "reason": self.reason, "equity": equity, "hold": hold, "capital": capital, "free": self.wallets.get_free(stake),
            "started": s["started"], "today": today * 100, "fall": fall * 100, "halted": s["halted"], "prices": prices, "signals": signals,
            "open": [{"pair": t.pair, "since": stamp(t.open_date_utc), "price": t.open_rate, "amount": t.amount, "profit": t.calc_profit_ratio(prices[t.pair]) * 100} for t in opened],
            "closed": [{"pair": t.pair, "from": stamp(t.open_date_utc), "to": stamp(t.close_date_utc), "bought": t.open_rate, "sold": t.close_rate, "profit": (t.close_profit or 0) * 100,
                        "money": t.close_profit_abs, "why": t.exit_reason} for t in sorted(done, key=lambda t: t.close_date_utc, reverse=True)[:100]]})

    def confirm_trade_entry(self, *args, **kwargs):
        return self.allowed

    def custom_exit(self, pair, trade, current_time, current_rate, current_profit, **kwargs):
        return self.sell_all
