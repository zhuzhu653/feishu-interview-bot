"""Import WeChat public account articles from we-mp-rss into the knowledge base."""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .config import Config
from .db import InterviewDB
from .extract import extract_questions
from .models import RawPost, now_iso

logger = logging.getLogger(__name__)

DEFAULT_WERSS_URL = "http://localhost:8001"
DEFAULT_WERSS_USER = "admin"
DEFAULT_WERSS_PASS = "admin123"


class WeRssClient:
    """Minimal HTTP client for we-mp-rss API."""

    def __init__(self, base_url: str, username: str, password: str, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self._token: str | None = None

    def _login(self) -> str:
        url = f"{self.base_url}/api/v1/wx/auth/login"
        data = urllib.parse.urlencode({
            "username": self.username,
            "password": self.password,
        }).encode()
        req = urllib.request.Request(
            url, data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp = urllib.request.urlopen(req, timeout=self.timeout)
        body = json.loads(resp.read())
        token = body.get("data", {}).get("access_token", "")
        if not token:
            raise RuntimeError(f"we-mp-rss login failed: {body}")
        return token

    @property
    def token(self) -> str:
        if not self._token:
            self._token = self._login()
        return self._token

    def _request(self, method: str, path: str, body: dict | None = None) -> Any:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode() if body else None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            resp = urllib.request.urlopen(req, timeout=self.timeout)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                # Token expired, re-login once
                self._token = None
                headers["Authorization"] = f"Bearer {self.token}"
                req = urllib.request.Request(url, data=data, headers=headers, method=method)
                resp = urllib.request.urlopen(req, timeout=self.timeout)
            else:
                raise
        return json.loads(resp.read())

    def get_mps(self) -> list[dict]:
        """Get list of subscribed public accounts."""
        resp = self._request("GET", "/api/v1/wx/mps")
        return _extract_list(resp)

    def search_mps(self, keyword: str, limit: int = 10) -> list[dict]:
        """Search public accounts by keyword."""
        path = f"/api/v1/wx/mps/search/{urllib.parse.quote(keyword)}?limit={limit}"
        resp = self._request("GET", path)
        return _extract_list(resp)

    def add_mp(self, mp_name: str, mp_id: str, avatar: str = "", mp_intro: str = "") -> dict:
        """Subscribe to a public account."""
        body = {
            "mp_name": mp_name,
            "mp_id": mp_id,
            "avatar": avatar,
            "mp_intro": mp_intro,
        }
        return self._request("POST", "/api/v1/wx/mps", body)

    def get_articles(self, page: int = 1, page_size: int = 50, mp_id: str = "") -> list[dict]:
        """Get articles list (POST endpoint with filters)."""
        body: dict[str, Any] = {"page": page, "page_size": page_size}
        if mp_id:
            body["mp_id"] = mp_id
        resp = self._request("POST", "/api/v1/wx/articles", body)
        return _extract_list(resp)

    def get_article_detail(self, article_id: str) -> dict:
        """Get full article content."""
        resp = self._request("GET", f"/api/v1/wx/articles/{article_id}")
        if isinstance(resp, dict):
            data = resp.get("data", resp)
            return data if isinstance(data, dict) else resp
        return resp


def _extract_list(resp: Any) -> list[dict]:
    """Extract list from we-mp-rss API response: {code, message, data: {list: [...]}}."""
    if isinstance(resp, list):
        return resp
    if isinstance(resp, dict):
        data = resp.get("data", resp)
        if isinstance(data, dict):
            return data.get("list", data.get("items", []))
        if isinstance(data, list):
            return data
    return []


def article_to_post(article: dict, mp_name: str = "") -> RawPost:
    """Convert a we-mp-rss article to a RawPost."""
    url = article.get("url", "")
    title = article.get("title", "")
    content = article.get("content", "") or article.get("description", "") or ""
    author = mp_name or article.get("mp_name", "") or article.get("author", "")
    published = article.get("publish_time", "") or article.get("created_at", "")
    pic_url = article.get("pic_url", "")
    image_urls = [pic_url] if pic_url else []

    post = RawPost(
        source_platform="wechat",
        keyword="微信公众号",
        source_url=url,
        feed_id=article.get("id", ""),
        title=title,
        author=author,
        published_at=published,
        collected_at=now_iso(),
        content=content,
        image_urls=image_urls,
        tags=["微信公众号", author] if author else ["微信公众号"],
        raw_json=article,
    )
    post.finalize_hash()
    return post


def import_wechat_articles(
    config: Config,
    max_pages: int = 5,
    page_size: int = 50,
    mp_id: str = "",
) -> dict[str, int]:
    """Import articles from we-mp-rss into the knowledge base.

    Args:
        config: Application config.
        max_pages: Maximum number of pages to fetch.
        page_size: Articles per page.
        mp_id: If set, only fetch from this specific MP.

    Returns:
        Stats dict with counts of articles processed.
    """
    werss_url = config.root and _env_or("WERSS_URL", DEFAULT_WERSS_URL) or DEFAULT_WERSS_URL
    werss_user = _env_or("WERSS_USER", DEFAULT_WERSS_USER)
    werss_pass = _env_or("WERSS_PASS", DEFAULT_WERSS_PASS)

    client = WeRssClient(werss_url, werss_user, werss_pass, timeout=config.request_timeout_seconds)

    # Build MP name map for better author attribution
    mp_map: dict[str, str] = {}
    try:
        mps = client.get_mps()
        for mp in mps:
            mp_map[mp.get("id", "")] = mp.get("mp_name", "") or mp.get("name", "")
    except Exception as e:
        logger.warning("Failed to fetch MP list: %s", e)

    db = InterviewDB(config.db_path)
    total_fetched = 0
    new_posts = 0
    new_questions = 0

    try:
        for page in range(1, max_pages + 1):
            items = client.get_articles(page=page, page_size=page_size, mp_id=mp_id)

            if not items:
                break

            for article in items:
                total_fetched += 1
                art_mp_id = article.get("mp_id", "")
                mp_name = mp_map.get(art_mp_id, "")

                # Fetch full content if not included
                content = article.get("content", "")
                if not content and article.get("id"):
                    try:
                        detail = client.get_article_detail(str(article["id"]))
                        article["content"] = detail.get("content", "")
                    except Exception as e:
                        logger.debug("Failed to fetch detail for %s: %s", article.get("id"), e)

                post = article_to_post(article, mp_name)
                inserted = db.upsert_post(post)
                if inserted:
                    new_posts += 1

                text = "\n".join(filter(None, [post.title, post.content]))
                if text.strip():
                    questions = extract_questions(
                        post.content_hash,
                        post.source_url,
                        post.title,
                        text,
                        post.tags,
                    )
                    new_questions += db.upsert_questions(questions)

            # Stop if fewer items than page_size (last page)
            if len(items) < page_size:
                break

        return {
            "total_fetched": total_fetched,
            "new_posts": new_posts,
            "new_questions": new_questions,
            **db.stats(),
        }
    finally:
        db.close()


def _env_or(name: str, default: str) -> str:
    import os
    return os.getenv(name, default).strip() or default


def search_and_subscribe(
    config: Config,
    keyword: str,
    max_subscribe: int = 5,
) -> dict[str, Any]:
    """Search WeChat public accounts by keyword and auto-subscribe.

    Args:
        config: Application config.
        keyword: Search keyword.
        max_subscribe: Maximum number of accounts to subscribe.

    Returns:
        Stats dict with search results and subscriptions.
    """
    werss_url = config.root and _env_or("WERSS_URL", DEFAULT_WERSS_URL) or DEFAULT_WERSS_URL
    werss_user = _env_or("WERSS_USER", DEFAULT_WERSS_USER)
    werss_pass = _env_or("WERSS_PASS", DEFAULT_WERSS_PASS)

    client = WeRssClient(werss_url, werss_user, werss_pass, timeout=config.request_timeout_seconds)

    # Get already subscribed MPs
    existing_ids: set[str] = set()
    try:
        for mp in client.get_mps():
            existing_ids.add(mp.get("faker_id", "") or mp.get("mp_id", ""))
    except Exception:
        pass

    # Search
    results = client.search_mps(keyword, limit=10)
    subscribed: list[str] = []
    skipped: list[str] = []

    for mp in results[:max_subscribe]:
        fakeid = mp.get("fakeid", "")
        name = mp.get("nickname", "")
        avatar = mp.get("round_head_img", "")
        intro = mp.get("signature", "")

        if fakeid in existing_ids:
            skipped.append(name)
            continue

        try:
            client.add_mp(mp_name=name, mp_id=fakeid, avatar=avatar, mp_intro=intro)
            subscribed.append(name)
        except Exception as e:
            logger.warning("Failed to subscribe %s: %s", name, e)

    return {
        "keyword": keyword,
        "found": len(results),
        "results": [{"name": r.get("nickname", ""), "intro": r.get("signature", "")} for r in results],
        "subscribed": subscribed,
        "skipped": skipped,
    }
