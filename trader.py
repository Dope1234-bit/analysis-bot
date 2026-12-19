"""Auto-trader for Libz's Fib break setup on a Deriv DEMO Options account (multipliers).

Every run (every 5 minutes):
  1. Looks after open trades: when the TP1 half closes in profit, moves the runner's stop to
     about breakeven; closes anything older than 12 hours; reports trades that finished.
  2. Checks each market's last closed M5 candle for a new setup and opens it:
     two contracts, half the risk each. Contract 1 takes profit at 161.8, contract 2 at 423.6.

It only ever connects to the DEMO account: the account is picked by account_type == "demo",
and the WebSocket must be the /ws/demo gateway, or nothing is bought.

Secrets: DERIV_TOKEN (a Personal Access Token with the trade scope) and DERIV_APP (the app id of
the PAT app you registered at developers.deriv.com). Never printed.
"""
import argparse
import asyncio
import html
import itertools
import json
import re
import os
import time

import requests
import websockets

import bot
import fibbreak
from data import get_candles

API = "https://api.derivws.com"
STATE = "trades.json"
TOKEN = os.getenv("DERIV_TOKEN", "").strip()
APP = os.getenv("DERIV_APP", "").strip()
# Money management (Candlestick Trading Bible: beginners risk at most 1% a trade, 2% at most in total)
RISK_PCT = float(os.getenv("TRADE_RISK_PCT") or 1)      # % of the demo balance lost if the stop is hit
RISK_FIXED = float(os.getenv("TRADE_RISK") or 0)        # or a fixed $ amount instead, if set
MAX_OPEN = int(os.getenv("TRADE_MAX_OPEN") or 2)        # trades open at once (2 x 1% = 2% at risk)
DAY_STOP_R = float(os.getenv("TRADE_DAY_STOP") or 3)    # stop for the day after losing this many R
STREAK_STOP = int(os.getenv("TRADE_STREAK_STOP") or 4)  # or after this many losses in a row today
HARARE = 2 * 3600
K = float(os.getenv("TRADE_STRONG") or 2)               # strong candle = K x average range
STOP = os.getenv("TRADE_STOP") or "50"                  # "50" = 50% level, "0" = far end of strong candle
MIN_RR1 = float(os.getenv("TRADE_MIN_RR1") or 1)        # book: TP1 must pay at least what we risk
# Market:side pairs. Default = the side that made money in the backtest on every market.
MARKETS = os.getenv("TRADE_MARKETS") or "BOOM1000:SELL"
# v2 (19 Dec 2026), frozen for 150 trades: Boom 1000 sells only, strong candle must touch the M5 21 MA,
# whole position closes at TP1 (no runner). Chosen in improve_test.py; this demo run is its real test.
EXIT = os.getenv("TRADE_EXIT") or "tp1"                 # "tp1" = one contract to TP1; "split" = 50/50 TP1 + TP2
LEVEL = (os.getenv("TRADE_LEVEL") or "on") != "off"
VERSION = os.getenv("TRADE_VERSION") or "v2 Boom1000 MA21 TP1-only"
TARGET_TRADES = 150
MAX_AGE = 12 * 3600
_ids = itertools.count(1)


# ---------- Deriv connection ----------

def headers():
    return {"Authorization": f"Bearer {TOKEN}", "Deriv-App-ID": APP}


def demo_account():
    r = requests.get(f"{API}/trading/v1/options/accounts", headers=headers(), timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"Deriv said {r.status_code} listing accounts: {r.text[:300]}")
    demos = [a for a in r.json().get("data", []) if a.get("account_type") == "demo" and a.get("status") != "inactive"]
    if not demos:
        raise RuntimeError("No demo Options account on this token. Create one on Deriv (Options demo) first.")
    return demos[0]


def ws_url(account_id):
    r = requests.post(f"{API}/trading/v1/options/accounts/{account_id}/otp", headers=headers(), timeout=20)
    if r.status_code != 200:
        raise RuntimeError(f"Deriv said {r.status_code} on login: {r.text[:300]}")
    url = r.json()["data"]["url"]
    if "/ws/demo" not in url:
        raise RuntimeError("Refusing to trade: Deriv gave a non-demo connection.")
    return url


class Deriv:
    def __init__(self, url):
        self.url = url

    async def __aenter__(self):
        self.ws = await websockets.connect(self.url, open_timeout=20, max_size=2**24)
        return self

    async def __aexit__(self, *a):
        await self.ws.close()

    async def call(self, msg: dict) -> dict:
        rid = next(_ids)
        await self.ws.send(json.dumps({**msg, "req_id": rid}))
        while True:
            m = json.loads(await asyncio.wait_for(self.ws.recv(), 30))
            if m.get("req_id") == rid:
                return m


# ---------- state ----------

def load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {"open": [], "closed": [], "seen": []}


def save(st):
    st["seen"] = st["seen"][-300:]
    with open(STATE, "w") as f:
        json.dump(st, f, indent=1)


def money(x):
    return f"{'+' if x >= 0 else '-'}${abs(x):.2f}"


# ---------- trading ----------

def draw(df, sig, symbol, path):
    """The setup chart: last 60 candles, the strong candle marked, the fib levels and the entry."""
    import os
    import matplotlib
    matplotlib.use("Agg")
    import mplfinance as mpf
    os.makedirs(os.path.dirname(path), exist_ok=True)
    d = df.tail(60)[["open", "high", "low", "close"]].rename(columns=str.capitalize)
    lv = [("0", sig["fib0"], "#888888"), ("50 (SL)" if STOP == "50" else "50", (sig["fib0"] + sig["fib100"]) / 2, "#d62728" if STOP == "50" else "#888888"),
          ("100", sig["fib100"], "#888888"), ("161.8 (TP1)", sig["tp1"], "#2ca02c"), ("423.6 (TP2)" if EXIT != "tp1" else "423.6", sig["tp2"], "#2ca02c" if EXIT != "tp1" else "#bbbbbb"),
          ("Entry", sig["entry"], "#1f77b4")]
    if STOP == "0":
        lv[0] = ("0 (SL)", sig["fib0"], "#d62728")
    style = mpf.make_mpf_style(base_mpf_style="charles", y_on_right=False)
    fig, axes = mpf.plot(d, type="candle", style=style, returnfig=True, figsize=(11, 6),
                         hlines=dict(hlines=[v for _, v, _ in lv], colors=[c for _, _, c in lv],
                                     linestyle="--", linewidths=1.1),
                         title=f"{symbol}  Fib break  {sig['side']}  (M5)", ylabel="")
    ax = axes[0]
    x = len(d) + 0.5
    ax.set_xlim(-1, len(d) + 14)                         # room on the right for the level names
    for name, v, c in lv:
        ax.text(x, v, f"{name}  {v:.2f}", color=c, fontsize=9, va="center", ha="left")
    ts = [int(t.timestamp()) for t in d.index]
    if sig["strong_epoch"] in ts:
        i = ts.index(sig["strong_epoch"])
        ax.axvspan(i - 0.5, i + 0.5, color="#ffcc00", alpha=0.25)
    fig.savefig(path, dpi=110, bbox_inches="tight")
    return path


def size(sig, mult_range, risk, parts=2):
    """Pick the multiplier and stake so that hitting the stop loses risk/parts per contract."""
    e, dist = sig["entry"], abs(sig["entry"] - sig["sl"])
    if dist <= 0:
        return None
    ok = [m for m in mult_range if m * dist / e <= 0.5]      # stop loss must stay well under the stake
    if not ok:
        return None
    m = max(ok)
    half = risk / parts
    stake = max(round(half * e / (m * dist), 2), 1.0)       # targets below are worked out from this stake
    tp1 = stake * m * abs(sig["tp1"] - e) / e
    tp2 = stake * m * abs(sig["tp2"] - e) / e
    return {"multiplier": m, "stake": stake, "sl": round(half, 2),
            "tp1": round(tp1, 2), "tp2": round(tp2, 2)}


async def buy(d, cur, symbol, side, stake, mult, sl, tp):
    m = await d.call({"buy": 1, "price": stake, "parameters": {
        "amount": stake, "basis": "stake", "contract_type": "MULTDOWN" if side == "SELL" else "MULTUP",
        "currency": cur, "underlying_symbol": symbol, "multiplier": mult,
        "limit_order": {"stop_loss": sl, "take_profit": tp}}})
    if "error" in m:
        raise RuntimeError(m["error"].get("message", m["error"]))
    return m["buy"]


async def poc(d, cid):
    m = await d.call({"proposal_open_contract": 1, "contract_id": cid})
    if "error" in m:
        raise RuntimeError(m["error"].get("message", m["error"]))
    return m["proposal_open_contract"]


async def breakeven(d, t):
    """Move the runner's stop as close to breakeven as Deriv allows. Returns (stop amount or False, error)."""
    amount = round(max(0.1, 0.02 * t["stake"]), 2)
    for _ in range(2):
        u = await d.call({"contract_update": 1, "contract_id": t["c2"], "limit_order": {"stop_loss": amount}})
        if "error" not in u:
            return amount, None
        err = str(u["error"].get("message", u["error"]))
        m = re.search(r"higher than ([0-9.]+?)\.?$", err.strip()) or re.search(r"higher than ([0-9]+(?:\.[0-9]+)?)", err)
        if not m:
            return False, err
        amount = round(float(m.group(1)), 2)             # Deriv's own minimum stop
    return False, err


async def manage(d, st, dry):
    now = time.time()
    for t in list(st["open"]):
        try:
            await manage_one(d, st, t, now, dry)
        except Exception as e:                           # one bad trade must not stop the rest
            print(f"Could not check {t['symbol']} trade: {e}")


async def manage_one(d, st, t, now, dry):
        c1 = await poc(d, t["c1"])
        c2 = await poc(d, t["c2"]) if t.get("c2") else {"is_sold": 1, "profit": 0}   # TP1-only: no runner
        sold1, sold2 = bool(c1.get("is_sold")), bool(c2.get("is_sold"))
        if sold1 and float(c1.get("profit", 0)) > 0 and not sold2 and not t.get("be_tried"):
            t["be_tried"] = True                         # one attempt and one message, not every 5 minutes
            ok, err = await breakeven(d, t)
            t["be"] = ok
            bot.say(f"✅ TP1 hit on {t['side']} {t['symbol']} ({money(float(c1['profit']))}). "
                    + (f"Runner's stop moved to breakeven (max loss now ${ok:.2f})." if ok
                       else f"Couldn't move the runner's stop: {err}. It keeps its original stop."),
                    f"Demo TP1: {t['symbol']}", dry)
        if now - t["opened"] > MAX_AGE:
            for cid, sold in ((t["c1"], sold1), (t.get("c2"), sold2)):
                if cid and not sold:
                    await d.call({"sell": cid, "price": 0})
            c1 = await poc(d, t["c1"])
            c2 = await poc(d, t["c2"]) if t.get("c2") else {"is_sold": 1, "profit": 0}
            sold1, sold2 = True, True
        if sold1 and sold2:
            p = float(c1.get("profit", 0)) + float(c2.get("profit", 0))
            risk = t.get("risk", 10)
            t.update(closed=int(now), profit=round(p, 2), r=round(p / risk, 2),
                     p1=float(c1.get("profit", 0)), p2=float(c2.get("profit", 0)))
            st["open"].remove(t)
            st["closed"].append(t)
            n = len(st["closed"])
            tot = sum(x["profit"] for x in st["closed"])
            totr = sum(x.get("r", 0) for x in st["closed"])
            wins = sum(x["profit"] > 0 for x in st["closed"])
            today = [x for x in st["closed"] if day(x["closed"]) == day(now)]
            slip = slippage(t)
            ver = [x for x in st["closed"] if x.get("version") == t.get("version")]
            vr = [x.get("r", 0) for x in ver]
            bot.say(f"{'🟢' if p > 0 else '🔴'} Demo trade closed: {t['side']} {t['symbol']} {money(p)} ({p / risk:+.2f}R)\n"
                    + (f"Half 1: {money(t['p1'])}, half 2: {money(t['p2'])}\n" if t.get("c2") else "")
                    + (f"⚡ {slip}\n" if slip else "") +
                    f"\nToday: {len(today)} trades, {sum(x.get('r', 0) for x in today):+.2f}R\n"
                    + (f"{t['version']}: {len(ver)}/{TARGET_TRADES} trades, {sum(r > 0 for r in vr)} winners, "
                       f"{sum(vr):+.2f}R, avg {sum(vr) / len(vr):+.3f}R\n" if t.get("version") else "") +
                    f"All demo trades: {n}, {totr:+.2f}R ({money(tot)})",
                    f"Demo closed: {t['symbol']} {money(p)}", dry)


def day(ts):
    """The trading day in Harare time, so the daily stop resets at midnight there."""
    return time.strftime("%Y-%m-%d", time.gmtime(ts + HARARE))


def slippage(t):
    """Say so when a spike jumped a stop: the loss was bigger than the stop allowed."""
    planned = t.get("risk", 10) / (2 if t.get("c2") else 1)
    notes = []
    halves = [("half 1" if t.get("c2") else "the", t["p1"], planned)]
    if t.get("c2"):
        halves.append(("half 2", t["p2"], t["be"] if t.get("be") else planned))
    for name, p, cap in halves:
        if p < 0 and -p > cap * 1.1:
            notes.append(f"{name} stop slipped: planned -${cap:.2f}, got {money(p)}")
    return "; ".join(notes)


def blocked(st, now, dry):
    """Discipline rules. Returns why no new trade may open, or None."""
    if len(st["open"]) >= MAX_OPEN:
        return f"{MAX_OPEN} trades already open"
    today = sorted((x for x in st["closed"] if day(x["closed"]) == day(now)), key=lambda x: x["closed"])
    day_r = sum(x.get("r", 0) for x in today)
    streak = 0
    for x in reversed(today):
        if x["profit"] >= 0:
            break
        streak += 1
    why = None
    if day_r <= -DAY_STOP_R:
        why = f"daily stop: down {day_r:.2f}R today"
    elif streak >= STREAK_STOP:
        why = f"daily stop: {streak} losses in a row"
    if why and st.get("paused") != day(now):
        st["paused"] = day(now)
        bot.say(f"🛑 Demo bot stopped for today ({why}). Open trades keep their stops; new trades start "
                f"again after midnight. Discipline over revenge trading.", "Demo bot: daily stop", dry)
    return why


async def scan(d, cur, st, dry, balance):
    busy = {t["symbol"] for t in st["open"]}
    risk = round(RISK_FIXED or balance * RISK_PCT / 100, 2)
    for pair in MARKETS.split(","):
        why = blocked(st, time.time(), dry)
        if why:
            print("No new trades:", why)
            return
        symbol, _, allowed = pair.strip().partition(":")
        if not symbol or symbol in busy:
            continue
        df = await asyncio.to_thread(get_candles, symbol, 300, 80)   # get_candles runs its own event loop
        sig = fibbreak.signal_on_last(df, K, STOP, MIN_RR1, LEVEL)
        if not sig or (allowed and sig["side"] != allowed.upper()):
            continue
        sid = f"{symbol}|{sig['signal_epoch']}"
        if sid in st["seen"] or time.time() - sig["signal_epoch"] > 600 + 300:   # late runs skip it
            continue
        if not dry:
            st["seen"].append(sid)
        cf = await d.call({"contracts_for": symbol})
        mults = sorted({m for c in cf.get("contracts_for", {}).get("available", [])
                        if c.get("contract_category") == "multiplier" for m in c.get("multiplier_range", [])})
        parts = 1 if EXIT == "tp1" else 2
        sz = size(sig, mults, risk, parts)
        if not sz:
            print(f"{symbol}: setup skipped, stop too wide for any multiplier")
            continue
        text = (f"🤖 DEMO {sig['side']} {symbol} (Fib break, M5, {VERSION})\n"
                f"Entry ~{sig['entry']:.2f}  SL {sig['sl']:.2f}\nTP1 {sig['tp1']:.2f} (1:{sig['rr1']:.1f})"
                + (f"  TP2 {sig['tp2']:.2f}" if parts == 2 else "  (whole position)") + "\n"
                f"Risk ${risk:.2f} ({risk / balance * 100:.1f}% of ${balance:,.0f}): "
                f"{parts} x ${sz['stake']:.2f} stake at x{sz['multiplier']}")
        if dry:
            print("DRY RUN, would open:\n" + text)
            print("chart:", draw(df, sig, symbol, f"charts/demo_{symbol}_{sig['signal_epoch']}.png"))
            continue
        b1 = None
        try:
            b1 = await buy(d, cur, symbol, sig["side"], sz["stake"], sz["multiplier"], sz["sl"], sz["tp1"])
            b2 = (await buy(d, cur, symbol, sig["side"], sz["stake"], sz["multiplier"], sz["sl"], sz["tp2"])
                  if parts == 2 else None)
        except Exception as e:
            if b1:                                       # never leave half a trade open
                await d.call({"sell": b1["contract_id"], "price": 0})
            bot.say(f"⚠️ Demo trade on {symbol} failed: {e}", f"Demo trade failed: {symbol}", dry)
            continue
        st["open"].append({"id": sid, "symbol": symbol, "side": sig["side"], "opened": int(time.time()),
                           "c1": b1["contract_id"], "c2": b2["contract_id"] if b2 else None, "stake": sz["stake"],
                           "multiplier": sz["multiplier"], "risk": risk, "version": VERSION, "exit": EXIT,
                           **{k: sig[k] for k in ("entry", "sl", "tp1", "tp2")}})
        busy.add(symbol)
        try:
            img = draw(df, sig, symbol, f"charts/demo_{symbol}_{sig['signal_epoch']}.png")
            bot.notify(html.escape(text, quote=False), img, f"Demo {sig['side']} {symbol}")
        except Exception as e:                           # no chart? still send the text
            print("Chart failed:", e)
            bot.say(text, f"Demo {sig['side']} {symbol}", dry)


async def run(dry):
    acc = demo_account()
    st = load()
    async with Deriv(ws_url(acc["account_id"])) as d:
        await manage(d, st, dry)
        await scan(d, acc.get("currency") or "USD", st, dry, float(acc.get("balance") or 10000))
    save(st)


async def check(test_buy):
    acc = demo_account()
    print(f"Demo account found: balance {acc.get('balance')} {acc.get('currency')}")
    async with Deriv(ws_url(acc["account_id"])) as d:
        print("Logged in to the demo trading connection.")
        if test_buy:
            b = await buy(d, acc.get("currency") or "USD", "BOOM1000", "SELL", 1.0, 100, 0.5, 0.5)
            print(f"Test buy OK: contract {b['contract_id']} for ${b['buy_price']}")
            await asyncio.sleep(3)
            s = await d.call({"sell": b["contract_id"], "price": 0})
            print("Test sell:", "OK, sold for $" + str(s["sell"]["sold_for"]) if "sell" in s else s.get("error"))


def look_only():
    """No Deriv login needed: just say what each market's last closed M5 candle shows."""
    for pair in MARKETS.split(","):
        symbol, _, allowed = pair.strip().partition(":")
        df = get_candles(symbol, 300, 80)
        sig = fibbreak.signal_on_last(df, K, STOP, MIN_RR1, LEVEL)
        when = df.index[-1].strftime("%H:%M UTC")
        if sig and (not allowed or sig["side"] == allowed.upper()):
            print(f"{symbol}: SETUP {sig['side']} on the {when} candle: entry {sig['entry']:.2f}, "
                  f"SL {sig['sl']:.2f}, TP1 {sig['tp1']:.2f}, TP2 {sig['tp2']:.2f}")
        else:
            print(f"{symbol}: no setup on the {when} candle" + (f" (a {sig['side']} was skipped: only {allowed} allowed)" if sig else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="look for setups but don't buy")
    ap.add_argument("--check", action="store_true", help="check the token and demo account")
    ap.add_argument("--loop", type=int, default=0, help="keep running for this many minutes, once per M5 close")
    ap.add_argument("--test-buy", action="store_true", help="with --check: buy and sell a $1 demo contract")
    a = ap.parse_args()
    if a.dry_run and not (TOKEN and APP):
        look_only()
        return
    if not (TOKEN and APP):
        raise SystemExit("Add the DERIV_TOKEN and DERIV_APP secrets first (see README, 'Demo auto-trading').")
    if a.check:
        asyncio.run(check(a.test_buy))
    elif a.loop:
        loop(a.loop, a.dry_run)
    else:
        asyncio.run(run(a.dry_run))


def loop(minutes, dry):
    """Run once now, then just after every M5 candle closes, until the time is up.
    The workflow starts a fresh loop when this one ends, so trading never stops."""
    end = time.time() + minutes * 60
    while True:
        try:
            asyncio.run(run(dry))
            print(time.strftime("%H:%M:%S UTC", time.gmtime()), "checked")
        except Exception as e:                   # a bad round must not end the loop
            print(time.strftime("%H:%M:%S UTC", time.gmtime()), "round failed:", e)
        nxt = (int(time.time()) // 300 + 1) * 300 + 8     # 8 seconds after the next close
        if nxt > end:
            break
        time.sleep(max(0, nxt - time.time()))


if __name__ == "__main__":
    main()
