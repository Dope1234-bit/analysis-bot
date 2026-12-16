"""Setup detection.

SMC sweep (the chart setup), bearish version:
  1. A swing high forms (buy-side liquidity sits above it).
  2. Price breaks DOWN through the swing low that made that high  -> CHoCH.
  3. Price rallies back and the latest candle wicks ABOVE the high but closes back below it -> sweep.
  4. Must be the biggest high in the range (not an internal high).
  5. Entry = sweep candle close, SL = above the wick + 0.5 ATR, TP = low of the CHoCH leg (nearest liquidity), RR capped at 5.
Bullish is the mirror image.

CRT (candle range theory) on the higher timeframe, bearish version:
  Candle 2 trades above candle 1's high, then closes back inside candle 1's range.
  Optional trend filter: only trade in the direction of the H4 trend (close vs EMA).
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
    note: str = ""     # one-line "why" for the alert (the Bible strategy fills it in)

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
              min_rr: float = 1.5, sl_buffer_atr: float = 0.5, max_rr: float = 5.0) -> list[Setup]:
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
        major = h[j] >= h[:i].max()                  # fix 4: must be THE high of the range, not an internal one
        if major and c[i] < h[j] and prior_lows:
            choch = l[prior_lows[-1]]                # the higher low that built the high
            if c[j + 1:i].min() < choch:             # structure broke before the sweep
                entry, stop = c[i], h[i] + buf
                tp = l[j + 1:i].min()                    # fix 1: nearest liquidity = low of the CHoCH leg
                tp = max(tp, entry - max_rr * (stop - entry))   # cap RR
                if tp < entry:
                    rr = (entry - tp) / (stop - entry)
                    if rr >= min_rr:
                        out.append(Setup(symbol, "SMC Sweep", "SELL", entry, stop, tp, rr, h[j], choch, epoch))

    # ---- Bullish: sweep of sell-side liquidity below a swing low
    swept = [j for j in sl if l[j + 1:i].min() >= l[j] and l[i] < l[j]]
    if swept:
        j = min(swept, key=lambda k: l[k])
        prior_highs = [k for k in sh if k < j]
        major = l[j] <= l[:i].min()
        if major and c[i] > l[j] and prior_highs:
            choch = h[prior_highs[-1]]
            if c[j + 1:i].max() > choch:
                entry, stop = c[i], l[i] - buf
                tp = h[j + 1:i].max()
                tp = min(tp, entry + max_rr * (entry - stop))
                if tp > entry:
                    rr = (tp - entry) / (entry - stop)
                    if rr >= min_rr:
                        out.append(Setup(symbol, "SMC Sweep", "BUY", entry, stop, tp, rr, l[j], choch, epoch))
    return out


def crt(df: pd.DataFrame, symbol: str, min_rr: float = 1.5, sl_buffer_atr: float = 0.5,
        trend_ema: int = 50) -> list[Setup]:
    if len(df) < max(16, trend_ema or 0):
        return []
    p, k = df.iloc[-2], df.iloc[-1]
    if trend_ema:   # optional: only trade with the H4 trend (0 = off)
        ema = float(df["close"].tail(trend_ema * 3).ewm(span=trend_ema, adjust=False).mean().iloc[-1])
        downtrend, uptrend = k.close < ema, k.close > ema
    else:
        downtrend = uptrend = True
    buf = atr(df) * sl_buffer_atr
    epoch = int(k["epoch"])
    out = []
    if downtrend and k.high > p.high and p.low < k.close < p.high:          # took the high, closed back inside
        entry, stop, tp = k.close, k.high + buf, p.low
        rr = (entry - tp) / (stop - entry)
        if rr >= min_rr:
            out.append(Setup(symbol, "CRT", "SELL", entry, stop, tp, rr, p.high, None, epoch))
    if uptrend and k.low < p.low and p.low < k.close < p.high:            # took the low, closed back inside
        entry, stop, tp = k.close, k.low - buf, p.high
        rr = (tp - entry) / (entry - stop)
        if rr >= min_rr:
            out.append(Setup(symbol, "CRT", "BUY", entry, stop, tp, rr, p.low, None, epoch))
    return out
