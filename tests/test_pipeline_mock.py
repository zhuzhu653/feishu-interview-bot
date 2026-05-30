import tempfile
import unittest
from pathlib import Path

from llm_interview_kb.config import Config
from llm_interview_kb.pipeline import crawl, export_markdown, init_project


class PipelineMockTests(unittest.TestCase):
    def test_mock_crawl_exports_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = Config(
                root=root,
                data_dir=root / "data",
                export_dir=root / "exports" / "latest",
                db_path=root / "data" / "kb.sqlite3",
                keywords=["LLM算法面经"],
            )
            init_project(config)
            result = crawl(config, mock=True, limit=3)
            self.assertGreaterEqual(result["posts"], 1)
            paths = export_markdown(config)
            self.assertTrue(paths["index"].exists())
            self.assertTrue(paths["leetcode"].exists())


if __name__ == "__main__":
    unittest.main()

