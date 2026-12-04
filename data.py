"""Pulls candles from Deriv's free WebSocket API."""
import asyncio
import json

import pandas as pd
import websockets

# Deriv's public market-data gateway (no login or app id needed)
URL = "wss://api.derivws.com/trading/v1/options/ws/public"


async def _fetch(symbol: str, granularity: int, count: int, app_id: str) -> dict:
    async with websockets.connect(URL, open_timeout=20, max_size=2**24) as ws:
        await ws.send(json.dumps({
            "ticks_history": symbol,
            "style": "candles",
            "granularity": granularity,
            "count": count,
            "end": "latest",
            "adjust_start_time": 1,
        }))
        return json.loads(await asyncio.wait_for(ws.recv(), 30))


def get_candles(symbol: str, granularity: int, count: int = 300, app_id: str = "1089") -> pd.DataFrame:
    """Return CLOSED candles only (the still-forming last candle is dropped). Max count is 5000."""
    msg = asyncio.run(_fetch(symbol, granularity, count, app_id))
    if "error" in msg:
        raise RuntimeError(f"{symbol}: {msg['error']['message']}")
    df = pd.DataFrame(msg["candles"])
    df["epoch"] = df["epoch"].astype(int)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(float)
    df.index = pd.to_datetime(df["epoch"], unit="s", utc=True)
    return df[["epoch", "open", "high", "low", "close"]].iloc[:-1]
