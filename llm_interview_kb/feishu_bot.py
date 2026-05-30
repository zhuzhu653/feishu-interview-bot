"""Feishu Bot MVP – 通过 lark-cli event consume 长轮询接收消息并回复。

支持命令:
  /jd <岗位JD文本>  – 分析 JD 并生成面试作战计划
  /link <URL>       – 导入链接并解析到知识库
  /stats            – 显示知识库统计信息
  /help             – 显示帮助信息
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config, load_config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# 用户会话状态管理 (跨会话持久化)
# ---------------------------------------------------------------------------

@dataclass
class MockSession:
    """多轮模拟面试会话状态。"""
    jd_text: str
    questions: list[str] = field(default_factory=list)
    current_q: int = 0
    answers: list[str] = field(default_factory=list)
    scores: list[dict] = field(default_factory=list)
    active: bool = True


class UserStateManager:
    """管理用户跨会话状态（SQLite持久化 + 内存mock会话）。"""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS user_state (
                user_id TEXT PRIMARY KEY,
                state_json TEXT NOT NULL DEFAULT '{}',
                updated_at TEXT
            )
        """)
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS mock_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                jd_summary TEXT,
                scores_json TEXT,
                feedback TEXT
            )
        """)
        self.conn.commit()
        # 内存中的活跃 mock 会话
        self._mock_sessions: dict[str, MockSession] = {}
        self._lock = threading.Lock()

    def get_mock_session(self, user_id: str) -> MockSession | None:
        with self._lock:
            session = self._mock_sessions.get(user_id)
            if session and session.active:
                return session
            return None

    def start_mock_session(self, user_id: str, jd_text: str, questions: list[str]) -> MockSession:
        with self._lock:
            session = MockSession(jd_text=jd_text, questions=questions)
            self._mock_sessions[user_id] = session
            return session

    def end_mock_session(self, user_id: str) -> MockSession | None:
        with self._lock:
            session = self._mock_sessions.pop(user_id, None)
            if session:
                session.active = False
            return session

    def save_mock_result(self, user_id: str, jd_summary: str, scores_json: str, feedback: str) -> None:
        from .models import now_iso
        self.conn.execute(
            "INSERT INTO mock_history (user_id, timestamp, jd_summary, scores_json, feedback) VALUES (?, ?, ?, ?, ?)",
            (user_id, now_iso(), jd_summary, scores_json, feedback),
        )
        self.conn.commit()

    def get_state(self, user_id: str) -> dict:
        row = self.conn.execute("SELECT state_json FROM user_state WHERE user_id = ?", (user_id,)).fetchone()
        if row:
            return json.loads(row[0])
        return {}

    def set_state(self, user_id: str, state: dict) -> None:
        from .models import now_iso
        self.conn.execute(
            "INSERT OR REPLACE INTO user_state (user_id, state_json, updated_at) VALUES (?, ?, ?)",
            (user_id, json.dumps(state, ensure_ascii=False), now_iso()),
        )
        self.conn.commit()

    def get_mock_history(self, user_id: str, limit: int = 5) -> list[dict]:
        rows = self.conn.execute(
            "SELECT timestamp, jd_summary, scores_json, feedback FROM mock_history WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
        return [{"timestamp": r[0], "jd_summary": r[1], "scores_json": r[2], "feedback": r[3]} for r in rows]


# 全局状态管理器（延迟初始化）
_state_manager: UserStateManager | None = None


def _get_state_manager(config: Config) -> UserStateManager:
    global _state_manager
    if _state_manager is None:
        _state_manager = UserStateManager(config.data_dir / "user_state.sqlite3")
    return _state_manager

HELP_TEXT = """📋 可用命令:

🎯 核心准备:
/jd <JD文本或链接> – 分析JD+匹配度评分+作战计划
/jd_rerun [编号] – 重新分析已存储的JD
/jd_batch – 批量对比所有JD+投递优先级
/resume <JD> – 根据JD生成定制化简历
/resume_base <JD> – 从母版裁剪精简版简历
/mock [JD|编号] – 静态模拟面试(6-8题)
/mock_start [JD|编号] – 🆕交互式多轮模拟面试
/mock_end – 结束多轮面试并获取总评
/mock_mode [friendly|standard|hard] – 面试模式
/pitch [项目] – 项目讲稿(30s/1min/3min)
/pitch_en [项目] – 英文版讲稿

🧠 面试辅助:
/prep <JD|编号> – 面试前1h准备Brief
/debrief <面试回顾> – 面后复盘+根因诊断
/concerns [JD] – 面试官顾虑预判+反制
/questions [JD] – 你该问面试官的好问题
/hype [岗位] – 面试前心态调整
/analyze <文字稿> – 面试转录逐题分析
/practice [1-8] – 分级练习训练
/present [主题] – Presentation面准备
/salary [JD] – 薪酬谈判教练
/negotiate [offer情况] – Offer谈判攻略
/apply <问题> – 网申问答代写
/angle <项目> – 项目多角度叙事
/research <公司名> – 公司深度调研

📝 简历工具:
/template [standard|ats|academic|brief] – 多模板简历
/review [JD] – 简历审查检查表
/trace – 事实溯源(每条claim可信度)
/changelog <JD> – 简历修改说明
/import_resume <文本> – 导入简历
/docx – 导出格式说明

📦 素材与状态:
/stories – STAR故事库(add/match/del)
/material – 素材库(一次录入多次改写)
/profile – 个人档案管理
/kickoff – 建档+教练计划
/feedback <内容> – 记录面试反馈
/intel – 面试情报库(按公司)
/story_map <JD> – 故事→面试题映射
/progress – 进步趋势追踪
/reflect – 求职全程回顾

🔧 项目包装:
/github_proj <JD|关键词> – 按JD找开源项目
/audit <项目> – 项目代码审计
/guide <项目> [quick|full|prod] – 跑通指导
/mod <项目> – 魔改方案推荐
/pack <JD> – 一键Interview Pack
/ready [JD] – 投递就绪检查
/assess – 水平评估

⚙️ 系统设置:
/directness [1-5] – 反馈直接程度
/calibrate [结果] – AI评分校准
/meta – 教练元检查
/model [模型名] – 查看/切换LLM
/stats – 知识库统计
/daily – 每日爬取+同步
/help – 显示本帮助

📚 知识采集:
/doc <URL> – 项目总手册
/link <URL> – 导入链接(支持批量)
/search <关键词> – 搜索知识库

💡 直接发消息即可智能对话"""


def _find_lark_cli() -> str:
    for name in ("lark-cli.exe", "lark-cli", "lark-cli.cmd"):
        path = shutil.which(name)
        if path:
            return path
    raise RuntimeError("未找到 lark-cli")


def _reply(message_id: str, text: str) -> None:
    """回复一条消息 (bot 身份)。"""
    cli = _find_lark_cli()
    # 截断过长消息, 飞书单条消息上限约 30000 字符
    if len(text) > 28000:
        text = text[:28000] + "\n\n... (内容过长已截断)"
    # 使用 --content JSON 格式传递, 避免多行文本在 Windows .CMD 脚本下破坏参数
    content_json = json.dumps({"text": text}, ensure_ascii=False)
    try:
        result = subprocess.run(
            [cli, "im", "+messages-reply", "--message-id", message_id,
             "--content", content_json, "--msg-type", "text", "--as", "bot"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        if result.returncode != 0:
            logger.error("Reply failed (rc=%d): %s", result.returncode, result.stderr[:200])
        else:
            logger.info("Reply sent to %s (len=%d)", message_id, len(text))
    except Exception as exc:
        logger.error("Reply failed for %s: %s", message_id, exc)


def _reply_card(message_id: str, card: dict) -> None:
    """回复一条消息卡片 (bot 身份)。"""
    cli = _find_lark_cli()
    content_json = json.dumps(card, ensure_ascii=False)
    try:
        result = subprocess.run(
            [cli, "im", "+messages-reply", "--message-id", message_id,
             "--content", content_json, "--msg-type", "interactive", "--as", "bot"],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        if result.returncode != 0:
            logger.error("Card reply failed (rc=%d): %s", result.returncode, result.stderr[:200])
            # 降级为纯文本
            _reply(message_id, card.get("fallback", {}).get("text", "卡片发送失败"))
        else:
            logger.info("Card reply sent to %s", message_id)
    except Exception as exc:
        logger.error("Card reply failed for %s: %s", message_id, exc)


def _build_help_card() -> dict:
    """构建 /help 命令的消息卡片。"""
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": "🎯 Sylvia 面试助手"},
            "template": "blue"
        },
        "elements": [
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "我帮你搞定从投递到拿 offer 的全流程。\n"
                    "**不知道干什么？从下面「快速上手」开始👇**"
                )}
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": "**🚀 快速上手（3步拿下面试）**"}
            },
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "**① 粘贴 JD** → `/jd` <粘贴岗位描述>\n"
                    "　　→ 自动分析岗位要求 + 告诉你匹配度多少分\n\n"
                    "**② 定制简历** → `/resume` <JD或编号>\n"
                    "　　→ 针对该岗位重写你的项目经历\n\n"
                    "**③ 模拟面试** → `/mock`\n"
                    "　　→ 出 6-8 道真题 + 参考答案 + 评分"
                )}
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": "**📋 投递阶段** — 找岗位、写简历、投出去"}
            },
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "`/research` <公司名> — 调研公司背景+技术栈\n"
                    "`/jd` <JD> — 分析岗位+打分 | `/jd_batch` 批量分析\n"
                    "`/resume` <JD> — 定制简历 | `/resume_base` 基础简历\n"
                    "`/apply` <JD> — 生成完整求职信\n"
                    "`/salary` — 薪资竞争力分析"
                )}
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": "**🎤 面试阶段** — 准备、练习、上场"}
            },
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "`/prep` <JD编号> — 一键生成面试准备大纲\n"
                    "`/mock` [JD] — 模拟面试 | `/mock_start` 实战模式\n"
                    "`/pitch` / `/pitch_en` — 项目讲稿(中/英)\n"
                    "`/present` <项目> — 项目演示要点\n"
                    "`/concerns` [JD] — 预判面试官顾虑\n"
                    "`/questions` [JD] — 反问面试官的好问题\n"
                    "`/hype` — 面试前信心加油站"
                )}
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": "**📝 面试后** — 复盘、跟进、谈薪"}
            },
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "`/debrief` <面试经过> — AI复盘+改进建议\n"
                    "`/reflect` <经历> — 深度反思某次表现\n"
                    "`/feedback` <记录> — 保存面试反馈\n"
                    "`/negotiate` — 谈薪策略指导\n"
                    "`/calibrate` — 校准你的面试状态"
                )}
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": "**🧠 日常积累** — 让每次准备更从容"}
            },
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "`/stories` — 管理你的 STAR 故事库\n"
                    "`/doc` <GitHub URL> — 项目深度手册\n"
                    "`/link` <URL> — 导入技术文章到知识库\n"
                    "`/search` <关键词> — 搜索知识库\n"
                    "`/practice` <题型> — 练习特定题型"
                )}
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": "**⚡ 更多工具**"}
            },
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "`/kickoff` 开启求职冲刺 | `/progress` 查看进度\n"
                    "`/ready` 面试就绪检查 | `/assess` 综合评估\n"
                    "`/intel` <公司> 竞争情报 | `/trace` 投递追踪\n"
                    "`/angle` <项目> 差异化角度 | `/meta` 面试策略\n"
                    "`/github_proj` <关键词> 推荐开源项目\n"
                    "`/profile` 个人画像 | `/review` 简历审查\n"
                    "`/model` 切换模型 | `/stats` 使用统计\n"
                    "`/changelog` 更新日志 | `/help` 本面板"
                )}
            },
            {"tag": "hr"},
            {
                "tag": "div",
                "text": {"tag": "lark_md", "content": (
                    "💡 **不用命令也行** — 直接打字问问题，我会智能回答"
                )}
            },
        ]
    }


def _handle_jd(config: Config, arg: str, message_id: str) -> None:
    """处理 /jd 命令。支持纯文本 JD 或 URL 自动抓取。"""
    # Strip angle bracket wrappers and markdown link syntax
    arg = arg.strip()
    if arg.startswith("<") and arg.endswith(">"):
        arg = arg[1:-1].strip()
    if not arg:
        _reply(message_id, "请在 /jd 后面附上岗位 JD 文本或链接。\n例: /jd 大模型算法实习生...\n或: /jd https://www.zhipin.com/job_detail/xxx")
        return

    # 检测是否为 URL —— 仅当 arg 中包含有效 http(s) 链接
    url = _extract_url(arg)
    jd_text = arg
    if url and url.startswith("http") and (url == arg.strip() or len(arg) < len(url) + 50):
        # arg 主要是一个 URL，尝试抓取网页内容
        _reply(message_id, f"检测到链接，正在抓取 JD 内容...\n{url}")
        try:
            from .jd_analyzer import _request_text, _clean_html
            html = _request_text(url, timeout=20)
            if not html:
                _reply(message_id, "抓取失败：网页返回为空。请直接粘贴 JD 文本。")
                return
            # 提取正文文本（去除 HTML 标签）
            jd_text = _clean_html(html)
            if len(jd_text) < 50:
                _reply(message_id, "抓取的页面内容太短，可能需要 JS 渲染。请直接粘贴 JD 文本。")
                return
            # 截取合理长度
            if len(jd_text) > 5000:
                jd_text = jd_text[:5000]
            _reply(message_id, f"已抓取 {len(jd_text)} 字，开始分析...")
        except Exception as exc:
            logger.warning("JD URL fetch failed: %s", exc)
            _reply(message_id, f"链接抓取失败: {exc}\n请直接粘贴 JD 文本。")
            return
    else:
        _reply(message_id, "正在分析 JD，请稍候 (通常需要 30-60 秒)...")

    try:
        from .jd_analyzer import analyze_jd
        report = analyze_jd(config, jd_text=jd_text, sync_to_feishu=True)
        # report 是完整 Markdown, 截取摘要发送
        lines = report.splitlines()
        summary_lines = []
        for line in lines[:80]:
            summary_lines.append(line)
        summary = "\n".join(summary_lines)
        if len(lines) > 80:
            summary += "\n\n... (完整报告已同步至飞书文档)"
        # 提取飞书链接，确保不被截断
        feishu_links = [l for l in lines if "飞书" in l and ("feishu.cn" in l or "my.feishu" in l)]
        if feishu_links:
            summary += "\n\n" + "\n".join(feishu_links)
        _reply(message_id, summary)

        # --- 简历 vs JD 匹配度评分 ---
        try:
            match_result = _jd_resume_match(config, jd_text)
            if match_result:
                _reply(message_id, match_result)
        except Exception as me:
            logger.warning("JD match scoring failed: %s", me)

    except Exception as exc:
        logger.exception("JD analysis failed")
        _reply(message_id, f"JD 分析失败: {exc}")


def _handle_jd_rerun(config: Config, arg: str, message_id: str) -> None:
    """处理 /jd_rerun 命令 - 重新分析已存储的 JD。"""
    jd_dir = config.data_dir / "jd_files"
    if not jd_dir.exists():
        _reply(message_id, "未找到 JD 文件目录。")
        return

    jd_files = sorted(jd_dir.glob("*.txt"))
    if not jd_files:
        _reply(message_id, "没有已存储的 JD 文件。")
        return

    arg = arg.strip()
    if not arg or arg == "list":
        # 列出可用的 JD
        listing = "已存储的 JD 文件:\n\n"
        for i, f in enumerate(jd_files, 1):
            listing += f"{i}. {f.stem}\n"
        listing += "\n用法: /jd_rerun <编号> 或 /jd_rerun <关键词>"
        _reply(message_id, listing)
        return

    # 按编号或关键词匹配
    target_file = None
    if arg.isdigit():
        idx = int(arg) - 1
        if 0 <= idx < len(jd_files):
            target_file = jd_files[idx]
    if not target_file:
        # 关键词模糊匹配
        for f in jd_files:
            if arg.lower() in f.stem.lower():
                target_file = f
                break

    if not target_file:
        _reply(message_id, f"未找到匹配 '{arg}' 的 JD 文件。发 /jd_rerun list 查看列表。")
        return

    jd_text = target_file.read_text(encoding="utf-8")
    _reply(message_id, f"正在重新分析: {target_file.stem}\n(约 30-60 秒)")

    try:
        from .jd_analyzer import analyze_jd
        report = analyze_jd(config, jd_text=jd_text, sync_to_feishu=True)
        lines = report.splitlines()
        summary = "\n".join(lines[:80])
        if len(lines) > 80:
            summary += "\n\n... (完整报告已同步至飞书文档)"
        feishu_links = [l for l in lines if "飞书" in l and ("feishu.cn" in l or "my.feishu" in l)]
        if feishu_links:
            summary += "\n\n" + "\n".join(feishu_links)
        _reply(message_id, summary)
    except Exception as exc:
        logger.exception("JD rerun failed")
        _reply(message_id, f"JD 重新分析失败: {exc}")


AVAILABLE_MODELS = [
    "deepseek-chat", "deepseek-reasoner", "deepseek-v3.2",
    "glm", "glm-5.1", "minimax", "minimax-m2.7", "qwen", "qwen3.5-27b",
]


def _handle_model(config: Config, arg: str, message_id: str) -> None:
    """处理 /model 命令 – 查看或切换 LLM 模型。"""
    current = os.environ.get("LLM_MODEL", config.llm_model)
    backup_model = os.environ.get("LLM_BACKUP_MODEL", config.llm_backup_model)

    if not arg:
        # 显示当前模型和可选列表
        models_list = "\n".join(f"  {'→ ' if m == current else '  '}{m}" for m in AVAILABLE_MODELS)
        text = (
            f"🤖 当前模型: {current}\n"
            f"🔄 备用模型: {backup_model}\n\n"
            f"可选模型 (SJTU API):\n{models_list}\n\n"
            f"切换: /model <模型名>\n"
            f"例: /model deepseek-reasoner"
        )
        _reply(message_id, text)
        return

    new_model = arg.strip()
    if new_model not in AVAILABLE_MODELS:
        _reply(message_id, f"❌ 未知模型: {new_model}\n\n可选: {', '.join(AVAILABLE_MODELS)}")
        return

    # 切换：更新环境变量 + 持久化到 .env
    os.environ["LLM_MODEL"] = new_model
    try:
        from .jd_analyzer import _persist_env_value
        _persist_env_value(config.root / ".env", "LLM_MODEL", new_model)
    except Exception:
        pass
    _reply(message_id, f"✅ 模型已切换: {current} → {new_model}\n\n后续对话和分析将使用 {new_model}")


def _handle_resume(config: Config, arg: str, message_id: str) -> None:
    """处理 /resume 命令 – 根据JD生成定制化简历。"""
    if not arg.strip():
        _reply(message_id, "请在 /resume 后面附上岗位 JD 文本。\n例: /resume 大模型算法工程师...")
        return

    _reply(message_id, "📝 正在根据JD生成定制简历项目描述，请稍候 (通常需要 30-60 秒)...")

    try:
        from .jd_analyzer import generate_tailored_resume, sync_resume_to_feishu, _guess_role_title
        result = generate_tailored_resume(config, jd_text=arg)
        # 同步到飞书 per-JD 子文件夹
        role_title = _guess_role_title(arg)
        feishu_url = ""
        try:
            feishu_result = sync_resume_to_feishu(config, role_title, result)
            feishu_url = feishu_result.get("url", "")
        except Exception as exc2:
            logger.warning("Resume feishu sync failed: %s", exc2)
        lines = result.splitlines()
        summary = "\n".join(lines[:100])
        if len(lines) > 100:
            summary += "\n\n... (内容较长，已截断)"
        if feishu_url:
            summary += f"\n\n📄 飞书文档: {feishu_url}"
        _reply(message_id, summary)
    except Exception as exc:
        logger.exception("Resume generation failed")
        _reply(message_id, f"❌ 简历生成失败: {exc}")


def _handle_doc(config: Config, arg: str, message_id: str) -> None:
    """处理 /doc 命令 – 为GitHub项目生成深度总手册文档。"""
    url = arg.strip()
    if not url:
        _reply(message_id, "请在 /doc 后面附上 GitHub 项目 URL。\n例: /doc https://github.com/user/repo")
        return

    _reply(message_id, "📖 正在为项目生成深度总手册，请稍候 (通常需要 60-90 秒)...")

    try:
        from .project_doc import generate_project_doc
        result = generate_project_doc(config, url)
        lines = result.splitlines()
        summary = "\n".join(lines[:120])
        if len(lines) > 120:
            summary += "\n\n... (完整文档较长，已截断。完整版请查看飞书)"
        _reply(message_id, summary)
    except Exception as exc:
        logger.exception("Doc generation failed")
        _reply(message_id, f"❌ 文档生成失败: {exc}")


def _extract_url(text: str) -> str:
    """从飞书消息文本中提取纯 URL（支持 Markdown 链接格式）。"""
    text = text.strip().strip("<>")
    # 飞书 Markdown 链接: [title](url)
    md_match = re.search(r'\[.*?\]\((https?://[^\s)]+)\)', text)
    if md_match:
        return md_match.group(1)
    # 纯 URL
    url_match = re.search(r'(https?://[^\s<>]+)', text)
    if url_match:
        return url_match.group(1)
    return ""


def _extract_all_urls(text: str) -> list[str]:
    """从文本中提取所有 URL（去重，保持顺序）。"""
    text = text.strip()
    urls: list[str] = []
    seen: set[str] = set()
    # Markdown 链接
    for m in re.finditer(r'\[.*?\]\((https?://[^\s)]+)\)', text):
        u = m.group(1)
        if u not in seen:
            urls.append(u)
            seen.add(u)
    # 纯 URL
    for m in re.finditer(r'(https?://[^\s<>)\]]+)', text):
        u = m.group(1)
        if u not in seen:
            urls.append(u)
            seen.add(u)
    return urls


def _choose_summary_prompt(title: str, tags: list[str], content: str) -> str:
    """根据内容类型选择不同的 AI 总结 prompt 模板。"""
    text_lower = (title + " " + " ".join(tags) + " " + content[:500]).lower()

    # 项目/工程类：GitHub、架构设计、系统设计
    if any(kw in text_lower for kw in ["github", "架构", "系统设计", "项目", "工程", "框架", "源码"]):
        return (
            "你是一个技术面试准备助手。这是一篇项目/工程类内容，请按以下结构总结：\n"
            "1. **项目概述**：一句话说明这个项目/系统做什么\n"
            "2. **核心技术点**：列出3-5个关键技术选型或设计决策\n"
            "3. **面试可讲的亮点**：哪些点能体现你的技术深度\n"
            "4. **可能的追问**：面试官看到这个项目会追问什么\n"
            "总结不超过500字。\n\n"
        )

    # 面经/经验分享类
    if any(kw in text_lower for kw in ["面经", "面试", "offer", "笔试", "秋招", "春招", "实习"]):
        return (
            "你是一个面试准备助手。这是一篇面经/经验分享，请按以下结构总结：\n"
            "1. **公司/岗位**：哪家公司什么岗位\n"
            "2. **高频考点**：提到了哪些技术问题\n"
            "3. **难点/坑**：有什么值得注意的地方\n"
            "4. **备考建议**：作者给出的建议或我可以学到的\n"
            "总结不超过500字。\n\n"
        )

    # 算法/八股类
    if any(kw in text_lower for kw in ["算法", "leetcode", "数据结构", "动态规划", "排序",
                                         "八股", "原理", "底层", "机制"]):
        return (
            "你是一个面试准备助手。这是一篇算法/知识点类内容，请按以下结构总结：\n"
            "1. **核心概念**：一句话解释这个知识点\n"
            "2. **关键原理**：用简洁的bullet point列出\n"
            "3. **常见变体/追问**：面试中可能怎么问\n"
            "4. **口述要点**：面试时该怎么用30秒讲清楚\n"
            "总结不超过500字。\n\n"
        )

    # 默认：通用技术内容
    return (
        "你是一个面试准备助手。请将以下内容总结为面试可用的要点：\n"
        "1. 提取核心知识点（用bullet point）\n"
        "2. 标注可能的面试考点\n"
        "3. 给出一个30秒口述版本\n"
        "总结不超过500字。\n\n"
    )


def _handle_link(config: Config, arg: str, message_id: str) -> None:
    """处理 /link 命令。"""
    url = _extract_url(arg)
    if not url:
        _reply(message_id, "请在 /link 后面附上链接 URL。\n例: /link https://zhuanlan.zhihu.com/p/xxx")
        return

    _reply(message_id, f"⏳ 正在解析链接: {url}")

    try:
        from .link_import import import_url_as_post
        from .db import InterviewDB
        from .extract import extract_questions

        post = import_url_as_post(config, url)

        # 防止空内容创建无意义文档
        if not post.content and not post.ocr_text and not post.image_urls:
            _reply(message_id, f"⚠️ 链接内容为空，可能需要登录才能查看。\nURL: {url}")
            return

        db = InterviewDB(config.db_path)
        db.upsert_post(post)

        # 尝试生成 QA
        qa_info = ""
        try:
            questions = extract_questions(
                post.content_hash, post.source_url, post.title, post.content, post.tags
            )
            for q in questions:
                db.upsert_question(q)
            qa_info = f"\n生成了 {len(questions)} 条 QA。"
        except Exception:
            pass

        # --- 阶段 1: AI 总结 ---
        ai_summary = ""
        full_text = (post.content + "\n" + post.ocr_text).strip()
        if len(full_text) > 200:
            try:
                _reply(message_id, "🧠 正在生成 AI 总结...")
                from .llm_client import LLMClient
                summary_prompt = _choose_summary_prompt(post.title, post.tags, post.content)
                summary_prompt += f"标题: {post.title}\n\n内容:\n{full_text[:3000]}"
                client = LLMClient()
                ai_summary = client.chat(summary_prompt, max_tokens=1024)
            except Exception:
                pass

        # --- 阶段 2: 上传图片到飞书 ---
        image_tokens: list[str] = []
        if post.image_urls:
            try:
                _reply(message_id, f"🖼️ 正在上传 {len(post.image_urls)} 张图片到飞书...")
                from . import feishu_lark
                img_folder = feishu_lark.ensure_folder(
                    "链接图片", parent_token=feishu_lark._ensure_link_folder(config)
                )
                image_tokens = feishu_lark.upload_images_from_urls(
                    post.image_urls, img_folder
                )
            except Exception as exc:
                logger.warning("Image upload failed: %s", exc)

        # --- 阶段 3: 创建/更新飞书文档 ---
        feishu_url = ""
        try:
            from . import feishu_lark
            from .extract import classify_tags as _classify
            # 推断分类标签
            cat_tags = _classify(post.title + " " + " ".join(post.tags))
            category = cat_tags[0] if cat_tags else "待分类"
            category_prefix = f"[{category}] " if category != "待分类" else ""
            # 在文档顶部添加来源元信息
            meta_header = (
                f"> 原链接: {post.source_url}\n"
                f"> 平台: {post.source_platform or '未知'} | "
                f"标签: {', '.join(post.tags) or '无'} | "
                f"分类: {category or '未分类'}\n\n"
            )
            # Combine text content, images, and OCR text
            body_parts = []
            if ai_summary:
                body_parts.append(f"## AI 总结\n\n{ai_summary}\n")
            if post.content:
                body_parts.append(f"## 原文内容\n\n{post.content}")
            if image_tokens:
                # Use uploaded file_tokens (persistent)
                img_lines = ["## 原始图片\n"]
                for idx, token in enumerate(image_tokens, 1):
                    if token:
                        img_lines.append(f"![图{idx}]({token})\n")
                body_parts.append("\n".join(img_lines))
            elif post.image_urls:
                # Fallback: use CDN URLs (may expire)
                img_lines = ["## 原始图片\n"]
                for idx, img_url in enumerate(post.image_urls, 1):
                    img_lines.append(f"![图{idx}]({img_url})\n")
                body_parts.append("\n".join(img_lines))
            if post.ocr_text:
                body_parts.append(f"\n\n---\n## 图片OCR提取\n\n{post.ocr_text}")
            doc_content = meta_header + "\n".join(body_parts)
            doc_title = f"{category_prefix}{post.title or '链接解读'}"
            doc = feishu_lark.sync_link_doc(config, doc_title, doc_content, source_url=post.source_url)
            feishu_url = doc.url or f"https://my.feishu.cn/docx/{doc.file_token}"
        except Exception as exc:
            logger.warning("Link feishu sync failed: %s", exc)

        reply_text = (
            f"✅ 导入成功!\n标题: {post.title}\n标签: {', '.join(post.tags)}\n"
            f"字数: {len(post.content)}{qa_info}"
        )
        if feishu_url:
            reply_text += f"\n\n📄 飞书文档: {feishu_url}"
        _reply(message_id, reply_text)
    except Exception as exc:
        logger.exception("Link import failed")
        _reply(message_id, f"链接导入失败: {exc}")


def _handle_link_rerun(config: Config, arg: str, message_id: str) -> None:
    """处理 /link_rerun 命令 - 重新处理已导入的链接。"""
    try:
        from .db import InterviewDB
        db = InterviewDB(config.db_path)
        conn = db.conn

        # 查询最近导入的链接帖子
        posts = conn.execute(
            "SELECT source_url, title, source_platform, created_at "
            "FROM posts WHERE source_url LIKE 'http%' "
            "ORDER BY created_at DESC LIMIT 20"
        ).fetchall()

        if not posts:
            _reply(message_id, "知识库中暂无已导入的链接。")
            return

        arg = arg.strip()
        if not arg or arg == "list":
            listing = "最近导入的链接:\n\n"
            for i, (url, title, platform, created) in enumerate(posts, 1):
                listing += f"{i}. [{platform or '?'}] {title or '无标题'}\n   {url}\n"
            listing += "\n用法: /link_rerun <编号> 或 /link_rerun <关键词>"
            _reply(message_id, listing)
            return

        # 按编号或关键词匹配
        target_url = None
        target_title = None
        if arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(posts):
                target_url = posts[idx][0]
                target_title = posts[idx][1]
        if not target_url:
            for url, title, platform, _ in posts:
                if arg.lower() in (title or "").lower() or arg.lower() in (url or "").lower():
                    target_url = url
                    target_title = title
                    break

        if not target_url:
            _reply(message_id, f"未找到匹配「{arg}」的链接。发 /link_rerun list 查看列表。")
            return

        _reply(message_id, f"🔄 正在重新处理: {target_title or target_url}")
        # 复用 _handle_link 的逻辑
        _handle_link(config, target_url, message_id)
    except Exception as exc:
        logger.exception("Link rerun failed")
        _reply(message_id, f"重新处理失败: {exc}")


def _handle_search(config: Config, query: str, message_id: str) -> None:
    """处理 /search 命令 - 搜索知识库。"""
    if not query:
        _reply(message_id, "请提供搜索关键词。\n例: /search KV Cache")
        return

    try:
        from .db import InterviewDB
        db = InterviewDB(config.db_path)
        conn = db.conn

        # 搜索帖子标题和内容
        like_pattern = f"%{query}%"
        results = conn.execute(
            "SELECT title, source_url, source_platform, content "
            "FROM posts "
            "WHERE title LIKE ? OR content LIKE ? OR ocr_text LIKE ? "
            "ORDER BY created_at DESC LIMIT 10",
            (like_pattern, like_pattern, like_pattern)
        ).fetchall()

        if not results:
            _reply(message_id, f"未找到包含「{query}」的内容。")
            return

        lines = [f"🔍 搜索「{query}」找到 {len(results)} 条结果:\n"]
        for idx, (title, url, platform, content) in enumerate(results, 1):
            # 截取匹配上下文
            snippet = ""
            lower_content = (content or "").lower()
            pos = lower_content.find(query.lower())
            if pos >= 0:
                start = max(0, pos - 30)
                end = min(len(content), pos + len(query) + 50)
                snippet = f"...{content[start:end]}..."
            lines.append(
                f"{idx}. [{platform or '?'}] {title or '无标题'}\n"
                f"   {url or ''}\n"
                f"   {snippet[:100]}"
            )

        _reply(message_id, "\n".join(lines))
    except Exception as exc:
        _reply(message_id, f"搜索失败: {exc}")


def _handle_stats(config: Config, message_id: str) -> None:
    """处理 /stats 命令。"""
    try:
        from .db import InterviewDB
        db = InterviewDB(config.db_path)
        conn = db.conn
        post_count = conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0]
        q_count = conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        lc_count = conn.execute(
            "SELECT COUNT(*) FROM questions WHERE leetcode_id != ''"
        ).fetchone()[0]

        # 提取单独标签统计 (从 JSON 数组中拆分)
        tag_counter: dict[str, int] = {}
        for row in conn.execute("SELECT tags_json FROM posts WHERE tags_json IS NOT NULL"):
            try:
                tags = json.loads(row[0]) if row[0] else []
                for tag in tags:
                    # 跳过平台标识类标签
                    if tag in ("MediaCrawler", "小红书", "知乎", "article", "answer", "video", "面经"):
                        continue
                    tag_counter[tag] = tag_counter.get(tag, 0) + 1
            except (json.JSONDecodeError, TypeError):
                pass

        top_tags = sorted(tag_counter.items(), key=lambda x: -x[1])[:10]
        tag_summary = "\n".join(f"  {tag}: {cnt}篇" for tag, cnt in top_tags)

        # 来源统计
        src_rows = conn.execute(
            "SELECT source_platform, COUNT(*) FROM posts GROUP BY source_platform"
        ).fetchall()
        src_summary = " | ".join(f"{r[0]}: {r[1]}" for r in src_rows)

        text = (
            f"📊 知识库统计\n"
            f"  文章总数: {post_count}\n"
            f"  面试题数: {q_count}\n"
            f"  力扣题数: {lc_count}\n"
            f"\n📌 热门标签:\n{tag_summary}\n"
            f"\n📁 来源: {src_summary}"
        )
        _reply(message_id, text)
    except Exception as exc:
        logger.exception("Stats query failed")
        _reply(message_id, f"查询统计失败: {exc}")


def _handle_chat(config: Config, content: str, message_id: str) -> None:
    """处理普通对话 – 调用 LLM 进行智能回复。"""
    try:
        from .llm_client import LLMClient
        client = LLMClient()
        system = (
            "你是 Sylvia，一个面试准备助手。你帮助用户准备 LLM/AI 算法工程师面试。"
            "回答简洁专业，使用中文。如果用户问的不是面试相关问题也正常回答。"
            "可用命令提示：/jd 分析岗位、/link 导入链接、/wechat 拉取公众号、/stats 统计、/help 帮助。"
        )
        reply = client.chat(content, system=system, max_tokens=4096, temperature=0.7)
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("Chat failed")
        _reply(message_id, f"💬 对话失败: {exc}\n\n发送 /help 查看可用命令")


def _handle_wechat(config: Config, message_id: str) -> None:
    """处理 /wechat 命令 – 拉取微信公众号文章。"""
    _reply(message_id, "⏳ 正在从 we-mp-rss 拉取公众号文章...")
    try:
        from .wechat_import import import_wechat_articles
        stats = import_wechat_articles(config, max_pages=3)
        _reply(
            message_id,
            f"✅ 公众号文章导入完成!\n"
            f"  拉取: {stats.get('total_fetched', 0)} 篇\n"
            f"  新增: {stats.get('new_posts', 0)} 篇\n"
            f"  新问题: {stats.get('new_questions', 0)} 条",
        )
    except Exception as exc:
        logger.exception("WeChat import failed")
        _reply(message_id, f"❌ 公众号导入失败: {exc}")


def _handle_wxsearch(config: Config, keyword: str, message_id: str) -> None:
    """处理 /wxsearch 命令 – 搜索并订阅微信公众号。"""
    if not keyword:
        _reply(message_id, "用法: /wxsearch <关键词>\n例如: /wxsearch LLM面试")
        return

    _reply(message_id, f"🔍 正在搜索公众号: {keyword} ...")
    try:
        from .wechat_import import search_and_subscribe
        result = search_and_subscribe(config, keyword, max_subscribe=5)

        lines = [f"🔍 搜索「{keyword}」结果: 找到 {result['found']} 个公众号"]
        if result.get("results"):
            lines.append("\n📋 搜索结果:")
            for i, r in enumerate(result["results"][:10], 1):
                lines.append(f"  {i}. {r['name']} - {r['intro'][:40]}")
        if result.get("subscribed"):
            lines.append(f"\n✅ 新订阅: {', '.join(result['subscribed'])}")
            lines.append("文章将在后台自动拉取，稍后用 /wechat 导入知识库")
        if result.get("skipped"):
            lines.append(f"\n⏭️ 已订阅(跳过): {', '.join(result['skipped'])}")
        if not result.get("subscribed") and not result.get("skipped"):
            lines.append("\n⚠️ 没有新的公众号可订阅")

        _reply(message_id, "\n".join(lines))
    except Exception as exc:
        logger.exception("WX search failed")
        _reply(message_id, f"❌ 搜索失败: {exc}")


# ---------------------------------------------------------------------------
# /mock – 模拟面试
# ---------------------------------------------------------------------------

def _handle_mock(config: Config, arg: str, message_id: str) -> None:
    """处理 /mock 命令 – 基于 JD 的模拟面试。

    用法:
      /mock <JD文本>        – 用新 JD 开始模拟面试
      /mock <编号|关键词>   – 用已存储的 JD 开始
      /mock                 – 无参数则列出可用 JD 或提示
    """
    arg = arg.strip()

    # 如果没有参数，提示用法
    if not arg:
        jd_dir = config.data_dir / "jd_files"
        hint = "🎙️ 模拟面试用法:\n\n"
        hint += "/mock <JD文本> – 用新的JD开始模拟面试\n"
        hint += "/mock <编号|关键词> – 用已分析的JD开始\n\n"
        if jd_dir.exists():
            jd_files = sorted(jd_dir.glob("*.txt"))
            if jd_files:
                hint += "已存储的 JD:\n"
                for i, f in enumerate(jd_files, 1):
                    hint += f"  {i}. {f.stem}\n"
                hint += "\n例: /mock 1"
        _reply(message_id, hint)
        return

    # 尝试从已存储的 JD 中匹配（编号或关键词）
    jd_text = arg
    jd_dir = config.data_dir / "jd_files"
    if jd_dir.exists():
        jd_files = sorted(jd_dir.glob("*.txt"))
        if arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(jd_files):
                jd_text = jd_files[idx].read_text(encoding="utf-8")
                _reply(message_id, f"🎙️ 使用已存储JD: {jd_files[idx].stem}\n正在生成面试题目，请稍候...")
            else:
                _reply(message_id, f"编号 {arg} 超出范围 (共 {len(jd_files)} 个)")
                return
        elif len(arg) < 50:
            # 短文本视为关键词搜索
            for f in jd_files:
                if arg.lower() in f.stem.lower():
                    jd_text = f.read_text(encoding="utf-8")
                    _reply(message_id, f"🎙️ 匹配JD: {f.stem}\n正在生成面试题目，请稍候...")
                    break
            else:
                # 没匹配到，用原文当JD
                _reply(message_id, "🎙️ 正在根据输入内容生成面试题目，请稍候 (约30-60秒)...")
        else:
            _reply(message_id, "🎙️ 正在根据JD生成面试题目，请稍候 (约30-60秒)...")
    else:
        _reply(message_id, "🎙️ 正在根据JD生成面试题目，请稍候 (约30-60秒)...")

    # 获取简历用于出题参考
    from .resume import extract_resume_text
    resume_text = extract_resume_text(config.root)

    # 构建 prompt
    mock_system = """你是一位严格但公正的AI面试官。你的任务是根据JD对候选人进行模拟面试。

面试规则：
1. 一次性生成完整的面试流程（6-8道题）
2. 题目按难度递增排列：基础概念→项目经验→技术深度→系统设计→压力测试
3. 每道题标注考察维度
4. 最后给出五维评分模板和评判标准

五维评分维度：
- 技术深度 (Technical Depth): 对核心技术的理解程度
- 项目经验 (Project Experience): STAR法则表述、量化能力
- 系统设计 (System Design): 架构思维、权衡取舍
- 沟通表达 (Communication): 逻辑清晰、表述精准
- 学习潜力 (Learning Potential): 举一反三、延伸思考"""

    mock_prompt = f"""## 目标岗位 JD
{jd_text[:4000]}

## 候选人简历概要
{resume_text[:3000] if resume_text else '(未提供简历，请基于JD出通用面试题)'}

## 任务
请生成一套完整的模拟面试题组，包含：

### 第一部分：面试题目 (6-8道)
每道题格式：
**Q{n}. [考察维度] 题目内容**
- 追问方向：(如果候选人答对了，继续深挖的方向)
- 参考要点：(不超过3个关键点)

题目分布：
- 2道基础知识（考察JD必备技能）
- 2道项目经验（基于简历挖掘+JD匹配）
- 1-2道技术深度（底层原理/源码理解）
- 1道系统设计/开放题
- 1道压力题/假设题（考察应变）

### 第二部分：评分卡模板
对每个维度给出：
- 5分标准（优秀是什么样）
- 3分标准（及格是什么样）
- 1分标准（不达标是什么样）

### 第三部分：面试建议
基于JD和简历，给候选人3条面试准备建议。"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        reply = client.chat(mock_prompt, system=mock_system, max_tokens=8192, temperature=0.7)
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("Mock interview generation failed")
        _reply(message_id, f"❌ 模拟面试生成失败: {exc}")


# ---------------------------------------------------------------------------
# /mock_start – 多轮交互式模拟面试
# ---------------------------------------------------------------------------

def _handle_mock_start(config: Config, sender_id: str, arg: str, message_id: str) -> None:
    """处理 /mock_start 命令 – 开始交互式多轮模拟面试。"""
    if not sender_id:
        _reply(message_id, "⚠️ 无法识别用户身份，多轮mock需要sender_id。请用 /mock 获取静态版。")
        return

    arg = arg.strip()
    if not arg:
        jd_dir = config.data_dir / "jd_files"
        hint = "🎙️ 交互式模拟面试:\n\n"
        hint += "/mock_start <JD文本|编号> – 开始逐题追问\n"
        hint += "/mock_end – 结束面试并获取评分\n\n"
        hint += "开始后直接发消息回答，AI会追问。\n"
        if jd_dir.exists():
            jd_files = sorted(jd_dir.glob("*.txt"))
            if jd_files:
                hint += "\n已存储的JD:\n"
                for i, f in enumerate(jd_files, 1):
                    hint += f"  {i}. {f.stem}\n"
        _reply(message_id, hint)
        return

    # 解析JD
    jd_text = _resolve_jd_arg(config, arg)

    # 检查是否已有活跃会话
    sm = _get_state_manager(config)
    existing = sm.get_mock_session(sender_id)
    if existing:
        _reply(message_id, "⚠️ 你已经在面试中了！发 /mock_end 结束当前面试。")
        return

    _reply(message_id, "🎙️ 正在生成面试题目，准备开始...")

    # 用LLM生成6道题
    from .resume import extract_resume_text
    resume_text = extract_resume_text(config.root)

    gen_prompt = f"""根据以下JD和简历，生成6道面试题。
每道题单独一行，格式: [考察维度] 题目内容
难度递增：2道基础+2道项目+1道深度+1道设计/开放题。
只输出题目，不要输出其他内容。

JD:
{jd_text[:3000]}

简历:
{resume_text[:2000] if resume_text else '(未提供)'}"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        raw_questions = client.chat(gen_prompt, system="你是面试出题专家。只输出题目列表，每行一题。",
                                    max_tokens=1024, temperature=0.7)
        questions = [q.strip() for q in raw_questions.strip().splitlines() if q.strip()]
        if len(questions) < 3:
            _reply(message_id, "❌ 题目生成失败，请重试。")
            return

        # 启动会话
        session = sm.start_mock_session(sender_id, jd_text, questions)

        intro = "🎙️ **模拟面试开始！**\n\n"
        intro += f"共 {len(questions)} 道题，逐题追问。回答完我会评分并问下一题。\n"
        intro += "发 /mock_end 随时结束并获取总评。\n\n"
        intro += "━━━━━━━━━━━━━━━━━━\n\n"
        intro += f"**Q1.** {questions[0]}\n\n"
        intro += "_请直接发消息回答：_"
        _reply(message_id, intro)

    except Exception as exc:
        logger.exception("Mock start failed")
        _reply(message_id, f"❌ 面试启动失败: {exc}")


def _handle_mock_answer(config: Config, sender_id: str, answer: str, message_id: str) -> None:
    """处理多轮mock中用户的回答。"""
    sm = _get_state_manager(config)
    session = sm.get_mock_session(sender_id)
    if not session:
        return

    # 记录回答
    session.answers.append(answer)
    current_q_idx = session.current_q
    current_question = session.questions[current_q_idx]

    # LLM 评价这个回答
    from .llm_client import LLMClient
    client = LLMClient()

    eval_prompt = f"""面试题: {current_question}
候选人回答: {answer}

请给出:
1. 简短评价(2-3句，指出亮点和不足)
2. 评分(1-5分)
3. 如果有追问，给出一个追问(可选)

格式:
评价: ...
评分: X/5
追问: ...(没有则写"无")"""

    try:
        eval_result = client.chat(eval_prompt,
                                  system="你是面试官。对回答给出简洁评价和评分。",
                                  max_tokens=512, temperature=0.5)
        session.scores.append({"q": current_question, "a": answer, "eval": eval_result})
    except Exception:
        session.scores.append({"q": current_question, "a": answer, "eval": "评价生成失败"})
        eval_result = "（评价生成中出错）"

    # 进入下一题
    session.current_q += 1

    if session.current_q >= len(session.questions):
        # 最后一题答完，自动结束
        _handle_mock_end(config, sender_id, message_id)
    else:
        next_q = session.questions[session.current_q]
        reply_text = f"📝 **Q{current_q_idx + 1} 评价:**\n{eval_result}\n\n"
        reply_text += "━━━━━━━━━━━━━━━━━━\n\n"
        reply_text += f"**Q{session.current_q + 1}.** {next_q}\n\n"
        reply_text += "_请回答：_"
        _reply(message_id, reply_text)


def _handle_mock_end(config: Config, sender_id: str, message_id: str) -> None:
    """处理 /mock_end 命令 – 结束多轮mock并给出总评。"""
    sm = _get_state_manager(config)
    session = sm.get_mock_session(sender_id)

    if not session:
        _reply(message_id, "当前没有进行中的模拟面试。用 /mock_start 开始。")
        return

    # 结束会话
    sm.end_mock_session(sender_id)

    if not session.scores:
        _reply(message_id, "面试结束，但没有记录到回答。")
        return

    # 生成总评
    scores_text = ""
    for i, s in enumerate(session.scores, 1):
        scores_text += f"Q{i}: {s['q']}\nA: {s['a'][:200]}\nEval: {s['eval']}\n\n"

    from .llm_client import LLMClient
    client = LLMClient()

    summary_prompt = f"""以下是一次模拟面试的逐题记录：

{scores_text}

请生成面试总评报告：

### 五维评分
| 维度 | 得分(1-5) | 说明 |
|------|-----------|------|
| 技术深度 | | |
| 项目经验 | | |
| 系统设计 | | |
| 沟通表达 | | |
| 学习潜力 | | |

### 总体评价
- 最强的维度和表现
- 最需要提升的方面
- 综合面试通过概率

### 3条改进建议
具体可操作的练习建议。"""

    try:
        summary = client.chat(summary_prompt,
                              system="你是面试评委。根据逐题记录给出客观总评。",
                              max_tokens=2048, temperature=0.5)

        # 保存到历史
        jd_summary = session.jd_text[:100]
        sm.save_mock_result(sender_id, jd_summary, json.dumps(session.scores, ensure_ascii=False), summary)

        final = "🎙️ **模拟面试结束！**\n\n"
        final += f"共回答 {len(session.scores)}/{len(session.questions)} 题\n\n"
        final += summary
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, final + model_info)
    except Exception as exc:
        logger.exception("Mock summary failed")
        _reply(message_id, f"面试结束，但总评生成失败: {exc}")


# ---------------------------------------------------------------------------
# /pitch – 项目讲稿生成
# ---------------------------------------------------------------------------

def _handle_pitch(config: Config, arg: str, message_id: str) -> None:
    """处理 /pitch 命令 – 生成项目讲稿（30s/1min/3min版本+追问预测）。

    用法:
      /pitch <项目描述文本>   – 根据项目描述生成讲稿
      /pitch                  – 无参数则用简历项目生成
    """
    arg = arg.strip()

    if not arg:
        # 无参数，尝试用简历生成
        from .resume import extract_resume_text
        resume_text = extract_resume_text(config.root)
        if not resume_text:
            _reply(message_id, "📖 项目讲稿用法:\n\n"
                   "/pitch <项目描述> – 为特定项目生成30s/1min/3min讲稿\n\n"
                   "例: /pitch 基于RAG的智能面试助手系统，支持多源知识采集...")
            return
        arg = resume_text[:4000]
        _reply(message_id, "📖 未指定项目，使用简历全部项目生成讲稿，请稍候 (约30-60秒)...")
    else:
        _reply(message_id, "📖 正在生成项目讲稿，请稍候 (约30-60秒)...")

    pitch_system = """你是一位面试表达教练，专门帮助技术候选人准备项目讲述。
你的风格：口语化但专业、有节奏感、突出"我做了什么"而不是"项目是什么"。
关键原则：
- 第一人称叙述，突出个人贡献
- 不要堆砌技术名词，用"一句话说清技术选型理由"
- 数字和结果前置（先说结果再说方法）
- 每个版本要有明确的"Hook→核心贡献→亮点数字→技术选型理由"结构"""

    pitch_prompt = f"""## 项目素材
{arg[:5000]}

## 任务
为以下项目素材生成三个版本的口头讲稿，以及面试官最可能的追问。

### 输出格式

#### 🎯 30秒电梯版 (Elevator Pitch)
- 适用场景：自我介绍中快速带过项目
- 要求：3-4句话，Hook+核心贡献+亮点数字
- 格式：直接给出可以朗读的文本

#### 📝 1分钟标准版
- 适用场景："介绍一下你最有代表性的项目"
- 要求：背景1句+我做了什么3-4句+结果2句
- 格式：直接给出可以朗读的文本，标注重音词（用**加粗**）

#### 📚 3分钟深度版
- 适用场景："详细说说这个项目的技术细节"
- 要求：完整STAR+技术选型理由+难点和解法+数据对比
- 格式：分段落，每段2-3句，标注"停顿点"和"可展开点"

#### ❓ 追问预测 (Top 5)
列出面试官最可能的5个追问，每个追问给出：
1. 追问问题
2. 为什么面试官会问（考察意图）
3. 回答框架（3-5个要点）

#### 💡 讲述技巧
- 3个表达优化建议
- 可能的"坑"和应对"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        reply = client.chat(pitch_prompt, system=pitch_system, max_tokens=8192, temperature=0.7)
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("Pitch generation failed")
        _reply(message_id, f"❌ 讲稿生成失败: {exc}")


# ---------------------------------------------------------------------------
# /pitch_en – 英文版项目讲稿
# ---------------------------------------------------------------------------

def _handle_pitch_en(config: Config, arg: str, message_id: str) -> None:
    """处理 /pitch_en 命令 – 生成英文版项目讲稿。"""
    arg = arg.strip()

    if not arg:
        from .resume import extract_resume_text
        resume_text = extract_resume_text(config.root)
        if not resume_text:
            _reply(message_id, "📖 English pitch usage:\n\n"
                   "/pitch_en <project description> – Generate English pitch scripts\n\n"
                   "Example: /pitch_en RAG-based interview assistant with multi-source knowledge...")
            return
        arg = resume_text[:4000]
        _reply(message_id, "📖 Generating English pitch from resume, please wait (30-60s)...")
    else:
        _reply(message_id, "📖 Generating English pitch, please wait (30-60s)...")

    pitch_system = """You are an expert interview pitch coach specializing in tech roles.
Your style: conversational yet professional, rhythmic, emphasizing "what I did" not "what the project is".
Key principles:
- First-person narrative, highlight personal contribution
- Lead with numbers and results (result first, method second)
- Each version follows "Hook → Core Contribution → Key Metrics → Tech Rationale" structure
- Natural spoken English, not written English"""

    pitch_prompt = f"""## Project Material
{arg[:5000]}

## Task
Generate three versions of an English oral pitch script, plus predicted follow-up questions.

### Output Format

#### 🎯 30-Second Elevator Pitch
- Scenario: Quick project mention during self-introduction
- Requirements: 3-4 sentences, Hook + Core contribution + Key metric
- Format: Ready-to-speak text

#### 📝 1-Minute Standard Pitch
- Scenario: "Tell me about your most representative project"
- Requirements: Background (1 sentence) + What I did (3-4 sentences) + Results (2 sentences)
- Format: Ready-to-speak text, **bold** emphasis words

#### 📚 3-Minute Deep Dive
- Scenario: "Walk me through the technical details"
- Requirements: Full STAR + Tech choices rationale + Challenges & solutions + Data comparison
- Format: Paragraphs, mark "pause points" and "expandable points"

#### ❓ Predicted Follow-ups (Top 5)
For each:
1. The question
2. Why interviewers ask this (intent)
3. Answer framework (3-5 key points)

#### 💡 Delivery Tips
- 3 expression optimization suggestions
- Common pitfalls and how to avoid them"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        reply = client.chat(pitch_prompt, system=pitch_system, max_tokens=8192, temperature=0.7)
        model_info = f"\n\n---\n_Model: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("English pitch generation failed")
        _reply(message_id, f"❌ English pitch failed: {exc}")


# ---------------------------------------------------------------------------
# JD匹配度评分 (集成到 /jd)
# ---------------------------------------------------------------------------

def _jd_resume_match(config: Config, jd_text: str) -> str:
    """分析简历与JD的匹配度，返回评分结果。无简历则返回空字符串。"""
    from .resume import extract_resume_text
    resume_text = extract_resume_text(config.root)
    if not resume_text:
        return ""

    from .llm_client import LLMClient
    client = LLMClient()

    prompt = f"""## 任务
对比候选人简历和目标JD，给出匹配度评分和差距分析。

## 目标岗位 JD
{jd_text[:3000]}

## 候选人简历
{resume_text[:3000]}

## 输出格式（严格遵守）

📊 **简历 vs JD 匹配度**: X/10

✅ **匹配的点** (列出3-5个):
- [技能/经验] — 简历中的对应证据

❌ **缺失的点** (列出2-4个):
- [JD要求] — 当前差距 — 建议怎么补

🎯 **总体建议**: 一句话总结，是否值得投，需要重点准备什么"""

    result = client.chat(prompt, system="你是一位精准的简历-JD匹配分析师。评分客观严格，不虚高。",
                         max_tokens=2048, temperature=0.3)
    return f"📊 简历匹配度分析:\n\n{result}"


# ---------------------------------------------------------------------------
# /debrief – 面后复盘
# ---------------------------------------------------------------------------

def _handle_debrief(config: Config, arg: str, message_id: str) -> None:
    """处理 /debrief 命令 – 面试后复盘诊断。"""
    if not arg.strip():
        _reply(message_id, "📋 面后复盘用法:\n\n"
               "/debrief <面试回顾文本>\n\n"
               "格式建议:\n"
               "- 公司/岗位: xxx\n"
               "- 问题1: xxx  我的回答: xxx\n"
               "- 问题2: xxx  我的回答: xxx\n"
               "- 整体感觉: xxx\n\n"
               "也可以直接粘贴面试中被问到的问题和你的回答概要。")
        return

    _reply(message_id, "🔍 正在分析面试表现，请稍候 (约30-60秒)...")

    # 获取简历做对照
    from .resume import extract_resume_text
    resume_text = extract_resume_text(config.root)

    debrief_system = """你是一位严格但有建设性的面试教练。你的任务是分析面试表现，诊断问题根因，给出具体改进建议。

评分维度（五维各1-5分）：
- 内容深度 (Substance): 技术理解、细节丰富度
- 结构清晰 (Structure): 逻辑框架、STAR法则使用
- 问题相关性 (Relevance): 是否切题、是否围绕核心
- 可信度 (Credibility): 数据支撑、经验佐证
- 差异化 (Differentiation): 只有你能给出的独特视角

根因分类（12种，选最匹配的1-3个）：
1. 技术深度不够 – 只会用不会解释原理
2. 缺乏具体案例 – 泛泛而谈没有STAR
3. 表达逻辑混乱 – 想到哪说哪
4. 偏离问题核心 – 答非所问
5. 过度紧张 – 思路断裂/语速过快
6. 准备盲区 – 完全没准备到的知识点
7. 经验匹配弱 – 简历和JD方向不够贴合
8. 量化缺失 – 说了做什么没说效果
9. 系统设计薄弱 – 无法描述整体架构
10. 沟通能力不足 – 不能把复杂问题简单化
11. 学习深度不够 – 只会用工具不理解trade-off
12. 自信心不足 – 该果断时犹豫"""

    debrief_prompt = f"""## 面试回顾
{arg[:5000]}

## 候选人简历参考
{resume_text[:2000] if resume_text else '(未提供)'}

## 任务
请对这次面试进行全面复盘，输出：

### 1. 逐题评价
每道被问到的问题：
- 原题概述
- 回答评价（优点+不足）
- 建议的更好回答方向（1-2句）

### 2. 五维评分卡
| 维度 | 得分(1-5) | 证据 |
逐维打分并给出判断依据。

### 3. 根因诊断
从12种根因中选出最核心的1-3个：
- 根因名称
- 表现在哪些题目上
- 改进方法（具体到可操作的练习）

### 4. 下次面试行动清单
给出3-5条具体的改进行动，每条：
- 做什么
- 怎么练
- 预期效果

### 5. 推荐复习内容
基于这次面试暴露的弱点，推荐2-3个需要复习的知识点或可以搜索的关键词。"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        reply = client.chat(debrief_prompt, system=debrief_system, max_tokens=8192, temperature=0.5)
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("Debrief failed")
        _reply(message_id, f"❌ 面后复盘失败: {exc}")


# ---------------------------------------------------------------------------
# /concerns – 面试官顾虑预判
# ---------------------------------------------------------------------------

def _handle_concerns(config: Config, arg: str, message_id: str) -> None:
    """处理 /concerns 命令 – 预判面试官看到你简历会担心什么。"""
    arg = arg.strip()

    # 获取JD（可以是编号、关键词或新文本）
    jd_text = ""
    if arg:
        jd_text = _resolve_jd_arg(config, arg)

    from .resume import extract_resume_text
    resume_text = extract_resume_text(config.root)

    if not resume_text and not jd_text:
        _reply(message_id, "⚠️ /concerns 需要至少提供JD或简历之一。\n\n"
               "用法:\n"
               "/concerns – 基于简历分析通用顾虑\n"
               "/concerns <JD文本|编号> – 针对特定岗位的顾虑分析")
        return

    _reply(message_id, "🔍 正在从面试官视角分析顾虑点，请稍候...")

    concerns_system = """你是一位经验丰富的面试官和招聘经理。你的任务是：
站在面试官的角度，指出看到这份简历时会产生的担忧、疑问和红旗信号，
并为候选人提供具体的反制策略——怎么在面试中主动化解这些顾虑。

分析要诚实但有建设性。不要回避痛点，但要给出可操作的解决方案。"""

    concerns_prompt = f"""## 候选人简历
{resume_text[:3000] if resume_text else '(未提供简历)'}

## 目标岗位JD
{jd_text[:2000] if jd_text else '(未指定，请做通用分析)'}

## 任务
从面试官/招聘经理的视角，分析这位候选人：

### 🚩 红旗信号 (Red Flags)
面试官看到简历/背景会立刻注意到的问题：
每个红旗：
- 问题描述
- 面试官的内心OS
- 可能会怎么追问

### ⚠️ 隐性顾虑 (Hidden Concerns)
不会直接问但会影响评估的因素：
- 顾虑内容
- 为什么面试官会有这个顾虑
- 怎么通过行为展现来化解

### 🛡️ 反制策略 (Counter-Moves)
对每个顾虑，给出：
- 主动提及的时机（在哪个环节主动说）
- 话术框架（怎么说）
- 佐证素材（用什么证据消除顾虑）

### 💪 隐藏优势 (Hidden Strengths)
简历中可能被低估的亮点，面试时可以主动强调：
- 亮点
- 怎么讲才能让面试官印象深刻"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        reply = client.chat(concerns_prompt, system=concerns_system, max_tokens=6144, temperature=0.6)
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("Concerns analysis failed")
        _reply(message_id, f"❌ 顾虑分析失败: {exc}")


# ---------------------------------------------------------------------------
# /questions – 面试时该问面试官的问题
# ---------------------------------------------------------------------------

def _handle_questions(config: Config, arg: str, message_id: str) -> None:
    """处理 /questions 命令 – 生成面试时该问面试官的策略性问题。"""
    arg = arg.strip()
    jd_text = ""
    if arg:
        jd_text = _resolve_jd_arg(config, arg)

    if not jd_text:
        _reply(message_id, "❓ 面试提问建议用法:\n\n"
               "/questions <JD文本|编号> – 基于JD生成你该问面试官的问题\n\n"
               "例: /questions 1  (使用第1个已存储的JD)")
        return

    _reply(message_id, "❓ 正在生成面试提问建议，请稍候...")

    questions_system = """你是面试策略教练。你帮助候选人在面试结尾的"你有什么问题要问我吗"环节，
提出有策略性的问题——不是随便问问，而是能达到以下目的的问题：
1. 展示你对这个岗位/公司的深度思考
2. 间接展示你的能力（通过问题本身的专业度）
3. 获取你需要的信息来评估这个机会
4. 建立rapport，让面试官记住你

避免的问题类型：
- 官网能查到的（"你们公司做什么的？"）
- 太关注福利的（"加班多吗？""有下午茶吗？"）
- 暴露不自信的（"你觉得我够格吗？"）
- 太泛的（"团队文化怎么样？"）"""

    questions_prompt = f"""## 目标岗位JD
{jd_text[:3000]}

## 任务
为候选人生成 5 个策略性面试提问，分适用场景。

### 输出格式

对每个问题：

**Q{n}. [问题文本]**
- 🎯 策略意图: (这个问题达到什么目的)
- 👤 适合问谁: (HR/技术面试官/部门主管/VP)
- 📝 追问准备: (面试官可能怎么回答，你怎么接话)
- ⚡ 你通过这个问题展示了: (什么能力/特质)

### 分布建议
- 1个关于团队/技术挑战的（展示你的技术深度）
- 1个关于成长路径的（展示你的长期thinking）
- 1个关于业务方向的（展示你对公司的研究）
- 1个关于协作模式的（展示你的teamwork意识）
- 1个让面试官谈自己经历的（建立个人connection）

### 附：应急问题库
如果前面的问题都在面试过程中被覆盖了，备3个万能后备问题。"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        reply = client.chat(questions_prompt, system=questions_system, max_tokens=4096, temperature=0.7)
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("Questions generation failed")
        _reply(message_id, f"❌ 提问建议生成失败: {exc}")


# ---------------------------------------------------------------------------
# /hype – 面试前心态调整
# ---------------------------------------------------------------------------

def _handle_hype(config: Config, arg: str, message_id: str) -> None:
    """处理 /hype 命令 – 面试前1小时的信心建设。"""
    arg = arg.strip()

    # 获取简历和JD信息做个性化
    from .resume import extract_resume_text
    resume_text = extract_resume_text(config.root)

    jd_text = ""
    if arg:
        jd_text = _resolve_jd_arg(config, arg)

    _reply(message_id, "🔥 正在为你准备面试前 boost...")

    hype_system = """你是一位温暖但有力的面试心态教练。
你的任务是在面试前帮候选人建立信心、回顾准备、进入状态。

风格：
- 像朋友+教练的结合体
- 直接有力，不啰嗦
- 引用具体的准备内容让候选人感到"我是有准备的"
- 最后以一句有力的encouragement结尾

不要：
- 说空话套话（"你一定行的！"）
- 过度乐观忽视现实
- 列太长的清单增加焦虑"""

    hype_prompt = f"""## 候选人信息
简历概要: {resume_text[:1500] if resume_text else '(未知)'}
目标岗位: {jd_text[:1000] if jd_text else '(未指定具体岗位)'}

## 任务
生成面试前1小时的心态调整内容：

### 🔥 信心回顾 (30秒读完)
- 你已经做了哪些准备（基于简历/JD推断）
- 你的2-3个核心竞争力（具体的，不是泛泛的"学习能力强"）

### 🧘 状态调整 (1分钟做完)
- 一个简单的 3-3-3 呼吸练习
- 一句自我暗示（不是鸡汤，是具体的"我能做到X因为Y"）

### 📋 快速回顾清单 (2分钟过一遍)
- 开场自我介绍的第一句话（写出来）
- 最强项目的一句话hook
- 如果被问到弱点，你的回答框架

### ⚡ 面试状态Tips
- 3个实用的面试中小技巧（不是泛泛建议）

### 💪 最后一击
一段有力的、个性化的encouragement（基于候选人的实际优势，不超过3句话）"""

    try:
        from .llm_client import LLMClient
        client = LLMClient()
        reply = client.chat(hype_prompt, system=hype_system, max_tokens=3072, temperature=0.8)
        model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
        _reply(message_id, reply + model_info)
    except Exception as exc:
        logger.exception("Hype generation failed")
        _reply(message_id, f"❌ 心态调整生成失败: {exc}")


# ---------------------------------------------------------------------------
# 辅助函数: 解析 JD 参数（编号/关键词/原文）
# ---------------------------------------------------------------------------

def _resolve_jd_arg(config: Config, arg: str) -> str:
    """尝试将 arg 解析为 JD 文本。支持编号、关键词匹配和直接文本。"""
    arg = arg.strip()
    jd_dir = config.data_dir / "jd_files"

    if jd_dir.exists():
        jd_files = sorted(jd_dir.glob("*.txt"))
        # 编号
        if arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(jd_files):
                return jd_files[idx].read_text(encoding="utf-8")
        # 短文本视为关键词
        elif len(arg) < 50:
            for f in jd_files:
                if arg.lower() in f.stem.lower():
                    return f.read_text(encoding="utf-8")

    # 否则原文就是JD
    return arg


def _handle_daily(config: Config, message_id: str) -> None:
    """处理 /daily 命令 – 手动触发每日多平台爬取流水线。"""
    _reply(message_id, "⏳ 正在执行每日流水线 (小红书+微信+牛客→提取→同步)，可能需要几分钟...")
    try:
        from .pipeline import crawl, sync_feishu
        from .db import InterviewDB

        steps: list[str] = []

        # Step 1: 小红书爬取
        try:
            stats = crawl(config, provider="edge", limit=20)
            steps.append(f"小红书: 新增{stats.get('new_posts', 0)}篇, {stats.get('new_questions', 0)}题")
        except Exception as e:
            steps.append(f"小红书: 失败({e})")

        # Step 2: 微信公众号文章拉取
        try:
            from .wechat_import import import_wechat_articles
            wx_stats = import_wechat_articles(config, max_pages=3)
            steps.append(f"微信公众号: 新增{wx_stats.get('new_posts', 0)}篇, {wx_stats.get('new_questions', 0)}题")
        except Exception as e:
            steps.append(f"微信公众号: 失败({e})")

        # Step 3: 牛客网面经
        try:
            from .nowcoder_import import import_nowcoder_interviews
            nc_keywords = config.keywords[:3]  # 取前3个关键词搜索
            nc_new = 0
            for kw in nc_keywords:
                nc_result = import_nowcoder_interviews(config, query=kw, limit=3)
                nc_new += nc_result.get("new_posts", 0)
            steps.append(f"牛客网: 新增{nc_new}篇面经")
        except Exception as e:
            steps.append(f"牛客网: 失败({e})")

        # Step 4: 飞书同步
        try:
            sync_result = sync_feishu(config)
            steps.append(f"飞书同步: {len(sync_result)}篇文档已同步")
        except Exception as e:
            steps.append(f"飞书同步: 失败({e})")

        result_text = "\n".join(f"  {s}" for s in steps)
        _reply(message_id, f"✅ 每日流水线完成!\n{result_text}")
    except Exception as exc:
        logger.exception("Daily pipeline failed")
        _reply(message_id, f"❌ 流水线执行失败: {exc}")


def _extract_text(event: dict[str, Any]) -> tuple[str, str, str, str]:
    """从事件中提取 message_type, content_text, message_id, sender_id。

    支持多种 lark-cli 输出格式:
    - 扁平: {message_type, content, message_id}
    - 嵌套: {event: {message: {message_type, content, message_id}}}
    - content 可能是纯文本或 JSON {"text": "..."} 
    """
    # 尝试嵌套格式
    msg = event
    sender_id = ""
    if "event" in event and isinstance(event["event"], dict):
        evt = event["event"]
        msg = evt.get("message") or evt
        # 提取 sender
        sender = evt.get("sender", {})
        sender_id = sender.get("sender_id", {}).get("open_id", "") or sender.get("open_id", "")
    elif "message" in event and isinstance(event["message"], dict):
        msg = event["message"]

    if not sender_id:
        sender_id = event.get("sender_id", "") or event.get("open_id", "")

    message_type = msg.get("message_type", "")
    message_id = msg.get("message_id", "")
    raw_content = (msg.get("content") or "").strip()

    # content 可能是 JSON: {"text": "/stats"}
    text = raw_content
    if raw_content.startswith("{"):
        try:
            obj = json.loads(raw_content)
            text = obj.get("text", raw_content)
        except (json.JSONDecodeError, TypeError):
            pass

    return message_type, text.strip(), message_id, sender_id


# 事件去重：防止重复消费
_seen_event_ids: set[str] = set()
_SEEN_MAX = 500


def _dispatch(config: Config, event: dict[str, Any]) -> None:
    """根据消息内容分发到对应的处理函数。"""
    # 去重
    event_id = event.get("event_id") or event.get("message_id", "")
    if event_id:
        if event_id in _seen_event_ids:
            logger.debug("Duplicate event_id=%s, skipping", event_id)
            return
        _seen_event_ids.add(event_id)
        if len(_seen_event_ids) > _SEEN_MAX:
            # 保留最近的一半
            to_remove = list(_seen_event_ids)[:_SEEN_MAX // 2]
            for eid in to_remove:
                _seen_event_ids.discard(eid)

    message_type, content, message_id, sender_id = _extract_text(event)

    if message_type not in ("text", "post"):
        logger.info("Skipping unsupported message_type=%r", message_type)
        return

    if not content or not message_id:
        logger.info("Empty content or message_id: content=%r, mid=%r", content, message_id)
        return

    logger.info("Dispatch: content=%r, message_id=%s, sender=%s", content, message_id, sender_id)

    # --- 多轮 Mock 会话拦截 ---
    # 如果用户正在 mock 会话中且不是发命令，则路由到 mock 回答处理
    if sender_id and not content.startswith("/"):
        sm = _get_state_manager(config)
        mock_session = sm.get_mock_session(sender_id)
        if mock_session:
            _handle_mock_answer(config, sender_id, content, message_id)
            return

    # 命令解析
    if content.startswith("/jd_rerun"):
        arg = content[9:].strip()
        _handle_jd_rerun(config, arg, message_id)
    elif content.startswith("/jd_batch"):
        from .bot_handlers import handle_jd_batch
        handle_jd_batch(config, content[9:].strip(), message_id, _reply)
    elif content.startswith("/jd"):
        arg = content[3:].strip()
        _handle_jd(config, arg, message_id)
    elif content.startswith("/resume_base"):
        from .bot_handlers import handle_resume_base
        handle_resume_base(config, content[12:].strip(), message_id, _reply)
    elif content.startswith("/resume"):
        arg = content[7:].strip()
        _handle_resume(config, arg, message_id)
    elif content.startswith("/mock_start"):
        arg = content[11:].strip()
        _handle_mock_start(config, sender_id, arg, message_id)
    elif content.startswith("/mock_end"):
        _handle_mock_end(config, sender_id, message_id)
    elif content.startswith("/mock_mode"):
        from .bot_handlers import handle_mock_mode
        handle_mock_mode(config, content[10:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/mock"):
        arg = content[5:].strip()
        _handle_mock(config, arg, message_id)
    elif content.startswith("/pitch_en"):
        arg = content[9:].strip()
        _handle_pitch_en(config, arg, message_id)
    elif content.startswith("/pitch"):
        arg = content[6:].strip()
        _handle_pitch(config, arg, message_id)
    elif content.startswith("/debrief"):
        arg = content[8:].strip()
        _handle_debrief(config, arg, message_id)
    elif content.startswith("/concerns"):
        arg = content[9:].strip()
        _handle_concerns(config, arg, message_id)
    elif content.startswith("/questions"):
        arg = content[10:].strip()
        _handle_questions(config, arg, message_id)
    elif content.startswith("/hype"):
        arg = content[5:].strip()
        _handle_hype(config, arg, message_id)
    elif content.startswith("/docx"):
        from .bot_handlers import handle_docx
        handle_docx(config, content[5:].strip(), message_id, _reply)
    elif content.startswith("/doc"):
        arg = content[4:].strip()
        _handle_doc(config, arg, message_id)
    elif content.startswith("/link_rerun"):
        arg = content[11:].strip()
        _handle_link_rerun(config, arg, message_id)
    elif content.startswith("/link"):
        arg = content[5:].strip()
        # 支持批量：检测多个 URL
        urls = _extract_all_urls(arg)
        if len(urls) > 1:
            _reply(message_id, f"📦 检测到 {len(urls)} 个链接，开始批量导入...")
            for i, u in enumerate(urls, 1):
                _reply(message_id, f"── 处理第 {i}/{len(urls)} 个: {u[:60]}...")
                _handle_link(config, u, message_id)
        else:
            _handle_link(config, arg, message_id)
    elif content.startswith("/wechat"):
        _handle_wechat(config, message_id)
    elif content.startswith("/wxsearch"):
        arg = content[9:].strip()
        _handle_wxsearch(config, arg, message_id)
    elif content.startswith("/model"):
        arg = content[6:].strip()
        _handle_model(config, arg, message_id)
    elif content.startswith("/stats"):
        _handle_stats(config, message_id)
    elif content.startswith("/search"):
        arg = content[7:].strip()
        _handle_search(config, arg, message_id)
    elif content.startswith("/daily"):
        _handle_daily(config, message_id)
    # --- 扩展命令 (bot_handlers.py) ---
    elif content.startswith("/salary"):
        from .bot_handlers import handle_salary
        handle_salary(config, content[7:].strip(), message_id, _reply)
    elif content.startswith("/negotiate"):
        from .bot_handlers import handle_negotiate
        handle_negotiate(config, content[10:].strip(), message_id, _reply)
    elif content.startswith("/apply"):
        from .bot_handlers import handle_apply
        handle_apply(config, content[6:].strip(), message_id, _reply)
    elif content.startswith("/present"):
        from .bot_handlers import handle_present
        handle_present(config, content[8:].strip(), message_id, _reply)
    elif content.startswith("/reflect"):
        from .bot_handlers import handle_reflect
        handle_reflect(config, content[8:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/feedback"):
        from .bot_handlers import handle_feedback
        handle_feedback(config, content[9:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/research"):
        from .bot_handlers import handle_research
        handle_research(config, content[9:].strip(), message_id, _reply)
    elif content.startswith("/prep"):
        from .bot_handlers import handle_prep
        handle_prep(config, content[5:].strip(), message_id, _reply)
    elif content.startswith("/angle"):
        from .bot_handlers import handle_angle
        handle_angle(config, content[6:].strip(), message_id, _reply)
    elif content.startswith("/directness"):
        from .bot_handlers import handle_directness
        handle_directness(config, content[11:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/meta"):
        from .bot_handlers import handle_meta
        handle_meta(config, content[5:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/analyze"):
        from .bot_handlers import handle_analyze
        handle_analyze(config, content[8:].strip(), message_id, _reply)
    elif content.startswith("/practice"):
        from .bot_handlers import handle_practice
        handle_practice(config, content[9:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/stories"):
        from .bot_handlers import handle_stories
        handle_stories(config, content[8:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/kickoff"):
        from .bot_handlers import handle_kickoff
        handle_kickoff(config, content[8:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/calibrate"):
        from .bot_handlers import handle_calibrate
        handle_calibrate(config, content[10:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/story_map"):
        from .bot_handlers import handle_story_map
        handle_story_map(config, content[10:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/intel"):
        from .bot_handlers import handle_intel
        handle_intel(config, content[6:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/github_proj"):
        from .bot_handlers import handle_github_proj
        handle_github_proj(config, content[12:].strip(), message_id, _reply)
    elif content.startswith("/audit"):
        from .bot_handlers import handle_audit
        handle_audit(config, content[6:].strip(), message_id, _reply)
    elif content.startswith("/guide"):
        from .bot_handlers import handle_guide
        handle_guide(config, content[6:].strip(), message_id, _reply)
    elif content.startswith("/mod"):
        from .bot_handlers import handle_mod
        handle_mod(config, content[4:].strip(), message_id, _reply)
    elif content.startswith("/pack"):
        from .bot_handlers import handle_pack
        handle_pack(config, content[5:].strip(), message_id, _reply)
    elif content.startswith("/ready"):
        from .bot_handlers import handle_ready
        handle_ready(config, content[6:].strip(), message_id, _reply)
    elif content.startswith("/assess"):
        from .bot_handlers import handle_assess
        handle_assess(config, content[7:].strip(), message_id, _reply)
    elif content.startswith("/template"):
        from .bot_handlers import handle_template
        handle_template(config, content[9:].strip(), message_id, _reply)
    elif content.startswith("/trace"):
        from .bot_handlers import handle_trace
        handle_trace(config, content[6:].strip(), message_id, _reply)
    elif content.startswith("/import_resume"):
        from .bot_handlers import handle_import_resume
        handle_import_resume(config, content[14:].strip(), message_id, _reply)
    elif content.startswith("/review"):
        from .bot_handlers import handle_review
        handle_review(config, content[7:].strip(), message_id, _reply)
    elif content.startswith("/material"):
        from .bot_handlers import handle_material
        handle_material(config, content[9:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/profile"):
        from .bot_handlers import handle_profile
        handle_profile(config, content[8:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/changelog"):
        from .bot_handlers import handle_changelog
        handle_changelog(config, content[10:].strip(), message_id, _reply)
    elif content.startswith("/progress"):
        from .bot_handlers import handle_progress
        handle_progress(config, content[9:].strip(), message_id, sender_id, _reply, _get_state_manager(config))
    elif content.startswith("/help"):
        try:
            _reply_card(message_id, _build_help_card())
        except Exception:
            _reply(message_id, HELP_TEXT)
    else:
        # 非命令消息, 使用 LLM 智能对话
        _handle_chat(config, content, message_id)


def run_bot(config: Config | None = None, timeout: str = "") -> None:
    """启动飞书机器人主循环。

    Args:
        config: 项目配置, 为 None 则自动从 cwd 加载。
        timeout: 超时时间, 如 "10m", "" 表示永久运行。
    """
    if config is None:
        config = load_config(Path("."))

    cli = _find_lark_cli()
    cmd = [cli, "event", "consume", "im.message.receive_v1", "--as", "bot"]
    if timeout:
        cmd.extend(["--timeout", timeout])

    logger.info("Starting Feishu bot: %s", " ".join(cmd))
    print(f"[bot] 启动飞书机器人... (Ctrl+C 停止)", file=sys.stderr)

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        stdin=subprocess.PIPE,  # keep stdin open so process doesn't exit
        text=True,
        encoding="utf-8",
    )

    # 后台线程打印 stderr (包含 ready marker 等)
    def _stderr_reader():
        assert proc.stderr
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                print(f"[bot/stderr] {line}", file=sys.stderr)
                if "ready event_key=" in line:
                    print("[bot] 已就绪, 等待消息...", file=sys.stderr)

    t = threading.Thread(target=_stderr_reader, daemon=True)
    t.start()

    try:
        assert proc.stdout
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                logger.warning("Invalid JSON event: %s", line[:200])
                continue

            logger.info("Event received: %s", json.dumps(event, ensure_ascii=False)[:500])
            try:
                _dispatch(config, event)
            except Exception:
                logger.exception("Error handling event")
    except KeyboardInterrupt:
        print("\n[bot] 收到 Ctrl+C, 正在停止...", file=sys.stderr)
    finally:
        if proc.stdin:
            proc.stdin.close()
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    print("[bot] 已停止。", file=sys.stderr)


def main() -> None:
    """CLI 入口。"""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    import argparse
    parser = argparse.ArgumentParser(description="Feishu Bot for LLM Interview KB")
    parser.add_argument("--timeout", default="", help="运行时长限制, 如 10m, 1h; 为空则永久运行")
    parser.add_argument("--root", default=".", help="项目根目录")
    args = parser.parse_args()

    config = load_config(Path(args.root))
    run_bot(config, timeout=args.timeout)


if __name__ == "__main__":
    main()
