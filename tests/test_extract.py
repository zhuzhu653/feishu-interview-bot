import unittest

from llm_interview_kb.extract import classify_tags, extract_questions


class ExtractTests(unittest.TestCase):
    def test_classify_rag_and_coding(self):
        tags = classify_tags("RAG BM25 rerank 力扣 206 手撕")
        self.assertIn("RAG/AI搜索", tags)
        self.assertIn("手撕算法", tags)

    def test_extract_leetcode(self):
        questions = extract_questions(
            "hash",
            "https://example.com",
            "算法手撕",
            "Q: LeetCode 206 怎么写？要求 O(1) 空间。",
            ["手撕算法"],
        )
        self.assertEqual(questions[0].leetcode_id, "206")
        self.assertIn("reverseList", questions[0].answer_md)
        self.assertIn("小白解释", questions[0].answer_md)


if __name__ == "__main__":
    unittest.main()
