"""Minimal Telegram Bot API helpers."""
import requests

API = "https://api.telegram.org/bot{}/{}"


def _check(r) -> None:
    """Raise with Telegram's own reason (e.g. "chat not found"), never with the token-bearing URL."""
    if r.ok:
        return
    try:
        reason = r.json().get("description", "")
    except Exception:
        reason = r.text[:200]
    raise RuntimeError(f"Telegram said {r.status_code}: {reason}")


def send_photo(token: str, chat_id: str, path: str, caption: str) -> None:
    with open(path, "rb") as f:
        r = requests.post(API.format(token, "sendPhoto"),
                          data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                          files={"photo": f}, timeout=30)
    _check(r)


def send_text(token: str, chat_id: str, text: str) -> None:
    _check(requests.post(API.format(token, "sendMessage"),
                         data={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=30))


def print_chat_ids(token: str) -> None:
    """Send your bot any message first, then run this to see your chat id."""
    res = requests.get(API.format(token, "getUpdates"), timeout=30).json()
    seen = set()
    for u in res.get("result", []):
        chat = (u.get("message") or u.get("channel_post") or {}).get("chat")
        if chat and chat["id"] not in seen:
            seen.add(chat["id"])
            print(chat["id"], chat.get("title") or chat.get("username") or chat.get("first_name"))
    if not seen:
        print("No messages yet. Send your bot a message on Telegram, then run this again.")


def diagnose(token: str, chat_id: str) -> str:
    """One line for the log: which bot the token belongs to, and whether your chat id has talked to it.
    Never prints the token or anyone's chat id."""
    try:
        me = requests.get(API.format(token, "getMe"), timeout=30).json()
    except Exception as e:
        return f"Telegram check failed: {e}"
    if not me.get("ok"):
        return f"Telegram says the token is wrong: {me.get('description', '')}"
    bot = me["result"].get("username", "?")
    ups = requests.get(API.format(token, "getUpdates"), timeout=30).json().get("result", [])
    chats = {str(((u.get("message") or u.get("my_chat_member") or u.get("channel_post") or {}).get("chat") or {}).get("id"))
             for u in ups} - {"None"}
    found = str(chat_id) in chats
    return (f"Telegram bot: @{bot} (open https://t.me/{bot} and press Start). Chats that messaged it lately: "
            f"{len(chats)}. Your TELEGRAM_CHAT_ID is {'one of them' if found else 'NOT one of them'}.")
