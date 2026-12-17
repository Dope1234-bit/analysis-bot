"""Analysis bot: scans Deriv markets every M15 close and sends setups to your phone (ntfy), Gmail or Telegram.

  python bot.py --chat-ids   # find your Telegram chat id
  python bot.py --once       # one scan, then exit
  python bot.py --dry-run    # scan forever but save charts locally instead of sending
  python bot.py --paper-report   # send the paper trading scorecard now
  python bot.py              # run forever
"""
import argparse
import html
import glob
import json
import os
import time
import traceback

import config as C
import paper
from bible import bible, settings_from
from chart import render
from data import get_candles
from detector import crt, smc_sweep
from emailer import send_email
from ntfy import plain, send_ntfy
from telegram import diagnose, print_chat_ids, send_photo, send_text

STATE_FILE = "sent.json"
os.makedirs("charts", exist_ok=True)


def load_sent() -> set:
    try:
        with open(STATE_FILE) as f:
            return set(json.load(f))
    except FileNotFoundError:
        return set()


def save_sent(sent: set) -> None:
    with open(STATE_FILE, "w") as f:
        json.dump(sorted(sent)[-2000:], f)


def fmt(x: float) -> str:
    return f"{x:.5f}" if abs(x) < 10 else f"{x:.2f}"


def caption(s) -> str:
    icon = "🔴" if s.direction == "SELL" else "🟢"
    lines = [
        f"{icon} <b>{s.direction} {s.symbol}</b> — {s.strategy}",
        *([s.note] if s.note else []),
        f"Entry: <code>{fmt(s.entry)}</code>",
        f"SL: <code>{fmt(s.sl)}</code>",
        f"TP: <code>{fmt(s.tp)}</code>",
        f"RR: <b>1:{s.rr:.1f}</b>",
        f"{'Level' if s.strategy == 'Bible' else 'Swept level'}: {fmt(s.key_level)}",
    ]
    if s.choch_level is not None:
        lines.append(f"CHoCH level: {fmt(s.choch_level)}")
    lines.append("\n⚠️ Check the lower timeframe before you enter. This is analysis, not a trade order.")
    return "\n".join(lines)


def channels() -> list[str]:
    """Every alert channel that's set up: Telegram whenever its token and chat id are set, ntfy whenever
    NTFY_TOPIC is set, email when Gmail is set (unless NOTIFY says telegram)."""
    out = []
    if C.TELEGRAM_TOKEN and C.TELEGRAM_CHAT_ID:
        out.append("telegram")
    if C.GMAIL_USER and C.GMAIL_APP_PASSWORD and C.NOTIFY != "telegram":
        out.append("email")
    if C.NTFY_TOPIC:
        out.append("ntfy")
    return out


def notify(text: str, image: str | None, subject: str, urgent: bool = False) -> None:
    """Send to every channel that's set up. Only fails if none of them worked."""
    chans, errors = channels(), []
    for ch in chans:
        try:
            if ch == "telegram":
                if image and len(text) <= 1024:            # Telegram's limit for a photo caption
                    send_photo(C.TELEGRAM_TOKEN, C.TELEGRAM_CHAT_ID, image, text)
                elif image:
                    send_photo(C.TELEGRAM_TOKEN, C.TELEGRAM_CHAT_ID, image, f"<b>{html.escape(subject)}</b>")
                    send_text(C.TELEGRAM_TOKEN, C.TELEGRAM_CHAT_ID, text[:4096])
                else:
                    send_text(C.TELEGRAM_TOKEN, C.TELEGRAM_CHAT_ID, text[:4096])
            elif ch == "email":
                send_email(C.GMAIL_USER, C.GMAIL_APP_PASSWORD, C.ALERT_TO, subject, text, image)
            else:
                send_ntfy(C.NTFY_SERVER, C.NTFY_TOPIC, subject, plain(text), image, 4 if urgent else None)
        except Exception as e:
            errors.append(f"{ch}: {e}")
    if errors:
        print("Alert channel failed:", "; ".join(errors))
        if len(errors) == len(chans):
            raise RuntimeError("no alert channel worked")


def configured() -> bool:
    return bool(channels())


def is_fresh(epoch: int, granularity: int) -> bool:
    """Only alert on candles that closed during the last scan window (avoids stale alerts on startup)."""
    return time.time() - (epoch + granularity) < C.FRESH_WINDOW


def scan(sent: set, dry_run: bool, book: dict | None = None) -> int:
    found = 0
    for sym in dict.fromkeys(C.SMC_SYMBOLS + C.CRT_SYMBOLS + C.BIBLE_SYMBOLS):
        try:
            setups = []
            if sym in C.SMC_SYMBOLS:
                ltf = get_candles(sym, C.LTF, 300, C.DERIV_APP_ID)
                setups += [(s, ltf, C.LTF) for s in smc_sweep(ltf, sym, C.SWING_N, C.LOOKBACK, C.MIN_RR, C.SL_BUFFER_ATR, C.MAX_RR)
                           if is_fresh(s.candle_epoch, C.LTF)]
            if sym in C.CRT_SYMBOLS:
                htf = get_candles(sym, C.HTF, 60, C.DERIV_APP_ID)
                setups += [(s, htf, C.HTF) for s in crt(htf, sym, C.CRT_MIN_RR, C.CRT_SL_BUFFER_ATR, C.TREND_EMA)
                           if is_fresh(s.candle_epoch, C.HTF)]
            if sym in C.BIBLE_SYMBOLS:
                sig = get_candles(sym, C.BIBLE_TF, C.BIBLE_COUNT, C.DERIV_APP_ID)
                setups += [(s, sig, C.BIBLE_TF) for s in bible(sig, sym, **settings_from(C))
                           if is_fresh(s.candle_epoch, C.BIBLE_TF)]
            for s, df, tf in setups:
                if s.id in sent:
                    continue
                path = render(df, s, f"charts/{s.id.replace('|', '_')}.png")
                if dry_run:
                    print(caption(s), "\n->", path, "\n")
                else:
                    notify(caption(s), path, f"{s.direction} {s.symbol} — {s.strategy} (RR 1:{s.rr:.1f})", urgent=True)
                sent.add(s.id)
                if book is not None:
                    paper.add(book, s, tf)
                found += 1
        except Exception:
            print(f"[{sym}] error:\n{traceback.format_exc()}")
    save_sent(sent)
    return found


def say(text: str, subject: str, dry_run: bool) -> None:
    """A plain message (no chart). Paper trading messages must never stop a scan."""
    if dry_run:
        print(text, "\n")
        return
    try:
        notify(html.escape(text, quote=False), None, subject)
    except Exception as e:
        print("Message not sent:", e)


def fetch(symbol: str, tf: int, count: int):
    return get_candles(symbol, tf, count, C.DERIV_APP_ID)


def paper_round(book: dict, dry_run: bool) -> None:
    """Close paper trades that hit their stop or target; send the weekly scorecard when it's due."""
    now = time.time()
    for t in paper.update(book, fetch, now):
        if C.PAPER_CLOSE_ALERTS:
            say(paper.closed_text(t, book), f"Paper trade closed: {t['symbol']} {t['r_net']:+.2f}R", dry_run)
    final = paper.is_final(book, now)
    if final or paper.card_due(book, now):
        say(paper.scorecard(book, fetch, now, C.PAPER_SHUFFLES, final),
            "Paper trading verdict" if final else "Paper trading scorecard", dry_run)
        book["last_card"] = int(now)
        book["verdict_sent"] = book.get("verdict_sent") or final
    paper.save(book)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--chat-ids", action="store_true")
    ap.add_argument("--test-alert", action="store_true", help="send one test message and exit")
    ap.add_argument("--paper-report", action="store_true", help="send the paper trading scorecard now and exit")
    a = ap.parse_args()

    if a.chat_ids:
        return print_chat_ids(C.TELEGRAM_TOKEN)
    if not a.dry_run and not configured():
        if a.once:   # scheduled run before alerts are set up: skip quietly instead of failing
            print("Alerts not set up yet (add the NTFY_TOPIC secret, or GMAIL_USER + GMAIL_APP_PASSWORD). Skipping scan.")
            return
        raise SystemExit("Alerts not set up: add NTFY_TOPIC, or GMAIL_USER + GMAIL_APP_PASSWORD (or Telegram secrets), or use --dry-run.")

    if a.test_alert:
        if C.TELEGRAM_TOKEN:
            print(diagnose(C.TELEGRAM_TOKEN, C.TELEGRAM_CHAT_ID))
        sample = next(iter(sorted(glob.glob("showcase/*.png"))), None)   # proves charts get through too
        return notify("✅ Test alert — your analysis bot can reach you." + ("\n(The chart is an old sample.)" if sample else ""),
                      sample, "Analysis bot test")

    if a.paper_report:
        book, new = paper.load()
        if new:
            return say("📒 Paper trading hasn't started yet: it starts with the next scan.", "Paper trading", a.dry_run)
        return say(paper.scorecard(book, fetch, time.time(), C.PAPER_SHUFFLES), "Paper trading scorecard", a.dry_run)

    sent = load_sent()
    book = None
    if C.PAPER:
        book, new = paper.load()
        if new:
            say(f"📒 Paper trading is on. Every alert from now is scored as if you took it. A scorecard comes "
                f"every 7 days, and the verdict on {paper.date_str(book['started'] + paper.WEEKS * paper.WEEK)}.",
                "Paper trading is on", a.dry_run)
            paper.save(book)
    if not a.dry_run and not a.once:
        notify(f"✅ Analysis bot online — scanning {len(set(C.SMC_SYMBOLS + C.CRT_SYMBOLS + C.BIBLE_SYMBOLS))} markets.", None, "Analysis bot online")
    while True:
        n = scan(sent, a.dry_run, book)
        if book is not None:
            paper_round(book, a.dry_run)
        print(time.strftime("%H:%M:%S"), f"scan done, {n} new setup(s)"
              + (f", {len(book['open'])} paper trade(s) open" if book is not None else ""))
        if a.once:
            break
        time.sleep(C.LTF - (time.time() % C.LTF) + 5)   # wake 5s after the next M15 close


if __name__ == "__main__":
    main()
