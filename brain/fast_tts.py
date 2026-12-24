"""Ultra-low-latency local TTS: 0ms WAV phrase cache + offline Piper ONNX TTS (~150ms on Pi 5)."""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import wave
from pathlib import Path
from typing import Iterable, Optional

# Global reentrant speaker lock so main voice, FallGuard, BatteryAlert, and SFX never talk over each other!
AUDIO_PLAY_LOCK = threading.RLock()

DEFAULT_CACHE_DIR = Path(__file__).resolve().parents[1] / "workspace" / "audio" / "tts_cache"
DEFAULT_PIPER_DIR = Path(__file__).resolve().parents[1] / "workspace" / "models" / "piper"
DEFAULT_KOKORO_DIR = Path(__file__).resolve().parents[1] / "workspace" / "models" / "kokoro-int8-multi-lang-v1_1"
DEFAULT_LEADING_SILENCE_MS = 250
DEFAULT_KOKORO_SID_EN = 0
DEFAULT_KOKORO_SID_ZH = 50
DEFAULT_EDGE_VOICE_ZH = "zh-CN-YunxiaNeural"
DEFAULT_EDGE_VOICE_EN = "en-US-BrianMultilingualNeural"

_KOKORO_TTS = None
_KOKORO_LOCK = threading.Lock()

PREWARM_PHRASES = (
    "Wi-Fi connected!",
    "Hotspot connected!",
    "汪！我在呢，请说！",
    "好的，我先趴着休息啦，有事随时叫我！",
    "站好啦！",
    "好嘞，坐下啦！",
    "趴好啦！",
    "来啦，往前走！",
    "倒车请注意！",
    "左转！",
    "右转！",
    "已停住！",
    "哈喽，挥挥手！",
    "握手好朋友！",
    "汪，鞠个躬！",
    "收到！",
    "声音调大啦！",
    "声音调小啦！",
    "汪！我摔倒啦，已经停住腿了，快扶我起来吧！",
    "谢谢扶我起来，我又满血复活啦！",
)


def _clean_text(text: str) -> str:
    cleaned = re.sub(r"[\*`_~#\[\]（）()【】<>]", " ", text or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _normalize_kokoro_text(text: str) -> str:
    """Normalize English terms missing from Kokoro's lexicon (e.g. 'WiFi' -> 'Wi-Fi')."""
    return re.sub(r"\bwifi\b", "Wi-Fi", text, flags=re.IGNORECASE)


def _select_kokoro_sid(text: str, sid: Optional[int] = None) -> int:
    """Choose a native English Kokoro speaker for pure English text and Chinese speaker otherwise."""
    if sid is not None:
        return int(sid)
    is_zh = bool(re.search(r"[\u4e00-\u9fff]", text or ""))
    if is_zh:
        return int(os.getenv("OPENPAWPI_KOKORO_SID", str(DEFAULT_KOKORO_SID_ZH)))
    return int(os.getenv("OPENPAWPI_KOKORO_SID_EN", str(DEFAULT_KOKORO_SID_EN)))


def pad_wav_leading_silence(wav_path: Path, leading_silence_ms: int = DEFAULT_LEADING_SILENCE_MS) -> bool:
    """Prepend silence to a PCM WAV file so USB/BT audio sinks never clip the opening syllable."""
    if leading_silence_ms <= 0 or not wav_path.is_file():
        return False
    try:
        with wave.open(str(wav_path), "rb") as rf:
            params = rf.getparams()
            frames = rf.readframes(params.nframes)
        pad_frames = int(params.framerate * (leading_silence_ms / 1000.0))
        if pad_frames <= 0:
            return True
        silence = b"\x00" * (pad_frames * params.nchannels * params.sampwidth)
        tmp_path = wav_path.with_suffix(wav_path.suffix + ".padtmp")
        with wave.open(str(tmp_path), "wb") as wf:
            wf.setparams(params)
            wf.writeframes(silence + frames)
        tmp_path.replace(wav_path)
        return True
    except (OSError, wave.Error):
        return False


def synthesize_edge_wav(
    text: str,
    out_wav: Path,
    leading_silence_ms: int = DEFAULT_LEADING_SILENCE_MS,
    runner=subprocess.run,
) -> bool:
    """Synthesize a crisp neural WAV via Edge-TTS + ffmpeg with optional leading silence padding."""
    cleaned = _clean_text(text)
    if not cleaned:
        return False
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False
    try:
        import edge_tts  # type: ignore
    except ImportError:
        return False

    is_zh = bool(re.search(r"[\u4e00-\u9fff]", cleaned))
    voice = (
        os.getenv("OPENPAWPI_TTS_VOICE_ZH", DEFAULT_EDGE_VOICE_ZH)
        if is_zh
        else os.getenv("OPENPAWPI_TTS_VOICE_EN", DEFAULT_EDGE_VOICE_EN)
    )
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp3 = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            tmp_mp3 = tf.name

        async def _save():
            await edge_tts.Communicate(cleaned, voice=voice).save(tmp_mp3)

        asyncio.run(_save())
        runner(
            [ffmpeg_bin, "-y", "-loglevel", "quiet", "-i", tmp_mp3, "-ar", "24000", "-ac", "1", str(out_wav)],
            check=True,
            timeout=20,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if not (out_wav.is_file() and out_wav.stat().st_size > 1000):
            return False
        if leading_silence_ms > 0:
            pad_wav_leading_silence(out_wav, leading_silence_ms=leading_silence_ms)
        return True
    except Exception:
        return False
    finally:
        if tmp_mp3:
            try:
                Path(tmp_mp3).unlink(missing_ok=True)
            except OSError:
                pass


def cache_key_path(text: str, cache_dir: Optional[Path] = None) -> Path:
    cdir = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
    digest = hashlib.md5(_clean_text(text).encode("utf-8")).hexdigest()[:16]
    return cdir / f"{digest}.wav"


def find_piper_model(is_zh: bool, piper_dir: Optional[Path] = None) -> Optional[Path]:
    env_key = "OPENPAWPI_PIPER_MODEL_ZH" if is_zh else "OPENPAWPI_PIPER_MODEL_EN"
    env_path = os.getenv(env_key, "").strip()
    if env_path and Path(env_path).is_file():
        return Path(env_path)
    pdir = Path(piper_dir) if piper_dir else DEFAULT_PIPER_DIR
    if not pdir.is_dir():
        return None
    # Strictly match language: NEVER feed English text into a Chinese-only Piper voice!
    pat = "*zh*.onnx" if is_zh else "*en*.onnx"
    matches = sorted(pdir.glob(pat))
    return matches[0] if matches else None


def play_wav_file(wav_path: Path, platform_name: str, runner=subprocess.run) -> bool:
    if not wav_path.is_file():
        return False
    player = (
        shutil.which("afplay")
        if platform_name == "darwin"
        else (shutil.which("paplay") or shutil.which("aplay") or shutil.which("ffplay"))
    )
    if not player:
        return False
    cmd = [player, str(wav_path)]
    if Path(player).name == "ffplay":
        cmd = [player, "-nodisp", "-autoexit", "-loglevel", "quiet", str(wav_path)]
    try:
        runner(cmd, check=True, timeout=30, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def speak_cached_wav(text: str, platform_name: str, cache_dir: Optional[Path] = None, runner=subprocess.run) -> bool:
    """0ms instant playback when phrase WAV is already cached locally."""
    cleaned = _clean_text(text)
    if not cleaned:
        return True
    wav = cache_key_path(cleaned, cache_dir)
    if wav.is_file() and wav.stat().st_size > 1000:
        return play_wav_file(wav, platform_name, runner=runner)
    return False


def synthesize_piper_wav(
    text: str,
    out_wav: Path,
    piper_dir: Optional[Path] = None,
    runner=subprocess.run,
) -> bool:
    """Synthesize WAV locally using offline Piper ONNX (~150ms on Pi 5 CPU)."""
    cleaned = _clean_text(text)
    if not cleaned:
        return False
    piper_bin = os.getenv("OPENPAWPI_PIPER_BIN") or shutil.which("piper")
    if not piper_bin or not Path(piper_bin).is_file():
        # Also check ~/openpawpi/workspace/models/piper/piper/piper
        cand = (Path(piper_dir) if piper_dir else DEFAULT_PIPER_DIR) / "piper" / "piper"
        if cand.is_file():
            piper_bin = str(cand)
        else:
            return False
    is_zh = bool(re.search(r"[\u4e00-\u9fff]", cleaned))
    model = find_piper_model(is_zh=is_zh, piper_dir=piper_dir)
    if model is None:
        return False
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    try:
        runner(
            [piper_bin, "--model", str(model), "--output_file", str(out_wav)],
            input=cleaned.encode("utf-8"),
            check=True,
            timeout=15,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return out_wav.is_file() and out_wav.stat().st_size > 1000
    except (OSError, subprocess.SubprocessError):
        return False


def _get_kokoro_tts(kokoro_dir: Optional[Path] = None):
    """Lazily load sherpa-onnx Kokoro v1.1-zh INT8 bilingual TTS (103 voices, natural mixed ZH+EN)."""
    global _KOKORO_TTS
    if _KOKORO_TTS is not None:
        return _KOKORO_TTS
    kdir = Path(os.getenv("OPENPAWPI_KOKORO_DIR") or (kokoro_dir or DEFAULT_KOKORO_DIR))
    model = kdir / "model.int8.onnx"
    voices = kdir / "voices.bin"
    tokens = kdir / "tokens.txt"
    data_dir = kdir / "espeak-ng-data"
    if not (model.is_file() and voices.is_file() and tokens.is_file()):
        return None
    with _KOKORO_LOCK:
        if _KOKORO_TTS is not None:
            return _KOKORO_TTS
        try:
            import sherpa_onnx  # type: ignore
            lexicons = ",".join(
                str(p) for p in (kdir / "lexicon-us-en.txt", kdir / "lexicon-zh.txt") if p.is_file()
            )
            fsts = ",".join(
                str(p) for p in (kdir / "date-zh.fst", kdir / "number-zh.fst", kdir / "phone-zh.fst") if p.is_file()
            )
            cfg = sherpa_onnx.OfflineTtsConfig(
                model=sherpa_onnx.OfflineTtsModelConfig(
                    kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                        model=str(model),
                        voices=str(voices),
                        tokens=str(tokens),
                        data_dir=str(data_dir) if data_dir.is_dir() else "",
                        lexicon=lexicons,
                    ),
                    num_threads=int(os.getenv("OPENPAWPI_TTS_THREADS", "4")),
                    provider="cpu",
                ),
                rule_fsts=fsts,
                max_num_sentences=2,
            )
            _KOKORO_TTS = sherpa_onnx.OfflineTts(cfg)
            return _KOKORO_TTS
        except Exception:
            return None


def synthesize_kokoro_wav(
    text: str,
    out_wav: Path,
    kokoro_dir: Optional[Path] = None,
    sid: Optional[int] = None,
    speed: float = 1.05,
    leading_silence_ms: int = DEFAULT_LEADING_SILENCE_MS,
) -> bool:
    """Synthesize natural bilingual ZH+EN WAV locally using sherpa-onnx Kokoro v1.1-zh INT8."""
    cleaned = _normalize_kokoro_text(_clean_text(text))
    if not cleaned:
        return False
    tts = _get_kokoro_tts(kokoro_dir=kokoro_dir)
    if tts is None:
        return False
    try:
        speaker_id = _select_kokoro_sid(cleaned, sid=sid)
        audio = tts.generate(cleaned, sid=speaker_id, speed=float(speed))
        if not getattr(audio, "samples", None):
            return False
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        sr = int(audio.sample_rate)
        pad_samples = [0] * max(0, int(sr * (leading_silence_ms / 1000.0)))
        pcm = pad_samples + [max(-32767, min(32767, int(s * 32767.0))) for s in audio.samples]
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(struct.pack(f"<{len(pcm)}h", *pcm))
        return out_wav.is_file() and out_wav.stat().st_size > 1000
    except Exception:
        return False


def speak_fast_local(
    text: str,
    platform_name: str,
    cache_dir: Optional[Path] = None,
    piper_dir: Optional[Path] = None,
    runner=subprocess.run,
) -> bool:
    """Try 0ms cached WAV -> offline Kokoro v1.1-zh INT8 (natural ZH+EN) -> offline Piper ONNX."""
    cleaned = _clean_text(text)
    if not cleaned:
        return True
    # 1. Instant 0ms local WAV cache hit
    if speak_cached_wav(cleaned, platform_name, cache_dir=cache_dir, runner=runner):
        return True
    # 2. Natural offline bilingual Kokoro v1.1-zh INT8 (via sherpa-onnx, if installed)
    wav = cache_key_path(cleaned, cache_dir)
    should_keep = len(cleaned) <= 32
    if synthesize_kokoro_wav(cleaned, wav):
        ok = play_wav_file(wav, platform_name, runner=runner)
        if not should_keep:
            try:
                wav.unlink(missing_ok=True)
            except OSError:
                pass
        return ok
    # 3. Legacy fallback: local offline Piper ONNX (~150ms)
    if synthesize_piper_wav(cleaned, wav, piper_dir=piper_dir, runner=runner):
        ok = play_wav_file(wav, platform_name, runner=runner)
        if not should_keep:
            try:
                wav.unlink(missing_ok=True)
            except OSError:
                pass
        return ok
    return False


def prewarm_phrase_cache(
    phrases: Iterable[str] = PREWARM_PHRASES,
    cache_dir: Optional[Path] = None,
    piper_dir: Optional[Path] = None,
    kokoro_dir: Optional[Path] = None,
    prefer_edge: bool = True,
) -> int:
    """Pre-synthesize common short replies into local WAV cache for 0ms runtime playback."""
    count = 0
    for phrase in phrases:
        wav = cache_key_path(phrase, cache_dir)
        if wav.is_file() and wav.stat().st_size > 1000:
            count += 1
            continue
        if prefer_edge and synthesize_edge_wav(phrase, wav):
            count += 1
            continue
        if synthesize_kokoro_wav(phrase, wav, kokoro_dir=kokoro_dir):
            count += 1
            continue
        if synthesize_piper_wav(phrase, wav, piper_dir=piper_dir):
            count += 1
    return count
