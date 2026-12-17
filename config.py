"""Settings for the analysis bot. Edit these or set them as environment variables."""
import os
import re

# Where alerts go: "email" (Gmail) or "telegram". ntfy push alerts are added whenever NTFY_TOPIC is set.
NOTIFY = os.getenv("NOTIFY") or "email"

# Gmail: use a Google app password (myaccount.google.com/apppasswords), NOT your normal password
GMAIL_USER = os.getenv("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")
ALERT_TO = os.getenv("ALERT_TO") or GMAIL_USER

# Telegram (optional): get the token from @BotFather, then run `python bot.py --chat-ids` to find your chat id
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
if TELEGRAM_CHAT_ID and not TELEGRAM_CHAT_ID.startswith("@"):     # "Id: 123456789" pasted whole still works
    _m = re.search(r"-?\d{5,}", TELEGRAM_CHAT_ID)
    TELEGRAM_CHAT_ID = _m.group(0) if _m else TELEGRAM_CHAT_ID

# ntfy push alerts (free app, no account or phone number): subscribe to a hard-to-guess topic in the app
# and put the same name in the NTFY_TOPIC secret. Letters, numbers, - and _ only.
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "")
NTFY_SERVER = os.getenv("NTFY_SERVER") or "https://ntfy.sh"

# Deriv: 1089 is Deriv's public test app id. Register your own free one at api.deriv.com
DERIV_APP_ID = os.getenv("DERIV_APP_ID") or "1089"

# Markets the backtest checks (Deriv symbol codes)
SYMBOLS = [
    "R_75",        # Volatility 75
    "R_100",       # Volatility 100
    "1HZ75V",      # Volatility 75 (1s)
    "BOOM1000",
    "CRASH1000",
    "frxEURUSD",
    "frxGBPUSD",
    "frxXAUUSD",   # Gold
]

# Live alerts: only the markets where each strategy backtested positive (4 Dec 2026)
CRT_SYMBOLS = ["R_75", "CRASH1000"]   # ~1 year of H4 data, positive on both
SMC_SYMBOLS = []                      # off: too few trades to prove an edge yet

# Timeframes in seconds
LTF = 900      # M15 - liquidity sweep + CHoCH setup
HTF = 14400    # H4  - CRT setup

# Strategy settings
SWING_N = 3          # candles each side to confirm a swing high/low
LOOKBACK = 150       # candles the SMC detector looks back over
MIN_RR = 1.5         # minimum reward:risk for an SMC alert
MAX_RR = 5.0         # SMC target is capped at this RR
TREND_EMA = 0        # CRT trend filter (H4 EMA length); 0 = off. Tested at 50: it made results worse
CRT_MIN_RR = 1.5     # minimum reward:risk for a CRT alert
SL_BUFFER_ATR = 0.25 # SMC: stop goes this fraction of ATR beyond the sweep wick
CRT_SL_BUFFER_ATR = 0.1  # CRT: same, for the H4 candle wick

# ---- Candlestick Bible strategy (bible.py): TREND + LEVEL + SIGNAL
# Off until a market passes BOTH the backtest and the luck check (Actions -> Backtest -> strategy bible).
BIBLE_SYMBOLS = []
BIBLE_TF = 3600            # H1 signals (book: trade the 1H / 4H / daily, never the 5-minute)
BIBLE_HTF = 86400          # D1 trend (book: read the daily before you trade the 1H)
BIBLE_SWING_N = 3          # candles each side to confirm a swing (structure, levels, targets)
BIBLE_MIN_RR = 2.0         # book: skip anything under 2:1
BIBLE_MAX_RR = 5.0         # target is capped at this RR
BIBLE_MIN_CONFLUENCE = 1   # levels the signal must reject: S/R, Fib 50-61.8%, 21 MA (book: 1 or 2 is enough)
BIBLE_SL_BUFFER_ATR = 0.1  # stop goes this fraction of ATR beyond the pattern
BIBLE_SIGNALS = ["PIN", "ENGULF", "IB_FAKE", "IB_BRK"]   # pin bar, engulfing, inside-bar fakey, inside-bar breakout
BIBLE_COUNT = 1500         # H1 candles pulled per live scan (about 2 months: enough for the D1 trend)

# Alerts only fire for candles that closed within this many seconds (GitHub runs can start a few minutes late)
FRESH_WINDOW = int(os.getenv("FRESH_WINDOW") or 1020)

# Paper trading (paper.py): every alert is logged and scored as if you took it, in paper.json.
# A scorecard comes every 7 days and a verdict after 13 weeks. Set PAPER=off to stop it.
PAPER = (os.getenv("PAPER") or "on") != "off"
PAPER_CLOSE_ALERTS = (os.getenv("PAPER_CLOSE_ALERTS") or "on") != "off"   # a message when a paper trade closes
PAPER_SHUFFLES = int(os.getenv("PAPER_SHUFFLES") or 200)                   # luck check size
