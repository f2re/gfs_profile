"""Platform-specific entry points for the shared approach interface."""
from base64 import urlsafe_b64encode
import json
import os
import re
from urllib.parse import urlsplit

from .contracts import UiButton


def launch_config(platform):
    base = os.getenv("APPROACH_MINI_URL", "").strip().rstrip("/")
    try:
        url = urlsplit(base)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.port not in (443, None) or url.query or url.fragment or any(c.isspace() for c in base)):
            return None
    except ValueError:
        return None
    if platform == "telegram":
        return base + "/telegram"
    if platform == "max":
        username = os.getenv("MAX_MINI_BOT_USERNAME", "").strip().lstrip("@")
        if re.fullmatch(r"[A-Za-z0-9_]{1,128}", username):
            return username
    return None


def launch_rows(event, point=None, lead=24):
    target = launch_config(event.platform)
    if not target or (event.platform == "telegram" and str(event.chat_id) != str(event.user_id)):
        return []
    payload = None
    if point is not None:
        context = [point.lat, point.lon, str(point.label)[:72], lead]
        payload = urlsafe_b64encode(json.dumps(context, ensure_ascii=False).encode()).decode().rstrip("=")
        if len(payload) > 512:
            payload = urlsafe_b64encode(json.dumps([point.lat, point.lon, "", lead]).encode()).decode().rstrip("=")
        if event.platform == "telegram":
            target += "?point=" + payload
            payload = None
    return [[UiButton("🧭 Открыть Mini App", "mini_app", payload, target)]]
