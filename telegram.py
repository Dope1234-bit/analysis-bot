"""Minimal Telegram Bot API helpers."""
import requests

API = "https://api.telegram.org/bot{}/{}"


def send_photo(token: str, chat_id: str, path: str, caption: str) -> None:
    with open(path, "rb") as f:
        r = requests.post(API.format(token, "sendPhoto"),
                          data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                          files={"photo": f}, timeout=30)
    r.raise_for_status()


def send_text(token: str, chat_id: str, text: str) -> None:
    requests.post(API.format(token, "sendMessage"),
                  data={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=30).raise_for_status()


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
