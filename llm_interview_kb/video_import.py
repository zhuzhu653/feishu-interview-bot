"""B 站 / YouTube 视频字幕抓取与 ASR 兜底。

工作流：
1. 先用 yt-dlp 拉「人工 + 自动」字幕（zh-Hans / zh-CN / en）。
2. 若无字幕，再走 faster-whisper 本地转写（可选依赖）。
3. 输出统一的纯文本 transcript。
"""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any


class VideoImportError(RuntimeError):
    pass


_TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}[.,]\d{3} --> ")
_CUE_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_NUM_RE = re.compile(r"^\d+$")


def fetch_video_transcript(
    url: str,
    *,
    languages: tuple[str, ...] = ("zh-Hans", "zh-CN", "zh", "en"),
    enable_whisper: bool = False,
    whisper_model: str = "base",
) -> tuple[str, str]:
    """返回 (transcript, source)，source 可能是 'subtitle:<lang>' 或 'whisper:<model>'。"""
    try:
        text, lang = _try_yt_dlp_subs(url, languages)
        if text.strip():
            return text, f"subtitle:{lang}"
    except VideoImportError:
        pass

    if enable_whisper:
        text = _try_whisper(url, whisper_model)
        if text.strip():
            return text, f"whisper:{whisper_model}"

    raise VideoImportError(
        "未取到字幕；可设 VIDEO_AUTO_TRANSCRIBE=true 启用 faster-whisper 本地转写，"
        "或手动用 --transcript-file 传入字幕文件。"
    )


def _try_yt_dlp_subs(url: str, languages: tuple[str, ...]) -> tuple[str, str]:
    try:
        import yt_dlp  # type: ignore
    except ImportError as exc:
        raise VideoImportError("yt-dlp 未安装；pip install yt-dlp") from exc

    with tempfile.TemporaryDirectory(prefix="ytdlp_") as tmp:
        out_tpl = str(Path(tmp) / "%(id)s.%(ext)s")
        opts = {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": list(languages),
            "subtitlesformat": "vtt/srt/best",
            "outtmpl": out_tpl,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 30,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:  # noqa: BLE001
            raise VideoImportError(f"yt-dlp 抽取失败：{exc}") from exc

        video_id = info.get("id", "") if isinstance(info, dict) else ""
        for lang in languages:
            for suffix in (".vtt", ".srt"):
                path = Path(tmp) / f"{video_id}.{lang}{suffix}"
                if path.exists():
                    return _parse_subtitle(path.read_text(encoding="utf-8", errors="ignore")), lang
        # fallback：枚举目录里所有字幕文件
        for path in Path(tmp).glob("*.vtt"):
            return _parse_subtitle(path.read_text(encoding="utf-8", errors="ignore")), path.stem.split(".")[-1]
        for path in Path(tmp).glob("*.srt"):
            return _parse_subtitle(path.read_text(encoding="utf-8", errors="ignore")), path.stem.split(".")[-1]
    return "", ""


def _parse_subtitle(raw: str) -> str:
    lines: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("WEBVTT") or s.startswith("Kind:") or s.startswith("Language:"):
            continue
        if _TIME_RE.match(s) or "-->" in s:
            continue
        if _BLOCK_NUM_RE.match(s):
            continue
        s = _CUE_TAG_RE.sub("", s)
        if s and (not lines or lines[-1] != s):
            lines.append(s)
    return "\n".join(lines)


def _try_whisper(url: str, model_size: str) -> str:
    import os
    # Ensure HF mirror is set for Chinese servers
    if not os.environ.get("HF_ENDPOINT"):
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    try:
        from faster_whisper import WhisperModel  # type: ignore
        import yt_dlp  # type: ignore
    except ImportError as exc:
        raise VideoImportError(
            "faster-whisper 未安装；pip install faster-whisper（或设 VIDEO_AUTO_TRANSCRIBE=false）"
        ) from exc

    with tempfile.TemporaryDirectory(prefix="whisper_") as tmp:
        audio_tpl = str(Path(tmp) / "%(id)s.%(ext)s")
        opts = {
            "format": "bestaudio/best",
            "outtmpl": audio_tpl,
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3"}],
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 30,
            # Abort if download speed drops below 10KB/s for 30s
            "throttledratelimit": 10_000,
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:  # noqa: BLE001
            raise VideoImportError(f"yt-dlp 下载音频失败：{exc}") from exc
        audio_files = list(Path(tmp).glob("*.mp3")) + list(Path(tmp).glob("*.m4a"))
        if not audio_files:
            raise VideoImportError("yt-dlp 未生成音频文件（需要 ffmpeg 在 PATH 中）。")

        model = WhisperModel(model_size, device="auto", compute_type="auto")
        segments, _ = model.transcribe(str(audio_files[0]), language="zh", vad_filter=True)
        return "\n".join(seg.text.strip() for seg in segments if seg.text and seg.text.strip())


def probe_video_info(url: str) -> dict[str, Any]:
    try:
        import yt_dlp  # type: ignore
    except ImportError as exc:
        raise VideoImportError("yt-dlp 未安装") from exc
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
        info = ydl.extract_info(url, download=False)
    if not isinstance(info, dict):
        return {}
    return {
        "id": info.get("id", ""),
        "title": info.get("title", ""),
        "uploader": info.get("uploader", ""),
        "duration": info.get("duration", 0),
        "webpage_url": info.get("webpage_url", url),
    }
