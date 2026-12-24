"""Room-scale AprilTag behavior controller (v1) for OpenPawPi / Hiwonder PuppyPi.

Tag mapping (tag36h11):
- ID 0 (Bed):    Stop velocity and lie down low (all four legs down).
- ID 1 (Desk):   v1 hook/announcement storing the Desk->Bed route config for v2.
- ID 2 (Corner): Safe, staged 3-leg rear-leg lift (conservative CG shift + gentle lift).
- ID 3 (Door):   Wag tail via ``tail_wag_show`` (with graceful fallback).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Any, Callable, Iterable, Mapping, Optional, Tuple, Union

from vision.apriltag_detector import TagDetection

logger = logging.getLogger(__name__)


class RoomTagId(IntEnum):
    BED = 0
    DESK = 1
    CORNER = 2
    DOOR = 3


TAG_LABELS: Mapping[int, str] = {
    int(RoomTagId.BED): "Bed",
    int(RoomTagId.DESK): "Desk",
    int(RoomTagId.CORNER): "Corner",
    int(RoomTagId.DOOR): "Door",
}


class ControllerState(str, Enum):
    IDLE = "IDLE"
    BUSY = "BUSY"
    COOLDOWN = "COOLDOWN"


@dataclass(frozen=True)
class RouteStep:
    """Single dead-reckoning or visual-servoing waypoint step for v2 navigation."""

    action: str  # "turn", "forward", "seek_tag"
    degrees: Optional[float] = None
    distance_ft: Optional[float] = None
    target_tag_id: Optional[int] = None
    label: str = ""

    def scaled(self, scale: float) -> "RouteStep":
        if self.action == "forward" and self.distance_ft is not None:
            return RouteStep(
                action=self.action,
                distance_ft=round(self.distance_ft * scale, 3),
                label=self.label,
            )
        return self

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"action": self.action}
        if self.degrees is not None:
            data["degrees"] = self.degrees
        if self.distance_ft is not None:
            data["distance_ft"] = self.distance_ft
        if self.target_tag_id is not None:
            data["target_tag_id"] = self.target_tag_id
        if self.label:
            data["label"] = self.label
        return data


@dataclass(frozen=True)
class NavigationRoute:
    """Declarative multi-step route config (ready for v2 navigator plug-in)."""

    name: str
    start_tag_id: int
    goal_tag_id: int
    steps: Tuple[RouteStep, ...]
    default_scale: float = 0.25

    def scaled_steps(self, scale: Optional[float] = None) -> Tuple[RouteStep, ...]:
        factor = self.default_scale if scale is None else float(scale)
        if factor <= 0.0:
            raise ValueError("scale must be positive")
        return tuple(step.scaled(factor) for step in self.steps)

    def to_dict(self, scale: Optional[float] = None) -> dict[str, Any]:
        factor = self.default_scale if scale is None else float(scale)
        return {
            "name": self.name,
            "start_tag_id": self.start_tag_id,
            "goal_tag_id": self.goal_tag_id,
            "scale": factor,
            "default_scale": self.default_scale,
            "steps": [step.to_dict() for step in self.scaled_steps(factor)],
        }


# Andy's Desk (ID 1) -> Bed (ID 0) route:
# 180° -> 8 ft -> L90° -> 4 ft -> L90° -> 2 ft -> seek ID 0
DESK_TO_BED_ROUTE = NavigationRoute(
    name="desk_to_bed",
    start_tag_id=int(RoomTagId.DESK),
    goal_tag_id=int(RoomTagId.BED),
    default_scale=0.25,
    steps=(
        RouteStep(action="turn", degrees=180.0, label="turn_180"),
        RouteStep(action="forward", distance_ft=8.0, label="leg_1_8ft"),
        RouteStep(action="turn", degrees=90.0, label="turn_left_90"),
        RouteStep(action="forward", distance_ft=4.0, label="leg_2_4ft"),
        RouteStep(action="turn", degrees=90.0, label="turn_left_90"),
        RouteStep(action="forward", distance_ft=2.0, label="leg_3_2ft"),
        RouteStep(action="seek_tag", target_tag_id=int(RoomTagId.BED), label="seek_bed_id_0"),
    ),
)


# Conservative safety limits for ID 2 (Corner) staged 3-leg lift (strictly inside
# Hiwonder PuppyPi PoseFun hard bounds: |roll|<=0.28, |pitch|<=0.38, yaw==0.0, height in [-13,-5])
CORNER_MAX_ROLL_RAD = 0.22
CORNER_MAX_PITCH_RAD = 0.14
CORNER_MIN_HEIGHT = -10.5
CORNER_MAX_HEIGHT = -8.5
CORNER_MAX_X_SHIFT = 1.2
CORNER_MIN_LIFT_SCALE = 0.1
CORNER_MAX_LIFT_SCALE = 1.0


class RoomTagController:
    """Dispatches AprilTag detections (IDs 0-3) to safe PuppyPi v1 room behaviors."""

    def __init__(
        self,
        backend: Any,
        *,
        skill_manager: Optional[Any] = None,
        detector: Optional[Any] = None,
        cooldown_sec: float = 8.0,
        lift_scale: float = 0.5,
        pee_side: str = "right",
        wag_style: str = "normal",
        desk_route: NavigationRoute = DESK_TO_BED_ROUTE,
        route_scale: float = 0.25,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
        tail_wag_fn: Optional[Callable[[str], Any]] = None,
    ) -> None:
        if cooldown_sec < 0:
            raise ValueError("cooldown_sec must be non-negative")
        if pee_side not in {"left", "right"}:
            raise ValueError("pee_side must be 'left' or 'right'")
        if route_scale <= 0:
            raise ValueError("route_scale must be positive")

        self.backend = backend
        self.skill_manager = skill_manager
        self.detector = detector
        self.cooldown_sec = float(cooldown_sec)
        self.lift_scale = max(CORNER_MIN_LIFT_SCALE, min(CORNER_MAX_LIFT_SCALE, float(lift_scale)))
        self.pee_side = pee_side
        self.wag_style = str(wag_style)
        self.desk_route = desk_route
        self.route_scale = float(route_scale)
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        self.tail_wag_fn = tail_wag_fn

        self._busy = False
        self._last_triggered: dict[int, float] = {}

    @property
    def state(self) -> ControllerState:
        """Current controller state: BUSY, COOLDOWN, or IDLE."""
        if self._busy:
            return ControllerState.BUSY
        if self.cooldown_sec > 0.0 and self._last_triggered:
            now = self.clock_fn()
            for last_ts in self._last_triggered.values():
                if (now - last_ts) < self.cooldown_sec:
                    return ControllerState.COOLDOWN
        return ControllerState.IDLE

    def cooldown_remaining(self, tag_id: int) -> float:
        """Seconds remaining in cooldown for ``tag_id`` (0.0 if ready)."""
        last_ts = self._last_triggered.get(int(tag_id))
        if last_ts is None or self.cooldown_sec <= 0.0:
            return 0.0
        remaining = self.cooldown_sec - (self.clock_fn() - last_ts)
        return max(0.0, remaining)

    def reset_cooldowns(self) -> None:
        """Clear all per-tag cooldown timers."""
        self._last_triggered.clear()

    def _stop_motion(self) -> None:
        if self.backend is not None and hasattr(self.backend, "move"):
            self.backend.move("stop", duration=0.0, speed=0.0)

    def _handle_bed(self) -> dict[str, Any]:
        """ID 0 (Bed): stop velocity and execute PuppyPi low lie-down."""
        self._stop_motion()
        if hasattr(self.backend, "run_action"):
            res = self.backend.run_action("lie_down", wait=True)
            return {
                "action": "lie_down",
                "backend_result": res,
                "message": "Bed tag (ID 0) detected — PuppyPi lying down low.",
            }
        # Fallback if a minimal backend only provides set_pose
        res = self.backend.set_pose(roll=0.0, pitch=0.0, yaw=0.0, height=-5.0, x_shift=2.0, run_time=600)
        return {
            "action": "lie_down_pose",
            "backend_result": res,
            "message": "Bed tag (ID 0) detected — PuppyPi lowered into belly-rest pose.",
        }

    def _handle_desk(self) -> dict[str, Any]:
        """ID 1 (Desk): v1 hook/announcement with Desk->Bed route config ready for v2."""
        msg = "Desk tag (ID 1) detected — v2 route to Bed (ID 0) ready"
        logger.info("%s (scale=%.2f)", msg, self.route_scale)
        return {
            "action": "desk_v2_hook",
            "message": msg,
            "route": self.desk_route.to_dict(scale=self.route_scale),
        }

    def _build_corner_stages(self) -> list[dict[str, Any]]:
        """Compute bounded, staged CG-shift and rear-leg lift poses for ID 2 (Corner)."""
        scale = self.lift_scale
        # Roll toward the 3 planted legs (opposite the lifted rear leg)
        side_sign = -1.0 if self.pee_side == "right" else 1.0

        shift_roll = round(
            max(-CORNER_MAX_ROLL_RAD, min(CORNER_MAX_ROLL_RAD, side_sign * 0.12 * scale)),
            3,
        )
        lift_roll = round(
            max(-CORNER_MAX_ROLL_RAD, min(CORNER_MAX_ROLL_RAD, side_sign * 0.20 * scale)),
            3,
        )
        lift_pitch = round(
            max(-CORNER_MAX_PITCH_RAD, min(CORNER_MAX_PITCH_RAD, -0.10 * scale)),
            3,
        )
        cg_x_shift = round(
            max(-CORNER_MAX_X_SHIFT, min(CORNER_MAX_X_SHIFT, -0.60 * scale)),
            3,
        )
        shift_height = round(max(CORNER_MIN_HEIGHT, min(CORNER_MAX_HEIGHT, -9.6)), 2)
        lift_height = round(max(CORNER_MIN_HEIGHT, min(CORNER_MAX_HEIGHT, -9.3)), 2)

        return [
            {
                "stage": "neutral_prepare",
                "pose": {"roll": 0.0, "pitch": 0.0, "yaw": 0.0, "height": -10.0, "x_shift": 0.0, "run_time": 450},
                "hold_s": 0.30,
            },
            {
                "stage": "cg_shift",
                "pose": {"roll": shift_roll, "pitch": 0.0, "yaw": 0.0, "height": shift_height, "x_shift": cg_x_shift, "run_time": 500},
                "hold_s": 0.35,
            },
            {
                "stage": "rear_leg_lift",
                "pose": {"roll": lift_roll, "pitch": lift_pitch, "yaw": 0.0, "height": lift_height, "x_shift": cg_x_shift, "run_time": 550},
                "hold_s": 0.60,
            },
            {
                "stage": "lower_leg",
                "pose": {"roll": shift_roll, "pitch": 0.0, "yaw": 0.0, "height": shift_height, "x_shift": cg_x_shift, "run_time": 450},
                "hold_s": 0.30,
            },
            {
                "stage": "return_neutral",
                "pose": {"roll": 0.0, "pitch": 0.0, "yaw": 0.0, "height": -10.0, "x_shift": 0.0, "run_time": 500},
                "hold_s": 0.30,
            },
        ]

    def _handle_corner(self) -> dict[str, Any]:
        """ID 2 (Corner): run PuppyPi's real single-leg-lift ``pee`` action (with safe pose fallback)."""
        self._stop_motion()
        if self.backend is not None and hasattr(self.backend, "run_action"):
            try:
                res = self.backend.run_action("pee", wait=True)
                return {
                    "action": "pee",
                    "fallback": False,
                    "backend_result": res,
                    "message": "Corner tag (ID 2) detected — running PuppyPi pee action (rear leg raise).",
                }
            except ValueError:
                # Older backend without 'pee' action group -> fall back to staged conservative pose
                pass

        stages = self._build_corner_stages()
        executed_stages: list[dict[str, Any]] = []
        for item in stages:
            pose = item["pose"]
            res = self.backend.set_pose(**pose)
            executed_stages.append({"stage": item["stage"], "pose": dict(pose), "result": res})
            self.sleep_fn(item["hold_s"])
        return {
            "action": "corner_pee_pose",
            "fallback": True,
            "lift_scale": self.lift_scale,
            "pee_side": self.pee_side,
            "stages": executed_stages,
            "message": f"Corner tag (ID 2) detected — completed safe staged {self.pee_side} rear-leg lift fallback (scale={self.lift_scale:.2f}).",
        }

    def _handle_door(self) -> dict[str, Any]:
        """ID 3 (Door): wag tail via tail_wag_show (or graceful fallback)."""
        self._stop_motion()
        if self.tail_wag_fn is not None:
            res = self.tail_wag_fn(self.wag_style)
            return {
                "action": "tail_wag_show",
                "wag_style": self.wag_style,
                "fallback": False,
                "result": res,
                "message": f"Door tag (ID 3) detected — wagging tail ({self.wag_style}).",
            }
        if (
            self.skill_manager is not None
            and hasattr(self.skill_manager, "has_tool")
            and self.skill_manager.has_tool("tail_wag_show")
        ):
            res = self.skill_manager.call_tool("tail_wag_show", {"style": self.wag_style})
            return {
                "action": "tail_wag_show",
                "wag_style": self.wag_style,
                "fallback": False,
                "result": res,
                "message": f"Door tag (ID 3) detected — invoked tail_wag_show ({self.wag_style}).",
            }
        # Graceful fallback when tail_wag_show skill is not loaded
        if self.backend is not None and hasattr(self.backend, "set_pose"):
            for roll in (0.10, -0.10, 0.10, -0.10, 0.0):
                self.backend.set_pose(roll=roll, pitch=0.0, yaw=0.0, height=-9.8, x_shift=0.5, run_time=260)
                self.sleep_fn(0.20)
            return {
                "action": "tail_wag_show",
                "wag_style": self.wag_style,
                "fallback": True,
                "fallback_mode": "pose_wiggle",
                "message": "Door tag (ID 3) detected — tail_wag_show skill unavailable, used gentle pose wiggle fallback.",
            }
        if self.backend is not None and hasattr(self.backend, "run_action"):
            res = self.backend.run_action("wave", wait=True)
            return {
                "action": "tail_wag_show",
                "wag_style": self.wag_style,
                "fallback": True,
                "fallback_mode": "wave_action",
                "result": res,
                "message": "Door tag (ID 3) detected — tail_wag_show skill unavailable, used wave fallback.",
            }
        return {
            "action": "tail_wag_show",
            "wag_style": self.wag_style,
            "fallback": True,
            "fallback_mode": "noop",
            "message": "Door tag (ID 3) detected — no skill manager or backend available.",
        }

    def handle_detection(self, detection: Union[TagDetection, int]) -> dict[str, Any]:
        """Handle a single ``TagDetection`` (or raw integer tag ID)."""
        tag_id = int(detection.tag_id) if isinstance(detection, TagDetection) else int(detection)
        if tag_id not in TAG_LABELS:
            return {
                "handled": False,
                "skipped": True,
                "reason": "unknown_tag",
                "tag_id": tag_id,
                "state": self.state.value,
            }

        if self._busy:
            return {
                "handled": False,
                "skipped": True,
                "reason": "busy",
                "tag_id": tag_id,
                "tag_name": TAG_LABELS[tag_id],
                "state": self.state.value,
            }

        remaining = self.cooldown_remaining(tag_id)
        if remaining > 0.0:
            return {
                "handled": False,
                "skipped": True,
                "reason": "cooldown",
                "cooldown_remaining": round(remaining, 3),
                "tag_id": tag_id,
                "tag_name": TAG_LABELS[tag_id],
                "state": self.state.value,
            }

        self._busy = True
        try:
            if tag_id == int(RoomTagId.BED):
                detail = self._handle_bed()
            elif tag_id == int(RoomTagId.DESK):
                detail = self._handle_desk()
            elif tag_id == int(RoomTagId.CORNER):
                detail = self._handle_corner()
            else:
                detail = self._handle_door()
            self._last_triggered[tag_id] = self.clock_fn()
        finally:
            self._busy = False

        return {
            "handled": True,
            "skipped": False,
            "tag_id": tag_id,
            "tag_name": TAG_LABELS[tag_id],
            "state": self.state.value,
            **detail,
        }

    def handle_detections(self, detections: Iterable[Union[TagDetection, int]]) -> dict[str, Any]:
        """Process a prioritized list of detections, executing the first eligible known tag."""
        last_skipped: Optional[dict[str, Any]] = None
        for det in detections:
            res = self.handle_detection(det)
            if res["handled"]:
                return res
            if last_skipped is None or res.get("reason") == "cooldown":
                last_skipped = res
        if last_skipped is not None:
            return last_skipped
        return {
            "handled": False,
            "skipped": True,
            "reason": "no_detections",
            "state": self.state.value,
        }

    def process_frame(self, frame: Any) -> dict[str, Any]:
        """Run the configured ``detector`` on ``frame`` and dispatch the highest-priority tag."""
        if self.detector is None:
            raise RuntimeError("No detector configured on RoomTagController")
        detections = self.detector.detect(frame)
        return self.handle_detections(detections)
