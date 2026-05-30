from __future__ import annotations

import shutil
import sqlite3
import importlib.util
from pathlib import Path

from .config import Config
from .link_import import zhihu_auth_status
from .xhs_edge import load_cookie_dict


def build_status_report(config: Config) -> str:
    lines = ["# 当前状态", ""]
    lines.append(f"- 工作目录：{config.root}")
    lines.append(f"- 数据库：{_exists(config.db_path)} {config.db_path}")
    lines.append(f"- 导出目录：{_exists(config.export_dir)} {config.export_dir}")
    lines.append(f"- `.env`：{_exists(config.root / '.env')} {config.root / '.env'}")

    # DB 统计
    db_stats = _db_stats(config.db_path)
    if db_stats:
        lines.append(f"- 帖子数：{db_stats.get('posts', 0)}  题目数：{db_stats.get('questions', 0)}  已重写：{db_stats.get('rewritten', 0)}  有转录：{db_stats.get('transcribed', 0)}")
        if db_stats.get("last_crawl"):
            lines.append(f"- 最近采集：{db_stats['last_crawl']}")

    lines.append("")
    lines.append("## 配置状态")
    lines.append(f"- 飞书 app_id：{'✅ 已配置' if config.feishu_app_id else '❌ 未配置'}")
    lines.append(f"- 飞书 folder token：{'✅ 已配置' if config.feishu_folder_token else '❌ 未配置'}")
    lines.append(f"- LLM API key：{'✅ 已配置' if config.llm_api_key else '❌ 未配置（需要用于 answer-rewrite/resume-analyze）'}")
    lines.append(f"- LLM 模型：{config.llm_model or '(未设置，默认 deepseek-chat)'}")
    lines.append(f"- OCR 引擎：{config.ocr_engine}{'  （默认跳过，可改 pytesseract 或 vision）' if config.ocr_engine == 'none' else ''}")
    lines.append(f"- 小红书 provider：{config.xhs_provider}")
    lines.append(f"- 小红书 cookies：{'✅ 已配置' if load_cookie_dict(config) else '❌ 未配置'}")
    zhihu_state = zhihu_auth_status(timeout=min(config.request_timeout_seconds, 10))
    zhihu_icon = "✅" if zhihu_state.get("authenticated") else ("⚠️" if zhihu_state.get("cookie_found") else "❌")
    lines.append(
        f"- 知乎 cookies：{zhihu_icon} found={zhihu_state.get('cookie_found')} "
        f"z_c0={zhihu_state.get('has_z_c0')} d_c0={zhihu_state.get('has_d_c0')} "
        f"api={zhihu_state.get('api_status')}；{zhihu_state.get('message')}"
    )
    lines.append(f"- xhs CLI：{_command_state('xhs')}")
    lines.append(f"- yt-dlp：{_command_state('yt-dlp', module_name='yt_dlp')}")
    lines.append(f"- faster-whisper：{_command_state('faster-whisper', module_name='faster_whisper')}")
    lines.append(f"- ffmpeg：{_command_state('ffmpeg')}")
    lines.append("")
    lines.append("## 下一步建议")
    if not config.feishu_app_id or not config.feishu_app_secret or not config.feishu_folder_token:
        lines.append("- 先运行 `powershell -ExecutionPolicy Bypass -File scripts\\setup_env.ps1` 配置飞书。")
    if not load_cookie_dict(config):
        lines.append("- 运行 `powershell -ExecutionPolicy Bypass -File scripts\\xhs_cookie_login.ps1` 保存小红书登录态。")
    if not zhihu_state.get("authenticated"):
        lines.append("- 若要抓知乎，请先确保本机浏览器知乎登录态有效；可运行 `python -m llm_interview_kb.cli zhihu-check` 查看状态。")
    if not config.db_path.exists():
        lines.append("- 运行 `python -m llm_interview_kb.cli init` 初始化数据库。")
    lines.append("- 小规模验证：`python -m llm_interview_kb.cli crawl --provider edge --keywords LLM --limit 3 --sync-feishu`。")
    return "\n".join(lines) + "\n"


def _db_stats(db_path: Path) -> dict:
    if not db_path.exists():
        return {}
    try:
        conn = sqlite3.connect(str(db_path), timeout=5)
        cur = conn.cursor()
        stats: dict = {}
        cur.execute("SELECT COUNT(*) FROM posts")
        stats["posts"] = cur.fetchone()[0]
        try:
            cur.execute("SELECT COUNT(*) FROM questions")
            stats["questions"] = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM questions WHERE status = 'answered'")
            stats["rewritten"] = cur.fetchone()[0]
        except sqlite3.OperationalError:
            pass
        try:
            cur.execute("SELECT COUNT(*) FROM posts WHERE transcript_text IS NOT NULL AND transcript_text != ''")
            stats["transcribed"] = cur.fetchone()[0]
        except sqlite3.OperationalError:
            pass
        try:
            cur.execute("SELECT MAX(created_at) FROM posts")
            row = cur.fetchone()
            if row and row[0]:
                stats["last_crawl"] = str(row[0])[:16]
        except sqlite3.OperationalError:
            pass
        conn.close()
        return stats
    except Exception:
        return {}


def _exists(path: Path) -> str:
    return "存在" if path.exists() else "不存在"


def _command_state(command: str, module_name: str = "") -> str:
    resolved = shutil.which(command)
    if resolved:
        return f"✅ 可用：{resolved}"
    if module_name and importlib.util.find_spec(module_name):
        return f"✅ 可用：python -m {module_name}"
    fallback = Path.home() / "AppData" / "Roaming" / "Python" / "Python312" / "Scripts" / f"{command}.exe"
    if fallback.exists():
        return f"✅ 可用：{fallback}"
    return "❌ 未找到"

