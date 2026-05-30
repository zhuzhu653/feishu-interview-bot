import unittest

from llm_interview_kb.video_import import _parse_subtitle


class ParseSubtitleTest(unittest.TestCase):
    def test_vtt_strip(self):
        vtt = """WEBVTT
Kind: captions
Language: zh-Hans

00:00:00.000 --> 00:00:02.500
<c>大家好</c>，今天讲 PPO

00:00:02.500 --> 00:00:05.000
首先看奖励函数
"""
        text = _parse_subtitle(vtt)
        self.assertIn("大家好", text)
        self.assertIn("首先看奖励函数", text)
        self.assertNotIn("WEBVTT", text)
        self.assertNotIn("-->", text)

    def test_srt_strip(self):
        srt = """1
00:00:00,000 --> 00:00:02,000
hello world

2
00:00:02,000 --> 00:00:04,000
goodbye
"""
        text = _parse_subtitle(srt)
        self.assertIn("hello world", text)
        self.assertIn("goodbye", text)
        # number-only block lines removed
        self.assertNotIn("1\n00", text)


if __name__ == "__main__":
    unittest.main()
