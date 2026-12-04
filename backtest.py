"""Replays history candle by candle and scores every setup the bot would have sent.

  python backtest.py --symbol R_75
  python backtest.py --symbol frxXAUUSD --strategy crt
"""
import argparse

import config as C
from data import get_candles
from detector import crt, smc_sweep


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="ALL", help="a Deriv symbol, or ALL")
    ap.add_argument("--strategy", choices=["smc", "crt"], default="smc")
    ap.add_argument("--count", type=int, default=5000)
    a = ap.parse_args()

    if a.symbol.upper() == "ALL":          # every market, both strategies
        out = ["| Market | Strategy | Result |", "|---|---|---|"]
        for sym in C.SYMBOLS:
            for strat in ("smc", "crt"):
                try:
                    res = run_one(sym, strat, a.count).replace("\n", " / ")
                except Exception as e:
                    res = f"error: {e}"
                print(sym, strat, res)
                out.append(f"| {sym} | {strat.upper()} | {res} |")
        _summary("\n".join(out))
        return
    res = run_one(a.symbol, a.strategy, a.count)
    print(res)
    _summary(f"**{a.symbol} {a.strategy.upper()}**\n\n{res}")


def _summary(text):
    """Write results to the GitHub Actions run page (readable on a phone)."""
    import os
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


def run_one(symbol, strategy, count):
    class a:  # noqa: N801
        pass
    a.symbol, a.strategy, a.count = symbol, strategy, count
    if a.strategy == "smc":
        df = get_candles(a.symbol, C.LTF, a.count, C.DERIV_APP_ID)
        detect = lambda d: smc_sweep(d, a.symbol, C.SWING_N, C.LOOKBACK, C.MIN_RR, C.SL_BUFFER_ATR, C.MAX_RR)  # noqa: E731
        warmup = 60
    else:
        df = get_candles(a.symbol, C.HTF, a.count, C.DERIV_APP_ID)
        detect = lambda d: crt(d, a.symbol, C.CRT_MIN_RR, C.CRT_SL_BUFFER_ATR, C.TREND_EMA)  # noqa: E731
        warmup = 60
    trades = backtest(df, detect, warmup)
    return f"{len(df)} candles. " + report(trades)


if __name__ == "__main__":
    main()
