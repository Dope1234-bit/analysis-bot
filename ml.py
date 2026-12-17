"""Can a trained model make the bot profitable? A walk-forward machine-learning test.

The model (gradient boosting) looks at ~40 facts about the latest candles, all known at the close:
moves over the last 1-96 candles, volatility, where price sits in its recent range, the last three
candles' shapes, RSI, CRT and sweep signals, hour and weekday. It learns one thing: if you bought
at this close, would price hit +1 ATR before -1 ATR within the next 24 candles?

Walk-forward, like real life: it trains on the first 4 months, then trades month 5 without having
seen it; then it retrains on months 1-5 and trades month 6, and so on. Training rows whose 24-candle
outcome runs into the month being traded are dropped (no peeking). One model per market type and
timeframe, trained on all markets of that type together.

It trades only when it is confident: buy if it gives the buy 55% or more, sell if 45% or less.
One trade at a time per market; costs (spread) come off every trade.

Luck check: the model's forecasts are shuffled in one-day blocks against what really happened, 200
times. A model with real skill makes more than at least 95% of those shuffles.

PASS (set before any results): profit after costs in both halves of the traded months, luck check
p <= 0.05, and at least 100 trades.

  python ml.py --group synthetic --tf 3600 --out ml_results     # one GitHub job
  python ml.py --report ml_results                              # the table
"""
import argparse
import glob
import json
import os
import time

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

HORIZON = 24              # candles a trade may last
K = 1.0                   # target and stop = 1 ATR
BUY_AT, SELL_AT = 0.55, 0.45
FIRST_TRAIN_MONTHS = 4
SHUFFLES = 200
HOLD = 0.03               # overnight fees per year (matters little: trades last hours)
SPREAD = {"synthetic": 0.0002, "forex": 0.0001, "metal": 0.0003, "index": 0.0002}
GROUPS = {
    "synthetic": ["R_10", "R_25", "R_50", "R_75", "R_100", "1HZ10V", "1HZ25V", "1HZ50V", "1HZ75V", "1HZ100V",
                  "BOOM500", "BOOM1000", "CRASH500", "CRASH1000", "stpRNG", "JD10", "JD25", "JD50", "JD75", "JD100"],
    "forex": ["frxEURUSD", "frxGBPUSD", "frxUSDJPY", "frxAUDUSD", "frxUSDCAD", "frxUSDCHF", "frxNZDUSD"],
    "metal": ["frxXAUUSD", "frxXAGUSD"],
    "index": ["OTC_SPC", "OTC_NDX", "OTC_DJI", "OTC_GDAXI", "OTC_FTSE", "OTC_N225"],
}


def features(df: pd.DataFrame) -> pd.DataFrame:
    """Everything here is known at each candle's close (rolling windows end at that candle)."""
    o, h, l, c = (df[k] for k in ("open", "high", "low", "close"))
    prev = c.shift(1)
    tr = np.maximum(h, prev.fillna(h)) - np.minimum(l, prev.fillna(l))
    atr = tr.rolling(14).mean()
    atr_pct = atr / c
    logc = np.log(c)
    f = {}
    for k in (1, 2, 3, 4, 6, 8, 12, 24, 48, 96):
        f[f"move_{k}"] = (logc - logc.shift(k)) / atr_pct
    f["vol_ratio"] = atr / tr.rolling(100).mean()
    f["vol_level"] = atr_pct / atr_pct.rolling(500, min_periods=100).median()
    for n in (24, 96):
        hi, lo = h.rolling(n).max(), l.rolling(n).min()
        f[f"place_{n}"] = ((c - lo) / (hi - lo)).where(hi > lo, 0.5)
        f[f"to_high_{n}"] = (hi - c) / atr
        f[f"to_low_{n}"] = (c - lo) / atr
    rng = (h - l).where(h > l)                       # flat candle: shape features become 0
    for lag in (0, 1, 2):
        f[f"body_{lag}"] = ((c - o) / rng).fillna(0).shift(lag)
        f[f"top_wick_{lag}"] = ((h - np.maximum(o, c)) / rng).fillna(0).shift(lag)
        f[f"bottom_wick_{lag}"] = ((np.minimum(o, c) - l) / rng).fillna(0).shift(lag)
        f[f"size_{lag}"] = ((h - l) / atr).shift(lag)
    d = c.diff()
    up, down = d.clip(lower=0).rolling(14).mean(), (-d.clip(upper=0)).rolling(14).mean()
    f["rsi"] = (up / (up + down)).where(up + down > 0, 0.5)
    ph, pl = h.shift(1), l.shift(1)
    f["crt_sell"] = ((h > ph) & (c < ph) & (c > pl)).astype(float)
    f["crt_buy"] = ((l < pl) & (c > pl) & (c < ph)).astype(float)
    top, bottom = h.rolling(95).max().shift(1), l.rolling(95).min().shift(1)
    f["sweep_high"] = ((h > top) & (c < top)).astype(float)
    f["sweep_low"] = ((l < bottom) & (c > bottom)).astype(float)
    t = df.index
    hour = (t.hour + t.minute / 60).to_numpy()
    f["hour_sin"], f["hour_cos"] = np.sin(2 * np.pi * hour / 24), np.cos(2 * np.pi * hour / 24)
    f["day_sin"], f["day_cos"] = np.sin(2 * np.pi * t.dayofweek.to_numpy() / 7), np.cos(2 * np.pi * t.dayofweek.to_numpy() / 7)
    out = pd.DataFrame(f, index=df.index).replace([np.inf, -np.inf], np.nan)
    out["atr"] = atr
    return out


def outcomes(df: pd.DataFrame, atr: np.ndarray):
    """For a buy and a sell at each close: R (before costs) and candles until the exit.
    Target and stop are 1 ATR away; both in one candle = a loss; no hit in 24 candles = exit at that close."""
    h, l, c = (df[k].to_numpy(float) for k in ("high", "low", "close"))
    n = len(c) - HORIZON
    r_buy, r_sell = np.full(len(c), np.nan), np.full(len(c), np.nan)
    held = np.full(len(c), HORIZON)
    if n <= 0:
        return r_buy, r_sell, held
    fh, fl = sliding_window_view(h[1:], HORIZON)[:n], sliding_window_view(l[1:], HORIZON)[:n]
    step = K * atr[:n]
    up, down = (c[:n] + step)[:, None], (c[:n] - step)[:, None]
    hit_up, hit_down = fh >= up, fl <= down
    first_up = np.where(hit_up.any(1), hit_up.argmax(1), HORIZON)
    first_down = np.where(hit_down.any(1), hit_down.argmax(1), HORIZON)
    timeout = (c[HORIZON:HORIZON + n] - c[:n]) / step
    none = (first_up == HORIZON) & (first_down == HORIZON)
    rb = np.where(first_up < first_down, 1.0, -1.0)
    rs = np.where(first_down < first_up, 1.0, -1.0)
    r_buy[:n], r_sell[:n] = np.where(none, timeout, rb), np.where(none, -timeout, rs)
    held[:n] = np.where(none, HORIZON, np.minimum(first_up, first_down) + 1)
    return r_buy, r_sell, held


def dataset(market: str, group: str, df: pd.DataFrame, tf: int) -> pd.DataFrame:
    """Features, both trade outcomes and their cost in R, one row per candle."""
    f = features(df)
    r_buy, r_sell, held = outcomes(df, f["atr"].to_numpy())
    f["r_buy"], f["r_sell"], f["held"] = r_buy, r_sell, held
    f["cost"] = (SPREAD[group] + HOLD * held * tf / 86400 / 365) * df["close"] / (K * f["atr"])
    f["market"] = market
    return f.dropna()


def model():
    from sklearn.ensemble import HistGradientBoostingClassifier
    return HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=200,
                                          l2_regularization=1.0, early_stopping=False, random_state=0)


def walk_forward(data: pd.DataFrame, tf: int) -> pd.DataFrame:
    """Out-of-sample buy probabilities for every candle after the first training months."""
    cols = [k for k in data.columns if k not in ("atr", "r_buy", "r_sell", "held", "cost", "market")]
    t = data.index
    months = pd.date_range(t.min().normalize().replace(day=1), t.max(), freq="MS")
    tests = []
    for m in range(FIRST_TRAIN_MONTHS, len(months)):
        start = months[m]
        end = months[m + 1] if m + 1 < len(months) else t.max() + pd.Timedelta(seconds=1)
        train = data[t < start - pd.Timedelta(seconds=HORIZON * tf)]          # its outcome ended before `start`
        test = data[(t >= start) & (t < end)]
        if len(test) == 0 or len(train) < 1000:
            continue
        clf = model().fit(train[cols], (train["r_buy"] > 0).astype(int))
        out = test[["market", "r_buy", "r_sell", "held", "cost"]].copy()
        out["p_buy"] = clf.predict_proba(test[cols])[:, 1]
        out["month"] = m
        tests.append(out)
        print(f"  trained to {start:%Y-%m-%d} on {len(train)} rows, traded {len(test)} candles", flush=True)
    return pd.concat(tests) if tests else pd.DataFrame()


def trade(pred: pd.DataFrame, p: np.ndarray, split: float):
    """One market's trades, one at a time, from buy probabilities p.
    Returns (R after costs, cost in R, 0/1 = first/second half of the traded months) per trade."""
    rb, rs, held, cost = (pred[k].to_numpy() for k in ("r_buy", "r_sell", "held", "cost"))
    half = (pred["month"].to_numpy() >= split).astype(int)
    out_r, out_c, out_h, busy = [], [], [], -1
    for i in range(len(p)):
        if i <= busy:
            continue
        if p[i] >= BUY_AT:
            out_r.append(rb[i] - cost[i])
        elif p[i] <= SELL_AT:
            out_r.append(rs[i] - cost[i])
        else:
            continue
        out_c.append(cost[i])
        out_h.append(half[i])
        busy = i + int(held[i]) - 1
    return np.array(out_r), np.array(out_c), np.array(out_h, dtype=int)


def block_shuffle(p: np.ndarray, block: int, rng) -> np.ndarray:
    n = len(p)
    blocks = [p[k:k + block] for k in range(0, n, block)]
    order = rng.permutation(len(blocks))
    return np.concatenate([blocks[k] for k in order])[:n]


def evaluate(preds: pd.DataFrame, tf: int, shuffles: int = SHUFFLES) -> dict:
    from sklearn.metrics import roc_auc_score
    block = max(1, int(86400 // tf))                 # one day of candles
    months = sorted(preds["month"].unique())
    split = months[len(months) // 2]                 # second half starts here
    groups = [(m, g) for m, g in preds.groupby("market")]
    real_r, real_c, real_h, per_market = [], [], [], {}
    for m, g in groups:
        r, cst, hf = trade(g, g["p_buy"].to_numpy(), split)
        real_r.append(r)
        real_c.append(cst)
        real_h.append(hf)
        per_market[m] = {"trades": len(r), "net": float(r.sum())}
    r_all, c_all, h_all = np.concatenate(real_r), np.concatenate(real_c), np.concatenate(real_h)
    total = float(r_all.sum())
    rng = np.random.default_rng(1)
    fake = []
    for _ in range(shuffles):
        s = 0.0
        for m, g in groups:
            r, _, _ = trade(g, block_shuffle(g["p_buy"].to_numpy(), block, rng), split)
            s += r.sum()
        fake.append(s)
    fake = np.array(fake)
    y = (preds["r_buy"] > 0).astype(int)
    return {
        "candles": len(preds), "trades": len(r_all), "wins": int((r_all > 0).sum()),
        "net": total, "net_first_half": float(r_all[h_all == 0].sum()), "net_second_half": float(r_all[h_all == 1].sum()),
        "gross": float(r_all.sum() + c_all.sum()),
        "auc": float(roc_auc_score(y, preds["p_buy"])) if y.nunique() > 1 else 0.5,
        "accuracy_when_trading": float((r_all > 0).mean()) if len(r_all) else 0.0,
        "p": float((np.sum(fake >= total) + 1) / (shuffles + 1)) if shuffles else None,
        "fake_median": float(np.median(fake)) if shuffles else None,
        "from": f"{preds.index.min():%Y-%m-%d}", "to": f"{preds.index.max():%Y-%m-%d}",
        "per_market": per_market,
    }


def verdict(e: dict) -> str:
    ok = [e["net_first_half"] > 0, e["net_second_half"] > 0, e["p"] is not None and e["p"] <= 0.05, e["trades"] >= 100]
    if all(ok):
        return "PASS"
    why = [w for flag, w in zip(ok, ["lost in the first half", "lost in the second half", "luck check",
                                     "under 100 trades"]) if not flag]
    return "FAIL (" + ", ".join(why) + ")"


def run(group: str, tf: int, out: str, shuffles: int, fetch=None):
    if fetch is None:
        import config as C
        from data import get_candles
        def fetch(sym, g, n):  # noqa: E306
            return get_candles(sym, g, n, C.DERIV_APP_ID)
    count = {900: 40000, 3600: 12000}[tf]
    parts = []
    for m in GROUPS[group]:
        try:
            for attempt in range(6):                  # Deriv says "too many requests" when jobs run side by side
                try:
                    df = fetch(m, tf, count)
                    break
                except Exception as e:
                    if "429" not in str(e) or attempt == 5:
                        raise
                    time.sleep(30 * (attempt + 1))
            parts.append(dataset(m, group, df, tf))
            print(f"{m}: {len(df)} candles {df.index[0]:%Y-%m-%d} to {df.index[-1]:%Y-%m-%d}", flush=True)
        except Exception as e:
            print(f"{m}: no data ({e})", flush=True)
    data = pd.concat(parts).sort_index(kind="stable")
    t0 = time.time()
    preds = walk_forward(data, tf)
    e = evaluate(preds, tf, shuffles)
    e.update(group=group, tf=tf, markets=len(parts), seconds=round(time.time() - t0))
    e["verdict"] = verdict(e)
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, f"{group}_{tf}.json"), "w") as f:
        json.dump(e, f)
    print(json.dumps({k: v for k, v in e.items() if k != "per_market"}))
    return e


def report(folder: str):
    names = {900: "M15", 3600: "H1"}
    rows = []
    for path in sorted(glob.glob(os.path.join(folder, "**", "*.json"), recursive=True)):
        with open(path) as f:
            rows.append(json.load(f))
    lines = ["## Machine-learning test: trained month by month, judged only on months it hadn't seen", "",
             "| Markets | TF | Traded months | Trades | Won | AUC | Net after costs (1st / 2nd half) | Luck p | Verdict |",
             "|---|---|---|---|---|---|---|---|---|"]
    for e in sorted(rows, key=lambda e: (e["group"], e["tf"])):
        lines.append(f"| {e['group']} ({e['markets']}) | {names.get(e['tf'], e['tf'])} | {e['from']} to {e['to']} "
                     f"| {e['trades']} | {e['wins'] / max(e['trades'], 1):.0%} | {e['auc']:.3f} "
                     f"| {e['net']:+.0f}R ({e['net_first_half']:+.0f} / {e['net_second_half']:+.0f}) "
                     f"| {e['p']:.3f} | {e['verdict']} |")
    lines += ["", "AUC: 0.5 = no better than a coin flip at telling winners from losers; 1.0 = perfect."]
    text = "\n".join(lines)
    print(text)
    print("ML_JSON " + json.dumps(rows, separators=(",", ":")))
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group", choices=list(GROUPS))
    ap.add_argument("--tf", type=int, choices=[900, 3600])
    ap.add_argument("--out", default="ml_results")
    ap.add_argument("--shuffles", type=int, default=SHUFFLES)
    ap.add_argument("--report")
    a = ap.parse_args()
    if a.report:
        report(a.report)
    else:
        run(a.group, a.tf, a.out, a.shuffles)


if __name__ == "__main__":
    main()
