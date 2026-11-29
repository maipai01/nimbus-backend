"""LINE Messaging API push (optional). Does nothing when LINE_CHANNEL_TOKEN is not set."""
import logging

import requests

from . import config

log = logging.getLogger("line")


def enabled() -> bool:
    return bool(config.LINE_CHANNEL_TOKEN and config.LINE_TO)


def push(text: str, image_id: int | None = None) -> bool:
    if not enabled():
        log.info("[LINE disabled] %s", text)
        return False
    messages = [{"type": "text", "text": text[:4900]}]
    # LINE needs a public HTTPS URL for images
    if image_id and config.PUBLIC_BASE_URL.startswith("https://"):
        url = f"{config.PUBLIC_BASE_URL.rstrip('/')}/api/images/{image_id}?annotated=1"
        messages.append({"type": "image", "originalContentUrl": url, "previewImageUrl": url})
    try:
        r = requests.post("https://api.line.me/v2/bot/message/push",
                          headers={"Authorization": f"Bearer {config.LINE_CHANNEL_TOKEN}"},
                          json={"to": config.LINE_TO, "messages": messages}, timeout=10)
        if r.status_code >= 300:
            log.warning("LINE push failed %s: %s", r.status_code, r.text[:200])
            return False
        return True
    except requests.RequestException as e:
        log.warning("LINE push error: %s", e)
        return False
