"""The survey: every strategy on every market, each checked twice against luck.

Each market's candles are split in two. FOUND = the first half, UNSEEN = the second half.
Every strategy runs on each half separately (costs taken off), and each half gets its own luck
check: the same candles shuffled 200 times (trends and patterns destroyed, sizes kept).

A strategy/market PASSES only if, in BOTH halves: it made money after costs, beat at least 95% of
its shuffles, and took at least 20 trades. Testing ~160 pairs this way, luck alone would pass
about 160 x 5% x 5% = 0.4 of them, so one pass is a maybe; several strong ones would be news.

  Deriv (about a year of candles): CRT on H4, Bible on H1 (D1 trend), SMC sweep on M15.
  Yahoo (20-37 years of daily candles): CRT, Bible (weekly trend), SMC sweep, breakout, momentum.

Yahoo's daily FOREX candles don't match real broker candles: against Deriv's daily candles each one is
dated a day late, and since about 2011 none opens at the previous close (Deriv's do about half the time).
Candle-pattern rules read exactly these details: on Yahoo's forex candles CRT "won" in all 7 pairs, while
on Deriv's candles for the same days it lost in all 7 (survey_check.py, survey-check branch). So on Yahoo
forex only the slow rules run (breakout and momentum, which use closes days or months apart).

  python survey.py --group 0 --out results          # one GitHub job runs one group of markets
  python survey.py --report results                 # the league table
"""
import argparse
import glob
import json
import os
import time
import zlib
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import config as C
from backtest import simulate
from bible import scan as bible_scan, settings_from
from detector import Setup, smc_sweep
from luck import shuffle_candles
from origin import origin_all
from trend import breakout, momentum

HOLD = 0.03                                     # overnight / swap cost, fraction of position per year
SPREAD = {"synthetic": 0.0002, "forex": 0.0001, "metal": 0.0003, "index": 0.0002, "energy": 0.0005}
SPLIT_DAILY = pd.Timestamp("2013-01-01")        # Yahoo: FOUND = before 2013, UNSEEN = 2013 on
MIN_TRADES = 20

DERIV = {s: "synthetic" for s in ("R_10", "R_25", "R_50", "R_75", "R_100", "1HZ10V", "1HZ25V", "1HZ50V",
                                  "1HZ75V", "1HZ100V", "BOOM500", "BOOM1000", "CRASH500", "CRASH1000",
                                  "stpRNG", "JD10", "JD25", "JD50", "JD75", "JD100")}
DERIV.update({s: "forex" for s in ("frxEURUSD", "frxGBPUSD", "frxUSDJPY", "frxAUDUSD", "frxUSDCAD",
                                   "frxUSDCHF", "frxNZDUSD")})
DERIV.update({"frxXAUUSD": "metal", "frxXAGUSD": "metal"})
DERIV.update({s: "index" for s in ("OTC_SPC", "OTC_NDX", "OTC_DJI", "OTC_GDAXI", "OTC_FTSE", "OTC_N225")})
PER_GROUP = 4


def groups() -> list[list[tuple[str, str]]]:
    """Markets split into GitHub jobs: [(source, market), ...] per job."""
    from history import MARKETS
    items = [("deriv", m) for m in DERIV] + [("yahoo", m) for m in MARKETS]
    return [items[k:k + PER_GROUP] for k in range(0, len(items), PER_GROUP)]


# ---------- fast scanners: exactly the bot's detectors, run over a whole history at once ----------

def crt_scan(df: pd.DataFrame, symbol: str, min_rr=C.CRT_MIN_RR, sl_buffer_atr=C.CRT_SL_BUFFER_ATR):
    """Same as detector.crt (trend filter off) on every candle. [(candle index, Setup)]"""
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    epochs = df["epoch"].to_numpy()
    buf = pd.Series(h - l).rolling(14).mean().to_numpy() * sl_buffer_atr
    ph, pl = np.r_[np.nan, h[:-1]], np.r_[np.nan, l[:-1]]
    with np.errstate(invalid="ignore", divide="ignore"):
        inside = (pl < c) & (c < ph)
        rr_s = (c - pl) / (h + buf - c)
        rr_b = (ph - c) / (c - (l - buf))
        sell = (h > ph) & inside & (rr_s >= min_rr)
        buy = (l < pl) & inside & (rr_b >= min_rr)
    out = []
    for i in np.flatnonzero(sell | buy):
        if i < 15:                                 # detector.crt needs 16 candles
            continue
        if sell[i]:
            s = Setup(symbol, "CRT", "SELL", c[i], h[i] + buf[i], pl[i], rr_s[i], ph[i], None, int(epochs[i]))
        else:
            s = Setup(symbol, "CRT", "BUY", c[i], l[i] - buf[i], ph[i], rr_b[i], pl[i], None, int(epochs[i]))
        out.append((int(i), s))
    return out


def smc_scan(df: pd.DataFrame, symbol: str, n=C.SWING_N, lookback=C.LOOKBACK, min_rr=C.MIN_RR,
             sl_buffer_atr=C.SL_BUFFER_ATR, max_rr=C.MAX_RR):
    """Same as detector.smc_sweep on every candle. A setup needs the candle to poke past the highest
    high (or lowest low) of its look-back window and close back inside, so only those candles are checked."""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    hi = pd.Series(h).rolling(lookback - 1, min_periods=1).max().shift(1).to_numpy()
    lo = pd.Series(l).rolling(lookback - 1, min_periods=1).min().shift(1).to_numpy()
    with np.errstate(invalid="ignore"):
        cand = ((h > hi) & (c < hi)) | ((l < lo) & (c > lo))
    out = []
    for i in np.flatnonzero(cand):
        found = smc_sweep(df.iloc[max(0, i - lookback + 1):i + 1], symbol, n, lookback, min_rr, sl_buffer_atr, max_rr)
        if found:
            out.append((int(i), found[0]))
    return out


def bible_daily(df: pd.DataFrame, symbol: str):
    """The Bible rules on daily candles with a weekly trend (weeks starting Monday)."""
    d = df.copy()
    d["epoch"] = d["epoch"] + 3 * 86400            # epoch weeks start on a Thursday; this makes them Monday
    s = settings_from(C)
    s.update(tf=86400, htf=7 * 86400)
    return bible_scan(d, symbol, **s)


# ---------- scoring ----------

def pattern_trades(df: pd.DataFrame, setups, spread: float, warmup=60, max_hold=200):
    """One trade at a time, exactly like backtest.backtest_setups. [(R before costs, R after costs)]"""
    out, busy, t = [], -1, df.index
    for i, s in setups:
        if i < warmup or i <= busy or i >= len(df) - 1:
            continue
        r, k = simulate(df, i, s, max_hold)
        days = (t[k] - t[i]).total_seconds() / 86400
        cost = (spread * s.entry + HOLD * days / 365 * s.entry) / abs(s.entry - s.sl)
        out.append((r, r - cost))
        busy = k
    return out


def strategies(source: str, symbol: str, cls: str) -> dict:
    """name -> (timeframe in seconds, function(candles) -> [(R before costs, R after costs)])"""
    sp = SPREAD[cls]
    if source == "deriv":
        bs = settings_from(C)
        return {
            "CRT H4": (14400, lambda d: pattern_trades(d, crt_scan(d, symbol), sp)),
            "Bible H1": (3600, lambda d: pattern_trades(d, bible_scan(d, symbol, **bs), sp)),
            "SMC M15": (900, lambda d: pattern_trades(d, smc_scan(d, symbol), sp)),
            "Origin M15": (900, lambda d: pattern_trades(d, origin_all(d, symbol), sp)),
            "Origin H1": (3600, lambda d: pattern_trades(d, origin_all(d, symbol), sp)),
            "Origin H4": (14400, lambda d: pattern_trades(d, origin_all(d, symbol), sp)),
        }
    slow = {
        "Breakout D1": (86400, lambda d: [(t.r_gross, t.r) for t in breakout(d, sp, HOLD)]),
        "Momentum": (86400, lambda d: (lambda m: list(zip(m["r_gross"], m["r"])))(momentum(d, sp, HOLD))),
    }
    if cls == "forex":                             # see the note at the top: no candle patterns on these
        return slow
    return {
        "CRT D1": (86400, lambda d: pattern_trades(d, crt_scan(d, symbol), sp)),
        "Bible D1": (86400, lambda d: pattern_trades(d, bible_daily(d, symbol), sp)),
        "SMC D1": (86400, lambda d: pattern_trades(d, smc_scan(d, symbol), sp)),
        "Origin D1": (86400, lambda d: pattern_trades(d, origin_all(d, symbol), sp)),
        **slow,
    }


def evaluate(task) -> dict:
    """One strategy on one half of one market, with its luck check."""
    source, market, cls, name, stage, df, shuffles = task
    fn = strategies(source, market, cls)[name][1]
    t0 = time.time()
    res = fn(df)
    net = float(sum(r for _, r in res))
    seed = zlib.crc32(f"{market}|{name}|{stage}".encode())
    fake = np.array([sum(r for _, r in fn(shuffle_candles(df, seed + k, keep_gaps=True))) for k in range(shuffles)])
    return {
        "source": source, "market": market, "class": cls, "strategy": name, "stage": stage,
        "from": f"{df.index[0]:%Y-%m-%d}", "to": f"{df.index[-1]:%Y-%m-%d}", "candles": len(df),
        "trades": len(res), "wins": int(sum(r > 0 for _, r in res)),
        "gross": float(sum(g for g, _ in res)), "net": net,
        "p": float((np.sum(fake >= net) + 1) / (shuffles + 1)) if shuffles else None,
        "fake_median": float(np.median(fake)) if shuffles else None,
        "fake": [round(float(x), 2) for x in fake],
        "seconds": round(time.time() - t0, 1),
    }


def halves(source: str, df: pd.DataFrame):
    if source == "yahoo":
        return {"found": df[df.index < SPLIT_DAILY], "unseen": df[df.index >= SPLIT_DAILY]}
    mid = df.index[0] + (df.index[-1] - df.index[0]) / 2
    return {"found": df[df.index < mid], "unseen": df[df.index >= mid]}


def load_market(source: str, market: str, tf: int) -> pd.DataFrame:
    if source == "deriv":
        from data import get_candles
        count = {14400: 5000, 3600: 12000, 900: 40000}[tf]
        for attempt in range(3):                   # busy gateway: wait and try again
            try:
                return get_candles(market, tf, count, C.DERIV_APP_ID)
            except Exception as e:
                if attempt == 2 or "no candles" in str(e) or "not" in str(e).lower():
                    raise
                time.sleep(15 * (attempt + 1))
    from history import MARKETS, clean, from_yahoo
    from trend_test import usable
    sym, _, cls = MARKETS[market]
    df, _ = clean(from_yahoo(sym), cls)
    df = usable(df)
    df["epoch"] = ((df.index - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).astype("int64")
    return df


def run_group(group: int, out: str, shuffles: int, only: str = ""):
    from history import MARKETS
    os.makedirs(out, exist_ok=True)
    tasks, errors = [], []
    for source, market in groups()[group]:
        cls = DERIV[market] if source == "deriv" else MARKETS[market][2]
        cache = {}
        for name, (tf, _) in strategies(source, market, cls).items():
            if only and only not in name:
                continue
            try:
                if tf not in cache:
                    cache[tf] = load_market(source, market, tf)
                    print(f"{market} tf={tf}: {len(cache[tf])} candles "
                          f"{cache[tf].index[0]:%Y-%m-%d} to {cache[tf].index[-1]:%Y-%m-%d}", flush=True)
            except Exception as e:
                errors.append({"source": source, "market": market, "strategy": name, "error": str(e)[:200]})
                print(f"{market} {name}: no data ({e})", flush=True)
                continue
            for stage, part in halves(source, cache[tf]).items():
                tasks.append((source, market, cls, name, stage, part, shuffles))
    results = []
    with ProcessPoolExecutor(max_workers=os.cpu_count() or 2) as pool:
        for r in pool.map(evaluate, tasks):
            print(f"{r['market']:>10} {r['strategy']:<12} {r['stage']:<6} trades {r['trades']:>4} "
                  f"net {r['net']:+7.1f}R p {r['p']} ({r['seconds']}s)", flush=True)
            results.append(r)
    with open(os.path.join(out, f"group{group}.json"), "w") as f:
        json.dump({"results": results, "errors": errors}, f)


def verdict(found: dict, unseen: dict) -> str:
    def ok(x):
        return x["net"] > 0 and x["p"] <= 0.05 and x["trades"] >= MIN_TRADES
    if found["trades"] < MIN_TRADES or unseen["trades"] < MIN_TRADES:
        return "too few trades"
    if ok(found) and ok(unseen):
        return "PASS"
    if ok(found):
        return "failed on unseen data"
    return "fail"


def report(folder: str):
    rows, errors = [], []
    for path in sorted(glob.glob(os.path.join(folder, "**", "*.json"), recursive=True)):
        with open(path) as f:
            d = json.load(f)
        rows += d["results"]
        errors += d["errors"]
    by = {}
    for r in rows:
        by.setdefault((r["source"], r["market"], r["strategy"]), {})[r["stage"]] = r
    pairs = [(k, v) for k, v in by.items() if "found" in v and "unseen" in v]
    table = []
    for (source, market, name), v in pairs:
        f, u = v["found"], v["unseen"]
        table.append((verdict(f, u), source, market, name, f, u))
    order = {"PASS": 0, "failed on unseen data": 1, "fail": 2, "too few trades": 3}
    table.sort(key=lambda x: (order[x[0]], x[3], x[2]))
    tested = sum(1 for t in table if t[0] != "too few trades")
    n_pass = sum(1 for t in table if t[0] == "PASS")
    n_found = sum(1 for t in table if t[0] in ("PASS", "failed on unseen data"))
    lines = [f"## Survey: {len(table)} strategy/market pairs", "",
             f"- Enough trades to judge: {tested} pairs",
             f"- Passed on the FOUND half (money after costs + luck check): {n_found} "
             f"(luck alone would give about {tested * 0.05:.1f})",
             f"- **PASSED both halves: {n_pass}** (luck alone would give about {tested * 0.0025:.2f})", ""]
    lines += ["### By strategy", "", "| Strategy | Pairs judged | Found half OK | Both halves | Net R, unseen halves added up |",
              "|---|---|---|---|---|"]
    for name in sorted({t[3] for t in table}):
        ts = [t for t in table if t[3] == name and t[0] != "too few trades"]
        lines.append(f"| {name} | {len(ts)} | {sum(t[0] in ('PASS', 'failed on unseen data') for t in ts)} "
                     f"| {sum(t[0] == 'PASS' for t in ts)} | {sum(t[5]['net'] for t in ts):+.0f}R |")
    # Pooled: all markets of one type added up, shuffle k of every market added up for the luck check
    pools = {}
    for (source, market, name), v in pairs:
        if "fake" in v["found"]:
            pools.setdefault((name, v["found"]["class"]), []).append(v)
    if pools:
        lines += ["", "### Pooled: all markets of a type added up", "",
                  "| Strategy | Type | Markets | Found: trades, net, p | Unseen: trades, net, p | Verdict |", "|---|---|---|---|---|---|"]
        for (name, cls), vs in sorted(pools.items()):
            cells, oks = [], []
            for st in ("found", "unseen"):
                net = sum(v[st]["net"] for v in vs)
                fk = np.sum([v[st]["fake"] for v in vs], axis=0)
                p = (np.sum(fk >= net) + 1) / (len(fk) + 1)
                n = sum(v[st]["trades"] for v in vs)
                cells.append(f"{n}, {net:+.1f}R, {p:.3f}")
                oks.append(net > 0 and p <= 0.05 and n >= MIN_TRADES)
            verd = "PASS" if all(oks) else ("failed on unseen data" if oks[0] else "fail")
            lines.append(f"| {name} | {cls} | {len(vs)} | {cells[0]} | {cells[1]} | {verd} |")
    lines += ["", "### Every pair", "",
              "| Verdict | Strategy | Market | Found: trades, net, p | Unseen: trades, net, p |", "|---|---|---|---|---|"]
    for verd, source, market, name, f, u in table:
        lines.append(f"| {verd} | {name} | {market} | {f['trades']}, {f['net']:+.1f}R, {f['p']:.3f} "
                     f"| {u['trades']}, {u['net']:+.1f}R, {u['p']:.3f} |")
    if errors:
        lines += ["", "### No data", ""] + [f"- {e['market']} {e['strategy']}: {e['error']}" for e in errors]
    text = "\n".join(lines)
    print(text)
    slim = lambda r: {k: v for k, v in r.items() if k != "fake"}  # noqa: E731
    print("SURVEY_JSON " + json.dumps([{"verdict": t[0], "source": t[1], "market": t[2], "strategy": t[3],
                                         "found": slim(t[4]), "unseen": slim(t[5])} for t in table], separators=(",", ":")))
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", type=int)
    ap.add_argument("--out", default="results")
    ap.add_argument("--shuffles", type=int, default=200)
    ap.add_argument("--report")
    ap.add_argument("--list-groups", action="store_true")
    ap.add_argument("--only", default="", help="run only strategies whose name contains this")
    a = ap.parse_args()
    if a.list_groups:
        print(json.dumps(list(range(len(groups())))))
    elif a.report:
        report(a.report)
    else:
        run_group(a.group, a.out, a.shuffles, a.only)


if __name__ == "__main__":
    main()
