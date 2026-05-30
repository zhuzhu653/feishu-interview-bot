from __future__ import annotations

import os
from pathlib import Path

from .config import Config, ensure_dirs
from .db import InterviewDB
from .extract import extract_questions
from .feishu import FeishuClient
from .feishu_oauth import get_user_access_token
from .manual_import import load_manual_posts
from .link_import import import_url_as_post
from .markdown import DOC_TITLES, write_exports
from .resume import build_resume_plan
from .xhs import XHSCrawler, mock_posts
from .xhs_cli import XHSCLICrawler
from .xhs_edge import XHSEdgeCrawler


def _auto_transcribe_post(config: Config, post, db: InterviewDB) -> None:
    """若帖子包含 mp4 / B 站 / YouTube 链接，自动跑 Whisper 写回 transcript_text。

    受环境变量 XHS_AUTO_TRANSCRIBE（默认 1=开启）与 WHISPER_MODEL 控制。
    单条失败仅打印告警，不阻塞主流程。
    """
    if os.getenv("XHS_AUTO_TRANSCRIBE", "1").strip() not in ("1", "true", "yes", "on"):
        return
    video_urls: list[str] = []
    for u in (post.image_urls or []):
        low = (u or "").lower()
        if ".mp4" in low or "video" in low:
            video_urls.append(u)
    if any(x in (post.source_url or "") for x in ("bilibili.com", "b23.tv", "youtube.com", "youtu.be")):
        video_urls.append(post.source_url)
    video_urls = [u for u in dict.fromkeys(video_urls) if u]
    if not video_urls:
        return
    # 已有字幕则跳过
    if (db.get_transcript(post.content_hash) or "").strip():
        return
    try:
        from .transcribe import transcribe_url
    except Exception as exc:  # pragma: no cover
        print(f"  [transcribe] 模块加载失败: {exc}")
        return
    model_size = os.getenv("WHISPER_MODEL", config.whisper_model or "small").strip() or "small"
    parts: list[str] = []
    for u in video_urls:
        try:
            print(f"  [transcribe] {model_size} <- {u[:80]}")
            text = transcribe_url(u, model_size=model_size, language="zh")
            if text:
                parts.append(f"### 视频字幕（{u}）\n\n{text}")
        except Exception as exc:
            print(f"  [transcribe] 失败 {u[:60]}: {exc}")
    if parts:
        db.set_transcript(post.content_hash, "\n\n".join(parts))


def init_project(config: Config) -> None:
    ensure_dirs(config)
    db = InterviewDB(config.db_path)
    db.close()


def crawl(
    config: Config,
    keywords: list[str] | None = None,
    limit: int | None = None,
    mock: bool = False,
    provider: str | None = None,
) -> dict[str, int]:
    ensure_dirs(config)
    db = InterviewDB(config.db_path)
    keywords = keywords or config.keywords
    limit = limit or config.crawl_limit_per_keyword
    provider = "mock" if mock else (provider or config.xhs_provider)
    if provider == "mock":
        crawler = None
    elif provider == "mcp":
        crawler = XHSCrawler(config)
    elif provider == "xhs-cli":
        crawler = XHSCLICrawler(config)
    elif provider == "edge":
        crawler = XHSEdgeCrawler(config)
    else:
        raise ValueError(f"Unknown XHS provider: {provider}")
    new_posts = 0
    new_questions = 0
    try:
        for keyword in keywords:
            posts = mock_posts(keyword, min(limit, 3)) if provider == "mock" else crawler.crawl_keyword(keyword, limit)
            for post in posts:
                inserted = db.upsert_post(post)
                if inserted:
                    new_posts += 1
                _auto_transcribe_post(config, post, db)
                questions = extract_questions(
                    post.content_hash,
                    post.source_url,
                    post.title,
                    "\n".join([post.content, post.ocr_text]),
                    post.tags,
                )
                new_questions += db.upsert_questions(questions)
        return {"new_posts": new_posts, "new_questions": new_questions, **db.stats()}
    finally:
        db.close()


def import_manual(config: Config, input_path: Path) -> dict[str, int]:
    ensure_dirs(config)
    db = InterviewDB(config.db_path)
    new_posts = 0
    new_questions = 0
    try:
        for post in load_manual_posts(input_path):
            inserted = db.upsert_post(post)
            if inserted:
                new_posts += 1
            questions = extract_questions(
                post.content_hash,
                post.source_url,
                post.title,
                "\n".join([post.content, post.ocr_text]),
                post.tags,
            )
            new_questions += db.upsert_questions(questions)
        return {"new_posts": new_posts, "new_questions": new_questions, **db.stats()}
    finally:
        db.close()


def import_link(config: Config, url: str, transcript_path: Path | None = None) -> dict[str, int]:
    ensure_dirs(config)
    db = InterviewDB(config.db_path)
    try:
        post = import_url_as_post(config, url, transcript_path)
        inserted = db.upsert_post(post)
        _auto_transcribe_post(config, post, db)
        questions = extract_questions(
            post.content_hash,
            post.source_url,
            post.title,
            "\n".join([post.content, post.ocr_text]),
            post.tags,
        )
        new_questions = db.upsert_questions(questions)
        return {"new_posts": 1 if inserted else 0, "new_questions": new_questions, **db.stats()}
    finally:
        db.close()


def export_markdown(config: Config) -> dict[str, Path]:
    ensure_dirs(config)
    db = InterviewDB(config.db_path)
    try:
        resume_plan = build_resume_plan(config.root)
        return write_exports(
            config.export_dir,
            db.stats(),
            db.list_posts(),
            db.list_questions(),
            resume_plan,
        )
    finally:
        db.close()


def _build_feishu_client(config: Config) -> FeishuClient:
    if config.feishu_sync_mode == "drive_import":
        token = get_user_access_token(config)
        return FeishuClient(config, user_access_token=token)
    return FeishuClient(config)


def sync_feishu(config: Config) -> dict[str, str]:
    paths = export_markdown(config)
    if config.feishu_backend == "lark-cli":
        from . import feishu_lark
        exports = {k: p.read_text(encoding="utf-8") for k, p in paths.items()}
        results = feishu_lark.sync_kb_docs(config, DOC_TITLES, exports)
        # 每日早报额外创建独立日期文档
        if "daily" in exports:
            try:
                from datetime import date
                feishu_lark.sync_daily_doc(config, date.today().isoformat(), exports["daily"])
            except Exception:
                pass  # 不影响主流程
        return results

    client = _build_feishu_client(config)
    results: dict[str, str] = {}
    for key, path in paths.items():
        markdown = path.read_text(encoding="utf-8")
        title = DOC_TITLES[key]
        doc = client.sync_markdown(
            title=title,
            markdown=markdown,
            document_id=config.feishu_doc_ids.get(key, ""),
            mode=config.feishu_sync_mode,
        )
        results[key] = doc.document_id
    return results


def create_feishu_kb_docs(config: Config) -> dict[str, str]:
    if config.feishu_backend == "lark-cli":
        from . import feishu_lark
        folder_token, ids = feishu_lark.create_kb_docs(config, DOC_TITLES)
        ids["__folder__"] = folder_token
        return ids

    client = _build_feishu_client(config)
    ids: dict[str, str] = {}
    for key, title in DOC_TITLES.items():
        if config.feishu_sync_mode == "drive_import":
            seed = f"# {title}\n\n> 由 llm_interview_kb 自动创建，等待首次同步覆盖。\n"
            doc = client.import_markdown_blocking(title, seed)
        else:
            doc = client.create_document(title)
        ids[key] = doc.document_id
    return ids
