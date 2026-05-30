import unittest

from llm_interview_kb.xhs_cli import _collect_candidates, _extract_json_text, _resolve_command


class XHSCLITests(unittest.TestCase):
    def test_extract_json_text(self):
        self.assertEqual(_extract_json_text('log\n{"ok": true}'), '{"ok": true}')

    def test_collect_candidates(self):
        payload = {"data": {"items": [{"id": "abc", "title": "LLM 面经"}]}}
        items = list(_collect_candidates(payload))
        self.assertEqual(items[0]["id"], "abc")

    def test_resolve_missing_command(self):
        self.assertEqual(_resolve_command("definitely-missing-xhs-command"), "")


if __name__ == "__main__":
    unittest.main()
