"""OpenPawPi Skill: Voice-triggered AR Arena + temporary on-demand Cloudflare Tunnel."""
from __future__ import annotations

import json
import os
import re
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

_ARENA_PROC: Optional[subprocess.Popen] = None
_TUNNEL_PROC: Optional[subprocess.Popen] = None
_TUNNEL_URL: Optional[str] = None


def _find_arena_dir() -> Optional[Path]:
    env_dir = os.getenv("OPENPAWPI_ARENA_DIR")
    if env_dir and Path(env_dir).is_dir():
        return Path(env_dir)
    root = Path(__file__).resolve().parents[3]
    for cand in (root.parent / "OpenPawPi-AR-Arena", Path.home() / "openpawpi-ar-arena"):
        if (cand / "sim_harness" / "mujoco_arena_node.py").is_file():
            return cand
    return None


def puppy_start_arena(port: int = 8088, public_tunnel: bool = False) -> Dict[str, Any]:
    global _ARENA_PROC, _TUNNEL_PROC, _TUNNEL_URL
    arena_dir = _find_arena_dir()
    if arena_dir is None:
        return {"ok": False, "error": "OpenPawPi-AR-Arena directory not found"}

    # Prefer switching via OpenPawPi ModeManager (:8090) so hardware broker leases
    # (/api/hw/eyes, /api/hw/sfx, recoil) are properly granted to AR Arena.
    started_via_broker = False
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8090/api/mode",
            data=json.dumps({"mode": "ar_arena"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8.0) as r:
            res = json.loads(r.read().decode("utf-8", errors="ignore"))
            if res.get("mode") == "ar_arena" and res.get("ar_running"):
                started_via_broker = True
    except Exception:
        pass

    if not started_via_broker and (_ARENA_PROC is None or _ARENA_PROC.poll() is not None):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(arena_dir)
        _ARENA_PROC = subprocess.Popen(
            [sys.executable, "-m", "sim_harness.mujoco_arena_node", "--port", str(port)],
            cwd=str(arena_dir),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(1.2)

    room_code = ""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2.0) as r:
            room_code = json.loads(r.read().decode()).get("room_code", "")
    except Exception:
        pass

    public_url = None
    if public_tunnel and shutil.which("cloudflared"):
        if _TUNNEL_PROC is None or _TUNNEL_PROC.poll() is not None:
            _TUNNEL_URL = None
            _TUNNEL_PROC = subprocess.Popen(
                ["cloudflared", "tunnel", "--url", f"http://127.0.0.1:{port}"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            deadline = time.monotonic() + 8.0
            stream = _TUNNEL_PROC.stdout
            if stream is not None:
                use_selector = False
                try:
                    stream.fileno()
                    use_selector = True
                except Exception:
                    use_selector = False
                if use_selector:
                    sel = selectors.DefaultSelector()
                    try:
                        sel.register(stream, selectors.EVENT_READ)
                        while time.monotonic() < deadline:
                            remaining = max(0.05, deadline - time.monotonic())
                            events = sel.select(timeout=min(0.25, remaining))
                            if not events:
                                if _TUNNEL_PROC.poll() is not None:
                                    break
                                continue
                            line = stream.readline()
                            if not line:
                                break
                            m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                            if m:
                                _TUNNEL_URL = m.group(0)
                                break
                    finally:
                        sel.close()
                else:
                    while time.monotonic() < deadline:
                        line = stream.readline()
                        if not line:
                            break
                        m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", line)
                        if m:
                            _TUNNEL_URL = m.group(0)
                            break
        public_url = f"{_TUNNEL_URL}/friend?room={room_code}" if _TUNNEL_URL else None
        if public_url:
            try:
                from autonomy.notifier import send_webhook_notification
                send_webhook_notification(
                    f"🎮 帕皮已开启 AR 恐龙对战！\n🔑 房间码：{room_code}\n🌐 好友联机链接：{public_url}"
                )
            except Exception:
                pass

    return {
        "ok": True,
        "port": port,
        "room_code": room_code,
        "local_url": f"http://127.0.0.1:{port}/",
        "friend_public_url": public_url,
    }


def puppy_set_arena_toys(
    enemy_classes: Optional[list[str]] = None,
    ally_classes: Optional[list[str]] = None,
    add_enemies: Optional[list[str]] = None,
    add_allies: Optional[list[str]] = None,
    remove: Optional[list[str]] = None,
    port: int = 8088,
) -> Dict[str, Any]:
    """Update open-vocabulary YOLO-World enemy/ally toy classes live (or persist to config/toys.json)."""
    payload: Dict[str, Any] = {"persist": True}
    if enemy_classes is not None:
        payload["enemy_classes"] = [str(c).strip().lower() for c in enemy_classes if str(c).strip()]
    if ally_classes is not None:
        payload["ally_classes"] = [str(c).strip().lower() for c in ally_classes if str(c).strip()]
    if add_enemies:
        payload["add_enemies"] = [str(c).strip().lower() for c in add_enemies if str(c).strip()]
    if add_allies:
        payload["add_allies"] = [str(c).strip().lower() for c in add_allies if str(c).strip()]
    if remove:
        payload["remove"] = [str(c).strip().lower() for c in remove if str(c).strip()]

    # Try live hot-reload against running AR Arena server first
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/toy_roles",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        pass

    # Fallback: update config/toys.json directly so next launch picks it up
    arena_dir = _find_arena_dir()
    if arena_dir is None:
        return {"ok": False, "error": "AR Arena server not running and OpenPawPi-AR-Arena directory not found"}
    cfg_path = arena_dir / "config" / "toys.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {"enemy_classes": [], "ally_classes": [], "confidence": 0.12}
    enemies = list(payload.get("enemy_classes", cfg.get("enemy_classes", [])))
    allies = list(payload.get("ally_classes", cfg.get("ally_classes", [])))
    for c in payload.get("add_enemies", []):
        allies = [a for a in allies if a != c]
        if c not in enemies:
            enemies.append(c)
    for c in payload.get("add_allies", []):
        enemies = [e for e in enemies if e != c]
        if c not in allies:
            allies.append(c)
    rem = set(payload.get("remove", []))
    enemies = [e for e in dict.fromkeys(enemies) if e not in rem]
    allies = [a for a in dict.fromkeys(allies) if a not in rem and a not in enemies]
    cfg["enemy_classes"] = enemies
    cfg["ally_classes"] = allies
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(cfg_path.parent), prefix=".toys.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tf:
            tf.write(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
        os.replace(tmp_name, cfg_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return {"ok": True, "enemy_classes": enemies, "ally_classes": allies, "hot_reloaded": False}


def _stop_proc(proc: Optional[subprocess.Popen]) -> bool:
    if proc is None:
        return False
    stopped = False
    try:
        if proc.poll() is None:
            proc.terminate()
            stopped = True
            try:
                proc.wait(timeout=3.0)
            except Exception:
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except Exception:
                    pass
    finally:
        for stream in (getattr(proc, "stdout", None), getattr(proc, "stderr", None)):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
    return stopped


def puppy_stop_arena() -> Dict[str, Any]:
    global _ARENA_PROC, _TUNNEL_PROC, _TUNNEL_URL
    stopped = []
    for label, proc in (("arena", _ARENA_PROC), ("tunnel", _TUNNEL_PROC)):
        if _stop_proc(proc):
            stopped.append(label)
    _ARENA_PROC = None
    _TUNNEL_PROC = None
    _TUNNEL_URL = None
    return {"ok": True, "stopped": stopped}


TOOLS = [
    {
        "name": "arena_start",
        "description": "Start the OpenPawPi AR Arena battle game server (and optional temporary Cloudflare public tunnel for friends).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "public_tunnel": {"type": "boolean", "description": "Set true to open a temporary Cloudflare Tunnel URL for remote friends."},
                "port": {"type": "integer", "default": 8088},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "arena_stop",
        "description": "Stop the AR Arena battle server and close any temporary Cloudflare public tunnel.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "arena_set_toys",
        "description": "Hot-reload which real-world toys/objects count as Enemies vs. Allies in OpenPawPi AR Arena (YOLO-World open-vocabulary). Always translate user object names to concise English phrases (e.g. 'dinosaur', 'rubber duck', 'lego minifigure', 'toy car', 'water bottle').",
        "inputSchema": {
            "type": "object",
            "properties": {
                "enemy_classes": {"type": "array", "items": {"type": "string"}, "description": "Replace full list of enemy object names (English)."},
                "ally_classes": {"type": "array", "items": {"type": "string"}, "description": "Replace full list of ally object names (English)."},
                "add_enemies": {"type": "array", "items": {"type": "string"}, "description": "Add one or more objects as enemies (and remove from allies if present)."},
                "add_allies": {"type": "array", "items": {"type": "string"}, "description": "Add one or more objects as allies (and remove from enemies if present)."},
                "remove": {"type": "array", "items": {"type": "string"}, "description": "Remove objects from both enemy and ally lists."},
                "port": {"type": "integer", "default": 8088},
            },
            "additionalProperties": False,
        },
    },
]


def _parse_port(raw: Any, default: int = 8088) -> Optional[int]:
    if raw is None:
        return default
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    if not (1 <= raw <= 65535):
        return None
    return raw


def handle(name: str, arguments: Dict[str, Any] | None = None) -> Dict[str, Any]:
    arguments = arguments or {}
    if name in ("arena_start", "puppy_start_arena"):
        port = _parse_port(arguments.get("port"), 8088)
        if port is None:
            return {"ok": False, "error": "Invalid port: must be an integer between 1 and 65535"}
        public_tunnel = arguments.get("public_tunnel", False)
        if not isinstance(public_tunnel, bool):
            return {"ok": False, "error": "Invalid public_tunnel: must be a boolean"}
        return puppy_start_arena(port=port, public_tunnel=public_tunnel)
    if name in ("arena_stop", "puppy_stop_arena"):
        return puppy_stop_arena()
    if name in ("arena_set_toys", "puppy_set_arena_toys"):
        port = _parse_port(arguments.get("port"), 8088)
        if port is None:
            return {"ok": False, "error": "Invalid port: must be an integer between 1 and 65535"}
        return puppy_set_arena_toys(
            enemy_classes=arguments.get("enemy_classes"),
            ally_classes=arguments.get("ally_classes"),
            add_enemies=arguments.get("add_enemies"),
            add_allies=arguments.get("add_allies"),
            remove=arguments.get("remove"),
            port=port,
        )
    return {"ok": False, "error": f"Unknown tool: {name}"}
