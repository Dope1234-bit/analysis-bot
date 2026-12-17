"""Sweep to origin: the SMC trade from Libz's chart (BOS, CHoCH, liquidity sweep, target the origin).

SELL (BUY is the mirror image):
1. Up-leg with BOS: from the lowest low of the look-back window (the ORIGIN) price climbs to the
   highest high (the TOP), closing above at least one swing high on the way.
2. CHoCH: after the top, a close below the last higher low of that leg.
3. Liquidity sweep: a later candle trades above the top but closes back below it.
Entry at that candle's close. Stop beyond the sweep wick (+0.25 ATR, like the bot's SMC sweep).
Target: the origin low. Taken only if reward:risk is at least 1.5.

The bot's existing SMC sweep is the same trade with a nearer target (the CHoCH leg's low, capped at 5R).
"""
import numpy as np
import pandas as pd

import config as C
from detector import Setup, atr, swing_points

NAME = "Sweep to origin"


def origin_sweep(df: pd.DataFrame, symbol: str, n: int = C.SWING_N, lookback: int = C.LOOKBACK,
                 min_rr: float = C.MIN_RR, sl_buffer_atr: float = C.SL_BUFFER_ATR) -> list[Setup]:
    """Setups on the candle that just closed (the last row)."""
    if len(df) < max(4 * n + 10, 30):
        return []
    w = df.tail(lookback)
    h, l, c = w["high"].to_numpy(), w["low"].to_numpy(), w["close"].to_numpy()
    i = len(w) - 1
    sh, sl = swing_points(h[:i], l[:i], n)
    buf = atr(w) * sl_buffer_atr
    epoch = int(w["epoch"].iloc[-1])
    out = []

    # ---- SELL: sweep above the top of an up-leg that already showed a CHoCH
    swept = [j for j in sh if h[j + 1:i].max() <= h[j] and h[i] > h[j]]
    if swept:
        j = max(swept, key=lambda k: h[k])
        if h[j] >= h[:i].max() and c[i] < h[j]:                    # the top of the range, closed back below
            o = int(np.argmin(l[:j]))                                # origin of the up-leg
            higher_lows = [k for k in sl if o < k < j]
            bos = any(c[k + 1:j + 1].max() > h[k] for k in sh if o < k < j)
            if higher_lows and bos:
                choch = l[higher_lows[-1]]
                if c[j + 1:i].min() < choch:                         # CHoCH before the sweep
                    entry, stop, tp = c[i], h[i] + buf, l[o]
                    if tp < entry:
                        rr = (entry - tp) / (stop - entry)
                        if rr >= min_rr:
                            out.append(Setup(symbol, NAME, "SELL", entry, stop, tp, rr, h[j], choch, epoch))

    # ---- BUY: sweep below the bottom of a down-leg that already showed a CHoCH
    swept = [j for j in sl if l[j + 1:i].min() >= l[j] and l[i] < l[j]]
    if swept:
        j = min(swept, key=lambda k: l[k])
        if l[j] <= l[:i].min() and c[i] > l[j]:
            o = int(np.argmax(h[:j]))
            lower_highs = [k for k in sh if o < k < j]
            bos = any(c[k + 1:j + 1].min() < l[k] for k in sl if o < k < j)
            if lower_highs and bos:
                choch = h[lower_highs[-1]]
                if c[j + 1:i].max() > choch:
                    entry, stop, tp = c[i], l[i] - buf, h[o]
                    if tp > entry:
                        rr = (tp - entry) / (entry - stop)
                        if rr >= min_rr:
                            out.append(Setup(symbol, NAME, "BUY", entry, stop, tp, rr, l[j], choch, epoch))
    return out


def origin_all(df: pd.DataFrame, symbol: str, lookback: int = C.LOOKBACK) -> list[tuple[int, Setup]]:
    """origin_sweep on every candle. A setup needs the candle to poke past the window's highest high
    (or lowest low) and close back inside, so only those candles are checked."""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    hi = pd.Series(h).rolling(lookback - 1, min_periods=1).max().shift(1).to_numpy()
    lo = pd.Series(l).rolling(lookback - 1, min_periods=1).min().shift(1).to_numpy()
    with np.errstate(invalid="ignore"):
        cand = ((h > hi) & (c < hi)) | ((l < lo) & (c > lo))
    out = []
    for i in np.flatnonzero(cand):
        out += [(int(i), s) for s in origin_sweep(df.iloc[max(0, i - lookback + 1):i + 1], symbol)]
    return out
