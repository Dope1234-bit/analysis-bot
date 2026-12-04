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

# Markets to scan (Deriv symbol codes)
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

# Timeframes in seconds
LTF = 900      # M15 - liquidity sweep + CHoCH setup
HTF = 14400    # H4  - CRT setup

# Strategy settings
SWING_N = 3          # candles each side to confirm a swing high/low
LOOKBACK = 150       # candles the SMC detector looks back over
MIN_RR = 2.0         # minimum reward:risk for an SMC alert
CRT_MIN_RR = 1.5     # minimum reward:risk for a CRT alert
SL_BUFFER_ATR = 0.1  # stop goes this fraction of ATR beyond the sweep wick

# Alerts only fire for candles that closed within this many seconds (GitHub runs can start a few minutes late)
FRESH_WINDOW = int(os.getenv("FRESH_WINDOW") or 1020)
