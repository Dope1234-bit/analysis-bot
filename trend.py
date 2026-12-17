"""Trend following on daily candles: two rules taken as published, with no tuning.

BREAKOUT  A close at a 100-day high: buy at the next open (a close at a 100-day low: sell).
          Stop 3 ATR(20) from the entry. Get out at the next open after a close at a 50-day low
          (for a sell: a 50-day high). Scored in R, where 1R = the 3 ATR stop distance.
MOMENTUM  Time-series momentum (Moskowitz, Ooi & Pedersen 2012): at each month end, be long for the
          next month if the market is up over the last 12 months, short if it is down. Each month is
          scored in R, where 1R = that market's usual one-month move, so every market counts the same.

Costs come off every result: SPREAD is a fraction of the price per round trip (0.0005 = 0.05%),
HOLD a fraction of the position per year for swaps / overnight financing (0.03 = 3% a year).
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

ENTRY_DAYS, EXIT_DAYS, ATR_DAYS, STOP_ATR = 100, 50, 20, 3.0
LOOKBACK_MONTHS, VOL_COM, DAYS_PER_MONTH = 12, 60, 21
SPREAD, HOLD = 0.0005, 0.03


@dataclass
class Trade:
    side: int                 # +1 buy, -1 sell
    signal_date: pd.Timestamp
    entry_date: pd.Timestamp
    entry: float
    stop: float
    exit_date: pd.Timestamp
    exit: float
    reason: str               # "stop", "trail" or "open" (still running at the end of the data)
    r_gross: float            # before costs
    r: float                  # after costs


def atr(df: pd.DataFrame, n: int = ATR_DAYS) -> pd.Series:
    prev = df["close"].shift(1)
    tr = np.maximum(df["high"], prev.fillna(df["high"])) - np.minimum(df["low"], prev.fillna(df["low"]))
    return tr.rolling(n).mean()


def breakout_signals(df: pd.DataFrame, entry_days=ENTRY_DAYS, exit_days=EXIT_DAYS):
    """Per day: +1/-1 entry signal at that close (0 = none), and the long/short exit signals."""
    c = df["close"]
    hi, lo = c.rolling(entry_days).max().shift(1), c.rolling(entry_days).min().shift(1)
    sig = np.where(c > hi, 1, np.where(c < lo, -1, 0))
    exit_long = (c < c.rolling(exit_days).min().shift(1)).to_numpy()
    exit_short = (c > c.rolling(exit_days).max().shift(1)).to_numpy()
    return sig, exit_long, exit_short


def breakout(df: pd.DataFrame, spread=SPREAD, hold=HOLD, entry_days=ENTRY_DAYS, exit_days=EXIT_DAYS,
             stop_atr=STOP_ATR) -> list[Trade]:
    """Every trade the breakout rule takes on this market, one position at a time."""
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    dates, n = df.index, len(df)
    sig, exit_long, exit_short = breakout_signals(df, entry_days, exit_days)
    a = atr(df).to_numpy()
    sig = np.where(np.isfinite(a), sig, 0)
    trades, start = [], 0
    while True:
        later = np.flatnonzero(sig[start:n - 1])
        if not len(later):
            return trades
        t = start + later[0]                  # signal at this close
        side, e = int(sig[t]), t + 1          # enter at the next open
        entry, risk = o[e], stop_atr * a[t]
        stop = entry - side * risk
        hit = (l[e:] <= stop) if side == 1 else (h[e:] >= stop)
        trail = (exit_long if side == 1 else exit_short)[e:]
        k = e + int(np.argmax(hit)) if hit.any() else n          # day the stop is hit
        d = e + int(np.argmax(trail)) if trail.any() else n      # close that says get out
        if k <= d and k < n:                  # stopped out (a gap through the stop fills at the open)
            x, px, reason = k, (min(o[k], stop) if side == 1 else max(o[k], stop)), "stop"
            start = k
        elif d < n - 1:                       # out at the next open
            x, px, reason = d + 1, o[d + 1], "trail"
            start = d
        else:                                 # still open at the end of the data
            x, px, reason = n - 1, c[-1], "open"
            start = n
        days = (dates[x] - dates[e]).days
        r_gross = side * (px - entry) / risk
        cost = (spread * entry + hold * days / 365 * entry) / risk
        trades.append(Trade(side, dates[t], dates[e], entry, stop, dates[x], px, reason,
                            r_gross, r_gross - cost))


def breakout_equity(df: pd.DataFrame, trades: list[Trade]) -> pd.Series:
    """Account value in R at every close: closed trades plus what open trades are worth."""
    c = df["close"].to_numpy(float)
    pos = {d: i for i, d in enumerate(df.index)}
    eq = np.zeros(len(df))
    for tr in trades:
        e, x = pos[tr.entry_date], pos[tr.exit_date]
        risk = abs(tr.entry - tr.stop)
        eq[e:x] += tr.side * (c[e:x] - tr.entry) / risk
        eq[x:] += tr.r
    return pd.Series(eq, index=df.index)


def momentum(df: pd.DataFrame, spread=SPREAD, hold=HOLD, months=LOOKBACK_MONTHS,
             always_long=False) -> pd.DataFrame:
    """One row per month held: side, result in R before and after costs (dated at that month's end).

    always_long=True is the benchmark: the same months, size and costs, but always a buy.
    """
    c = df["close"]
    var = (c.pct_change() ** 2).ewm(com=VOL_COM, min_periods=VOL_COM).mean()
    me = c.groupby(c.index.to_period("M")).tail(1)              # last close of each month
    side = np.sign(me / me.shift(months) - 1)
    if always_long:
        side = side.abs().where(side.isna(), 1.0)
    sigma = np.sqrt(var.reindex(me.index) * DAYS_PER_MONTH)     # usual one-month move, known at month end
    nxt = me.shift(-1) / me - 1                                 # what the next month did
    flip = (side != side.shift(1)).astype(float) * side.abs()
    out = pd.DataFrame({
        "side": side,
        "r_gross": side * nxt / sigma,
        "r": side * nxt / sigma - (hold / 12 * side.abs() + spread * flip) / sigma,
    })
    out.index = list(me.index[1:]) + [pd.NaT]                   # each result belongs to the month it happened
    return out.dropna()
