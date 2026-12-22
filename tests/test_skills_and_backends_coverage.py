"""Expanded coverage tests for skills, backends, fast_path, safety, notifier, CLI, and src/core."""
from __future__ import annotations

import importlib.util
import io
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from autonomy.notifier import BatteryAlertMonitor, send_webhook_notification
from autonomy.safety import SafetyGuard
from brain.fast_path import match_fast_action, match_mode_switch
from mcp_server.backends import create_backend
from mcp_server.backends.mock_backend import MockRobotBackend
from skills_loader import __main__ as skills_cli
from src import platform as paw_platform
from workspace.skills.arena_launcher import plugin as arena_plugin
from workspace.skills.treasure_hunt import plugin as hunt_plugin
from workspace.skills.volume_control import plugin as vol_plugin


def _load_standalone(rel_path: str, mod_name: str):
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(mod_name, root / rel_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


class _FakeHTTPResp:
    def __init__(self, payload: dict, status: int = 200):
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestTreasureHuntSkill(unittest.TestCase):
    def test_start_hunt_direct_stop_and_validation(self):
        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResp({"ok": True, "mode": "seek"})) as m:
            res = hunt_plugin.handle("hunt_start", {"target": "  Toy Duck ", "port": 8099})
            self.assertTrue(res["ok"])
            req = m.call_args[0][0]
            self.assertEqual(req.full_url, "http://127.0.0.1:8099/api/control_mode")
            self.assertEqual(json.loads(req.data.decode()), {"mode": "seek", "target": "toy duck"})

        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResp({"ok": True, "mode": "turret"})):
            res = hunt_plugin.handle("hunt_stop", {"port": 8099})
            self.assertTrue(res["ok"])

        for bad_port in ("abc", True, 0, 70000):
            self.assertFalse(hunt_plugin.handle("hunt_start", {"port": bad_port})["ok"])
            self.assertFalse(hunt_plugin.handle("hunt_stop", {"port": bad_port})["ok"])

        self.assertFalse(hunt_plugin.handle("unknown_tool", {})["ok"])

    def test_start_hunt_fallback_starts_arena_and_handles_error(self):
        with mock.patch("urllib.request.urlopen", side_effect=[OSError("down"), _FakeHTTPResp({"ok": True, "mode": "seek"})]):
            with mock.patch("workspace.skills.arena_launcher.plugin.puppy_start_arena", return_value={"ok": True}):
                res = hunt_plugin.puppy_start_hunt("dinosaur", port=8088)
                self.assertTrue(res["ok"])

        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            with mock.patch("workspace.skills.arena_launcher.plugin.puppy_start_arena", return_value={"ok": False, "error": "no dir"}):
                res = hunt_plugin.puppy_start_hunt("dinosaur")
                self.assertFalse(res["ok"])

        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            res = hunt_plugin.puppy_stop_hunt()
            self.assertFalse(res["ok"])
            self.assertIn("Arena not running", res["error"])


class TestArenaLauncherSkill(unittest.TestCase):
    def tearDown(self):
        arena_plugin._ARENA_PROC = None
        arena_plugin._TUNNEL_PROC = None
        arena_plugin._TUNNEL_URL = None

    def test_set_toys_offline_atomic_fallback_and_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"OPENPAWPI_ARENA_DIR": tmp}):
                with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
                    res = arena_plugin.handle(
                        "arena_set_toys",
                        {
                            "enemy_classes": ["Dinosaur", ""],
                            "ally_classes": ["Rubber Duck"],
                            "add_enemies": ["rubber duck", "lego"],
                            "add_allies": ["cat"],
                            "remove": ["lego"],
                        },
                    )
                    self.assertTrue(res["ok"])
                    self.assertFalse(res["hot_reloaded"])
                    self.assertEqual(res["enemy_classes"], ["dinosaur", "rubber duck"])
                    self.assertEqual(res["ally_classes"], ["cat"])
                    saved = json.loads((Path(tmp) / "config" / "toys.json").read_text(encoding="utf-8"))
                    self.assertEqual(saved["enemy_classes"], ["dinosaur", "rubber duck"])

        with mock.patch("urllib.request.urlopen", return_value=_FakeHTTPResp({"ok": True, "hot_reloaded": True})):
            res = arena_plugin.puppy_set_arena_toys(add_enemies=["car"])
            self.assertTrue(res["hot_reloaded"])

    def test_start_stop_cleanup_and_validation(self):
        self.assertFalse(arena_plugin.handle("arena_start", {"port": "bad"})["ok"])
        self.assertFalse(arena_plugin.handle("arena_start", {"public_tunnel": "false"})["ok"])
        self.assertFalse(arena_plugin.handle("arena_set_toys", {"port": 0})["ok"])
        self.assertFalse(arena_plugin.handle("bad_tool", {})["ok"])

        with mock.patch.object(arena_plugin, "_find_arena_dir", return_value=None):
            res = arena_plugin.puppy_start_arena()
            self.assertFalse(res["ok"])

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"OPENPAWPI_ARENA_DIR": tmp}):
                responses = [
                    _FakeHTTPResp({"mode": "ar_arena", "ar_running": True}),
                    _FakeHTTPResp({"room_code": "ABCD"}),
                ]
                with mock.patch("urllib.request.urlopen", side_effect=responses):
                    res = arena_plugin.handle("arena_start", {"port": 8088, "public_tunnel": False})
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["room_code"], "ABCD")

                fake_proc = mock.MagicMock()
                fake_proc.poll.return_value = None
                fake_proc.stdout = None
                fake_proc.stderr = None
                fake_tunnel = mock.MagicMock()
                fake_tunnel.poll.return_value = None
                fake_tunnel.stdout = io.StringIO("INF https://demo-pawpi.trycloudflare.com\n")
                fake_tunnel.stderr = None
                fake_tunnel.wait.side_effect = [subprocess.TimeoutExpired("cloudflared", 3.0), 0]
                with mock.patch("urllib.request.urlopen", side_effect=[OSError("no broker"), _FakeHTTPResp({"room_code": "XY12"})]):
                    with mock.patch("subprocess.Popen", side_effect=[fake_proc, fake_tunnel]):
                        with mock.patch("shutil.which", return_value="/usr/local/bin/cloudflared"):
                            with mock.patch("time.sleep"):
                                with mock.patch("autonomy.notifier.send_webhook_notification") as notify:
                                    res2 = arena_plugin.puppy_start_arena(port=8088, public_tunnel=True)
                                    self.assertTrue(res2["ok"])
                                    self.assertEqual(res2["friend_public_url"], "https://demo-pawpi.trycloudflare.com/friend?room=XY12")
                                    notify.assert_called_once()

                stop_res = arena_plugin.handle("arena_stop", {})
                self.assertEqual(stop_res, {"ok": True, "stopped": ["arena", "tunnel"]})
                fake_proc.terminate.assert_called_once()
                fake_proc.wait.assert_called_once()
                fake_tunnel.terminate.assert_called_once()
                fake_tunnel.kill.assert_called_once()
                self.assertTrue(fake_tunnel.stdout.closed)


class TestVolumeControlBackends(unittest.TestCase):
    def test_darwin_pactl_amixer_clamping_and_validation(self):
        ok_proc = subprocess.CompletedProcess([], 0, stdout="55\n", stderr="")
        with mock.patch("platform.system", return_value="Darwin"), mock.patch.object(vol_plugin, "_run", return_value=ok_proc) as run_mock:
            self.assertEqual(vol_plugin.handle("vol_get", {}), {"ok": True, "volume_percent": 55})
            set_hi = vol_plugin.handle("vol_set", {"percent": 150})
            self.assertTrue(set_hi["ok"])
            self.assertEqual(set_hi["volume_percent"], 100)
            self.assertTrue(set_hi["clamped"])
            self.assertIn("100", run_mock.call_args[0][0][-1])
            set_lo = vol_plugin.handle("vol_set", {"percent": -20})
            self.assertTrue(set_lo["ok"])
            self.assertEqual(set_lo["volume_percent"], 0)
            self.assertTrue(set_lo["clamped"])
            set_mid = vol_plugin.handle("vol_set", {"percent": 60})
            self.assertTrue(set_mid["ok"])
            self.assertFalse(set_mid["clamped"])

        for bad in ("loud", True, None):
            self.assertFalse(vol_plugin.handle("vol_set", {"percent": bad})["ok"])
            self.assertFalse(vol_plugin.handle("vol_adjust", {"delta": bad})["ok"])
        self.assertFalse(vol_plugin.handle("vol_get", {"extra": 1})["ok"])
        self.assertFalse(vol_plugin.handle("vol_set", {})["ok"])
        self.assertFalse(vol_plugin.handle("vol_set", {"percent": 50, "extra": 1})["ok"])
        self.assertFalse(vol_plugin.handle("vol_adjust", {})["ok"])
        self.assertFalse(vol_plugin.handle("vol_adjust", {"delta": 5, "extra": 1})["ok"])

        pactl_out = subprocess.CompletedProcess([], 0, stdout="Volume: front-left: 42%", stderr="")
        with mock.patch("platform.system", return_value="Linux"), mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/pactl" if x == "pactl" else None), mock.patch.object(vol_plugin, "_run", return_value=pactl_out):
            self.assertEqual(vol_plugin.puppy_get_volume()["volume_percent"], 42)
            self.assertEqual(vol_plugin.puppy_set_volume(60)["backend"], "pactl")

        amixer_out = subprocess.CompletedProcess([], 0, stdout="Mono: Playback 12 [73%] [on]", stderr="")
        with mock.patch("platform.system", return_value="Linux"), mock.patch("shutil.which", side_effect=lambda x: "/usr/bin/amixer" if x == "amixer" else None), mock.patch.object(vol_plugin, "_run", return_value=amixer_out):
            self.assertEqual(vol_plugin.puppy_get_volume()["volume_percent"], 73)
            self.assertTrue(vol_plugin.puppy_set_volume(30)["backend"].startswith("amixer:"))

        with mock.patch("platform.system", return_value="Linux"), mock.patch("shutil.which", return_value=None):
            self.assertFalse(vol_plugin.puppy_get_volume()["ok"])
            self.assertFalse(vol_plugin.puppy_set_volume(50)["ok"])
            self.assertFalse(vol_plugin.puppy_adjust_volume(10)["ok"])
            self.assertFalse(vol_plugin.handle("bad_vol", {})["ok"])


class TestBackendsAndFactory(unittest.TestCase):
    def test_mock_backend_full_api_and_pose_validation(self):
        b = MockRobotBackend()
        self.assertTrue(b.run_action("sit")["success"])
        self.assertEqual(b.posture, "sit")
        with self.assertRaises(ValueError):
            b.run_action("fly_to_moon")

        self.assertTrue(b.move("forward", 1.0, 5.0)["success"])
        with self.assertRaises(ValueError):
            b.move("sideways")
        with self.assertRaises(ValueError):
            b.move("forward", math.nan, 1.0)
        with self.assertRaises(ValueError):
            b.move("forward", -1.0, 1.0)

        pose = b.set_pose(roll=1.0, pitch=-2.0, height=-11.0, run_time=500)
        self.assertEqual(pose["pose"]["height"], -11.0)
        with self.assertRaises(ValueError):
            b.set_pose(roll=float("nan"))
        with self.assertRaises(ValueError):
            b.set_pose(pitch=float("inf"))
        with self.assertRaises(ValueError):
            b.set_pose(run_time=-10)

        self.assertTrue(b.go_home()["success"])
        self.assertEqual(b.posture, "stand")
        self.assertTrue(b.speak("woof", "happy")["success"])
        emo = b.express_emotion("excited")
        self.assertEqual(emo["action"], "boxing")
        with self.assertRaises(ValueError):
            b.express_emotion("confused_alien")
        st = b.get_status()
        self.assertEqual(st["last_spoken_text"], "woof")
        self.assertIn("boxing", st["action_history"])

    def test_create_backend_modes_and_invalid_wait_env(self):
        with mock.patch.dict(os.environ, {"OPENPAWPI_BACKEND": "mock"}):
            self.assertIsInstance(create_backend(), MockRobotBackend)
        for bad_wait in ("0", "not-a-number", "-5", "nan"):
            with mock.patch.dict(os.environ, {"OPENPAWPI_BACKEND": "auto", "OPENPAWPI_ROSBRIDGE_WAIT_S": bad_wait}):
                with mock.patch("mcp_server.backends.ROS2RobotBackend", side_effect=RuntimeError("no ros2")), \
                     mock.patch("mcp_server.backends.RosbridgeRobotBackend", side_effect=RuntimeError("no bridge")), \
                     mock.patch("sys.platform", "darwin"):
                    self.assertIsInstance(create_backend(), MockRobotBackend)


class TestFastPathSafetyAndNotifier(unittest.TestCase):
    def test_fast_path_modes_en_replies_and_boundary_safety(self):
        self.assertIsNone(match_mode_switch(""))
        self.assertEqual(match_mode_switch("exit ar mode"), "companion")
        self.assertEqual(match_mode_switch("ar mode"), "ar_arena")
        self.assertEqual(match_mode_switch("remote mode"), "stock_remote")
        self.assertIsNone(match_mode_switch("car model"))

        with mock.patch.dict(os.environ, {"OPENPAWPI_LANG": "en"}):
            act = match_fast_action("Hey PawPi, sit down!")
            self.assertIsNotNone(act)
            self.assertEqual(act.reply, "Sitting down!")
            # Substrings inside larger English words must NOT false-trigger
            self.assertIsNone(match_fast_action("this"))
            self.assertIsNone(match_fast_action("situation"))
            self.assertIsNone(match_fast_action("standing by"))

            see = match_fast_action("what do you see?")
            self.assertEqual(see.tool, "puppy_see")
            self.assertIn("English", see.arguments["question"])
            face = match_fast_action("who am i?")
            self.assertEqual(face.tool, "puppy_recognize_person")
            self.assertIsNone(match_fast_action("hey pawpi"))
            self.assertIsNone(match_fast_action("a" * 35))

    def test_safety_guard(self):
        stops = []
        sg = SafetyGuard(lambda: stops.append(1), min_obstacle_m=0.3)
        self.assertFalse(sg.check_obstacle(True)["triggered"])
        self.assertFalse(sg.check_obstacle(float("nan"))["triggered"])
        self.assertFalse(sg.check_obstacle(-0.1)["triggered"])
        self.assertFalse(sg.check_obstacle(0.8)["triggered"])
        hit = sg.check_obstacle(0.15)
        self.assertTrue(hit["triggered"])
        self.assertEqual(hit["reason"], "obstacle")
        self.assertFalse(sg.check_cliff(False)["triggered"])
        self.assertEqual(sg.check_cliff("false")["reason"], "invalid_sensor")  # type: ignore[arg-type]
        self.assertEqual(sg.check_cliff(None)["reason"], "invalid_sensor")  # type: ignore[arg-type]
        self.assertEqual(sg.check_cliff(1)["reason"], "invalid_sensor")  # type: ignore[arg-type]
        self.assertTrue(sg.check_cliff(True)["triggered"])
        self.assertEqual(len(stops), 2)

    def test_notifier_ssrf_guard_and_battery_monitor(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENPAWPI_FEISHU_WEBHOOK", None)
            os.environ.pop("OPENPAWPI_WEBHOOK_URL", None)
            self.assertFalse(send_webhook_notification("hi"))

        # Blocked SSRF / non-HTTPS / untrusted URLs
        for unsafe_url in (
            "http://127.0.0.1:8090/api/mode",
            "https://169.254.169.254/latest/meta-data/",
            "https://localhost/hook",
            "https://evil.example.com/hook",
            "http://open.feishu.cn/open-apis/bot/v2/hook/abc",
        ):
            self.assertFalse(send_webhook_notification("alert", webhook_url=unsafe_url))

        for url, key in [
            ("https://open.feishu.cn/open-apis/bot/v2/hook/abc", "msg_type"),
            ("https://discord.com/api/webhooks/123/abc", "content"),
            ("https://hooks.slack.com/services/T/B/X", "text"),
        ]:
            fake_opener = mock.MagicMock()
            fake_opener.open.return_value = _FakeHTTPResp({}, status=200)
            with mock.patch("urllib.request.build_opener", return_value=fake_opener):
                self.assertTrue(send_webhook_notification("alert", webhook_url=url))
                body = json.loads(fake_opener.open.call_args[0][0].data.decode())
                self.assertIn(key, body)

        fake_fail_opener = mock.MagicMock()
        fake_fail_opener.open.side_effect = OSError("net err")
        with mock.patch("urllib.request.build_opener", return_value=fake_fail_opener):
            self.assertFalse(send_webhook_notification("alert", webhook_url="https://hooks.slack.com/services/T/B/X"))

        mon = BatteryAlertMonitor(low_voltage=7.3, critical_voltage=7.0, cooldown_s=60.0)
        self.assertIsNone(mon.check(0.0, now=10.0))
        self.assertIsNone(mon.check(8.0, now=10.0))
        self.assertIsNone(mon.check(float("nan"), now=10.0))
        self.assertIsNone(mon.check(float("inf"), now=10.0))
        # Failed webhook delivery must not engage cooldown
        with mock.patch("autonomy.notifier.send_webhook_notification", return_value=False):
            self.assertIsNotNone(mon.check(7.2, now=50.0))
            self.assertEqual(mon._last_alert_at, 0.0)
        with mock.patch("autonomy.notifier.send_webhook_notification", return_value=True) as sw:
            msg_low = mon.check(7.2, now=100.0)
            self.assertIn("偏低", msg_low)
            self.assertIsNone(mon.check(6.9, now=120.0))  # cooldown active
            msg_crit = mon.check(6.9, now=200.0)
            self.assertIn("紧急", msg_crit)
            self.assertEqual(sw.call_count, 2)


class TestSkillsCLIAndSrcCore(unittest.TestCase):
    def test_skills_loader_cli_parses_json_and_tracks_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(__file__).resolve().parents[1]
            joke_dir = str(root / "workspace" / "skills" / "daily_joke")

            def run_cli(argv):
                buf = io.StringIO()
                with mock.patch.object(sys, "argv", argv), mock.patch("sys.stdout", buf):
                    skills_cli.main()
                return json.loads(buf.getvalue())

            val_out = run_cli(["prog", "--workspace", tmp, "validate", joke_dir])
            self.assertEqual(val_out["id"], "daily_joke")

            inst_out = run_cli(["prog", "--workspace", tmp, "install", joke_dir])
            self.assertEqual(inst_out["id"], "daily_joke")
            self.assertTrue((Path(tmp) / "skills" / "daily_joke" / "skill.json").is_file())

            list_out = run_cli(["prog", "--workspace", tmp, "list"])
            self.assertIn("daily_joke", [s["id"] for s in list_out])

            rem_out = run_cli(["prog", "--workspace", tmp, "remove", "daily_joke"])
            self.assertTrue(rem_out.get("removed", True))
            self.assertFalse((Path(tmp) / "skills" / "daily_joke").exists())

    def test_memory_system_import_export_and_personality_and_platform(self):
        mem_mod = _load_standalone("src/core/memory.py", "_test_src_core_memory")
        pers_mod = _load_standalone("src/core/personality.py", "_test_src_core_personality")
        Memory, MemorySystem, MemoryType = mem_mod.Memory, mem_mod.MemorySystem, mem_mod.MemoryType
        PersonalityEngine = pers_mod.PersonalityEngine

        with tempfile.TemporaryDirectory() as tmp:
            db1 = str(Path(tmp) / "mem1.db")
            db2 = str(Path(tmp) / "mem2.db")
            export_path = str(Path(tmp) / "export.json")
            ms = MemorySystem(db_path=db1)
            m1 = ms.remember("Andy likes robotics", MemoryType.PREFERENCE, person="Andy", importance=9)
            m2 = ms.remember("Played fetch today", MemoryType.EVENT, person="Andy", importance=6)
            self.assertEqual(len(ms.recall("robotics")), 1)
            self.assertEqual(len(ms.get_person_memories("Andy")), 2)
            self.assertEqual(len(ms.get_all_memories()), 2)
            self.assertEqual(Memory.from_dict(m1.to_dict()).content, "Andy likes robotics")
            ms.export_memories(export_path)
            ms.forget(m2.id)
            self.assertEqual(len(ms.get_all_memories()), 1)

            # Verify import_memories actually commits and persists into a fresh DB
            ms2 = MemorySystem(db_path=db2)
            ms2.import_memories(export_path)
            self.assertEqual(len(ms2.get_all_memories()), 2)
            self.assertEqual(len(ms2.recall("robotics")), 1)

        pe = PersonalityEngine()
        self.assertEqual(pe.detect_emotion("好开心谢谢"), "happy")
        self.assertEqual(pe.detect_emotion("为什么会这样？"), "curious")
        # Default emotion when no keywords match is pe.default_emotion ("happy")
        self.assertEqual(pe.detect_emotion(""), pe.default_emotion)
        self.assertEqual(pe.detect_emotion_and_action("晚安休息了"), ("sleepy", "lie_down"))
        self.assertEqual(pe.get_emotion_action("unknown"), "stand")
        self.assertIn("早上好", pe.get_greeting("Andy", "morning"))
        self.assertIn("晚上好", pe.get_greeting(None, "evening"))
        self.assertTrue(pe.get_farewell())
        self.assertTrue(pe.get_confused_response())

        with mock.patch("platform.system", return_value="Windows"), mock.patch("platform.machine", return_value="x86_64"):
            with self.assertRaises(RuntimeError):
                paw_platform.get_platform()
        self.assertIsInstance(paw_platform.is_raspberry_pi(), bool)


if __name__ == "__main__":
    unittest.main()
