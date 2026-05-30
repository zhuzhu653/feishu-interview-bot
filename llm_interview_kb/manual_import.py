from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .extract import classify_tags
from .models import RawPost, now_iso


def load_manual_posts(path: Path) -> list[RawPost]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return _load_csv(path)
    if suffix in {".json", ".jsonl"}:
        return _load_json(path)
    raise ValueError(f"Unsupported manual import format: {path.suffix}. Use .csv, .json, or .jsonl.")


def _load_csv(path: Path) -> list[RawPost]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    return [_row_to_post(row, row) for row in rows if any((value or "").strip() for value in row.values())]


def _load_json(path: Path) -> list[RawPost]:
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    if path.suffix.lower() == ".jsonl":
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        parsed = json.loads(text)
        rows = parsed if isinstance(parsed, list) else [parsed]
    return [_row_to_post(row, row) for row in rows if isinstance(row, dict)]


def _row_to_post(row: dict[str, Any], raw_json: dict[str, Any]) -> RawPost:
    title = _get(row, "title", "标题")
    content = _get(row, "content", "正文", "desc", "description")
    ocr_text = _get(row, "ocr_text", "图片OCR", "图片文字")
    tags = _parse_list(_get(row, "tags", "标签"))
    if not tags:
        tags = classify_tags(" ".join([title, content, ocr_text]))
    image_urls = _parse_list(_get(row, "image_urls", "图片链接", "images"))

    post = RawPost(
        source_platform=_get(row, "source_platform", "平台") or "xiaohongshu",
        keyword=_get(row, "keyword", "关键词") or "manual",
        source_url=_get(row, "source_url", "链接", "url"),
        feed_id=_get(row, "feed_id", "note_id", "笔记ID"),
        xsec_token=_get(row, "xsec_token"),
        title=title,
        author=_get(row, "author", "作者"),
        published_at=_get(row, "published_at", "发布时间"),
        collected_at=_get(row, "collected_at", "采集时间") or now_iso(),
        content=content,
        image_urls=image_urls,
        ocr_text=ocr_text,
        tags=tags,
        raw_json=raw_json,
    )
    post.finalize_hash()
    return post


def _get(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None:
            return str(value).strip()
    return ""


def _parse_list(value: str) -> list[str]:
    if not value:
        return []
    stripped = value.strip()
    if stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item).strip()]
        except json.JSONDecodeError:
            pass
    normalized = stripped.replace("，", ",").replace("；", ";").replace("\n", ";")
    parts = []
    for segment in normalized.replace(";", ",").split(","):
        item = segment.strip()
        if item:
            parts.append(item)
    return parts

