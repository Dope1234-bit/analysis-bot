"""Luck check: does a strategy beat the SAME candles put in random order?

Candle patterns, market structure and levels all read the order the candles came in. So shuffle
that order (every candle keeps its own size and shape, the market keeps its volatility), run the
exact same strategy again, and repeat. If the real result doesn't beat nearly all the shuffles,
what the backtest found is what luck looks like on this market, not an edge.
"""
import numpy as np


def shuffle_candles(df, seed: int, keep_gaps: bool = False):
    """Same candles, random order, chained so each one opens where the last one closed.

    keep_gaps=True (for daily candles): each candle also keeps its overnight gap from the close
    before it, so the shuffled market has exactly the same total move and the same day-to-day sizes.
    """
    rng = np.random.default_rng(seed)
    o, h, l, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    up, down, move = np.log(h / o), np.log(l / o), np.log(c / o)
    if keep_gaps:
        gap = np.log(o[1:] / c[:-1])
        p = rng.permutation(len(df) - 1) + 1          # the first candle stays first
        step = gap[p - 1] + move[p]                    # close-to-close move of each shuffled day
        closes = c[0] * np.exp(np.concatenate([[0.0], np.cumsum(step)]))
        opens = np.concatenate([[o[0]], closes[:-1] * np.exp(gap[p - 1])])
        p = np.concatenate([[0], p])
        out = df.copy()
        out["open"], out["high"] = opens, opens * np.exp(up[p])
        out["low"], out["close"] = opens * np.exp(down[p]), closes
        return out
    p = rng.permutation(len(df))
    up, down, move = up[p], down[p], move[p]
    opens = o[0] * np.exp(np.concatenate([[0.0], np.cumsum(move[:-1])]))
    out = df.copy()
    out["open"], out["high"] = opens, opens * np.exp(up)
    out["low"], out["close"] = opens * np.exp(down), opens * np.exp(move)
    return out


def luck_check(df, run, shuffles: int = 100, seed: int = 1):
    """run(df) -> list of trade results in R. Returns (real total R, [total R of each shuffle])."""
    real = float(sum(run(df)))
    fake = [float(sum(run(shuffle_candles(df, seed + k)))) for k in range(shuffles)]
    return real, fake


def luck_report(real: float, fake: list[float]) -> str:
    n = len(fake)
    beat = sum(f >= real for f in fake)
    p = (beat + 1) / (n + 1)
    if p <= 0.01:
        verdict = "Beats random order. Next: confirm it on candles it has never seen before trusting it."
    elif p <= 0.05:
        verdict = "Borderline. If you tested several markets or settings, this is still likely luck."
    else:
        verdict = "Not better than random order: the result is luck, not an edge."
    return (f"Luck check: {beat} of {n} shuffled copies did as well or better (p = {p:.2f}), "
            f"median shuffle {np.median(fake):+.1f}R, best shuffle {max(fake):+.1f}R. {verdict}")
