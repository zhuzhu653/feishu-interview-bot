from __future__ import annotations

import json
import os
import shutil
import site
import sysconfig
import subprocess
from pathlib import Path
from typing import Any, Iterable

from .config import Config
from .extract import classify_tags
from .models import RawPost
from .ocr import ocr_images
from .xhs import normalize_post


class XHSCLIError(RuntimeError):
    pass


class XHSCLICrawler:
    """No-Docker Xiaohongshu crawler backed by the external `xhs-cli` command."""

    def __init__(self, config: Config):
        self.config = config
        self.command = _resolve_command(config.xhs_cli_command)

    def check_available(self) -> None:
        if not self.command:
            raise XHSCLIError(
                "Cannot find `xhs`. Install xhs-cli first, then run `xhs login` once."
            )

    def crawl_keyword(self, keyword: str, limit: int) -> list[RawPost]:
        self.check_available()
        search_payload = self._run_json(["search", keyword, "--json"])
        candidates = list(_collect_candidates(search_payload))[:limit]
        posts: list[RawPost] = []
        for candidate in candidates:
            note_id = _first(candidate, "id", "note_id", "noteId", "feed_id", "feedId")
            detail_payload: Any = candidate
            if note_id:
                try:
                    detail_payload = self._read_note(note_id)
                except XHSCLIError:
                    detail_payload = candidate
            post = normalize_post(detail_payload, keyword, feed_id=note_id)
            post.ocr_text = ocr_images(post.image_urls, self.config.ocr_engine)
            post.tags = classify_tags(" ".join([post.title, post.content, post.ocr_text]))
            post.finalize_hash()
            posts.append(post)
        return posts

    def _read_note(self, note_id: str) -> Any:
        args = ["read", note_id, "--json"]
        if self.config.xhs_cli_include_comments:
            args.append("--comments")
        return self._run_json(args)

    def _run_json(self, args: list[str]) -> Any:
        completed = subprocess.run(
            [self.command, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=self.config.request_timeout_seconds,
            env=_xhs_env(),
        )
        if completed.returncode != 0:
            message = completed.stderr.strip() or completed.stdout.strip()
            raise XHSCLIError(message or f"`{self.command} {' '.join(args)}` failed.")
        text = _extract_json_text(completed.stdout)
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise XHSCLIError(f"xhs-cli returned non-JSON output: {completed.stdout[:500]}") from exc


def _extract_json_text(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        return stripped
    start_positions = [pos for pos in (stripped.find("{"), stripped.find("[")) if pos >= 0]
    if not start_positions:
        return stripped
    return stripped[min(start_positions) :]


def _resolve_command(command: str) -> str:
    command = command.strip() or "xhs"
    direct = shutil.which(command)
    if direct:
        return direct
    path = Path(command)
    if path.exists():
        return str(path)
    if command.lower() not in {"xhs", "xhs.exe", "xhs.cmd"}:
        return ""
    bases = {
        Path(site.USER_BASE),
        Path(site.getuserbase()),
        Path(site.getusersitepackages()).parent,
        Path(sysconfig.get_path("scripts")),
    }
    for base in bases:
        for name in ("xhs.exe", "xhs.cmd", "xhs"):
            candidate = base / "Scripts" / name
            if candidate.exists():
                return str(candidate)
            candidate = base / name
            if candidate.exists():
                return str(candidate)
    return ""


def _xhs_env() -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PROCESSOR_ARCHITECTURE", "AMD64")
    return env


def _collect_candidates(payload: Any) -> Iterable[dict[str, Any]]:
    payload = _unwrap(payload)
    if isinstance(payload, list):
        for item in payload:
            yield from _collect_candidates(item)
        return
    if not isinstance(payload, dict):
        return
    if _first(payload, "id", "note_id", "noteId", "feed_id", "feedId") and (
        _first(payload, "title", "display_title", "desc", "content")
        or "note" in payload
        or "note_card" in payload
    ):
        yield payload
    for key in ("items", "notes", "feeds", "data", "result", "list"):
        value = payload.get(key)
        if value is not None and value is not payload:
            yield from _collect_candidates(value)


def _unwrap(value: Any) -> Any:
    if isinstance(value, dict):
        for key in ("data", "result"):
            nested = value.get(key)
            if isinstance(nested, (dict, list)):
                return _unwrap(nested)
    return value


def _first(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return str(value)
    return ""
