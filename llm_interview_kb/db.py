from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable

from .models import InterviewQuestion, RawPost, now_iso


SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source_platform TEXT NOT NULL,
  keyword TEXT NOT NULL,
  source_url TEXT,
  feed_id TEXT,
  xsec_token TEXT,
  title TEXT,
  author TEXT,
  published_at TEXT,
  collected_at TEXT,
  content TEXT,
  image_urls_json TEXT NOT NULL DEFAULT '[]',
  ocr_text TEXT,
  tags_json TEXT NOT NULL DEFAULT '[]',
  content_hash TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'new',
  raw_json TEXT NOT NULL DEFAULT '{}',
  feishu_url TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  post_hash TEXT NOT NULL,
  question_text TEXT NOT NULL,
  category TEXT,
  leetcode_id TEXT,
  leetcode_url TEXT,
  tags_json TEXT NOT NULL DEFAULT '[]',
  source_url TEXT,
  answer_md TEXT,
  status TEXT NOT NULL DEFAULT 'pending_answer',
  created_at TEXT NOT NULL,
  UNIQUE(post_hash, question_text)
);

CREATE TABLE IF NOT EXISTS sync_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_type TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  message TEXT
);

CREATE INDEX IF NOT EXISTS idx_posts_keyword ON posts(keyword);
CREATE INDEX IF NOT EXISTS idx_posts_status ON posts(status);
CREATE INDEX IF NOT EXISTS idx_questions_category ON questions(category);
CREATE INDEX IF NOT EXISTS idx_questions_leetcode_id ON questions(leetcode_id);
"""


class InterviewDB:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        # 迁移：添加 transcript_text 列（若已存在则忽略）
        try:
            self.conn.execute("ALTER TABLE posts ADD COLUMN transcript_text TEXT")
        except sqlite3.OperationalError:
            pass
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def set_transcript(self, content_hash: str, transcript: str) -> None:
        self.conn.execute(
            "UPDATE posts SET transcript_text = ?, updated_at = ? WHERE content_hash = ?",
            (transcript, now_iso(), content_hash),
        )
        self.conn.commit()

    def get_transcript(self, content_hash: str) -> str:
        row = self.conn.execute(
            "SELECT transcript_text FROM posts WHERE content_hash = ?", (content_hash,)
        ).fetchone()
        if not row:
            return ""
        return (row["transcript_text"] or "") if isinstance(row, sqlite3.Row) else (row[0] or "")

    def upsert_post(self, post: RawPost) -> bool:
        post.finalize_hash()
        now = now_iso()
        existing = self.conn.execute(
            "SELECT id FROM posts WHERE content_hash = ?", (post.content_hash,)
        ).fetchone()
        if existing:
            self.conn.execute(
                """
                UPDATE posts
                   SET keyword = ?, source_url = COALESCE(NULLIF(?, ''), source_url),
                       title = COALESCE(NULLIF(?, ''), title),
                       author = COALESCE(NULLIF(?, ''), author),
                       published_at = COALESCE(NULLIF(?, ''), published_at),
                       content = COALESCE(NULLIF(?, ''), content),
                       image_urls_json = ?,
                       ocr_text = COALESCE(NULLIF(?, ''), ocr_text),
                       tags_json = ?,
                       raw_json = ?,
                       updated_at = ?
                 WHERE content_hash = ?
                """,
                (
                    post.keyword,
                    post.source_url,
                    post.title,
                    post.author,
                    post.published_at,
                    post.content,
                    json.dumps(post.image_urls, ensure_ascii=False),
                    post.ocr_text,
                    json.dumps(post.tags, ensure_ascii=False),
                    json.dumps(post.raw_json, ensure_ascii=False),
                    now,
                    post.content_hash,
                ),
            )
            self.conn.commit()
            return False

        self.conn.execute(
            """
            INSERT INTO posts (
              source_platform, keyword, source_url, feed_id, xsec_token, title,
              author, published_at, collected_at, content, image_urls_json, ocr_text,
              tags_json, content_hash, status, raw_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                post.source_platform,
                post.keyword,
                post.source_url,
                post.feed_id,
                post.xsec_token,
                post.title,
                post.author,
                post.published_at,
                post.collected_at,
                post.content,
                json.dumps(post.image_urls, ensure_ascii=False),
                post.ocr_text,
                json.dumps(post.tags, ensure_ascii=False),
                post.content_hash,
                post.status,
                json.dumps(post.raw_json, ensure_ascii=False),
                now,
                now,
            ),
        )
        self.conn.commit()
        return True

    def upsert_questions(self, questions: Iterable[InterviewQuestion]) -> int:
        inserted = 0
        for question in questions:
            try:
                self.conn.execute(
                    """
                    INSERT INTO questions (
                      post_hash, question_text, category, leetcode_id, leetcode_url,
                      tags_json, source_url, answer_md, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        question.post_hash,
                        question.question_text,
                        question.category,
                        question.leetcode_id,
                        question.leetcode_url,
                        json.dumps(question.tags, ensure_ascii=False),
                        question.source_url,
                        question.answer_md,
                        question.status,
                        now_iso(),
                    ),
                )
                inserted += 1
            except sqlite3.IntegrityError:
                continue
        self.conn.commit()
        return inserted

    def list_posts(self, limit: int | None = None) -> list[sqlite3.Row]:
        sql = "SELECT * FROM posts ORDER BY id DESC"
        params: tuple = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        return list(self.conn.execute(sql, params).fetchall())

    def list_questions(self, leetcode_only: bool = False) -> list[sqlite3.Row]:
        sql = "SELECT * FROM questions"
        params: tuple = ()
        if leetcode_only:
            sql += " WHERE COALESCE(leetcode_id, '') <> ''"
        sql += " ORDER BY id DESC"
        return list(self.conn.execute(sql, params).fetchall())

    def stats(self) -> dict[str, int]:
        post_count = self.conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        question_count = self.conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        leetcode_count = self.conn.execute(
            "SELECT COUNT(*) FROM questions WHERE COALESCE(leetcode_id, '') <> ''"
        ).fetchone()[0]
        return {
            "posts": post_count,
            "questions": question_count,
            "leetcode": leetcode_count,
        }

    def list_pending_questions(self, limit: int | None = None) -> list[sqlite3.Row]:
        # 包含 stub（启发式占位答案）以及短答案，便于 LLM 重写
        sql = (
            "SELECT * FROM questions "
            "WHERE status IN ('pending_answer','new','answered_stub') "
            "   OR (status='answered' AND LENGTH(COALESCE(answer_md,'')) < 400) "
            "ORDER BY "
            "  CASE status WHEN 'pending_answer' THEN 0 WHEN 'new' THEN 1 "
            "              WHEN 'answered_stub' THEN 2 ELSE 3 END, "
            "  id DESC"
        )
        params: tuple = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (limit,)
        return list(self.conn.execute(sql, params).fetchall())

    def set_answer(self, question_id: int, answer_md: str, status: str = "answered") -> None:
        self.conn.execute(
            "UPDATE questions SET answer_md = ?, status = ? WHERE id = ?",
            (answer_md, status, question_id),
        )
        self.conn.commit()
