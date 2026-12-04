"""Settings for the analysis bot. Edit these or set them as environment variables."""
import os

# Where alerts go: "email" (Gmail) or "telegram"
NOTIFY = os.getenv("NOTIFY") or "email"

# Gmail: use a Google app password (myaccount.google.com/apppasswords), NOT your normal password
GMAIL_USER = os.getenv("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "")
ALERT_TO = os.getenv("ALERT_TO") or GMAIL_USER

# Telegram (optional): get the token from @BotFather, then run `python bot.py --chat-ids` to find your chat id
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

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

# Alerts only fire for candles that closed within this many seconds (GitHub runs can start a few minutes late)
FRESH_WINDOW = int(os.getenv("FRESH_WINDOW") or 1020)
