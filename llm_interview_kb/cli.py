from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import load_config, parse_csv
from .feishu import FeishuClient, FeishuError
from .feishu_oauth import login as feishu_oauth_login, status as feishu_oauth_status, OAuthError
from .llm_note_import import write_llm_interview_note_export, import_llm_note_to_db
from .mediacrawler_import import import_mediacrawler_exports, run_mediacrawler_search
from .pipeline import create_feishu_kb_docs, crawl, export_markdown, import_link, import_manual, init_project, sync_feishu
from .status import build_status_report


def _configure_stdio() -> None:
    """Keep Chinese/emoji CLI output readable in default Windows consoles."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = argparse.ArgumentParser(prog="llm-interview-kb")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create local data directories and SQLite database.")

    crawl_parser = sub.add_parser("crawl", help="Run Xiaohongshu crawl and extraction.")
    crawl_parser.add_argument("--keywords", help="Comma-separated keyword override.")
    crawl_parser.add_argument("--limit", type=int, help="Posts per keyword.")
    crawl_parser.add_argument("--provider", choices=["mcp", "xhs-cli", "edge"], help="Xiaohongshu provider override.")
    crawl_parser.add_argument("--mock", action="store_true", help="Use mock data; does not call Xiaohongshu MCP.")
    crawl_parser.add_argument("--sync-feishu", action="store_true", help="Export and sync to Feishu after crawl.")

    import_parser = sub.add_parser("import-manual", help="Import manually collected Xiaohongshu posts from CSV/JSON.")
    import_parser.add_argument("path", help="CSV, JSON, or JSONL file path.")
    import_parser.add_argument("--sync-feishu", action="store_true", help="Export and sync to Feishu after import.")

    link_parser = sub.add_parser("import-link", help="Import a single Xiaohongshu, Bilibili, Feishu, Zhihu, or generic web URL.")
    link_parser.add_argument("url", help="Xiaohongshu / Bilibili / Feishu / Zhihu / web URL.")
    link_parser.add_argument("--transcript-file", help="Optional transcript/subtitle file for video URLs.")
    link_parser.add_argument("--sync-feishu", action="store_true", help="Export and sync to Feishu after import.")

    video_parser = sub.add_parser("import-video", help="\u62c9 B \u7ad9/YouTube \u89c6\u9891\u5b57\u5e55\uff08\u53ef\u9009 Whisper \u5151\u5e95\uff09\u4e26\u5165\u5e93\u3002")
    video_parser.add_argument("url", help="B\u7ad9 / YouTube \u7b49 yt-dlp \u652f\u6301\u7684\u89c6\u9891\u94fe\u63a5")
    video_parser.add_argument("--whisper", action="store_true", help="\u542f\u7528 faster-whisper \u672c\u5730\u8f6c\u5199\uff08\u9700 ffmpeg + faster-whisper\uff09")
    video_parser.add_argument("--whisper-model", default="", help="\u8986\u76d6 WHISPER_MODEL\uff08\u9ed8\u8ba4 base\uff09")
    video_parser.add_argument("--sync-feishu", action="store_true", help="Export and sync to Feishu after import.")

    sub.add_parser("export", help="Export Markdown docs from SQLite.")
    note_parser = sub.add_parser("import-llm-note", help="Convert local wdndev/llm_interview_note Markdown into one export.")
    note_parser.add_argument("--repo-path", default="external/llm_interview_note", help="Local llm_interview_note repo path.")
    note_parser.add_argument("--bundle", action="store_true", help="Use legacy single-bundle output (default: bucket into 13-doc structure).")
    note_parser.add_argument("--sync-feishu", action="store_true", help="Export and sync to Feishu after import.")

    rewrite_parser = sub.add_parser("answer-rewrite", help="\u8c03\u7528 LLM \u91cd\u5199 pending \u95ee\u9898\u7684\u7b54\u6848\uff08\u7b97\u6cd5 trick + \u4ee3\u7801 + \u6570\u636e\u6d41\uff09")
    rewrite_parser.add_argument("--limit", type=int, default=5, help="\u672c\u6b21\u6700\u591a\u91cd\u5199\u591a\u5c11\u9898\u3002")
    rewrite_parser.add_argument("--categories", default="", help="\u9017\u53f7\u9694\u5f00\u7684\u5206\u7c7b\u8fc7\u6ee4\uff0c\u4f8b\u5982 'LLM\u57fa\u7840,RAG/AI\u641c\u7d22'")
    rewrite_parser.add_argument("--max-tokens", type=int, default=2048, help="\u5355\u9898\u7b54\u6848\u6700\u5927 token \u6570\uff0c\u7f51\u7edc\u4e0d\u7a33\u65f6\u53ef\u8c03\u5c0f\u3002")
    rewrite_parser.add_argument("--local-fallback", action="store_true", help="\u4e0d\u8c03\u7528 LLM\uff0c\u7528\u672c\u5730\u89c4\u5219\u751f\u6210\u515c\u5e95\u7b54\u6848\u3002")
    rewrite_parser.add_argument("--empty-only", action="store_true", help="\u53ea\u5904\u7406\u7b54\u6848\u4e3a\u7a7a\u7684\u9898\u76ee\u3002")
    rewrite_parser.add_argument("--sync-feishu", action="store_true", help="Export and sync to Feishu after rewrite.")

    ocr_parser = sub.add_parser("ocr-check", help="\u9a8c\u8bc1 OCR \u7ba1\u7ebf\uff1a\u62c9\u4e00\u5f20\u56fe \u2192 \u8dd1 ocr_images \u2192 \u6253\u5370\u8bc6\u522b\u7ed3\u679c\u3002")
    ocr_parser.add_argument("--url", default="https://upload.wikimedia.org/wikipedia/commons/thumb/3/3a/Test-Logo.svg/240px-Test-Logo.svg.png", help="\u6d4b\u8bd5\u56fe URL")
    ocr_parser.add_argument("--engine", default="", help="\u8986\u76d6 OCR_ENGINE")

    frame_ocr_parser = sub.add_parser("video-frame-ocr-check", help="\u62bd\u53d6\u672c\u5730\u89c6\u9891\u5e27\u5e76\u5c1d\u8bd5 OCR\uff0c\u7528\u4e8e\u68c0\u67e5\u89c6\u9891\u753b\u9762\u6587\u5b57\u3002")
    frame_ocr_parser.add_argument("path", help="\u672c\u5730 mp4/mov \u7b49\u89c6\u9891\u8def\u5f84")
    frame_ocr_parser.add_argument("--engine", default="", help="\u8986\u76d6 OCR_ENGINE\uff1anone / pytesseract / vision")
    frame_ocr_parser.add_argument("--max-frames", type=int, default=6, help="\u6700\u591a\u62bd\u53d6\u5e27\u6570")

    mcp_parser = sub.add_parser("xhs-mcp-check", help="\u8bca\u65ad xhs MCP \u7aef\u70b9\uff08\u5982 xpzouying/xiaohongshu-mcp\uff09\u662f\u5426\u53ef\u7528\u5e76\u5217\u51fa tools\u3002")
    mcp_parser.add_argument("--endpoint", default="", help="\u8986\u76d6 XHS_MCP_URL")
    sub.add_parser("resume-analyze", help="Generate resume gap plan Markdown.")
    sub.add_parser("status", help="Show local automation readiness.")

    check_parser = sub.add_parser("feishu-check", help="Validate Feishu credentials.")
    check_parser.add_argument("--create-test-doc", action="store_true", help="Also create a test document.")
    sub.add_parser("feishu-login", help="Run OAuth flow to get user_access_token (needed for personal Feishu).")
    sub.add_parser("feishu-status", help="Show local OAuth token status.")
    sub.add_parser("feishu-init", help="Create the Feishu knowledge-base documents.")
    sub.add_parser("feishu-sync", help="Sync exported Markdown to Feishu.")

    trans_parser = sub.add_parser("transcribe-posts", help="对已入库帖子里的视频 URL 跑 yt-dlp + Whisper 转录，写回 transcript_text。")
    trans_parser.add_argument("--id", type=int, default=0, help="只处理指定 post id（默认扫所有缺字幕的）。")
    trans_parser.add_argument("--model-size", default="small", help="faster-whisper 模型：tiny/base/small/medium。")
    trans_parser.add_argument("--language", default="zh", help="语言提示，默认 zh。空字符串=自动检测。")
    trans_parser.add_argument("--limit", type=int, default=0, help="最多处理几条。")
    trans_parser.add_argument("--force", action="store_true", help="忽略已有 transcript_text，重跑。")

    jd_parser = sub.add_parser("jd-analyze", help="输入岗位 JD，生成简历匹配、自我介绍、资料搜索和面试作战计划。")
    jd_parser.add_argument("--jd-file", default="", help="包含 JD 文本的本地文件。")
    jd_parser.add_argument("--role-title", default="", help="岗位名称，可选。")
    jd_parser.add_argument("--feedback", default="", help="追问或重写要求，例如：多找牛客面经，重点补 vLLM。")
    jd_parser.add_argument("--sync-feishu", action="store_true", help="生成后直接写入 JD 飞书文档。")
    jd_parser.add_argument("--crawl-interviews", action="store_true", help="按 JD 自动生成关键词并采集小红书面经。")
    jd_parser.add_argument("--import-nowcoder", action="store_true", help="按 JD 搜索并抓取牛客讨论帖正文入库。")
    jd_parser.add_argument("--crawl-limit", type=int, default=2, help="每个 JD 面经关键词最多采集几条。")

    nowcoder_parser = sub.add_parser("nowcoder-import", help="搜索牛客讨论帖/面经并抓取正文入库。")
    nowcoder_parser.add_argument("--query", default="算法工程师 面经", help="牛客搜索关键词。")
    nowcoder_parser.add_argument("--role-title", default="", help="岗位名称，可选。")
    nowcoder_parser.add_argument("--limit", type=int, default=5, help="最多抓取几条。")
    nowcoder_parser.add_argument("--sync-feishu", action="store_true", help="入库后同步飞书知识库。")

    web_parser = sub.add_parser("web-import", help="抓取知乎或普通网页正文并入库。")
    web_parser.add_argument("url", help="知乎文章/回答或普通网页 URL。")
    web_parser.add_argument("--sync-feishu", action="store_true", help="入库后同步飞书知识库。")

    mc_run_parser = sub.add_parser("mediacrawler-run", help="调用外部 MediaCrawler 搜索小红书/知乎，并把 JSONL 结果入库。")
    mc_run_parser.add_argument("--platform", choices=["xhs", "zhihu"], default="xhs", help="MediaCrawler 平台。")
    mc_run_parser.add_argument("--keywords", default="", help="关键词，多个用英文逗号分隔；留空则使用 MediaCrawler 自身配置。")
    mc_run_parser.add_argument("--root", default="", help="MediaCrawler 仓库路径；默认 external/MediaCrawler 或 MEDIACRAWLER_ROOT。")
    mc_run_parser.add_argument("--login-type", default="", help="qrcode / cookie / phone；默认 MEDIACRAWLER_LOGIN_TYPE 或 qrcode。")
    mc_run_parser.add_argument("--no-import", action="store_true", help="只运行 MediaCrawler，不把产物导入本知识库。")
    mc_run_parser.add_argument("--sync-feishu", action="store_true", help="导入后同步飞书知识库。")

    mc_import_parser = sub.add_parser("mediacrawler-import", help="导入 MediaCrawler 已生成的 JSONL/JSON 结果。")
    mc_import_parser.add_argument("--platform", default="all", help="xhs / zhihu / all。")
    mc_import_parser.add_argument("--root", default="", help="MediaCrawler 仓库路径；默认 external/MediaCrawler 或 MEDIACRAWLER_ROOT。")
    mc_import_parser.add_argument("--sync-feishu", action="store_true", help="导入后同步飞书知识库。")

    sub.add_parser("zhihu-check", help="检查本机知乎 Cookie / 登录态是否可用于网页入库。")
    zhihu_login_parser = sub.add_parser("zhihu-login", help="打开本地 Edge 刷新知乎登录态，并保存到 data/zhihu_cookies.json。")
    zhihu_login_parser.add_argument("--url", default="https://www.zhihu.com/signin", help="登录后要打开/验证的知乎页面。")
    zhihu_login_parser.add_argument("--wait-seconds", type=int, default=180, help="等待浏览器登录完成的秒数。")

    bot_parser = sub.add_parser("bot", help="启动飞书机器人 (长轮询模式, 支持 /jd /link /stats 命令)。")
    bot_parser.add_argument("--timeout", default="", help="运行时长限制, 如 10m, 1h; 为空则永久运行。")

    args = parser.parse_args(argv)
    config = load_config()

    try:
        if args.command == "init":
            init_project(config)
            print(f"Initialized database: {config.db_path}")
            return 0

        if args.command == "import-manual":
            result = import_manual(config, Path(args.path))
            print(f"Manual import finished: {result}")
            paths = export_markdown(config)
            print("Exported:")
            for path in paths.values():
                print(f"  {path}")
            if args.sync_feishu:
                ids = sync_feishu(config)
                print("Feishu synced document IDs:")
                for key, doc_id in ids.items():
                    print(f"  {key}: {doc_id}")
            return 0

        if args.command == "crawl":
            keywords = parse_csv(args.keywords, config.keywords) if args.keywords else config.keywords
            result = crawl(config, keywords=keywords, limit=args.limit, mock=args.mock, provider=args.provider)
            print(f"Crawl finished: {result}")
            paths = export_markdown(config)
            print("Exported:")
            for path in paths.values():
                print(f"  {path}")
            if args.sync_feishu:
                ids = sync_feishu(config)
                print("Feishu synced document IDs:")
                for key, doc_id in ids.items():
                    print(f"  {key}: {doc_id}")
            return 0

        if args.command == "import-link":
            transcript_path = Path(args.transcript_file) if args.transcript_file else None
            result = import_link(config, args.url, transcript_path)
            print(f"Link import finished: {result}")
            paths = export_markdown(config)
            print("Exported:")
            for path in paths.values():
                print(f"  {path}")
            if args.sync_feishu:
                ids = sync_feishu(config)
                print("Feishu synced document IDs:")
                for key, doc_id in ids.items():
                    print(f"  {key}: {doc_id}")
            return 0

        if args.command == "import-video":
            from .video_import import fetch_video_transcript, probe_video_info, VideoImportError
            from .db import InterviewDB
            from .extract import classify_tags
            from .models import RawPost, now_iso
            init_project(config)
            try:
                info = probe_video_info(args.url)
            except VideoImportError as exc:
                print(f"[FAIL] probe: {exc}")
                return 1
            print(f"\u89c6\u9891: {info.get('title','?')} | uploader={info.get('uploader','')} | duration={info.get('duration',0)}s")
            try:
                transcript, source = fetch_video_transcript(
                    args.url,
                    enable_whisper=args.whisper or config.video_auto_transcribe,
                    whisper_model=args.whisper_model or config.whisper_model,
                )
            except VideoImportError as exc:
                print(f"[FAIL] transcript: {exc}")
                return 1
            print(f"transcript source={source} length={len(transcript)}")
            platform = "bilibili" if "bilibili" in args.url or "b23.tv" in args.url else "video"
            post = RawPost(
                source_platform=platform,
                keyword="video-link",
                source_url=info.get("webpage_url", args.url),
                title=info.get("title", "") or args.url,
                author=info.get("uploader", ""),
                published_at="",
                collected_at=now_iso(config.timezone),
                content=transcript,
                image_urls=[],
                ocr_text="",
                tags=classify_tags(info.get("title", "") + "\n" + transcript),
                raw_json={"url": args.url, "transcript_source": source, "info": info},
            )
            post.finalize_hash()
            db = InterviewDB(config.db_path)
            try:
                inserted = db.upsert_post(post)
            finally:
                db.close()
            print(f"\u5165\u5e93\u5b8c\u6210\uff08{'\u65b0\u589e' if inserted else '\u5df2\u5b58\u5728/\u66f4\u65b0'}\uff09: {post.content_hash}")
            paths = export_markdown(config)
            print("Exported:")
            for path in paths.values():
                print(f"  {path}")
            if args.sync_feishu:
                ids = sync_feishu(config)
                print("Feishu synced:")
                for key, doc_id in ids.items():
                    print(f"  {key}: {doc_id}")
            return 0

        if args.command in {"export", "resume-analyze"}:
            if args.command == "resume-analyze":
                init_project(config)
            paths = export_markdown(config)
            for path in paths.values():
                print(path)
            return 0

        if args.command == "import-llm-note":
            if args.bundle:
                path = write_llm_interview_note_export(Path(args.repo_path), config.export_dir)
                print(path)
                return 0
            init_project(config)
            from .db import InterviewDB
            db = InterviewDB(config.db_path)
            try:
                counts = import_llm_note_to_db(Path(args.repo_path), db)
            finally:
                db.close()
            print("Routed llm_interview_note chapters into questions table:")
            for cat, n in sorted(counts.items(), key=lambda x: -x[1]):
                print(f"  {cat}: {n}")
            paths = export_markdown(config)
            print("Exported:")
            for p in paths.values():
                print(f"  {p}")
            if args.sync_feishu:
                ids = sync_feishu(config)
                print("Feishu synced:")
                for key, doc_id in ids.items():
                    print(f"  {key}: {doc_id}")
            return 0

        if args.command == "status":
            print(build_status_report(config))
            return 0

        if args.command == "answer-rewrite":
            from .db import InterviewDB
            from .answer_rewrite import rewrite_pending_answers
            cats = [c.strip() for c in (args.categories or "").split(",") if c.strip()] or None
            db = InterviewDB(config.db_path)
            try:
                result = rewrite_pending_answers(
                    db,
                    limit=args.limit,
                    categories=cats,
                    max_tokens=args.max_tokens,
                    local_fallback=args.local_fallback,
                    empty_only=args.empty_only,
                )
            finally:
                db.close()
            print(f"Rewrite done: total={result.total} rewritten={result.rewritten} skipped={result.skipped} failed={result.failed}")
            paths = export_markdown(config)
            print("Exported:")
            for p in paths.values():
                print(f"  {p}")
            if args.sync_feishu:
                ids = sync_feishu(config)
                print("Feishu synced:")
                for key, doc_id in ids.items():
                    print(f"  {key}: {doc_id}")
            return 0

        if args.command == "ocr-check":
            from .ocr import ocr_images
            engine = (args.engine or config.ocr_engine or "none").strip().lower()
            print(f"OCR_ENGINE={engine}")
            print(f"\u62c9\u53d6: {args.url}")
            text = ocr_images([args.url], engine=engine)
            print(f"\u8bc6\u522b\u7ed3\u679c (\u957f\u5ea6 {len(text)}):")
            if text:
                print(text)
            else:
                hints = {
                    "none": "OCR_ENGINE=none \u65f6\u76f4\u63a5\u8df3\u8fc7\u3002\u5c1d\u8bd5: --engine pytesseract \u6216 --engine vision",
                    "pytesseract": "Tesseract \u672a\u5b89\u88c5\u6216\u56fe\u7247\u4e0d\u542b\u6587\u5b57\u3002\u5b89\u88c5: https://github.com/UB-Mannheim/tesseract/wiki",
                    "vision": "vision/qwen-vision \u5f15\u64ce\u9700\u8981\u652f\u6301\u591a\u6a21\u6001\u7684 API\uff08\u67e5\u770b stderr \u63d0\u793a\uff09\u3002SJTU Qwen \u76ee\u524d\u8fd4\u56de 500\uff0c\u53ef\u6539\u7528 pytesseract\u3002",
                }
                print(f"(\u7a7a\u2014\u2014{hints.get(engine, '\u56fe\u7247\u4e0d\u542b\u6587\u5b57\u6216\u5f15\u64ce\u9519\u8bef')})")
            return 0

        if args.command == "video-frame-ocr-check":
            from .video_frame_ocr import ocr_video_frames, VideoFrameOCRError
            engine = (args.engine or config.ocr_engine or "none").strip().lower()
            try:
                frames, text = ocr_video_frames(Path(args.path), engine=engine, max_frames=args.max_frames)
            except VideoFrameOCRError as exc:
                print(f"[FAIL] {exc}")
                return 1
            print(f"OCR_ENGINE={engine}")
            print(f"frames={len(frames)}")
            for frame in frames:
                print(f"  {frame}")
            print(f"\u8bc6\u522b\u7ed3\u679c (\u957f\u5ea6 {len(text)}):")
            print(text or "(\u7a7a\u2014\u2014\u89c6\u9891\u5e27\u5df2\u62bd\u53d6\uff1bOCR_ENGINE=none \u6216 OCR \u5f15\u64ce\u4e0d\u53ef\u7528\u65f6\u4e0d\u4f1a\u8bc6\u522b\u6587\u5b57\u3002)")
            return 0

        if args.command == "xhs-mcp-check":
            from .mcp_client import MCPClient, MCPError
            endpoint = args.endpoint or config.xhs_mcp_url
            print(f"Endpoint: {endpoint}")
            client = MCPClient(endpoint, config.request_timeout_seconds)
            try:
                tools = client.list_tools()
            except MCPError as exc:
                print(f"[FAIL] MCP \u4e0d\u53ef\u8fbe: {exc}")
                print("\u63d0\u793a\uff1a\u8bf7\u5148\u542f\u52a8 xpzouying/xiaohongshu-mcp \u670d\u52a1\uff0c\u9ed8\u8ba4\u7aef\u53e3 18060\u3002")
                return 1
            names = [t.get("name") for t in tools.get("tools", []) if isinstance(t, dict)]
            print(f"[OK] \u53d1\u73b0 {len(names)} \u4e2a tool: {names}")
            print(f"\u5f53\u524d\u914d\u7f6e: XHS_SEARCH_TOOL={config.xhs_search_tool}, XHS_DETAIL_TOOL={config.xhs_detail_tool}")
            if names and config.xhs_search_tool not in names:
                print(f"[WARN] XHS_SEARCH_TOOL \u4e0d\u5728 tools \u4e2d\uff0c\u8bf7\u4ece\u4e0a\u8868\u9009\u4e00\u4e2a\u8bbe\u7f6e\u5230 .env\u3002")
            return 0

        if args.command == "jd-analyze":
            from .jd_analyzer import analyze_jd, build_jd_interview_keywords
            if args.jd_file:
                jd_text = Path(args.jd_file).read_text(encoding="utf-8", errors="ignore")
            else:
                print("请通过 --jd-file 传入 JD 文本文件。")
                return 1
            report = analyze_jd(
                config,
                jd_text,
                role_title=args.role_title,
                feedback=args.feedback,
                sync_to_feishu=args.sync_feishu,
            )
            print(report)
            if args.crawl_interviews:
                keywords = build_jd_interview_keywords(args.role_title, jd_text)
                result = crawl(
                    config,
                    keywords=keywords,
                    limit=max(1, int(args.crawl_limit or 2)),
                    provider=config.xhs_provider,
                    mock=(config.xhs_provider == "mock"),
                )
                print(f"JD 面经采集关键词: {keywords}")
                print(f"JD 面经采集结果: {result}")
                if args.sync_feishu:
                    print(f"整体知识库同步结果: {sync_feishu(config)}")
            if args.import_nowcoder:
                from .nowcoder_import import import_nowcoder_interviews
                query = f"{args.role_title} 面经" if args.role_title else "算法工程师 面经"
                result = import_nowcoder_interviews(config, query=query, role_title=args.role_title, limit=args.crawl_limit)
                print(f"牛客正文入库结果: {result}")
                if args.sync_feishu:
                    print(f"整体知识库同步结果: {sync_feishu(config)}")
            return 0

        if args.command == "nowcoder-import":
            from .nowcoder_import import import_nowcoder_interviews
            result = import_nowcoder_interviews(config, query=args.query, role_title=args.role_title, limit=args.limit)
            print(f"Nowcoder import finished: {result}")
            if args.sync_feishu:
                print(f"Feishu synced: {sync_feishu(config)}")
            return 0

        if args.command == "web-import":
            result = import_link(config, args.url, None)
            print(f"Web import finished: {result}")
            paths = export_markdown(config)
            print("Exported:")
            for path in paths.values():
                print(f"  {path}")
            if args.sync_feishu:
                print(f"Feishu synced: {sync_feishu(config)}")
            return 0

        if args.command == "mediacrawler-run":
            result = run_mediacrawler_search(
                config,
                platform=args.platform,
                keywords=args.keywords,
                root=args.root or None,
                login_type=args.login_type,
                import_after=not args.no_import,
            )
            print(f"MediaCrawler run finished: {result}")
            if result.get("exit_code") != 0:
                return int(result.get("exit_code") or 1)
            if not args.no_import:
                paths = export_markdown(config)
                print("Exported:")
                for path in paths.values():
                    print(f"  {path}")
                if args.sync_feishu:
                    print(f"Feishu synced: {sync_feishu(config)}")
            return 0

        if args.command == "mediacrawler-import":
            result = import_mediacrawler_exports(config, root=args.root or None, platforms=[args.platform])
            print(f"MediaCrawler import finished: {result}")
            paths = export_markdown(config)
            print("Exported:")
            for path in paths.values():
                print(f"  {path}")
            if args.sync_feishu:
                print(f"Feishu synced: {sync_feishu(config)}")
            return 0

        if args.command == "zhihu-check":
            from .link_import import zhihu_auth_status
            result = zhihu_auth_status(timeout=config.request_timeout_seconds)
            print(f"cookie_found={result['cookie_found']}")
            print(f"has_z_c0={result['has_z_c0']}")
            print(f"has_d_c0={result['has_d_c0']}")
            print(f"api_status={result['api_status']}")
            print(f"authenticated={result['authenticated']}")
            print(f"message={result['message']}")
            return 0

        if args.command == "zhihu-login":
            from .link_import import refresh_zhihu_cookie_via_browser
            print("即将打开本地 Edge 窗口刷新知乎登录态。账号密码/验证码请只在浏览器中输入，不会写入终端输出。")
            result = refresh_zhihu_cookie_via_browser(config, url=args.url, wait_seconds=args.wait_seconds)
            print(f"cookie_found={result['cookie_found']}")
            print(f"has_z_c0={result['has_z_c0']}")
            print(f"has_d_c0={result['has_d_c0']}")
            print(f"api_status={result['api_status']}")
            print(f"authenticated={result['authenticated']}")
            print(f"cookie_file={result.get('cookie_file', '')}")
            print(f"profile_dir={result.get('profile_dir', '')}")
            print(f"message={result['message']}")
            return 0

        if args.command == "feishu-check":
            client = FeishuClient(config)
            token = client.tenant_access_token()
            print(f"Feishu token OK, length={len(token)}")
            if args.create_test_doc:
                doc = client.create_document("llm-interview-kb 权限测试")
                print(f"Created test doc: {doc.document_id}")
            return 0

        if args.command == "feishu-login":
            if (config.feishu_backend or "").lower() == "lark-cli":
                from . import feishu_lark
                if feishu_lark.is_logged_in():
                    print("✅ lark-cli 已登录，token 有效。")
                else:
                    print("即将启动 lark-cli device-code 登录，请按终端提示在浏览器完成授权…")
                    feishu_lark.login_kb_scopes()
                    print("✅ 登录完成。")
                return 0
            token = feishu_oauth_login(config)
            scope = token.get("scope", "")
            print(f"✅ 登录成功。scope={scope}; expires_in={token['expires_at']-int(__import__('time').time())}s")
            print(f"token 已存入 {config.data_dir / 'feishu_token.json'}")
            return 0

        if args.command == "feishu-status":
            import json as _json
            if (config.feishu_backend or "").lower() == "lark-cli":
                from . import feishu_lark
                print(_json.dumps(feishu_lark.auth_status(), ensure_ascii=False, indent=2))
                return 0
            print(_json.dumps(feishu_oauth_status(config), ensure_ascii=False, indent=2))
            return 0

        if args.command == "feishu-init":
            ids = create_feishu_kb_docs(config)
            print("Add these to .env (folder + doc tokens):")
            for key, doc_id in ids.items():
                if key == "__folder__":
                    print(f"FEISHU_KB_FOLDER_TOKEN={doc_id}")
                else:
                    env_name = f"FEISHU_{key.upper()}_DOC_ID"
                    print(f"{env_name}={doc_id}")
            return 0

        if args.command == "feishu-sync":
            ids = sync_feishu(config)
            for key, doc_id in ids.items():
                print(f"{key}: {doc_id}")
            return 0

        if args.command == "transcribe-posts":
            from . import transcribe as _trans
            import json as _json
            import sqlite3 as _sql
            db_path = config.db_path
            conn = _sql.connect(str(db_path))
            conn.row_factory = _sql.Row
            try:
                conn.execute("ALTER TABLE posts ADD COLUMN transcript_text TEXT")
                conn.commit()
            except _sql.OperationalError:
                pass
            where = ["1=1"]
            params: list = []
            if args.id:
                where.append("id = ?"); params.append(args.id)
            if not args.force:
                where.append("(transcript_text IS NULL OR transcript_text = '')")
            rows = conn.execute(f"SELECT id,title,image_urls_json,source_url FROM posts WHERE {' AND '.join(where)} ORDER BY id", params).fetchall()
            count = 0
            for r in rows:
                urls = _json.loads(r["image_urls_json"] or "[]")
                video_urls = [u for u in urls if ".mp4" in u.lower() or "/video/" in u.lower()]
                if not video_urls and r["source_url"] and ("bilibili.com" in r["source_url"] or "youtube.com" in r["source_url"]):
                    video_urls = [r["source_url"]]
                if not video_urls:
                    continue
                if args.limit and count >= args.limit:
                    break
                print(f"[#{r['id']}] {r['title'][:40]} → 视频 {len(video_urls)} 条", flush=True)
                texts: list[str] = []
                for vurl in video_urls:
                    print(f"  • 转录: {vurl[:80]}", flush=True)
                    t = _trans.transcribe_url(vurl, model_size=args.model_size, language=(args.language or None) or None)
                    if t:
                        texts.append(t)
                    else:
                        print("    ✗ 失败", flush=True)
                if texts:
                    merged = "\n\n---\n\n".join(texts)
                    conn.execute("UPDATE posts SET transcript_text = ?, updated_at = datetime('now') WHERE id = ?", (merged, r["id"]))
                    conn.commit()
                    count += 1
                    print(f"  ✓ 已写入 {len(merged)} 字", flush=True)
            print(f"完成，共更新 {count} 条。")
            return 0

        if args.command == "bot":
            from .feishu_bot import run_bot
            run_bot(config, timeout=args.timeout)
            return 0

    except FeishuError as exc:
        print(f"Feishu error: {exc}", file=sys.stderr)
        return 2
    except OAuthError as exc:
        print(f"OAuth error: {exc}", file=sys.stderr)
        return 3
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
