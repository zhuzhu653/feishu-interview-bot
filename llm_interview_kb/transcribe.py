"""音视频下载 + 字幕转录。

依赖：yt-dlp、faster-whisper、ffmpeg。
优先尝试 yt-dlp 拉官方 / AI 字幕；没有字幕时再走 whisper ASR 兜底。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional


_WHISPER_MODEL = None


def _get_model(size: str = "small"):
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        # 规避 anaconda + torch 同时引入 libiomp5md.dll 的冲突
        os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")
        from faster_whisper import WhisperModel  # type: ignore
        # CPU + int8，速度/精度兼顾
        _WHISPER_MODEL = WhisperModel(size, device="cpu", compute_type="int8")
    return _WHISPER_MODEL


def _find_ffmpeg_dir() -> Optional[str]:
    """查找 ffmpeg.exe 所在目录（PATH 没刷新时兜底）。"""
    ff = shutil.which("ffmpeg")
    if ff:
        return str(Path(ff).parent)
    env_hint = os.environ.get("FFMPEG_DIR")
    if env_hint and Path(env_hint).exists():
        return env_hint
    # winget 默认安装位置
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
    if base.exists():
        for cand in base.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"):
            return str(cand.parent)
    return None


def _ensure_ffmpeg_on_path() -> None:
    if shutil.which("ffmpeg"):
        return
    d = _find_ffmpeg_dir()
    if d:
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def _parse_vtt(text: str) -> str:
    """解析 WebVTT 字幕为纯文本（去重相邻重复行）。"""
    lines, prev = [], ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("WEBVTT") or re.match(r"^\d{2}:\d{2}", line) or line.isdigit():
            continue
        # 去掉 <...> 样式标签
        line = re.sub(r"<[^>]+>", "", line).strip()
        if line and line != prev:
            lines.append(line)
            prev = line
    return "\n".join(lines)


def _parse_srt(text: str) -> str:
    """解析 SRT 字幕为纯文本。"""
    lines, prev = [], ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.isdigit() or re.match(r"^\d{2}:\d{2}:\d{2},", line):
            continue
        line = re.sub(r"<[^>]+>", "", line).strip()
        if line and line != prev:
            lines.append(line)
            prev = line
    return "\n".join(lines)


def _parse_json3(text: str) -> str:
    """解析 YouTube json3 字幕格式为纯文本。"""
    try:
        data = json.loads(text)
    except Exception:
        return ""
    parts = []
    for event in data.get("events", []):
        segs = event.get("segs") or []
        chunk = "".join((s.get("utf8") or "") for s in segs).strip()
        if chunk and chunk != "\n":
            parts.append(chunk)
    return " ".join(parts)


def try_fetch_subtitles_via_ytdlp(url: str) -> Optional[str]:
    """尝试用 yt-dlp 拉官方 / AI 字幕，返回纯文本；无字幕或出错时返回 None。"""
    _ensure_ffmpeg_on_path()
    with tempfile.TemporaryDirectory(prefix="kb_subs_") as td:
        name = hashlib.md5(url.encode("utf-8")).hexdigest()[:16]
        out_template = str(Path(td) / name)
        cmd_base = [
            "--write-subs", "--write-auto-subs",
            "--sub-langs", "zh-CN,zh,zh-Hans,zh-Hant,en",
            "--skip-download",
            "--no-playlist",
            "--convert-subs", "vtt",
            "-o", out_template,
            "-q", "--no-warnings",
            url,
        ]
        ff_dir = _find_ffmpeg_dir()
        extra = ["--ffmpeg-location", ff_dir] if ff_dir else []

        # 优先用 python -m yt_dlp 规避 PATH 问题
        py = shutil.which("python") or "python"
        try:
            subprocess.run(
                [py, "-m", "yt_dlp"] + cmd_base[:cmd_base.index(url)] + extra + [url],
                check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            )
        except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
            return None

        # 找字幕文件，偏好中文 vtt
        td_path = Path(td)
        candidates = sorted(
            list(td_path.glob("*.vtt")) + list(td_path.glob("*.srt")) + list(td_path.glob("*.json3")),
            key=lambda p: (0 if any(x in p.name for x in ("zh", "zh-CN", "zh-Hans")) else 1, p.suffix),
        )
        for sub_file in candidates:
            raw = sub_file.read_text(encoding="utf-8", errors="replace")
            if sub_file.suffix == ".vtt":
                text = _parse_vtt(raw)
            elif sub_file.suffix == ".srt":
                text = _parse_srt(raw)
            else:
                text = _parse_json3(raw)
            text = text.strip()
            if len(text) > 100:
                return text
    return None


def download_audio(url: str, out_dir: Path) -> Optional[Path]:
    """用 yt-dlp 把视频下载并抽取音频到本地。返回音频文件路径，失败返回 None。"""
    _ensure_ffmpeg_on_path()
    out_dir.mkdir(parents=True, exist_ok=True)
    name = hashlib.md5(url.encode("utf-8")).hexdigest()[:16]
    out_template = str(out_dir / f"{name}.%(ext)s")
    ff_dir = _find_ffmpeg_dir()
    cmd = ["yt-dlp", "-q", "--no-warnings", "-x", "--audio-format", "mp3", "--no-playlist", "-o", out_template]
    if ff_dir:
        cmd += ["--ffmpeg-location", ff_dir]
    cmd.append(url)
    # 优先用 python -m yt_dlp，规避 PATH 缺失
    py_cmd = [shutil.which("python") or "python", "-m", "yt_dlp"] + cmd[1:]
    try:
        subprocess.run(py_cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace")
    except (subprocess.CalledProcessError, FileNotFoundError):
        # 兜底：直接 ffmpeg 抓 mp4（xhs 直链）
        target = out_dir / f"{name}.mp3"
        ff = shutil.which("ffmpeg") or (str(Path(ff_dir) / "ffmpeg.exe") if ff_dir else "ffmpeg")
        try:
            subprocess.run(
                [ff, "-y", "-i", url, "-vn", "-acodec", "libmp3lame", str(target)],
                check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            return target if target.exists() else None
        except (subprocess.CalledProcessError, FileNotFoundError):
            return None
    # 找到生成的文件
    for ext in ("mp3", "m4a", "webm", "opus", "wav"):
        p = out_dir / f"{name}.{ext}"
        if p.exists():
            return p
    return None


def transcribe_file(audio_path: Path, model_size: str = "small", language: Optional[str] = None) -> str:
    """对音频文件转录，返回纯文本。"""
    model = _get_model(model_size)
    segments, _info = model.transcribe(
        str(audio_path),
        language=language,
        vad_filter=True,
    )
    return "\n".join(s.text.strip() for s in segments if s.text).strip()


def transcribe_url(url: str, model_size: str = "small", language: Optional[str] = None) -> Optional[str]:
    """端到端：优先拉字幕，无字幕时下载 + whisper ASR 兜底。失败返回 None。"""
    # 对有字幕源（B站 / YouTube）优先走字幕通道
    _SUBTITLE_SITES = ("bilibili.com", "b23.tv", "youtube.com", "youtu.be")
    if any(s in url for s in _SUBTITLE_SITES):
        subs = try_fetch_subtitles_via_ytdlp(url)
        if subs:
            return subs
    # 兜底：whisper ASR
    with tempfile.TemporaryDirectory(prefix="kb_transcribe_") as td:
        audio = download_audio(url, Path(td))
        if not audio:
            return None
        try:
            return transcribe_file(audio, model_size=model_size, language=language)
        except Exception:
            return None
