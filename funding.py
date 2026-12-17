"""Funding carry: own the coin AND short the same amount of its perpetual future.

Price moves cancel out (one side gains what the other loses). What's left is the funding fee that
perpetual futures charge every few hours: when it is positive (most of the time) shorts get paid by
longs. This tests how much that paid, year by year, on real Binance funding history.

  python funding.py            # prints the tables (also to the GitHub run summary)

Assumptions:
- Fees: 0.3% of the position for the whole round trip (spot 0.1% in and out, futures 0.05% in and out).
- Capital: $1.50 per $1 hedged (the coin itself plus 50% margin for the short), so returns on your
  money are the funding earned divided by 1.5.
- Not modelled: the exchange going bust (FTX, 2022), small price gaps between spot and future, rebalancing.
"""
import io
import os
import zipfile

import numpy as np
import pandas as pd
import requests

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT"]
FEES = 0.003
CAPITAL = 1.5
UA = {"User-Agent": "Mozilla/5.0"}


def from_api(sym: str) -> pd.DataFrame:
    rows, start = [], 0
    while True:
        r = requests.get("https://fapi.binance.com/fapi/v1/fundingRate",
                         params={"symbol": sym, "startTime": start, "limit": 1000}, headers=UA, timeout=30)
        r.raise_for_status()
        page = r.json()
        if not page:
            break
        rows += page
        start = page[-1]["fundingTime"] + 1
        if len(page) < 1000:
            break
    df = pd.DataFrame(rows)
    return pd.DataFrame({"rate": df["fundingRate"].astype(float).to_numpy()},
                        index=pd.to_datetime(df["fundingTime"], unit="ms", utc=True))


def from_archive(sym: str) -> pd.DataFrame:
    parts = []
    for y in range(2019, 2027):
        for m in range(1, 13):
            url = (f"https://data.binance.vision/data/futures/um/monthly/fundingRate/{sym}/"
                   f"{sym}-fundingRate-{y}-{m:02d}.zip")
            r = requests.get(url, headers=UA, timeout=30)
            if r.status_code != 200:
                continue
            z = zipfile.ZipFile(io.BytesIO(r.content))
            parts.append(pd.read_csv(z.open(z.namelist()[0])))
    if not parts:
        raise RuntimeError("archive empty")
    df = pd.concat(parts)
    tcol = next(c for c in df.columns if "time" in c.lower())
    rcol = next(c for c in df.columns if "rate" in c.lower())
    out = pd.DataFrame({"rate": df[rcol].astype(float).to_numpy()}, index=pd.to_datetime(df[tcol], unit="ms", utc=True))
    return out[~out.index.duplicated()].sort_index()


def load(sym: str) -> tuple[pd.DataFrame, str]:
    try:
        return from_api(sym), "Binance API"
    except Exception as e:
        print(f"{sym}: API not reachable ({str(e)[:80]}), using the public archive")
        return from_archive(sym), "Binance archive"


def longest_negative_days(rates: pd.Series) -> int:
    daily = rates.resample("D").sum()
    best = run = 0
    for v in daily:
        run = run + 1 if v < 0 else 0
        best = max(best, run)
    return best


def main():
    lines = ["## Funding carry on Binance: own the coin, short the same amount of its future", "",
             f"Return on your money each year, after {FEES:.1%} fees once, with ${CAPITAL:.2f} of capital per $1 hedged.", ""]
    yearly, summary = {}, []
    for sym in SYMBOLS:
        try:
            df, src = load(sym)
        except Exception as e:
            print(f"{sym}: no data ({e})")
            continue
        r = df["rate"]
        print(f"{sym}: {len(r)} funding payments {r.index[0]:%Y-%m-%d} to {r.index[-1]:%Y-%m-%d} ({src})")
        by_year = r.groupby(r.index.year).sum() / CAPITAL
        yearly[sym] = by_year
        monthly = r.resample("ME").sum()
        days = (r.index[-1] - r.index[0]).days
        total = (r.sum() - FEES) / CAPITAL
        # Switching version: only hold while the last 7 days of funding were positive on average
        avg7 = r.rolling("7D").mean().shift(1)
        on = (avg7 > 0).astype(int)
        trips = int(((on.diff() == 1).sum()) + on.iloc[0])
        switch = ((r * on).sum() - FEES * trips) / CAPITAL
        last90 = r[r.index >= r.index[-1] - pd.Timedelta(days=90)]
        summary.append(
            f"| {sym.replace('USDT', '')} | {r.index[0]:%Y-%m} | {total / days * 365:+.1%} | {switch / days * 365:+.1%} "
            f"| {(monthly < 0).mean():.0%} | {monthly.min() / CAPITAL:+.2%} | {longest_negative_days(r)} "
            f"| {last90.sum() / CAPITAL * 365 / 90:+.1%} |")
    years = sorted({y for s in yearly.values() for y in s.index})
    lines += ["| Coin | " + " | ".join(str(y) for y in years) + " |", "|---" * (len(years) + 1) + "|"]
    for sym, s in yearly.items():
        lines.append(f"| {sym.replace('USDT', '')} | " + " | ".join(f"{s.get(y, np.nan):+.1%}" if y in s.index else "–"
                                                                for y in years) + " |")
    lines += ["", "| Coin | Since | Per year, always on | Per year, only when 7-day funding > 0 | Months negative "
              "| Worst month | Longest losing run (days) | Last 90 days, per year |",
              "|---|---|---|---|---|---|---|---|"] + summary
    lines += ["", "Partial years: the first year starts when the future was listed; this year runs to today."]
    text = "\n".join(lines)
    print(text)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


if __name__ == "__main__":
    main()
