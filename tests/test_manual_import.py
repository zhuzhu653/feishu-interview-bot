import tempfile
import unittest
from pathlib import Path

from llm_interview_kb.manual_import import load_manual_posts


class ManualImportTests(unittest.TestCase):
    def test_load_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "posts.csv"
            path.write_text(
                "source_platform,keyword,source_url,title,content,tags\n"
                "xiaohongshu,RAG面经,https://example.com,标题,问：RAG 为什么 rerank？,RAG/AI搜索\n",
                encoding="utf-8",
            )
            posts = load_manual_posts(path)
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts[0].keyword, "RAG面经")
            self.assertIn("RAG/AI搜索", posts[0].tags)


if __name__ == "__main__":
    unittest.main()

