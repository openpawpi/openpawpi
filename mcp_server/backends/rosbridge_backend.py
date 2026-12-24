"""Zero-dependency rosbridge WebSocket backend for real Hiwonder PuppyPi (host -> Docker ROS :9090)."""
from __future__ import annotations

import base64
import json
import math
import os
import socket
import struct
import threading
import time
from typing import Any, Callable, Dict, Optional

from .base import RobotBackend


class RosbridgeRobotBackend(RobotBackend):
    """Controls real PuppyPi over rosbridge WebSocket (127.0.0.1:9090) without requiring host rclpy."""

    ACTIONS = {
        "stand", "sit", "lie_down", "pee", "shake_hands", "shake_hand",
        "bow", "nod", "wave", "boxing", "push-up01", "moonwalk",
        "kick_ball_left", "kick_ball_right",
    }
    EMOTIONS = {
        "happy": "wave", "curious": "nod", "excited": "boxing",
        "calm": "sit", "sleepy": "lie_down", "greeting": "bow", "neutral": "stand",
    }
    DIRECTIONS = {"forward", "back", "turn_left", "turn_right", "stop"}

    def __init__(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.host = host or os.getenv("OPENPAWPI_ROSBRIDGE_HOST", "127.0.0.1")
        self.port = int(port or os.getenv("OPENPAWPI_ROSBRIDGE_PORT", "9090"))
        self.sleep_fn = sleep_fn
        self._lock = threading.Lock()
        self._sock: Optional[socket.socket] = None
        self._advertised: set[str] = set()
        self._last_action: Optional[str] = None
        self._posture = "stand"
        # Verify rosbridge is reachable immediately so create_backend('auto') only picks it on real Pi 5
        if not self._connect_locked():
            raise ConnectionError(f"rosbridge not reachable at {self.host}:{self.port}")

    def _connect_locked(self) -> bool:
        if self._sock is not None:
            return True
        try:
            s = socket.create_connection((self.host, self.port), timeout=0.6)
            key = base64.b64encode(os.urandom(16)).decode("ascii")
            req = (
                f"GET / HTTP/1.1\r\n"
                f"Host: {self.host}:{self.port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            )
            s.sendall(req.encode("ascii"))
            resp = s.recv(1024)
            if b"101" not in resp:
                s.close()
                return False
            self._sock = s
            self._advertised.clear()
            return True
        except OSError:
            self._sock = None
            return False

    def _send_json(self, payload: Dict[str, Any]) -> bool:
        with self._lock:
            if not self._connect_locked() or self._sock is None:
                return False
            try:
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                mask = os.urandom(4)
                header = bytearray([0x81])
                n = len(data)
                if n < 126:
                    header.append(0x80 | n)
                elif n < 65536:
                    header.append(0x80 | 126)
                    header.extend(struct.pack("!H", n))
                else:
                    header.append(0x80 | 127)
                    header.extend(struct.pack("!Q", n))
                header.extend(mask)
                masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                self._sock.sendall(bytes(header) + masked)
                return True
            except OSError:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None
                self._advertised.clear()
                return False

    def _publish(self, topic: str, msg_type: str, msg: Dict[str, Any]) -> bool:
        if topic not in self._advertised:
            if self._send_json({"op": "advertise", "topic": topic, "type": msg_type}):
                self._advertised.add(topic)
        return self._send_json({"op": "publish", "topic": topic, "msg": msg})

    def _call_service(self, service: str, args: Dict[str, Any]) -> bool:
        return self._send_json({"op": "call_service", "service": service, "args": args})

    # Approximate duration (s) of Hiwonder .d6ac animations so wait=True keeps LifeEngine/voice from interrupting mid-action
    ACTION_DURATIONS = {
        "sit": 1.2, "lie_down": 1.2, "pee": 3.5, "nod": 1.6, "bow": 2.2,
        "shake_hands": 3.0, "wave": 2.6, "boxing": 3.2,
        "push-up01": 3.5, "moonwalk": 3.5, "kick_ball_left": 2.2, "kick_ball_right": 2.2,
    }
    # Custom tip-proof .d6ac overrides (e.g. seated-first shake_hands_safe.d6ac for speaker/sonar top-load)
    D6AC_OVERRIDES = {
        "shake_hands": "shake_hands_safe.d6ac",
    }

    def run_action(self, action_name: str, wait: bool = True) -> Dict[str, Any]:
        if action_name not in self.ACTIONS:
            raise ValueError(f"Unsupported action: {action_name}")
        if action_name == "stand":
            # Only call go_home once — do NOT double-fire stand.d6ac simultaneously
            ok = self._call_service("/puppy_control/go_home", {})
            self.sleep_fn(0.55)
            self._last_action = "stand"
            self._posture = "stand"
            return {"success": ok, "backend": "rosbridge", "action": "stand"}
        norm_name = "shake_hands" if action_name == "shake_hand" else action_name
        # Settle cleanly into level factory Stand before any standing .d6ac animation (prevents snapping from tilted/sleepy pose!)
        if norm_name not in ("sit", "lie_down"):
            self._call_service("/puppy_control/go_home", {})
            self.sleep_fn(0.55)
        d6ac = self.D6AC_OVERRIDES.get(norm_name, f"{norm_name}.d6ac")
        ok = self._call_service("/puppy_control/runActionGroup", {"name": d6ac, "wait": bool(wait)})
        if wait:
            self.sleep_fn(self.ACTION_DURATIONS.get(norm_name, 2.2))
            if norm_name not in ("sit", "lie_down"):
                # Return cleanly to balanced factory Stand + reset servo_run_time=0
                self._call_service("/puppy_control/go_home", {})
                self.sleep_fn(0.4)
        self._last_action = norm_name
        if norm_name in ("sit", "lie_down"):
            self._posture = norm_name
        else:
            self._posture = "stand"
        return {"success": ok, "backend": "rosbridge", "action": norm_name, "d6ac": d6ac, "wait": wait}

    def move(self, direction: str, duration: float = 1.5, speed: float = 12.0) -> Dict[str, Any]:
        if direction not in self.DIRECTIONS:
            raise ValueError(f"Invalid direction: {direction}")
        topic = "/puppy_control/velocity"
        if direction == "stop":
            ok = self._publish(topic, "puppy_control/Velocity", {"x": 0.0, "y": 0.0, "yaw_rate": 0.0})
            return {"success": ok, "backend": "rosbridge", "direction": "stop", "duration": 0.0, "speed": 0.0}
        # 1. Reset Stand + shift CG back (x_shift=+1.2 counters front speaker/sonar weight) + compact z_clearance=3.0!
        self._call_service("/puppy_control/go_home", {})
        self.sleep_fn(0.55)
        self._publish("/puppy_control/pose", "puppy_control/Pose", {
            "roll": 0.0, "pitch": 0.0, "yaw": 0.0, "height": -10.0,
            "x_shift": 1.2, "stance_x": 0.0, "stance_y": 0.0, "run_time": 350,
        })
        self._publish("/puppy_control/gait", "puppy_control/Gait", {
            "overlap_time": 0.15, "swing_time": 0.18, "clearance_time": 0.0, "z_clearance": 3.0,
        })
        self.sleep_fn(0.4)
        self._posture = "stand"
        # 2. Diagonal Trot (11-15 cm/s, clearance_time=0) -> steady balanced forward/back/turn!
        spd = max(11.0, min(15.0, float(speed)))
        x = spd if direction == "forward" else (-spd if direction == "back" else 0.0)
        yaw = math.radians(18) if direction == "turn_left" else (math.radians(-18) if direction == "turn_right" else 0.0)
        dur = max(0.3, min(3.5, float(duration)))
        ok = self._publish(topic, "puppy_control/Velocity", {"x": round(x, 2), "y": 0.0, "yaw_rate": round(yaw, 3)})
        self.sleep_fn(dur)
        self._publish(topic, "puppy_control/Velocity", {"x": 0.0, "y": 0.0, "yaw_rate": 0.0})
        return {"success": ok, "backend": "rosbridge", "direction": direction, "duration": dur, "speed": spd, "topic": topic}

    def set_pose(self, roll: float = 0.0, pitch: float = 0.0, yaw: float = 0.0, height: float = -10.0, x_shift: float = -0.5, run_time: int = 500, stance_x: float = 0.0, stance_y: float = 0.0) -> Dict[str, Any]:
        # Enforce Hiwonder puppy.py PoseFun hard bounds (yaw MUST be 0.0, height in [-13,-5], safe tilt <= 22 deg)
        safe_roll = round(max(-0.28, min(0.28, float(roll))), 3)
        safe_pitch = round(max(-0.38, min(0.38, float(pitch))), 3)
        safe_height = round(max(-13.0, min(-5.0, float(height))), 2)
        safe_x_shift = round(max(-2.0, min(2.5, float(x_shift))), 2)
        safe_rt = max(250, min(2000, int(run_time)))
        msg = {
            "roll": safe_roll, "pitch": safe_pitch, "yaw": 0.0,
            "height": safe_height, "x_shift": safe_x_shift,
            "stance_x": round(max(-3.0, min(3.0, float(stance_x))), 2),
            "stance_y": round(max(-3.0, min(3.0, float(stance_y))), 2),
            "run_time": safe_rt,
        }
        ok = self._publish("/puppy_control/pose", "puppy_control/Pose", msg)
        return {"success": ok, "backend": "rosbridge", "pose": msg}

    def go_home(self) -> Dict[str, Any]:
        ok = self._call_service("/puppy_control/go_home", {})
        self._posture = "stand"
        return {"success": ok, "backend": "rosbridge"}

    def speak(self, text: str, emotion: str = "neutral") -> Dict[str, Any]:
        if emotion not in self.EMOTIONS:
            raise ValueError(f"Invalid emotion: {emotion}")
        return {"success": True, "backend": "rosbridge", "text": text, "emotion": emotion}

    def express_emotion(self, emotion: str) -> Dict[str, Any]:
        if emotion not in self.EMOTIONS:
            raise ValueError(f"Invalid emotion: {emotion}")
        return self.run_action(self.EMOTIONS[emotion]) | {"emotion": emotion}

    def get_status(self) -> Dict[str, Any]:
        return {"backend": "rosbridge", "host": self.host, "port": self.port, "posture": self._posture, "last_action": self._last_action}
