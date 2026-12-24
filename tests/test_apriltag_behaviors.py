"""Unit tests for AprilTag detector and v1 room tag behavior controller."""

from __future__ import annotations

import types
import unittest

from autonomy.apriltag_behaviors import (
    CORNER_MAX_HEIGHT,
    CORNER_MAX_PITCH_RAD,
    CORNER_MAX_ROLL_RAD,
    CORNER_MAX_X_SHIFT,
    CORNER_MIN_HEIGHT,
    ControllerState,
    DEFAULT_SNORE_WAV,
    DESK_TO_BED_ROUTE,
    RoomTagController,
    RoomTagId,
    TAG_VOICE_LINES,
    synthesize_snore_wav,
)
from autonomy.apriltag_watcher import AprilTagWatcher, MCPBackendAdapter
from mcp_server.backends.mock_backend import MockRobotBackend
from vision.apriltag_detector import AprilTagDetector, TagDetection


class _FakeFrame:
    def __init__(self, height: int, width: int, channels: int = 1) -> None:
        self.shape = (height, width) if channels == 1 else (height, width, channels)


class _RecordingBackend(MockRobotBackend):
    def __init__(self, on_action=None) -> None:
        super().__init__()
        self.moves: list[tuple[str, float, float]] = []
        self.poses: list[dict] = []
        self._on_action = on_action

    def move(self, direction, duration=1.5, speed=5.0):
        self.moves.append((direction, duration, speed))
        return super().move(direction, duration=duration, speed=speed)

    def run_action(self, action_name, wait=True):
        if self._on_action is not None:
            self._on_action(action_name)
        return super().run_action(action_name, wait=wait)

    def set_pose(self, roll=0.0, pitch=0.0, yaw=0.0, height=-10.0, x_shift=0.0, run_time=500):
        res = super().set_pose(roll=roll, pitch=pitch, yaw=yaw, height=height, x_shift=x_shift, run_time=run_time)
        self.poses.append(dict(res["pose"]))
        return res


class _FakeSkillManager:
    def __init__(self, tools: set[str]) -> None:
        self._tools = set(tools)
        self.calls: list[tuple[str, dict]] = []

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def call_tool(self, name: str, arguments: dict) -> dict:
        self.calls.append((name, dict(arguments)))
        return {"success": True, "tool": name, "arguments": dict(arguments)}


def _make_modern_cv2(corners_out, ids_out):
    """Build a fake OpenCV 4.7+ module exposing cv2.aruco.ArucoDetector."""
    aruco = types.SimpleNamespace()
    aruco.DICT_APRILTAG_36h11 = 20
    aruco.getPredefinedDictionary = lambda dict_id: ("dict", dict_id)
    aruco.DetectorParameters = lambda: ("params",)

    class _FakeDetector:
        def __init__(self, dictionary, params) -> None:
            self.dictionary = dictionary
            self.params = params

        def detectMarkers(self, gray):
            return corners_out, ids_out, []

    aruco.ArucoDetector = _FakeDetector
    return types.SimpleNamespace(
        aruco=aruco,
        COLOR_BGR2GRAY=6,
        cvtColor=lambda frame, _code: _FakeFrame(frame.shape[0], frame.shape[1], 1),
    )


def _make_legacy_cv2(corners_out, ids_out):
    """Build a fake legacy OpenCV <4.7 module exposing cv2.aruco.detectMarkers."""
    aruco = types.SimpleNamespace()
    aruco.DICT_APRILTAG_36h11 = 20
    aruco.Dictionary_get = lambda dict_id: ("legacy_dict", dict_id)
    aruco.DetectorParameters_create = lambda: ("legacy_params",)
    aruco.detectMarkers = lambda gray, dictionary, parameters=None: (corners_out, ids_out, [])
    return types.SimpleNamespace(aruco=aruco)


class TestAprilTagDetector(unittest.TestCase):
    def test_modern_aruco_detector_parses_and_sorts_detections(self):
        # Frame width=640, height=480 -> center_x=320 => norm_x=0.0
        small_corners = [[(60, 40), (100, 40), (100, 80), (60, 80)]]      # center_x=80, area=1600, norm_x=-0.75
        large_corners = [[(420, 140), (540, 140), (540, 260), (420, 260)]]  # center_x=480, area=14400, norm_x=+0.5
        fake_cv2 = _make_modern_cv2([small_corners, large_corners], [[3], [0]])

        detector = AprilTagDetector(cv2_module=fake_cv2)
        self.assertEqual(detector.api_mode, "aruco_detector")

        results = detector.detect(_FakeFrame(480, 640, channels=3))
        self.assertEqual(len(results), 2)
        # Largest tag comes first
        self.assertEqual(results[0].tag_id, 0)
        self.assertEqual(results[0].center_x, 480.0)
        self.assertEqual(results[0].center_y, 200.0)
        self.assertEqual(results[0].norm_x, 0.5)
        self.assertEqual(results[0].width_px, 120.0)
        self.assertEqual(results[0].height_px, 120.0)
        self.assertEqual(len(results[0].corners), 4)

        self.assertEqual(results[1].tag_id, 3)
        self.assertEqual(results[1].norm_x, -0.75)

    def test_legacy_detect_markers_fallback(self):
        corners = [[(270, 190), (370, 190), (370, 290), (270, 290)]]  # centered at (320, 240)
        fake_cv2 = _make_legacy_cv2([corners], [[2]])

        detector = AprilTagDetector(cv2_module=fake_cv2)
        self.assertEqual(detector.api_mode, "legacy_detect_markers")

        results = detector.detect(_FakeFrame(480, 640, channels=1))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].tag_id, 2)
        self.assertEqual(results[0].norm_x, 0.0)
        self.assertEqual(results[0].width_px, 100.0)
        self.assertEqual(results[0].height_px, 100.0)

    def test_no_markers_and_invalid_frame(self):
        detector = AprilTagDetector(cv2_module=_make_modern_cv2([], None))
        self.assertEqual(detector.detect(_FakeFrame(240, 320)), [])
        with self.assertRaises(ValueError):
            detector.detect(object())

    @unittest.skipUnless(AprilTagDetector.is_available(), "cv2.aruco with DICT_APRILTAG_36h11 not installed locally")
    def test_synthetic_tag36h11_detection_with_real_opencv(self):
        detector = AprilTagDetector()
        for expected_id in (0, 1, 2, 3):
            img = detector.generate_tag_image(expected_id, side_px=180, border_px=60)
            detections = detector.detect(img)
            self.assertEqual(len(detections), 1)
            self.assertEqual(detections[0].tag_id, expected_id)
            self.assertAlmostEqual(detections[0].norm_x, 0.0, delta=0.05)
            self.assertGreater(detections[0].width_px, 140.0)


class TestRoomTagController(unittest.TestCase):
    def _make_controller(self, *, backend=None, skill_manager=None, clock=None, **kwargs):
        now = clock if clock is not None else [100.0]
        rb = backend if backend is not None else _RecordingBackend()
        ctrl = RoomTagController(
            rb,
            skill_manager=skill_manager,
            clock_fn=lambda: now[0],
            sleep_fn=lambda _s: None,
            **kwargs,
        )
        return ctrl, rb, now

    def test_id_0_bed_stops_and_lies_down(self):
        ctrl, rb, _ = self._make_controller()
        res = ctrl.handle_detection(int(RoomTagId.BED))
        self.assertTrue(res["handled"])
        self.assertEqual(res["tag_id"], 0)
        self.assertEqual(res["tag_name"], "Bed")
        self.assertEqual(res["action"], "lie_down")
        self.assertEqual(rb.moves[0][0], "stop")
        self.assertEqual(rb.last_action, "lie_down")
        self.assertEqual(rb.posture, "lie_down")

    def test_id_1_desk_v1_hook_and_route_config(self):
        ctrl, rb, _ = self._make_controller(route_scale=0.25)
        res = ctrl.handle_detection(int(RoomTagId.DESK))
        self.assertTrue(res["handled"])
        self.assertEqual(res["tag_id"], 1)
        self.assertEqual(res["tag_name"], "Desk")
        self.assertEqual(res["message"], "Desk tag (ID 1) detected — v2 route to Bed (ID 0) ready")
        # v1 hook does not move the robot yet
        self.assertEqual(rb.moves, [])
        self.assertEqual(rb.action_history, [])

        route = res["route"]
        self.assertEqual(route["start_tag_id"], 1)
        self.assertEqual(route["goal_tag_id"], 0)
        self.assertEqual(route["scale"], 0.25)
        self.assertEqual(len(route["steps"]), 7)
        # Verify scaled distances (8, 4, 2 ft * 0.25 -> 2.0, 1.0, 0.5 ft) and turns (180, L90, L90)
        self.assertEqual(route["steps"][0]["degrees"], 180.0)
        self.assertEqual(route["steps"][1]["distance_ft"], 2.0)
        self.assertEqual(route["steps"][2]["degrees"], 90.0)
        self.assertEqual(route["steps"][3]["distance_ft"], 1.0)
        self.assertEqual(route["steps"][4]["degrees"], 90.0)
        self.assertEqual(route["steps"][5]["distance_ft"], 0.5)
        self.assertEqual(route["steps"][6]["target_tag_id"], 0)

        # Full-scale config retains original 8 / 4 / 2 ft
        full_route = DESK_TO_BED_ROUTE.to_dict(scale=1.0)
        self.assertEqual([s["distance_ft"] for s in full_route["steps"] if s["action"] == "forward"], [8.0, 4.0, 2.0])

    def test_id_2_corner_runs_real_pee_action(self):
        ctrl, rb, _ = self._make_controller()
        res = ctrl.handle_detection(int(RoomTagId.CORNER))
        self.assertTrue(res["handled"])
        self.assertEqual(res["tag_id"], 2)
        self.assertEqual(res["tag_name"], "Corner")
        self.assertEqual(res["action"], "pee")
        self.assertFalse(res["fallback"])
        self.assertEqual(rb.moves[0][0], "stop")
        self.assertEqual(rb.last_action, "pee")

    def test_id_2_corner_staged_pose_fallback_safety_bounds_and_neutral_return(self):
        class _PoseOnlyBackend(_RecordingBackend):
            def run_action(self, action_name, wait=True):
                if action_name == "pee":
                    raise ValueError("Unsupported action: pee")
                return super().run_action(action_name, wait=wait)

        for requested_scale in (0.0, 0.5, 5.0):
            for side in ("right", "left"):
                ctrl, rb, _ = self._make_controller(backend=_PoseOnlyBackend(), lift_scale=requested_scale, pee_side=side)
                res = ctrl.handle_detection(int(RoomTagId.CORNER))
                self.assertTrue(res["handled"])
                self.assertEqual(res["action"], "corner_pee_pose")
                self.assertTrue(res["fallback"])
                self.assertEqual(rb.moves[0][0], "stop")
                self.assertEqual(len(rb.poses), 5)

                # Every stage must respect conservative safety bounds
                for pose in rb.poses:
                    self.assertLessEqual(abs(pose["roll"]), CORNER_MAX_ROLL_RAD)
                    self.assertLessEqual(abs(pose["pitch"]), CORNER_MAX_PITCH_RAD)
                    self.assertEqual(pose["yaw"], 0.0)
                    self.assertGreaterEqual(pose["height"], CORNER_MIN_HEIGHT)
                    self.assertLessEqual(pose["height"], CORNER_MAX_HEIGHT)
                    self.assertLessEqual(abs(pose["x_shift"]), CORNER_MAX_X_SHIFT)

                # CG shift and lift roll lean away from the lifted leg
                lift_pose = rb.poses[2]
                if side == "right":
                    self.assertLess(lift_pose["roll"], 0.0)
                else:
                    self.assertGreater(lift_pose["roll"], 0.0)

                # Must finish cleanly in neutral stance
                final_pose = rb.poses[-1]
                self.assertEqual(final_pose["roll"], 0.0)
                self.assertEqual(final_pose["pitch"], 0.0)
                self.assertEqual(final_pose["yaw"], 0.0)
                self.assertEqual(final_pose["height"], -10.0)
                self.assertEqual(final_pose["x_shift"], 0.0)

    def test_id_3_door_invokes_tail_wag_show_and_fallback(self):
        sm = _FakeSkillManager({"tail_wag_show"})
        ctrl, rb, _ = self._make_controller(skill_manager=sm, wag_style="excited")
        res = ctrl.handle_detection(int(RoomTagId.DOOR))
        self.assertTrue(res["handled"])
        self.assertEqual(res["action"], "tail_wag_show")
        self.assertFalse(res["fallback"])
        self.assertEqual(sm.calls, [("tail_wag_show", {"style": "excited"})])
        self.assertEqual(rb.moves[0][0], "stop")

        # Without skill manager -> graceful pose wiggle fallback
        ctrl_fb, rb_fb, _ = self._make_controller(skill_manager=None)
        res_fb = ctrl_fb.handle_detection(int(RoomTagId.DOOR))
        self.assertTrue(res_fb["handled"])
        self.assertTrue(res_fb["fallback"])
        self.assertEqual(res_fb["fallback_mode"], "pose_wiggle")
        self.assertEqual(rb_fb.poses[-1]["roll"], 0.0)

    def test_cooldown_suppression_expiry_and_per_tag_isolation(self):
        ctrl, rb, now = self._make_controller(cooldown_sec=8.0)
        self.assertEqual(ctrl.state, ControllerState.IDLE)

        first = ctrl.handle_detection(0)
        self.assertTrue(first["handled"])
        self.assertEqual(ctrl.state, ControllerState.COOLDOWN)

        # Within cooldown -> suppressed
        now[0] += 3.0
        suppressed = ctrl.handle_detection(0)
        self.assertFalse(suppressed["handled"])
        self.assertTrue(suppressed["skipped"])
        self.assertEqual(suppressed["reason"], "cooldown")
        self.assertAlmostEqual(suppressed["cooldown_remaining"], 5.0, places=3)

        # Different tag (ID 1 Desk) is NOT blocked by ID 0's cooldown
        other = ctrl.handle_detection(1)
        self.assertTrue(other["handled"])

        # After cooldown expiry for ID 0 (t=108.0), ID 0 can trigger again
        now[0] = 108.0
        retry = ctrl.handle_detection(0)
        self.assertTrue(retry["handled"])
        self.assertEqual(rb.action_history.count("lie_down"), 2)

        # After all cooldowns expire -> IDLE
        now[0] = 120.0
        self.assertEqual(ctrl.state, ControllerState.IDLE)

    def test_unknown_tags_ignored_without_cooldown(self):
        ctrl, rb, _ = self._make_controller()
        res = ctrl.handle_detection(99)
        self.assertFalse(res["handled"])
        self.assertTrue(res["skipped"])
        self.assertEqual(res["reason"], "unknown_tag")
        self.assertEqual(ctrl.state, ControllerState.IDLE)
        self.assertEqual(rb.moves, [])
        self.assertEqual(rb.action_history, [])

    def test_state_transitions_busy_observed_and_recovers_on_error(self):
        observed_states: list[ControllerState] = []
        ctrl_ref: list[RoomTagController] = []

        def on_action(_name):
            observed_states.append(ctrl_ref[0].state)

        rb = _RecordingBackend(on_action=on_action)
        ctrl, _, now = self._make_controller(backend=rb, cooldown_sec=5.0)
        ctrl_ref.append(ctrl)

        self.assertEqual(ctrl.state, ControllerState.IDLE)
        ctrl.handle_detection(0)
        self.assertEqual(observed_states, [ControllerState.BUSY])
        self.assertEqual(ctrl.state, ControllerState.COOLDOWN)
        now[0] += 5.1
        self.assertEqual(ctrl.state, ControllerState.IDLE)

        # Exception inside backend must still clear BUSY
        def fail_action(_name):
            observed_states.append(ctrl_ref[0].state)
            raise RuntimeError("servo timeout")

        rb._on_action = fail_action
        with self.assertRaises(RuntimeError):
            ctrl.handle_detection(0)
        self.assertEqual(ctrl.state, ControllerState.IDLE)

    def test_process_frame_with_mock_detector(self):
        fake_det = TagDetection(
            tag_id=1,
            center_x=320.0,
            center_y=240.0,
            norm_x=0.0,
            width_px=80.0,
            height_px=80.0,
            corners=((280.0, 200.0), (360.0, 200.0), (360.0, 280.0), (280.0, 280.0)),
        )
        mock_detector = types.SimpleNamespace(detect=lambda _frame: [fake_det])
        ctrl, _, _ = self._make_controller(detector=mock_detector)
        res = ctrl.process_frame(b"fake-frame")
        self.assertTrue(res["handled"])
        self.assertEqual(res["tag_id"], 1)
        self.assertEqual(res["tag_name"], "Desk")

    def test_custom_voice_lines_for_tags_1_2_3(self):
        spoken: list[str] = []
        sm = _FakeSkillManager({"tail_wag_show"})
        ctrl, _, _ = self._make_controller(skill_manager=sm, speak_fn=spoken.append)

        r1 = ctrl.handle_detection(int(RoomTagId.DESK))
        r2 = ctrl.handle_detection(int(RoomTagId.CORNER))
        r3 = ctrl.handle_detection(int(RoomTagId.DOOR))

        self.assertEqual(r1["spoken"], "I am so tired of studying, I want to sleep.")
        self.assertEqual(r2["spoken"], "I want to pee in the corner!")
        self.assertEqual(r3["spoken"], "My owner is coming home! I will wag my tail.")
        self.assertEqual(
            spoken,
            [
                TAG_VOICE_LINES[1],
                TAG_VOICE_LINES[2],
                TAG_VOICE_LINES[3],
            ],
        )

    def test_id_0_bed_snore_success_and_fallback_to_asleep_line(self):
        spoken: list[str] = []
        snores: list[bool] = []
        ctrl, _, now = self._make_controller(
            speak_fn=spoken.append,
            play_snore_fn=lambda: snores.append(True) or True,
        )
        res_ok = ctrl.handle_detection(int(RoomTagId.BED))
        self.assertTrue(res_ok["snored"])
        self.assertIsNone(res_ok["spoken"])
        self.assertEqual(len(snores), 1)
        self.assertEqual(spoken, [])

        # When play_snore_fn returns False -> fall back to "I am asleep."
        now[0] += 10.0
        ctrl.play_snore_fn = lambda: False
        res_false = ctrl.handle_detection(int(RoomTagId.BED))
        self.assertFalse(res_false["snored"])
        self.assertEqual(res_false["spoken"], "I am asleep.")

        # When play_snore_fn raises -> fall back to "I am asleep."
        now[0] += 10.0
        def _boom():
            raise OSError("speaker busy")
        ctrl.play_snore_fn = _boom
        res_err = ctrl.handle_detection(int(RoomTagId.BED))
        self.assertFalse(res_err["snored"])
        self.assertEqual(res_err["spoken"], "I am asleep.")

        # When play_snore_fn is None -> fall back to "I am asleep."
        now[0] += 10.0
        ctrl.play_snore_fn = None
        res_none = ctrl.handle_detection(int(RoomTagId.BED))
        self.assertFalse(res_none["snored"])
        self.assertEqual(res_none["spoken"], "I am asleep.")
        self.assertEqual(spoken, ["I am asleep.", "I am asleep.", "I am asleep."])

    def test_synthesize_snore_wav_format_and_leading_silence(self):
        import struct, tempfile, wave
        from pathlib import Path

        self.assertTrue(DEFAULT_SNORE_WAV.is_file())
        with tempfile.TemporaryDirectory() as tmp:
            out = synthesize_snore_wav(Path(tmp) / "snore.wav")
            with wave.open(str(out), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 16000)
                self.assertGreater(wf.getnframes(), 16000 * 2)
                lead = struct.unpack(f"<{16000 // 4}h", wf.readframes(16000 // 4))
                self.assertEqual(max(abs(x) for x in lead), 0)


class TestAprilTagWatcher(unittest.TestCase):
    def _make_tag(self, tag_id: int) -> TagDetection:
        return TagDetection(
            tag_id=tag_id,
            center_x=320.0,
            center_y=240.0,
            norm_x=0.0,
            width_px=100.0,
            height_px=100.0,
            corners=((270.0, 190.0), (370.0, 190.0), (370.0, 290.0), (270.0, 290.0)),
        )

    def test_watcher_pauses_when_camera_lease_unavailable(self):
        fetched = []
        rb = _RecordingBackend()
        ctrl = RoomTagController(rb, sleep_fn=lambda _: None)
        detector = types.SimpleNamespace(detect=lambda _f: [self._make_tag(0)], api_mode="mock")
        watcher = AprilTagWatcher(
            ctrl,
            detector,
            fetch_frame_fn=lambda: fetched.append(1) or b"\xff\xd8" + b"0" * 300,
            can_poll_fn=lambda: False,
            log_fn=lambda _m: None,
        )
        self.assertIsNone(watcher.step_once())
        self.assertEqual(fetched, [])
        self.assertEqual(watcher.frames_scanned, 0)

    def test_watcher_handles_http_errors_with_throttled_logs(self):
        now = [10.0]
        logs: list[str] = []
        rb = _RecordingBackend()
        ctrl = RoomTagController(rb, clock_fn=lambda: now[0], sleep_fn=lambda _: None)
        detector = types.SimpleNamespace(detect=lambda _f: [], api_mode="mock")

        def fail_fetch():
            raise OSError("connection refused")

        watcher = AprilTagWatcher(
            ctrl,
            detector,
            fetch_frame_fn=fail_fetch,
            log_fn=logs.append,
            clock_fn=lambda: now[0],
            error_log_interval_s=30.0,
        )
        self.assertIsNone(watcher.step_once())
        now[0] += 5.0
        self.assertIsNone(watcher.step_once())
        self.assertEqual(len(logs), 1)
        self.assertIn("[AprilTag]", logs[0])

        # After throttle interval -> logs again
        now[0] += 30.0
        self.assertIsNone(watcher.step_once())
        self.assertEqual(len(logs), 2)

    def test_watcher_dispatches_tag_logs_and_toggles_busy(self):
        now = [100.0]
        logs: list[str] = []
        busy_events: list[bool] = []
        rb = _RecordingBackend()
        sm = _FakeSkillManager({"tail_wag_show"})
        ctrl = RoomTagController(rb, skill_manager=sm, cooldown_sec=8.0, clock_fn=lambda: now[0], sleep_fn=lambda _: None)
        detector = types.SimpleNamespace(detect=lambda _f: [self._make_tag(3)], api_mode="mock")
        watcher = AprilTagWatcher(
            ctrl,
            detector,
            fetch_frame_fn=lambda: b"\xff\xd8" + b"x" * 512,
            on_busy_fn=busy_events.append,
            log_fn=logs.append,
            clock_fn=lambda: now[0],
        )

        first = watcher.step_once()
        self.assertTrue(first["handled"])
        self.assertEqual(first["tag_id"], 3)
        self.assertEqual(busy_events, [True, False])
        self.assertEqual(watcher.frames_scanned, 1)
        self.assertEqual(watcher.tags_handled, 1)
        self.assertTrue(any("first frame grabbed" in line for line in logs))
        self.assertTrue(any("detected tag ID 3 (Door)" in line for line in logs))

        # Second scan within cooldown -> does NOT toggle busy again
        second = watcher.step_once()
        self.assertTrue(second["skipped"])
        self.assertEqual(second["reason"], "cooldown")
        self.assertEqual(busy_events, [True, False])

    def test_watcher_background_thread_start_and_stop(self):
        rb = _RecordingBackend()
        ctrl = RoomTagController(rb, sleep_fn=lambda _: None)
        detector = types.SimpleNamespace(detect=lambda _f: [], api_mode="mock")
        logs: list[str] = []
        watcher = AprilTagWatcher(
            ctrl,
            detector,
            poll_hz=50.0,
            fetch_frame_fn=lambda: b"\xff\xd8" + b"y" * 256,
            log_fn=logs.append,
        )
        watcher.start()
        try:
            self.assertTrue(watcher.is_running)
            # Wait briefly for at least one frame to be scanned
            import time as _t
            deadline = _t.monotonic() + 1.0
            while watcher.frames_scanned < 1 and _t.monotonic() < deadline:
                _t.sleep(0.01)
            self.assertGreaterEqual(watcher.frames_scanned, 1)
        finally:
            watcher.stop(timeout=1.0)
        self.assertFalse(watcher.is_running)
        self.assertTrue(any("watcher started" in line for line in logs))

    def test_mcp_backend_adapter_delegates_motion_and_skills(self):
        calls: list[tuple[str, dict]] = []

        class _FakeMCP:
            def tools(self):
                return [{"type": "function", "function": {"name": "tail_wag_show"}}]

            def call(self, name, arguments):
                calls.append((name, dict(arguments)))
                return {"ok": True, "name": name}

        adapter = MCPBackendAdapter(_FakeMCP())
        self.assertTrue(adapter.has_tool("tail_wag_show"))
        self.assertFalse(adapter.has_tool("nonexistent"))
        ctrl = RoomTagController(adapter, skill_manager=adapter, sleep_fn=lambda _: None)
        ctrl.handle_detection(0)
        ctrl.handle_detection(2)
        ctrl.handle_detection(3)
        self.assertEqual(calls[0], ("puppy_move", {"direction": "stop", "duration": 0.0, "speed": 0.0}))
        self.assertEqual(calls[1], ("puppy_run_action", {"action_name": "lie_down", "wait": True}))
        self.assertEqual(calls[2], ("puppy_move", {"direction": "stop", "duration": 0.0, "speed": 0.0}))
        self.assertEqual(calls[3], ("puppy_run_action", {"action_name": "pee", "wait": True}))
        self.assertEqual(calls[4], ("puppy_move", {"direction": "stop", "duration": 0.0, "speed": 0.0}))
        self.assertEqual(calls[5], ("tail_wag_show", {"style": "normal"}))


if __name__ == "__main__":
    unittest.main()
