"""Which multiplier contracts Deriv offers on Boom/Crash (public API, no login)."""
import asyncio, json
import websockets
from data import URL

SYMS = ["BOOM1000", "CRASH1000", "BOOM500", "CRASH500", "BOOM300N", "CRASH300N"]

async def main():
    async with websockets.connect(URL, open_timeout=20, max_size=2**24) as ws:
        for s in SYMS:
            await ws.send(json.dumps({"contracts_for": s}))
            m = json.loads(await asyncio.wait_for(ws.recv(), 30))
            if "error" in m:
                print(s, "ERROR", m["error"]); continue
            av = m["contracts_for"]["available"]
            mult = [c for c in av if c.get("contract_category") == "multiplier"]
            print(f"\n{s}: {len(av)} contracts, {len(mult)} multiplier")
            for c in mult:
                keep = {k: c.get(k) for k in ("contract_type", "multiplier_range", "min_stake", "max_stake",
                                               "cancellation_range", "contract_display")}
                print("  ", json.dumps(keep))
            if not mult:
                print("   keys:", list(av[0].keys()) if av else None); print("   types:", sorted({c.get("contract_type") for c in av}))

asyncio.run(main())
