"""Replays history candle by candle and scores every setup the bot would have sent.

  python backtest.py --symbol R_75
  python backtest.py --symbol frxXAUUSD --strategy crt
  python backtest.py --symbol frxEURUSD --strategy bible --luck 100 --spread 0.0001
"""
import argparse

import pandas as pd

import config as C
from bible import scan as bible_scan, settings_from
from data import get_candles
from detector import crt, smc_sweep
from luck import luck_check, luck_report


def simulate(df, i, s, max_hold):
    """Walk forward from candle i. If SL and TP are hit in the same candle, count it as a loss."""
    h, l, c = df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    risk = abs(s.entry - s.sl)
    sell = s.direction == "SELL"
    end = min(len(df), i + 1 + max_hold)
    for k in range(i + 1, end):
        if (sell and h[k] >= s.sl) or (not sell and l[k] <= s.sl):
            return -1.0, k
        if (sell and l[k] <= s.tp) or (not sell and h[k] >= s.tp):
            return s.rr, k
    k = end - 1
    return ((s.entry - c[k]) if sell else (c[k] - s.entry)) / risk, k   # timed out


def backtest(df, detect, warmup, max_hold=200):
    trades, busy_until = [], -1
    for i in range(warmup, len(df) - 1):
        if i <= busy_until:            # one trade at a time
            continue
        setups = detect(df.iloc[:i + 1])
        if not setups:
            continue
        s = setups[0]
        r, k = simulate(df, i, s, max_hold)
        trades.append((s, r))
        busy_until = k
    return trades


def backtest_setups(df, setups, warmup, max_hold=200):
    """Same as backtest(), for strategies that list every setup in one pass: [(candle index, Setup)]."""
    trades, busy_until = [], -1
    for i, s in setups:
        if i < warmup or i <= busy_until or i >= len(df) - 1:
            continue
        r, k = simulate(df, i, s, max_hold)
        trades.append((s, r))
        busy_until = k
    return trades


def with_costs(trades, spread):
    """Take the spread (price units, e.g. 0.0001 = 1 pip on EURUSD) off every trade, in R."""
    if not spread:
        return trades
    return [(s, r - spread / abs(s.entry - s.sl)) for s, r in trades]


def report(trades) -> str:
    if not trades:
        return "No trades found."
    rs = [r for _, r in trades]
    wins = sum(r > 0 for r in rs)
    eq, peak, dd = 0.0, 0.0, 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return (f"Trades: {len(rs)} · Wins: {wins} · Win rate: {wins / len(rs):.0%}\n"
            f"Total: {sum(rs):+.1f}R · Avg: {sum(rs) / len(rs):+.2f}R per trade · Max drawdown: {dd:.1f}R")


def strategy(symbol, name):
    """(timeframe in seconds, run) where run(df) returns the backtest trades."""
    if name == "smc":
        detect = lambda d: smc_sweep(d, symbol, C.SWING_N, C.LOOKBACK, C.MIN_RR, C.SL_BUFFER_ATR, C.MAX_RR)  # noqa: E731
        return C.LTF, lambda df: backtest(df, detect, 60)
    if name == "crt":
        detect = lambda d: crt(d, symbol, C.CRT_MIN_RR, C.CRT_SL_BUFFER_ATR, C.TREND_EMA)  # noqa: E731
        return C.HTF, lambda df: backtest(df, detect, 60)
    if name == "bible":
        return C.BIBLE_TF, lambda df: backtest_setups(df, bible_scan(df, symbol, **settings_from(C)), 60)
    raise ValueError(f"unknown strategy {name}")


def run_one(symbol, name, count, luck=0, spread=0.0, until=""):
    tf, run = strategy(symbol, name)
    df = get_candles(symbol, tf, count, C.DERIV_APP_ID)
    if until:                          # out-of-sample test: only candles before this date
        df = df[df.index < pd.Timestamp(until, tz="UTC")]
    span = f"{df.index[0]:%d %b %Y} to {df.index[-1]:%d %b %Y}" if len(df) else "no candles"
    text = f"{len(df)} candles ({span}). " + report(with_costs(run(df), spread))
    if luck and len(df) > 60:
        real, fake = luck_check(df, lambda d: [r for _, r in with_costs(run(d), spread)], luck)
        text += "\n" + luck_report(real, fake)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="ALL", help="a Deriv symbol, or ALL")
    ap.add_argument("--strategy", choices=["smc", "crt", "bible"], default="smc")
    ap.add_argument("--count", type=int, default=5000, help="candles to test (over 5000 is fetched in pages)")
    ap.add_argument("--luck", type=int, default=0, help="luck check: number of shuffled copies to test (0 = off)")
    ap.add_argument("--spread", type=float, default=0.0, help="cost per trade in price units (0 = none)")
    ap.add_argument("--until", default="", help="only use candles before this date, e.g. 2026-01-01")
    a = ap.parse_args()

    if a.symbol.upper() == "ALL":          # every market, every strategy (luck check skips the slow SMC)
        out = ["| Market | Strategy | Result |", "|---|---|---|"]
        for sym in C.SYMBOLS:
            for name in ("smc", "crt", "bible"):
                try:
                    res = run_one(sym, name, a.count, 0 if name == "smc" else a.luck, a.spread, a.until).replace("\n", " / ")
                except Exception as e:
                    res = f"error: {e}"
                print(sym, name, res)
                out.append(f"| {sym} | {name.upper()} | {res} |")
        _summary("\n".join(out))
        return
    res = run_one(a.symbol, a.strategy, a.count, a.luck, a.spread, a.until)
    print(res)
    _summary(f"**{a.symbol} {a.strategy.upper()}**\n\n{res}")


def _summary(text):
    """Write results to the GitHub Actions run page (readable on a phone)."""
    import os
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
