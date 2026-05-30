from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import html as html_lib
import urllib.parse
import urllib.error
import urllib.request
import time
from pathlib import Path

from .config import Config
from .extract import classify_tags
from .models import RawPost, now_iso
from .xhs_edge import XHSEdgeCrawler, load_cookie_dict, _to_playwright_cookies


class LinkImportError(RuntimeError):
    pass


def _resolve_short_link(url: str) -> str:
    """解析短链接，跟随重定向获取最终 URL。

    支持: xhslink.com, b23.tv 等短链服务。
    """
    short_domains = ("xhslink.com", "b23.tv")
    parsed = urllib.parse.urlparse(url)
    if not any(d in parsed.netloc for d in short_domains):
        return url
    try:
        import ssl
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            ctx = ssl.create_default_context()
        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15",
        }
        req = urllib.request.Request(url, headers=headers, method="GET")
        handler = urllib.request.HTTPSHandler(context=ctx)
        opener = urllib.request.build_opener(handler, urllib.request.HTTPRedirectHandler)
        resp = opener.open(req, timeout=15)
        final_url = resp.url
        if final_url and final_url.startswith("http"):
            # XHS 分享链接过期时会跳转到 /404?noteId=xxx，提取 noteId 构造正确 URL
            if "xiaohongshu.com/404" in final_url or "errorCode" in final_url:
                qs = urllib.parse.urlparse(final_url).query
                params = urllib.parse.parse_qs(qs)
                note_id = params.get("noteId", [None])[0]
                if note_id:
                    return f"https://www.xiaohongshu.com/explore/{note_id}"
            return final_url
    except Exception:
        pass
    return url


def import_url_as_post(config: Config, url: str, transcript_path: Path | None = None) -> RawPost:
    # 解析短链接（xhslink.com → xiaohongshu.com）
    url = _resolve_short_link(url)
    if "xiaohongshu.com" in url:
        return fetch_xhs_post(config, url)
    if "bilibili.com" in url or "b23.tv" in url:
        return build_bilibili_post(config, url, transcript_path)
    if ".feishu.cn/" in url and ("/wiki/" in url or "/docx/" in url or "/docs/" in url):
        return build_feishu_doc_post(config, url)
    if url.startswith("http://") or url.startswith("https://"):
        return build_web_page_post(config, url)
    raise LinkImportError(f"Unsupported URL: {url}")


def build_web_page_post(config: Config, url: str) -> RawPost:
    platform = web_platform(url)
    html = fetch_html(url, timeout=config.request_timeout_seconds)
    title = ""
    description = ""
    content = ""
    if html:
        title = extract_html_title(html) or fetch_html_title(url) or url
        description = extract_meta(html, "description") or extract_meta(html, "og:description")
        content = readable_text_from_html(html)
    if platform == "zhihu" and not content:
        api_title, api_text = fetch_zhihu_article_api(url, timeout=config.request_timeout_seconds)
        if api_title:
            title = api_title
        if api_text:
            content = api_text
    if (not html or len(content) < 300) and platform in {"zhihu", "web"}:
        rendered_title, rendered_text = fetch_rendered_page_text(config, url)
        if rendered_title:
            title = rendered_title
        if len(rendered_text) > len(content):
            content = rendered_text
    if not html and not content:
        if platform == "zhihu":
            raise LinkImportError("知乎页面/API 返回 403 或空内容；已尝试 .env 的 ZHIHU_COOKIE、data/zhihu_cookies.json 和本机 Edge Cookie。请运行 zhihu-login 用 Edge 刷新登录态，并确认未触发知乎验证。")
        raise LinkImportError(f"网页抓取失败或内容为空: {url}")
    title = title or url
    if not content:
        content = description or title
    content = "\n\n".join(part for part in [description, content] if part)
    tags = classify_tags(title + "\n" + content)
    post = RawPost(
        source_platform=platform,
        keyword="single-link",
        source_url=url,
        title=title,
        author="",
        published_at="",
        collected_at=now_iso(config.timezone),
        content=content[:16000],
        image_urls=[],
        ocr_text="",
        tags=tags,
        raw_json={"url": url, "from": "generic-web"},
    )
    post.finalize_hash()
    return post


def build_feishu_doc_post(config: Config, url: str) -> RawPost:
    """通过 lark-cli 把飞书 wiki/docx 文档拉成 markdown，作为知识库素材入库。"""
    lark = shutil.which("lark-cli") or shutil.which("lark")
    if not lark:
        raise LinkImportError("lark-cli 未安装或不在 PATH 中。请先安装：npm i -g @larksuiteoapi/lark-cli")
    try:
        proc = subprocess.run(
            [lark, "docs", "+fetch", "--doc", url, "--api-version", "v2", "--format", "pretty"],
            capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=120,
        )
    except FileNotFoundError as exc:
        raise LinkImportError(f"lark-cli 执行失败: {exc}") from exc
    except subprocess.TimeoutExpired as exc:
        raise LinkImportError(f"lark-cli 调用超时: {exc}") from exc
    if proc.returncode != 0:
        raise LinkImportError(f"lark-cli docs +fetch 失败: {proc.stderr.strip() or proc.stdout.strip()}")
    raw = (proc.stdout or "").strip()
    if not raw:
        raise LinkImportError("lark-cli 返回空内容，可能权限不足或文档为空。")
    # DocxXML → 简单纯文本：<br/> -> 换行，<h1/h2/h3> 转 markdown 标题，其它标签剥除
    content = raw
    content = re.sub(r"<br\s*/?>", "\n", content)
    content = re.sub(r"<h1[^>]*>(.*?)</h1>", lambda m: f"\n\n# {m.group(1).strip()}\n", content, flags=re.DOTALL)
    content = re.sub(r"<h2[^>]*>(.*?)</h2>", lambda m: f"\n\n## {m.group(1).strip()}\n", content, flags=re.DOTALL)
    content = re.sub(r"<h3[^>]*>(.*?)</h3>", lambda m: f"\n\n### {m.group(1).strip()}\n", content, flags=re.DOTALL)
    content = re.sub(r"<code[^>]*>(.*?)</code>", lambda m: f"\n```\n{m.group(1)}\n```\n", content, flags=re.DOTALL)
    content = re.sub(r"<pre[^>]*>", "", content)
    content = re.sub(r"</pre>", "", content)
    content = re.sub(r"<[^>]+>", "", content)
    # 实体
    content = content.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
    content = re.sub(r"\n{3,}", "\n\n", content).strip()
    # 第一行 # 标题（若有）拿来当 post.title
    title = ""
    m = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
    if m:
        title = m.group(1).strip()
    if not title:
        title = fetch_html_title(url) or "飞书文档"
    tags = classify_tags(title + "\n" + content)
    post = RawPost(
        source_platform="feishu",
        keyword="single-link",
        source_url=url,
        title=title,
        author="",
        published_at="",
        collected_at=now_iso(config.timezone),
        content=content,
        image_urls=[],
        ocr_text="",
        tags=tags,
        raw_json={"url": url, "from": "lark-cli docs +fetch"},
    )
    post.finalize_hash()
    return post


def fetch_xhs_post(config: Config, url: str) -> RawPost:
    note_id = extract_xhs_note_id(url)
    if not note_id:
        raise LinkImportError("Cannot extract Xiaohongshu note id from URL.")
    xsec_token = extract_query_value(url, "xsec_token")

    cookies = load_cookie_dict(config)
    if not cookies:
        raise LinkImportError("No Xiaohongshu cookies found. Run scripts\\xhs_cookie_login.ps1 first.")

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise LinkImportError("Playwright is not available. Install xhs-cli first.") from exc

    crawler = XHSEdgeCrawler(config)
    with sync_playwright() as p:
        import sys
        launch_kwargs = {"headless": config.xhs_edge_headless}
        if sys.platform == "win32":
            launch_kwargs["channel"] = "msedge"
        browser = p.chromium.launch(**launch_kwargs)
        try:
            context = browser.new_context()
            context.add_cookies(_to_playwright_cookies(cookies))
            page = context.new_page()
            page.set_default_timeout(config.xhs_edge_timeout_ms)
            payload = crawler._read_detail(page, note_id, xsec_token)
        finally:
            browser.close()

    # 检查 payload 是否为空（笔记已删除或设为私密）
    if not payload or (isinstance(payload, dict) and not payload.get("note", payload).get("title")):
        note_obj = payload.get("note", {}) if isinstance(payload, dict) else {}
        if not note_obj or not note_obj.get("title"):
            raise LinkImportError(
                f"该小红书笔记已被删除或设为私密，无法获取内容。(note_id={note_id})"
            )

    post = crawler_post_from_payload(config, payload, url, note_id, xsec_token)
    return post


def crawler_post_from_payload(config: Config, payload: dict, url: str, note_id: str, xsec_token: str) -> RawPost:
    from .xhs import normalize_post
    from .ocr import ocr_images
    import logging
    logger = logging.getLogger(__name__)

    post = normalize_post(payload, "single-link", feed_id=note_id, xsec_token=xsec_token)
    post.source_url = post.source_url or url
    logger.info("XHS post: title=%r, image_urls=%d, content_len=%d",
                post.title[:50] if post.title else "", len(post.image_urls), len(post.content))
    if post.image_urls:
        logger.info("First image URL: %s", post.image_urls[0][:100])
    post.ocr_text = ocr_images(post.image_urls, config.ocr_engine)
    logger.info("OCR result: %d chars", len(post.ocr_text))

    # If XHS video post, attempt to transcribe audio
    video_url = post.raw_json.get("video_url", "")
    if video_url and config.video_auto_transcribe:
        try:
            from .video_import import fetch_video_transcript
            transcript, source = fetch_video_transcript(
                video_url, enable_whisper=True, whisper_model="base"
            )
            if transcript.strip():
                post.content = (post.content + f"\n\n[视频转写 ({source})]\n{transcript}").strip()
        except Exception:
            import logging
            logging.getLogger(__name__).debug("XHS video transcribe failed for %s", video_url)

    post.tags = classify_tags(" ".join([post.title, post.content, post.ocr_text]))
    post.finalize_hash()
    return post


def build_bilibili_post(config: Config, url: str, transcript_path: Path | None = None) -> RawPost:
    title = fetch_html_title(url) or "B站视频"
    transcript = ""
    if transcript_path and transcript_path.exists():
        transcript = transcript_path.read_text(encoding="utf-8-sig", errors="ignore")
    # Auto-fetch subtitles via yt-dlp if no manual transcript
    if not transcript.strip():
        try:
            from .video_import import fetch_video_transcript
            transcript, source = fetch_video_transcript(
                url, enable_whisper=config.video_auto_transcribe
            )
            if source:
                title = f"{title} [{source}]"
        except Exception as exc:
            import logging
            logging.getLogger(__name__).info("Auto subtitle fetch failed for %s: %s", url, exc)
    content = transcript.strip() or (
        "该 B站链接已记录，但未能自动获取字幕。可尝试：\n"
        "1. 设置 VIDEO_AUTO_TRANSCRIBE=true 启用 Whisper 转写\n"
        "2. 用 BibiGPT/飞书妙记导出字幕后 --transcript-file 导入"
    )
    tags = classify_tags(title + "\n" + content)
    post = RawPost(
        source_platform="bilibili",
        keyword="video-link",
        source_url=url,
        title=title,
        author="",
        published_at="",
        collected_at=now_iso(config.timezone),
        content=content,
        image_urls=[],
        ocr_text="",
        tags=tags,
        raw_json={"url": url, "transcript_file": str(transcript_path or "")},
    )
    post.finalize_hash()
    return post


def extract_xhs_note_id(url: str) -> str:
    patterns = [
        r"/explore/([a-zA-Z0-9]+)",
        r"/discovery/item/([a-zA-Z0-9]+)",
        r"[?&](?:note_id|noteId|id)=([a-zA-Z0-9]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return ""


def extract_query_value(url: str, name: str) -> str:
    parsed = urllib.parse.urlparse(url)
    values = urllib.parse.parse_qs(parsed.query).get(name, [])
    return values[0] if values else ""


def fetch_html_title(url: str) -> str:
    html = fetch_html(url, timeout=15, max_bytes=300000)
    return extract_html_title(html)


def fetch_html(url: str, timeout: int = 15, max_bytes: int = 1_500_000) -> str:
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Safari/537.36 Edg/124.0.0.0",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if "zhihu.com" in urllib.parse.urlparse(url).netloc.lower() and zhihu_cookie():
            headers["Cookie"] = zhihu_cookie()
        req = urllib.request.Request(
            url,
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes)
            charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="ignore")
    except Exception:
        return ""


def extract_html_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    title = clean_html(match.group(1))
    return title.replace("_哔哩哔哩_bilibili", "").strip()


def extract_meta(html: str, name: str) -> str:
    patterns = [
        rf'<meta[^>]+(?:name|property)=["\']{re.escape(name)}["\'][^>]+content=["\']([^"\']+)["\']',
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:name|property)=["\']{re.escape(name)}["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, html, flags=re.I | re.S)
        if match:
            return clean_html(match.group(1))
    return ""


def fetch_zhihu_article_api(url: str, timeout: int = 15) -> tuple[str, str]:
    article_id = extract_zhihu_article_id(url)
    if not article_id:
        return "", ""
    endpoints = [
        f"https://www.zhihu.com/api/v4/articles/{article_id}",
        f"https://zhuanlan.zhihu.com/api/articles/{article_id}",
        f"https://zhuanlan.zhihu.com/api/posts/{article_id}",
    ]
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Safari/537.36 Edg/124.0.0.0",
        "Accept": "application/json,text/plain,*/*",
        "Referer": url,
    }
    cookie = zhihu_cookie()
    if cookie:
        headers["Cookie"] = cookie
    for endpoint in endpoints:
        try:
            req = urllib.request.Request(endpoint, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read(2_000_000).decode("utf-8", errors="ignore"))
        except Exception:
            continue
        title = str(payload.get("title") or payload.get("headline") or "").strip()
        content_html = str(payload.get("content") or payload.get("excerpt") or payload.get("summary") or "")
        content = readable_text_from_html(content_html)
        if title or content:
            return title, content
    return "", ""


def extract_zhihu_article_id(url: str) -> str:
    match = re.search(r"/(?:p|article)/(\d+)", url)
    return match.group(1) if match else ""


def zhihu_cookie() -> str:
    explicit = os.getenv("ZHIHU_COOKIE", "").strip()
    if explicit:
        return explicit
    stored = load_zhihu_cookie_from_file()
    if stored and ("z_c0=" in stored or "d_c0=" in stored):
        return stored
    return load_zhihu_cookie_from_browsers()


def zhihu_cookie_file() -> Path:
    explicit = os.getenv("ZHIHU_COOKIE_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    return Path.cwd() / "data" / "zhihu_cookies.json"


def load_zhihu_cookie_from_file() -> str:
    path = zhihu_cookie_file()
    if not path.exists():
        return ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    cookie = str(payload.get("cookie") or "").strip() if isinstance(payload, dict) else ""
    return cookie


def save_zhihu_cookie_header(cookie_header: str) -> Path:
    path = zhihu_cookie_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"cookie": cookie_header, "saved_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def zhihu_auth_status(timeout: int = 15) -> dict:
    cookie = zhihu_cookie()
    status = {
        "cookie_found": bool(cookie),
        "has_z_c0": "z_c0=" in cookie,
        "has_d_c0": "d_c0=" in cookie,
        "api_status": 0,
        "authenticated": False,
        "message": "未找到知乎 Cookie",
    }
    if not cookie:
        return status
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Safari/537.36 Edg/124.0.0.0",
        "Accept": "application/json,text/plain,*/*",
        "Referer": "https://www.zhihu.com/",
        "Cookie": cookie,
    }
    try:
        req = urllib.request.Request("https://www.zhihu.com/api/v4/me", headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(10000).decode("utf-8", errors="ignore")
            payload = json.loads(raw or "{}")
            status["api_status"] = resp.status
            status["authenticated"] = resp.status == 200 and bool(payload.get("id") or payload.get("url_token"))
            status["message"] = "知乎登录态有效" if status["authenticated"] else "知乎 API 返回 200，但未识别用户信息"
            return status
    except urllib.error.HTTPError as exc:
        status["api_status"] = exc.code
        try:
            payload = json.loads(exc.read(10000).decode("utf-8", errors="ignore") or "{}")
        except Exception:
            payload = {}
        error = payload.get("error") if isinstance(payload, dict) else {}
        if isinstance(error, dict):
            status["message"] = str(error.get("message") or error.get("name") or f"HTTP {exc.code}")
        else:
            status["message"] = f"HTTP {exc.code}"
        return status
    except Exception as exc:
        status["message"] = f"检查失败：{type(exc).__name__}: {exc}"
        return status


def load_zhihu_cookie_from_browsers() -> str:
    try:
        import browser_cookie3
    except Exception:
        return ""
    edge_loader = getattr(browser_cookie3, "edge", None)
    if not edge_loader:
        return ""
    try:
        cookie_jar = edge_loader(domain_name="zhihu.com")
    except Exception:
        return ""
    header = cookie_jar_to_header(cookie_jar)
    if "z_c0=" in header or "d_c0=" in header:
        return header
    return ""


def refresh_zhihu_cookie_via_browser(config: Config, url: str = "", wait_seconds: int = 180) -> dict:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {
            "cookie_found": False,
            "has_z_c0": False,
            "has_d_c0": False,
            "api_status": 0,
            "authenticated": False,
            "message": f"Playwright 不可用：{exc}",
        }

    profile_dir = config.data_dir / "zhihu_browser_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    target_url = url or "https://www.zhihu.com/"
    signin_url = "https://www.zhihu.com/signin"
    if target_url and target_url != "https://www.zhihu.com/":
        signin_url = f"https://www.zhihu.com/signin?next={urllib.parse.quote(target_url, safe='')}"
    status: dict = {
        "cookie_found": False,
        "has_z_c0": False,
        "has_d_c0": False,
        "api_status": 0,
        "authenticated": False,
        "message": "等待浏览器登录知乎",
        "profile_dir": str(profile_dir),
        "cookie_file": str(zhihu_cookie_file()),
    }

    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile_dir),
            channel="msedge",
            headless=False,
            locale="zh-CN",
            args=["--disable-blink-features=AutomationControlled"],
            timeout=30000,
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(signin_url, wait_until="domcontentloaded", timeout=30000)
            deadline = time.monotonic() + max(5, wait_seconds)
            while time.monotonic() < deadline:
                cookie_header = cookie_dicts_to_header(context.cookies(["https://www.zhihu.com", "https://zhuanlan.zhihu.com"]))
                if cookie_header:
                    save_zhihu_cookie_header(cookie_header)
                status = zhihu_auth_status(timeout=10)
                status["profile_dir"] = str(profile_dir)
                status["cookie_file"] = str(zhihu_cookie_file())
                if status.get("authenticated"):
                    status["message"] = "知乎登录态已刷新并保存"
                    return status
                page.wait_for_timeout(3000)
            status["message"] = f"等待 {wait_seconds} 秒后仍未获得有效知乎登录态：{status.get('message')}"
            return status
        finally:
            context.close()


def cookie_dicts_to_header(cookies: list[dict]) -> str:
    pairs = []
    seen: set[str] = set()
    for cookie in cookies:
        name = str(cookie.get("name") or "").strip()
        value = str(cookie.get("value") or "").strip()
        if not name or not value or name in seen:
            continue
        seen.add(name)
        pairs.append(f"{name}={value}")
    return "; ".join(pairs)


def cookie_jar_to_header(cookie_jar) -> str:
    pairs = []
    for cookie in cookie_jar:
        name = getattr(cookie, "name", "")
        value = getattr(cookie, "value", "")
        if name and value:
            pairs.append(f"{name}={value}")
    return "; ".join(pairs)


def readable_text_from_html(html: str) -> str:
    content = html
    content = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", " ", content, flags=re.S | re.I)
    content = re.sub(r"</(p|div|section|article|h1|h2|h3|li|br)>", "\n", content, flags=re.I)
    text = clean_html(content)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    filtered = []
    for line in lines:
        if len(line) < 4:
            continue
        if line in {"登录", "注册", "首页", "下载 App", "打开 App"}:
            continue
        filtered.append(line)
    return "\n".join(filtered[:500])


def clean_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def web_platform(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    if "zhihu.com" in host:
        return "zhihu"
    if "nowcoder.com" in host:
        return "nowcoder"
    if "github.com" in host:
        return "github"
    return "web"


def fetch_rendered_page_text(config: Config, url: str) -> tuple[str, str]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return "", ""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=config.xhs_edge_headless)
            try:
                context = browser.new_context()
                if "zhihu.com" in urllib.parse.urlparse(url).netloc.lower() and zhihu_cookie():
                    context.add_cookies(cookie_header_to_playwright_cookies(zhihu_cookie(), ".zhihu.com"))
                page = context.new_page()
                page.set_default_timeout(min(config.xhs_edge_timeout_ms, 30000))
                page.goto(url, wait_until="domcontentloaded", timeout=min(config.xhs_edge_timeout_ms, 30000))
                title = page.title() or ""
                text = page.locator("body").inner_text(timeout=8000)
            finally:
                browser.close()
    except Exception:
        return "", ""
    text = re.sub(r"\n{3,}", "\n\n", text or "")
    lines = [line.strip() for line in text.splitlines() if len(line.strip()) >= 4]
    return title.strip(), "\n".join(lines[:500])


def cookie_header_to_playwright_cookies(cookie_header: str, domain: str) -> list[dict]:
    cookies = []
    for part in cookie_header.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        value = value.strip()
        if not name:
            continue
        cookies.append({"name": name, "value": value, "domain": domain, "path": "/", "secure": True})
    return cookies
