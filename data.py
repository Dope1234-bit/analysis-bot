"""Pulls candles from Deriv's free WebSocket API."""
import asyncio
import json

import pandas as pd
import websockets

# Deriv's public market-data gateway (no login or app id needed)
URL = "wss://api.derivws.com/trading/v1/options/ws/public"
PAGE = 2000   # Deriv answers with at most ~2000 candles' worth of time per request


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
    Bigger counts are fetched in pages of ~2000, going back in time until Deriv has no older candles."""
    pages, end, have, oldest = [], "latest", 0, None
    for _ in range(200):                          # safety stop
        msg = asyncio.run(_fetch(symbol, granularity, PAGE if pages else min(count, PAGE), app_id, end))
        if "error" in msg:
            if pages:                             # no older history: keep what we have
                break
            raise RuntimeError(f"{symbol}: {msg['error']['message']}")
        page = pd.DataFrame(msg.get("candles") or [])
        if page.empty:
            break
        page["epoch"] = page["epoch"].astype(int)
        first = int(page["epoch"].min())
        if oldest is not None and first >= oldest:   # nothing older came back
            break
        pages.append(page)
        have, oldest = have + len(page), first
        if have >= count:
            break
        end = str(first - 1)
    if not pages:
        raise RuntimeError(f"{symbol}: no candles returned")
    df = pd.concat(pages).drop_duplicates("epoch").sort_values("epoch").tail(count)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col].astype(float)
    df.index = pd.to_datetime(df["epoch"], unit="s", utc=True)
    return df[["epoch", "open", "high", "low", "close"]].iloc[:-1]
