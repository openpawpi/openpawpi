import logging
import math
import os
import sys
import time
from .mock_backend import MockRobotBackend
from .ros2_backend import ROS2RobotBackend
from .rosbridge_backend import RosbridgeRobotBackend

_LOG = logging.getLogger(__name__)


def _parse_wait_seconds() -> float:
    default_wait = 30.0 if sys.platform.startswith('linux') else 0.0
    raw = os.getenv('OPENPAWPI_ROSBRIDGE_WAIT_S')
    if raw is None:
        return default_wait
    try:
        val = float(raw)
    except ValueError:
        _LOG.warning("Invalid OPENPAWPI_ROSBRIDGE_WAIT_S=%r; using default %.1fs", raw, default_wait)
        return default_wait
    if not math.isfinite(val) or val < 0:
        _LOG.warning("Out-of-range OPENPAWPI_ROSBRIDGE_WAIT_S=%r; using default %.1fs", raw, default_wait)
        return default_wait
    return val


def create_backend(mode='auto'):
    mode = os.getenv('OPENPAWPI_BACKEND', mode)
    if mode == 'mock':
        return MockRobotBackend()
    if mode == 'ros2':
        return ROS2RobotBackend()
    if mode == 'rosbridge':
        return RosbridgeRobotBackend()
    # On Raspberry Pi (Linux), Docker's rosbridge (:9090) can take 10-25s after cold boot.
    # Retry briefly before falling back to MockRobotBackend so cold boots never get stuck in mock!
    wait_s = _parse_wait_seconds()
    deadline = time.monotonic() + wait_s
    last_err = None
    while True:
        for cls in (ROS2RobotBackend, RosbridgeRobotBackend):
            try:
                return cls()
            except Exception as exc:
                last_err = exc
        if time.monotonic() >= deadline:
            break
        time.sleep(1.0)
    if last_err is not None:
        _LOG.warning("Falling back to MockRobotBackend after backend init error: %s", last_err)
    return MockRobotBackend()
