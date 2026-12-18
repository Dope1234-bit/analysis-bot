import asyncio, json, websockets
from data import URL
async def main():
    async with websockets.connect(URL, open_timeout=20, max_size=2**24) as ws:
        for end in ("latest", None):
            req = {"ticks_history": "BOOM1000", "style": "ticks", "count": 5000, "end": "latest"}
            if end is None:
                req["end"] = str(int(prev) - 1)
            await ws.send(json.dumps(req)); m = json.loads(await ws.recv())
            if "error" in m: print(m["error"]); return
            t = m["history"]["times"]; prev = t[0]
            import collections
            c = collections.Counter(t)
            print(len(t), t[0], t[-1], "span s", t[-1]-t[0], "max per second", max(c.values()), "unique", len(c), "pip", m.get("pip_size"), "keys", list(m.keys()))
asyncio.run(main())
