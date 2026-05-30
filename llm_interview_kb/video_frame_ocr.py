from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from .ocr import ocr_images


class VideoFrameOCRError(RuntimeError):
    pass


def sample_video_frames(video_path: Path, *, max_frames: int = 6) -> list[Path]:
    """Sample frames from a local video file with ffmpeg."""
    if not video_path.exists():
        raise VideoFrameOCRError(f"video not found: {video_path}")
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    tmp_dir = Path(tempfile.mkdtemp(prefix="kb_video_frames_"))
    out_pattern = tmp_dir / "frame_%03d.jpg"
    vf = f"fps=1/{max(1, 60 // max(1, max_frames))}"
    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(video_path),
        "-vf",
        vf,
        "-frames:v",
        str(max_frames),
        str(out_pattern),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    except FileNotFoundError as exc:
        raise VideoFrameOCRError("ffmpeg not found") from exc
    except subprocess.CalledProcessError as exc:
        raise VideoFrameOCRError((exc.stderr or exc.stdout or str(exc))[:500]) from exc
    frames = sorted(tmp_dir.glob("frame_*.jpg"))
    if not frames:
        raise VideoFrameOCRError("ffmpeg did not produce frames")
    return frames


def ocr_video_frames(video_path: Path, *, engine: str = "none", max_frames: int = 6) -> tuple[list[Path], str]:
    frames = sample_video_frames(video_path, max_frames=max_frames)
    text = ocr_images([str(frame) for frame in frames], engine=engine, max_images=max_frames)
    return frames, text