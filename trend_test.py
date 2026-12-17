"""Do trend-following rules make money on decades of real daily prices, beyond luck?

  python history.py --out prices
  python trend_test.py --data prices --shuffles 200

Both rules in trend.py are run on every market with costs taken off (0.05% spread per trade and
3% a year for holding positions overnight). Then the luck check: every market's candles are put in
random order (each day keeps its own size, so the market keeps its volatility and its overall drift)
and both rules are run again, many times. Trends only exist in the real order.

A rule PASSES only if all four hold (set before any results were seen):
  1. the total after costs is positive over the whole history,
  2. fewer than 5% of the shuffled histories do as well (luck check p <= 0.05),
  3. the total after costs is positive from 2013 on, after the research was published,
  4. at least half of the markets are positive after costs.
"""
import argparse
import json
import os

import numpy as np
import pandas as pd

from history import MARKETS, load
from luck import shuffle_candles
from trend import HOLD, SPREAD, breakout, breakout_equity, momentum

SPLIT = pd.Timestamp("2013-01-01")       # Moskowitz, Ooi & Pedersen came out in 2012
FLAT_LIMIT = 0.05                        # years with more flat (open=high=low=close) days are dropped


def usable(df: pd.DataFrame) -> pd.DataFrame:
    """Keep the years after the last one where Yahoo only had closing prices for many days."""
    flat = (df["high"] <= df["low"]).groupby(df.index.year).mean()
    bad = flat[flat > FLAT_LIMIT]
    if len(bad):
        start = pd.Timestamp(f"{bad.index.max() + 1}-01-01")
        if (df.index[-1] - start).days > 10 * 365:
            return df[df.index >= start]
    return df


KEYS = ("b_all", "b_post", "m_all", "m_post", "b0_all", "b0_post", "m0_all", "m0_post", "l_all", "l_post")


def score(df: pd.DataFrame, spread: float, hold: float) -> dict:
    """Totals in R after all costs (b_, m_) and with the spread only, no holding cost (b0_, m0_)."""
    trades = breakout(df, spread, hold)
    mom, mom0 = momentum(df, spread, hold), momentum(df, spread, 0.0)
    long_only = momentum(df, spread, hold, always_long=True)
    b0 = [t.r_gross - cost_r(t, spread, 0.0) for t in trades]
    post = [t.entry_date >= SPLIT for t in trades]
    late, late0 = mom.index >= SPLIT, mom0.index >= SPLIT
    return {
        "trades": trades, "mom": mom, "mom0": mom0,
        "b_all": sum(t.r for t in trades),
        "b_post": sum(t.r for t, p in zip(trades, post) if p),
        "m_all": float(mom["r"].sum()),
        "m_post": float(mom.loc[late, "r"].sum()),
        "b0_all": sum(b0),
        "b0_post": sum(r for r, p in zip(b0, post) if p),
        "m0_all": float(mom0["r"].sum()),
        "m0_post": float(mom0.loc[late0, "r"].sum()),
        "l_all": float(long_only["r"].sum()),
        "l_post": float(long_only.loc[long_only.index >= SPLIT, "r"].sum()),
    }


def drawdown(eq: pd.Series) -> float:
    return float((eq.cummax() - eq).max())


def p_value(real: float, fake: np.ndarray) -> float:
    return (int((fake >= real).sum()) + 1) / (len(fake) + 1)


def cost_r(t, spread, hold):
    days = (t.exit_date - t.entry_date).days
    return (spread * t.entry + hold * days / 365 * t.entry) / abs(t.entry - t.stop)


def verdict(net_all, p_all, net_post, positive, n) -> str:
    checks = [net_all > 0, p_all <= 0.05, net_post > 0, positive >= n / 2]
    return "PASS" if all(checks) else "FAIL (" + ", ".join(
        name for ok, name in zip(checks, ["loses overall", "luck check", "loses since 2013",
                                          "too few markets win"]) if not ok) + ")"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="prices")
    ap.add_argument("--shuffles", type=int, default=200)
    ap.add_argument("--spread", type=float, default=SPREAD)
    ap.add_argument("--hold", type=float, default=HOLD)
    a = ap.parse_args()

    data = {m: usable(df) for m, df in load(a.data).items() if len(df) > 500}
    names = list(data)
    out = [f"## Trend-following test: {len(names)} markets, daily candles",
           f"Costs: {a.spread:.2%} spread per trade, {a.hold:.0%} a year for holding overnight. "
           f"Luck check: {a.shuffles} shuffled copies of every market.", "",
           "| Market | Data from | Years |", "|---|---|---|"]
    for m in names:
        df = data[m]
        out.append(f"| {m} | {df.index[0]:%Y-%m-%d} | {(df.index[-1] - df.index[0]).days / 365.25:.0f} |")

    real = {m: score(data[m], a.spread, a.hold) for m in names}

    # Luck check: the same rules on shuffled copies of every market.
    fake = np.zeros((a.shuffles, len(names), len(KEYS)))
    fake_b_eq, fake_m_eq = [], []
    for k in range(a.shuffles):
        b_curves, m_rows = [], []
        for j, m in enumerate(names):
            sdf = shuffle_candles(data[m], seed=100_000 * (j + 1) + k, keep_gaps=True)
            s = score(sdf, a.spread, a.hold)
            fake[k, j] = [s[x] for x in KEYS]
            b_curves.append(breakout_equity(sdf, s["trades"]))
            m_rows.append(s["mom"]["r"].rename(m))
        fake_b_eq.append(pd.concat(b_curves, axis=1).ffill().fillna(0).sum(axis=1))
        fake_m_eq.append(pd.concat(m_rows, axis=1).sum(axis=1).cumsum())
        if (k + 1) % 20 == 0:
            print(f"luck check: {k + 1}/{a.shuffles} shuffles done", flush=True)

    # ---------- BREAKOUT ----------
    trades = [(m, t) for m in names for t in real[m]["trades"]]
    rs = np.array([t.r for _, t in trades])
    gross = np.array([t.r_gross for _, t in trades])
    b_eq = pd.concat([breakout_equity(data[m], real[m]["trades"]) for m in names], axis=1).ffill().fillna(0).sum(axis=1)
    b_all, b_post = rs.sum(), sum(t.r for _, t in trades if t.entry_date >= SPLIT)
    pb_all = p_value(b_all, fake[:, :, 0].sum(axis=1)) if a.shuffles else float("nan")
    pb_post = p_value(b_post, fake[:, :, 1].sum(axis=1)) if a.shuffles else float("nan")
    yearly = b_eq.resample("YE").last().diff().fillna(b_eq.resample("YE").last().iloc[0])
    years = (b_eq.index[-1] - b_eq.index[0]).days / 365.25
    positive_b = sum(real[m]["b_all"] > 0 for m in names)
    held = np.array([(t.exit_date - t.entry_date).days for _, t in trades])
    out += ["", "### Breakout: 100-day high/low, 3 ATR stop, out on a 50-day low/high", "",
            f"**{verdict(b_all, pb_all, b_post, positive_b, len(names))}**", "",
            f"- Trades: {len(rs)} ({len(rs) / years:.0f} a year across all markets), win rate {np.mean(rs > 0):.0%}, "
            f"average win {rs[rs > 0].mean():+.2f}R, average loss {rs[rs <= 0].mean():+.2f}R",
            f"- Average trade held {np.median(held):.0f} days (median), longest {held.max()} days",
            f"- Total: {gross.sum():+.0f}R before costs, **{b_all:+.0f}R after costs** "
            f"({b_all / years:+.1f}R a year)",
            f"- Since 2013: **{b_post:+.0f}R after costs**",
            f"- Luck check: p = {pb_all:.3f} overall (median shuffle {np.median(fake[:, :, 0].sum(axis=1)):+.0f}R, "
            f"best {fake[:, :, 0].sum(axis=1).max():+.0f}R); since 2013 p = {pb_post:.3f}",
            f"- Worst drawdown: {drawdown(b_eq):.0f}R · losing years: {(yearly < 0).sum()} of {len(yearly)} "
            f"· worst year {yearly.min():+.0f}R ({yearly.idxmin():%Y}) · best {yearly.max():+.0f}R ({yearly.idxmax():%Y})",
            f"- Markets positive after costs: {positive_b} of {len(names)}",
            f"- Buys: {sum(t.r for _, t in trades if t.side == 1):+.0f}R over {sum(t.side == 1 for _, t in trades)} trades · "
            f"sells: {sum(t.r for _, t in trades if t.side == -1):+.0f}R over {sum(t.side == -1 for _, t in trades)} trades",
            "- Holding cost: " + " · ".join(
                f"{h:.0%}/yr → {sum(t.r_gross - cost_r(t, a.spread, h) for _, t in trades):+.0f}R" for h in (0, 0.03, 0.06)),
            "", "| Market | Trades | Win rate | After costs | Since 2013 | Luck p |", "|---|---|---|---|---|---|"]
    for j, m in enumerate(names):
        r = np.array([t.r for t in real[m]["trades"]])
        pm = p_value(real[m]["b_all"], fake[:, j, 0]) if a.shuffles else float("nan")
        out.append(f"| {m} | {len(r)} | {np.mean(r > 0):.0%} | {r.sum():+.1f}R | {real[m]['b_post']:+.1f}R | {pm:.2f} |")

    # ---------- MOMENTUM ----------
    mom = pd.concat([real[m]["mom"]["r"].rename(m) for m in names], axis=1)
    mom_g = pd.concat([real[m]["mom"]["r_gross"].rename(m) for m in names], axis=1)
    port, port_g = mom.mean(axis=1), mom_g.mean(axis=1)
    m_all, m_post = float(np.nansum(mom.to_numpy())), float(np.nansum(mom[mom.index >= SPLIT].to_numpy()))
    pm_all = p_value(m_all, fake[:, :, 2].sum(axis=1)) if a.shuffles else float("nan")
    pm_post = p_value(m_post, fake[:, :, 3].sum(axis=1)) if a.shuffles else float("nan")
    sharpe = lambda x: x.mean() / x.std() * np.sqrt(12)  # noqa: E731
    positive_m = sum(real[m]["m_all"] > 0 for m in names)
    out += ["", "### Momentum: long if up over 12 months, short if down, checked monthly", "",
            f"**{verdict(m_all, pm_all, m_post, positive_m, len(names))}**", "",
            f"- Sharpe ratio of all markets together: {sharpe(port_g):.2f} before costs, **{sharpe(port):.2f} after costs** "
            f"(since 2013: {sharpe(port[port.index >= SPLIT]):.2f})",
            f"- Total: **{m_all:+.0f}R after costs** over {mom.notna().sum().sum()} market-months "
            f"(1R = a market's usual one-month move); since 2013: **{m_post:+.0f}R**",
            f"- Luck check: p = {pm_all:.3f} overall (median shuffle {np.median(fake[:, :, 2].sum(axis=1)):+.0f}R); "
            f"since 2013 p = {pm_post:.3f}",
            f"- Markets positive after costs: {positive_m} of {len(names)}",
            "", "| Market | Months | After costs | Since 2013 | Luck p |", "|---|---|---|---|---|"]
    for j, m in enumerate(names):
        pm = p_value(real[m]["m_all"], fake[:, j, 2]) if a.shuffles else float("nan")
        out.append(f"| {m} | {len(real[m]['mom'])} | {real[m]['m_all']:+.1f}R | {real[m]['m_post']:+.1f}R | {pm:.2f} |")

    # ---------- Extra detail (not part of the pass rules) ----------
    def total(key, idx=None):
        cols = range(len(names)) if idx is None else idx
        return sum(real[names[j]][key] for j in cols), fake[:, list(cols), KEYS.index(key)].sum(axis=1)
    out += ["", "### Extra detail: is it the costs or the edge? (not part of the pass rules)", "",
            "| Rule | Costs | Whole history | Luck p | Since 2013 | Luck p |", "|---|---|---|---|---|---|"]
    for rule, b in (("Breakout", "b"), ("Momentum", "m")):
        for label, k in (("spread only", b + "0"), (f"spread + {a.hold:.0%}/yr holding", b)):
            (ra, fa), (rp, fp) = total(k + "_all"), total(k + "_post")
            pa = p_value(ra, fa) if a.shuffles else float("nan")
            pp = p_value(rp, fp) if a.shuffles else float("nan")
            out.append(f"| {rule} | {label} | {ra:+.0f}R | {pa:.3f} | {rp:+.0f}R | {pp:.3f} |")
    groups = {}
    for j, m in enumerate(names):
        groups.setdefault(MARKETS.get(m, ("", "", "other"))[2], []).append(j)
    out += ["", "Since 2013 by market type (last column: always long, same months, size and costs as momentum):", "",
            "| Type | Breakout, spread only | Breakout, all costs | Momentum, spread only | Momentum, all costs "
            "| Always long, all costs |",
            "|---|---|---|---|---|---|"]
    for g, idx in groups.items():
        cells = []
        for k in ("b0_post", "b_post", "m0_post", "m_post", "l_post"):
            r_, f_ = total(k, idx)
            cells.append(f"{r_:+.0f}R (p {p_value(r_, f_):.2f})" if a.shuffles else f"{r_:+.0f}R")
        label = {"forex": "Forex", "metal": "Gold & silver", "energy": "Oil", "index": "Stock indices"}.get(g, g)
        out.append(f"| {label} ({len(idx)}) | " + " | ".join(cells) + " |")

    text = "\n".join(out)
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")

    # Month-end account curves (real and the spread of the shuffles) for drawing a chart.
    def band(curves, real_curve):
        idx = real_curve.resample("ME").last().index
        f = pd.concat([c.resample("ME").last().reindex(idx).ffill() for c in curves], axis=1) if curves else None
        q = (lambda p: [round(float(v), 1) for v in f.quantile(p, axis=1)]) if f is not None else (lambda p: [])
        return {"dates": [f"{d:%Y-%m}" for d in idx], "real": [round(float(v), 1) for v in real_curve.resample("ME").last()],
                "p5": q(0.05), "p50": q(0.5), "p95": q(0.95)}
    chart = {"breakout": band(fake_b_eq, b_eq), "momentum": band(fake_m_eq, mom.sum(axis=1).cumsum())}
    print("CHART_DATA " + json.dumps(chart, separators=(",", ":")))


if __name__ == "__main__":
    main()
