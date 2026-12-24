"""OpenPawPi Mode B: Hands-Free VAD + Multi-Wake-Word Daemon (dynamic IDENTITY.md name support)."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shlex
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Iterable, List, Optional

from .__main__ import play_thinking_chime, speak_local
from .dog_sounds import play_dog_sfx
from .fast_path import match_fast_action, match_mode_switch
from .fast_tts import AUDIO_PLAY_LOCK
from .local_stt import transcribe_wav_local
from .mic_input import build_direct_audio_content, encode_wav_bytes, transcribe_wav_gemini
from .mode_manager import ModeManager
from .router import HybridLLMRouter
from .voice_bridge import MCPStdioClient, VoiceBridge
from autonomy.fall_guard import IMUFallGuard
from autonomy.life_engine import LifeEngine
from autonomy.motion_arbiter import MotionArbiter
from autonomy.notifier import BatteryAlertMonitor
from autonomy.wifi_announcer import WiFiAnnouncer

DEFAULT_WAKE_WORDS = (
    "帕皮", "爬皮", "怕皮", "哈皮", "巴皮", "帕比", "哈比", "派皮", "芭比", "巴比", "阿皮", "趴皮", "拍皮", "小狗",
    "爸比", "嘿派", "抛牌", "好牌", "火牌", "合拍", "泡派", "跑派", "炮派",
    "pawpi", "pawpy", "pawpie", "paw pie", "paw-pie", "pop pie", "pa pie", "pape", "papie",
    "papi", "pappy", "papy", "puppy", "pupy", "poppy", "popppy", "popy", "popi", "popey",
    "boby", "bobby", "babi", "baby", "pabi", "pobi", "happy", "habi", "papa", "папа",
    "hey pawpi", "hey puppy", "hi puppy", "hey happy", "hey pape", "hey paw",
    "hey popy", "hey boby", "hey bobby", "open paw", "open pawpi",
)
SLEEP_WORDS = (
    "休息", "睡觉", "去睡觉", "休眠", "闭嘴", "安静", "退下", "晚安", "拜拜", "再见",
    "go to sleep", "sleep mode", "standby", "rest", "good night", "bye",
)
ECHO_NOISE_WORDS = {"yeah", "what", "oh", "uh", "hmm", "um", "ok", "嗯", "哦", "啊", "喂", "呃"}


def load_wake_words(workspace: Path) -> List[str]:
    """Load default wake words + dynamic dog name from workspace/IDENTITY.md + env overrides."""
    words = [w.lower() for w in DEFAULT_WAKE_WORDS]
    env_extra = os.getenv("OPENPAWPI_WAKE_WORDS", "")
    if env_extra:
        words.extend(w.strip().lower() for w in env_extra.split(",") if w.strip())
    identity_file = Path(workspace) / "IDENTITY.md"
    if identity_file.is_file():
        txt = identity_file.read_text(encoding="utf-8", errors="ignore")
        for pat in (
            r"(?i)\*\*Name\*\*:\s*([^\n\r(]+)",
            r"(?i)^Name:\s*([^\n\r(]+)",
            r"(?i)\*\*Nicknames?\*\*:\s*([^\n\r(]+)",
            r"(?i)^Nicknames?:\s*([^\n\r(]+)",
            r"(?:名字|小名|昵称)[:：]\s*([^\n\r(]+)",
        ):
            for m in re.finditer(pat, txt, re.M):
                for raw_name in re.split(r"[,，、/]", m.group(1)):
                    name = raw_name.strip().strip("*`\"' ")
                    if name and len(name) <= 24:
                        words.append(name.lower())
    # Deduplicate preserving order
    seen = set()
    out: List[str] = []
    for w in words:
        if w and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def load_person_greeting(workspace: Path, name: str) -> dict:
    """Look up a custom greeting + action for `name` in workspace/greetings.json (case-insensitive)."""
    target = (name or "").strip().lower()
    if not target:
        return {}
    path = Path(workspace) / "greetings.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        for k, v in data.items():
            if str(k).strip().lower() == target and isinstance(v, dict):
                return {
                    "reply": str(v.get("reply", "")).strip(),
                    "action": str(v.get("action", "")).strip(),
                    "lang": str(v.get("lang", "")).strip().lower(),
                }
    except Exception:
        return {}
    return {}


def resolve_reply_lang(workspace: Path, speaker_name: str = "", transcript: str = "") -> str:
    """Choose 'zh' or 'en' based on speaker voiceprint preference, else match spoken language."""
    if speaker_name:
        pref = load_person_greeting(workspace, speaker_name).get("lang", "")
        if pref.startswith("zh"):
            return "zh"
        if pref.startswith("en"):
            return "en"
    if re.search(r"[\u4e00-\u9fff]", transcript or ""):
        return "zh"
    if re.search(r"[A-Za-z]", transcript or ""):
        return "en"
    return "en" if os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en") else "zh"


def matches_wake_word(transcript: str, wake_words: Iterable[str]) -> bool:
    low = (transcript or "").strip().lower()
    if not low:
        return False
    return any(w in low for w in wake_words if w)


def matches_sleep_word(transcript: str) -> bool:
    low = (transcript or "").strip().lower()
    return any(w in low for w in SLEEP_WORDS)


def _pcm_rms(chunk: bytes) -> float:
    n = len(chunk) // 2
    if n <= 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", chunk[: n * 2])
    return math.sqrt(sum(s * s for s in samples) / n)


def record_vad_utterance(
    sample_rate: int = 16000,
    energy_threshold: float = 115.0,
    silence_seconds: float = 0.65,
    short_silence_seconds: float = 0.35,
    max_seconds: float = 10.0,
    wait_timeout: float = 30.0,
) -> bytes:
    """Hands-free VAD with 0.4s pre-roll + dynamic fast-cut (0.35s for short commands, 0.65s for long queries)."""
    from collections import deque
    import sounddevice

    block_ms = 100
    block_frames = int(sample_rate * block_ms / 1000)
    pre_roll: deque[bytes] = deque(maxlen=4)  # 400ms pre-roll
    chunks: List[bytes] = []
    speaking = False
    started_at = 0.0
    last_voice_at = 0.0
    wait_start = time.monotonic()

    with sounddevice.RawInputStream(samplerate=sample_rate, channels=1, dtype="int16", blocksize=block_frames) as stream:
        while True:
            data, _ = stream.read(block_frames)
            raw = bytes(data)
            now = time.monotonic()
            rms = _pcm_rms(raw)
            if not speaking:
                pre_roll.append(raw)
                if rms >= energy_threshold:
                    speaking = True
                    started_at = now
                    last_voice_at = now
                    chunks.extend(pre_roll)
                elif now - wait_start >= wait_timeout:
                    return b""
            else:
                chunks.append(raw)
                if rms >= energy_threshold * 0.7:
                    last_voice_at = now
                speech_dur = now - started_at
                eff_silence = short_silence_seconds if speech_dur < 1.8 else silence_seconds
                if (now - last_voice_at >= eff_silence) or (speech_dur >= max_seconds):
                    break

    pcm = b"".join(chunks)
    if len(pcm) < int(sample_rate * 2 * 0.25):
        return b""
    return encode_wav_bytes(pcm, sample_rate)


def _transcribe_best(wav: bytes, router: HybridLLMRouter) -> tuple[str, str]:
    """Prefer offline Sherpa-ONNX SenseVoice-Small (~150ms, zero network), fallback to Gemini STT."""
    local_txt, local_ms = transcribe_wav_local(wav)
    if local_txt:
        return local_txt, f"local:{local_ms}ms"
    if router.gemini_key and not router.force_offline:
        txt, _ = transcribe_wav_gemini(wav, router.gemini_key)
        return txt, "gemini"
    return "", "none"


def main():
    parser = argparse.ArgumentParser(description="OpenPawPi Mode B: Hands-Free Wake-Word Daemon")
    parser.add_argument("--backend", choices=["mock", "ros2", "auto"], default="auto")
    parser.add_argument("--tts", action="store_true", default=True)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--active-timeout", type=float, default=30.0)
    parser.add_argument("--vad-threshold", type=float, default=115.0)
    parser.add_argument("--chat-port", type=int, default=int(os.getenv("OPENPAWPI_CHAT_PORT", "8090")))
    args = parser.parse_args()

    workspace = Path(__file__).resolve().parents[1] / "workspace"
    router = HybridLLMRouter(force_offline=args.offline)
    from audio.voice_registry import VoiceRegistry
    voice_registry = VoiceRegistry(workspace / "voices")

    print(f"[openpawpi-mode-b] standby wake_words={load_wake_words(workspace)}", flush=True)
    active = False
    battery_monitor = BatteryAlertMonitor(low_voltage=7.3, critical_voltage=7.0, cooldown_s=600.0)

    def _check_and_announce_battery(mcp_client):
        try:
            st = mcp_client.call("puppy_get_status", {})
            v = float(st.get("battery_v", 0.0)) if isinstance(st, dict) else 0.0
            alert = battery_monitor.check(v)
            if alert:
                print(f"[openpawpi-mode-b] BATTERY ALERT: {alert}", flush=True)
                if args.tts:
                    speak_local(alert)
            if 0.5 < v < 6.85 and os.getenv("OPENPAWPI_AUTO_SHUTDOWN", "0") == "1" and sys.platform.startswith("linux"):
                from autonomy.notifier import send_webhook_notification
                send_webhook_notification(f"🛑 帕皮电量已低于 6.85V（{v:.2f}V），正在执行安全关机以保护锂电池与 SD 卡！")
                if args.tts:
                    speak_local("汪，我真的没电啦，现在安全关机保护自己，充好电再叫我哦！")
                import subprocess as _sp
                _sp.run(["sudo", "shutdown", "-h", "now"], check=False)
        except Exception:
            pass

    with MCPStdioClient(backend=args.backend) as mcp:
        tools = mcp.tools()
        bridge = VoiceBridge(
            router=router,
            tool_executor=mcp.call,
            workspace=workspace,
            speaker=(lambda msg: speak_local(msg)) if args.tts else print,
        )
        def _battery_poll_loop():
            while True:
                time.sleep(60.0)
                _check_and_announce_battery(mcp)

        threading.Thread(target=_battery_poll_loop, daemon=True).start()

        # Single-owner MotionArbiter (P0 Safety > P1 User > P2 LifeEngine)
        arbiter = MotionArbiter(
            pose_fn=lambda **kw: mcp.call("puppy_set_pose", kw),
            action_fn=lambda name, *a, **kw: mcp.call("puppy_run_action", {"action_name": name}),
            stop_fn=lambda: mcp.call("puppy_move", {"direction": "stop", "duration": 0.0}),
        )

        # Start 3-State Lifelikeness Engine (Sleepy belly-nap + RGB eyes + ultrasonic petting)
        life = LifeEngine(
            pose_fn=lambda **kw: mcp.call("puppy_set_pose", kw),
            sfx_fn=(lambda name: play_dog_sfx(name)) if args.tts else None,
            speak_fn=(lambda msg: speak_local(msg)) if args.tts else None,
            nap_timeout_s=max(35.0, args.active_timeout + 5.0),
            arbiter=arbiter,
        )
        life.start()

        # Resolve AR Arena launch command (env override or sibling /home/pi/openpawpi-ar-arena)
        def _resolve_ar_cmd() -> Optional[List[str]]:
            env_cmd = os.getenv("OPENPAWPI_AR_CMD", "").strip()
            if env_cmd:
                return shlex.split(env_cmd)
            repo_root = Path(__file__).resolve().parents[1]
            for cand in (Path("/home/pi/openpawpi-ar-arena"), repo_root.parent / "OpenPawPi-AR-Arena", repo_root.parent / "openpawpi-ar-arena"):
                if (cand / "sim_harness" / "mujoco_arena_node.py").is_file():
                    return [
                        "/bin/sh",
                        "-c",
                        (
                            f"cd {shlex.quote(str(cand))} && "
                            f"PYTHONPATH={shlex.quote(str(cand))} "
                            f"OPENPAWPI_BROKER_URL=http://127.0.0.1:{args.chat_port} "
                            f"exec {shlex.quote(sys.executable)} -m sim_harness.mujoco_arena_node --port 8088"
                        ),
                    ]
            return None

        def _stand_upright() -> None:
            try:
                mcp.call("puppy_set_pose", {"roll": 0.0, "pitch": 0.0, "yaw": 0.0, "height": -10.0, "x_shift": 0.0, "run_time": 500})
            except Exception:
                pass

        def _on_enter_companion() -> None:
            life.reacquire_i2c()
            arbiter.set_paused(False)
            life.set_busy(False)
            life.set_eyes("blink_cyan")

        def _on_enter_ar() -> None:
            life.set_busy(True)
            arbiter.set_paused(True)
            _stand_upright()
            life.reacquire_i2c()
            life.set_eyes("wake_cyan")

        def _on_enter_remote() -> None:
            life.set_busy(True)
            arbiter.set_paused(True)
            _stand_upright()
            life.release_i2c()

        def _on_fall_in_ar() -> None:
            arbiter.emergency_stop()
            life.set_eyes("fall_red")

        mode_manager = ModeManager(
            ar_cmd=_resolve_ar_cmd(),
            on_enter_companion=_on_enter_companion,
            on_enter_ar=_on_enter_ar,
            on_enter_remote=_on_enter_remote,
            on_fall_in_ar=_on_fall_in_ar,
        )

        # Start lightweight mobile Web Chat + /api/chat + /api/mode + /api/hw/* + /api/snapshot server
        turn_lock = threading.Lock()
        if args.chat_port > 0:
            try:
                from .web_chat import start_web_chat_server
                start_web_chat_server(
                    port=args.chat_port,
                    mcp=mcp,
                    bridge=bridge,
                    life=life,
                    turn_lock=turn_lock,
                    speaker=(lambda msg: speak_local(msg)) if args.tts else None,
                    mode_manager=mode_manager,
                    eyes_fn=life.set_eyes,
                    sfx_fn=(lambda text: speak_local(text)) if args.tts else None,
                )
                print(f"[openpawpi-mode-b] mobile web chat ready on http://0.0.0.0:{args.chat_port}/", flush=True)
            except OSError as exc:
                print(f"[openpawpi-mode-b] web chat disabled (port {args.chat_port} busy): {exc}", flush=True)

        # Start IMU Fall Protection Guard on Linux/Pi 5 (stops servos & calls for help if tipped > 50 deg)
        if sys.platform.startswith("linux"):
            def _is_en_mode() -> bool:
                return os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
            def _on_fall(tilt_deg: float):
                print(f"[openpawpi-mode-b] FALL DETECTED (tilt={tilt_deg:.1f} deg) -> servos stopped!", flush=True)
                arbiter.emergency_stop()
                if mode_manager.mode == "ar_arena":
                    mode_manager.handle_fall_in_ar()
                life.set_eyes("alert_red")
                if args.tts:
                    speak_local("Oops! I fell! Please help me up!" if _is_en_mode() else "汪！我摔倒啦，已经停住腿了，快扶我起来吧！")
            def _on_recover():
                print("[openpawpi-mode-b] RECOVERED upright!", flush=True)
                arbiter.clear_safety()
                life.set_eyes("happy_green")
                if args.tts:
                    speak_local("Thank you! I'm back on my paws!" if _is_en_mode() else "谢谢扶我起来，我又满血复活啦！")
            IMUFallGuard(on_fall=_on_fall, on_recover=_on_recover).start()
            if args.tts:
                WiFiAnnouncer(speak_fn=speak_local, poll_interval=5.0).start()
            try:
                from autonomy.apriltag_watcher import play_snore_wav, start_apriltag_watcher_for_mcp
                start_apriltag_watcher_for_mcp(
                    mcp,
                    mode_manager=mode_manager,
                    life=life,
                    arbiter=arbiter,
                    speak_fn=(speak_local if args.tts else None),
                    play_snore_fn=(play_snore_wav if args.tts else None),
                )
            except Exception as exc:
                print(f"[AprilTag] watcher init failed: {exc}", flush=True)
        while True:
            try:
                # Never record while our own speaker (petting/fall-guard/TTS) is playing — eliminates self-echo!
                t_wait = time.monotonic()
                with AUDIO_PLAY_LOCK:
                    pass
                if time.monotonic() - t_wait > 0.05:
                    time.sleep(0.3)
                wav = record_vad_utterance(
                    energy_threshold=args.vad_threshold,
                    wait_timeout=args.active_timeout if active else 60.0,
                )
                if not wav:
                    if active:
                        print("[openpawpi-mode-b] 30s silence -> returning to sleepy standby", flush=True)
                        active = False
                        if mode_manager.is_voice_motion_allowed():
                            life.enter_sleepy(play_yawn=True)
                    continue

                wake_words = load_wake_words(workspace)
                if not active:
                    # Standby: prefer ~150ms offline Sherpa-ONNX STT (works 100% offline!), fallback to Gemini
                    transcript, stt_src = _transcribe_best(wav, router)
                    if transcript:
                        print(f"[openpawpi-mode-b] standby heard ({stt_src}): {transcript!r}", flush=True)
                    requested_mode = match_mode_switch(transcript)
                    if requested_mode:
                        print(f"[openpawpi-mode-b] MODE-SWITCH (standby): -> {requested_mode}", flush=True)
                        mode_manager.switch_mode(requested_mode)
                        if args.tts:
                            en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                            speak_local(f"Switched to {requested_mode.replace('_', ' ')} mode!" if en_default else f"已切换到{requested_mode}模式！")
                        continue
                    if not matches_wake_word(transcript, wake_words):
                        continue
                    active = True
                    if mode_manager.is_voice_motion_allowed():
                        life.notify_interaction("wake")
                    play_thinking_chime()
                    print(f"[openpawpi-mode-b] WAKE ({transcript!r})!", flush=True)
                    _check_and_announce_battery(mcp)
                    # If user only said wake word, greet and wait for command; else try <50ms Fast-Path first!
                    fast = match_fast_action(transcript)
                    if fast is not None:
                        if not mode_manager.is_voice_motion_allowed() and fast.tool in ("puppy_move", "puppy_run_action", "puppy_set_pose"):
                            print(f"[openpawpi-mode-b] BLOCKED motion fast-path in {mode_manager.mode}: {fast.tool}", flush=True)
                            if args.tts:
                                en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                                speak_local("Motion is locked in this mode. Say exit AR mode first!" if en_default else "当前模式已锁定动作，说退出AR模式就能切回陪伴模式哦！")
                            continue
                        if not mode_manager.is_camera_allowed() and fast.tool in ("puppy_see", "puppy_recognize_person"):
                            print(f"[openpawpi-mode-b] BLOCKED camera fast-path in {mode_manager.mode}: {fast.tool}", flush=True)
                            if args.tts:
                                en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                                owner_en = "AR Arena" if mode_manager.mode == "ar_arena" else "Stock Remote App"
                                owner_zh = "AR 游戏" if mode_manager.mode == "ar_arena" else "原厂遥控 App"
                                speak_local(f"My camera is busy in {owner_en}. Switch back to companion mode first!" if en_default else f"摄像头正在给{owner_zh}用，切回陪伴模式再看你哦！")
                            continue
                        print(f"[openpawpi-mode-b] FAST-PATH: {fast.tool}({fast.arguments})", flush=True)
                        life.set_busy(True)
                        try:
                            if args.tts:
                                threading.Thread(target=speak_local, args=(fast.reply,), daemon=True).start()
                            if fast.tool == "puppy_run_action":
                                arbiter.run_user_action(str(fast.arguments.get("action_name", "")))
                            else:
                                mcp.call(fast.tool, fast.arguments)
                        finally:
                            life.set_busy(False)
                        continue
                    if len(transcript.strip()) <= 22:
                        spoke_zh = bool(re.search(r"[\u4e00-\u9fff]", transcript))
                        en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                        greet = "汪！我在呢，请说！" if (spoke_zh and not en_default) else ("Woof! I'm here, what's up?" if (not spoke_zh or en_default) else "汪！我在呢，请说！")
                        speak_local(greet)
                        continue
                    en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                    user_payload = f"[Reply strictly in 1 short cheerful English sentence] {transcript}" if en_default else transcript
                else:
                    match = voice_registry.recognize(wav)
                    speaker_prefix = ""
                    speaker_name = ""
                    if match.get("recognized"):
                        speaker_name = str(match["name"])
                        speaker_prefix = f"[Speaker: {speaker_name}, role: {match.get('role', 'guest')}] "
                    transcript, stt_src = _transcribe_best(wav, router)
                    clean_t = (transcript or "").strip(".,!?。！？，、 \t")
                    low_t = clean_t.lower()
                    _SELF_ECHO_FRAGMENTS = (
                        "surprised me", "back on my paw", "back on my pause",
                        "feels so nice", "love head pat", "love head pad", "keep petting",
                        "tipped over", "servos stopped", "pick me up",
                        "what's up", "my wonderful owner", "i'm here",
                    )
                    if len(clean_t) < 2 or low_t in ECHO_NOISE_WORDS or low_t in ("the", "a", "i", "it", "uh", "um", "oh") or any(f in low_t for f in _SELF_ECHO_FRAGMENTS):
                        continue
                    if transcript:
                        print(f"[openpawpi-mode-b] active heard ({stt_src}): {transcript!r}", flush=True)
                        if matches_sleep_word(transcript):
                            active = False
                            en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                            if mode_manager.is_voice_motion_allowed():
                                life.enter_sleepy(play_yawn=True)
                                speak_local("Okay, taking a quick nap! Call me anytime!" if en_default else "好的，我先趴着休息啦，有事随时叫我！")
                            else:
                                speak_local("I'm still in game mode — say exit AR mode when you want me to rest!" if en_default else "我现在还在游戏模式呢，想让我休息的话先说退出 AR 模式哦！")
                            continue
                        requested_mode = match_mode_switch(transcript)
                        if requested_mode:
                            print(f"[openpawpi-mode-b] MODE-SWITCH: -> {requested_mode}", flush=True)
                            mode_manager.switch_mode(requested_mode)
                            if args.tts:
                                en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                                speak_local(f"Switched to {requested_mode.replace('_', ' ')} mode!" if en_default else f"已切换到{requested_mode}模式！")
                            continue
                        if mode_manager.is_voice_motion_allowed():
                            life.notify_interaction("thinking")
                        fast = match_fast_action(transcript)
                        if fast is not None:
                            if not mode_manager.is_voice_motion_allowed() and fast.tool in ("puppy_move", "puppy_run_action", "puppy_set_pose"):
                                print(f"[openpawpi-mode-b] BLOCKED motion fast-path in {mode_manager.mode}: {fast.tool}", flush=True)
                                if args.tts:
                                    en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                                    speak_local("Motion is locked in this mode. Say exit AR mode first!" if en_default else "当前模式已锁定动作，说退出AR模式就能切回陪伴模式哦！")
                                continue
                            if not mode_manager.is_camera_allowed() and fast.tool in ("puppy_see", "puppy_recognize_person"):
                                print(f"[openpawpi-mode-b] BLOCKED camera fast-path in {mode_manager.mode}: {fast.tool}", flush=True)
                                if args.tts:
                                    en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                                    owner_en = "AR Arena" if mode_manager.mode == "ar_arena" else "Stock Remote App"
                                    owner_zh = "AR 游戏" if mode_manager.mode == "ar_arena" else "原厂遥控 App"
                                    speak_local(f"My camera is busy in {owner_en}. Switch back to companion mode first!" if en_default else f"摄像头正在给{owner_zh}用，切回陪伴模式再看你哦！")
                                continue
                            print(f"[openpawpi-mode-b] FAST-PATH: {fast.tool}({fast.arguments})", flush=True)
                            life.set_busy(True)
                            try:
                                if fast.tool == "puppy_recognize_person":
                                    raw_res = mcp.call(fast.tool, fast.arguments)
                                    res = raw_res
                                    if isinstance(raw_res, dict) and isinstance(raw_res.get("content"), list) and raw_res["content"]:
                                        txt = raw_res["content"][0].get("text", "") if isinstance(raw_res["content"][0], dict) else ""
                                        try:
                                            res = json.loads(txt)
                                        except Exception:
                                            pass
                                    en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                                    custom_action = ""
                                    if isinstance(res, dict) and res.get("matched") and res.get("name"):
                                        name = res["name"]
                                        life.set_eyes("happy_green")
                                        custom = load_person_greeting(workspace, name)
                                        reply = custom.get("reply") or (f"Woof! You are {name}! Good to see you!" if en_default else f"汪！你是{name}呀，好开心见到你！")
                                        custom_action = custom.get("action", "")
                                    else:
                                        stranger = load_person_greeting(workspace, "_stranger")
                                        if stranger:
                                            life.set_eyes("curious_yellow")
                                            reply = stranger.get("reply") or "汪！"
                                            custom_action = stranger.get("action", "")
                                        else:
                                            reply = "Hmm, lean a little closer so I can see your face!" if en_default else "嗯，再靠近一点让我看清你的脸吧！"
                                    print(reply, flush=True)
                                    if args.tts:
                                        if custom_action:
                                            threading.Thread(target=speak_local, args=(reply,), daemon=True).start()
                                        else:
                                            speak_local(reply)
                                    if custom_action and mode_manager.is_voice_motion_allowed():
                                        arbiter.run_user_action(custom_action)
                                elif fast.tool == "puppy_see":
                                    raw_res = mcp.call(fast.tool, fast.arguments)
                                    res = raw_res
                                    if isinstance(raw_res, dict) and isinstance(raw_res.get("content"), list) and raw_res["content"]:
                                        txt = raw_res["content"][0].get("text", "") if isinstance(raw_res["content"][0], dict) else ""
                                        try:
                                            res = json.loads(txt)
                                        except Exception:
                                            pass
                                    en_default = os.getenv("OPENPAWPI_LANG", "zh").strip().lower().startswith("en")
                                    desc = str(res.get("description") or res.get("error") or "").strip() if isinstance(res, dict) else str(res or "").strip()
                                    reply = desc or ("I'm looking around!" if en_default else "我正在四处张望呢！")
                                    print(reply, flush=True)
                                    if args.tts:
                                        speak_local(reply)
                                else:
                                    if args.tts and fast.reply:
                                        threading.Thread(target=speak_local, args=(fast.reply,), daemon=True).start()
                                    if fast.tool == "puppy_run_action":
                                        arbiter.run_user_action(str(fast.arguments.get("action_name", "")))
                                    else:
                                        mcp.call(fast.tool, fast.arguments)
                            finally:
                                life.set_busy(False)
                                if mode_manager.is_voice_motion_allowed():
                                    life.notify_interaction("ready")
                            continue
                    if router.gemini_key and not router.force_offline and getattr(router, "supports_direct_audio", False) and not transcript:
                        user_payload = build_direct_audio_content(wav, speaker_prefix)
                    else:
                        if not transcript:
                            continue
                        reply_lang = resolve_reply_lang(workspace, speaker_name=speaker_name, transcript=transcript)
                        lang_hint = (
                            "[Reply strictly in 1 short cheerful English sentence] "
                            if reply_lang == "en"
                            else "[请用一句简短活泼的普通话中文回复] "
                        )
                        user_payload = f"{lang_hint}{speaker_prefix}{transcript}"

                play_thinking_chime()
                with turn_lock:
                    life.set_busy(True)
                    try:
                        tools = mcp.tools()
                        if not mode_manager.is_voice_motion_allowed():
                            tools = [t for t in (tools or []) if t.get("name") not in ("puppy_move", "puppy_run_action", "puppy_set_pose", "puppy_see", "puppy_recognize_person")]
                        bridge.run_turn(user_payload, tools=tools)
                    finally:
                        if mode_manager.is_voice_motion_allowed():
                            life.set_busy(False)
                            if active:
                                life.notify_interaction("ready")
            except (EOFError, KeyboardInterrupt):
                break
            except Exception as exc:
                print(f"[openpawpi-mode-b] error (continuing): {exc}", file=sys.stderr)
                time.sleep(0.5)


if __name__ == "__main__":
    main()
