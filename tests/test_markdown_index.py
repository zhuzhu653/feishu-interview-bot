import sqlite3
import unittest
from pathlib import Path

from llm_interview_kb.config import Config
from llm_interview_kb.feishu_lark import _clean_content_for_lark
from llm_interview_kb.markdown import write_exports
from llm_interview_kb.pipeline import import_link, init_project


class MarkdownIndexTests(unittest.TestCase):
    def test_single_link_index_export_routes_questions(self):
        root = Path(__file__).resolve().parents[1]
        tmp_root = root / "data" / "test_tmp_markdown_index"
        if tmp_root.exists():
            import shutil
            shutil.rmtree(tmp_root)
        try:
            config = Config(
                root=tmp_root,
                data_dir=tmp_root / "data",
                export_dir=tmp_root / "exports",
                db_path=tmp_root / "data" / "kb.sqlite3",
            )
            init_project(config)
            with unittest.mock.patch("llm_interview_kb.link_import.fetch_html", return_value=""), \
                    unittest.mock.patch("llm_interview_kb.link_import.fetch_rendered_page_text", return_value=("RAG 面经", "RAG 和向量检索有什么区别？")):
                import_link(config, "https://example.com/rag")
            conn = sqlite3.connect(config.db_path)
            try:
                conn.execute(
                    "UPDATE questions SET category = 'RAG/AI搜索', tags_json = '[\"RAG/AI搜索\"]'"
                )
                conn.commit()
            finally:
                conn.close()
            paths = write_exports(config.export_dir, {"posts": 1, "questions": 1, "leetcode": 0}, _rows(config.db_path, "posts"), _rows(config.db_path, "questions"), "# study")
            index_text = paths["single_link_index"].read_text(encoding="utf-8")
            self.assertIn("单链接解析索引", index_text)
            self.assertIn("单链接解读库", index_text)
            self.assertIn("解析-Agent与RAG", index_text)
        finally:
            if tmp_root.exists():
                import shutil
                shutil.rmtree(tmp_root)

    def test_clean_content_for_lark_removes_temp_markers(self):
        text = "# 标题\n\n.lark_md_0kr6csyv\n正文 @.lark_md_abcd.md 继续"
        cleaned = _clean_content_for_lark(text)
        self.assertNotIn("lark_md_", cleaned)
        self.assertIn("正文", cleaned)


def _rows(db_path: Path, table: str):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return list(conn.execute(f"SELECT * FROM {table}").fetchall())
    finally:
        conn.close()


if __name__ == "__main__":
    unittest.main()
