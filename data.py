"""Pulls candles from Deriv's free WebSocket API."""
import asyncio
import json

import pandas as pd
import websockets

# Deriv's public market-data gateway (no login or app id needed)
URL = "wss://api.derivws.com/trading/v1/options/ws/public"
PAGE = 5000   # most candles Deriv sends per request


async def _fetch(symbol: str, granularity: int, count: int, app_id: str, end: str = "latest") -> dict:
    async with websockets.connect(URL, open_timeout=20, max_size=2**24) as ws:
        await ws.send(json.dumps({
            "ticks_history": symbol,
            "style": "candles",
            "granularity": granularity,
            "count": count,
            "end": end,
            "adjust_start_time": 1,
        }))
        return json.loads(await asyncio.wait_for(ws.recv(), 30))


def get_candles(symbol: str, granularity: int, count: int = 300, app_id: str = "1089") -> pd.DataFrame:
    """Return CLOSED candles only (the still-forming last candle is dropped).
    Over 5000 candles are fetched in pages, going back in time until Deriv runs out of history."""
    pages, end, left = [], "latest", count
    while left > 0:
        want = min(left, PAGE)
        msg = asyncio.run(_fetch(symbol, granularity, want, app_id, end))
        if "error" in msg:
            if pages:          # no older history: keep what we have
                break
            raise RuntimeError(f"{symbol}: {msg['error']['message']}")
        page = pd.DataFrame(msg.get("candles") or [])
        if page.empty:
            break
        page["epoch"] = page["epoch"].astype(int)
        pages.append(page)
        left -= len(page)
        if len(page) < want:
            break
        end = str(int(page["epoch"].min()) - 1)
    if not pages:
        raise RuntimeError(f"{symbol}: no candles returned")
    df = pd.concat(pages).drop_duplicates("epoch").sort_values("epoch")
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(float)
    df.index = pd.to_datetime(df["epoch"], unit="s", utc=True)
    return df[["epoch", "open", "high", "low", "close"]].iloc[:-1]
