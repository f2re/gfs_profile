"""Platform-specific entry points for the shared approach interface."""
from base64 import urlsafe_b64encode
import json
import os
import re
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlsplit

from .contracts import UiButton


STATE = Path(".cache_gfs/approach-mini.json")
PREFIX = "/mini/approach"
OFF = {"0", "off", "no", "false", "нет"}


def public_base():
    if (os.getenv("APPROACH_MINI_MODE", "auto").strip().lower() in OFF or
            os.getenv("MESSENGER_RUNTIME_ENABLED", "1").strip().lower() in OFF):
        return None
    explicit = os.getenv("APPROACH_MINI_URL", "").strip().rstrip("/")
    raw = explicit or os.getenv("MAX_WEBHOOK_URL", "").strip() or os.getenv("VK_CALLBACK_URL", "").strip()
    try:
        url = urlsplit(raw)
        if (url.scheme != "https" or not url.hostname or "@" in url.netloc or url.port not in (443, None)
                or not re.fullmatch(r"[a-zA-Z0-9.-]+", url.hostname) or any(c.isspace() for c in raw)):
            return None
        if explicit and (url.query or url.fragment or url.path not in ("", PREFIX)):
            return None
    except ValueError:
        return None
    return "https://" + url.hostname + PREFIX


def _name(raw):
    username = str(raw or "").strip().lstrip("@")
    return username if re.fullmatch(r"[A-Za-z0-9_]{1,128}", username) else None


def launch_config(platform):
    base = public_base()
    if not base:
        return None
    try:
        state = json.loads(STATE.read_text())
        if not isinstance(state, dict) or state.get("base") != base or platform not in state.get("platforms", []):
            return None
    except FileNotFoundError:
        # Previously configured installations without a receipt keep their explicit URLs.
        if not os.getenv("APPROACH_MINI_URL"):
            return None
        state = {}
    except (OSError, ValueError, TypeError):
        return None
    if platform == "telegram":
        return base + "/telegram"
    if platform == "max":
        return _name(os.getenv("MAX_MINI_BOT_USERNAME")) or _name(state.get("username"))
    return None


def plan():
    from .platform_config import max_status, telegram_status
    base = public_base()
    mode = os.getenv("APPROACH_MINI_MODE", "auto").strip().lower() or "auto"
    if mode in OFF:
        return {"mode": "off"}
    if mode not in ("auto", "external", "required"):
        raise ValueError("APPROACH_MINI_MODE должен быть auto, external, required или off")
    if not base:
        if os.getenv("APPROACH_MINI_URL") or mode in ("required", "external"):
            raise ValueError("Нужен HTTPS-адрес вида https://bot.example.org/mini/approach")
        return {"mode": "unconfigured"}
    platforms = [s.name for s in (telegram_status(), max_status()) if s.ready]
    if not platforms:
        return {"mode": "unconfigured"}
    hooks = []
    for var in ("MAX_WEBHOOK_URL", "VK_CALLBACK_URL"):
        url = urlsplit(os.getenv(var, ""))
        if url.hostname == urlsplit(base).hostname and url.path in ("/webhooks/max", "/webhooks/vk"):
            hooks.append(url.path)
    return dict(mode=mode, base=base, platforms=platforms, hooks=hooks,
                port=int(os.getenv("MESSENGER_RUNTIME_PORT") or "8081"),
                host=os.getenv("MESSENGER_RUNTIME_HOST") or "127.0.0.1")


def publish(verified):
    """Record public routing separately from secrets and persistent user preferences."""
    config = plan() if verified else {}
    platforms = config.get("platforms", [])
    username = _name(os.getenv("MAX_MINI_BOT_USERNAME"))
    if "max" in platforms and not username:
        from .max.client import MaxApiClient
        try:
            client = MaxApiClient(os.environ["MAX_BOT_TOKEN"].strip(), timeout=6, retries=1)
            username = _name(client.get_bot_info().get("username"))
        except Exception:
            print("MAX GET /me недоступен. Проверьте MAX_MINI_BOT_USERNAME.", file=sys.stderr)
        if not username:
            platforms.remove("max")
    receipt = dict(base=config.get("base"), platforms=platforms, username=username)
    STATE.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile("w", dir=STATE.parent, delete=False) as out:
        json.dump(receipt, out)
    os.replace(out.name, STATE)
    if verified:
        for platform in platforms:
            print(f"Mini App HTTPS · {platform} · {config['base']}/{platform}", file=sys.stderr)
        if "max" in platforms:
            print("MAX · проверьте однократную привязку URL в кабинете партнёра.", file=sys.stderr)
        print(",".join(platforms) or "pending")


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

if __name__ == "__main__":
    if sys.argv[1] == "plan":
        print(json.dumps(plan(), separators=(",", ":")))
    elif sys.argv[1] in ("enable", "disable"):
        publish(sys.argv[1] == "enable")
    else:
        raise SystemExit(2)
