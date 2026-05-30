from __future__ import annotations

import json
import os
import urllib.parse
from pathlib import Path
from typing import Any, Iterable

from .config import Config
from .extract import classify_tags
from .models import RawPost
from .ocr import ocr_images
from .xhs import normalize_post


class XHSEdgeError(RuntimeError):
    pass


UNWRAP_JS = """
function unwrap(x, depth) {
  if (!x || depth > 8) return x;
  if (Array.isArray(x)) return x.map(v => unwrap(v, depth + 1));
  if (typeof x !== 'object') return x;
  if ('_rawValue' in x) return unwrap(x._rawValue, depth + 1);
  if ('_value' in x) return unwrap(x._value, depth + 1);
  if ('value' in x && Object.keys(x).length <= 3) return unwrap(x.value, depth + 1);
  const out = {};
  for (const [k, v] of Object.entries(x)) out[k] = unwrap(v, depth + 1);
  return out;
}
"""


class XHSEdgeCrawler:
    """Use installed Microsoft Edge through Playwright, avoiding Camoufox."""

    def __init__(self, config: Config):
        self.config = config

    def crawl_keyword(self, keyword: str, limit: int) -> list[RawPost]:
        cookies = load_cookie_dict(self.config)
        if not cookies:
            raise XHSEdgeError("No Xiaohongshu cookies found. Run xhs login, or set XHS_COOKIE in .env.")

        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise XHSEdgeError("Playwright is not installed. Install xhs-cli first.") from exc

        posts: list[RawPost] = []
        with sync_playwright() as p:
            import sys
            launch_kwargs = {"headless": self.config.xhs_edge_headless}
            if sys.platform == "win32":
                launch_kwargs["channel"] = "msedge"
            browser = p.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context()
                context.add_cookies(_to_playwright_cookies(cookies))
                page = context.new_page()
                page.set_default_timeout(self.config.xhs_edge_timeout_ms)

                search_payload = self._search(page, keyword)
                candidates = list(_collect_candidates(search_payload))[:limit]
                for candidate in candidates:
                    note_id = _first(candidate, "id", "note_id", "noteId", "feed_id", "feedId")
                    xsec_token = _first(candidate, "xsec_token", "xsecToken", "xsec")
                    detail_payload: Any = candidate
                    if note_id:
                        try:
                            detail_payload = self._read_detail(page, note_id, xsec_token)
                        except Exception:
                            detail_payload = candidate
                    post = normalize_post(detail_payload, keyword, feed_id=note_id, xsec_token=xsec_token)
                    post.ocr_text = ocr_images(post.image_urls, self.config.ocr_engine)
                    post.tags = classify_tags(" ".join([post.title, post.content, post.ocr_text]))
                    post.finalize_hash()
                    posts.append(post)
            finally:
                browser.close()
        return posts

    def _search(self, page: Any, keyword: str) -> Any:
        params = urllib.parse.urlencode({"keyword": keyword, "source": "web_explore_feed"})
        page.goto(f"https://www.xiaohongshu.com/search_result?{params}", wait_until="domcontentloaded")
        page.wait_for_function(
            """() => {
                const s = window.__INITIAL_STATE__;
                if (!s || !s.search || !s.search.feeds) return false;
                const f = s.search.feeds._rawValue || s.search.feeds._value || s.search.feeds.value || s.search.feeds;
                return Array.isArray(f) || (f && typeof f === 'object');
            }"""
        )
        return page.evaluate(
            """() => {
                %s
                const s = window.__INITIAL_STATE__;
                return s && s.search && s.search.feeds ? unwrap(s.search.feeds, 0) : [];
            }"""
            % UNWRAP_JS
        )

    def _read_detail(self, page: Any, note_id: str, xsec_token: str = "") -> Any:
        url = f"https://www.xiaohongshu.com/explore/{note_id}"
        if xsec_token:
            url += "?" + urllib.parse.urlencode({"xsec_token": xsec_token})
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function(
            """() => {
                const s = window.__INITIAL_STATE__;
                return s && s.note && s.note.noteDetailMap && Object.keys(s.note.noteDetailMap).length > 0;
            }"""
        )
        return page.evaluate(
            """(noteId) => {
                %s
                const m = window.__INITIAL_STATE__.note.noteDetailMap;
                const data = unwrap(m, 0);
                return data[noteId] || data[Object.keys(data)[0]];
            }"""
            % UNWRAP_JS,
            note_id,
        )


def load_cookie_dict(config: Config) -> dict[str, str]:
    if config.xhs_cookie:
        return cookie_string_to_dict(config.xhs_cookie)

    cookie_file = Path.home() / ".xhs-cli" / "cookies.json"
    if cookie_file.exists():
        try:
            data = json.loads(cookie_file.read_text(encoding="utf-8"))
            cookies = data.get("cookies", {})
            if isinstance(cookies, dict):
                return {str(k): str(v) for k, v in cookies.items()}
        except Exception:
            pass

    env_cookie = os.getenv("XHS_COOKIE", "")
    if env_cookie:
        return cookie_string_to_dict(env_cookie)
    return {}


def cookie_string_to_dict(cookie: str) -> dict[str, str]:
    pairs = {}
    for item in cookie.split(";"):
        if "=" not in item:
            continue
        key, value = item.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key:
            pairs[key] = value
    return pairs


def _to_playwright_cookies(cookies: dict[str, str]) -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "value": value,
            "domain": ".xiaohongshu.com",
            "path": "/",
            "httpOnly": False,
            "secure": True,
            "sameSite": "Lax",
        }
        for name, value in cookies.items()
        if value
    ]


def _collect_candidates(payload: Any) -> Iterable[dict[str, Any]]:
    if isinstance(payload, list):
        for item in payload:
            yield from _collect_candidates(item)
        return
    if not isinstance(payload, dict):
        return
    if _first(payload, "id", "note_id", "noteId", "feed_id", "feedId") and (
        _first(payload, "title", "display_title", "displayTitle", "desc", "content")
        or "note_card" in payload
        or "noteCard" in payload
    ):
        yield payload
    for key in ("items", "notes", "feeds", "data", "result", "list"):
        value = payload.get(key)
        if value is not None and value is not payload:
            yield from _collect_candidates(value)


def _first(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return str(value)
    return ""
