"""Background AprilTag watcher thread for live PuppyPi camera polling."""

from __future__ import annotations

import os
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from autonomy.apriltag_behaviors import (
    DEFAULT_SNORE_WAV,
    RoomTagController,
    TAG_LABELS,
    synthesize_snore_wav,
)
from vision.apriltag_detector import AprilTagDetector, TagDetection

DEFAULT_SNAPSHOT_URL = "http://127.0.0.1:8080/snapshot?topic=/usb_cam/image_raw"


class MCPBackendAdapter:
    """Thin adapter exposing RobotBackend + SkillManager methods over an MCPStdioClient."""

    def __init__(self, mcp_client: Any) -> None:
        self._mcp = mcp_client
        self._tool_names: Optional[set[str]] = None

    def _get_tool_names(self) -> set[str]:
        if self._tool_names is None:
            names: set[str] = set()
            try:
                for tool in self._mcp.tools() or []:
                    fn = tool.get("function", tool) if isinstance(tool, dict) else {}
                    name = fn.get("name") if isinstance(fn, dict) else None
                    if name:
                        names.add(str(name))
            except Exception:
                pass
            self._tool_names = names
        return self._tool_names

    def has_tool(self, name: str) -> bool:
        return name in self._get_tool_names()

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        return self._mcp.call(name, dict(arguments))

    def move(self, direction: str, duration: float = 0.0, speed: float = 0.0) -> Any:
        return self._mcp.call(
            "puppy_move",
            {"direction": str(direction), "duration": float(duration), "speed": float(speed)},
        )

    def run_action(self, action_name: str, wait: bool = True) -> Any:
        return self._mcp.call(
            "puppy_run_action",
            {"action_name": str(action_name), "wait": bool(wait)},
        )

    def set_pose(
        self,
        roll: float = 0.0,
        pitch: float = 0.0,
        yaw: float = 0.0,
        height: float = -10.0,
        x_shift: float = 0.0,
        run_time: int = 500,
    ) -> Any:
        return self._mcp.call(
            "puppy_set_pose",
            {
                "roll": float(roll),
                "pitch": float(pitch),
                "yaw": float(yaw),
                "height": float(height),
                "x_shift": float(x_shift),
                "run_time": int(run_time),
            },
        )


def _default_log(msg: str) -> None:
    print(msg, flush=True)


class AprilTagWatcher:
    """Daemon thread polling PuppyPi's snapshot HTTP endpoint at ~3 Hz for AprilTags."""

    def __init__(
        self,
        controller: RoomTagController,
        detector: Optional[Any] = None,
        *,
        snapshot_url: Optional[str] = None,
        poll_hz: float = 3.0,
        request_timeout: float = 2.0,
        fetch_frame_fn: Optional[Callable[[], Any]] = None,
        can_poll_fn: Optional[Callable[[], bool]] = None,
        on_busy_fn: Optional[Callable[[bool], Any]] = None,
        on_handled_fn: Optional[Callable[[dict[str, Any]], Any]] = None,
        log_fn: Callable[[str], Any] = _default_log,
        clock_fn: Callable[[], float] = time.monotonic,
        error_log_interval_s: float = 30.0,
    ) -> None:
        if poll_hz <= 0.0:
            raise ValueError("poll_hz must be positive")
        self.controller = controller
        self.detector = detector if detector is not None else controller.detector
        if self.detector is None:
            raise ValueError("detector must be provided either directly or on controller")
        self.snapshot_url = snapshot_url or os.getenv("OPENPAWPI_CAM_SNAPSHOT_URL", DEFAULT_SNAPSHOT_URL)
        self.poll_hz = float(poll_hz)
        self.poll_interval_s = 1.0 / self.poll_hz
        self.request_timeout = float(request_timeout)
        self.fetch_frame_fn = fetch_frame_fn
        self.can_poll_fn = can_poll_fn
        self.on_busy_fn = on_busy_fn
        self.on_handled_fn = on_handled_fn
        self.log_fn = log_fn
        self.clock_fn = clock_fn
        self.error_log_interval_s = float(error_log_interval_s)

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._first_frame_logged = False
        self._last_error_log_ts: Optional[float] = None
        self.frames_scanned = 0
        self.tags_handled = 0

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _log_error_throttled(self, message: str) -> None:
        now = self.clock_fn()
        if self._last_error_log_ts is None or (now - self._last_error_log_ts) >= self.error_log_interval_s:
            self._last_error_log_ts = now
            self.log_fn(f"[AprilTag] {message}")

    def _fetch_frame(self) -> Any:
        if self.fetch_frame_fn is not None:
            return self.fetch_frame_fn()
        with urllib.request.urlopen(self.snapshot_url, timeout=self.request_timeout) as resp:
            data = resp.read()
        if not isinstance(data, (bytes, bytearray)) or len(data) < 200 or data[:2] != b"\xff\xd8":
            raise ValueError(f"invalid JPEG snapshot ({len(data) if data else 0} bytes)")
        return data

    def _has_eligible_tag(self, detections: list[Any]) -> bool:
        for det in detections:
            tag_id = int(det.tag_id) if isinstance(det, TagDetection) else int(det)
            if tag_id in TAG_LABELS and self.controller.cooldown_remaining(tag_id) == 0.0:
                return True
        return False

    def step_once(self) -> Optional[dict[str, Any]]:
        """Execute a single poll -> detect -> dispatch cycle."""
        if self.can_poll_fn is not None:
            try:
                if not bool(self.can_poll_fn()):
                    return None
            except Exception as exc:
                self._log_error_throttled(f"can_poll_fn error: {exc}")
                return None

        try:
            frame = self._fetch_frame()
        except Exception as exc:
            self._log_error_throttled(f"snapshot fetch warning ({self.snapshot_url}): {exc}")
            return None

        try:
            detections = self.detector.detect(frame)
        except Exception as exc:
            self._log_error_throttled(f"detector error: {exc}")
            return None

        self.frames_scanned += 1
        if not self._first_frame_logged:
            self._first_frame_logged = True
            frame_desc = f"{len(frame)} bytes" if isinstance(frame, (bytes, bytearray)) else str(getattr(frame, "shape", type(frame).__name__))
            self.log_fn(
                f"[AprilTag] first frame grabbed ({frame_desc}) and scanned cleanly "
                f"(detections={len(detections)})"
            )

        if not detections:
            return None

        if not self._has_eligible_tag(detections):
            return self.controller.handle_detections(detections)

        busy_set = False
        if self.on_busy_fn is not None:
            try:
                self.on_busy_fn(True)
                busy_set = True
            except Exception:
                pass
        try:
            res = self.controller.handle_detections(detections)
        except Exception as exc:
            self._log_error_throttled(f"behavior execution error: {exc}")
            return None
        finally:
            if busy_set and self.on_busy_fn is not None:
                try:
                    self.on_busy_fn(False)
                except Exception:
                    pass

        if res.get("handled"):
            self.tags_handled += 1
            self.log_fn(
                f"[AprilTag] detected tag ID {res.get('tag_id')} ({res.get('tag_name')}) "
                f"-> {res.get('action')}: {res.get('message', '')}"
            )
            if self.on_handled_fn is not None:
                try:
                    self.on_handled_fn(res)
                except Exception:
                    pass
        return res

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            t0 = self.clock_fn()
            self.step_once()
            elapsed = max(0.0, self.clock_fn() - t0)
            wait_s = max(0.0, self.poll_interval_s - elapsed)
            if wait_s > 0.0:
                self._stop_event.wait(wait_s)

    def start(self) -> "AprilTagWatcher":
        """Start the background daemon polling thread."""
        if self.is_running:
            return self
        self._stop_event.clear()
        api_mode = getattr(self.detector, "api_mode", "custom")
        self.log_fn(
            f"[AprilTag] watcher started (url={self.snapshot_url}, hz={self.poll_hz:.1f}, "
            f"api={api_mode}, cooldown={self.controller.cooldown_sec:.1f}s)"
        )
        self._thread = threading.Thread(target=self._run_loop, name="apriltag-watcher", daemon=True)
        self._thread.start()
        return self

    def stop(self, timeout: float = 2.0) -> None:
        """Signal the watcher thread to stop and wait briefly for exit."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)


def play_snore_wav(
    wav_path: Path = DEFAULT_SNORE_WAV,
    platform_name: Optional[str] = None,
) -> bool:
    """Play the puppy snoring WAV through PuppyPi's speaker lock & audio pipeline."""
    path = Path(wav_path)
    if not path.is_file() or path.stat().st_size < 1000:
        try:
            synthesize_snore_wav(path)
        except Exception:
            return False
    try:
        from brain.fast_tts import AUDIO_PLAY_LOCK, play_wav_file
    except Exception:
        return False
    plat = platform_name or sys.platform
    with AUDIO_PLAY_LOCK:
        return bool(play_wav_file(path, plat))


def start_apriltag_watcher_for_mcp(
    mcp_client: Any,
    *,
    mode_manager: Optional[Any] = None,
    life: Optional[Any] = None,
    arbiter: Optional[Any] = None,
    snapshot_url: Optional[str] = None,
    poll_hz: float = 3.0,
    cooldown_sec: float = 8.0,
    lift_scale: float = 0.5,
    wag_style: str = "normal",
    speak_fn: Optional[Callable[[str], Any]] = None,
    play_snore_fn: Optional[Callable[[], Any]] = None,
    log_fn: Callable[[str], Any] = _default_log,
) -> Optional[AprilTagWatcher]:
    """Wire and start a live AprilTagWatcher inside wake_daemon using MCPStdioClient."""
    enabled = os.getenv("OPENPAWPI_APRILTAG_WATCHER", "1").strip().lower()
    if enabled in {"0", "false", "no", "off"}:
        log_fn("[AprilTag] watcher disabled via OPENPAWPI_APRILTAG_WATCHER")
        return None
    if not AprilTagDetector.is_available():
        log_fn("[AprilTag] watcher skipped: cv2.aruco with DICT_APRILTAG_36h11 unavailable")
        return None

    adapter = MCPBackendAdapter(mcp_client)
    detector = AprilTagDetector()
    controller = RoomTagController(
        adapter,
        skill_manager=adapter,
        detector=detector,
        cooldown_sec=cooldown_sec,
        lift_scale=lift_scale,
        wag_style=wag_style,
        speak_fn=speak_fn,
        play_snore_fn=play_snore_fn,
    )

    def _can_poll() -> bool:
        if mode_manager is not None:
            if hasattr(mode_manager, "is_camera_allowed") and not mode_manager.is_camera_allowed():
                return False
            if hasattr(mode_manager, "is_voice_motion_allowed") and not mode_manager.is_voice_motion_allowed():
                return False
        if arbiter is not None and getattr(arbiter, "safety_latched", False):
            return False
        return True

    on_busy = (lambda busy: life.set_busy(busy)) if (life is not None and hasattr(life, "set_busy")) else None
    watcher = AprilTagWatcher(
        controller,
        detector,
        snapshot_url=snapshot_url,
        poll_hz=poll_hz,
        can_poll_fn=_can_poll,
        on_busy_fn=on_busy,
        log_fn=log_fn,
    )
    return watcher.start()
