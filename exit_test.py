"""TP1-only vs the live 50/50 (TP1 + runner) exit, on IDENTICAL Fib break signals. Demo research only.

Signals: exactly the live rules (fibbreak.py): strong candle >= 2x the 20-candle average, break by the
3rd+ candle in a row within 12 candles, stop at the 50% level, TP1 at 161.8, TP2 at 423.6, TP1 must pay
>= 1:1, only SELL on Boom and BUY on Crash. Every signal is taken (no one-at-a-time rule), so both exit
models trade the very same list.

Exit models:
  split  : the live one. Half closes at TP1, half at TP2. After TP1, the runner's stop moves to about
           breakeven at the bot's next check (8 s after the next M5 close), at a small loss like
           Deriv's minimum stop (BE_LOSS of the half's risk). 12-hour cutoff.
  tp1    : the whole position closes at TP1, same stop, same 12-hour cutoff.

Two kinds of test:
  M5, one year: stops filled at the level (best case) or at the worst price of that candle (worst case).
  Ticks, last DAYS days: the real price path. Entry = first tick 10 s after the candle close (live entry
  delay), stop and targets set as distances from that fill (as the live $ amounts are), and a stop fills
  at the first tick past it, so spikes that jump the stop cost what they really cost. A multiplier
  contract can't lose more than its stake: the loss per contract is capped at stake / planned loss,
  using the live sizing rule (largest of x100..x500 with multiplier x distance / price <= 0.5).
Costs: 0.01% of price per round trip on every trade (Deriv's target spread for Boom/Crash), in R.
"""
import argparse
import asyncio
import json
import sys
import time

import numpy as np
import pandas as pd
import websockets

from data import URL
from fib_test import candles
import fibbreak

COST = 0.0001
HOLD = 12 * 3600
BE_LOSS = 0.12            # runner's "breakeven" stop = this fraction of the half's risk (Deriv's minimum)
DELAY = 10                # seconds from candle close to fill
MULTS = [100, 200, 300, 400, 500]


# ---------- signals (identical for both exits) ----------

def signals(df, sym):
    drift = "SELL" if sym.startswith("BOOM") else "BUY"
    o, h, l, c = (df[x].to_numpy(float) for x in ("open", "high", "low", "close"))
    ep = df["epoch"].to_numpy()
    rng = h - l
    avg = pd.Series(rng).rolling(fibbreak.LOOK).mean().shift(1).to_numpy()
    out = {}
    for i in np.flatnonzero(rng >= 2.0 * np.nan_to_num(avg, nan=np.inf)):
        g = r = 0
        for j in range(i + 1, min(len(c), i + 1 + fibbreak.WINDOW)):
            g = g + 1 if c[j] > o[j] else 0
            r = r + 1 if c[j] < o[j] else 0
            side = "SELL" if (c[j] < l[i] and r >= fibbreak.RUN) else "BUY" if (c[j] > h[i] and g >= fibbreak.RUN) else None
            if not side:
                continue
            if side == drift and j not in out:            # live: first strong candle found wins
                lv = fibbreak.levels(side, h[i], l[i], "50")
                e = c[j]
                past = e <= lv["tp1"] if side == "SELL" else e >= lv["tp1"]
                risk = abs(e - lv["sl"])
                if not past and risk > 0 and abs(lv["tp1"] - e) / risk >= 1.0:
                    out[j] = dict(j=j, epoch=int(ep[j]), side=side, e=e, risk=risk,
                                  d1=abs(lv["tp1"] - e), d2=abs(lv["tp2"] - e))
            break
    return [out[k] for k in sorted(out)]


def cap(e, risk):
    ok = [m for m in MULTS if m * risk / e <= 0.5]
    return e / (max(ok) * risk) if ok else 2.0      # stake / planned loss of one contract


# ---------- M5 simulation ----------

def sim_m5(df, s, mode, worst):
    h, l, c = (df[x].to_numpy(float) for x in ("high", "low", "close"))
    sell = s["side"] == "SELL"
    e, R, j = s["e"], s["risk"], s["j"]
    adverse = lambda k: ((h[k] - e) if sell else (e - l[k])) / R       # in R, + = against us
    fav = lambda k: ((e - l[k]) if sell else (h[k] - e)) / R
    r1, r2 = s["d1"] / R, s["d2"] / R
    cp = cap(e, R)
    end = min(len(c), j + 1 + HOLD // 300)
    stage, half1, k = 0, 0.0, j
    for k in range(j + 1, end):
        if stage == 0:
            if adverse(k) >= 1:
                loss = min(adverse(k) if worst else 1.0, cp)
                return -loss, k
            if fav(k) >= r1:
                if mode == "tp1":
                    return r1, k
                half1, stage = r1, 1
                if fav(k) >= r2:
                    return 0.5 * r1 + 0.5 * r2, k
                be_from = k + 1                          # next check
                continue
        else:
            if k >= be_from and adverse(k) >= -0 + BE_LOSS:
                loss = min(adverse(k) if worst else BE_LOSS, cp)
                return 0.5 * half1 - 0.5 * loss, k
            if k < be_from and adverse(k) >= 1:
                return 0.5 * half1 - 0.5 * min(adverse(k) if worst else 1.0, cp), k
            if fav(k) >= r2:
                return 0.5 * half1 + 0.5 * r2, k
    mtm = (((e - c[k]) if sell else (c[k] - e)) / R)
    return (mtm if stage == 0 or mode == "tp1" else 0.5 * half1 + 0.5 * mtm), k


# ---------- ticks ----------

async def _ticks(sym, start, stop):
    """All ticks between start and stop (epoch seconds). Deriv only honours old history when a request
    gives BOTH start and end (end alone silently returns the latest ticks), so walk forward in windows."""
    times, prices, ws = [], [], None
    for s0 in range(start, stop, 1800):
        s1 = min(stop, s0 + 1799)
        for attempt in range(8):
            try:
                if ws is None:
                    ws = await websockets.connect(URL, open_timeout=20, max_size=2**24)
                await ws.send(json.dumps({"ticks_history": sym, "style": "ticks", "count": 5000,
                                          "start": str(s0), "end": str(s1)}))
                m = json.loads(await asyncio.wait_for(ws.recv(), 30))
                if "error" in m:
                    raise RuntimeError(m["error"].get("message"))
                break
            except Exception as ex:
                print(f"  ticks retry {attempt + 1}: {ex}", file=sys.stderr)
                try:
                    if ws:
                        await ws.close()
                except Exception:
                    pass
                ws = None
                await asyncio.sleep(2 + 3 * attempt)
        else:
            raise RuntimeError("tick download failed")
        t, p = m["history"]["times"], m["history"]["prices"]
        if t:
            t = np.array(t, dtype=np.int64)
            if t[0] < s0 - 5 or t[-1] > s1 + 5:            # never accept a page from the wrong window
                raise RuntimeError(f"Deriv returned ticks outside {s0}-{s1}")
            times.append(t); prices.append(np.array(p, dtype=float))
    if ws:
        await ws.close()
    T = np.concatenate(times); P = np.concatenate(prices)
    T, idx = np.unique(T, return_index=True)
    P = P[idx]
    assert np.all(np.diff(T) > 0)
    return T, P


def sim_ticks(T, P, s, mode):
    sell = s["side"] == "SELL"
    t0 = s["epoch"] + 300 + DELAY
    a = np.searchsorted(T, t0)
    if a >= len(T) or T[-1] < t0 + 60:
        return None
    e, R = P[a], s["risk"]                     # live: $ stop/targets keep their distances from the fill
    b = np.searchsorted(T, t0 + HOLD)
    tt, pp = T[a + 1:b], P[a + 1:b]
    adv = ((pp - e) if sell else (e - pp)) / R
    fav = -adv
    r1, r2 = s["d1"] / R, s["d2"] / R
    cp = cap(e, R)
    stop = np.flatnonzero(adv >= 1)
    hit1 = np.flatnonzero(fav >= r1)
    first_stop = stop[0] if len(stop) else None
    first1 = hit1[0] if len(hit1) else None
    if first_stop is not None and (first1 is None or first_stop < first1):
        return -min(adv[first_stop], cp)
    if first1 is None:                          # 12-hour cutoff
        if T[-1] < t0 + HOLD:
            return None                          # still open at the end of the data
        return float(fav[-1]) if len(fav) else 0.0
    got1 = float(fav[first1])                   # TP fills at the tick that crossed it
    if mode == "tp1":
        return got1
    t1 = tt[first1]
    be_at = (int(t1 - 8) // 300 + 1) * 300 + 8      # the bot's next check
    rest = slice(first1 + 1, None)
    a2, f2, ts2 = adv[rest], fav[rest], tt[rest]
    for idx in np.flatnonzero((f2 >= r2) | (a2 >= 1) | ((ts2 >= be_at) & (a2 >= BE_LOSS))):
        if f2[idx] >= r2:
            return 0.5 * got1 + 0.5 * float(f2[idx])
        if ts2[idx] < be_at and a2[idx] < 1:
            continue
        return 0.5 * got1 - 0.5 * min(float(a2[idx]), cp)
    if T[-1] < t0 + HOLD:
        return None
    return 0.5 * got1 + 0.5 * (float(fav[-1]))


# ---------- reporting ----------

def metrics(rows):
    """rows: list of (entry epoch, R net)"""
    if not rows:
        return None
    rows = sorted(rows)
    r = np.array([x[1] for x in rows])
    eq = np.cumsum(r)
    dd = float(np.max(np.maximum.accumulate(np.r_[0, eq]) - np.r_[0, eq]))
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    se = r.std(ddof=1) / np.sqrt(len(r)) if len(r) > 1 else float("nan")
    return dict(n=len(r), win=(r > 0).mean() * 100, avg=r.mean(), lo=r.mean() - 1.96 * se, hi=r.mean() + 1.96 * se,
                pf=wins / losses if losses else float("inf"), net=r.sum(), dd=dd,
                avg_win=r[r > 0].mean() if (r > 0).any() else 0, avg_loss=r[r < 0].mean() if (r < 0).any() else 0,
                worst=r.min(), best=r.max())


def line(name, m):
    if not m:
        return f"  {name:28s} no trades"
    return (f"  {name:28s} n={m['n']:5d} win {m['win']:4.1f}% avgR {m['avg']:+.3f} [{m['lo']:+.3f},{m['hi']:+.3f}] "
            f"PF {m['pf']:.2f} net {m['net']:+8.1f}R (${m['net'] * 100:+,.0f} at $100/R) maxDD {m['dd']:6.1f}R "
            f"avgW {m['avg_win']:+.2f} avgL {m['avg_loss']:+.2f} worst {m['worst']:+.2f}")


def one(sym, days, live):
    df = candles(sym, 105000)
    sig = signals(df, sym)
    print(f"\n=== {sym}: {len(df)} M5 candles {df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d}, {len(sig)} signals")
    out = {}
    for mode in ("split", "tp1"):
        for worst in (False, True):
            key = f"m5 1y {mode} {'worst' if worst else 'best'}"
            out[key] = [(s["epoch"], sim_m5(df, s, mode, worst)[0] - COST * s["e"] / s["risk"]) for s in sig]
            print(line(key, metrics(out[key])))
    stop_t = int(df["epoch"].iloc[-1]) + 300
    start_t = stop_t - days * 86400
    recent = [s for s in sig if s["epoch"] >= start_t]
    t0 = time.time()
    T, P = asyncio.run(_ticks(sym, start_t, stop_t + 60))
    print(f"  ticks: {len(T):,} from {pd.to_datetime(T[0], unit='s'):%Y-%m-%d %H:%M} to "
          f"{pd.to_datetime(T[-1], unit='s'):%Y-%m-%d %H:%M} UTC ({time.time() - t0:.0f}s), {len(recent)} signals in window")
    done = {}
    for mode in ("split", "tp1"):
        key = f"ticks {days}d {mode}"
        rows = []
        for s in recent:
            r = sim_ticks(T, P, s, mode)
            if r is not None:
                rows.append((s["epoch"], r - COST * s["e"] / s["risk"]))
        out[key] = rows
        done[mode] = {e for e, _ in rows}
        print(line(key, metrics(rows)))
    both = done["split"] & done["tp1"]
    for mode in ("split", "tp1"):
        for worst in (False, True):
            key = f"m5 same {days}d {mode} {'worst' if worst else 'best'}"
            out[key] = [x for x in out[f"m5 1y {mode} {'worst' if worst else 'best'}"] if x[0] in both]
            print(line(key, metrics(out[key])))
    print("  live demo trades replayed on ticks (model R after costs vs the broker's actual R):")
    bysig = {s["epoch"]: s for s in sig}
    for t in live:
        if t["symbol"] != sym:
            continue
        ep = int(t["id"].split("|")[1])
        s_ = bysig.get(ep)
        if not s_:
            print(f"    {ep}: live trade not in the signal list")
            continue
        c = COST * s_["e"] / s_["risk"]
        m1, m2 = sim_ticks(T, P, s_, "split"), sim_ticks(T, P, s_, "tp1")
        f = lambda x: "open" if x is None else f"{x - c:+.2f}"
        print(f"    {pd.to_datetime(ep + 300, unit='s'):%m-%d %H:%M} UTC {t['side']}: actual {t['r']:+.2f}R | "
              f"model 50/50 {f(m1)} | model TP1-only {f(m2)}")
    sys.stdout.flush()
    return out


def compare(split, tp1, label):
    a, b = dict(split), dict(tp1)
    keys = sorted(set(a) & set(b))
    d = np.array([a[k] - b[k] for k in keys])
    flipped = sum(1 for k in keys if b[k] > 0 and a[k] < 0)
    tp2 = sum(1 for k in keys if a[k] > b[k] + 0.5)          # runner reached TP2 (big gain over TP1-only)
    print(f"  {label}: {len(keys)} same trades | 50/50 minus TP1-only: mean {d.mean():+.3f}R/trade, total {d.sum():+.1f}R | "
          f"TP1-only winners turned into 50/50 losers: {flipped} | runner reached TP2: {tp2}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", default="BOOM1000,BOOM500,CRASH1000,CRASH500")
    ap.add_argument("--days", type=int, default=21)
    a = ap.parse_args()
    try:
        live = json.load(open("trades.json"))["closed"]
    except Exception:
        live = []
    res = {sym: one(sym, a.days, live) for sym in a.symbols.split(",")}
    print("ROWS_JSON " + json.dumps({sym: {k: v for k, v in r.items() if not k.startswith("m5 1y")} for sym, r in res.items()}))
    keys = list(next(iter(res.values())).keys())
    for fam in ("BOOM", "CRASH", "ALL"):
        print(f"\n=== {fam} pooled")
        syms = [s for s in res if fam == "ALL" or s.startswith(fam)]
        for k in keys:
            print(line(k, metrics([x for s in syms for x in res[s][k]])))
        for tag in (f"ticks {a.days}d", "m5 1y"):
            sk = f"{tag} split" if tag.startswith("ticks") else f"{tag} split worst"
            tk = f"{tag} tp1" if tag.startswith("ticks") else f"{tag} tp1 worst"
            compare([x for s in syms for x in res[s][sk]], [x for s in syms for x in res[s][tk]], sk.replace(" split", ""))
            if tag == "m5 1y":
                compare([x for s in syms for x in res[s]["m5 1y split best"]],
                        [x for s in syms for x in res[s]["m5 1y tp1 best"]], "m5 1y best")


if __name__ == "__main__":
    main()
