import tempfile
import unittest
from pathlib import Path

from brain.wake_daemon import load_wake_words, matches_sleep_word, matches_wake_word
from workspace.skills.arena_launcher import plugin as arena_plugin


class TestWakeDaemonAndArenaSkill(unittest.TestCase):
    def test_dynamic_wake_words_include_identity_name(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td)
            (ws / "IDENTITY.md").write_text("# Identity\n- **Name**: Bolt (闪电)\n", encoding="utf-8")
            words = load_wake_words(ws)
            self.assertIn("bolt", words)
            self.assertIn("puppy", words)
            self.assertIn("poppy", words)
            self.assertIn("popppy", words)
            self.assertTrue(matches_wake_word("Hey Bolt, wake up!", words))
            self.assertTrue(matches_wake_word("Hey popppy!", words))
            self.assertTrue(matches_wake_word("帕皮你好", words))
            self.assertFalse(matches_wake_word("今天晚饭吃什么", words))

    def test_sleep_words_and_arena_tools(self):
        self.assertTrue(matches_sleep_word("帕皮去睡觉吧"))
        self.assertTrue(matches_sleep_word("go to sleep now"))
        self.assertFalse(matches_sleep_word("开始 AR 对战"))
        names = {t["name"] for t in arena_plugin.TOOLS}
        self.assertEqual(names, {"arena_start", "arena_stop", "arena_set_toys"})


if __name__ == "__main__":
    unittest.main()
