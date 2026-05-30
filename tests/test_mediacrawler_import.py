import json
import tempfile
import unittest
from pathlib import Path

from llm_interview_kb.config import Config
from llm_interview_kb.mediacrawler_import import import_mediacrawler_exports, media_item_to_post
from llm_interview_kb.pipeline import init_project


class MediaCrawlerImportTests(unittest.TestCase):
    def test_xhs_item_to_post(self):
        post = media_item_to_post(
            "xhs",
            {
                "note_id": "abc",
                "title": "LLM 面经",
                "desc": "介绍 Transformer 和 RAG 面试题",
                "note_url": "https://www.xiaohongshu.com/explore/abc",
                "nickname": "author",
                "source_keyword": "LLM算法面经",
                "image_list": json.dumps([{"url_default": "https://img.example/a.jpg"}], ensure_ascii=False),
                "tag_list": "面经,RAG",
            },
        )
        self.assertIsNotNone(post)
        assert post is not None
        self.assertEqual(post.source_platform, "mediacrawler-xhs")
        self.assertIn("https://img.example/a.jpg", post.image_urls)
        self.assertIn("MediaCrawler", post.tags)
        self.assertTrue(post.content_hash)

    def test_import_jsonl_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config(
                root=root,
                data_dir=root / "data",
                export_dir=root / "exports" / "latest",
                db_path=root / "data" / "kb.sqlite3",
            )
            init_project(config)
            mc_data = root / "data" / "mediacrawler" / "xhs" / "jsonl"
            mc_data.mkdir(parents=True)
            (mc_data / "search_contents_20260520.jsonl").write_text(
                json.dumps(
                    {
                        "note_id": "abc",
                        "title": "Transformer 面试题",
                        "desc": "为什么注意力要除以根号 d_k？",
                        "note_url": "https://www.xiaohongshu.com/explore/abc",
                        "source_keyword": "LLM算法面经",
                    },
                    ensure_ascii=False,
                )
                + "\n",
                encoding="utf-8",
            )
            result = import_mediacrawler_exports(config, platforms=["xhs"])
            self.assertEqual(result["files"], 1)
            self.assertEqual(result["records"], 1)
            self.assertEqual(result["posts"], 1)


if __name__ == "__main__":
    unittest.main()
