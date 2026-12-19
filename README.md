# Analysis Bot (Deriv → Telegram)

Scans Deriv markets every 15 minutes on GitHub's free servers and emails you a chart when it finds:
- **SMC Sweep (M15):** swing high/low → CHoCH → liquidity sweep candle. TP = the opposite liquidity.
- **CRT (H4):** a candle sweeps the previous candle's high/low and closes back inside. TP = the other side of the range.

- **Bible (H1, D1 trend):** The Candlestick Trading Bible's trend + level + signal method (see below). Off until a market passes the luck check.

Alerts only. It never places trades. No PC needed, and your phone doesn't have to stay on.

## Phone setup
1. **Alerts, pick one (or both):**
   - **ntfy push notifications (easiest, no phone number):** install the ntfy app (Play Store or App Store), tap +,
     and subscribe to a hard-to-guess topic name such as `libz-` plus 12 random letters and numbers
     (letters, numbers, - and _ only). Anyone who knows the name can read your alerts.
   - **Gmail:** turn on 2-Step Verification on your Google account, then go to
     myaccount.google.com/apppasswords → create one called "analysis bot" → copy the 16-letter password.
2. **GitHub:** create a free account, then a **public** repo called `analysis-bot` with these files in it.
3. **Secrets:** in the repo, go to Settings → Secrets and variables → Actions → New repository secret, and add:
   - `NTFY_TOPIC` = your ntfy topic name (for push alerts), and/or
   - `GMAIL_USER` = your Gmail address and `GMAIL_APP_PASSWORD` = the 16-letter app password
   - `ALERT_TO` (optional) = a different address to receive the email alerts
4. **Test:** go to Actions → Test alert → Run workflow. You should get a notification (or email) with a sample chart within a minute.
5. **Backtest:** go to Actions → Backtest → Run workflow (leave it on `ALL`) and open the finished run to see the results table.
6. **Go live:** go to Actions → Scan markets → Enable. After that it runs by itself every 15 minutes.

Alerts go to every channel you've set up. Telegram: add the secrets `TELEGRAM_TOKEN` (from @BotFather) and `TELEGRAM_CHAT_ID` (your id from @userinfobot), then press Start in your bot's chat once.

## Tuning (config.py — you can edit it in the GitHub app)
`SYMBOLS`: delete the markets that backtested negative.
`MIN_RR`, `CRT_MIN_RR`, `SWING_N`, `SL_BUFFER_ATR`, `LTF`/`HTF`.
`BIBLE_SYMBOLS` turns the Bible strategy on for a market; `BIBLE_*` are its settings.

## The Bible strategy (bible.py)
Rules from The Candlestick Trading Bible, with the trend read as BoS / CHoCH structure:
- **Trend (D1):** a close above the last swing high = BoS / CHoCH up, below the last swing low = down. Only trades with it.
- **Level (H1):** the signal candle must reject an old swing level (resistance turned support), the 50–61.8% Fib zone, or the 21 MA.
- **Signal:** pin bar, engulfing bar, inside-bar false breakout, or inside-bar breakout.
- **Trade:** entry at the close, SL just past the pattern, TP at the next swing. Skipped under 2:1 (the book's rule).

## Luck check (do this before switching anything on)
Patterns, structure and levels all read the *order* candles came in. The luck check shuffles that order
(each candle keeps its size and shape), reruns the same strategy 100+ times, and tells you how many
shuffles did as well as the real result. If shuffled candles do just as well, the "edge" is luck.

On your phone: **Actions → Backtest → Run workflow**, pick the symbol and strategy, set `luck` to 200.
1. Only add a market to `CRT_SYMBOLS` / `BIBLE_SYMBOLS` if the luck check shows **p ≤ 0.01**. Testing many markets
   or settings makes lucky winners: with 8 markets, expect one or two to look good by chance.
2. Then confirm on candles it has never seen: raise `count` and set `until` to a date before the period you tuned on,
   or watch 2–3 months of live alerts.
3. Set `spread` to your broker's spread (in price units) so trading costs are counted.

## Paper trading (paper.py)
Every alert is logged in `paper.json` as if you took it, and scored by itself: entry at the signal candle's close
(like the backtests), stop hit first = −1R, target hit first = +RR, both in one candle = a loss. Results are after
estimated costs (spread + 3% a year in overnight fees).
- You get a message each time a paper trade closes, and a scorecard every 7 days with a luck check on the same candles.
- After 13 weeks: a verdict. PASS only if the strategy made money after costs **and** beat 95% of shuffled copies.
- Scorecard any time: **Actions → Paper scorecard → Run workflow**.
- Turn it off with a `PAPER` secret set to `off` (close messages only: `PAPER_CLOSE_ALERTS` = `off`).

## Good to know
- GitHub's scheduled runs can start a few minutes late, and the alert says which candle it's from. Check price before you enter.
- If the repo gets no activity for 60 days, GitHub pauses the schedule. The bot's own commits count as activity, but if it stops, open Actions and enable the workflow again.

## Demo auto-trading (Fib break on Boom/Crash, M5)

`trader.py` trades Libz's Fib break setup on a **Deriv demo Options account** (multipliers). It
refuses to run on anything but the demo connection. Every 5 minutes it:

- opens a setup as two contracts, half the risk each: one takes profit at 161.8, one at 423.6;
- moves the second one's stop to breakeven once the first takes profit;
- closes anything still open after 12 hours;
- sends every open, TP1 and close to Telegram and ntfy. Trades are logged in `trades.json`.

Money management (from The Candlestick Trading Bible, plus a daily stop):
- each trade risks 1% of the demo balance (`TRADE_RISK_PCT`; or a fixed $ with `TRADE_RISK`);
- at most 2 trades open at once, so never more than 2% at risk (`TRADE_MAX_OPEN`);
- no new trades for the rest of the day (Harare time) after losing 3R, or 4 losses in a row
  (`TRADE_DAY_STOP`, `TRADE_STREAK_STOP`); open trades keep their stops;
- every close reports if a spike jumped the stop, today's R and the running total.

Defaults: strong candle = 2x the average range, stop at the 50% level, and only the
side that made money in the backtest (sell Boom, buy Crash) on Boom/Crash 1000 and 500. Change with the
secrets `TRADE_RISK`, `TRADE_MARKETS` (e.g. `BOOM1000:SELL,CRASH1000:BUY`; leave the side off for both).

Setup (two secrets):
1. Log in at https://developers.deriv.com, open the Dashboard and register an application of type PAT.
   Its app id goes in the secret `DERIV_APP`.
2. In the Dashboard's API tokens section, create a token with the **trade** scope. It goes in `DERIV_TOKEN`.
3. Make sure you have a demo Options account on Deriv.
4. Actions → Demo trader → Run workflow → `check`, then `test-buy`.
5. Nothing else: each run of the trader lasts about an hour, checking after every M5 close, and the
   scan job (every 15 minutes) starts a new one whenever none is running.

### v2 (from 19 Dec 2026, frozen for 150 trades)

The 60-day tick tests (`exit_test.py`, `improve_test.py` on branch `exit-test`) showed the original
Fib break losing about 0.15-0.2R a trade on real fills. v2 is the one lead worth a forward test:
**Boom 1000 sells only, the strong candle must touch the M5 21 MA, and the whole position closes at TP1**
(no runner). On the unseen last 20 days it was flat (+0.02R a trade, range -0.24 to +0.27), so expect
break-even at best. Rules stay frozen until 150 trades; Telegram shows the count and average R for v2.
Pass: average R above zero with its 95% range clear of zero. Otherwise the auto-trader is retired.
Old behaviour: `TRADE_MARKETS`, `TRADE_EXIT=split`, `TRADE_LEVEL=off`.

Backtest: `fib_test.py` (Actions → Fib break test). See the honest caveat there: on M5 candles we can't
see whether a spike jumped past the stop, so the backtest gives a best case and a worst case.
