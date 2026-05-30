import unittest

from llm_interview_kb.xhs_edge import cookie_string_to_dict, _collect_candidates


class XHSEdgeTests(unittest.TestCase):
    def test_cookie_string_to_dict(self):
        cookies = cookie_string_to_dict("a1=abc; web_session=def")
        self.assertEqual(cookies["a1"], "abc")
        self.assertEqual(cookies["web_session"], "def")

    def test_collect_candidates(self):
        payload = [{"id": "note1", "note_card": {"display_title": "面经"}}]
        self.assertEqual(list(_collect_candidates(payload))[0]["id"], "note1")


if __name__ == "__main__":
    unittest.main()
