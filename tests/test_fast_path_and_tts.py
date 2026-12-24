import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from brain.fast_path import match_fast_action
from brain.fast_tts import cache_key_path, speak_cached_wav, speak_fast_local


class TestFastPathAndTTS(unittest.TestCase):
    def test_fast_path_matches_zh_and_en_actions(self):
        self.assertEqual(match_fast_action("站起来").tool, "puppy_run_action")
        self.assertEqual(match_fast_action("帕皮，坐下！").arguments["action_name"], "sit")
        self.assertEqual(match_fast_action("Hey Puppy walk forward").arguments["direction"], "forward")
        self.assertEqual(match_fast_action("停下").arguments["direction"], "stop")
        self.assertEqual(match_fast_action("大声点").tool, "vol_adjust")
        self.assertEqual(match_fast_action("开始AR对战").tool, "arena_start")

    def test_fast_path_tail_wag_zh_en_and_stt_variants(self):
        with mock.patch.dict(os.environ, {"OPENPAWPI_LANG": "zh"}, clear=False):
            for phrase in ("摇尾巴", "摇摇尾巴", "帕皮，摇尾巴！", "wag tail", "why your tail", "what your tail", "Hey popppy wag your tail"):
                act = match_fast_action(phrase)
                self.assertIsNotNone(act, f"expected fast action for {phrase!r}")
                self.assertEqual(act.tool, "tail_wag_show")
                self.assertEqual(act.arguments, {"style": "normal"})
                self.assertEqual(act.reply, "汪！摇摇尾巴给你看！")

        with mock.patch.dict(os.environ, {"OPENPAWPI_LANG": "en"}, clear=False):
            for phrase in ("wag tail", "wag your tail", "show your tail", "why your tail", "what your tail", "摇尾巴"):
                act = match_fast_action(phrase)
                self.assertIsNotNone(act, f"expected fast action for {phrase!r}")
                self.assertEqual(act.tool, "tail_wag_show")
                self.assertEqual(act.arguments, {"style": "normal"})
                self.assertEqual(act.reply, "Woof! Wagging my tail!")

    def test_fast_path_tail_wag_intensity_styles_zh_and_en(self):
        zh_cases = (
            ("摇尾巴", "normal", "汪！摇摇尾巴给你看！"),
            ("轻轻摇尾巴", "gentle", "汪，轻轻摇摇尾巴！"),
            ("轻点摇尾巴", "gentle", "汪，轻轻摇摇尾巴！"),
            ("温柔地摇尾巴", "gentle", "汪，轻轻摇摇尾巴！"),
            ("小力摇尾巴", "gentle", "汪，轻轻摇摇尾巴！"),
            ("用力摇尾巴", "excited", "汪！超开心，用力摇尾巴！"),
            ("使劲摇尾巴", "excited", "汪！超开心，用力摇尾巴！"),
            ("开心摇尾巴", "excited", "汪！超开心，用力摇尾巴！"),
            ("兴奋摇尾巴", "excited", "汪！超开心，用力摇尾巴！"),
            ("快点摇尾巴", "excited", "汪！超开心，用力摇尾巴！"),
            ("疯狂摇尾巴", "helicopter", "汪！直升机大风车摇尾巴启动！"),
            ("直升机摇尾巴", "helicopter", "汪！直升机大风车摇尾巴启动！"),
            ("大风车摇尾巴", "helicopter", "汪！直升机大风车摇尾巴启动！"),
            ("超级摇尾巴", "helicopter", "汪！直升机大风车摇尾巴启动！"),
            ("全力摇尾巴", "helicopter", "汪！直升机大风车摇尾巴启动！"),
        )
        with mock.patch.dict(os.environ, {"OPENPAWPI_LANG": "zh"}, clear=False):
            for phrase, expected_style, expected_reply in zh_cases:
                act = match_fast_action(phrase)
                self.assertIsNotNone(act, f"expected fast action for {phrase!r}")
                self.assertEqual(act.tool, "tail_wag_show")
                self.assertEqual(act.arguments, {"style": expected_style}, f"style mismatch for {phrase!r}")
                self.assertEqual(act.reply, expected_reply)

        en_cases = (
            ("wag tail", "normal", "Woof! Wagging my tail!"),
            ("gentle wag tail", "gentle", "Woof, wagging my tail gently!"),
            ("wag your tail softly", "gentle", "Woof, wagging my tail gently!"),
            ("slow wag tail", "gentle", "Woof, wagging my tail gently!"),
            ("excited wag tail", "excited", "Woof! Wagging my tail excitedly!"),
            ("happy wag tail", "excited", "Woof! Wagging my tail excitedly!"),
            ("wag your tail fast", "excited", "Woof! Wagging my tail excitedly!"),
            ("wag tail hard", "excited", "Woof! Wagging my tail excitedly!"),
            ("do a helicopter wag", "helicopter", "Woof! Helicopter tail wag mode!"),
            ("Hey Puppy, do a helicopter wag!", "helicopter", "Woof! Helicopter tail wag mode!"),
            ("helicopter wag", "helicopter", "Woof! Helicopter tail wag mode!"),
            ("crazy wag tail", "helicopter", "Woof! Helicopter tail wag mode!"),
            ("turbo wag your tail", "helicopter", "Woof! Helicopter tail wag mode!"),
            ("max wag tail", "helicopter", "Woof! Helicopter tail wag mode!"),
        )
        with mock.patch.dict(os.environ, {"OPENPAWPI_LANG": "en"}, clear=False):
            for phrase, expected_style, expected_reply in en_cases:
                act = match_fast_action(phrase)
                self.assertIsNotNone(act, f"expected fast action for {phrase!r}")
                self.assertEqual(act.tool, "tail_wag_show")
                self.assertEqual(act.arguments, {"style": expected_style}, f"style mismatch for {phrase!r}")
                self.assertEqual(act.reply, expected_reply)

        # Bare intensity words without a tail/wag phrase must not falsely trigger tail_wag_show
        for non_trigger in ("helicopter", "crazy", "gentle", "excited", "快点"):
            act = match_fast_action(non_trigger)
            self.assertFalse(act is not None and act.tool == "tail_wag_show", f"unexpected trigger for {non_trigger!r}")

    def test_fast_path_ignores_questions_and_long_chat(self):
        self.assertIsNone(match_fast_action("你会坐下吗？"))
        self.assertIsNone(match_fast_action("为什么恐龙灭绝了"))
        self.assertIsNone(match_fast_action("今天天气怎么样，能给我讲个关于机器狗的长故事吗"))

    def test_cached_wav_playback_hit(self):
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            phrase = "汪！我在呢，请说！"
            wav = cache_key_path(phrase, cdir)
            wav.write_bytes(b"RIFF" + b"\x00" * 2048)
            called = []
            def fake_runner(cmd, **kw):
                called.append(cmd)
                class R: returncode = 0
                return R()
            self.assertTrue(speak_cached_wav(phrase, "darwin", cache_dir=cdir, runner=fake_runner))
            self.assertTrue(called and str(wav) in called[0])
            self.assertTrue(speak_fast_local(phrase, "darwin", cache_dir=cdir, runner=fake_runner))


if __name__ == "__main__":
    unittest.main()
