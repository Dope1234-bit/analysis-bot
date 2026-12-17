"""Throwaway check: the weekly scorecard on real Deriv candles, as if paper trading began 14 days ago."""
import time
import bot
import paper

book, _ = paper.load()
now = time.time()
book["started"] = int(now - 14 * 86400)
t0 = time.time()
print(paper.scorecard(book, bot.fetch, now, 200))
print(f"(took {time.time() - t0:.1f}s)")
