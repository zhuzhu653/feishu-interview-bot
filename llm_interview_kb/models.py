from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo


def now_iso(timezone: str = "Asia/Shanghai") -> str:
    return datetime.now(ZoneInfo(timezone)).isoformat(timespec="seconds")


def stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def content_hash(*parts: str) -> str:
    normalized = "\n".join((part or "").strip() for part in parts if part is not None)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass
class RawPost:
    source_platform: str
    keyword: str
    source_url: str
    feed_id: str = ""
    xsec_token: str = ""
    title: str = ""
    author: str = ""
    published_at: str = ""
    collected_at: str = ""
    content: str = ""
    image_urls: list[str] = field(default_factory=list)
    ocr_text: str = ""
    tags: list[str] = field(default_factory=list)
    status: str = "new"
    raw_json: dict[str, Any] = field(default_factory=dict)
    content_hash: str = ""

    def finalize_hash(self) -> None:
        if self.content_hash:
            return
        identity = self.feed_id or self.source_url
        self.content_hash = content_hash(
            self.source_platform,
            identity,
            self.title,
            self.content,
            self.ocr_text,
            stable_json(self.image_urls),
        )


@dataclass
class InterviewQuestion:
    post_hash: str
    question_text: str
    category: str
    source_url: str = ""
    leetcode_id: str = ""
    leetcode_url: str = ""
    tags: list[str] = field(default_factory=list)
    answer_md: str = ""
    status: str = "pending_answer"

