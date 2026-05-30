from __future__ import annotations

import json
from typing import Any, Iterable

from .config import Config
from .extract import classify_tags
from .mcp_client import MCPClient, MCPError
from .models import RawPost, now_iso
from .ocr import ocr_images


class XHSCrawler:
    def __init__(self, config: Config):
        self.config = config
        self.client = MCPClient(config.xhs_mcp_url, config.request_timeout_seconds)

    def crawl_keyword(self, keyword: str, limit: int) -> list[RawPost]:
        search_payload = self._call_search(keyword, limit)
        candidates = list(_collect_candidates(search_payload))[:limit]
        posts: list[RawPost] = []
        for candidate in candidates:
            feed_id = _first(candidate, "feed_id", "feedId", "note_id", "noteId", "id")
            xsec_token = _first(candidate, "xsec_token", "xsecToken", "xsec")
            detail_payload = candidate
            if feed_id:
                try:
                    detail_payload = self._call_detail(feed_id, xsec_token)
                except MCPError:
                    detail_payload = candidate
            post = normalize_post(detail_payload, keyword, feed_id=feed_id, xsec_token=xsec_token)
            post.ocr_text = ocr_images(post.image_urls, self.config.ocr_engine)
            post.tags = classify_tags(" ".join([post.title, post.content, post.ocr_text]))
            post.finalize_hash()
            posts.append(post)
        return posts

    def _call_search(self, keyword: str, limit: int) -> Any:
        attempts = [
            {
                "keyword": keyword,
                "filters": {"sort_by": "最新", "note_type": "图文", "publish_time": "一周内"},
            },
            {"keyword": keyword},
            {"keywords": keyword},
            {"query": keyword},
        ]
        last_error: Exception | None = None
        for args in attempts:
            try:
                return self.client.call_tool(self.config.xhs_search_tool, args)
            except Exception as exc:
                last_error = exc
        raise MCPError(f"Search tool failed for keyword={keyword}: {last_error}")

    def _call_detail(self, feed_id: str, xsec_token: str = "") -> Any:
        attempts = [
            {"feed_id": feed_id, "xsec_token": xsec_token, "load_all_comments": False, "limit": 10},
            {"feedId": feed_id, "xsecToken": xsec_token},
            {"note_id": feed_id, "xsec_token": xsec_token},
            {"id": feed_id, "xsec_token": xsec_token},
        ]
        last_error: Exception | None = None
        for args in attempts:
            try:
                return self.client.call_tool(self.config.xhs_detail_tool, args)
            except Exception as exc:
                last_error = exc
        raise MCPError(f"Detail tool failed for feed_id={feed_id}: {last_error}")


def normalize_post(payload: Any, keyword: str, feed_id: str = "", xsec_token: str = "") -> RawPost:
    data = _unwrap_single(payload)
    if not isinstance(data, dict):
        data = {"content": str(data)}

    note_card = data.get("note_card") or data.get("noteCard") or data.get("note") or data
    feed_id = feed_id or _first(data, "feed_id", "feedId", "note_id", "noteId", "id")
    xsec_token = xsec_token or _first(data, "xsec_token", "xsecToken", "xsec")
    title = _first(note_card, "title", "display_title", "displayTitle") or _first(data, "title")
    content = _first(note_card, "desc", "description", "content") or _first(data, "desc", "content", "description")
    author = _author_name(note_card) or _author_name(data)
    published_at = str(_first(note_card, "time", "publish_time", "publishTime", "last_update_time") or "")
    source_url = _first(data, "url", "share_url", "shareUrl", "source_url") or _build_xhs_url(feed_id, xsec_token)
    image_urls = list(dict.fromkeys(_collect_image_urls(note_card) + _collect_image_urls(data)))
    video_url = _collect_video_url(note_card) or _collect_video_url(data)

    post = RawPost(
        source_platform="xiaohongshu",
        keyword=keyword,
        source_url=source_url,
        feed_id=str(feed_id or ""),
        xsec_token=str(xsec_token or ""),
        title=str(title or ""),
        author=str(author or ""),
        published_at=published_at,
        collected_at=now_iso(),
        content=str(content or ""),
        image_urls=image_urls,
        raw_json={**data, **({"video_url": video_url} if video_url else {})},
    )
    return post


def mock_posts(keyword: str, limit: int) -> list[RawPost]:
    samples = [
        {
            "title": "LLM算法面经：RAG 为什么要 rerank？",
            "content": "问：BM25、向量召回和 reranker 各自解决什么问题？如何评价 RAG 的召回质量？",
            "url": "https://example.com/xhs/mock-rag",
        },
        {
            "title": "算法手撕：力扣 206 反转链表",
            "content": "Q: LeetCode 206 怎么写？要求 O(1) 额外空间。",
            "url": "https://example.com/xhs/mock-lc206",
        },
        {
            "title": "生成式推荐面经",
            "content": "问题：召回、粗排、精排、重排分别是什么？序列推荐和 LLM 推荐有什么差别？",
            "url": "https://example.com/xhs/mock-rec",
        },
    ]
    posts = []
    for idx, sample in enumerate(samples[:limit]):
        post = RawPost(
            source_platform="xiaohongshu",
            keyword=keyword,
            source_url=sample["url"],
            feed_id=f"mock-{keyword}-{idx}",
            title=sample["title"],
            author="mock",
            published_at="",
            collected_at=now_iso(),
            content=sample["content"],
            image_urls=[],
            raw_json=sample,
        )
        post.tags = classify_tags(post.title + " " + post.content)
        post.finalize_hash()
        posts.append(post)
    return posts


def _collect_candidates(payload: Any) -> Iterable[dict[str, Any]]:
    payload = _unwrap_single(payload)
    if isinstance(payload, list):
        for item in payload:
            yield from _collect_candidates(item)
        return
    if not isinstance(payload, dict):
        return
    if _first(payload, "feed_id", "feedId", "note_id", "noteId", "id") and (
        _first(payload, "title", "display_title", "desc", "content")
        or "note_card" in payload
        or "noteCard" in payload
    ):
        yield payload
    for key in ("items", "feeds", "notes", "data", "result", "list"):
        value = payload.get(key)
        if value is not None and value is not payload:
            yield from _collect_candidates(value)


def _unwrap_single(payload: Any) -> Any:
    if isinstance(payload, str):
        try:
            return json.loads(payload)
        except json.JSONDecodeError:
            return {"content": payload}
    if isinstance(payload, dict):
        for key in ("data", "result"):
            value = payload.get(key)
            if isinstance(value, (dict, list, str)):
                if value is not payload:
                    return _unwrap_single(value)
    return payload


def _first(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        if key in data and data[key] is not None:
            return str(data[key])
    return ""


def _author_name(data: dict[str, Any]) -> str:
    for key in ("user", "author", "user_info", "userInfo"):
        value = data.get(key)
        if isinstance(value, dict):
            name = _first(value, "nickname", "nick_name", "name", "user_name")
            if name:
                return name
    return _first(data, "nickname", "author", "user_name")


def _collect_image_urls(data: Any) -> list[str]:
    urls: list[str] = []
    if isinstance(data, list):
        for item in data:
            urls.extend(_collect_image_urls(item))
    elif isinstance(data, dict):
        for key, value in data.items():
            if key.lower() in {"url", "image_url", "imageurl", "traceid"} and isinstance(value, str):
                if value.startswith("http") and _looks_like_image(value):
                    urls.append(value)
            elif key in {"image_list", "imageList", "images", "pics", "cover"}:
                urls.extend(_collect_image_urls(value))
            elif isinstance(value, (dict, list)):
                urls.extend(_collect_image_urls(value))
    elif isinstance(data, str) and data.startswith("http") and _looks_like_image(data):
        urls.append(data)
    return urls


def _looks_like_image(url: str) -> bool:
    lowered = url.lower()
    return any(token in lowered for token in ("image", "sns-webpic", ".jpg", ".jpeg", ".png", ".webp", "xhscdn"))


def _collect_video_url(data: Any) -> str:
    """Extract the first video URL from XHS note payload."""
    if isinstance(data, dict):
        # Common XHS video keys
        for key in ("video_url", "videoUrl", "video_addr", "media_url", "stream_url"):
            val = data.get(key)
            if isinstance(val, str) and val.startswith("http"):
                return val
        # Nested video object (video.url, video.media.stream.h264[0].master_url)
        video_obj = data.get("video") or data.get("video_info") or data.get("videoInfo")
        if isinstance(video_obj, dict):
            for key in ("url", "master_url", "video_url", "play_addr"):
                val = video_obj.get(key)
                if isinstance(val, str) and val.startswith("http"):
                    return val
            # XHS stream format: media.stream.h264[0].master_url
            media = video_obj.get("media") or video_obj
            stream = media.get("stream") if isinstance(media, dict) else None
            if isinstance(stream, dict):
                for codec in ("h264", "h265", "av1"):
                    streams = stream.get(codec)
                    if isinstance(streams, list) and streams:
                        url = streams[0].get("master_url") or streams[0].get("backup_urls", [""])[0]
                        if url:
                            return url
        # note_card.video
        for key in ("note_card", "noteCard", "note"):
            inner = data.get(key)
            if isinstance(inner, dict):
                found = _collect_video_url(inner)
                if found:
                    return found
        # Check type field
        note_type = data.get("type") or data.get("note_type") or ""
        if str(note_type).lower() == "video":
            # Video post without extractable URL yet
            pass
    return ""


def _build_xhs_url(feed_id: str, xsec_token: str) -> str:
    if not feed_id:
        return ""
    url = f"https://www.xiaohongshu.com/explore/{feed_id}"
    if xsec_token:
        url += f"?xsec_token={xsec_token}"
    return url
