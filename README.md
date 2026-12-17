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

Alerts go to every channel you've set up. To use Telegram instead of Gmail: add the secrets `NOTIFY` = `telegram`, `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID`.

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

## Trend test (trend.py, trend_test.py)
Deriv keeps about a year of candles, too little to judge slow strategies. The trend test pulls 20–35 years of
free daily candles from Yahoo (7 forex majors, gold, silver, Brent oil, 6 stock indices) and runs two
trend-following rules from published research, unchanged:
- **Breakout:** close at a 100-day high → buy next open (100-day low → sell). Stop 3 ATR. Out after a close at a 50-day low/high.
- **Momentum:** each month, long if the market is up over 12 months, short if down.

Costs come off every trade (0.05% spread, 3% a year for holding overnight), then the luck check shuffles every
market 200 times. A rule passes only if it makes money after costs overall **and** since 2013 (after the research
came out), beats 95% of the shuffles, and wins in at least half the markets.

On your phone: **Actions → Trend test → Run workflow**. Results show on the run's page.

## Survey (survey.py): every strategy on every market
CRT (H4), Bible (H1) and SMC (M15) on ~35 Deriv markets (synthetics, forex, gold, silver, indices), plus CRT,
Bible, SMC, breakout and momentum on 20–37 years of daily Yahoo candles. Each market is split in half: a
strategy passes only if it makes money after costs **and** beats 95% of shuffles in the first half **and**
again in the second half it never saw. Runs as parallel GitHub jobs: **Actions → Survey → Run workflow**.

## Good to know
- GitHub's scheduled runs can start a few minutes late, and the alert says which candle it's from. Check price before you enter.
- If the repo gets no activity for 60 days, GitHub pauses the schedule. The bot's own commits count as activity, but if it stops, open Actions and enable the workflow again.
