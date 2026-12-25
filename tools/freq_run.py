"""Runs one freqtrade backtest and prints the result as JSON. Simulation only: dry run, no keys, no orders."""
import json
import os
import sys
from pathlib import Path

from freqtrade.configuration import setup_utils_configuration
from freqtrade.enums import RunMode
from freqtrade.optimize.backtesting import Backtesting

job = json.loads(os.environ["RULE_JOB"])
work = Path(job["work"])
# A small pretend wallet: freqtrade obeys the exchange's largest order size, which would distort a big one.
config = {
    "dry_run": True, "dry_run_wallet": 10_000, "stake_currency": job["pair"].split("/")[1], "stake_amount": "unlimited",
    "tradable_balance_ratio": 1.0, "max_open_trades": 1, "timeframe": "1d", "trading_mode": "spot",
    "exchange": {"name": job["exchange"], "pair_whitelist": [job["pair"]], "pair_blacklist": []},
    "pairlists": [{"method": "StaticPairList"}],
    "entry_pricing": {"price_side": "other", "use_order_book": False}, "exit_pricing": {"price_side": "other", "use_order_book": False},
}
(work / "config.json").write_text(json.dumps(config))
args = {"config": [str(work / "config.json")], "user_data_dir": str(work), "datadir": str(work / "data"), "strategy": "RuleCheck",
        "strategy_path": str(Path(__file__).parent), "timerange": job["timerange"], "fee": job["fee"], "export": "none", "cache": "none"}
bt = Backtesting(setup_utils_configuration(args, RunMode.BACKTEST))
bt.start()
s = bt.results["strategy"]["RuleCheck"]
trades = s["trades"]
print("RESULT" + json.dumps({
    "return": s["profit_total"] * 100, "trades": len(trades),
    "from": s["backtest_start"], "to": s["backtest_end"], "fee": job["fee"] * 100}, default=str))
sys.stdout.flush()
