from pathlib import Path
import tempfile
import unittest

from llm_interview_kb.llm_note_import import write_llm_interview_note_export


class LLMNoteImportTests(unittest.TestCase):
    def test_write_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "repo"
            chapter = repo / "02.架构"
            chapter.mkdir(parents=True)
            (repo / "README.md").write_text("# 首页\n\n介绍", encoding="utf-8")
            (chapter / "attention.md").write_text("# Attention\n\nQKV", encoding="utf-8")

            output = write_llm_interview_note_export(repo, root / "exports")

            text = output.read_text(encoding="utf-8")
            self.assertIn("# LLM 面试知识科普", text)
            self.assertIn("README", text)
            self.assertIn("attention", text)
            self.assertIn("### Attention", text)


if __name__ == "__main__":
    unittest.main()
