import asyncio, json, time, websockets
from data import URL
async def main():
    now = int(time.time())
    async with websockets.connect(URL, open_timeout=20, max_size=2**24) as ws:
        for back in (0.5, 0.9, 1.1, 2, 7, 21, 60):
            for mode in ("end", "start_end"):
                e = now - int(back * 86400)
                req = {"ticks_history": "BOOM1000", "style": "ticks", "count": 5000, "end": str(e)}
                if mode == "start_end":
                    req["start"] = str(e - 1800)
                await ws.send(json.dumps(req)); m = json.loads(await ws.recv())
                if "error" in m:
                    print(back, mode, "ERROR", m["error"]); continue
                t = m["history"]["times"]
                print(f"back {back}d {mode}: n={len(t)} first {(t[0]-e)/3600:+.2f}h last {(t[-1]-e)/3600:+.2f}h vs requested end")
asyncio.run(main())
