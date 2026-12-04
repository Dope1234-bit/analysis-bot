"""Finds the bot's most recent setups on the live markets, marks each chart and writes up what happened.

  python showcase.py --n 5     # writes showcase/*.png and showcase/README.md
"""
import argparse
import os
from datetime import datetime, timezone

import matplotlib

matplotlib.use("Agg")
import mplfinance as mpf  # noqa: E402

import config as C  # noqa: E402
from backtest import simulate  # noqa: E402
from data import get_candles  # noqa: E402
from detector import crt, smc_sweep  # noqa: E402

OUT = "showcase"


def fmt(x):
    return f"{x:.5f}" if abs(x) < 10 else f"{x:.2f}"


def collect(df, detect, warmup, sym, strat):
    found, busy = [], -1
    for i in range(warmup, len(df) - 1):
        if i <= busy:
            continue
        ss = detect(df.iloc[:i + 1])
        if ss:
            r, k = simulate(df, i, ss[0], 200)
            found.append(dict(sym=sym, strat=strat, s=ss[0], i=i, k=k, r=r, df=df))
            busy = k
    return found


def explain(t):
    s, df = t["s"], t["df"]
    when = datetime.fromtimestamp(int(df.epoch.iloc[t["i"]]), timezone.utc).strftime("%d %b %H:%M UTC")
    tf = "M15" if t["strat"] == "SMC Sweep" else "H4"
    held = t["k"] - t["i"]
    side = "high" if s.direction == "SELL" else "low"
    if t["strat"] == "SMC Sweep":
        why = (f"Price formed a swing {side} at {fmt(s.key_level)}, then broke structure the other way through "
               f"{fmt(s.choch_level)} (CHoCH). It came back, wicked past {fmt(s.key_level)} to grab the stops sitting there, "
               f"and closed back inside: liquidity sweep. Target is the liquidity on the other side of the range.")
    else:
        why = (f"The H4 candle traded past the previous candle's {side} ({fmt(s.key_level)}), took the liquidity, "
               f"then closed back inside that candle's range. CRT says price now goes for the other side of the range.")
    if t["r"] == s.rr:
        res = f"✅ **TP hit: +{t['r']:.1f}R** after {held} candles"
    elif t["r"] == -1.0:
        res = f"❌ **SL hit: −1R** after {held} candles"
    elif t["k"] >= len(df) - 1:
        res = f"⏳ **Still open: {t['r']:+.1f}R so far**"
    else:
        res = f"⏹ **Closed after 200 candles: {t['r']:+.1f}R**"
    return (f"### {s.direction} {t['sym']}: {t['strat']} ({tf}), {when}\n"
            f"{why}\n\n"
            f"- Entry {fmt(s.entry)} · SL {fmt(s.sl)} · TP {fmt(s.tp)} · RR 1:{s.rr:.1f}\n"
            f"- Result: {res}\n")


def draw(t, path):
    s, df = t["s"], t["df"]
    a, b = max(0, t["i"] - 90), min(len(df), t["k"] + 8)
    d = df.iloc[a:b][["open", "high", "low", "close"]].rename(columns=str.capitalize)
    lines, colors = [s.entry, s.sl, s.tp, s.key_level], ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e"]
    if s.choch_level is not None:
        lines.append(s.choch_level)
        colors.append("#9467bd")
    mpf.plot(
        d, type="candle", style="charles", figsize=(10, 6),
        hlines=dict(hlines=lines, colors=colors, linestyle="--", linewidths=1.2),
        vlines=dict(vlines=[df.index[t["i"]], df.index[min(t["k"], len(df) - 1)]],
                    colors=["#1f77b4", "#555555"], linestyle=":", linewidths=1),
        title=f"{t['sym']} {t['strat']} {s.direction}  |  result {t['r']:+.1f}R",
        savefig=dict(fname=path, dpi=110, bbox_inches="tight"),
    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    a = ap.parse_args()
    trades = []
    for sym in dict.fromkeys(C.SMC_SYMBOLS + C.CRT_SYMBOLS):
        if sym in C.SMC_SYMBOLS:
            df = get_candles(sym, C.LTF, 5000, C.DERIV_APP_ID)
            trades += collect(df, lambda d, s=sym: smc_sweep(d, s, C.SWING_N, C.LOOKBACK, C.MIN_RR, C.SL_BUFFER_ATR, C.MAX_RR),
                              60, sym, "SMC Sweep")
        if sym in C.CRT_SYMBOLS:
            df = get_candles(sym, C.HTF, 5000, C.DERIV_APP_ID)
            trades += collect(df, lambda d, s=sym: crt(d, s, C.CRT_MIN_RR, C.CRT_SL_BUFFER_ATR, C.TREND_EMA), 60, sym, "CRT")
    trades.sort(key=lambda t: int(t["df"].epoch.iloc[t["i"]]), reverse=True)
    latest = {}                                   # newest setup from each market + strategy first, for variety
    for t in trades:
        latest.setdefault((t["sym"], t["strat"]), t)
    pick = list(latest.values())[:a.n]
    pick += [t for t in trades if t not in pick][:a.n - len(pick)]
    pick.sort(key=lambda t: int(t["df"].epoch.iloc[t["i"]]), reverse=True)
    os.makedirs(OUT, exist_ok=True)
    for f in os.listdir(OUT):
        os.remove(os.path.join(OUT, f))
    md = ["# Latest bot setups\n",
          "Lines: blue = entry, red = SL, green = TP, orange = swept level, purple = CHoCH. "
          "Dotted lines mark entry and exit.\n"]
    for n, t in enumerate(pick, 1):
        img = f"{n}_{t['sym']}_{t['strat'].replace(' ', '')}.png"
        draw(t, os.path.join(OUT, img))
        md.append(explain(t) + f"\n![chart]({img})\n")
        print(explain(t))
    open(os.path.join(OUT, "README.md"), "w").write("\n".join(md))


if __name__ == "__main__":
    main()
