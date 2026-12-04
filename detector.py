"""Setup detection.

SMC sweep (the chart setup), bearish version:
  1. A swing high forms (buy-side liquidity sits above it).
  2. Price breaks DOWN through the swing low that made that high  -> CHoCH.
  3. Price rallies back and the latest candle wicks ABOVE the high but closes back below it -> sweep.
  4. Entry = sweep candle close, SL = above the wick, TP = lowest low before the high (sell-side liquidity).
Bullish is the mirror image.

CRT (candle range theory) on the higher timeframe, bearish version:
  Candle 2 trades above candle 1's high, then closes back inside candle 1's range.
  Entry = candle 2 close, SL = above candle 2's high, TP = candle 1's low.
"""
from dataclasses import dataclass

import numpy as np
import pandas as pd


@dataclass
class Setup:
    symbol: str
    strategy: str      # "SMC Sweep" or "CRT"
    direction: str     # "SELL" or "BUY"
    entry: float
    sl: float
    tp: float
    rr: float
    key_level: float   # the level that got swept
    choch_level: float | None
    candle_epoch: int

    @property
    def id(self) -> str:
        return f"{self.symbol}|{self.strategy}|{self.direction}|{self.candle_epoch}"


def atr(df: pd.DataFrame, n: int = 14) -> float:
    return float((df["high"] - df["low"]).tail(n).mean())


def swing_points(high: np.ndarray, low: np.ndarray, n: int):
    """Indexes of confirmed swing highs / lows (n candles on each side)."""
    highs, lows = [], []
    for j in range(n, len(high) - n):
        if high[j] >= high[j - n:j].max() and high[j] > high[j + 1:j + n + 1].max():
            highs.append(j)
        if low[j] <= low[j - n:j].min() and low[j] < low[j + 1:j + n + 1].min():
            lows.append(j)
    return highs, lows


def smc_sweep(df: pd.DataFrame, symbol: str, n: int = 3, lookback: int = 150,
              min_rr: float = 2.0, sl_buffer_atr: float = 0.1) -> list[Setup]:
    if len(df) < max(4 * n + 10, 30):
        return []
    w = df.tail(lookback)
    h, l, c = w["high"].to_numpy(), w["low"].to_numpy(), w["close"].to_numpy()
    i = len(w) - 1                      # the candle that just closed
    sh, sl = swing_points(h[:i], l[:i], n)   # swings confirmed before this candle
    buf = atr(w) * sl_buffer_atr
    epoch = int(w["epoch"].iloc[-1])
    out = []

    # ---- Bearish: sweep of buy-side liquidity above a swing high
    swept = [j for j in sh if h[j + 1:i].max() <= h[j] and h[i] > h[j]]
    if swept:
        j = max(swept, key=lambda k: h[k])          # biggest high taken
        prior_lows = [k for k in sl if k < j]
        if c[i] < h[j] and prior_lows:
            choch = l[prior_lows[-1]]                # the higher low that built the high
            if c[j + 1:i].min() < choch:             # structure broke before the sweep
                t = int(np.argmin(l[:j]))
                entry, stop, tp = c[i], h[i] + buf, l[t]
                if tp < entry:
                    rr = (entry - tp) / (stop - entry)
                    if rr >= min_rr:
                        out.append(Setup(symbol, "SMC Sweep", "SELL", entry, stop, tp, rr, h[j], choch, epoch))

    # ---- Bullish: sweep of sell-side liquidity below a swing low
    swept = [j for j in sl if l[j + 1:i].min() >= l[j] and l[i] < l[j]]
    if swept:
        j = min(swept, key=lambda k: l[k])
        prior_highs = [k for k in sh if k < j]
        if c[i] > l[j] and prior_highs:
            choch = h[prior_highs[-1]]
            if c[j + 1:i].max() > choch:
                t = int(np.argmax(h[:j]))
                entry, stop, tp = c[i], l[i] - buf, h[t]
                if tp > entry:
                    rr = (tp - entry) / (entry - stop)
                    if rr >= min_rr:
                        out.append(Setup(symbol, "SMC Sweep", "BUY", entry, stop, tp, rr, l[j], choch, epoch))
    return out


def crt(df: pd.DataFrame, symbol: str, min_rr: float = 1.5, sl_buffer_atr: float = 0.1) -> list[Setup]:
    if len(df) < 16:
        return []
    p, k = df.iloc[-2], df.iloc[-1]
    buf = atr(df) * sl_buffer_atr
    epoch = int(k["epoch"])
    out = []
    if k.high > p.high and p.low < k.close < p.high:          # took the high, closed back inside
        entry, stop, tp = k.close, k.high + buf, p.low
        rr = (entry - tp) / (stop - entry)
        if rr >= min_rr:
            out.append(Setup(symbol, "CRT", "SELL", entry, stop, tp, rr, p.high, None, epoch))
    if k.low < p.low and p.low < k.close < p.high:            # took the low, closed back inside
        entry, stop, tp = k.close, k.low - buf, p.high
        rr = (tp - entry) / (entry - stop)
        if rr >= min_rr:
            out.append(Setup(symbol, "CRT", "BUY", entry, stop, tp, rr, p.low, None, epoch))
    return out
