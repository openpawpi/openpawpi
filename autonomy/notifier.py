"""OpenPawPi Webhook Notifier (Feishu / Discord / Slack) + Low-Battery Alert Guard."""
from __future__ import annotations

import ipaddress
import json
import math
import os
import time
import urllib.parse
import urllib.request
from typing import Optional

_ALLOWED_WEBHOOK_SUFFIXES = (
    "feishu.cn",
    "larksuite.com",
    "discord.com",
    "discordapp.com",
    "hooks.slack.com",
)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _is_safe_webhook_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme != "https":
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost",):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        pass
    return any(host == s or host.endswith("." + s) for s in _ALLOWED_WEBHOOK_SUFFIXES)


def send_webhook_notification(text: str, webhook_url: Optional[str] = None, timeout: float = 6.0) -> bool:
    """Send a plain-text alert to Feishu, Discord, or Slack webhook (configured via env only)."""
    url = (webhook_url or os.getenv("OPENPAWPI_FEISHU_WEBHOOK") or os.getenv("OPENPAWPI_WEBHOOK_URL") or "").strip()
    if not url or not _is_safe_webhook_url(url):
        return False
    if "feishu.cn" in url or "larksuite.com" in url:
        payload = {"msg_type": "text", "content": {"text": text}}
    elif "discord.com" in url or "discordapp.com" in url:
        payload = {"content": text}
    else:
        payload = {"text": text}
    try:
        from brain.router import _ssl_context
        ctx = _ssl_context()
    except Exception:
        ctx = None
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        opener = urllib.request.build_opener(
            _NoRedirectHandler(),
            urllib.request.HTTPSHandler(context=ctx),
        )
        with opener.open(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


class BatteryAlertMonitor:
    """Cooldown-protected 2S LiPo low-battery monitor (alerts when voltage < 7.3V / ~20%)."""

    def __init__(self, low_voltage: float = 7.3, critical_voltage: float = 7.0, cooldown_s: float = 600.0):
        self.low_voltage = low_voltage
        self.critical_voltage = critical_voltage
        self.cooldown_s = cooldown_s
        self._last_alert_at: float = 0.0

    def check(self, voltage: float, now: Optional[float] = None) -> Optional[str]:
        if isinstance(voltage, bool) or not isinstance(voltage, (int, float)) or not math.isfinite(voltage):
            return None
        if voltage <= 0.5 or voltage >= self.low_voltage:
            return None
        cur = time.monotonic() if now is None else now
        if self._last_alert_at and (cur - self._last_alert_at) < self.cooldown_s:
            return None
        pct = max(0, min(100, int((voltage - 6.8) / (8.4 - 6.8) * 100)))
        if voltage < self.critical_voltage:
            msg = f"🪫 紧急！帕皮电量极低（{voltage:.2f}V / 约 {pct}%），即将自动关机，请立刻充电！"
        else:
            msg = f"🔋 提醒：帕皮电量偏低（{voltage:.2f}V / 约 {pct}%），记得给我插上充电器哦！汪～"
        if send_webhook_notification(msg):
            self._last_alert_at = cur
        return msg
