from __future__ import annotations

import re

from .config import Config, ensure_dirs
from .db import InterviewDB
from .extract import classify_tags, extract_questions
from .jd_analyzer import SearchItem, _clean_html, _request_text, search_nowcoder_interviews
from .models import RawPost, now_iso


def import_nowcoder_interviews(config: Config, query: str, role_title: str = "", limit: int = 5) -> dict[str, int | list[str]]:
    ensure_dirs(config)
    query = (query or role_title or "算法工程师 面经").strip()
    items = search_nowcoder_interviews(role_title, query, limit=max(1, int(limit or 5)))
    db = InterviewDB(config.db_path)
    new_posts = 0
    new_questions = 0
    urls: list[str] = []
    try:
        for item in items:
            post = nowcoder_item_to_post(config, item, keyword=query)
            inserted = db.upsert_post(post)
            if inserted:
                new_posts += 1
            questions = extract_questions(
                post.content_hash,
                post.source_url,
                post.title,
                post.content,
                post.tags,
            )
            new_questions += db.upsert_questions(questions)
            urls.append(post.source_url)
        stats = db.stats()
        return {"new_posts": new_posts, "new_questions": new_questions, "urls": urls, **stats}
    finally:
        db.close()


def nowcoder_item_to_post(config: Config, item: SearchItem, keyword: str) -> RawPost:
    content = fetch_nowcoder_discussion_text(item.url)
    if not content:
        content = item.summary or item.title
    title = item.title or _guess_title(content) or item.url
    tags = classify_tags(title + "\n" + content)
    post = RawPost(
        source_platform="nowcoder",
        keyword=keyword,
        source_url=item.url,
        title=title,
        author="",
        published_at="",
        collected_at=now_iso(config.timezone),
        content=content[:12000],
        image_urls=[],
        ocr_text="",
        tags=tags,
        raw_json={"source": "nowcoder_search", "summary": item.summary, "extra": item.extra},
    )
    post.finalize_hash()
    return post


def fetch_nowcoder_discussion_text(url: str) -> str:
    html = _request_text(url, timeout=12)
    if not html:
        return ""
    title = _extract_meta(html, "og:title") or _extract_title(html)
    desc = _extract_meta(html, "description") or _extract_meta(html, "og:description")
    body = _clean_html(html)
    body = _trim_nowcoder_noise(body)
    parts = [part for part in [title, desc, body[:6000]] if part]
    return "\n\n".join(dict.fromkeys(parts))


def _extract_meta(html: str, name: str) -> str:
    patterns = [
        rf'<meta[^>]+(?:name|property)=["\']{re.escape(name)}["\'][^>]+content=["\']([^"\']+)["\']',
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']{re.escape(name)}["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, html, flags=re.I | re.S)
        if match:
            return _clean_html(match.group(1))
    return ""


def _extract_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.I | re.S)
    return _clean_html(match.group(1)) if match else ""


def _trim_nowcoder_noise(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    markers = ["发布于", "编辑于", "面经", "面试", "算法", "大模型"]
    starts = [text.find(marker) for marker in markers if text.find(marker) >= 0]
    if starts:
        text = text[max(0, min(starts) - 80):]
    for stop in ["相关推荐", "热门推荐", "登录后查看更多", "下载牛客APP"]:
        idx = text.find(stop)
        if idx > 400:
            text = text[:idx]
            break
    return text[:8000]


def _guess_title(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if 4 <= len(line) <= 80:
            return line
    return ""