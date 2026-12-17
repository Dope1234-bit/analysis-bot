"""Paper trading: every alert is logged as if you took it, and scored by itself (paper.json).

- Each alert opens a paper trade at the signal candle's close: the same entry the backtests use.
  (A real fill a few minutes later will differ a little.)
- Every scan checks open trades against the candles since, by the backtest's rules: stop hit first
  = -1R, target hit first = +RR, both inside one candle = a loss, still open after 200 candles =
  closed at that candle's close.
- Results are scored after estimated costs: spread + 3% a year in overnight fees.
- Every 7 days a scorecard goes to your phone, with a luck check on the same candles: every setup in
  them, scored the same way, against 200 shuffled copies. After 13 weeks it gives a verdict: PASS
  only if the strategy made money after costs AND did better than 95% of the shuffled copies.
"""
import json
import time

import numpy as np
import pandas as pd

import config as C
from bible import scan as bible_scan, settings_from
from detector import Setup, crt, smc_sweep
from luck import shuffle_candles

PAPER_FILE = "paper.json"
MAX_HOLD = 200            # candles, as in the backtests
HOLD = 0.03               # overnight fees, fraction of the position per year (estimate)
WEEKS = 13                # verdict after this many weeks
WARMUP = 60               # candles before the start, so the first setups can be seen
DAY, WEEK = 86400, 7 * 86400


def spread(symbol: str) -> float:
    """Estimated spread as a fraction of the price."""
    if symbol.startswith("frxXA"):
        return 0.0003      # gold, silver
    if symbol.startswith("frx"):
        return 0.0001      # forex
    return 0.0002          # synthetic and stock indices


def cost(symbol: str, entry: float, sl: float, candles: int, tf: int) -> float:
    """Spread plus overnight fees for the time held, in R."""
    days = candles * tf / DAY
    return (spread(symbol) * entry + HOLD * days / 365 * entry) / abs(entry - sl)


def load(path: str = PAPER_FILE) -> tuple[dict, bool]:
    """(the paper book, True if it was just started)."""
    try:
        with open(path) as f:
            return json.load(f), False
    except FileNotFoundError:
        now = int(time.time())
        return {"started": now, "last_card": now, "verdict_sent": False, "open": [], "closed": []}, True


def save(book: dict, path: str = PAPER_FILE) -> None:
    with open(path, "w") as f:
        json.dump(book, f, indent=1)


def add(book: dict, s: Setup, tf: int) -> None:
    """Log an alert as an open paper trade."""
    if any(t["id"] == s.id for t in book["open"] + book["closed"]):
        return
    book["open"].append({
        "id": s.id, "symbol": s.symbol, "strategy": s.strategy, "tf": tf, "direction": s.direction,
        "entry": float(s.entry), "sl": float(s.sl), "tp": float(s.tp), "rr": round(float(s.rr), 3),
        "signal_epoch": int(s.candle_epoch), "logged": int(time.time()),
    })


def outcome(direction, entry, sl, tp, rr, i, h, l, c, max_hold=MAX_HOLD):
    """The backtest's rules (backtest.simulate) from signal candle i.
    None while undecided, else (how it ended, R before costs, exit candle index)."""
    sell = direction == "SELL"
    end = min(len(c), i + 1 + max_hold)
    for k in range(i + 1, end):
        if (sell and h[k] >= sl) or (not sell and l[k] <= sl):
            return "stop", -1.0, k
        if (sell and l[k] <= tp) or (not sell and h[k] >= tp):
            return "target", float(rr), k
    if end == i + 1 + max_hold:
        k = end - 1
        return "time", float(((entry - c[k]) if sell else (c[k] - entry)) / abs(entry - sl)), k
    return None


def update(book: dict, fetch, now: float) -> list[dict]:
    """Close the open trades whose stop or target got hit. fetch(symbol, tf, count) -> candles."""
    closed, still = [], []
    for t in book["open"]:
        try:
            count = int((now - t["signal_epoch"]) // t["tf"]) + 5
            df = fetch(t["symbol"], t["tf"], max(count, 10))
            ep = df["epoch"].to_numpy()
            where = np.flatnonzero(ep == t["signal_epoch"])
            if not len(where):
                if len(ep) and ep[0] > t["signal_epoch"] and count > 5000:
                    t.update(result="no data", r=0.0, r_net=0.0, candles=0, exit_epoch=int(ep[-1]), closed=int(now))
                    closed.append(t)
                else:
                    still.append(t)
                continue
            i = int(where[0])
            h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
            res = outcome(t["direction"], t["entry"], t["sl"], t["tp"], t["rr"], i, h, l, c)
            if res is None:
                still.append(t)
                continue
            how, r, k = res
            t.update(result=how, r=round(r, 3), r_net=round(r - cost(t["symbol"], t["entry"], t["sl"], k - i, t["tf"]), 3),
                     candles=int(k - i), exit_epoch=int(ep[k]), closed=int(now))
            closed.append(t)
        except Exception as e:                 # data hiccup: try again next scan
            print(f"[paper] {t['id']}: {e}")
            still.append(t)
    book["open"] = still
    book["closed"] += closed
    return closed


# ---------- the luck check on the paper period ----------

def crt_all(df: pd.DataFrame, symbol: str, min_rr=C.CRT_MIN_RR, sl_buffer_atr=C.CRT_SL_BUFFER_ATR):
    """Every CRT setup in the candles, exactly as detector.crt finds them candle by candle
    (both directions when both trigger, like the alerts). [(candle index, Setup)]"""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    ep = df["epoch"].to_numpy()
    buf = pd.Series(h - l).rolling(14).mean().to_numpy() * sl_buffer_atr
    ph, pl = np.r_[np.nan, h[:-1]], np.r_[np.nan, l[:-1]]
    with np.errstate(invalid="ignore", divide="ignore"):
        inside = (pl < c) & (c < ph)
        rr_s, rr_b = (c - pl) / (h + buf - c), (ph - c) / (c - (l - buf))
        sell = (h > ph) & inside & (rr_s >= min_rr)
        buy = (l < pl) & inside & (rr_b >= min_rr)
    out = []
    for i in np.flatnonzero(sell | buy):
        if i < 15:                              # detector.crt needs 16 candles
            continue
        if sell[i]:
            out.append((int(i), Setup(symbol, "CRT", "SELL", c[i], h[i] + buf[i], pl[i], rr_s[i], ph[i], None, int(ep[i]))))
        if buy[i]:
            out.append((int(i), Setup(symbol, "CRT", "BUY", c[i], l[i] - buf[i], ph[i], rr_b[i], pl[i], None, int(ep[i]))))
    return out


def smc_all(df: pd.DataFrame, symbol: str):
    """Every SMC sweep setup, as detector.smc_sweep finds them. A setup needs the candle to poke past the
    highest high (or lowest low) of its look-back window and close back inside, so only those are checked."""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    hi = pd.Series(h).rolling(C.LOOKBACK - 1, min_periods=1).max().shift(1).to_numpy()
    lo = pd.Series(l).rolling(C.LOOKBACK - 1, min_periods=1).min().shift(1).to_numpy()
    with np.errstate(invalid="ignore"):
        cand = ((h > hi) & (c < hi)) | ((l < lo) & (c > lo))
    out = []
    for i in np.flatnonzero(cand):
        w = df.iloc[max(0, i - C.LOOKBACK + 1):i + 1]
        out += [(int(i), s) for s in smc_sweep(w, symbol, C.SWING_N, C.LOOKBACK, C.MIN_RR, C.SL_BUFFER_ATR, C.MAX_RR)]
    return out


def setups_in(df: pd.DataFrame, symbol: str, strategy: str):
    if strategy == "CRT":
        if C.TREND_EMA:                        # crt_all has no trend filter: go candle by candle
            return [(i, s) for i in range(len(df))
                    for s in crt(df.iloc[:i + 1], symbol, C.CRT_MIN_RR, C.CRT_SL_BUFFER_ATR, C.TREND_EMA)]
        return crt_all(df, symbol)
    if strategy == "SMC Sweep":
        return smc_all(df, symbol)
    if strategy == "Bible":
        return bible_scan(df, symbol, **settings_from(C))
    raise ValueError(strategy)


def score_all(df: pd.DataFrame, symbol: str, strategy: str, tf: int, first: int) -> dict:
    """Every setup from candle `first` on, each scored on its own like an alert: {setup id: R after costs}."""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    out = {}
    for i, s in setups_in(df, symbol, strategy):
        if i < first:
            continue
        res = outcome(s.direction, s.entry, s.sl, s.tp, s.rr, i, h, l, c)
        if res is not None:
            _, r, k = res
            out[s.id] = r - cost(symbol, s.entry, s.sl, k - i, tf)
    return out


def luck(symbol: str, strategy: str, tf: int, start: int, fetch, now: float, shuffles: int = 200) -> dict:
    """Score every setup since the paper log started, then the same candles shuffled."""
    df = fetch(symbol, tf, int((now - start) // tf) + WARMUP + 5)
    first = int(np.searchsorted(df["epoch"].to_numpy(), start - tf))   # first signal candle that closed after the start
    first = max(first, WARMUP)
    real = score_all(df, symbol, strategy, tf, first)
    total, fake = sum(real.values()), []
    head, tail = df.iloc[:first], df.iloc[first:]
    for k in range(shuffles):
        shuffled = pd.concat([head, shuffle_candles(tail, 1 + k)]) if len(tail) > 1 else df
        fake.append(sum(score_all(shuffled, symbol, strategy, tf, first).values()))
    p = (sum(f >= total for f in fake) + 1) / (shuffles + 1) if shuffles else float("nan")
    return {"ids": set(real), "trades": len(real), "total": total, "p": p}


# ---------- messages ----------

def date_str(epoch: float) -> str:
    return time.strftime("%d %b %Y", time.gmtime(epoch))


def live_pairs(book: dict) -> list[tuple[str, str, int]]:
    """(symbol, strategy, timeframe) for everything the bot scans, plus anything already in the book."""
    pairs = [(s, "CRT", C.HTF) for s in C.CRT_SYMBOLS] + [(s, "SMC Sweep", C.LTF) for s in C.SMC_SYMBOLS]
    pairs += [(s, "Bible", C.BIBLE_TF) for s in C.BIBLE_SYMBOLS]
    pairs += [(t["symbol"], t["strategy"], t["tf"]) for t in book["open"] + book["closed"]]
    return list(dict.fromkeys(pairs))


def closed_text(t: dict, book: dict) -> str:
    how = {"target": "target hit", "stop": "stop hit", "time": "closed after 200 candles", "no data": "no data"}[t["result"]]
    hours = t["candles"] * t["tf"] / 3600
    took = f"{hours:.0f} hours" if hours < 48 else f"{hours / 24:.0f} days"
    same = [x for x in book["closed"] if (x["symbol"], x["strategy"]) == (t["symbol"], t["strategy"])]
    return (f"📒 Paper trade closed: {t['direction']} {t['symbol']} ({t['strategy']}) — {how} within {took}: "
            f"{t['r_net']:+.2f}R after costs.\n"
            f"{t['symbol']} {t['strategy']} so far: {len(same)} trade{'s' * (len(same) != 1)}, "
            f"{sum(x['r_net'] for x in same):+.1f}R.")


def card_due(book: dict, now: float) -> bool:
    return now - book["last_card"] >= WEEK - 600       # a few minutes early is fine: scans run every 15 min


def is_final(book: dict, now: float) -> bool:
    return not book.get("verdict_sent") and now - book["started"] >= WEEKS * WEEK - 600


def scorecard(book: dict, fetch, now: float, shuffles: int = 200, final: bool = False) -> str:
    week = int((now - book["started"] + 600) // WEEK)
    if final:
        lines = [f"📒 Paper trading verdict after {WEEKS} weeks"]
    elif week <= WEEKS:
        lines = [f"📒 Paper trading — week {week} of {WEEKS}"]
    else:
        lines = [f"📒 Paper trading — week {week}"]
    lines.append(f"Every alert since {date_str(book['started'])}, scored as if taken, after costs.")
    caught = setups = 0
    for sym, strat, tf in live_pairs(book):
        done = [t for t in book["closed"] if (t["symbol"], t["strategy"]) == (sym, strat)]
        running = sum((t["symbol"], t["strategy"]) == (sym, strat) for t in book["open"])
        wins = sum(t["r_net"] > 0 for t in done)
        lines.append(f"\n{sym} {strat}: {len(done)} closed, {wins} won, {sum(t['r_net'] for t in done):+.1f}R"
                     f" ({running} open)")
        try:
            lc = luck(sym, strat, tf, book["started"], fetch, now, shuffles)
        except Exception as e:
            lines.append(f"Luck check failed this time ({e}).")
            continue
        ids = {t["id"] for t in book["open"] + book["closed"]}
        caught += len(lc["ids"] & ids)
        setups += lc["trades"]
        if lc["trades"] < 20:
            meaning = "too few trades to tell yet"
        elif lc["p"] <= 0.01:
            meaning = "beats luck so far"
        elif lc["p"] <= 0.05:
            meaning = "borderline"
        else:
            meaning = "could easily be luck"
        lines.append(f"Luck check, all {lc['trades']} setups in these candles: {lc['total']:+.1f}R, p = {lc['p']:.2f} "
                     f"→ {meaning}")
        if final:
            ok = lc["total"] > 0 and lc["p"] <= 0.05 and lc["trades"] >= 20
            lines.append("VERDICT: PASS. Made money after costs and beat 95% of shuffles. Next step: real money, "
                         "very small size." if ok else
                         "VERDICT: FAIL. Not better than luck. Don't put real money on it.")
    if setups:
        lines.append(f"\nSetups the bot alerted: {caught} of {setups}.")
    if not final and week < WEEKS:
        lines.append(f"Verdict on {date_str(book['started'] + WEEKS * WEEK)}.")
    return "\n".join(lines)
