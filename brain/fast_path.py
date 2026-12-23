"""<1ms Local Fast-Path Intent Router for high-frequency PuppyPi physical actions (bypasses LLM latency)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple


_EN_REPLIES: Dict[str, str] = {
    "已停住！": "Stopped!",
    "站好啦！": "Standing tall!",
    "好嘞，坐下啦！": "Sitting down!",
    "趴好啦！": "Lying down!",
    "来啦，往前走！": "Walking forward!",
    "倒车请注意！": "Backing up!",
    "左转！": "Turning left!",
    "右转！": "Turning right!",
    "转个圈圈给你看！": "Spinning around!",
    "哈喽，挥挥手！": "Hello there!",
    "握手好朋友！": "Nice to meet you!",
    "汪，鞠个躬！": "Woof, bowing!",
    "收到！": "Got it!",
    "声音调大啦！": "Volume up!",
    "声音调小啦！": "Volume down!",
    "汪！变身短腿小柯基啦！": "Woof! Corgi mode activated!",
    "喵，切换成优雅猫步啦！": "Meow! Cat mode activated!",
    "嗷呜！变身活泼哈士奇啦！": "Awoo! Husky mode activated!",
    "AR 对战已关闭！": "AR Arena stopped!",
    "AR 恐龙对战已启动！": "AR Arena launched!",
    "汪！摇摇尾巴给你看！": "Woof! Wagging my tail!",
    "汪！直升机大风车摇尾巴启动！": "Woof! Helicopter tail wag mode!",
    "汪！超开心，用力摇尾巴！": "Woof! Wagging my tail excitedly!",
    "汪，轻轻摇摇尾巴！": "Woof, wagging my tail gently!",
}


_TAIL_TRIGGERS: Tuple[str, ...] = (
    "摇尾巴", "摇摇尾巴", "摇个尾巴", "摇一摇尾巴", "甩尾巴",
    "直升机尾巴", "大风车尾巴",
    "wag tail", "wag your tail", "wag the tail", "show your tail",
    "why your tail", "what your tail", "tail wag",
    "helicopter wag", "do a helicopter wag", "helicopter tail",
    "excited wag", "happy wag", "fast wag",
    "gentle wag", "soft wag", "slow wag",
    "crazy wag", "turbo wag",
)

_TAIL_STYLE_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (
        "helicopter",
        ("直升机", "大风车", "疯狂", "超级", "全力", "helicopter", "crazy", "turbo", "max"),
    ),
    (
        "excited",
        ("用力", "使劲", "开心", "兴奋", "快点", "快一点", "excited", "excitedly", "happy", "happily", "fast", "faster", "hard"),
    ),
    (
        "gentle",
        ("轻轻", "轻点", "轻一点", "小力", "温柔", "慢点", "慢一点", "gentle", "gently", "soft", "softly", "slow", "slowly"),
    ),
)

_TAIL_STYLE_REPLIES: Dict[str, str] = {
    "normal": "汪！摇摇尾巴给你看！",
    "helicopter": "汪！直升机大风车摇尾巴启动！",
    "excited": "汪！超开心，用力摇尾巴！",
    "gentle": "汪，轻轻摇摇尾巴！",
}


def _detect_tail_wag_style(low: str, raw_low: str = "") -> str:
    """Detect requested tail-wag intensity style from Chinese/English modifiers."""
    for style, keywords in _TAIL_STYLE_KEYWORDS:
        if any(_phrase_matches(low, kw) for kw in keywords):
            return style
    # Handle leading "happy wag..." / "happy tail..." when _WAKE_PREFIX_RE stripped "happy "
    if raw_low and re.match(r"^happy\s+(?:wag|tail)", raw_low):
        return "excited"
    return "normal"


def _phrase_matches(low: str, phrase: str) -> bool:
    if low == phrase:
        return True
    if phrase.isascii():
        return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", low) is not None
    return phrase in low


def match_mode_switch(text: str) -> Optional[str]:
    """Return a requested robot mode for an unambiguous English/Chinese phrase."""
    low = (text or "").strip().lower()
    if not low:
        return None
    # Check exit/companion phrases FIRST so "exit ar mode" never matches "ar mode"!
    groups = (
        ("companion", (
            "companion mode", "ai mode", "exit ar", "exit a mode", "exit air mode", "exit our mode",
            "exit game", "quit game", "stop game", "stop arena", "exit remote", "exit mode",
            "back to normal", "back to companion",
            "陪伴模式", "退出ar", "退出机甲", "退出游戏", "退出遥控", "退出模式", "回到陪伴", "回陪伴", "正常模式",
        )),
        ("ar_arena", ("ar mode", "arena mode", "mech mode", "game mode", "机甲模式", "ar模式", "游戏模式")),
        ("stock_remote", ("remote mode", "stock mode", "app mode", "遥控模式", "原厂模式")),
    )
    for mode, phrases in groups:
        if any(_phrase_matches(low, phrase) for phrase in phrases):
            return mode
    return None


@dataclass(frozen=True)
class FastAction:
    tool: str
    arguments: Dict[str, Any]
    reply: str


# Ordered rules: specific multi-word phrases first, short commands next.
_RULES: Tuple[Tuple[Tuple[str, ...], FastAction], ...] = (
    # Stop / E-Stop (highest priority)
    (
        ("停下", "停止", "别动", "站住", "stop", "freeze", "halt"),
        FastAction("puppy_move", {"direction": "stop", "duration": 0.0}, "已停住！"),
    ),
    # Core postures
    (
        ("站起来", "起立", "站好", "stand up", "stand"),
        FastAction("puppy_run_action", {"action_name": "stand", "wait": True}, "站好啦！"),
    ),
    (
        ("坐下", "坐好", "sit down", "sit"),
        FastAction("puppy_run_action", {"action_name": "sit", "wait": True}, "好嘞，坐下啦！"),
    ),
    (
        ("趴下", "卧倒", "躺下", "lie down", "lay down"),
        FastAction("puppy_run_action", {"action_name": "lie_down", "wait": True}, "趴好啦！"),
    ),
    # Movement (aligned with balanced x_shift=+1.2 diagonal Trot speed=12.0)
    (
        ("往前走", "向前走", "前进", "走两步", "过来", "walk forward", "move forward", "go forward"),
        FastAction("puppy_move", {"direction": "forward", "duration": 1.4, "speed": 12.0}, "来啦，往前走！"),
    ),
    (
        ("往后退", "向后退", "后退", "退后", "walk back", "move back", "go back", "backward"),
        FastAction("puppy_move", {"direction": "back", "duration": 1.2, "speed": 12.0}, "倒车请注意！"),
    ),
    (
        ("转个圈", "转一圈", "转圈圈", "转圈", "spin around", "do a spin", "turn around", "spin"),
        FastAction("puppy_move", {"direction": "turn_left", "duration": 3.2, "speed": 12.0}, "转个圈圈给你看！"),
    ),
    (
        ("左转", "向左转", "往左转", "turn left"),
        FastAction("puppy_move", {"direction": "turn_left", "duration": 1.2, "speed": 12.0}, "左转！"),
    ),
    (
        ("右转", "向右转", "往右转", "turn right"),
        FastAction("puppy_move", {"direction": "turn_right", "duration": 1.2, "speed": 12.0}, "右转！"),
    ),
    # Fun tricks & greetings
    (
        ("挥挥手", "挥手", "打个招呼", "打招呼", "你好", "哈喽", "wave", "say hi", "say hello", "hello", "good morning", "hi there", "hi"),
        FastAction("puppy_run_action", {"action_name": "wave", "wait": True}, "哈喽，挥挥手！"),
    ),
    # Instant local Face ID (<0.5s, zero cloud LLM wait!)
    (
        ("我是谁", "你认识我吗", "认识我吗", "看看我是谁", "who am i", "do you know me", "do you know who i am", "who is this", "recognize me", "look at who i am"),
        FastAction("puppy_recognize_person", {}, ""),
    ),
    (
        ("握手", "shake hand", "shake hands"),
        FastAction("puppy_run_action", {"action_name": "shake_hands", "wait": True}, "握手好朋友！"),
    ),
    (
        ("鞠躬", "敬礼", "bow"),
        FastAction("puppy_run_action", {"action_name": "bow", "wait": True}, "汪，鞠个躬！"),
    ),
    (
        ("点点头", "点头", "nod"),
        FastAction("puppy_run_action", {"action_name": "nod", "wait": True}, "收到！"),
    ),
    # Volume shortcuts
    (
        ("大声点", "声音大一点", "调大音量", "louder", "volume up"),
        FastAction("vol_adjust", {"delta": 15}, "声音调大啦！"),
    ),
    (
        ("小声点", "声音小一点", "调小音量", "quieter", "volume down"),
        FastAction("vol_adjust", {"delta": -15}, "声音调小啦！"),
    ),
    # Breed personality & gait switches (<50ms instant switch!)
    (
        ("短腿柯基", "短腿客机", "小柯基", "柯基", "科基", "客机", "可鸡", "corgi"),
        FastAction("breed_set_pack", {"breed": "corgi"}, "汪！变身短腿小柯基啦！"),
    ),
    (
        ("小猫咪", "猫咪", "猫步", "cat mode"),
        FastAction("breed_set_pack", {"breed": "cat"}, "喵，切换成优雅猫步啦！"),
    ),
    (
        ("哈士奇", "二哈", "husky"),
        FastAction("breed_set_pack", {"breed": "husky"}, "嗷呜！变身活泼哈士奇啦！"),
    ),
    (
        ("变回帕皮", "默认模式", "原版小狗", "default breed", "normal dog"),
        FastAction("breed_set_pack", {"breed": "default"}, "汪！变回原版帕皮啦！"),
    ),
    # AR Arena shortcuts
    (
        ("退出游戏", "关闭游戏", "结束对战", "stop arena", "stop game"),
        FastAction("arena_stop", {}, "AR 对战已关闭！"),
    ),
    (
        ("开始对战", "玩恐龙游戏", "开启ar对战", "开始ar对战", "start arena", "start battle"),
        FastAction("arena_start", {"public_tunnel": False}, "AR 恐龙对战已启动！"),
    ),
)

_WAKE_PREFIX_RE = re.compile(
    r"^(?:hey\s+|hi\s+)?(?:帕皮|爬皮|怕皮|哈皮|巴皮|帕比|哈比|派皮|芭比|巴比|阿皮|趴皮|拍皮|小狗|pawpi|pawpy|papi|pappy|puppy|poppy|popppy|happy|habi|papa)[,，。!\s!]*",
    re.IGNORECASE,
)


def match_fast_action(transcript: str) -> Optional[FastAction]:
    """Match short, unambiguous physical commands in <1ms so we skip LLM round-trip latency."""
    raw = (transcript or "").strip()
    if not raw:
        return None
    cleaned = _WAKE_PREFIX_RE.sub("", raw).strip().strip(".,!?。！？，、 ")
    if not cleaned or len(cleaned) > 28:
        # Long conversational sentences should go to the full LLM
        return None
    low = cleaned.lower()
    en_mode = os.getenv("OPENPAWPI_LANG", "").strip().lower().startswith("en")
    # Direct local Face ID triggers bypass the generic '?' question filter
    _FACE_TRIGGERS = (
        "我是谁", "认识我", "who am i", "what am i", "what i am",
        "do you know me", "know my name", "my name", "who is this",
        "recognize me", "look at who i am",
    )
    if any(ft in low for ft in _FACE_TRIGGERS):
        return FastAction("puppy_recognize_person", {}, "")
    # Direct 2s Vision Fast-Path (skips 2 extra LLM round-trips!)
    _SEE_TRIGGERS = ("what do you see", "what can you see", "你看到了什么", "看到什么", "看看前面", "眼前有什么")
    if any(st in low for st in _SEE_TRIGGERS):
        en_q = "Describe what you see in 1 short cheerful English sentence (mention any landmark like Cloud Gate / The Bean or Christmas tree if visible)."
        zh_q = "用一句简短活泼的中文描述你眼前看到了什么（如果有地标或圣诞树请点出来）。"
        return FastAction("puppy_see", {"question": en_q if en_mode else zh_q}, "")
    # Direct tail-wag triggers with intensity/style detection (also catches Whisper STT mishearings like "why/what your tail")
    if any(_phrase_matches(low, tt) for tt in _TAIL_TRIGGERS):
        style = _detect_tail_wag_style(low, raw.lower())
        zh_reply = _TAIL_STYLE_REPLIES[style]
        reply = _EN_REPLIES[zh_reply] if en_mode else zh_reply
        return FastAction("tail_wag_show", {"style": style}, reply)
    # Skip other questions (let the LLM answer questions like "你会坐下吗？")
    if any(q in cleaned for q in ("吗", "为什么", "怎么", "?", "？", "what", "why", "how", "can you")):
        return None
    for triggers, action in _RULES:
        for trig in triggers:
            if low == trig or (len(trig) >= 2 and _phrase_matches(low, trig) and len(low) <= len(trig) + 6):
                if en_mode and action.reply in _EN_REPLIES:
                    return FastAction(action.tool, action.arguments, _EN_REPLIES[action.reply])
                return action
    return None
