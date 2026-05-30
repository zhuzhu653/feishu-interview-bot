"""Wrapper around `lark-cli` for pushing Markdown to Feishu/Lark.

\u4ee3\u66ff feishu.py + feishu_oauth.py \u4e2d\u7684 drive_import \u903b\u8f91\u3002\u5b98\u65b9 lark-cli \u8d70 device-code OAuth\uff0c
\u4e0d\u9700\u8981 redirect URL \u767d\u540d\u5355\uff0c\u4e2a\u4eba\u7248\u53ef\u7528\u3002

\u4f9d\u8d56\uff1a\u5168\u5c40\u5b89\u88c5\u8fc7 lark-cli\uff08`npx @larksuite/cli@latest install`\uff09\u3002
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config


class LarkCliError(RuntimeError):
    pass


@dataclass
class LarkDoc:
    title: str
    file_token: str
    url: str


def _find_lark_cli() -> str:
    for name in ("lark-cli.exe", "lark-cli", "lark-cli.cmd"):
        path = shutil.which(name)
        if path:
            return path
    raise LarkCliError(
        "\u672a\u627e\u5230 lark-cli\u3002\u8bf7\u5148\u8fd0\u884c: npx @larksuite/cli@latest install"
    )


def _run(args: list[str], *, input_text: str | None = None, timeout: int = 120) -> dict[str, Any]:
    cmd = [_find_lark_cli(), *args]
    env = os.environ.copy()
    try:
        result = subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise LarkCliError(f"lark-cli \u8d85\u65f6: {' '.join(args)}") from exc
    if result.returncode != 0:
        raise LarkCliError(
            f"lark-cli \u9000\u51fa\u7801 {result.returncode}\n"
            f"cmd: {' '.join(cmd)}\nstdout: {result.stdout}\nstderr: {result.stderr}"
        )
    stdout = result.stdout.strip()
    if not stdout:
        return {}
    # \u4e00\u4e9b\u547d\u4ee4\u4f1a\u5728 JSON \u524d\u8f93\u51fa\u4e00\u884c\u95f2\u804a\uff08\u5982 "Creating folder..."\uff09\u3002
    # \u53d6\u7b2c\u4e00\u4e2a { \u540e\u9762\u7684\u90e8\u5206\u6765\u89e3\u6790\u3002
    brace = stdout.find("{")
    if brace > 0:
        stdout = stdout[brace:]
    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError:
        return {"_raw": stdout}
    if isinstance(parsed, dict) and parsed.get("ok") is False:
        raise LarkCliError(f"lark-cli API \u9519\u8bef: {parsed.get('error')}")
    return parsed


def auth_status() -> dict[str, Any]:
    return _run(["auth", "status"])


def is_logged_in() -> bool:
    try:
        st = auth_status()
    except LarkCliError:
        return False
    return bool(st.get("tokenStatus") == "valid")


def login_kb_scopes(timeout: int = 600) -> dict[str, Any]:
    """\u4e3a\u77e5\u8bc6\u5e93\u573a\u666f\u767b\u5f55\uff0c\u8bf7\u6c42 drive/docs/markdown \u6743\u9650\u3002\u4f1a\u963b\u585e\u7b49\u6d4f\u89c8\u5668\u5b8c\u6210\u3002"""
    return _run(
        ["auth", "login", "--domain", "drive", "--domain", "docs", "--domain", "markdown"],
        timeout=timeout,
    )


def ensure_folder(name: str, parent_token: str = "") -> str:
    """\u5728\u6307\u5b9a parent \u4e0b\u521b\u5efa\u4ee5 name \u547d\u540d\u7684\u6587\u4ef6\u5939\uff0c\u8fd4\u56de folder_token\u3002

    \u5982\u679c\u540d\u5b57\u91cd\u590d\u4e0d\u7d27\uff0c\u98de\u4e66\u672c\u8eab\u5141\u8bb8\u91cd\u540d\u3002\u6211\u4eec\u4e0d\u53bb\u67e5\u91cd\u3002
    """
    args = ["drive", "+create-folder", "--name", name]
    if parent_token:
        args.extend(["--folder-token", parent_token])
    resp = _run(args)
    payload = resp.get("data", {}) if resp.get("ok") is not None else resp
    token = payload.get("folder_token") or payload.get("token")
    if not token:
        raise LarkCliError(f"create_folder \u6ca1\u8fd4\u56de folder_token: {resp}")
    return token


def create_markdown(title: str, content: str, parent_folder_token: str) -> LarkDoc:
    """\u5728\u6307\u5b9a\u6587\u4ef6\u5939\u4e0b\u521b\u5efa\u4e00\u4efd Drive-native Markdown\u3002

    \u4f7f\u7528\u4e34\u65f6\u6587\u4ef6 + --file \u907f\u514d Windows \u547d\u4ee4\u884c\u957f\u5ea6\u9650\u5236\u3002
    """
    name = title if title.endswith(".md") else f"{title}.md"
    with _temp_md(content, name) as tmp:
        args = [
            "markdown",
            "+create",
            "--folder-token",
            parent_folder_token,
            "--name",
            name,
            "--file",
            str(tmp),
        ]
        resp = _run(args)
    payload = resp.get("data", {}) if resp.get("ok") is not None else resp
    file_token = payload.get("file_token") or payload.get("token")
    url = payload.get("url") or ""
    if not file_token:
        raise LarkCliError(f"markdown +create \u8fd4\u56de\u4e0d\u542b file_token: {resp}")
    return LarkDoc(title=title, file_token=file_token, url=url)


def overwrite_markdown(file_token: str, content: str) -> dict[str, Any]:
    """\u6574\u6587\u8986\u5199 Drive-native Markdown\uff08\u4f7f\u7528\u4e34\u65f6\u6587\u4ef6\uff09\u3002"""
    with _temp_md(content, "overwrite.md") as tmp:
        return _run(
            [
                "markdown",
                "+overwrite",
                "--file-token",
                file_token,
                "--file",
                str(tmp),
            ]
        )


def upload_image(local_path: str, folder_token: str, name: str = "") -> str:
    """Upload a local image file to Drive, return file_token."""
    args = ["drive", "+upload", "--file", local_path]
    if folder_token:
        args.extend(["--folder-token", folder_token])
    if name:
        args.extend(["--name", name])
    resp = _run(args)
    payload = resp.get("data", {}) if resp.get("ok") is not None else resp
    token = payload.get("file_token") or payload.get("token") or ""
    if not token:
        raise LarkCliError(f"drive +upload returned no file_token: {resp}")
    return token


def upload_images_from_urls(image_urls: list[str], folder_token: str) -> list[str]:
    """Download images from URLs and upload to Drive. Returns list of file_tokens."""
    import tempfile
    import urllib.request
    import ssl
    import certifi
    import logging

    logger = logging.getLogger(__name__)
    ctx = ssl.create_default_context(cafile=certifi.where())
    tokens: list[str] = []

    for idx, url in enumerate(image_urls):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                "Referer": "https://www.xiaohongshu.com/",
            })
            with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                data = resp.read()
            # Determine extension from content-type
            ct = resp.headers.get("Content-Type", "image/jpeg")
            ext = ".jpg" if "jpeg" in ct or "jpg" in ct else ".png" if "png" in ct else ".webp" if "webp" in ct else ".jpg"
            # Write to temp file in project data dir (lark-cli needs accessible path)
            tmp_dir = Path(__file__).resolve().parent.parent / "data" / "tmp_images"
            tmp_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = tmp_dir / f"img_{idx+1:03d}{ext}"
            tmp_path.write_bytes(data)
            # Upload
            token = upload_image(str(tmp_path), folder_token, name=f"img_{idx+1:03d}{ext}")
            tokens.append(token)
            logger.info("Uploaded image %d/%d: %s", idx + 1, len(image_urls), token)
            # Cleanup
            tmp_path.unlink(missing_ok=True)
        except Exception as exc:
            logger.warning("Image upload failed for #%d: %s", idx + 1, exc)
            tokens.append("")  # placeholder for failed uploads
            continue

    # Cleanup temp dir
    try:
        tmp_dir = Path(__file__).resolve().parent.parent / "data" / "tmp_images"
        if tmp_dir.exists():
            import shutil
            shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception:
        pass

    return tokens


def create_docx(title: str, content: str, parent_folder_token: str) -> LarkDoc:
    """创建真·飞书 Docx 文档（不是 Drive-native md）。URL 为 /docx/<token>。

    使用 lark-cli `docs +create --api-version v2 --content @file` 接口。
    """
    content = _ensure_markdown_title(title, content)
    with _temp_md(content, "create_docx.md") as tmp:
        args = [
            "docs",
            "+create",
            "--api-version",
            "v2",
            "--title",
            title,
            "--parent-token",
            parent_folder_token,
            "--doc-format",
            "markdown",
            "--content",
            f"@{tmp}",
        ]
        resp = _run(args)
    payload = resp.get("data", {}) if resp.get("ok") is not None else resp
    document_payload = payload.get("document", {}) if isinstance(payload.get("document"), dict) else {}
    # docs +create v1 返回 doc_id / doc_url
    token = (
        payload.get("doc_id")
        or payload.get("document_id")
        or document_payload.get("document_id")
        or payload.get("objToken")
        or payload.get("token")
    )
    url = payload.get("doc_url") or payload.get("url") or document_payload.get("url") or ""
    if not token:
        raise LarkCliError(f"docs +create 返回不含 doc_id: {resp}")
    return LarkDoc(title=title, file_token=token, url=url)


def overwrite_docx(document_id: str, content: str, title: str = "") -> dict[str, Any]:
    """整文覆盖真·飞书 Docx 文档。可选同时更新标题。"""
    with _temp_md(content, "overwrite_docx.md") as tmp:
        args = [
            "docs",
            "+update",
            "--api-version",
            "v2",
            "--doc",
            document_id,
            "--command",
            "overwrite",
            "--doc-format",
            "markdown",
            "--content",
            f"@{tmp}",
        ]
        if title:
            args.extend(["--new-title", title])
        last_error: LarkCliError | None = None
        for attempt in range(3):
            try:
                return _run(args, timeout=240)
            except LarkCliError as exc:
                last_error = exc
                if "server time out" not in str(exc).lower():
                    raise
                if attempt == 2:
                    # Some docs hit intermittent v2 overwrite timeouts. Fallback to legacy overwrite.
                    return _overwrite_docx_legacy(document_id, tmp)
                time.sleep(2 + attempt * 3)
        raise last_error or LarkCliError("lark-cli docs update failed")


def _overwrite_docx_legacy(document_id: str, temp_markdown_path: str) -> dict[str, Any]:
    return _run(
        [
            "docs",
            "+update",
            "--doc",
            document_id,
            "--markdown",
            f"@{temp_markdown_path}",
            "--mode",
            "overwrite",
        ],
        timeout=240,
    )


from contextlib import contextmanager
import tempfile


@contextmanager
def _temp_md(content: str, hint_name: str):
    """\u5199\u5165\u4e34\u65f6 .md \u6587\u4ef6\u7ed9 lark-cli\u3002

    lark-cli \u8981\u6c42 --file \u662f CWD \u4e0b\u7684\u76f8\u5bf9\u8def\u5f84\uff0c\u6240\u4ee5\u5728 CWD \u521b\u5efa\u3002\u9000\u51fa\u65f6\u5220\u9664\u3002
    """
    cwd = os.getcwd()
    fd, abs_path = tempfile.mkstemp(prefix=".lark_md_", suffix=".md", dir=cwd)
    os.close(fd)
    rel_path = os.path.relpath(abs_path, cwd)
    if not rel_path.startswith("."):
        rel_path = "./" + rel_path
    try:
        # 移除孤立代理对（lone surrogates）—— xhs/抖音的异常 emoji 会带这种字符，
        # 直接用 utf-8 写入会抛 UnicodeEncodeError
        safe = _clean_content_for_lark(content)
        with open(abs_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(safe)
        yield rel_path
    finally:
        try:
            os.unlink(abs_path)
        except OSError:
            pass


# ----------------- \u9ad8\u5c42 API\uff1a\u4e0e pipeline.py \u9002\u914d -----------------


def create_kb_docs(config: Config, doc_titles: dict[str, str]) -> tuple[str, dict[str, str]]:
    """\u521b\u5efa\u4e00\u4e2a\u6839\u6587\u4ef6\u5939 + N \u4efd\u771f\u00b7\u98de\u4e66 Docx\u3002\u8fd4\u56de (folder_token, {key: document_id})\u3002

    \u5982\u679c .env \u4e2d\u5df2\u914d\u7f6e FEISHU_KB_FOLDER_TOKEN\uff0c\u590d\u7528\u5b83\uff1b\u5426\u5219\u65b0\u5efa\u4e00\u4e2a\u540c\u540d\u6587\u4ef6\u5939\u3002
    """
    folder_token = (config.feishu_kb_folder_token or "").strip()
    if not folder_token:
        folder_token = ensure_folder(config.feishu_kb_folder_name or "\u9762\u8bd5\u81ea\u52a8\u5316\u77e5\u8bc6\u5e93")
    ids: dict[str, str] = {}
    for key, title in doc_titles.items():
        seed = f"# {title}\n\n> \u7531 llm_interview_kb \u81ea\u52a8\u521b\u5efa\uff0c\u7b49\u5f85\u9996\u6b21\u540c\u6b65\u8986\u76d6\u3002\n"
        doc = create_docx(title, seed, folder_token)
        ids[key] = doc.file_token
    return folder_token, ids


def sync_kb_docs(config: Config, doc_titles: dict[str, str], exports: dict[str, str]) -> dict[str, str]:
    """\u6309 (key -> document_id) \u6620\u5c04\u8986\u5199\u771f\u00b7Docx\u3002\u8fd4\u56de\u540c\u4e00\u4efd id\u3002

    Args:
        exports: key -> markdown \u6587\u672c
    """
    file_tokens = config.feishu_doc_ids
    for key, content in exports.items():
        token = file_tokens.get(key, "")
        if not token:
            folder_token = (config.feishu_kb_folder_token or config.feishu_folder_token or "").strip()
            if not folder_token:
                continue
            doc = create_docx(doc_titles.get(key, key), content, folder_token)
            token = doc.file_token
            file_tokens[key] = token
            _persist_env_value(config.root / ".env", f"FEISHU_{key.upper()}_DOC_ID", token)
        overwrite_docx(token, content, title=doc_titles.get(key, ""))
    return file_tokens


# ─── 单链接解读：每条链接一篇独立文档 ───


_LINK_FOLDER_ENV = "FEISHU_LINK_FOLDER_TOKEN"


def _ensure_link_folder(config: Config) -> str:
    """确保「单链接解读」子文件夹存在，返回 folder_token。"""
    token = os.getenv(_LINK_FOLDER_ENV, "").strip()
    if token:
        return token
    parent = (config.feishu_kb_folder_token or config.feishu_folder_token or "").strip()
    if not parent:
        raise LarkCliError("未配置 FEISHU_KB_FOLDER_TOKEN / FEISHU_FOLDER_TOKEN")
    token = ensure_folder("单链接解读", parent_token=parent)
    _persist_env_value(config.root / ".env", _LINK_FOLDER_ENV, token)
    return token


def sync_link_doc(config: Config, title: str, content: str, source_url: str = "") -> LarkDoc:
    """为单条链接创建独立飞书文档，返回 LarkDoc。重复URL覆盖旧文档。"""
    folder_token = _ensure_link_folder(config)

    # 检查是否已有同 URL 的文档
    if source_url:
        cache = _load_link_cache(config)
        existing_token = cache.get(source_url)
        if existing_token:
            try:
                replace_docx_content(existing_token, title, content)
                url = f"https://my.feishu.cn/docx/{existing_token}"
                return LarkDoc(title=title, file_token=existing_token, url=url)
            except LarkCliError:
                # 旧文档可能已删除，创建新的
                pass

    doc = create_docx(title, content, folder_token)

    # 保存 URL→token 映射
    if source_url:
        cache = _load_link_cache(config)
        cache[source_url] = doc.file_token
        _save_link_cache(config, cache)

    return doc


def replace_docx_content(document_id: str, title: str, content: str) -> dict[str, Any]:
    """整文覆写飞书 Docx 文档内容。"""
    content = _ensure_markdown_title(title, content)
    with _temp_md(content, "replace_docx.md") as tmp:
        return _run([
            "docs",
            "+update",
            "--api-version", "v2",
            "--document-id", document_id,
            "--doc-format", "markdown",
            "--content", f"@{tmp}",
        ])


def _link_cache_path(config: Config) -> Path:
    return config.root / "data" / "link_doc_tokens.json"


def _load_link_cache(config: Config) -> dict[str, str]:
    path = _link_cache_path(config)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_link_cache(config: Config, cache: dict[str, str]) -> None:
    path = _link_cache_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


# ─── 每日早报：按日期独立文档 ───


_DAILY_FOLDER_ENV = "FEISHU_DAILY_FOLDER_TOKEN"


def _ensure_daily_folder(config: Config) -> str:
    """确保「每日早报」子文件夹存在，返回 folder_token。"""
    token = os.getenv(_DAILY_FOLDER_ENV, "").strip()
    if token:
        return token
    parent = (config.feishu_kb_folder_token or config.feishu_folder_token or "").strip()
    if not parent:
        raise LarkCliError("未配置 FEISHU_KB_FOLDER_TOKEN / FEISHU_FOLDER_TOKEN")
    token = ensure_folder("每日早报", parent_token=parent)
    _persist_env_value(config.root / ".env", _DAILY_FOLDER_ENV, token)
    return token


def _daily_cache_path(config: Config) -> Path:
    return config.root / "data" / "daily_doc_tokens.json"


def _load_daily_cache(config: Config) -> dict[str, str]:
    path = _daily_cache_path(config)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_daily_cache(config: Config, cache: dict[str, str]) -> None:
    path = _daily_cache_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


def sync_daily_doc(config: Config, date_str: str, content: str) -> LarkDoc:
    """为指定日期创建或覆盖早报文档。date_str 格式如 '2025-07-12'。"""
    folder_token = _ensure_daily_folder(config)
    title = f"每日早报 · {date_str}"

    cache = _load_daily_cache(config)
    existing_token = cache.get(date_str, "")

    if existing_token:
        # 覆盖已有文档
        overwrite_docx(existing_token, _ensure_markdown_title(title, content))
        return LarkDoc(title=title, file_token=existing_token, url=f"https://my.feishu.cn/docx/{existing_token}")

    # 首次创建
    doc = create_docx(title, content, folder_token)
    cache[date_str] = doc.file_token
    _save_daily_cache(config, cache)
    return doc


def _ensure_markdown_title(title: str, content: str) -> str:
    content = content or ""
    if re.match(r"^\s*#\s+", content):
        return content
    return f"# {title}\n\n{content}".strip() + "\n"


def _clean_content_for_lark(content: str) -> str:
    safe = "".join(ch for ch in (content or "") if not (0xD800 <= ord(ch) <= 0xDFFF))
    marker = r"@?\.?lark_md_[A-Za-z0-9_-]+(?:\.md)?"
    lines = []
    for line in safe.splitlines():
        if re.fullmatch(rf"\s*{marker}\s*", line):
            continue
        lines.append(re.sub(marker, "", line))
    return "\n".join(lines)


def _persist_env_value(path: Path, key: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines() if path.exists() else []
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    replaced = False
    for idx, line in enumerate(lines):
        if pattern.match(line):
            lines[idx] = f"{key}={value}"
            replaced = True
            break
    if not replaced:
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
