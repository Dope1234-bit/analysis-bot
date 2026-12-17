"""Decades of free daily candles, for testing slow strategies. The live bot does not use this.

Deriv keeps about one year of candles: far too little to test a strategy that trades a few times a
year per market. This pulls daily candles from Yahoo Finance instead (forex since 2003, gold and
silver since 2000, stock indices since the 1980s-90s) and cleans out obvious bad prints.

  python history.py --out prices      # saves prices/<MARKET>.csv and prints what it got
"""
import argparse
import os
import time

import numpy as np
import pandas as pd

START = "1990-01-01"

# market: (Yahoo symbol, Deriv symbol for live alerts, asset class)
MARKETS = {
    "EURUSD": ("EURUSD=X", "frxEURUSD", "forex"),
    "GBPUSD": ("GBPUSD=X", "frxGBPUSD", "forex"),
    "USDJPY": ("JPY=X", "frxUSDJPY", "forex"),
    "AUDUSD": ("AUDUSD=X", "frxAUDUSD", "forex"),
    "USDCAD": ("CAD=X", "frxUSDCAD", "forex"),
    "USDCHF": ("CHF=X", "frxUSDCHF", "forex"),
    "NZDUSD": ("NZDUSD=X", "frxNZDUSD", "forex"),
    "GOLD": ("GC=F", "frxXAUUSD", "metal"),
    "SILVER": ("SI=F", "frxXAGUSD", "metal"),
    "OIL": ("BZ=F", "", "energy"),            # Brent: WTI went below zero in April 2020
    "US500": ("^GSPC", "OTC_SPC", "index"),
    "US100": ("^NDX", "OTC_NDX", "index"),
    "US30": ("^DJI", "OTC_DJI", "index"),
    "DE40": ("^GDAXI", "OTC_GDAXI", "index"),
    "UK100": ("^FTSE", "OTC_FTSE", "index"),
    "JP225": ("^N225", "OTC_N225", "index"),
}

SPIKE = {"forex": 0.08, "metal": 0.15, "energy": 0.25, "index": 0.15}   # one-day jump that reverses


def from_yahoo(symbol: str) -> pd.DataFrame:
    import yfinance as yf
    for attempt in range(3):
        try:
            df = yf.download(symbol, start=START, interval="1d", auto_adjust=False,
                             progress=False, multi_level_index=False, threads=False)
            if len(df):
                return df.rename(columns=str.lower)[["open", "high", "low", "close"]]
        except Exception as e:      # rate limits and timeouts: wait and retry
            print(f"  {symbol}: attempt {attempt + 1} failed: {e}")
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"no data from Yahoo for {symbol}")


def clean(df: pd.DataFrame, asset: str) -> tuple[pd.DataFrame, dict]:
    """Drop one-day spikes that snap straight back, repair broken opens, make high/low contain open/close."""
    df = df.copy().astype(float)
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[df["close"] > 0].dropna(subset=["close"])
    for k in ("open", "high", "low"):
        df.loc[~(df[k] > 0), k] = np.nan            # missing or zero: rebuilt below

    # A bad print shows up as a big jump that fully reverses the next day.
    thr, dropped = SPIKE[asset], 0
    while True:
        r = np.log(df["close"]).diff().to_numpy()
        bad = np.where((np.abs(r[1:-1]) > thr) & (np.abs(r[2:]) > thr)
                       & (np.sign(r[1:-1]) != np.sign(r[2:])))[0] + 1
        if not len(bad):
            break
        df = df.drop(df.index[bad])
        dropped += len(bad)

    # A missing open, or one far from the last close with no news to explain it, becomes the last close.
    prev = df["close"].shift(1)
    broken = df["open"].isna() | (np.abs(np.log(df["open"] / prev)) > 3 * thr)
    broken &= prev.notna()
    df.loc[broken, "open"] = prev[broken]
    df["open"] = df["open"].fillna(df["close"])
    df["high"] = df[["open", "high", "low", "close"]].max(axis=1)
    df["low"] = df[["open", "high", "low", "close"]].min(axis=1)

    df = df[df.index < pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()]   # today's candle isn't finished
    rng = np.log(df["high"] / df["low"])
    wild = rng > 8 * rng.rolling(50, min_periods=10).median()
    notes = {"spikes_dropped": dropped, "opens_fixed": int(broken.sum()),
             "flat_bars": float((rng <= 0).mean()), "wild_ranges": int(wild.sum())}
    return df[["open", "high", "low", "close"]], notes


def load(folder: str) -> dict[str, pd.DataFrame]:
    """Read back the CSVs saved by this script: {market: daily OHLC frame}."""
    out = {}
    for m in MARKETS:
        path = os.path.join(folder, f"{m}.csv")
        if os.path.exists(path):
            out[m] = pd.read_csv(path, index_col=0, parse_dates=True)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="prices")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    lines = ["| Market | From | To | Days | Spikes dropped | Flat bars |", "|---|---|---|---|---|---|"]
    for m, (sym, _, asset) in MARKETS.items():
        try:
            df, notes = clean(from_yahoo(sym), asset)
        except Exception as e:
            print(f"{m}: FAILED ({e})")
            lines.append(f"| {m} | failed | | | | |")
            continue
        df.to_csv(os.path.join(a.out, f"{m}.csv"), float_format="%.6g")
        line = (f"| {m} | {df.index[0]:%Y-%m-%d} | {df.index[-1]:%Y-%m-%d} | {len(df)} "
                f"| {notes['spikes_dropped']} | {notes['flat_bars']:.1%} |")
        print(line, f"opens fixed {notes['opens_fixed']}, wild ranges {notes['wild_ranges']}")
        lines.append(line)
        time.sleep(1)
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write("### Price history\n\n" + "\n".join(lines) + "\n\n")


if __name__ == "__main__":
    main()
