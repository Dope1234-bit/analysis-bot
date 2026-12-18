"""Do the Candlestick Bible's rules make the Fib break setup better?

Live settings (strong candle 2x average, stop at 50%, drift side only: sell Boom, buy Crash),
then each book rule as a filter on top. A rule is worth adding only if it improves the result
per trade in BOTH halves of the year AND in the worst case where spikes jump the stop.

Book rules tested:
  trend_h1 : trade with the higher-timeframe trend (top-down analysis): H1 close vs its 21 MA
  trend_m5 : signal candle on the right side of the M5 21 MA (the book's dynamic level)
  rr1      : "never enter a trade where the profit is less than the risk": TP1 at least 1R
  engulf   : the breaking candle is a strong price-action candle: it engulfs the previous body
  level    : the strong candle rejected a level: it touched the M5 21 MA
"""
import argparse
import sys

import numpy as np
import pandas as pd

from fib_test import candles, run


def filters(df):
    c, o, h, l = (df[x].to_numpy(float) for x in ("close", "open", "high", "low"))
    ma5 = pd.Series(c).rolling(21).mean().to_numpy()
    # H1 bars that had closed by the time each M5 candle closed
    h1 = df["close"].resample("1h").last().dropna()
    ma1 = h1.rolling(21).mean()
    h1df = pd.DataFrame({"t": h1.index + pd.Timedelta(hours=1), "hc": h1.to_numpy(), "hm": ma1.to_numpy()})
    m5 = pd.DataFrame({"t": df.index + pd.Timedelta(minutes=5)})
    j = pd.merge_asof(m5, h1df, on="t")
    hc, hm = j["hc"].to_numpy(), j["hm"].to_numpy()
    body = np.abs(c - o)

    def up(side):
        return side == "BUY"

    return {
        "base": None,
        "trend_h1": lambda i, jj, side, r1: (hc[jj] > hm[jj]) if up(side) else (hc[jj] < hm[jj]),
        "trend_m5": lambda i, jj, side, r1: (c[jj] > ma5[jj]) if up(side) else (c[jj] < ma5[jj]),
        "rr1": lambda i, jj, side, r1: r1 >= 1.0,
        "engulf": lambda i, jj, side, r1: body[jj] >= body[jj - 1] and (
            (c[jj] > o[jj] and c[jj] >= max(o[jj - 1], c[jj - 1])) if up(side)
            else (c[jj] < o[jj] and c[jj] <= min(o[jj - 1], c[jj - 1]))),
        "level": lambda i, jj, side, r1: l[i] <= ma5[i] <= h[i],
    }


def stats(tr):
    if not tr:
        return 0, float("nan"), float("nan")
    net = np.array([t[3] for t in tr])
    return len(tr), net.mean(), (net > 0).mean() * 100


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BOOM1000,CRASH1000,BOOM500,CRASH500")
    a = ap.parse_args()
    pooled = {}
    for sym in a.symbols.split(","):
        df = candles(sym, 105000)
        drift = "SELL" if sym.startswith("BOOM") else "BUY"
        half = len(df) // 2
        parts = {"all": df, "1st": df.iloc[:half], "2nd": df.iloc[half:]}
        F = {p: filters(d) for p, d in parts.items()}
        print(f"\n=== {sym} ({drift} only), {df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d}")
        print(f"  {'rule':9s} {'trades':>6s} {'R/trade':>8s} {'win%':>5s} | {'1st half':>8s} {'2nd half':>8s} | {'worst case':>10s}")
        for name in F["all"]:
            row = {}
            for p, d in parts.items():
                tr = [t for t in run(d, 2.0, "50", detail=True, allow=F[p][name]) if t[1] == drift]
                row[p] = tr
            worst = [t for t in run(df, 2.0, "50", detail=True, gap=True, allow=F["all"][name]) if t[1] == drift]
            n, m, w = stats(row["all"])
            print(f"  {name:9s} {n:6d} {m:+8.3f} {w:5.1f} | {stats(row['1st'])[1]:+8.3f} {stats(row['2nd'])[1]:+8.3f} | {stats(worst)[1]:+10.3f}")
            pooled.setdefault(name, {"all": [], "1st": [], "2nd": [], "worst": []})
            for p in ("all", "1st", "2nd"):
                pooled[name][p] += row[p]
            pooled[name]["worst"] += worst
        sys.stdout.flush()
    print("\n=== ALL FOUR MARKETS TOGETHER")
    print(f"  {'rule':9s} {'trades':>6s} {'R/trade':>8s} {'win%':>5s} | {'1st half':>8s} {'2nd half':>8s} | {'worst case':>10s}")
    for name, r in pooled.items():
        n, m, w = stats(r["all"])
        print(f"  {name:9s} {n:6d} {m:+8.3f} {w:5.1f} | {stats(r['1st'])[1]:+8.3f} {stats(r['2nd'])[1]:+8.3f} | {stats(r['worst'])[1]:+10.3f}")


if __name__ == "__main__":
    main()
