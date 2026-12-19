"""Libz's Fib break setup on Boom/Crash M5, for live use (same rules as fib_test.py).

A strong candle (range at least K x the average of the 20 before it), then within 12 candles
a close beyond its low (SELL) or high (BUY) by the 3rd or later candle in a row of that colour.
Fib 0 = far end of the strong candle, 100 = the end that broke. Targets at 161.8 and 423.6.
Book rule (Candlestick Trading Bible): skip it if TP1 pays less than the risk (min_rr1 = 1).
Tested in book_test.py: better per trade in all four markets, both halves and the worst case.
need_level (v2): the strong candle must have touched the M5 21 MA (improve_test.py, branch exit-test).
"""
import numpy as np
import pandas as pd

LOOK, WINDOW, RUN = 20, 12, 3
TP1, TP2 = 1.618, 4.236


def levels(side, hi, lo, stop="50"):
    R = hi - lo
    if side == "SELL":
        lvl = lambda x: hi - x * R
    else:
        lvl = lambda x: lo + x * R
    return {"sl": lvl(0.0) if stop == "0" else lvl(0.5), "tp1": lvl(TP1), "tp2": lvl(TP2),
            "fib0": lvl(0.0), "fib100": lvl(1.0)}


def signal_on_last(df: pd.DataFrame, k: float = 2.0, stop: str = "50", min_rr1: float = 0.0, need_level: bool = False):
    """The setup that triggers on the LAST closed candle of df, or None."""
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    n = len(c)
    if n < LOOK + WINDOW + 2:
        return None
    rng = h - l
    avg = pd.Series(rng).rolling(LOOK).mean().shift(1).to_numpy()
    ma21 = pd.Series(c).rolling(21).mean().to_numpy()      # book: the strong candle rejected the 21 MA
    last = n - 1
    for i in range(max(LOOK, last - WINDOW), last):
        if not (rng[i] >= k * avg[i]):
            continue
        g = r = 0
        first = None
        for j in range(i + 1, min(n, i + 1 + WINDOW)):
            g = g + 1 if c[j] > o[j] else 0
            r = r + 1 if c[j] < o[j] else 0
            if c[j] < l[i] and r >= RUN:
                first = (j, "SELL"); break
            if c[j] > h[i] and g >= RUN:
                first = (j, "BUY"); break
        if not first or first[0] != last:
            continue
        side, e = first[1], c[last]
        lv = levels(side, h[i], l[i], stop)
        past_tp1 = e <= lv["tp1"] if side == "SELL" else e >= lv["tp1"]
        if past_tp1:
            continue
        rr1 = abs(lv["tp1"] - e) / abs(e - lv["sl"]) if e != lv["sl"] else 0.0
        if rr1 < min_rr1:                    # book: never take a trade that pays less than it risks
            continue
        if need_level and not (l[i] <= ma21[i] <= h[i]):
            return None                      # the setup the bot would take didn't touch the 21 MA
        return {"side": side, "entry": float(e), "rr1": float(rr1), "strong_epoch": int(df["epoch"].iloc[i]),
                "signal_epoch": int(df["epoch"].iloc[last]),
                **{key: float(v) for key, v in lv.items()}}
    return None
