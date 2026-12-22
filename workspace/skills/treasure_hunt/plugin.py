"""OpenPawPi Skill: Autonomous Living-Room Treasure Hunt (Seek -> Auto Mech Turret Engage)."""
from __future__ import annotations

import json
import urllib.request
from typing import Any, Dict


def _post_arena(path: str, payload: Dict[str, Any], port: int = 8088) -> Dict[str, Any]:
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=4.0) as resp:
        return json.loads(resp.read().decode("utf-8"))


def puppy_start_hunt(target: str = "dinosaur", port: int = 8088) -> Dict[str, Any]:
    """Start Move-Stabilize-Scan Seek mode in AR Arena; auto-engages Mech Turret on lock-on."""
    clean_target = (target or "dinosaur").strip().lower()
    # Ensure AR Arena server is running if available
    try:
        return _post_arena("/api/control_mode", {"mode": "seek", "target": clean_target}, port=port)
    except Exception:
        try:
            from workspace.skills.arena_launcher.plugin import puppy_start_arena
            st = puppy_start_arena(port=port, public_tunnel=False)
            if not st.get("ok"):
                return st
            return _post_arena("/api/control_mode", {"mode": "seek", "target": clean_target}, port=port)
        except Exception as exc:
            return {"ok": False, "error": f"Could not start treasure hunt: {exc}"}


def puppy_stop_hunt(port: int = 8088) -> Dict[str, Any]:
    """Stop seeking and lock into zero-shake Mech Turret stance."""
    try:
        return _post_arena("/api/control_mode", {"mode": "turret"}, port=port)
    except Exception as exc:
        return {"ok": False, "error": f"Arena not running: {exc}"}


TOOLS = [
    {
        "name": "hunt_start",
        "description": "Start autonomous living-room Seek mode (Move-Stabilize-Scan) to find a hidden toy/object and auto-engage Mech Turret mode once locked.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Concise English open-vocabulary target name (e.g. 'dinosaur', 'toy duck', 'toy car').", "default": "dinosaur"},
                "port": {"type": "integer", "default": 8088},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "hunt_stop",
        "description": "Stop seeking and return to zero-shake Mech Turret stance.",
        "inputSchema": {
            "type": "object",
            "properties": {"port": {"type": "integer", "default": 8088}},
            "additionalProperties": False,
        },
    },
]


def _parse_port(raw: Any, default: int = 8088) -> int | None:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int) or not (1 <= raw <= 65535):
        return None
    return raw


def handle(name: str, arguments: Dict[str, Any] | None = None) -> Dict[str, Any]:
    arguments = arguments or {}
    if name in ("hunt_start", "puppy_start_hunt"):
        port = _parse_port(arguments.get("port"), 8088)
        if port is None:
            return {"ok": False, "error": "Invalid port: must be an integer between 1 and 65535"}
        return puppy_start_hunt(target=str(arguments.get("target", "dinosaur")), port=port)
    if name in ("hunt_stop", "puppy_stop_hunt"):
        port = _parse_port(arguments.get("port"), 8088)
        if port is None:
            return {"ok": False, "error": "Invalid port: must be an integer between 1 and 65535"}
        return puppy_stop_hunt(port=port)
    return {"ok": False, "error": f"Unknown tool: {name}"}
