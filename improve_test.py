"""One last round for the Fib break: 5 pre-declared upgrades vs TP1-only, on real ticks. Demo research only.

All variants trade TP1-only exits on the live signal list (exit_test.signals). Pre-declared variants:
  base     : live signal, stop at 50%, TP1, 12-hour cutoff (the control)
  engulf   : only if the breaking candle engulfs the previous candle's body (Candlestick Bible)
  level    : only if the strong candle touched the M5 21-period moving average (Candlestick Bible)
  both     : engulf and level
  wide     : stop at fib 0 (the far end of the strong candle) instead of 50%, so spikes hit it less often;
             same TP1 price, position sized to the wider stop (so 1R = the wider distance)
  time30   : base, but anything still open after 30 minutes closes at market (less time for a spike)
Every variant pays 0.01% of price, fills 10 s after the close, fills stops at the first tick past them
(real spike gaps), and is capped at the contract's stake (live sizing rule).
Rows are printed as JSON so the pooled report can split the 60 days into a development part and an
unseen holdout part.
"""
import argparse
import asyncio
import json
import time

import numpy as np
import pandas as pd

import exit_test as X
from fib_test import candles


def flags(df, sig):
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    ma = pd.Series(c).rolling(21).mean().to_numpy()
    body = np.abs(c - o)
    for s in sig:
        j = s["j"]
        sell = s["side"] == "SELL"
        s["engulf"] = bool(body[j] >= body[j - 1] and ((c[j] < o[j] and c[j] <= min(o[j - 1], c[j - 1])) if sell
                                                        else (c[j] > o[j] and c[j] >= max(o[j - 1], c[j - 1]))))
        # the strong candle is the one whose break fired: find it again (first strong candle within 12 before j)
        i = s["i"]
        s["level"] = bool(l[i] <= ma[i] <= h[i]) if not np.isnan(ma[i]) else False
        s["dist0"] = abs(s["e"] - (h[i] if sell else l[i]))          # entry to fib 0
    return sig


def signals_with_i(df, sym):
    """exit_test.signals, plus the strong candle's index (same logic, same list)."""
    sig = X.signals(df, sym)
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    rng = h - l
    avg = pd.Series(rng).rolling(20).mean().shift(1).to_numpy()
    for s in sig:
        j = s["j"]
        for i in range(max(20, j - 12), j):
            if rng[i] >= 2.0 * avg[i]:
                lv_sl = (h[i] - 0.5 * rng[i]) if s["side"] == "SELL" else (l[i] + 0.5 * rng[i])
                if abs(abs(s["e"] - lv_sl) - s["risk"]) < 1e-9:
                    s["i"] = i
                    break
        else:
            s["i"] = None
    return [s for s in sig if s["i"] is not None]


def sim(T, P, s, risk, time_stop=None):
    """TP1-only on ticks. risk = stop distance in price. Returns R net of costs, or None if still open."""
    sell = s["side"] == "SELL"
    t0 = s["epoch"] + 300 + X.DELAY
    a = np.searchsorted(T, t0)
    if a >= len(T) or T[-1] < t0 + 60:
        return None
    e = P[a]
    hold = time_stop or X.HOLD
    b = np.searchsorted(T, t0 + hold)
    tt, pp = T[a + 1:b], P[a + 1:b]
    if not len(pp):
        return None
    adv = ((pp - e) if sell else (e - pp)) / risk
    r1 = s["d1"] / risk
    cp = X.cap(e, risk)
    st = np.flatnonzero(adv >= 1)
    tp = np.flatnonzero(-adv >= r1)
    cost = X.COST * e / risk
    fs = st[0] if len(st) else None
    ft = tp[0] if len(tp) else None
    if fs is not None and (ft is None or fs < ft):
        return -min(adv[fs], cp) - cost
    if ft is not None:
        return float(-adv[ft]) - cost
    if T[-1] < t0 + hold:
        return None
    return float(-adv[-1]) - cost


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", required=True)
    ap.add_argument("--days", type=int, default=60)
    a = ap.parse_args()
    sym = a.symbol
    df = candles(sym, 105000)
    sig = flags(df, signals_with_i(df, sym))
    stop_t = int(df["epoch"].iloc[-1]) + 300
    start_t = stop_t - a.days * 86400
    recent = [s for s in sig if s["epoch"] >= start_t]
    t0 = time.time()
    T, P = asyncio.run(X._ticks(sym, start_t, stop_t + 60))
    print(f"=== {sym}: {len(recent)} signals, {len(T):,} ticks ({time.time() - t0:.0f}s)")
    rows = {k: [] for k in ("base", "engulf", "level", "both", "wide", "time30")}
    for s in recent:
        base = sim(T, P, s, s["risk"])
        if base is None:
            continue
        ep = s["epoch"]
        rows["base"].append((ep, base))
        if s["engulf"]:
            rows["engulf"].append((ep, base))
        if s["level"]:
            rows["level"].append((ep, base))
        if s["engulf"] and s["level"]:
            rows["both"].append((ep, base))
        w = sim(T, P, s, s["dist0"])
        if w is not None:
            rows["wide"].append((ep, w))
        t30 = sim(T, P, s, s["risk"], 1800)
        if t30 is not None:
            rows["time30"].append((ep, t30))
    for k, v in rows.items():
        print(X.line(k, X.metrics(v)))
    print("ROWS_JSON " + json.dumps({sym: rows, "_window": [start_t, stop_t]}))


if __name__ == "__main__":
    main()
