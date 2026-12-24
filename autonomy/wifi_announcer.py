"""Lightweight background Wi-Fi / Hotspot connection voice announcer for Pi 5."""
from __future__ import annotations

import os
import subprocess
import threading
import time
from typing import Callable, Optional


DEFAULT_HOTSPOT_HINTS = ("jamesv5", "iphone", "hotspot", "pixel", "android")


def classify_network(ssid: str, hotspot_hints: Optional[tuple[str, ...]] = None) -> str:
    """Return 'hotspot' or 'wifi' for a connected SSID."""
    s = (ssid or "").strip().lower()
    if not s:
        return ""
    env_hints = os.getenv("OPENPAWPI_HOTSPOT_SSIDS", "").strip()
    if hotspot_hints is None:
        if env_hints:
            hotspot_hints = tuple(h.strip().lower() for h in env_hints.split(",") if h.strip())
        else:
            hotspot_hints = DEFAULT_HOTSPOT_HINTS
    if any(h in s for h in hotspot_hints):
        return "hotspot"
    return "wifi"


def get_active_wifi_ssid() -> str:
    """Read currently active Wi-Fi SSID on Linux via iwgetid or nmcli (non-blocking, fast)."""
    for cmd in (["iwgetid", "-r"], ["nmcli", "-t", "-f", "ACTIVE,SSID", "dev", "wifi"]):
        try:
            out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, text=True, timeout=2.0).strip()
            if not out:
                continue
            if cmd[0] == "iwgetid":
                return out.splitlines()[0].strip()
            for line in out.splitlines():
                if line.startswith("yes:"):
                    ssid = line.split(":", 1)[1].strip()
                    if ssid:
                        return ssid
        except Exception:
            continue
    return ""


class WiFiAnnouncer:
    """Polls active Wi-Fi SSID and announces 'Wi-Fi connected!' or 'Hotspot connected!' on connect."""

    def __init__(
        self,
        speak_fn: Callable[[str], None],
        poll_interval: float = 5.0,
        ssid_reader: Callable[[], str] = get_active_wifi_ssid,
    ) -> None:
        self._speak = speak_fn
        self._poll_interval = max(1.0, float(poll_interval))
        self._ssid_reader = ssid_reader
        self._last_ssid = ""
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def check_once(self) -> Optional[str]:
        ssid = (self._ssid_reader() or "").strip()
        if not ssid:
            self._last_ssid = ""
            return None
        if ssid == self._last_ssid:
            return None
        self._last_ssid = ssid
        kind = classify_network(ssid)
        phrase = "Hotspot connected!" if kind == "hotspot" else "Wi-Fi connected!"
        print(f"[openpawpi-wifi] Connected to '{ssid}' ({kind}) -> speaking: {phrase}", flush=True)
        try:
            self._speak(phrase)
        except Exception as exc:
            print(f"[openpawpi-wifi] speak failed: {exc}", flush=True)
        return phrase

    def start(self) -> "WiFiAnnouncer":
        if self._thread and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="wifi-announcer", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.check_once()
            self._stop.wait(self._poll_interval)
