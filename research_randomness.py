"""Is a Deriv market predictable at all? (research script, not part of the bot)

For each market, about a year of H1 candles (and H4 for CRT):
1. MEMORY: do past moves say anything about the next ones?
   - Ljung-Box test on H1 returns, lags 1-10 (small p = the past predicts the future)
   - variance ratio VR(q): 1.0 = pure random walk, below 1 = mean-reverting, above 1 = trending
     (Lo-MacKinlay, robust to changing volatility; |z| > 2.6 = real at the 1% level)
2. PATTERNS: after each signal, does price move the way the pattern says?
   - CRT with the bot's exact rules (H4), pin bars and engulfing bars (H1)
   - average move over the next 1, 3 and 6 candles in ATRs, signed so + means the pattern worked
"""
import asyncio
import json
import os

import numpy as np
import pandas as pd
import websockets
from scipy import stats

import config as C
from data import URL, get_candles

FALLBACK = ["R_10", "R_25", "R_50", "R_75", "R_100", "1HZ10V", "1HZ25V", "1HZ50V", "1HZ75V", "1HZ100V",
            "BOOM500", "BOOM1000", "CRASH500", "CRASH1000", "stpRNG", "JD10", "JD25", "JD50", "JD75", "JD100"]
REFERENCE = ["frxEURUSD", "frxXAUUSD"]          # real markets, for comparison


def synthetic_symbols() -> list[str]:
    async def go():
        async with websockets.connect(URL, open_timeout=20, max_size=2**24) as ws:
            await ws.send(json.dumps({"active_symbols": "brief"}))
            return json.loads(await asyncio.wait_for(ws.recv(), 30))
    try:
        msg = asyncio.run(go())
        found = [s["symbol"] for s in msg.get("active_symbols", []) if s.get("market") == "synthetic_index"]
        if found:
            print(f"Deriv lists {len(found)} synthetic markets: {', '.join(found)}")
            return found[:45]
        print("active_symbols gave nothing:", str(msg)[:200])
    except Exception as e:
        print("active_symbols failed:", e)
    return FALLBACK


def variance_ratio(r: np.ndarray, q: int):
    """Lo-MacKinlay variance ratio with the heteroskedasticity-robust z statistic."""
    t, mu = len(r), r.mean()
    d = r - mu
    var1 = (d @ d) / (t - 1)
    rq = np.convolve(r, np.ones(q), "valid")
    m = q * (t - q + 1) * (1 - q / t)
    vr = ((rq - q * mu) ** 2).sum() / m / var1
    s2 = (d @ d) ** 2
    theta = sum((2 * (q - j) / q) ** 2 * t * ((d[j:] ** 2) @ (d[:-j] ** 2)) / s2 for j in range(1, q))
    return vr, (vr - 1) * np.sqrt(t) / np.sqrt(theta)


def ljung_box(r: np.ndarray, h: int = 10):
    t, d = len(r), r - r.mean()
    den = d @ d
    rho = np.array([(d[k:] @ d[:-k]) / den for k in range(1, h + 1)])
    qstat = t * (t + 2) * np.sum(rho ** 2 / (t - np.arange(1, h + 1)))
    return rho[0], stats.chi2.sf(qstat, h)


def signed_moves(df: pd.DataFrame, direction: np.ndarray, ks=(1, 3, 6)):
    """direction: +1 bullish signal, -1 bearish, 0 none. Returns {k: (n, mean ATRs, t)}."""
    c = df["close"].to_numpy(float)
    atr = pd.Series(df["high"].to_numpy(float) - df["low"].to_numpy(float)).rolling(14).mean().to_numpy()
    out = {}
    for k in ks:
        idx = np.flatnonzero((direction != 0) & (np.arange(len(c)) + k < len(c)) & (atr > 0))
        if len(idx) < 10:
            out[k] = (len(idx), np.nan, np.nan)
            continue
        mv = direction[idx] * (c[idx + k] - c[idx]) / atr[idx]
        out[k] = (len(idx), mv.mean(), mv.mean() / (mv.std(ddof=1) / np.sqrt(len(mv))))
    return out


def crt_direction(df: pd.DataFrame) -> np.ndarray:
    """The bot's CRT rules (sweep of the previous candle, close back inside, RR >= CRT_MIN_RR)."""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    ph, pl = np.r_[np.nan, h[:-1]], np.r_[np.nan, l[:-1]]
    buf = pd.Series(h - l).rolling(14).mean().to_numpy() * C.CRT_SL_BUFFER_ATR
    with np.errstate(invalid="ignore", divide="ignore"):
        inside = (pl < c) & (c < ph)
        sell = (h > ph) & inside & ((c - pl) / (h + buf - c) >= C.CRT_MIN_RR)
        buy = (l < pl) & inside & ((ph - c) / (c - (l - buf)) >= C.CRT_MIN_RR)
    return np.where(sell, -1, np.where(buy, 1, 0))


def candle_direction(df: pd.DataFrame) -> np.ndarray:
    """Pin bars and engulfing bars as defined in bible.py (pattern only, no trend/level filter)."""
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    rng, body = h - l, np.abs(c - o)
    up, lo = h - np.maximum(o, c), np.minimum(o, c) - l
    atr = pd.Series(rng).rolling(14).mean().to_numpy()
    o1, c1, b1 = np.r_[np.nan, o[:-1]], np.r_[np.nan, c[:-1]], np.r_[np.nan, body[:-1]]
    with np.errstate(invalid="ignore"):
        big = rng >= 0.5 * atr
        bull = (big & (lo >= 2 * body) & (lo >= 0.6 * rng) & (up <= 0.2 * rng)) | \
               ((c > o) & (c1 < o1) & (o <= c1) & (c >= o1) & (body > b1))
        bear = (big & (up >= 2 * body) & (up >= 0.6 * rng) & (lo <= 0.2 * rng)) | \
               ((c < o) & (c1 > o1) & (o >= c1) & (c <= o1) & (body > b1))
    return np.where(bull & ~bear, 1, np.where(bear & ~bull, -1, 0))


def fmt_moves(res):
    return "  ".join(f"{k}c {m:+.3f} (t {t:+.1f}, n {n})" if m == m else f"{k}c n/a" for k, (n, m, t) in res.items())


def main():
    syms = synthetic_symbols() + REFERENCE
    rows, flags, tests = [], [], 0
    for sym in syms:
        try:
            h1 = get_candles(sym, 3600, 9000, C.DERIV_APP_ID)
            h4 = get_candles(sym, 14400, 2500, C.DERIV_APP_ID)
        except Exception as e:
            print(f"{sym}: skipped ({e})")
            continue
        r = np.diff(np.log(h1["close"].to_numpy(float)))
        r = r[np.isfinite(r)]
        if len(r) < 500:
            print(f"{sym}: skipped (only {len(r)} H1 returns)")
            continue
        rho1, lb_p = ljung_box(r)
        vrs = {q: variance_ratio(r, q) for q in (2, 4, 8, 16)}
        crt = signed_moves(h4, crt_direction(h4))
        cnd = signed_moves(h1, candle_direction(h1))
        span = f"{h1.index[0]:%d %b %Y}-{h1.index[-1]:%d %b %Y}"
        print(f"\n=== {sym}  ({len(r)} H1 returns, {span})")
        print(f"memory: lag-1 autocorr {rho1:+.3f}, Ljung-Box p {lb_p:.3f}; " +
              ", ".join(f"VR({q}) {v:.3f} (z {z:+.1f})" for q, (v, z) in vrs.items()))
        print(f"CRT H4 next-candle moves (ATR, + = worked): {fmt_moves(crt)}")
        print(f"pin/engulf H1 next-candle moves:            {fmt_moves(cnd)}")

        sig = []
        tests += 1 + len(vrs)
        if lb_p < 0.01:
            sig.append(f"memory (Ljung-Box p {lb_p:.3f})")
        for q, (v, z) in vrs.items():
            if abs(z) > 2.58:
                sig.append(f"VR({q}) {v:.2f} z {z:+.1f} ({'trending' if v > 1 else 'mean-reverting'})")
        for name, res in (("CRT", crt), ("pin/engulf", cnd)):
            for k, (n, m, t) in res.items():
                if m == m:
                    tests += 1
                    if abs(t) > 2.58:
                        sig.append(f"{name} {k}c {m:+.3f} ATR (t {t:+.1f}) {'WORKS' if m > 0 else 'works BACKWARDS'}")
        rows.append((sym, len(r), rho1, lb_p, vrs[8][0], vrs[8][1], crt[3], cnd[3], sig))
        flags += [f"{sym}: {s}" for s in sig]

    lines = ["| Market | H1 returns | lag-1 autocorr | Ljung-Box p | VR(8) (z) | CRT next 3 H4 (t) | pin/engulf next 3 H1 (t) |",
             "|---|---|---|---|---|---|---|"]
    for sym, n, rho1, lb_p, vr8, z8, crt3, cnd3, sig in rows:
        lines.append(f"| {sym}{' *' if sym in REFERENCE else ''} | {n} | {rho1:+.3f} | {lb_p:.3f} | {vr8:.3f} ({z8:+.1f}) | "
                     f"{crt3[1]:+.3f} ({crt3[2]:+.1f}) | {cnd3[1]:+.3f} ({cnd3[2]:+.1f}) |")
    expected = tests * 0.01
    summary = "\n".join(lines) + (
        f"\n\n{len(rows)} markets, {tests} tests. Pure luck would flag about {expected:.1f} of them at the 1% level; "
        f"{len(flags)} flagged:\n" + ("\n".join(f"- {f}" for f in flags) if flags else "- none") +
        "\n\n* = real market, for comparison")
    print("\n" + summary)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write("## Is the market predictable?\n\n" + summary + "\n")


if __name__ == "__main__":
    main()
