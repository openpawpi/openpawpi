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
