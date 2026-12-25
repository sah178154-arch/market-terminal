"""The tester's rules written again for freqtrade, with TA-Lib, so the two programs can check each other."""
import json
import os

import talib.abstract as ta
from freqtrade.strategy import IStrategy

JOB = json.loads(os.environ["RULE_JOB"])


class RuleCheck(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "1d"
    can_short = False
    minimal_roi = {}
    stoploss = -0.999  # no stop: the tester has none either
    use_exit_signal = True
    startup_candle_count = JOB["warm"]

    def populate_indicators(self, df, metadata):
        rule, p = JOB["rule"], JOB["params"]
        if rule == "sma":
            fast, slow = ta.SMA(df, timeperiod=p[0]), ta.SMA(df, timeperiod=p[1])
            df["go"], df["stop"] = fast > slow, fast <= slow
        elif rule == "trend":
            avg = ta.SMA(df, timeperiod=p[0])
            df["go"], df["stop"] = df["close"] > avg, df["close"] <= avg
        elif rule == "rsi":
            r = ta.RSI(df, timeperiod=p[0])
            df["go"], df["stop"] = r < p[1], r > p[2]
        else:
            df["go"] = df["close"] > df["high"].rolling(p[0]).max().shift(1)
            df["stop"] = df["close"] < df["low"].rolling(p[1]).min().shift(1)
        return df

    def populate_entry_trend(self, df, metadata):
        df.loc[df["go"] & (df["volume"] > 0), "enter_long"] = 1
        return df

    def populate_exit_trend(self, df, metadata):
        df.loc[df["stop"], "exit_long"] = 1
        return df
