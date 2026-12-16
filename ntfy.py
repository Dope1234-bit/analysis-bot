"""Push alerts to your phone with ntfy: a free app, no account or phone number needed.

Install the ntfy app, subscribe to a hard-to-guess topic name (letters, numbers, - and _ only),
and put that name in the NTFY_TOPIC secret. Anyone who knows the topic name can read it.
"""
import html
import os
import re

import requests


def plain(text: str) -> str:
    """Alerts are written with Telegram-style HTML tags; ntfy shows plain text."""
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def send_ntfy(server: str, topic: str, title: str, message: str,
              image_path: str | None = None, priority: int | None = None) -> None:
    """One notification: title + message, with the chart attached when there is one.
    Title and message go as URL parameters, which carry emoji and line breaks safely."""
    url = f"{server.rstrip('/')}/{topic}"
    params = {"title": title}
    if priority:
        params["priority"] = str(priority)
    if image_path:
        params["message"] = message                       # the request body is the chart itself
        params["filename"] = os.path.basename(image_path)
        with open(image_path, "rb") as f:
            r = requests.put(url, params=params, data=f, timeout=30)
    else:
        r = requests.post(url, params=params, data=message.encode("utf-8"), timeout=30)
    r.raise_for_status()
