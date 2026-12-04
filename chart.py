"""Draws the alert chart: candles plus entry / SL / TP / swept level / CHoCH lines."""
import matplotlib

matplotlib.use("Agg")
import mplfinance as mpf  # noqa: E402


def render(df, s, path: str, bars: int = 120) -> str:
    d = df.tail(bars)[["open", "high", "low", "close"]].rename(columns=str.capitalize)
    lines = [s.entry, s.sl, s.tp, s.key_level]
    colors = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e"]
    if s.choch_level is not None:
        lines.append(s.choch_level)
        colors.append("#9467bd")
    mpf.plot(
        d, type="candle", style="charles",
        hlines=dict(hlines=lines, colors=colors, linestyle="--", linewidths=1.2),
        title=f"{s.symbol}  {s.strategy}  {s.direction}",
        ylabel="", figsize=(10, 6),
        savefig=dict(fname=path, dpi=110, bbox_inches="tight"),
    )
    return path
