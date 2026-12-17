"""Is CRT on Yahoo's daily forex candles real, or a quirk of Yahoo's data? (diagnostic, not part of the bot)

Compares Yahoo's daily forex candles with Deriv's own daily candles for the same pairs and dates,
runs CRT on both, and shows Yahoo's CRT results year by year.
"""
import numpy as np
import pandas as pd

import config as C
from backtest import simulate
from data import get_candles
from history import MARKETS, clean, from_yahoo
from survey import HOLD, SPREAD, crt_scan

PAIRS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD", "US500", "GOLD"]
CLASS = {"US500": "index", "GOLD": "metal"}


def trades(df, spread):
    out, busy, t = [], -1, df.index
    for i, s in crt_scan(df, "X"):
        if i < 60 or i <= busy or i >= len(df) - 1:
            continue
        r, k = simulate(df, i, s, 200)
        days = (t[k] - t[i]).total_seconds() / 86400
        cost = (spread * s.entry + HOLD * days / 365 * s.entry) / abs(s.entry - s.sl)
        out.append({"date": t[i], "rr": s.rr, "r": r - cost, "held": k - i})
        busy = k
    return pd.DataFrame(out)


def shape(df):
    rng = (df["high"] - df["low"]).replace(0, np.nan)
    return {
        "range %": 100 * float((rng / df["close"]).mean()),
        "close location": float(((df["close"] - df["low"]) / rng).mean()),
        "close at high/low": float(((df["close"] == df["high"]) | (df["close"] == df["low"])).mean()),
        "open = last close": float((np.abs(df["open"] / df["close"].shift(1) - 1) < 1e-6).mean()),
    }


def summary(tr):
    if tr.empty:
        return "0 trades"
    return (f"{len(tr)} trades, win {np.mean(tr.r > 0):.0%}, avg {tr.r.mean():+.2f}R, total {tr.r.sum():+.1f}R, "
            f"median target {tr.rr.median():.1f}R, targets over 5R {np.mean(tr.rr > 5):.0%}")


def with_epoch(df):
    df = df.copy()
    df["epoch"] = ((df.index - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).astype("int64")
    return df


yearly = {}
for m in PAIRS:
    y, _ = clean(from_yahoo(MARKETS[m][0]), CLASS.get(m, "forex"))
    y = with_epoch(y)
    d = get_candles(MARKETS[m][1], 86400, 5000, C.DERIV_APP_ID)
    d.index = d.index.tz_localize(None).normalize()
    start, end = max(y.index[0], d.index[0]), min(y.index[-1], d.index[-1])
    yo, do = y[(y.index >= start) & (y.index <= end)], d[(d.index >= start) & (d.index <= end)]
    both = yo["close"].pct_change().to_frame("y").join(do["close"].pct_change().to_frame("d"), how="inner").dropna()
    print(f"\n=== {m}: Deriv daily {d.index[0]:%Y-%m-%d}..{d.index[-1]:%Y-%m-%d} ({len(d)}), overlap {start:%Y-%m-%d}..{end:%Y-%m-%d}")
    print(f"  daily-move correlation Yahoo vs Deriv: {both.y.corr(both.d):.3f} over {len(both)} days")
    yr, dr = yo["close"].pct_change(), do["close"].pct_change()
    lags = {k: yr.shift(k).to_frame("y").join(dr.to_frame("d"), how="inner").dropna().corr().iloc[0, 1] for k in (-2, -1, 0, 1, 2)}
    wk = yo["close"].resample("W-FRI").last().pct_change().to_frame("y").join(
        do["close"].resample("W-FRI").last().pct_change().to_frame("d"), how="inner").dropna()
    print("  correlation with Yahoo shifted by k days: " + ", ".join(f"k={k}: {v:.2f}" for k, v in lags.items())
          + f" | weekly moves: {wk.y.corr(wk.d):.2f}")
    print(f"  last 3 closes Yahoo: {[round(x, 5) for x in yo['close'].tail(3)]} on {[f'{d:%m-%d}' for d in yo.index[-3:]]}; "
          f"Deriv: {[round(x, 5) for x in do['close'].tail(3)]} on {[f'{d:%m-%d}' for d in do.index[-3:]]}")
    for name, part in (("Yahoo", yo), ("Deriv", do)):
        print(f"  {name} candles: " + ", ".join(f"{k} {v:.3f}" for k, v in shape(part).items()))
    sp = SPREAD[CLASS.get(m, "forex")]
    print(f"  CRT D1 on Yahoo, overlap: {summary(trades(yo, sp))}")
    print(f"  CRT D1 on Deriv, overlap: {summary(trades(do, sp))}")
    tr = trades(y, sp)
    yearly[m] = tr.groupby(tr.date.dt.year).r.sum()
    sh = pd.DataFrame({yr: shape(g) for yr, g in y.groupby(y.index.year)}).T
    print("  Yahoo candle shape by year (close location / close at high-low / open = last close):")
    print("   " + " ".join(f"{yr}:{row['close location']:.2f}/{row['close at high/low']:.2f}/{row['open = last close']:.2f}"
                         for yr, row in sh.iterrows()))
print("\n=== CRT D1 on Yahoo forex, R per year (all 7 pairs added up)")
tot = pd.DataFrame(yearly).fillna(0).sum(axis=1)
print(" ".join(f"{int(yr)}:{v:+.0f}" for yr, v in tot.items()))
