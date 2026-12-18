"""Backtest of Libz's Boom/Crash Fibonacci break scalp (M5).

Rules (from his chart, 18 Dec 2026):
  1. A strong candle: its range (high - low) is at least K times the average range of the
     20 candles before it.
  2. Fib on the strong candle: 0 at one end, 100 at the other.
  3. Break: within the next 12 candles, a candle closes beyond the strong candle's low (SELL)
     or high (BUY) while it is the 3rd or later candle in a row of that colour.
  4. Enter at that close. Half off at the 161.8 extension (TP1), the rest at 423.6 (TP2).
     After TP1 the stop moves to entry.
  5. Stop: variant "0" = the far end of the strong candle; variant "50" = the 50% level.
  One trade at a time per market. If the stop and a target are hit in the same candle, the
  stop counts first. A trade still open after 144 candles (12 hours) closes at market.

Costs: 0.01% of price per trade, Deriv's own target spread for Boom/Crash on MT5
(deriv.com/markets/derived-indices/synthetic-indices). Results are in R (1R = the risk).
"""
import argparse
import asyncio
import json
import sys
import time

import numpy as np
import pandas as pd

from data import _fetch
from luck import shuffle_candles

COST = 0.0001
LOOK = 20        # candles for the average range
WINDOW = 12      # candles after the strong one to wait for the break
RUN = 3          # candles in a row
HOLD = 144       # 12 hours of M5
TP1, TP2 = 1.618, 4.236


def candles(symbol, count, gran=300):
    """Pages back in time with retries (Deriv rate-limits fast clients)."""
    pages, end, have, oldest = [], "latest", 0, None
    while have < count:
        for attempt in range(8):
            try:
                msg = asyncio.run(_fetch(symbol, gran, 2000, "1089", end))
            except Exception as e:                       # network hiccup
                msg = {"error": {"message": str(e), "code": "net"}}
            err = msg.get("error")
            if not err or "rate" not in str(err).lower() and err.get("code") != "net":
                break
            time.sleep(2 + 3 * attempt)
        if "error" in msg:
            if pages:
                break
            raise RuntimeError(f"{symbol}: {msg['error']}")
        page = pd.DataFrame(msg.get("candles") or [])
        if page.empty:
            break
        page["epoch"] = page["epoch"].astype(int)
        first = int(page["epoch"].min())
        if oldest is not None and first >= oldest:
            break
        pages.append(page)
        have, oldest = have + len(page), first
        end = str(first - 1)
        time.sleep(0.3)
    df = pd.concat(pages).drop_duplicates("epoch").sort_values("epoch").tail(count)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(float)
    df.index = pd.to_datetime(df["epoch"], unit="s", utc=True)
    return df[["epoch", "open", "high", "low", "close"]].iloc[:-1]


def run(df, k=2.0, stop="0", detail=False, gap=False, allow=None):
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    n = len(c)
    rng = h - l
    avg = pd.Series(rng).rolling(LOOK).mean().shift(1).to_numpy()
    strong = np.flatnonzero(rng >= k * np.nan_to_num(avg, nan=np.inf))
    green, red = c > o, c < o
    trades, busy = [], -1
    for i in strong:
        if i <= busy or i + 1 >= n:
            continue
        hi, lo, R = h[i], l[i], rng[i]
        g = r = 0
        side = j_hit = None
        for j in range(i + 1, min(n - 1, i + 1 + WINDOW)):
            g = g + 1 if green[j] else 0
            r = r + 1 if red[j] else 0
            if c[j] < lo and r >= RUN:
                side, j_hit = "SELL", j
                break
            if c[j] > hi and g >= RUN:
                side, j_hit = "BUY", j
                break
        if side is None:
            continue
        j, e = j_hit, c[j_hit]
        if side == "SELL":
            lvl = lambda x: hi - x * R
            sl = hi if stop == "0" else lvl(0.5)
            t1, t2 = lvl(TP1), lvl(TP2)
            risk = sl - e
            if e <= t1 or risk <= 0:
                continue
            r1, r2 = (e - t1) / risk, (e - t2) / risk
        else:
            lvl = lambda x: lo + x * R
            sl = lo if stop == "0" else lvl(0.5)
            t1, t2 = lvl(TP1), lvl(TP2)
            risk = e - sl
            if e >= t1 or risk <= 0:
                continue
            r1, r2 = (t1 - e) / risk, (t2 - e) / risk
        sell = side == "SELL"
        if allow is not None and not allow(i, j, side, r1):
            continue
        stage, res, end = 0, None, min(n, j + 1 + HOLD)
        k_ = j
        for k_ in range(j + 1, end):
            hk, lk = h[k_], l[k_]
            if stage == 0:
                if (hk >= sl) if sell else (lk <= sl):
                    res = -((hk - e) / risk if sell else (e - lk) / risk) if gap else -1.0
                    res = min(res, -1.0)
                    break
                if (lk <= t1) if sell else (hk >= t1):
                    stage = 1
                    if (lk <= t2) if sell else (hk >= t2):
                        res = 0.5 * r1 + 0.5 * r2
                        break
                    continue
            else:
                if (hk >= e) if sell else (lk <= e):
                    worst = ((e - hk) if sell else (lk - e)) / risk if gap else 0.0
                    res = 0.5 * r1 + 0.5 * min(worst, 0.0)
                    break
                if (lk <= t2) if sell else (hk >= t2):
                    res = 0.5 * r1 + 0.5 * r2
                    break
        if res is None:                                  # timed out
            mtm = ((e - c[k_]) if sell else (c[k_] - e)) / risk
            res = mtm if stage == 0 else 0.5 * r1 + 0.5 * mtm
        cost = COST * e / risk
        trades.append((int(df["epoch"].iloc[j]), side, res, res - cost, cost))
        busy = k_
    if detail:
        return trades
    return [t[3] for t in trades]


def summary(tr):
    if not tr:
        return "0 trades"
    g = np.array([t[2] for t in tr]); net = np.array([t[3] for t in tr]); cost = np.array([t[4] for t in tr])
    win = (net > 0).mean() * 100
    return (f"{len(tr):5d} trades | win {win:4.1f}% | gross {g.sum():+8.1f}R | "
            f"cost {cost.mean():.2f}R/trade | net {net.sum():+8.1f}R ({net.mean():+.3f}R/trade)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BOOM1000,CRASH1000,BOOM500,CRASH500,BOOM300N,CRASH300N")
    ap.add_argument("--count", type=int, default=105000)
    ap.add_argument("--shuffles", type=int, default=200)
    ap.add_argument("--years", action="store_true", help="also break results down by quarter, drift side only")
    a = ap.parse_args()
    variants = [(2.0, "0"), (2.0, "50"), (3.0, "0"), (3.0, "50")]
    for sym in a.symbols.split(","):
        try:
            df = candles(sym, a.count)
        except Exception as e:
            print(f"\n=== {sym}: no data ({e})"); continue
        days = (df.index[-1] - df.index[0]).days
        print(f"\n=== {sym} M5: {len(df)} candles, {df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d} ({days} days)")
        half = len(df) // 2
        print(f"    price {df['close'].iloc[0]:.1f} -> {df['close'].iloc[-1]:.1f} "
              f"({(df['close'].iloc[-1] / df['close'].iloc[0] - 1) * 100:+.1f}%)")
        if a.years:
            drift = "SELL" if sym.startswith("BOOM") else "BUY"
            for k, stop in [(2.0, "50"), (3.0, "50")]:
                tr = [t for t in run(df, k, stop, detail=True) if t[1] == drift]
                q = pd.Series([t[3] for t in tr], index=pd.to_datetime([t[0] for t in tr], unit="s"))
                print(f"\n  [{drift} only, strong>={k:.0f}x, stop at {stop}] {summary(tr)}")
                trg = [t for t in run(df, k, stop, detail=True, gap=True) if t[1] == drift]
                print(f"   if spikes jump the stop (filled at the candle's worst price): {summary(trg)}")
                g = q.groupby(q.index.to_period("Q"))
                px = df["close"].groupby(df.index.tz_localize(None).to_period("Q"))
                for per, v in g:
                    move = (px.get_group(per).iloc[-1] / px.get_group(per).iloc[0] - 1) * 100 if per in px.groups else float("nan")
                    print(f"     {per}: {len(v):4d} trades  net {v.sum():+7.1f}R  ({v.mean():+.3f}R/trade)   index moved {move:+.1f}%")
            sys.stdout.flush()
            continue
        for k, stop in variants:
            tag = f"strong>={k:.0f}x avg, stop at {stop}"
            tr = run(df, k, stop, detail=True)
            a1 = run(df.iloc[:half], k, stop, detail=True)
            a2 = run(df.iloc[half:], k, stop, detail=True)
            sells = [t for t in tr if t[1] == "SELL"]; buys = [t for t in tr if t[1] == "BUY"]
            real = sum(t[3] for t in tr)
            fake = [sum(run(shuffle_candles(df, 100 + s), k, stop)) for s in range(a.shuffles)]
            p = (sum(f >= real for f in fake) + 1) / (len(fake) + 1)
            ok = (sum(t[3] for t in a1) > 0 and sum(t[3] for t in a2) > 0 and p <= 0.05 and len(tr) >= 30)
            print(f"\n  [{tag}]  {'PASS' if ok else 'FAIL'}")
            print(f"    all     : {summary(tr)}")
            print(f"    1st half: {summary(a1)}")
            print(f"    2nd half: {summary(a2)}")
            print(f"    sells   : {summary(sells)}")
            print(f"    buys    : {summary(buys)}")
            print(f"    luck    : p = {p:.2f} (median shuffle {np.median(fake):+.1f}R, best {max(fake):+.1f}R)")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
