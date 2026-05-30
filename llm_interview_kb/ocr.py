from __future__ import annotations

import base64
import io
import json
import os
import ssl
from pathlib import Path
import urllib.error
import urllib.request


def _get_ssl_context() -> ssl.SSLContext:
    """Build SSL context with certifi CA bundle."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _download_image_as_data_uri(url: str) -> str | None:
    """Download image and return as base64 data URI."""
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "https://www.xiaohongshu.com/",
            },
        )
        ctx = _get_ssl_context()
        with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
            data = resp.read()
            content_type = resp.headers.get("Content-Type", "image/jpeg")
            if ";" in content_type:
                content_type = content_type.split(";")[0]
            b64 = base64.b64encode(data).decode("ascii")
            return f"data:{content_type};base64,{b64}"
    except Exception:
        return None


def ocr_images(image_urls: list[str], engine: str = "none", max_images: int = 0) -> str:
    """OCR all images. max_images=0 means no limit (process all)."""
    if not image_urls or engine == "none":
        return ""
    urls = image_urls if max_images <= 0 else image_urls[:max_images]
    if engine == "pytesseract":
        return _ocr_with_pytesseract(urls)
    if engine in ("vision", "qwen-vision", "llm-vision"):
        # Process in batches of 6 to avoid token limit
        batch_size = 6
        results = []
        for i in range(0, len(urls), batch_size):
            batch = urls[i:i + batch_size]
            text = _ocr_with_vision_llm(batch)
            if text:
                results.append(text)
        return "\n\n".join(results)
    return ""


def _ocr_with_pytesseract(image_urls: list[str]) -> str:
    try:
        from PIL import Image
        import pytesseract
    except Exception:
        return ""

    chunks: list[str] = []
    for url in image_urls:
        try:
            path = Path(url)
            if path.exists():
                image = Image.open(path)
            else:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "Mozilla/5.0",
                        "Referer": "https://www.xiaohongshu.com/",
                    },
                )
                with urllib.request.urlopen(req, timeout=30) as resp:
                    image = Image.open(io.BytesIO(resp.read()))
            text = pytesseract.image_to_string(image, lang="chi_sim+eng").strip()
            if text:
                chunks.append(text)
        except Exception:
            continue
    return "\n\n".join(chunks)


def _ocr_with_vision_llm(image_urls: list[str]) -> str:
    """Call SJTU Qwen multimodal API to extract text from images."""
    import logging
    logger = logging.getLogger(__name__)
    base_url = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
    api_key = os.getenv("LLM_API_KEY", "")
    model = "qwen"  # qwen3.5-27b supports vision
    timeout = int(os.getenv("LLM_TIMEOUT_SECONDS", "90"))

    if not api_key:
        logger.warning("[vision OCR] No LLM_API_KEY set")
        return ""

    # Download images and convert to base64 data URIs (avoids API needing to fetch external URLs)
    # Fall back to sending URL directly if download fails
    content: list[dict] = []
    for url in image_urls:
        data_uri = _download_image_as_data_uri(url)
        if data_uri:
            logger.info("[vision OCR] Downloaded image OK (%d bytes b64): %s", len(data_uri), url[:80])
            content.append({"type": "image_url", "image_url": {"url": data_uri}})
        else:
            logger.warning("[vision OCR] Download failed, using URL directly: %s", url[:80])
            # Fallback: let the API try to fetch the URL directly
            content.append({"type": "image_url", "image_url": {"url": url}})
    if not content:
        return ""
    content.append({"type": "text", "text": "请提取图片中的所有文字，保留原始换行和段落结构，不要添加额外解释，直接输出文字内容。"})

    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "stream": False,
        "max_tokens": 4096,
        "temperature": 0.0,
    }).encode("utf-8")

    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
    )
    try:
        ctx = _get_ssl_context()
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        return payload["choices"][0]["message"]["content"].strip()
    except urllib.error.HTTPError as exc:
        import sys
        body = exc.read().decode("utf-8", errors="ignore")[:200] if hasattr(exc, "read") else ""
        print(f"[vision OCR] HTTP {exc.code}: {body}", file=sys.stderr)
        return ""
    except Exception as exc:
        import sys
        print(f"[vision OCR] {type(exc).__name__}: {exc}", file=sys.stderr)
        return ""

