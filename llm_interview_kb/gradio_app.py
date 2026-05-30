"""Gradio dashboard for LLM Interview KB.

启动方式：
    python -m llm_interview_kb.gradio_app
或：
    powershell -File scripts/run_web_ui.ps1
"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import traceback
from pathlib import Path

import gradio as gr

from .config import Config, load_config
from .db import InterviewDB
from .llm_client import LLMConfig, LLMClient, LLMError, runtime_status
from .markdown import DOC_TITLES
from .pipeline import (
    crawl,
    export_markdown,
    import_link,
    init_project,
    sync_feishu,
)
from .status import build_status_report
from .jd_analyzer import analyze_jd, build_jd_interview_keywords

from .nowcoder_import import import_nowcoder_interviews


# ---------------- helpers ----------------

def _config() -> Config:
    return load_config(Path.cwd())


def _safe(fn):
    """Wrap action: any exception => string traceback (so UI doesn't crash)."""

    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            return f"❌ {type(exc).__name__}: {exc}\n\n{traceback.format_exc()}"

    return wrapper


def _stats_md(config: Config) -> str:
    db = InterviewDB(config.db_path)
    try:
        stats = db.stats()
    finally:
        db.close()
    pending = 0
    db = InterviewDB(config.db_path)
    try:
        rows = db.list_questions()
        pending = sum(1 for r in rows if not (r["answer_md"] or "").strip())
    finally:
        db.close()
    backup = f" · 兜底：`{config.llm_backup_model}`" if config.llm_backup_api_key else ""
    return (
        f"- 📌 帖子总数：**{stats['posts']}**\n"
        f"- ❓ 题目总数：**{stats['questions']}**（待解答 {pending}）\n"
        f"- 🧩 力扣/手撕：**{stats['leetcode']}**\n"
        f"- 🗂️ 同步模式：`{config.feishu_sync_mode}` · LLM 模型：`{config.llm_model}`{backup}\n"
    )


def _feishu_links_md(config: Config) -> str:
    index_url = os.getenv("FEISHU_INDEX_URL", "").strip()
    lines = ["### 📘 飞书目录"]
    if index_url:
        lines.append(f"- 总目录索引：[{index_url}]({index_url})")
    else:
        lines.append("- 总目录索引：_(未配置 `FEISHU_INDEX_URL`，feishu-init 后回填)_")
    for key, title in DOC_TITLES.items():
        if key == "index":
            continue
        doc_id = config.feishu_doc_ids.get(key, "")
        if doc_id:
            # docs +create 创建的真·飞书文档（Docx）使用 /docx/<token>
            url = f"https://www.feishu.cn/docx/{doc_id}"
            lines.append(f"- {title}：[{url}]({url})")
    jd_folder_token = os.getenv("FEISHU_JD_FOLDER_TOKEN", "").strip()
    jd_folder_url = os.getenv("FEISHU_JD_FOLDER_URL", "").strip()
    if not jd_folder_url and jd_folder_token:
        jd_folder_url = f"https://www.feishu.cn/drive/folder/{jd_folder_token}"
    if jd_folder_url:
        lines.append("\n### 🎯 JD 作战计划")
        lines.append(f"- JD 专用文件夹：[{jd_folder_url}]({jd_folder_url})")
    if len(lines) == 1:
        lines.append("- _(还未运行 `feishu-init`，运行后会显示 14 份文档链接)_")
    # 用户自定义常用飞书地址（FEISHU_EXTRA_LINKS = "标题|URL;标题|URL"）
    extra = os.getenv("FEISHU_EXTRA_LINKS", "").strip()
    if extra:
        lines.append("\n### 🔖 常用飞书地址")
        for item in extra.split(";"):
            item = item.strip()
            if not item:
                continue
            if "|" in item:
                title, url = item.split("|", 1)
                lines.append(f"- {title.strip()}：[{url.strip()}]({url.strip()})")
            else:
                lines.append(f"- [{item}]({item})")
    return "\n".join(lines)


def _leetcode_links_md() -> str:
    cf_go = os.getenv(
        "LEETCODE_LINK_CODEFORCES_GO",
        "https://github.com/EndlessCheng/codeforces-go/blob/master/leetcode/README.md",
    )
    codetop = os.getenv("LEETCODE_LINK_CODETOP", "https://codetop.cc/home")
    return (
        "### 🧩 推荐刷题入口\n"
        f"- 灵神题单（codeforces-go）：[{cf_go}]({cf_go})\n"
        f"- CodeTop 高频面试题：[{codetop}]({codetop})\n"
    )


def _usage_guide_md(config: Config) -> str:
    """Dynamic in-app manual for the daily interview KB workflow."""
    db_status = "未初始化"
    stats_line = "暂无数据库统计"
    if config.db_path.exists():
        db_status = "已初始化"
        try:
            db = InterviewDB(config.db_path)
            try:
                stats = db.stats()
                questions = db.list_questions()
                answered = sum(1 for row in questions if (row["answer_md"] or "").strip())
                pending = sum(1 for row in questions if not (row["answer_md"] or "").strip())
                stats_line = (
                    f"帖子 {stats['posts']} 条，题目 {stats['questions']} 道，"
                    f"已回答 {answered} 道，待解答 {pending} 道"
                )
            finally:
                db.close()
        except Exception:  # noqa: BLE001
            stats_line = "数据库存在，但统计读取失败，请看健康面板"

    feishu_state = "已配置" if config.feishu_doc_ids else "未完成 feishu-init / 文档 ID 未回填"
    try:
        from .xhs_edge import load_cookie_dict
        cookie_state = "已配置" if load_cookie_dict(config) else "请先登录小红书或确认 xhs-cli cookies"
    except Exception:  # noqa: BLE001
        cookie_state = "读取失败，请看健康面板"
    if config.llm_api_key:
        llm_state = f"已配置，主模型 {config.llm_model}"
        if config.llm_backup_api_key:
            llm_state += f"；DeepSeek 兜底 {config.llm_backup_model} 已配置"
    else:
        llm_state = "未配置 LLM_API_KEY"
    ocr_state = config.ocr_engine or "none"

    return "\n".join([
        "## 使用说明书",
        "",
        "这个控制台把采集、抽题、答案重写、JD 作战计划、导出、飞书同步和健康检查放在同一个网页里。日常只需要按下面顺序操作：",
        "",
        "### 当前状态",
        f"- 数据库：{db_status}（{stats_line}）",
        f"- 飞书文档：{feishu_state}",
        f"- 小红书登录态：{cookie_state}",
        f"- LLM：{llm_state}",
        f"- OCR：{ocr_state}",
        "",
        "### 推荐日常流程",
        "1. 打开「健康面板」，确认计划任务、Cookie、LLM、ffmpeg、yt-dlp/faster-whisper 状态。",
        "2. 打开「关键词采集」，少量测试时 limit 设为 1-3；确认稳定后用计划任务每日自动跑。",
        "3. 打开「导出 / 飞书」，手动点击「同步飞书」可立即刷新 14 份知识库文档。",
        "4. 打开「帖子浏览」和「题目浏览」抽查数据质量，必要时用「单链接解析」补充重点资料。",
        "5. 打开「JD 作战计划」，粘贴岗位 JD，可生成报告、写入飞书，并按追问要求重写。",
        "6. 使用「LLM 调试」验证模型连通性；需要换模型时在顶部模型下拉框切换。",
        "",
        "### 14 份飞书知识库",
        "- 目录索引：总入口和统计。",
        "- 面经原文库：所有采集内容和 OCR/字幕文本。",
        "- 解析系列：Python/Transformer、模型结构、训练、推理部署、Agent/RAG、搜广推。",
        "- 手撕题库：力扣和算法题。",
        "- 项目追问库：项目 STAR、代码讲解和追问。",
        "- 简历差距与学习计划：28 天计划和项目总手册 Prompt。",
        "- 每日早报：当天新增和推荐练习。",
        "- 单链接解析索引：每个单链接的原文落点和题目解析落点。",
        "- 单链接解读库：临时导入的小红书、B站、飞书文档、知乎和普通网页。",
        "- JD 作战计划：独立写入飞书 JD 专用文件夹，并在本地保留历史报告。",
        "",
        "### 架构流程图",
        "```mermaid",
        "flowchart LR",
        "  A[小红书关键词 / MediaCrawler / 单链接 / B站视频 / 飞书文档 / 知乎] --> B[Provider 采集层]",
        "  B --> C[RawPost 标准化]",
        "  C --> D[OCR / 字幕 / Whisper 转录]",
        "  D --> E[SQLite 去重入库]",
        "  E --> F[extract_questions 抽题分类]",
        "  F --> G[LLM answer-rewrite 重写答案]",
        "  G --> H[Markdown 14 文档导出]",
        "  H --> I[Feishu 同步]",
        "  E --> J[Gradio 控制台浏览与诊断]",
        "```",
        "",
        "### 命令行等价入口",
        "```powershell",
        "python -m llm_interview_kb.cli status",
        "python -m llm_interview_kb.cli crawl --provider edge --limit 3 --sync-feishu",
        "python -m llm_interview_kb.cli import-link \"https://www.bilibili.com/video/BVxxxx\" --sync-feishu",
        "python -m llm_interview_kb.cli web-import \"https://zhuanlan.zhihu.com/p/654041855\" --sync-feishu",
        "python -m llm_interview_kb.cli mediacrawler-run --platform xhs --keywords \"LLM算法面经,算法手撕\" --sync-feishu",
        "python -m llm_interview_kb.cli mediacrawler-run --platform zhihu --keywords \"LLM算法面经\" --sync-feishu",
        "python -m llm_interview_kb.cli answer-rewrite --limit 10 --sync-feishu",
        "python -m llm_interview_kb.cli feishu-sync",
        "python -m llm_interview_kb.cli jd-analyze --jd-file jd.txt --role-title LLM算法工程师 --sync-feishu",
        "powershell -ExecutionPolicy Bypass -File scripts\\install_windows_task.ps1",
        "```",
        "",
        "下方的「常用命令」按钮会把准确的 PowerShell 命令填进可复制代码块；如果本机 `python` 命令不可用，优先复制按钮生成的版本。",
    ])


def _guide_for_goal(goal: str) -> str:
    goal = goal or "日常自动化"
    guides = {
        "日常自动化": [
            "1. 查看「健康面板」，确认计划任务 LastResult 为 0 或 NextRunTime 正常。",
            "2. 等每日 09:30 自动执行；需要立刻跑时用 Windows 任务计划手动触发 `llm-interview-kb-daily`。",
            "3. 跑完后检查 `logs/daily-YYYYMMDD.log`，重点看 crawl、answer-rewrite、feishu-sync 三段。",
            "4. 打开飞书目录索引，确认 14 份文档更新时间。",
        ],
        "首次配置": [
            "1. 复制 `.env.example` 为 `.env`，填写飞书、LLM、小红书相关配置。",
            "2. 运行 `python -m llm_interview_kb.cli init` 初始化数据库。",
            "3. 运行 `python -m llm_interview_kb.cli feishu-check` 和 `feishu-init` 创建 14 份文档。",
            "4. 运行 `scripts\\xhs_cookie_login.ps1` 保存小红书登录态。",
            "5. 在网页「健康面板」刷新，所有关键项正常后再采集。",
        ],
        "采集小红书": [
            "1. 在「关键词采集」填写关键词，如 `LLM算法面经,算法手撕`。",
            "2. Provider 优先用 `edge`；调试时用 `mock`。",
            "3. limit 先设 1-3，确认结构稳定后再放大。",
            "4. 勾选同步飞书会在采集后立刻刷新知识库；大量采集时可先不勾选，最后统一同步。",
        ],
        "解析单链接": [
            "1. 在「单链接解析」粘贴小红书、B站、飞书文档、知乎或普通网页链接。",
            "2. 知乎专栏/回答会先走网页/API 抓取，内容不足时用 Edge 渲染兜底；B站优先自动拉字幕，无字幕时会走 Whisper 兜底。",
            "3. 如果已有字幕文件，可以填入本地 txt 路径。",
            "4. 解析后先看「单链接解析索引」，它会列出每个链接的原文落点、抽题数和题目解析落点。",
        ],
        "答案重写": [
            "1. 顶部选择 LLM 模型，推荐长任务用 `glm`。",
            "2. 先用「LLM 调试」发一个短 prompt 验证 API。",
            "3. 命令行运行 `python -m llm_interview_kb.cli answer-rewrite --limit 10 --sync-feishu`。",
            "4. 回到「题目浏览」检查状态是否变为 answered。",
        ],
        "OCR 与视频": [
            "1. OCR 默认 `none`；本机方案设置 `OCR_ENGINE=pytesseract` 并安装 Tesseract。",
            "2. 多模态方案设置 `OCR_ENGINE=vision`，但 API 必须支持 image_url。",
            "3. 视频字幕优先 yt-dlp；拿不到字幕时使用 faster-whisper。",
            "4. 转录耗时较长，进度看 `logs/transcribe*.log`。",
        ],
        "排错": [
            "1. 小红书为空：刷新 Cookie，降低 limit，确认 Edge 能正常打开小红书。",
            "2. 飞书同步失败：先跑 `feishu-check`，再确认 `.env` 里的 doc id 和 folder token。",
            "3. LLM 超时：把 `LLM_TIMEOUT_SECONDS` 调到 600，并切到 `glm` 或可用备用 API。",
            "4. 日志乱码：用 UTF-8 读取文件；不影响任务结果。",
            "5. 计划任务卡住：看任务 LastTaskResult、`logs/daily-*.log` 和 Python/Edge 进程。",
        ],
    }
    steps = guides.get(goal, guides["日常自动化"])
    return "## " + goal + "\n\n" + "\n".join(steps)


def _ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _cli_cmd(args: str) -> str:
    return f"& {_ps_quote(sys.executable)} -m llm_interview_kb.cli {args}".strip()


def _command_presets() -> dict[str, str]:
    return {
        "打开网站": "powershell -ExecutionPolicy Bypass -File scripts\\run_web_ui.ps1",
        "停止网站": "powershell -ExecutionPolicy Bypass -File scripts\\stop_web_ui.ps1",
        "状态检查": _cli_cmd("status"),
        "初始化数据库": _cli_cmd("init"),
        "抓小红书": _cli_cmd("crawl --provider edge --limit 3 --sync-feishu"),
        "导入单链接": _cli_cmd('import-link "https://www.bilibili.com/video/BVxxxx" --sync-feishu'),
        "导入知乎/网页": _cli_cmd('web-import "https://zhuanlan.zhihu.com/p/654041855" --sync-feishu'),
        "重写答案": _cli_cmd("answer-rewrite --limit 10 --sync-feishu"),
        "同步飞书": _cli_cmd("feishu-sync"),
        "JD 作战计划": _cli_cmd('jd-analyze --jd-file data\\wan_video_vae_jd.txt --role-title "Wan视频VAE实习生" --sync-feishu'),
        "运行每日自动化": "powershell -ExecutionPolicy Bypass -File scripts\\run_daily.ps1",
        "安装 MediaCrawler": "powershell -ExecutionPolicy Bypass -File scripts\\install_mediacrawler.ps1",
        "MediaCrawler 小红书": _cli_cmd('mediacrawler-run --platform xhs --keywords "LLM算法面经,算法手撕" --sync-feishu'),
        "MediaCrawler 知乎": _cli_cmd('mediacrawler-run --platform zhihu --keywords "LLM算法面经" --sync-feishu'),
        "导入 MediaCrawler 结果": _cli_cmd("mediacrawler-import --platform all --sync-feishu"),
        "注册每日任务": "powershell -ExecutionPolicy Bypass -File scripts\\install_windows_task.ps1",
    }


@_safe
def action_command_preset(name: str) -> tuple[str, str]:
    name = (name or "").strip()
    command = _command_presets().get(name)
    if not command:
        return "", f"⚠️ 未找到预设命令：{name}"
    return f"```powershell\n{command}\n```", f"已填充“{name}”命令。点击代码块右上角复制，然后直接在 PowerShell 里运行。"


@_safe
def action_apply_model(model: str) -> str:
    """运行时切换 LLM 模型：写入 os.environ，后续调用都生效。"""
    model = (model or "").strip()
    if not model:
        return "⚠️ 请选择一个模型"
    os.environ["LLM_MODEL"] = model
    return f"✅ 已切换到 `{model}`（本次进程生效；Gradio 重启后会重读 .env）"


@_safe
def action_apply_backup_api(base_url: str, api_key: str, model: str) -> str:
    """配置备用 LLM API（任意 OpenAI 兼容端点）。"""
    base_url = (base_url or "").strip().rstrip("/")
    api_key = (api_key or "").strip() or os.getenv("LLM_BACKUP_API_KEY", "").strip()
    model = (model or "").strip()
    if not (base_url and api_key and model):
        return "⚠️ base_url / api_key / model 三项都需要填写"
    os.environ["LLM_BACKUP_BASE_URL"] = base_url
    os.environ["LLM_BACKUP_API_KEY"] = api_key
    os.environ["LLM_BACKUP_MODEL"] = model
    return f"✅ 已配置兜底 API：`{base_url}`，模型 `{model}`。主 LLM 失败时会自动切换，LLM 调试和健康面板会提示；API Key 不会明文显示。"


@_safe
def action_refresh_status() -> tuple[str, str, str]:
    config = _config()
    return _stats_md(config), _feishu_links_md(config), build_status_report(config)


@_safe
def action_refresh_usage_guide() -> str:
    return _usage_guide_md(_config())


@_safe
def action_status_text() -> str:
    return build_status_report(_config())


@_safe
def action_health_text() -> str:
    return _health_md(_config())


@_safe
def action_run_daily() -> str:
    script = Path("scripts") / "run_daily.ps1"
    if not script.exists():
        return "❌ 未找到 scripts\\run_daily.ps1"
    result = subprocess.run(
        ["powershell.exe", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        cwd=Path.cwd(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=int(os.getenv("WEB_DAILY_TIMEOUT_SECONDS", "7200")),
    )
    output = "\n".join(part for part in [result.stdout, result.stderr] if part)
    return f"exit={result.returncode}\n\n{output[-12000:]}"


@_safe
def action_import_mediacrawler(sync_to_feishu: bool = False) -> str:
    from importlib import import_module

    import_mediacrawler_exports = import_module("llm_interview_kb.mediacrawler_import").import_mediacrawler_exports
    config = _config()
    result = import_mediacrawler_exports(config, platforms=["all"])
    paths = export_markdown(config)
    lines = [f"MediaCrawler 导入结果: {result}", "Exported:"]
    lines.extend(f"  {path}" for path in paths.values())
    if sync_to_feishu:
        lines.append(f"Feishu synced: {sync_feishu(config)}")
    return "\n".join(lines)


@_safe
def action_run_mediacrawler(platform: str, keywords: str, sync_to_feishu: bool = False) -> str:
    from importlib import import_module

    module = import_module("llm_interview_kb.mediacrawler_import")
    config = _config()
    platform = (platform or "xhs").strip().lower()
    if platform not in {"xhs", "zhihu"}:
        return "⚠️ MediaCrawler 目前只接入 xhs / zhihu"
    result = module.run_mediacrawler_search(
        config,
        platform=platform,
        keywords=(keywords or "").strip(),
        import_after=True,
    )
    lines = [
        f"MediaCrawler {platform} 运行结果:",
        "```json",
        json.dumps(result, ensure_ascii=False, indent=2),
        "```",
    ]
    if result.get("exit_code") == 0:
        paths = export_markdown(config)
        lines.append("Exported:")
        lines.extend(f"  {path}" for path in paths.values())
        if sync_to_feishu:
            lines.append(f"Feishu synced: {sync_feishu(config)}")
    else:
        lines.append("运行失败时请看 stdout_tail / stderr_tail。若是登录态问题，先刷新对应平台 Cookie。")
    return "\n".join(lines)


def _health_md(config: Config) -> str:
    """系统健康面板：依赖、计划任务、Cookie、最近日志。"""
    import importlib
    import subprocess

    def _has(mod: str) -> str:
        try:
            importlib.import_module(mod)
            return "✅"
        except ImportError:
            return "❌"

    py_deps = {
        "yt-dlp": "yt_dlp",
        "faster-whisper": "faster_whisper",
        "pytesseract": "pytesseract",
        "playwright": "playwright",
        "gradio": "gradio",
        "browser_cookie3": "browser_cookie3",
    }

    # Cookie 状态：Edge provider 实际读取 ~/.xhs-cli/cookies.json 或 XHS_COOKIE，不能只看 data/xhs_cookie.json。
    cookie_status = "❌ 未登录（运行 `scripts\\xhs_cookie_login.ps1` 或确认 XHS_COOKIE）"
    try:
        from .xhs_edge import load_cookie_dict
        cookies = load_cookie_dict(config)
        if cookies:
            cookie_status = f"✅ 已配置（{len(cookies)} 个 cookie，可供 edge provider 使用）"
    except Exception as exc:  # noqa: BLE001
        cookie_status = f"读取失败：{exc}"

    zhihu_status = "❌ 未找到知乎 Cookie"
    try:
        from .link_import import zhihu_auth_status
        state = zhihu_auth_status(timeout=min(config.request_timeout_seconds, 10))
        if state.get("authenticated"):
            zhihu_status = "✅ 登录态有效"
        elif state.get("cookie_found"):
            zhihu_status = (
                f"⚠️ 找到 Cookie 但未认证：api={state.get('api_status')}；"
                f"z_c0={state.get('has_z_c0')} d_c0={state.get('has_d_c0')}；{state.get('message')}"
            )
    except Exception as exc:  # noqa: BLE001
        zhihu_status = f"读取失败：{exc}"

    pipeline_auto_transcribe = os.getenv("XHS_AUTO_TRANSCRIBE", "1").strip().lower() in {"1", "true", "yes", "on"}
    backup_state = "未配置"
    if config.llm_backup_api_key:
        backup_state = f"已配置（{config.llm_backup_base_url or '未填 base_url'} · {config.llm_backup_model}）"
    runtime = runtime_status()
    last_llm = "暂无调用记录"
    if runtime:
        last_llm = f"{runtime.get('provider', '')} · {runtime.get('model', '')} · {runtime.get('updated_at', '')}"
        if runtime.get("primary_error"):
            last_llm += f"；主 LLM 错误：{runtime.get('primary_error')}"

    # 计划任务
    task_line = "(未查询)"
    try:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "Get-ScheduledTask -TaskName llm-interview-kb-daily -ErrorAction SilentlyContinue | "
             "Get-ScheduledTaskInfo | "
             "Select-Object "
             "@{N='NextRunTime';E={if ($_.NextRunTime) {$_.NextRunTime.ToString('yyyy-MM-dd HH:mm:ss')} else {''}}},"
             "@{N='LastRunTime';E={if ($_.LastRunTime) {$_.LastRunTime.ToString('yyyy-MM-dd HH:mm:ss')} else {''}}},"
             "LastTaskResult | ConvertTo-Json"],
            capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace",
        )
        if out.stdout.strip():
            info = json.loads(out.stdout)
            task_line = (f"NextRun={info.get('NextRunTime','')} | "
                         f"LastRun={info.get('LastRunTime','')} | "
                         f"LastResult={info.get('LastTaskResult','')}")
        else:
            task_line = "❌ 任务未注册，运行 `scripts\\install_windows_task.ps1`"
    except Exception as exc:  # noqa: BLE001
        task_line = f"查询失败: {exc}"

    # 最近日志
    log_lines = []
    log_dir = config.root / "logs"
    if log_dir.exists():
        logs = sorted(log_dir.glob("daily-*.log"), reverse=True)[:3]
        for lg in logs:
            size_kb = lg.stat().st_size / 1024
            log_lines.append(f"- `{lg.name}` ({size_kb:.1f} KB)")
    if not log_lines:
        log_lines = ["- _(暂无 logs/daily-*.log)_"]

    # DB 最近抓取
    last_collected = "(无)"
    try:
        with sqlite3.connect(config.db_path) as conn:
            row = conn.execute(
                "SELECT MAX(collected_at) FROM posts"
            ).fetchone()
            if row and row[0]:
                last_collected = row[0]
    except Exception:  # noqa: BLE001
        pass

    lines = [
        "## 🩺 系统健康",
        "",
        "### Python 依赖",
    ]
    for label, mod in py_deps.items():
        lines.append(f"- {_has(mod)} `{label}`")
    lines += [
        "",
        "### 采集 / OCR / 视频配置",
        f"- XHS Provider: **{config.xhs_provider}**",
        f"- OCR Engine: **{config.ocr_engine}**",
        f"- Import-video Auto Transcribe: **{config.video_auto_transcribe}** (Whisper={config.whisper_model})",
        f"- Pipeline Auto Transcribe (`XHS_AUTO_TRANSCRIBE`): **{pipeline_auto_transcribe}**",
        f"- XHS Cookie: {cookie_status}",
        f"- Zhihu Cookie: {zhihu_status}",
        f"- LLM 主模型: **{config.llm_model}** ({config.llm_base_url})",
        f"- LLM DeepSeek 兜底: **{backup_state}**",
        f"- LLM 最近调用: **{last_llm}**",
        "",
        "### Windows 计划任务",
        f"- `llm-interview-kb-daily`: {task_line}",
        "",
        "### 数据库",
        f"- 最近一次 `collected_at`: **{last_collected}**",
        f"- DB: `{config.db_path}`",
        "",
        "### 最近日志",
    ] + log_lines
    return "\n".join(lines)


@_safe
def action_refresh_health() -> str:
    return _health_md(_config())


@_safe
def action_init_db() -> str:
    config = _config()
    init_project(config)
    return "✅ 数据库与目录已初始化。"


@_safe
def action_crawl(keywords: str, limit: int, provider: str, do_sync: bool) -> str:
    config = _config()
    kw_list = [k.strip() for k in (keywords or "").replace("，", ",").split(",") if k.strip()]
    if not kw_list:
        kw_list = config.keywords
    result = crawl(config, keywords=kw_list, limit=int(limit or 3), provider=provider, mock=(provider == "mock"))
    msg = f"✅ 采集完成：新增帖子 {result['new_posts']}，新增题目 {result['new_questions']}\n当前总量：{result}"
    if do_sync:
        msg += "\n\n🔁 正在同步飞书…\n" + json.dumps(sync_feishu(config), ensure_ascii=False, indent=2)
    return msg


@_safe
def action_import_link(url: str, transcript: str, do_sync: bool) -> str:
    config = _config()
    if not url or not url.strip():
        return "⚠️ 请填写链接"
    transcript_path = Path(transcript).expanduser() if transcript and transcript.strip() else None
    result = import_link(config, url.strip(), transcript_path)
    msg = f"✅ 解析完成：{result}"
    if do_sync:
        msg += "\n\n🔁 正在同步飞书…\n" + json.dumps(sync_feishu(config), ensure_ascii=False, indent=2)
    return msg


@_safe
def action_export() -> str:
    config = _config()
    paths = export_markdown(config)
    lines = ["✅ Markdown 已导出："]
    for key, path in paths.items():
        lines.append(f"- {DOC_TITLES[key]}: `{path}`")
    return "\n".join(lines)


@_safe
def action_sync_feishu() -> str:
    config = _config()
    result = sync_feishu(config)
    return "✅ 飞书同步完成：\n```\n" + json.dumps(result, ensure_ascii=False, indent=2) + "\n```"


@_safe
def action_jd_analyze(
    role_title: str,
    jd_text: str,
    feedback: str,
    write_feishu: bool,
    crawl_interviews: bool,
    import_nowcoder: bool,
    crawl_limit: int,
) -> str:
    config = _config()
    report = analyze_jd(
        config,
        jd_text,
        role_title=role_title,
        feedback=feedback,
        sync_to_feishu=bool(write_feishu),
    )
    if crawl_interviews:
        keywords = build_jd_interview_keywords(role_title, jd_text)
        result = crawl(
            config,
            keywords=keywords,
            limit=max(1, int(crawl_limit or 2)),
            provider=config.xhs_provider,
            mock=(config.xhs_provider == "mock"),
        )
        report += "\n\n---\n\n## 小红书 JD 面经采集结果\n\n"
        report += "- 关键词：" + "，".join(keywords) + "\n"
        report += "- 结果：`" + json.dumps(result, ensure_ascii=False) + "`\n"
        if write_feishu:
            report += "- 已同步整体飞书知识库：`" + json.dumps(sync_feishu(config), ensure_ascii=False) + "`\n"
    if import_nowcoder:
        query = f"{role_title} 面经" if (role_title or "").strip() else "算法工程师 面经"
        result = import_nowcoder_interviews(config, query=query, role_title=role_title, limit=max(1, int(crawl_limit or 2)))
        report += "\n\n---\n\n## 牛客正文入库结果\n\n"
        report += "- 查询：`" + query + "`\n"
        report += "- 结果：`" + json.dumps(result, ensure_ascii=False) + "`\n"
        if write_feishu:
            report += "- 已同步整体飞书知识库：`" + json.dumps(sync_feishu(config), ensure_ascii=False) + "`\n"
    return report


@_safe
def action_llm_test(prompt: str, model: str = "") -> str:
    config = _config()
    chosen_model = (model or config.llm_model).strip() or config.llm_model
    llm_cfg = LLMConfig(
        base_url=config.llm_base_url,
        api_key=config.llm_api_key,
        model=chosen_model,
        timeout=config.llm_timeout,
    )
    if not llm_cfg.api_key:
        return "⚠️ 未配置 `LLM_API_KEY`"
    client = LLMClient(llm_cfg)
    try:
        reply = client.chat(
            prompt=prompt or "用 2 句话介绍 RoPE。",
            system="你是面试解析助手。",
        )
    except LLMError as exc:
        return f"❌ LLM 调用失败：{exc}"
    if client.last_provider != "主 LLM":
        return f"⚠️ 已自动切换到 {client.last_provider}（模型 `{client.last_model}`）。主 LLM 错误：{client.last_primary_error}\n\n{reply}"
    return reply


# ---------------- data tables ----------------

def _posts_table(keyword: str = "", limit: int = 50):
    config = _config()
    db = InterviewDB(config.db_path)
    try:
        rows = db.list_posts(limit=int(limit))
    finally:
        db.close()
    kw = (keyword or "").strip().lower()
    out = []
    for r in rows:
        tags = ", ".join(json.loads(r["tags_json"] or "[]"))
        if kw and kw not in (r["title"] or "").lower() and kw not in tags.lower() and kw not in (r["keyword"] or "").lower():
            continue
        out.append([
            r["source_platform"],
            r["keyword"],
            r["title"] or "",
            r["author"] or "",
            tags,
            r["source_url"] or "",
        ])
    return out


def _questions_table(category: str, keyword: str = "", limit: int = 200):
    config = _config()
    db = InterviewDB(config.db_path)
    try:
        rows = db.list_questions()
    finally:
        db.close()
    kw = (keyword or "").strip().lower()
    out = []
    for r in rows:
        if category and category != "全部" and (r["category"] or "") != category:
            continue
        tags = ", ".join(json.loads(r["tags_json"] or "[]"))
        if kw and kw not in (r["question_text"] or "").lower() and kw not in tags.lower():
            continue
        out.append([
            r["category"] or "",
            r["question_text"],
            tags,
            r["leetcode_id"] or "",
            r["status"],
            r["source_url"] or "",
        ])
        if len(out) >= int(limit):
            break
    return out


# ---------------- UI ----------------

CATEGORIES = [
    "全部", "LLM基础", "后训练/RLHF", "推理部署",
    "RAG/AI搜索", "生成式推荐", "项目追问", "手撕算法",
]


def build_ui() -> gr.Blocks:
    config = _config()
    with gr.Blocks(title="LLM Interview KB") as demo:
        gr.Markdown("# 🎯 LLM Interview KB · 控制台")

        with gr.Row():
            stats_box = gr.Markdown()
            with gr.Column():
                feishu_box = gr.Markdown()
                leetcode_box = gr.Markdown(_leetcode_links_md())
        with gr.Row():
            refresh_btn = gr.Button("🔄 刷新状态", variant="primary")
            init_btn = gr.Button("📦 初始化数据库")
        # LLM 模型运行时切换
        with gr.Row():
            model_dd = gr.Dropdown(
                choices=["deepseek-chat", "deepseek-v3.2", "deepseek-reasoner",
                         "qwen", "qwen3.5-27b",
                         "glm", "glm-5.1",
                         "minimax", "minimax-m2.7"],
                value=config.llm_model,
                label="🧠 LLM 模型（SJTU 实际可用）",
                allow_custom_value=True,
            )
            model_apply_btn = gr.Button("应用模型")
            model_apply_out = gr.Textbox(label="切换结果", interactive=False, scale=2)
        model_apply_btn.click(action_apply_model, inputs=model_dd, outputs=model_apply_out)
        with gr.Accordion("🔄 兜底 LLM API（主 LLM 失败时自动切换）", open=False):
            with gr.Row():
                bk_url = gr.Textbox(label="Base URL", value=config.llm_backup_base_url, placeholder="https://api.deepseek.com")
                bk_key = gr.Textbox(label="API Key", value="", placeholder="已配置时留空不展示；如需覆盖再输入", type="password")
                bk_model = gr.Textbox(label="Model", value=config.llm_backup_model if config.llm_backup_api_key else "", placeholder="deepseek-chat")
            bk_btn = gr.Button("配置兜底 API")
            bk_out = gr.Textbox(label="配置结果", interactive=False)
            bk_btn.click(action_apply_backup_api, inputs=[bk_url, bk_key, bk_model], outputs=bk_out)
        status_text = gr.Textbox(label="详细状态", lines=8, interactive=False)

        refresh_btn.click(action_refresh_status, outputs=[stats_box, feishu_box, status_text])
        init_btn.click(action_init_db, outputs=status_text)

        with gr.Tab("📖 使用导引"):
            guide_md = gr.Markdown()
            with gr.Row():
                guide_goal = gr.Dropdown(
                    ["日常自动化", "首次配置", "采集小红书", "解析单链接", "答案重写", "OCR 与视频", "排错"],
                    value="日常自动化",
                    label="我现在要做什么",
                )
                guide_refresh_btn = gr.Button("刷新说明书", variant="primary")
            guide_steps = gr.Markdown(_guide_for_goal("日常自动化"))
            gr.Markdown("### 快捷操作")
            with gr.Row():
                guide_status_btn = gr.Button("状态检查")
                guide_health_btn = gr.Button("健康报告")
                guide_daily_btn = gr.Button("运行每日自动化")
                guide_export_btn = gr.Button("导出 Markdown")
                guide_sync_btn = gr.Button("同步飞书", variant="primary")
            with gr.Row():
                guide_mc_import_btn = gr.Button("导入 MediaCrawler 结果")
                guide_mc_import_sync = gr.Checkbox(label="导入后同步飞书", value=True)
            with gr.Row():
                guide_mc_platform = gr.Dropdown(["xhs", "zhihu"], value="xhs", label="运行平台")
                guide_mc_keywords = gr.Textbox(label="MediaCrawler 关键词", value="LLM算法面经,算法手撕")
                guide_mc_run_sync = gr.Checkbox(label="运行后同步飞书", value=False)
                guide_mc_run_btn = gr.Button("运行 MediaCrawler")
            guide_action_out = gr.Textbox(label="快捷操作输出", lines=12, interactive=False)
            gr.Markdown("### 常用命令")
            gr.Markdown("点下面按钮后，命令会自动填到代码块；右上角可以直接复制。命令里的 Python 路径会和当前网页服务进程保持一致。")
            with gr.Row():
                guide_cmd_open_btn = gr.Button("打开网站")
                guide_cmd_status_btn = gr.Button("状态检查")
                guide_cmd_crawl_btn = gr.Button("抓小红书")
                guide_cmd_link_btn = gr.Button("导入单链接")
            with gr.Row():
                guide_cmd_rewrite_btn = gr.Button("重写答案")
                guide_cmd_jd_btn = gr.Button("JD 作战计划")
                guide_cmd_sync_btn = gr.Button("同步飞书")
                guide_cmd_task_btn = gr.Button("注册每日任务")
            with gr.Row():
                guide_cmd_daily_btn = gr.Button("运行每日自动化")
                guide_cmd_mc_install_btn = gr.Button("安装 MediaCrawler")
                guide_cmd_mc_xhs_btn = gr.Button("MediaCrawler 小红书")
                guide_cmd_mc_zhihu_btn = gr.Button("MediaCrawler 知乎")
            with gr.Row():
                guide_cmd_choice = gr.Dropdown(
                    choices=list(_command_presets().keys()),
                    value="打开网站",
                    label="更多命令预设",
                )
                guide_cmd_fill_btn = gr.Button("填充所选命令")
            gr.Markdown("#### 一键复制命令")
            guide_cmd_box = gr.Markdown("```powershell\n# 先点一个按钮\n```")
            guide_cmd_tip = gr.Markdown("先点一个按钮，或者从下拉框里选一个常用命令。")
            guide_refresh_btn.click(action_refresh_usage_guide, outputs=guide_md)
            guide_goal.change(_guide_for_goal, inputs=guide_goal, outputs=guide_steps)
            guide_status_btn.click(action_status_text, outputs=guide_action_out)
            guide_health_btn.click(action_health_text, outputs=guide_action_out)
            guide_daily_btn.click(action_run_daily, outputs=guide_action_out)
            guide_export_btn.click(action_export, outputs=guide_action_out)
            guide_sync_btn.click(action_sync_feishu, outputs=guide_action_out)
            guide_mc_import_btn.click(action_import_mediacrawler, inputs=guide_mc_import_sync, outputs=guide_action_out)
            guide_mc_run_btn.click(action_run_mediacrawler, inputs=[guide_mc_platform, guide_mc_keywords, guide_mc_run_sync], outputs=guide_action_out)
            guide_cmd_open_btn.click(lambda: action_command_preset("打开网站"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_status_btn.click(lambda: action_command_preset("状态检查"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_crawl_btn.click(lambda: action_command_preset("抓小红书"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_link_btn.click(lambda: action_command_preset("导入单链接"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_rewrite_btn.click(lambda: action_command_preset("重写答案"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_jd_btn.click(lambda: action_command_preset("JD 作战计划"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_sync_btn.click(lambda: action_command_preset("同步飞书"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_task_btn.click(lambda: action_command_preset("注册每日任务"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_daily_btn.click(lambda: action_command_preset("运行每日自动化"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_mc_install_btn.click(lambda: action_command_preset("安装 MediaCrawler"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_mc_xhs_btn.click(lambda: action_command_preset("MediaCrawler 小红书"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_mc_zhihu_btn.click(lambda: action_command_preset("MediaCrawler 知乎"), outputs=[guide_cmd_box, guide_cmd_tip])
            guide_cmd_fill_btn.click(action_command_preset, inputs=guide_cmd_choice, outputs=[guide_cmd_box, guide_cmd_tip])
            demo.load(action_refresh_usage_guide, outputs=guide_md)

        with gr.Tab("🕷️ 关键词采集"):
            kw = gr.Textbox(label="关键词（逗号分隔）", value="LLM算法面经,算法手撕")
            limit = gr.Number(label="每个关键词数量", value=3, precision=0)
            provider = gr.Dropdown(["edge", "xhs-cli", "mock"], value="mock", label="Provider")
            sync_cb = gr.Checkbox(label="同步到飞书")
            crawl_btn = gr.Button("开始采集", variant="primary")
            crawl_out = gr.Textbox(label="结果", lines=10)
            crawl_btn.click(action_crawl, inputs=[kw, limit, provider, sync_cb], outputs=crawl_out)

        with gr.Tab("🎯 JD 作战计划"):
            gr.Markdown("输入岗位 JD，系统会读取你的简历，生成匹配度、自我介绍、技术栈拆解、论文/项目/面经搜索入口；可直接写入飞书，并支持按追问要求重新生成。")
            jd_role = gr.Textbox(label="岗位名称（可选）", placeholder="例如：LLM 算法工程师 / 推荐算法工程师")
            jd_text = gr.Textbox(label="岗位 JD", lines=14, placeholder="粘贴岗位职责、任职要求、加分项等完整 JD")
            jd_feedback = gr.Textbox(label="追问 / 重写要求（可选）", lines=4, placeholder="例如：多找牛客面经；重点补 vLLM/KV Cache；按字节商业化算法岗位重写自我介绍")
            with gr.Row():
                jd_write_feishu = gr.Checkbox(label="写入飞书 JD 文档", value=True)
                jd_crawl_interviews = gr.Checkbox(label="同时真实采集小红书 JD 面经", value=False)
                jd_import_nowcoder = gr.Checkbox(label="同时抓取牛客正文入库", value=False)
                jd_crawl_limit = gr.Number(label="每个面经关键词采集数", value=2, precision=0)
            jd_btn = gr.Button("生成 / 按追问重写 JD 作战计划", variant="primary")
            jd_out = gr.Markdown()
            jd_btn.click(
                action_jd_analyze,
                inputs=[jd_role, jd_text, jd_feedback, jd_write_feishu, jd_crawl_interviews, jd_import_nowcoder, jd_crawl_limit],
                outputs=jd_out,
            )

        with gr.Tab("🔗 单链接解析"):
            link_url = gr.Textbox(label="小红书 / B站 / 飞书 / 知乎 / 普通网页链接")
            transcript = gr.Textbox(label="B站字幕/转写 txt 路径（可选）")
            link_sync = gr.Checkbox(label="同步到飞书")
            link_btn = gr.Button("解析链接", variant="primary")
            link_out = gr.Textbox(label="结果", lines=10)
            link_btn.click(action_import_link, inputs=[link_url, transcript, link_sync], outputs=link_out)

        with gr.Tab("🕸️ MediaCrawler"):
            gr.Markdown("用外部 MediaCrawler 运行小红书 / 知乎搜索采集。浏览器固定走 Microsoft Edge 路径配置，不使用 Chrome。")
            mc_platform = gr.Dropdown(["xhs", "zhihu"], value="xhs", label="平台")
            mc_keywords = gr.Textbox(label="关键词（英文逗号分隔）", value="LLM算法面经,算法手撕")
            mc_sync = gr.Checkbox(label="运行后同步到飞书", value=False)
            mc_btn = gr.Button("运行并入库", variant="primary")
            mc_out = gr.Markdown()
            mc_btn.click(action_run_mediacrawler, inputs=[mc_platform, mc_keywords, mc_sync], outputs=mc_out)

        with gr.Tab("📤 导出 / 飞书"):
            with gr.Row():
                exp_btn = gr.Button("导出 Markdown")
                sync_btn = gr.Button("同步飞书", variant="primary")
            io_out = gr.Textbox(label="结果", lines=15)
            exp_btn.click(action_export, outputs=io_out)
            sync_btn.click(action_sync_feishu, outputs=io_out)

        with gr.Tab("📚 帖子浏览"):
            p_kw = gr.Textbox(label="过滤关键词（标题/标签/keyword）")
            p_limit = gr.Number(label="最多显示", value=50, precision=0)
            p_btn = gr.Button("查询")
            p_table = gr.Dataframe(
                headers=["来源", "关键词", "标题", "作者", "标签", "URL"],
                row_count=(0, "dynamic"),
                wrap=True,
            )
            p_btn.click(_posts_table, inputs=[p_kw, p_limit], outputs=p_table)

        with gr.Tab("❓ 题目浏览"):
            q_cat = gr.Dropdown(CATEGORIES, value="全部", label="分类")
            q_kw = gr.Textbox(label="关键词")
            q_limit = gr.Number(label="最多显示", value=200, precision=0)
            q_btn = gr.Button("查询")
            q_table = gr.Dataframe(
                headers=["分类", "题目", "标签", "LC#", "状态", "URL"],
                row_count=(0, "dynamic"),
                wrap=True,
            )
            q_btn.click(_questions_table, inputs=[q_cat, q_kw, q_limit], outputs=q_table)

        with gr.Tab("🤖 LLM 调试"):
            gr.Markdown("快速验证 `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` 是否可用。")
            llm_model_box = gr.Textbox(label="模型（留空用当前默认）", value="", placeholder="deepseek-chat / deepseek-reasoner / gpt-4o-mini ...")
            prompt = gr.Textbox(label="Prompt", value="用 2 句话介绍 RoPE。")
            llm_btn = gr.Button("发送")
            llm_out = gr.Textbox(label="LLM 回复", lines=10)
            llm_btn.click(action_llm_test, inputs=[prompt, llm_model_box], outputs=llm_out)

        with gr.Tab("🩺 健康面板"):
            health_box = gr.Markdown()
            health_btn = gr.Button("🔄 刷新健康面板", variant="primary")
            health_btn.click(action_refresh_health, outputs=health_box)
            demo.load(action_refresh_health, outputs=health_box)

        # 首次加载自动刷新
        demo.load(action_refresh_status, outputs=[stats_box, feishu_box, status_text])

    return demo


def main() -> None:
    # 避免系统代理拦截 localhost 自检导致 Gradio 502
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        os.environ.pop(var, None)
    existing_no_proxy = os.environ.get("NO_PROXY", "")
    extra = "localhost,127.0.0.1,0.0.0.0"
    os.environ["NO_PROXY"] = (existing_no_proxy + "," + extra).strip(",") if existing_no_proxy else extra
    os.environ["no_proxy"] = os.environ["NO_PROXY"]

    demo = build_ui()
    port = int(os.getenv("GRADIO_SERVER_PORT", "7861"))
    host = os.getenv("GRADIO_SERVER_NAME", "127.0.0.1")
    demo.queue().launch(server_name=host, server_port=port, inbrowser=False, share=False, theme=gr.themes.Soft())


if __name__ == "__main__":
    main()
