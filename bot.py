"""Starts, watches and stops the paper bot (freqtrade in dry-run mode). Pretend money only: there is no place to put a key."""
import asyncio
import json
import logging
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from extras import FREQ, ROOT, Problem

log = logging.getLogger("terminal.bot")
RULE, PARAMS = "trend", [50]          # the rule that came out best in the harder test (robust.py)
PAIRS = ["BTC/USDT", "ETH/USDT"]
CAPITAL, COST = 10_000, 0.0015        # pretend dollars; fee 0.1% and slippage 0.05% on every buy and sell
DAILY_LIMIT, TOTAL_LIMIT = 0.05, 0.25


class Bot:
    def __init__(self, work: Path, rule=RULE, params=PARAMS, pairs=PAIRS, daily=DAILY_LIMIT, total=TOTAL_LIMIT):
        self.work, self.rule, self.params, self.pairs, self.daily, self.total = work, rule, params, pairs, daily, total
        self.proc = None
        self.error = None
        self.lock = asyncio.Lock()

    def _read(self, name, default=None):
        for _ in range(5):
            try:
                return json.loads((self.work / name).read_text(encoding="utf-8"))
            except FileNotFoundError:
                return default
            except (PermissionError, ValueError):
                time.sleep(0.05)
        return default

    @property
    def mode(self):
        return (self._read("control.json") or {}).get("mode", "off")

    def _set(self, mode):
        self.work.mkdir(parents=True, exist_ok=True)
        tmp = self.work / "control.tmp"
        tmp.write_text(json.dumps({"mode": mode, "at": int(time.time() * 1000)}), encoding="utf-8")
        for _ in range(20):
            try:
                return tmp.replace(self.work / "control.json")
            except PermissionError:
                time.sleep(0.05)
        raise Problem("The bot's control file is busy. Try again")

    def _config(self):
        config = {
            "dry_run": True, "dry_run_wallet": CAPITAL, "fee": COST, "stake_currency": "USDT", "stake_amount": "unlimited",
            "tradable_balance_ratio": 0.99, "max_open_trades": len(self.pairs), "timeframe": "1d", "trading_mode": "spot", "cancel_open_orders_on_exit": False,
            "exchange": {"name": "binance", "key": "", "secret": "", "pair_whitelist": self.pairs, "pair_blacklist": []},
            "pairlists": [{"method": "StaticPairList"}], "db_url": "sqlite:///" + (self.work / "trades.sqlite").as_posix(),
            "entry_pricing": {"price_side": "other", "use_order_book": False}, "exit_pricing": {"price_side": "other", "use_order_book": False},
            "initial_state": "running", "internals": {"process_throttle_secs": 15},
        }
        (self.work / "config.json").write_text(json.dumps(config, indent=1), encoding="utf-8")

    def _launch(self):
        self._config()
        job = {"work": str(self.work), "rule": self.rule, "params": self.params, "pairs": self.pairs, "warm": max(self.params) * 2, "fee": COST,
               "daily_limit": self.daily, "total_limit": self.total, "exchange_name": "Binance"}
        # no key of any kind is handed over, even if one is set on this computer
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("FREQTRADE__")}
        self.proc = subprocess.Popen(
            [str(FREQ), "-m", "freqtrade", "trade", "--dry-run", "--config", str(self.work / "config.json"), "--strategy", "PaperBot", "--strategy-path", str(ROOT / "tools"),
             "--userdir", str(self.work), "--logfile", str(self.work / "bot.log"), "--no-color"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT, env={**env, "RULE_JOB": json.dumps(job), "PYTHONUTF8": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.launched = time.monotonic()

    def _end(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.stdin.close()  # the bot leaves by itself when this pipe closes
            try:
                p.wait(8)
            except subprocess.TimeoutExpired:
                p.kill()

    async def start(self):
        if not FREQ.exists():
            raise Problem("freqtrade is not installed. Run setup.bat")
        async with self.lock:
            if self.mode == "halted" or (self._read("state.json") or {}).get("halted"):
                raise Problem("The total loss limit was reached. Read what happened, then press Start over")
            self._set("run")
            self.error = None

    async def stop(self):
        async with self.lock:
            if self.mode == "run":
                self._set("stop")

    async def start_over(self):
        async with self.lock:
            if self.mode in ("run", "stop"):
                raise Problem("Stop the bot first")
            await asyncio.to_thread(self._end)
            if self.work.exists():  # the old experiment is kept, not deleted
                old = self.work.parent / "bot-archive" / datetime.now().strftime("%Y-%m-%d %H%M%S")
                old.parent.mkdir(parents=True, exist_ok=True)
                await asyncio.to_thread(self.work.rename, old)

    async def watch(self):
        """Keep the bot running while it should be, and close it when it has sold everything after a stop."""
        wait, again = 15, 0.0
        try:
            while True:
                try:
                    async with self.lock:
                        mode, s = self.mode, self._read("status.json") or {}
                        alive = self.proc and self.proc.poll() is None
                        if self.proc and not alive:
                            self.error = f"The bot stopped by itself: {self.last_error()}. Trying again"
                            log.warning("%s", self.error)
                            self.proc, again, wait = None, time.monotonic() + wait, min(wait * 2, 300)
                        elif alive and time.monotonic() - self.launched > 120:
                            wait = 15
                            self.error = None
                        fresh = s.get("time", 0) > (self._read("control.json") or {}).get("at", 0)
                        if mode in ("run", "stop") and not self.proc and time.monotonic() >= again:
                            await asyncio.to_thread(self._launch)
                        elif self.proc and fresh and not s.get("open") and not s.get("error") and (mode == "stop" or s.get("halted")):
                            await asyncio.to_thread(self._end)
                            self._set("halted" if s.get("halted") else "off")
                            self.error = None
                except Exception as e:
                    log.warning("bot: %r", e)
                    self.error = f"The bot could not be started ({type(e).__name__})"
                await asyncio.sleep(2)
        finally:
            self._end()

    def last_error(self) -> str:
        try:
            lines = (self.work / "bot.log").read_text(encoding="utf-8", errors="replace").splitlines()[-60:]
        except FileNotFoundError:
            return "no message"
        bad = [x for x in lines if " - ERROR - " in x]
        return re.sub(r"^.*? - ERROR - ", "", bad[-1])[:200] if bad else "no message"

    def view(self) -> dict:
        history = []
        try:
            for x in (self.work / "history.jsonl").read_text(encoding="utf-8").splitlines():
                try:
                    history.append(json.loads(x))
                except ValueError:
                    continue
        except FileNotFoundError:
            pass
        return {"installed": FREQ.exists(), "mode": self.mode, "running": bool(self.proc and self.proc.poll() is None), "error": self.error, "status": self._read("status.json"),
                "history": history[-5000:], "rule": self.rule, "params": self.params, "pairs": self.pairs, "capital": CAPITAL, "cost": COST * 100,
                "daily": self.daily * 100, "total": self.total * 100, "at": int(time.time() * 1000)}
