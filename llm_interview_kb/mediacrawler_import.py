from __future__ import annotations

import json
import os
import shutil
import site
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any, Iterable

from .config import Config, ensure_dirs
from .db import InterviewDB
from .extract import extract_questions, classify_tags
from .models import RawPost, now_iso

SUPPORTED_PLATFORMS = {"xhs", "zhihu"}


def mediacrawler_root(config: Config, root: str | Path | None = None) -> Path:
    raw = root or config.mediacrawler_root or "external/MediaCrawler"
    path = Path(raw).expanduser()
    return path.resolve() if path.is_absolute() else (config.root / path).resolve()


def mediacrawler_data_path(config: Config) -> Path:
    raw = config.mediacrawler_data_path or "data/mediacrawler"
    path = Path(raw).expanduser()
    return path.resolve() if path.is_absolute() else (config.root / path).resolve()


def import_mediacrawler_exports(
    config: Config,
    root: str | Path | None = None,
    platforms: Iterable[str] | None = None,
) -> dict[str, int]:
    ensure_dirs(config)
    target_platforms = _normalize_platforms(platforms)
    search_roots = _candidate_data_roots(config, mediacrawler_root(config, root))
    records: list[RawPost] = []
    files_seen = 0
    for data_root in search_roots:
        for platform in target_platforms:
            for file_path in _content_files(data_root, platform):
                files_seen += 1
                for item in _read_records(file_path):
                    post = media_item_to_post(platform, item)
                    if post:
                        records.append(post)

    db = InterviewDB(config.db_path)
    new_posts = 0
    new_questions = 0
    try:
        for post in records:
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
        return {
            "files": files_seen,
            "records": len(records),
            "new_posts": new_posts,
            "new_questions": new_questions,
            **db.stats(),
        }
    finally:
        db.close()


def run_mediacrawler_search(
    config: Config,
    platform: str,
    keywords: str,
    root: str | Path | None = None,
    login_type: str = "",
    import_after: bool = True,
) -> dict[str, Any]:
    platform = platform.strip().lower()
    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError("MediaCrawler platform only supports xhs / zhihu for this project.")
    project_root = mediacrawler_root(config, root)
    if not (project_root / "main.py").exists():
        raise RuntimeError(
            f"MediaCrawler not found at {project_root}. Run scripts\\install_mediacrawler.ps1 first, "
            "or set MEDIACRAWLER_ROOT."
        )
    uv = _uv_executable()
    if not uv:
        raise RuntimeError("uv not found. Run scripts\\install_mediacrawler.ps1 first or set MEDIACRAWLER_UV.")
    data_path = mediacrawler_data_path(config)
    data_path.mkdir(parents=True, exist_ok=True)
    cookie_header = _cookie_header_for_platform(config, platform)
    env_login_type = os.getenv("MEDIACRAWLER_LOGIN_TYPE", "").strip()
    login_type = (login_type or ("cookie" if cookie_header else env_login_type)).strip()
    if not login_type:
        login_type = "qrcode"
    enable_comments = os.getenv("MEDIACRAWLER_ENABLE_COMMENTS", "false").strip().lower() in {"1", "true", "yes", "on"}
    headless = os.getenv("MEDIACRAWLER_HEADLESS", "false").strip().lower() in {"1", "true", "yes", "on"}
    cmd = [
        uv,
        "run",
        "python",
        "main.py",
        "--platform",
        platform,
        "--lt",
        login_type,
        "--type",
        "search",
        "--save_data_option",
        "jsonl",
        "--save_data_path",
        str(data_path),
        "--get_comment",
        "true" if enable_comments else "false",
        "--headless",
        "true" if headless else "false",
    ]
    if login_type == "cookie" and cookie_header:
        cmd.extend(["--cookies", cookie_header])
    keywords = (keywords or "").strip()
    if keywords:
        cmd.extend(["--keywords", keywords])
    result = subprocess.run(
        cmd,
        cwd=project_root,
        env=_mediacrawler_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(os.getenv("MEDIACRAWLER_TIMEOUT_SECONDS", "1800")),
    )
    payload: dict[str, Any] = {
        "exit_code": result.returncode,
        "stdout_tail": _tail(_redact_secret(result.stdout, cookie_header)),
        "stderr_tail": _tail(_redact_secret(result.stderr, cookie_header)),
        "data_path": str(data_path),
        "login_type": login_type,
        "used_cookie": bool(cookie_header and login_type == "cookie"),
        "browser": _edge_browser_path() or os.getenv("MEDIACRAWLER_BROWSER_PATH", ""),
    }
    if result.returncode != 0:
        return payload
    if import_after:
        payload.update(import_mediacrawler_exports(config, root=project_root, platforms=[platform]))
    return payload


def media_item_to_post(platform: str, item: dict[str, Any]) -> RawPost | None:
    platform = platform.strip().lower()
    if platform == "xhs":
        return _xhs_item_to_post(item)
    if platform == "zhihu":
        return _zhihu_item_to_post(item)
    return None


def _cookie_header_for_platform(config: Config, platform: str) -> str:
    specific = os.getenv(f"MEDIACRAWLER_{platform.upper()}_COOKIES", "").strip()
    if specific:
        return specific
    common = os.getenv("MEDIACRAWLER_COOKIES", "").strip()
    if common:
        return common
    if platform == "xhs":
        try:
            from .xhs_edge import load_cookie_dict

            cookies = load_cookie_dict(config)
        except Exception:
            cookies = {}
        return "; ".join(f"{key}={value}" for key, value in cookies.items() if value)
    if platform == "zhihu":
        try:
            from .link_import import zhihu_cookie

            return zhihu_cookie()
        except Exception:
            return ""
    return ""


def _redact_secret(text: str, secret: str) -> str:
    if not text or not secret:
        return text or ""
    return text.replace(secret, "<redacted-cookie>")


def _mediacrawler_env() -> dict[str, str]:
    env = os.environ.copy()
    edge_path = os.getenv("MEDIACRAWLER_BROWSER_PATH", "").strip() or _edge_browser_path()
    if edge_path:
        env["MEDIACRAWLER_BROWSER_PATH"] = edge_path
    env.setdefault("MEDIACRAWLER_CDP_CONNECT_EXISTING", "false")
    return env


def _edge_browser_path() -> str:
    candidates = [
        os.path.expandvars(r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(Path(candidate).resolve())
    return ""


def _try_transcribe_xhs_video(video_url: str, timeout: int = 120) -> str:
    """尝试下载小红书视频并用 faster-whisper 转录。失败返回空字符串。"""
    import logging
    import tempfile
    import urllib.request
    logger = logging.getLogger(__name__)

    if not video_url or not video_url.startswith("http"):
        return ""

    try:
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tmp:
            tmp_path = Path(tmp.name)

        # 下载视频
        req = urllib.request.Request(video_url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://www.xiaohongshu.com/",
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                if len(data) < 10000:  # 太小的不是有效视频
                    return ""
                tmp_path.write_bytes(data)
        except Exception as e:
            logger.debug("XHS video download failed: %s", e)
            return ""

        # 转录
        from .transcribe import transcribe_file
        text = transcribe_file(tmp_path, model_size="small", language="zh")
        return text or ""
    except ImportError:
        logger.debug("faster-whisper not installed, skipping video transcription")
        return ""
    except Exception as e:
        logger.debug("XHS video transcription failed: %s", e)
        return ""
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


def _extract_comments(comments: Any) -> str:
    """从 MediaCrawler 评论数据中提取有用评论文本。"""
    if not comments or not isinstance(comments, list):
        return ""
    lines = []
    for c in comments[:15]:
        if isinstance(c, dict):
            nickname = str(c.get("nickname") or c.get("user_nickname") or "").strip()
            content = str(c.get("content") or c.get("comment_content") or "").strip()
            if content and len(content) > 5:
                lines.append(f"- {nickname}: {content}" if nickname else f"- {content}")
    return "\n".join(lines)


def _xhs_item_to_post(item: dict[str, Any]) -> RawPost | None:
    note_id = str(item.get("note_id") or "").strip()
    title = str(item.get("title") or "").strip()
    desc = str(item.get("desc") or "").strip()
    source_url = str(item.get("note_url") or "").strip()
    if not (note_id or source_url or title or desc):
        return None
    if not source_url and note_id:
        source_url = f"https://www.xiaohongshu.com/explore/{note_id}"
    image_urls = _image_urls(item.get("image_list"))
    video_url = str(item.get("video_url") or "").strip()
    if video_url:
        image_urls.extend([url.strip() for url in video_url.split(",") if url.strip()])

    # 视频转录：尝试下载并 ASR
    transcript = ""
    if video_url:
        transcript = _try_transcribe_xhs_video(video_url)

    # 评论提取
    comment_text = _extract_comments(item.get("comments"))

    # 组装内容
    content = desc
    if transcript:
        content += f"\n\n---\n【视频转录】\n{transcript}"
    if comment_text:
        content += f"\n\n---\n【热门评论】\n{comment_text}"

    keyword = str(item.get("source_keyword") or "").strip()
    tags = ["MediaCrawler", "小红书", *_tags(item.get("tag_list")), *classify_tags(title + "\n" + desc)]
    if transcript:
        tags.append("视频转录")
    post = RawPost(
        source_platform="mediacrawler-xhs",
        keyword=keyword,
        source_url=source_url,
        feed_id=note_id,
        xsec_token=str(item.get("xsec_token") or ""),
        title=title or desc[:80] or "MediaCrawler 小红书笔记",
        author=str(item.get("nickname") or ""),
        published_at=str(item.get("time") or ""),
        collected_at=now_iso(),
        content=content,
        image_urls=list(dict.fromkeys(image_urls)),
        tags=list(dict.fromkeys([tag for tag in tags if tag])),
        raw_json=item,
    )
    post.finalize_hash()
    return post


def _zhihu_item_to_post(item: dict[str, Any]) -> RawPost | None:
    content_id = str(item.get("content_id") or item.get("note_id") or "").strip()
    content_type = str(item.get("content_type") or "zhihu").strip()
    title = str(item.get("title") or item.get("question_title") or "").strip()
    desc = str(item.get("desc") or "").strip()
    content_text = str(item.get("content_text") or item.get("content") or desc).strip()
    source_url = str(item.get("content_url") or item.get("note_url") or item.get("url") or "").strip()
    question_id = str(item.get("question_id") or "").strip()
    if not source_url and question_id and content_id:
        source_url = f"https://www.zhihu.com/question/{question_id}/answer/{content_id}"
    if not (content_id or source_url or title or content_text):
        return None

    # 评论提取
    comment_text = _extract_comments(item.get("comments"))
    if comment_text:
        content_text += f"\n\n---\n【热门评论】\n{comment_text}"

    keyword = str(item.get("source_keyword") or "").strip()
    tags = ["MediaCrawler", "知乎", content_type, *classify_tags(title + "\n" + content_text)]
    post = RawPost(
        source_platform="mediacrawler-zhihu",
        keyword=keyword,
        source_url=source_url,
        feed_id=content_id,
        title=title or content_text[:80] or "MediaCrawler 知乎内容",
        author=str(item.get("user_nickname") or item.get("nickname") or ""),
        published_at=str(item.get("created_time") or ""),
        collected_at=now_iso(),
        content=content_text or desc,
        tags=list(dict.fromkeys([tag for tag in tags if tag])),
        raw_json=item,
    )
    post.finalize_hash()
    return post


def _candidate_data_roots(config: Config, root: Path) -> list[Path]:
    candidates = [mediacrawler_data_path(config), root / "data"]
    return list(dict.fromkeys(path for path in candidates if path.exists()))


def _uv_executable() -> str:
    configured = os.getenv("MEDIACRAWLER_UV", "").strip()
    names = [configured] if configured else ["uv"]
    for name in names:
        found = shutil.which(name)
        if found:
            return found
        path = Path(name).expanduser()
        if path.exists():
            return str(path.resolve())
    candidates = [
        Path(sysconfig.get_path("scripts", scheme="nt_user") or "") / "uv.exe",
        Path(sysconfig.get_path("scripts", scheme="posix_user") or "") / "uv",
        Path(site.USER_BASE) / "Scripts" / "uv.exe",
        Path(site.USER_BASE) / "bin" / "uv",
        Path(sys.prefix) / "Scripts" / "uv.exe",
        Path(sys.prefix) / "bin" / "uv",
        Path(sys.exec_prefix) / "Scripts" / "uv.exe",
        Path(sys.exec_prefix) / "bin" / "uv",
    ]
    for path in candidates:
        if path.exists():
            return str(path.resolve())
    return ""


def _content_files(data_root: Path, platform: str) -> list[Path]:
    base = data_root / platform
    files = list((base / "jsonl").glob("*_contents_*.jsonl"))
    files.extend((base / "json").glob("*_contents_*.json"))
    return sorted(files, key=lambda path: path.stat().st_mtime)


def _read_records(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".jsonl":
        records = []
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                records.append(item)
        return records
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    return []


def _normalize_platforms(platforms: Iterable[str] | None) -> list[str]:
    if not platforms:
        return ["xhs", "zhihu"]
    result = []
    for item in platforms:
        if not item:
            continue
        for platform in str(item).replace("，", ",").split(","):
            platform = platform.strip().lower()
            if platform == "all":
                result.extend(["xhs", "zhihu"])
            elif platform in SUPPORTED_PLATFORMS:
                result.append(platform)
            else:
                raise ValueError(f"Unsupported MediaCrawler platform: {platform}")
    return list(dict.fromkeys(result))


def _json_value(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text[0] in "[{":
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return value
    return value


def _image_urls(value: Any) -> list[str]:
    value = _json_value(value)
    urls: list[str] = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                url = item.get("url") or item.get("url_default") or item.get("src")
                if url:
                    urls.append(str(url))
            elif isinstance(item, str):
                urls.append(item)
    elif isinstance(value, str):
        urls.extend(part.strip() for part in value.split(",") if part.strip())
    return urls


def _tags(value: Any) -> list[str]:
    value = _json_value(value)
    if isinstance(value, list):
        tags = []
        for item in value:
            if isinstance(item, dict):
                tag = item.get("name") or item.get("tag_name") or item.get("title")
                if tag:
                    tags.append(str(tag))
            elif isinstance(item, str):
                tags.append(item)
        return tags
    if isinstance(value, str):
        return [part.strip() for part in value.replace("#", ",").split(",") if part.strip()]
    return []


def _tail(text: str, max_chars: int = 4000) -> str:
    text = text or ""
    return text[-max_chars:]
