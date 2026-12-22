"""Fast, reflexive safety checks that do not involve an LLM."""

import math
import time
from typing import Callable, Optional


class SafetyGuard:
    def __init__(self, stop_fn: Callable[[], object], min_obstacle_m: float = 0.30):
        self.stop_fn = stop_fn
        self.min_obstacle_m = min_obstacle_m
        self.last_stop_event: Optional[dict] = None

    def check_obstacle(self, distance_m: float) -> dict:
        if isinstance(distance_m, bool) or not isinstance(distance_m, (int, float)) or not math.isfinite(distance_m) or distance_m < 0:
            return {"triggered": False, "reason": "invalid_distance", "distance_m": distance_m}
        if distance_m < self.min_obstacle_m:
            return self.emergency_stop("obstacle") | {"distance_m": distance_m}
        return {"triggered": False, "distance_m": distance_m}

    def check_cliff(self, ir_triggered: bool) -> dict:
        if not isinstance(ir_triggered, bool):
            return {"triggered": False, "reason": "invalid_sensor"}
        if ir_triggered:
            return self.emergency_stop("cliff")
        return {"triggered": False}

    def emergency_stop(self, reason: str = "manual") -> dict:
        self.stop_fn()
        result = {"triggered": True, "reason": reason}
        self.last_stop_event = {**result, "timestamp": time.monotonic()}
        return result
