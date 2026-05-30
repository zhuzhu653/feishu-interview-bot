import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from llm_interview_kb.config import Config
from llm_interview_kb.link_import import (
    build_bilibili_post,
    build_web_page_post,
    cookie_dicts_to_header,
    cookie_jar_to_header,
    cookie_header_to_playwright_cookies,
    extract_xhs_note_id,
    extract_zhihu_article_id,
    web_platform,
    zhihu_auth_status,
)


class LinkImportTests(unittest.TestCase):
    def test_extract_xhs_note_id(self):
        self.assertEqual(
            extract_xhs_note_id("https://www.xiaohongshu.com/explore/abc123?xsec_token=tok"),
            "abc123",
        )

    def test_bilibili_transcript_post(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            transcript = root / "t.txt"
            transcript.write_text("QKV 和 attention 的讲解", encoding="utf-8")
            config = Config(root=root, data_dir=root / "data", export_dir=root / "exports", db_path=root / "data" / "db.sqlite3")
            post = build_bilibili_post(config, "https://www.bilibili.com/video/BV1xx411c7mD", transcript)
            self.assertEqual(post.source_platform, "bilibili")
            self.assertIn("QKV", post.content)

    def test_build_web_page_post(self):
        html = """
        <html><head><title>算法面经</title><meta name="description" content="LLM 面试经验整理"></head>
        <body><article><h1>算法面经</h1><p>Transformer、RAG、Agent 和向量检索的面试题整理。</p>
        <p>这里补充足够长的正文，避免动态页面 fallback。内容包括大模型训练、推理部署、LoRA、vLLM、KV Cache、评测和项目追问。</p></article></body></html>
        """
        with tempfile.TemporaryDirectory() as tmp, patch("llm_interview_kb.link_import.fetch_html", return_value=html), patch("llm_interview_kb.link_import.fetch_rendered_page_text", return_value=("", "")):
            root = Path(tmp)
            config = Config(root=root, data_dir=root / "data", export_dir=root / "exports", db_path=root / "data" / "db.sqlite3")
            post = build_web_page_post(config, "https://example.com/interview")
            self.assertEqual(post.source_platform, "web")
            self.assertEqual(post.title, "算法面经")
            self.assertIn("Transformer", post.content)

    def test_web_platform_zhihu(self):
        self.assertEqual(web_platform("https://www.zhihu.com/question/123"), "zhihu")
        self.assertEqual(web_platform("https://zhuanlan.zhihu.com/p/123"), "zhihu")

    def test_zhihu_article_helpers(self):
        self.assertEqual(extract_zhihu_article_id("https://zhuanlan.zhihu.com/p/654041855"), "654041855")
        cookies = cookie_header_to_playwright_cookies("a=1; z_c0=token", ".zhihu.com")
        self.assertEqual(cookies[0]["name"], "a")
        self.assertEqual(cookies[1]["value"], "token")

    def test_cookie_jar_to_header(self):
        jar = [SimpleNamespace(name="d_c0", value="abc"), SimpleNamespace(name="z_c0", value="def")]
        self.assertEqual(cookie_jar_to_header(jar), "d_c0=abc; z_c0=def")

    def test_cookie_dicts_to_header(self):
        cookies = [{"name": "d_c0", "value": "abc"}, {"name": "z_c0", "value": "def"}]
        self.assertEqual(cookie_dicts_to_header(cookies), "d_c0=abc; z_c0=def")

    def test_zhihu_auth_status_without_cookie(self):
        with patch("llm_interview_kb.link_import.zhihu_cookie", return_value=""):
            status = zhihu_auth_status()
        self.assertFalse(status["cookie_found"])
        self.assertFalse(status["authenticated"])


if __name__ == "__main__":
    unittest.main()

