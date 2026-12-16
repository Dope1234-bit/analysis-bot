"""Candlestick Bible strategy: TREND + LEVEL + SIGNAL.

Rules from "The Candlestick Trading Bible" (trend, level, signal, top-down analysis, 2:1 minimum),
with the trend read as BoS / CHoCH market structure (the SAIGEx video idea).

TREND - higher timeframe (book: look at the daily before trading the 1H)
  Swing highs/lows by the bot's usual rule. A close above the last swing high is a break of
  structure (BoS) if we were already bullish, or a change of character (CHoCH) if we were
  bearish: either way the trend is now UP. Mirror for DOWN. Only trades with this trend.

LEVEL - signal timeframe. The signal candle must reject at least MIN_CONFLUENCE of:
  S/R   : the last swing high price broke (old resistance -> support) or the last higher low
  Fib   : the 50%-61.8% retracement of the latest impulse leg
  21 MA : the 21 simple moving average (dynamic support / resistance)

SIGNAL - the candle that just closed, in the trend's direction:
  PIN     pin bar: tail at least 2x the body and 60% of the candle
  ENGULF  engulfing bar: opposite colour, its body swallows the previous body
  IB_FAKE inside-bar false breakout: wick breaks the inside bar, close back inside the mother bar
  IB_BRK  inside-bar breakout: close breaks out of the mother bar

TRADE
  Entry = signal close. SL beyond the signal's extreme (the mother bar for IB_BRK) + a small buffer.
  TP = the next swing high/low (the next level). Skipped unless reward:risk >= MIN_RR (book: 2).

Everything here only uses candles that have already closed, so backtests can't peek ahead.
"""
import numpy as np
import pandas as pd

from detector import Setup

SIGNALS = ("PIN", "ENGULF", "IB_FAKE", "IB_BRK")
NAMES = {"PIN": "Pin bar", "ENGULF": "Engulfing bar",
         "IB_FAKE": "Inside-bar false breakout", "IB_BRK": "Inside-bar breakout"}
TF_NAMES = {900: "M15", 1800: "M30", 3600: "H1", 7200: "H2", 14400: "H4", 28800: "H8", 86400: "D1"}


def confirmed_swings(h: np.ndarray, l: np.ndarray, n: int):
    """Boolean arrays of swing highs / lows (same rule as detector.swing_points).
    A swing at candle j is only KNOWN once candle j + n has closed."""
    size = len(h)
    sh, sl = np.zeros(size, bool), np.zeros(size, bool)
    for j in range(n, size - n):
        if h[j] >= h[j - n:j].max() and h[j] > h[j + 1:j + n + 1].max():
            sh[j] = True
        if l[j] <= l[j - n:j].min() and l[j] < l[j + 1:j + n + 1].min():
            sl[j] = True
    return sh, sl


def structure(h: np.ndarray, l: np.ndarray, c: np.ndarray, n: int) -> np.ndarray:
    """Trend after each candle closes: +1 up, -1 down, 0 not known yet (BoS / CHoCH on closes)."""
    sh, sl = confirmed_swings(h, l, n)
    trend = np.zeros(len(c), int)
    t, ph, pl = 0, np.nan, np.nan          # ph / pl = latest swing high / low not broken yet
    for i in range(len(c)):
        j = i - n
        if j >= 0:
            if sh[j]:
                ph = h[j]
            if sl[j]:
                pl = l[j]
        if ph == ph and c[i] > ph:         # (x == x) is False for NaN
            t, ph = 1, np.nan              # BoS if we were up already, CHoCH if we were down
        elif pl == pl and c[i] < pl:
            t, pl = -1, np.nan
        trend[i] = t
    return trend


def resample(df: pd.DataFrame, seconds: int) -> pd.DataFrame:
    """Build higher-timeframe candles from lower ones (buckets line up with Deriv's, on epoch)."""
    bucket = (df["epoch"].to_numpy() // seconds) * seconds
    g = df.groupby(bucket, sort=True)
    out = pd.DataFrame({"open": g["open"].first(), "high": g["high"].max(),
                        "low": g["low"].min(), "close": g["close"].last()})
    out["epoch"] = out.index.astype("int64")
    return out


def htf_trend(df: pd.DataFrame, tf: int, htf: int, n: int) -> np.ndarray:
    """For each signal candle: the higher-timeframe trend from the last FULLY CLOSED htf candle."""
    big = resample(df, htf)
    trend = structure(big["high"].to_numpy(), big["low"].to_numpy(), big["close"].to_numpy(), n)
    big_close = big["epoch"].to_numpy() + htf
    sig_close = df["epoch"].to_numpy() + tf
    k = np.searchsorted(big_close, sig_close, side="right") - 1
    return np.where(k >= 0, trend[np.clip(k, 0, None)], 0)


def _prev(a: np.ndarray, k: int) -> np.ndarray:
    out = np.full(len(a), np.nan)
    out[k:] = a[:-k]
    return out


def scan(df: pd.DataFrame, symbol: str, tf: int = 3600, htf: int = 86400, n: int = 3,
         min_rr: float = 2.0, max_rr: float = 5.0, min_confluence: int = 1,
         sl_buffer_atr: float = 0.1, level_tol_atr: float = 0.25, fib_lookback: int = 50,
         tp_lookback: int = 200, signals=SIGNALS) -> list[tuple[int, Setup]]:
    """Every setup in df as (candle index, Setup). Each one only uses candles up to its own index."""
    if len(df) < 60:
        return []
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    epochs = df["epoch"].to_numpy()
    size = len(c)
    rng = h - l
    body = np.abs(c - o)
    up_wick, lo_wick = h - np.maximum(o, c), np.minimum(o, c) - l
    atr = pd.Series(rng).rolling(14).mean().to_numpy()
    ma = pd.Series(c).rolling(21).mean().to_numpy()
    trend = htf_trend(df, tf, htf, n)

    o1, h1, l1, c1, b1, r1 = (_prev(x, 1) for x in (o, h, l, c, body, rng))
    h2, l2, r2 = (_prev(x, 2) for x in (h, l, rng))
    with np.errstate(invalid="ignore"):
        big = rng >= 0.5 * atr
        # candle i-1 sits inside mother i-2, and the mother is a big candle (book: "big and large")
        inside = (h1 <= h2) & (l1 >= l2) & (r1 < r2) & (r2 >= _prev(atr, 2))
        bull = {
            "PIN": big & (lo_wick >= 2 * body) & (lo_wick >= 0.6 * rng) & (up_wick <= 0.2 * rng),
            "ENGULF": (c > o) & (c1 < o1) & (o <= c1) & (c >= o1) & (body > b1),
            "IB_FAKE": inside & (l < l1) & (c > l1) & (c <= h2),
            "IB_BRK": inside & (c > h2),
        }
        bear = {
            "PIN": big & (up_wick >= 2 * body) & (up_wick >= 0.6 * rng) & (lo_wick <= 0.2 * rng),
            "ENGULF": (c < o) & (c1 > o1) & (o >= c1) & (c <= o1) & (body > b1),
            "IB_FAKE": inside & (h > h1) & (c < h1) & (c >= l2),
            "IB_BRK": inside & (c < l2),
        }

    # Levels known at each candle: latest swing high/low, and the latest swing each side that was broken
    sh, sl = confirmed_swings(h, l, n)
    last_sh, last_sl = np.full(size, np.nan), np.full(size, np.nan)
    flip_up, flip_dn = np.full(size, np.nan), np.full(size, np.nan)
    cur_h = cur_l = pend_h = pend_l = fu = fd = np.nan
    for i in range(size):
        flip_up[i], flip_dn[i] = fu, fd          # broken BEFORE this candle
        j = i - n
        if j >= 0 and sh[j]:
            cur_h = pend_h = h[j]
        if j >= 0 and sl[j]:
            cur_l = pend_l = l[j]
        last_sh[i], last_sl[i] = cur_h, cur_l
        if pend_h == pend_h and c[i] > pend_h:
            fu, pend_h = pend_h, np.nan           # resistance broken -> becomes support
        if pend_l == pend_l and c[i] < pend_l:
            fd, pend_l = pend_l, np.nan           # support broken -> becomes resistance
    sh_idx, sl_idx = np.flatnonzero(sh), np.flatnonzero(sl)

    htf_name = TF_NAMES.get(htf, f"{htf}s")
    out = []
    for i in range(30, size):
        d = int(trend[i])
        if d == 0 or not atr[i] == atr[i] or not ma[i] == ma[i]:
            continue
        sig = bull if d == 1 else bear
        kind = next((k for k in signals if sig[k][i]), None)
        if kind is None:
            continue

        # the pattern's extreme (where the stop goes and what must touch the level)
        if d == 1:
            ext = {"PIN": l[i], "IB_FAKE": l[i], "ENGULF": min(l[i], l[i - 1]),
                   "IB_BRK": min(l[i - 2], l[i - 1], l[i])}[kind]
        else:
            ext = {"PIN": h[i], "IB_FAKE": h[i], "ENGULF": max(h[i], h[i - 1]),
                   "IB_BRK": max(h[i - 2], h[i - 1], h[i])}[kind]
        tol = level_tol_atr * atr[i]

        factors = []
        for lvl in ((flip_up[i], last_sl[i]) if d == 1 else (flip_dn[i], last_sh[i])):
            if lvl == lvl and ((d == 1 and ext <= lvl + tol and c[i] > lvl) or
                               (d == -1 and ext >= lvl - tol and c[i] < lvl)):
                factors.append(("S/R", lvl))
                break
        lo = max(0, i - fib_lookback)
        if d == 1:
            a = lo + int(np.argmax(h[lo:i]))
            if a > lo:
                top, bottom = h[a], l[lo:a].min()
                if top - bottom >= 2 * atr[i]:
                    z50, z618 = top - 0.5 * (top - bottom), top - 0.618 * (top - bottom)
                    if z618 - tol <= ext <= z50 + tol and c[i] > z618:
                        factors.append(("Fib 50-61.8%", z50))
        else:
            a = lo + int(np.argmin(l[lo:i]))
            if a > lo:
                bottom, top = l[a], h[lo:a].max()
                if top - bottom >= 2 * atr[i]:
                    z50, z618 = bottom + 0.5 * (top - bottom), bottom + 0.618 * (top - bottom)
                    if z50 - tol <= ext <= z618 + tol and c[i] < z618:
                        factors.append(("Fib 50-61.8%", z50))
        if (d == 1 and ext <= ma[i] + tol and c[i] > ma[i]) or (d == -1 and ext >= ma[i] - tol and c[i] < ma[i]):
            factors.append(("21 MA", ma[i]))
        if len(factors) < min_confluence:
            continue

        entry, buf = c[i], sl_buffer_atr * atr[i]
        stop = ext - buf if d == 1 else ext + buf
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        # TP: the next swing on the other side (book: the next support/resistance level)
        if d == 1:
            k = sh_idx[(sh_idx + n <= i) & (sh_idx >= i - tp_lookback)]
            above = h[k][h[k] > entry]
            tp = above.min() if len(above) else entry + min_rr * risk
            rr = (tp - entry) / risk
        else:
            k = sl_idx[(sl_idx + n <= i) & (sl_idx >= i - tp_lookback)]
            below = l[k][l[k] < entry]
            tp = below.max() if len(below) else entry - min_rr * risk
            rr = (entry - tp) / risk
        if rr > max_rr:
            rr = max_rr
            tp = entry + d * max_rr * risk
        if rr < min_rr - 1e-9:
            continue
        note = f"{NAMES[kind]} at {' + '.join(f[0] for f in factors)} · {htf_name} trend {'up' if d == 1 else 'down'}"
        out.append((i, Setup(symbol, "Bible", "BUY" if d == 1 else "SELL", float(entry), float(stop),
                             float(tp), float(rr), float(factors[0][1]), None, int(epochs[i]), note)))
    return out


def settings_from(cfg) -> dict:
    """The BIBLE_* values in config.py as keyword arguments for scan() / bible()."""
    return dict(tf=cfg.BIBLE_TF, htf=cfg.BIBLE_HTF, n=cfg.BIBLE_SWING_N, min_rr=cfg.BIBLE_MIN_RR,
                max_rr=cfg.BIBLE_MAX_RR, min_confluence=cfg.BIBLE_MIN_CONFLUENCE,
                sl_buffer_atr=cfg.BIBLE_SL_BUFFER_ATR, signals=tuple(cfg.BIBLE_SIGNALS))


def bible(df: pd.DataFrame, symbol: str, **settings) -> list[Setup]:
    """Live use: setups on the candle that just closed."""
    last = len(df) - 1
    return [s for i, s in scan(df, symbol, **settings) if i == last]
