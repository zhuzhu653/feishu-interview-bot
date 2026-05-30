from __future__ import annotations

import json
import html as html_lib
import os
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Config
from .llm_client import LLMClient, LLMConfig, LLMError
from .resume import extract_resume_text


JD_REPORT_FILENAME = "JD岗位匹配与面试作战计划.md"
JD_HISTORY_FILENAME = "JD岗位匹配历史.md"
JD_REPORT_DIR = "jd_reports"
JD_DOC_MAP_FILENAME = "jd_feishu_docs.json"
JD_FOLDER_ENV = "FEISHU_JD_FOLDER_TOKEN"
JD_FOLDER_URL_ENV = "FEISHU_JD_FOLDER_URL"
JD_FOLDER_NAME = "JD岗位作战计划"


@dataclass
class SearchItem:
    title: str
    url: str
    summary: str = ""
    extra: str = ""


def analyze_jd(
    config: Config,
    jd_text: str,
    role_title: str = "",
    feedback: str = "",
    sync_to_feishu: bool = False,
) -> str:
    jd_text = (jd_text or "").strip()
    role_title = (role_title or "").strip() or _guess_role_title(jd_text)
    feedback = (feedback or "").strip()
    if not jd_text:
        return "请先输入岗位 JD。"

    resume_text = extract_resume_text(config.root)
    keywords = extract_jd_keywords(jd_text + "\n" + feedback)
    query = build_search_query(role_title, keywords)
    try:
        github_items = search_github_repos(query, limit=6)
    except Exception:
        github_items = []
    try:
        arxiv_items = search_arxiv(query, limit=6)
    except Exception:
        arxiv_items = []
    try:
        nowcoder_items = search_nowcoder_interviews(role_title, query, limit=6)
    except Exception:
        nowcoder_items = []
    try:
        zhihu_items = search_bing_site(query + " 面经", "zhihu.com", limit=6)
    except Exception:
        zhihu_items = []
    try:
        xhs_items = search_bing_site(query + " 面经", "xiaohongshu.com", limit=6)
    except Exception:
        xhs_items = []
    try:
        bilibili_items = search_bing_site(query + " 面试", "bilibili.com", limit=6)
    except Exception:
        bilibili_items = []
    try:
        web_items = search_bing_web(query + " 面经 经验", limit=6)
    except Exception:
        web_items = []
    llm_section = build_llm_jd_section(config, jd_text, resume_text, role_title, keywords, feedback=feedback)
    report = render_jd_report(
        role_title=role_title,
        jd_text=jd_text,
        resume_text=resume_text,
        keywords=keywords,
        llm_section=llm_section,
        github_items=github_items,
        arxiv_items=arxiv_items,
        nowcoder_items=nowcoder_items,
        zhihu_items=zhihu_items,
        xhs_items=xhs_items,
        bilibili_items=bilibili_items,
        web_items=web_items,
        feedback=feedback,
    )
    path = write_jd_report(config, report, role_title=role_title)
    archive_path = role_report_path(config, role_title)
    suffix = [
        f"本地报告已写入：`{path}`",
        f"历史报告已追加：`{config.export_dir / JD_HISTORY_FILENAME}`",
        f"岗位独立报告：`{archive_path}`",
    ]
    if sync_to_feishu:
        try:
            feishu_result = sync_jd_report_to_feishu(config, role_title=role_title, content=report)
            suffix.append(f"飞书总历史：{feishu_result.get('history_url') or feishu_result.get('url', '')}")
            if feishu_result.get("role_url"):
                suffix.append(f"飞书岗位文档：{feishu_result['role_url']}")
        except Exception as exc:  # noqa: BLE001
            suffix.append(f"飞书写入失败：{type(exc).__name__}: {exc}")
    return report + "\n\n---\n\n" + "\n".join(f"- {item}" for item in suffix) + "\n"


def write_jd_report(config: Config, content: str, role_title: str = "") -> Path:
    config.export_dir.mkdir(parents=True, exist_ok=True)
    path = config.export_dir / JD_REPORT_FILENAME
    path.write_text(content, encoding="utf-8")
    history_path = config.export_dir / JD_HISTORY_FILENAME
    previous = history_path.read_text(encoding="utf-8", errors="ignore") if history_path.exists() else ""
    if previous:
        history_path.write_text(content + "\n\n---\n\n" + previous, encoding="utf-8")
    else:
        history_path.write_text(content, encoding="utf-8")
    role_path = role_report_path(config, role_title)
    role_path.parent.mkdir(parents=True, exist_ok=True)
    role_path.write_text(content, encoding="utf-8")
    return path


def role_report_path(config: Config, role_title: str) -> Path:
    slug = _slugify(role_title or "JD岗位")
    return config.export_dir / JD_REPORT_DIR / f"{slug}.md"


def sync_jd_report_to_feishu(config: Config, role_title: str = "", content: str | None = None) -> dict[str, str]:
    if config.feishu_backend != "lark-cli":
        raise RuntimeError("JD 飞书写入当前优先支持 FEISHU_BACKEND=lark-cli。")
    from . import feishu_lark

    history_path = config.export_dir / JD_HISTORY_FILENAME
    latest_path = config.export_dir / JD_REPORT_FILENAME
    source_path = history_path if history_path.exists() else latest_path
    if not source_path.exists():
        raise RuntimeError("还没有 JD 报告，请先生成。")
    history_content = source_path.read_text(encoding="utf-8")
    token = os.getenv("FEISHU_JD_DOC_ID", "").strip()
    folder_token = _ensure_jd_folder_token(config)
    token_folder = os.getenv("FEISHU_JD_DOC_FOLDER_TOKEN", "").strip()
    result: dict[str, str] = {}
    if token and token_folder == folder_token:
        feishu_lark.overwrite_docx(token, history_content)
        result.update({"history_token": token, "history_url": os.getenv("FEISHU_JD_URL", f"https://www.feishu.cn/docx/{token}"), "history_created": "false"})
    else:
        doc = feishu_lark.create_docx("JD岗位匹配与面试作战计划", history_content, folder_token)
        _persist_env_value(config.root / ".env", "FEISHU_JD_DOC_ID", doc.file_token)
        if doc.url:
            _persist_env_value(config.root / ".env", "FEISHU_JD_URL", doc.url)
        _persist_env_value(config.root / ".env", "FEISHU_JD_DOC_FOLDER_TOKEN", folder_token)
        result.update({"history_token": doc.file_token, "history_url": doc.url or f"https://www.feishu.cn/docx/{doc.file_token}", "history_created": "true"})

    if role_title and content:
        role_result = sync_jd_role_doc(config, role_title, content)
        result.update({f"role_{key}": value for key, value in role_result.items()})
    return result


def _ensure_jd_folder_token(config: Config) -> str:
    from . import feishu_lark
    folder_token = os.getenv(JD_FOLDER_ENV, "").strip()
    if not folder_token:
        parent_token = (config.feishu_kb_folder_token or config.feishu_folder_token or "").strip()
        folder_token = feishu_lark.ensure_folder(JD_FOLDER_NAME, parent_token=parent_token)
        _persist_env_value(config.root / ".env", JD_FOLDER_ENV, folder_token)
        _persist_env_value(config.root / ".env", JD_FOLDER_URL_ENV, _folder_url(folder_token))
    return folder_token


def _folder_url(folder_token: str) -> str:
    return f"https://www.feishu.cn/drive/folder/{folder_token}"


def sync_jd_role_doc(config: Config, role_title: str, content: str) -> dict[str, str]:
    """将 JD 分析报告写入 per-JD 子文件夹的 01-JD拆解与匹配.docx"""
    from . import feishu_lark
    doc_map = _load_jd_doc_map(config)
    slug = _slugify(role_title)
    entry = doc_map.get(slug, {})
    subfolder_token = _ensure_role_subfolder(config, role_title, doc_map)
    token = (entry.get("token") or "").strip()
    # 如果 token 存在且仍在同一子文件夹，覆盖
    if token and (entry.get("subfolder_token") or entry.get("folder_token")) == subfolder_token:
        feishu_lark.overwrite_docx(token, content)
        return {"token": token, "url": entry.get("url", f"https://www.feishu.cn/docx/{token}"), "created": "false"}
    doc = feishu_lark.create_docx(f"01-JD拆解与匹配-{role_title}", content, subfolder_token)
    entry.update({
        "title": role_title,
        "token": doc.file_token,
        "url": doc.url or f"https://www.feishu.cn/docx/{doc.file_token}",
        "subfolder_token": subfolder_token,
        "folder_token": subfolder_token,
    })
    doc_map[slug] = entry
    _save_jd_doc_map(config, doc_map)
    return {"token": doc.file_token, "url": entry["url"], "created": "true"}


def sync_resume_to_feishu(config: Config, role_title: str, content: str) -> dict[str, str]:
    """将定制简历写入 per-JD 子文件夹的 02-定制简历.docx"""
    from . import feishu_lark
    doc_map = _load_jd_doc_map(config)
    slug = _slugify(role_title)
    entry = doc_map.get(slug, {})
    subfolder_token = _ensure_role_subfolder(config, role_title, doc_map)
    resume_token = (entry.get("resume_token") or "").strip()
    if resume_token and (entry.get("subfolder_token") or entry.get("folder_token")) == subfolder_token:
        feishu_lark.overwrite_docx(resume_token, content)
        return {"token": resume_token, "url": entry.get("resume_url", f"https://www.feishu.cn/docx/{resume_token}"), "created": "false"}
    doc = feishu_lark.create_docx(f"02-定制简历-{role_title}", content, subfolder_token)
    entry.update({
        "title": role_title,
        "resume_token": doc.file_token,
        "resume_url": doc.url or f"https://www.feishu.cn/docx/{doc.file_token}",
        "subfolder_token": subfolder_token,
        "folder_token": subfolder_token,
    })
    doc_map[slug] = entry
    _save_jd_doc_map(config, doc_map)
    return {"token": doc.file_token, "url": entry["resume_url"], "created": "true"}


def sync_project_doc_to_feishu(config: Config, role_title: str, content: str) -> dict[str, str]:
    """将项目深度分析写入 per-JD 子文件夹的 03-项目深度分析.docx"""
    from . import feishu_lark
    doc_map = _load_jd_doc_map(config)
    slug = _slugify(role_title)
    entry = doc_map.get(slug, {})
    subfolder_token = _ensure_role_subfolder(config, role_title, doc_map)
    project_token = (entry.get("project_token") or "").strip()
    if project_token and (entry.get("subfolder_token") or entry.get("folder_token")) == subfolder_token:
        feishu_lark.overwrite_docx(project_token, content)
        return {"token": project_token, "url": entry.get("project_url", f"https://www.feishu.cn/docx/{project_token}"), "created": "false"}
    doc = feishu_lark.create_docx(f"03-项目深度分析-{role_title}", content, subfolder_token)
    entry.update({
        "title": role_title,
        "project_token": doc.file_token,
        "project_url": doc.url or f"https://www.feishu.cn/docx/{doc.file_token}",
        "subfolder_token": subfolder_token,
        "folder_token": subfolder_token,
    })
    doc_map[slug] = entry
    _save_jd_doc_map(config, doc_map)
    return {"token": doc.file_token, "url": entry["project_url"], "created": "true"}


def _ensure_role_subfolder(config: Config, role_title: str, doc_map: dict | None = None) -> str:
    """确保 per-JD 子文件夹存在，返回子文件夹 token。"""
    from . import feishu_lark
    if doc_map is None:
        doc_map = _load_jd_doc_map(config)
    slug = _slugify(role_title)
    entry = doc_map.get(slug, {})
    # 已有 subfolder_token 直接返回
    subfolder_token = (entry.get("subfolder_token") or "").strip()
    if subfolder_token:
        return subfolder_token
    # 列出 K1YS 子文件夹，尝试匹配
    k1ys_token = _ensure_jd_folder_token(config)
    try:
        result = feishu_lark._run(["drive", "files", "list", "--params",
                                   json.dumps({"folder_token": k1ys_token, "page_size": 50}), "--page-all"])
        files = result.get("data", {}).get("files", [])
        # 匹配：文件夹名包含 role_title 的关键部分
        for f in files:
            if f.get("type") != "folder":
                continue
            fname = f.get("name", "")
            # 去掉数字前缀 "01_" 匹配
            name_part = re.sub(r"^\d+_", "", fname)
            if name_part == role_title or _slugify(name_part) == slug:
                subfolder_token = f["token"]
                entry["subfolder_token"] = subfolder_token
                entry["folder_token"] = subfolder_token
                doc_map[slug] = entry
                _save_jd_doc_map(config, doc_map)
                return subfolder_token
    except Exception:
        pass
    # 找不到 → 创建新子文件夹
    next_num = _next_subfolder_number(config)
    folder_name = f"{next_num:02d}_{role_title}"
    subfolder_token = feishu_lark.ensure_folder(folder_name, parent_token=k1ys_token)
    entry.update({"title": role_title, "subfolder_token": subfolder_token, "folder_token": subfolder_token})
    doc_map[slug] = entry
    _save_jd_doc_map(config, doc_map)
    return subfolder_token


def _next_subfolder_number(config: Config) -> int:
    """计算下一个子文件夹编号。"""
    doc_map = _load_jd_doc_map(config)
    # 从已有 subfolder entries 推断最大编号
    max_num = 0
    from . import feishu_lark
    k1ys_token = _ensure_jd_folder_token(config)
    try:
        result = feishu_lark._run(["drive", "files", "list", "--params",
                                   json.dumps({"folder_token": k1ys_token, "page_size": 50}), "--page-all"])
        files = result.get("data", {}).get("files", [])
        for f in files:
            if f.get("type") == "folder":
                m = re.match(r"^(\d+)_", f.get("name", ""))
                if m:
                    max_num = max(max_num, int(m.group(1)))
    except Exception:
        max_num = len(doc_map)
    return max_num + 1


def _load_jd_doc_map(config: Config) -> dict[str, dict[str, str]]:
    path = config.data_dir / JD_DOC_MAP_FILENAME
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_jd_doc_map(config: Config, data: dict[str, dict[str, str]]) -> None:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    (config.data_dir / JD_DOC_MAP_FILENAME).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _slugify(value: str) -> str:
    value = re.sub(r"[\\/:*?\"<>|\s]+", "-", (value or "JD岗位").strip())
    value = value.strip("-.") or "JD岗位"
    return value[:80]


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
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def extract_jd_keywords(jd_text: str) -> list[str]:
    dictionary = [
        "LLM", "大语言模型", "RAG", "Agent", "AI Search", "搜索", "推荐", "召回", "排序", "重排",
        "VAE", "GAN", "Diffusion", "扩散模型", "生成模型", "视频生成", "视频VAE", "视频编解码",
        "视频压缩", "图像压缩", "高保真重建", "隐空间", "表征学习", "计算机视觉", "CVPR", "ICCV", "ECCV", "NeurIPS", "ICLR",
        "CTR", "CVR", "DeepFM", "DIN", "Transformer", "RoPE", "GQA", "MoE", "SFT", "DPO",
        "PPO", "GRPO", "RLHF", "LoRA", "vLLM", "KV Cache", "FlashAttention", "量化", "蒸馏",
        "PyTorch", "TensorFlow", "CUDA", "Triton", "DeepSpeed", "ZeRO", "分布式训练", "微调",
        "Embedding", "rerank", "BM25", "向量检索", "Milvus", "Faiss", "Elasticsearch", "A/B", "SQL",
        "特征工程", "数据分析", "MLOps", "模型部署", "推理优化", "多模态", "Qwen", "LLaMA",
    ]
    found: list[str] = []
    text_lower = jd_text.lower()
    compact_text_lower = re.sub(r"\s+", "", jd_text).lower()
    for item in dictionary:
        item_lower = item.lower()
        compact_item_lower = re.sub(r"\s+", "", item_lower)
        if (item_lower in text_lower or compact_item_lower in compact_text_lower) and item not in found:
            found.append(item)
    english_tokens = re.findall(r"\b[A-Za-z][A-Za-z0-9_+.-]{2,}\b", jd_text)
    for token in english_tokens:
        token_lower = token.lower()
        if token_lower in {"and", "the", "with", "for", "job", "base", "plus", "good", "email", "mail", "com", "inc", "lipandeng", "alibaba-inc"}:
            continue
        if "." in token and token_lower == token:
            continue
        if token not in found:
            found.append(token)
        if len(found) >= 24:
            break
    return found[:24]


def build_search_query(role_title: str, keywords: list[str]) -> str:
    core = [role_title] if role_title else []
    noisy = {"邮箱", "邮件", "实习", "姓名"}
    aliases = {
        "扩散模型": "Diffusion",
        "生成模型": "generative model",
        "视频生成": "video generation",
        "视频VAE": "video VAE",
        "视频编解码": "video codec",
        "视频压缩": "video compression",
        "图像压缩": "image compression",
        "高保真重建": "high fidelity reconstruction",
        "隐空间": "latent space",
        "表征学习": "representation learning",
        "计算机视觉": "computer vision",
        "数据分析": "data analysis",
    }
    for keyword in keywords:
        if keyword in noisy or "@" in keyword:
            continue
        if "." in keyword and keyword.lower() == keyword:
            continue
        core.append(keyword)
        alias = aliases.get(keyword)
        if alias:
            core.append(alias)
    if not core:
        return "LLM interview RAG recommender system"
    result = []
    for item in core:
        if item not in result:
            result.append(item)
    return " ".join(result[:14])


def build_llm_jd_section(
    config: Config,
    jd_text: str,
    resume_text: str,
    role_title: str,
    keywords: list[str],
    feedback: str = "",
) -> str:
    if not config.llm_api_key:
        return build_fallback_match_section(jd_text, resume_text, role_title, keywords)

    prompt = f"""你要帮我基于简历和岗位 JD 生成面试准备报告。请严格用 Markdown 输出，术语必须准确，逻辑清晰，不能空泛。

岗位名称：{role_title or '未明确'}

JD：
{jd_text[:7000]}

我的简历文本：
{resume_text[:7000] if resume_text else '未找到简历文本'}

已抽取关键词：{', '.join(keywords) or '无'}

用户追问/重写要求：
{feedback or '无'}

请输出以下部分：
1. 匹配度判断：给出 0-100 分，并说明评分依据。
2. 简历 & JD 匹配点：按「强匹配 / 可迁移匹配 / 明显短板」分点写。
3. 自我介绍：一段 60-90 秒口播稿，包含个人基本信息、对岗位理解、匹配点，术语专业无错误。
4. JD 技术栈拆解：知识点、工程能力、项目能力、面试可能追问。
5. 7 天补齐计划：每天 3-5 个具体动作。
6. 面试官可能会问的 10 个问题，以及回答方向。
"""
    try:
        client = LLMClient(LLMConfig(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            model=config.llm_model,
            timeout=max(config.llm_timeout, 180),
        ))
        return client.chat(
            prompt=prompt,
            system="你是资深 AI/算法岗位面试官，擅长 JD 拆解、简历匹配和面试训练。",
            model=config.llm_model,
            max_tokens=6000,
            temperature=0.2,
        )
    except LLMError as exc:
        return build_fallback_match_section(jd_text, resume_text, role_title, keywords, error=str(exc))


def build_fallback_match_section(
    jd_text: str,
    resume_text: str,
    role_title: str,
    keywords: list[str],
    error: str = "",
) -> str:
    resume_lower = (resume_text or "").lower()
    matched = [kw for kw in keywords if kw.lower() in resume_lower]
    missing = [kw for kw in keywords if kw not in matched]
    score = int(45 + min(40, len(matched) * 5)) if keywords else 50
    lines = [
        "## 1. JD 与简历匹配度（启发式 fallback）",
        "",
    ]
    if error:
        lines.append(f"> LLM 生成失败，以下为启发式分析：{error}")
        lines.append("")
    lines.extend([
        f"- 岗位：{role_title or '未明确'}",
        f"- 估计匹配度：{min(score, 90)}/100",
        f"- 命中关键词：{', '.join(matched) if matched else '暂未从简历中直接命中'}",
        f"- 待补关键词：{', '.join(missing[:12]) if missing else '暂无明显短板'}",
        "",
        "## 2. 自我介绍草稿",
        "",
        "我具备 LLM 应用、RAG/Agent、后训练、推荐/搜推广和工程落地相关项目经验。对这个岗位的理解是：不仅要掌握模型结构和算法原理，还要能把检索、排序、评测、推理优化和业务指标串成可落地的系统。结合我的经历，我可以重点强调已有项目中的数据构造、模型调优、评测指标和工程部署经验；同时针对 JD 中未充分覆盖的技术栈，提前补齐论文、代码实现和面试追问。",
        "",
        "## 3. 待补齐方向",
        "",
    ])
    for kw in missing[:10]:
        lines.append(f"- {kw}: 查资料、补项目表达、准备 1 个面试追问。")
    return "\n".join(lines)


def search_github_repos(query: str, limit: int = 6) -> list[SearchItem]:
    queries = [query]
    ascii_terms = " ".join(re.findall(r"\b[A-Za-z][A-Za-z0-9_+.-]{2,}\b", query))
    if ascii_terms and ascii_terms != query:
        queries.append(ascii_terms)
    queries.extend(domain_search_fallbacks(query))
    if is_llm_query(query):
        queries.append("LLM RAG Agent LoRA PyTorch")

    seen: set[str] = set()
    for candidate in queries:
        if candidate in seen:
            continue
        seen.add(candidate)
        items = _search_github_repos_once(candidate, limit=limit)
        if items:
            return items
    return []


def _search_github_repos_once(query: str, limit: int) -> list[SearchItem]:
    global _SSL_CTX
    if _SSL_CTX is None:
        _SSL_CTX = _get_ssl_context()
    encoded = urllib.parse.urlencode({"q": query, "sort": "stars", "order": "desc", "per_page": str(limit)})
    url = f"https://api.github.com/search/repositories?{encoded}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "llm-interview-kb"})
    try:
        with urllib.request.urlopen(req, timeout=8, context=_SSL_CTX) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return []
    items = []
    for repo in payload.get("items", [])[:limit]:
        items.append(SearchItem(
            title=repo.get("full_name", ""),
            url=repo.get("html_url", ""),
            summary=repo.get("description") or "",
            extra=f"stars={repo.get('stargazers_count', 0)} language={repo.get('language') or '-'}",
        ))
    return items


def search_arxiv(query: str, limit: int = 6) -> list[SearchItem]:
    queries = [query]
    ascii_terms = " ".join(re.findall(r"\b[A-Za-z][A-Za-z0-9_+.-]{2,}\b", query))
    if ascii_terms and ascii_terms != query:
        queries.append(ascii_terms)
    queries.extend(domain_search_fallbacks(query))
    if is_llm_query(query):
        queries.append("LLM RAG Agent LoRA")
    seen: set[str] = set()
    for candidate in queries:
        if candidate in seen:
            continue
        seen.add(candidate)
        items = _search_arxiv_once(candidate, limit=limit)
        if items:
            return items
    return []


def domain_search_fallbacks(query: str) -> list[str]:
    text = query.lower()
    fallbacks: list[str] = []
    if any(term in text for term in ["vae", "diffusion", "gan", "codec", "compression", "video generation", "latent"]):
        fallbacks.extend([
            "diffusion video generation",
            "video compression neural codec",
            "video autoencoder",
            "variational autoencoder",
            "latent video generation",
            "video tokenizer reconstruction",
        ])
    if any(term in text for term in ["rag", "agent", "llm", "rerank", "embedding"]):
        fallbacks.append("LLM RAG Agent retrieval rerank embedding")
    return fallbacks


def is_llm_query(query: str) -> bool:
    text = query.lower()
    return any(term in text for term in ["llm", "大语言模型", "rag", "agent", "sft", "lora", "embedding", "rerank"])


def build_arxiv_query(query: str) -> str:
    terms = re.findall(r"[A-Za-z][A-Za-z0-9_+-]{2,}", query)
    stopwords = {"and", "the", "for", "with", "model", "models", "high", "fidelity"}
    selected: list[str] = []
    selected_lower: set[str] = set()
    for term in terms:
        lower = term.lower()
        if lower in stopwords or lower in selected_lower:
            continue
        selected.append(term)
        selected_lower.add(lower)
        if len(selected) >= 5:
            break
    if not selected:
        return urllib.parse.quote(f"all:{query}")
    expression = "+AND+".join(f"all:{term}" for term in selected)
    return urllib.parse.quote(expression, safe=":+")


def _search_arxiv_once(query: str, limit: int) -> list[SearchItem]:
    global _SSL_CTX
    if _SSL_CTX is None:
        _SSL_CTX = _get_ssl_context()
    arxiv_query = build_arxiv_query(query)
    url = f"https://export.arxiv.org/api/query?search_query={arxiv_query}&start=0&max_results={limit}&sortBy=relevance&sortOrder=descending"
    try:
        with urllib.request.urlopen(url, timeout=12, context=_SSL_CTX) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
    except Exception:
        return []
    ns = {"atom": "http://www.w3.org/2005/Atom"}
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    items: list[SearchItem] = []
    for entry in root.findall("atom:entry", ns)[:limit]:
        title = " ".join((entry.findtext("atom:title", default="", namespaces=ns) or "").split())
        summary = " ".join((entry.findtext("atom:summary", default="", namespaces=ns) or "").split())
        link = ""
        for link_node in entry.findall("atom:link", ns):
            if link_node.attrib.get("type") == "text/html" or not link:
                link = link_node.attrib.get("href", link)
        published = entry.findtext("atom:published", default="", namespaces=ns) or ""
        items.append(SearchItem(title=title, url=link, summary=summary[:800], extra=published[:10]))
    return items


def search_nowcoder_interviews(role_title: str, query: str, limit: int = 6) -> list[SearchItem]:
    candidates = []
    role_title = (role_title or "").strip()
    if role_title:
        candidates.extend([f"{role_title} 面经", f"{role_title} 面试经验"])
    query_lower = query.lower()
    if any(term in query_lower for term in ["vae", "diffusion", "gan", "video", "视频", "压缩", "视觉"]):
        candidates.extend([
            "视频生成 算法 面经",
            "AIGC 算法 面经",
            "计算机视觉 算法 面经",
            "多模态 算法 面经",
        ])
    candidates.extend(["大模型算法工程师 面经", "算法工程师 面经", query])
    seen: set[str] = set()
    results: list[SearchItem] = []
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        for item in search_nowcoder(candidate, limit=limit):
            if item.url not in {x.url for x in results}:
                results.append(item)
            if len(results) >= limit:
                return results
    return results


def search_nowcoder(query: str, limit: int = 6) -> list[SearchItem]:
    encoded = urllib.parse.quote(query)
    urls = [f"https://www.nowcoder.com/search/all?query={encoded}"]
    for url in urls:
        html = _request_text(url, timeout=15)
        if not html:
            continue
        items = _parse_links(
            html,
            base_url="https://www.nowcoder.com",
            limit=limit,
            href_keywords=("/discuss/",),
        )
        if items:
            return items
    return []


def search_bing_site(query: str, site: str, limit: int = 6) -> list[SearchItem]:
    # site: operator unreliable from some networks; use site name as keyword
    # and filter results by domain
    site_short = site.replace("www.", "").split(".")[0]  # zhihu, xiaohongshu, bilibili
    items = search_bing_web(f"{site_short} {query}", limit=limit * 2)
    # Only return results actually from the target site (off-site results are noise)
    on_site = [i for i in items if site in i.url]
    return on_site[:limit]


def search_bing_web(query: str, limit: int = 6) -> list[SearchItem]:
    encoded = urllib.parse.quote_plus(query, safe=':')
    html = _request_text(f"https://www.bing.com/search?q={encoded}", timeout=15)
    if not html:
        return []
    items: list[SearchItem] = []
    # Domains that never contain useful interview content
    _BLACKLIST_DOMAINS = (
        "microsoft.com", "apps.apple.com", "play.google.com",
        "app.mi.com", "wandoujia.com", "pc6.com", "downza.cn",
        "zhipin.com", "boss直聘", "liepin.com", "lagou.com",
    )
    # Extract each b_algo block individually
    block_pattern = re.compile(r'<li[^>]*class="[^"]*b_algo[^"]*"[^>]*>(.*?)</li>', re.S | re.I)
    for block_match in block_pattern.finditer(html):
        block = block_match.group(1)
        # Prefer link inside <h2> (the actual title), fall back to first <a href>
        h2_match = re.search(r'<h2[^>]*>.*?<a\s[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', block, re.S | re.I)
        if h2_match:
            url = html_lib.unescape(h2_match.group(1))
            title = _clean_html(h2_match.group(2))
        else:
            link_match = re.search(r'<a\s[^>]*?href="([^"]+)"[^>]*>(.*?)</a>', block, re.S | re.I)
            if not link_match:
                continue
            url = html_lib.unescape(link_match.group(1))
            title = _clean_html(link_match.group(2))
        desc_match = re.search(r"<p[^>]*>(.*?)</p>", block, flags=re.S | re.I)
        summary = _clean_html(desc_match.group(1)) if desc_match else ""
        if title and url.startswith("http"):
            if not any(bd in url for bd in _BLACKLIST_DOMAINS):
                items.append(SearchItem(title=title, url=url, summary=summary))
        if len(items) >= limit:
            break
    return _dedupe_items(items)[:limit]


def _get_ssl_context():
    """Return an SSL context with proper CA certificates."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
        ctx.load_default_certs()
        return ctx


_SSL_CTX = None


def _request_text(url: str, timeout: int = 20) -> str:
    global _SSL_CTX
    if _SSL_CTX is None:
        _SSL_CTX = _get_ssl_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Safari/537.36 Edg/124.0.0.0",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_SSL_CTX) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="ignore")
    except Exception:
        return ""


def _parse_links(html: str, base_url: str, limit: int, href_keywords: tuple[str, ...]) -> list[SearchItem]:
    items: list[SearchItem] = []
    for href, title_html in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html, flags=re.S | re.I):
        if not any(key in href for key in href_keywords):
            continue
        title = _clean_html(title_html)
        if not title or len(title) < 4:
            continue
        url = urllib.parse.urljoin(base_url, html_lib.unescape(href))
        items.append(SearchItem(title=title[:120], url=url, summary="牛客站内搜索结果"))
        if len(items) >= limit * 2:
            break
    return _dedupe_items(items)[:limit]


def _clean_html(text: str) -> str:
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _dedupe_items(items: list[SearchItem]) -> list[SearchItem]:
    result: list[SearchItem] = []
    seen: set[str] = set()
    for item in items:
        key = item.url.split("#", 1)[0]
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def render_jd_report(
    *,
    role_title: str,
    jd_text: str,
    resume_text: str,
    keywords: list[str],
    llm_section: str,
    github_items: list[SearchItem],
    arxiv_items: list[SearchItem],
    nowcoder_items: list[SearchItem],
    zhihu_items: list[SearchItem],
    xhs_items: list[SearchItem] | None = None,
    bilibili_items: list[SearchItem] | None = None,
    web_items: list[SearchItem],
    feedback: str = "",
) -> str:
    query = build_search_query(role_title, keywords)
    now = datetime.now().isoformat(timespec="seconds")
    lines = [
        f"# JD 岗位匹配与面试作战计划 - {role_title or '未命名岗位'}",
        "",
        f"- 生成时间：{now}",
        f"- 搜索 query：`{query}`",
        f"- 简历文本：{'已读取' if resume_text else '未读取到，请检查根目录简历文件'}",
    ]
    if feedback:
        lines.append(f"- 本轮追问/重写要求：{feedback}")
    lines.extend([
        "",
        "## A. LLM 匹配分析与自我介绍",
        "",
        llm_section.strip(),
        "",
        "## B. JD 关键词与学习地图",
        "",
    ])
    if keywords:
        lines.extend(f"- {kw}" for kw in keywords)
    else:
        lines.append("- 未自动抽取到明显关键词，请在岗位名称或 JD 中补充技术栈。")
    lines.extend([
        "",
        "## C. GitHub 参考项目",
        "",
    ])
    if github_items:
        for item in github_items:
            lines.extend([
                f"### [{item.title}]({item.url})",
                "",
                f"- {item.extra}",
                f"- 概览：{item.summary or '无描述'}",
                "- 用法建议：看 README、examples、issues，把和 JD 相关的工程能力整理成面试表达。",
                "",
            ])
    else:
        lines.append("> GitHub 搜索暂未返回结果；可以用下方搜索链接手动扩展。\n")
    lines.extend([
        "## D. arXiv 论文与分析入口",
        "",
    ])
    if arxiv_items:
        for item in arxiv_items:
            lines.extend([
                f"### [{item.title}]({item.url})",
                "",
                f"- 时间：{item.extra or '-'}",
                f"- 概览：{item.summary or '-'}",
                "- 分析建议：重点看 problem setting、method、实验指标、和 JD 技术栈的对应关系。",
                "",
            ])
    else:
        lines.append("> arXiv 搜索暂未返回结果；可能是网络或 query 过窄。\n")
    lines.extend(["## E. 面经搜索结果与入口", ""])
    lines.append("### 小红书搜索结果")
    lines.append("")
    if xhs_items:
        lines.extend(_render_search_items(xhs_items))
    else:
        lines.append("> 小红书搜索暂未返回可解析结果，可用下方关键词手动搜索：")
    lines.append("")
    lines.append("**小红书面经关键词**：")
    lines.append("")
    for keyword in build_jd_interview_keywords(role_title, jd_text, keywords=keywords):
        encoded = urllib.parse.quote(keyword)
        lines.append(f"- [{keyword}](https://www.xiaohongshu.com/search_result?keyword={encoded})")
    lines.append("")
    lines.append("### B站视频搜索结果")
    lines.append("")
    if bilibili_items:
        lines.extend(_render_search_items(bilibili_items))
    else:
        lines.append("> B站搜索暂未返回可解析结果。")
    lines.append("")
    lines.append("### 牛客搜索结果")
    lines.append("")
    if nowcoder_items:
        lines.extend(_render_search_items(nowcoder_items))
    else:
        lines.append("> 牛客页面可能需要浏览器登录或动态渲染，已保留站内搜索入口。")
    lines.append("")
    lines.append("### 知乎搜索结果")
    lines.append("")
    if zhihu_items:
        lines.extend(_render_search_items(zhihu_items))
    else:
        lines.append("> 知乎搜索暂未返回可解析结果，已保留站内搜索入口。")
    lines.extend(["", "## F. 联网补充信息", ""])
    if web_items:
        lines.extend(_render_search_items(web_items))
    else:
        lines.append("> 通用联网搜索暂未返回可解析结果，请用下方组合搜索入口继续扩展。")
    lines.extend(["", "## G. 手动搜索入口", ""])
    for title, url in build_manual_search_links(role_title, keywords).items():
        lines.append(f"- [{title}]({url})")
    lines.extend([
        "",
        "## H. 模糊需求规划：还应该补什么",
        "",
        "1. 公司/部门业务：搜索公司技术博客、招聘官网、业务产品，判断 JD 背后的真实场景。",
        "2. 岗位同类面经：小红书、牛客、知乎按 `公司 + 岗位 + 面经` 搜索，整理高频追问。",
        "3. 技术栈验证：每个 JD 关键词至少准备 1 个定义、1 个项目例子、1 个常见坑。",
        "4. 工程能力证据：为部署、评测、数据处理、监控、A/B、成本优化各准备一个可讲案例。",
        "5. 简历改写：把强匹配项放到项目 bullet 前半句，短板不要硬写，改成准备计划。",
        "",
        "## I. 原始 JD",
        "",
        "```text",
        jd_text.strip(),
        "```",
        "",
    ])
    return "\n".join(lines)


def _render_search_items(items: list[SearchItem]) -> list[str]:
    lines: list[str] = []
    for item in items:
        lines.append(f"- [{item.title}]({item.url})")
        if item.summary:
            lines.append(f"  - 概览：{item.summary[:300]}")
        if item.extra:
            lines.append(f"  - 备注：{item.extra}")
    return lines


def build_jd_interview_keywords(role_title: str, jd_text: str, keywords: list[str] | None = None) -> list[str]:
    keywords = keywords or extract_jd_keywords(jd_text)
    role_title = (role_title or _guess_role_title(jd_text)).strip()
    tech = " ".join(keywords[:4])
    candidates = [
        f"{role_title} 面经",
        f"{role_title} 面试经验",
        f"{role_title} 一面 二面",
        f"{role_title} 技术面",
        f"{role_title} {tech} 面经".strip(),
        f"{tech} 面试题".strip(),
    ]
    result: list[str] = []
    for item in candidates:
        item = re.sub(r"\s+", " ", item).strip()
        if item and item not in result:
            result.append(item)
    return result[:6]


def build_manual_search_links(role_title: str, keywords: list[str]) -> dict[str, str]:
    query = " ".join([role_title] + keywords[:6]).strip() or "LLM 算法 面经"
    encoded = urllib.parse.quote(query)
    return {
        "小红书搜索": f"https://www.xiaohongshu.com/search_result?keyword={encoded}",
        "知乎搜索": f"https://www.zhihu.com/search?type=content&q={encoded}",
        "牛客搜索": f"https://www.nowcoder.com/search/all?query={encoded}",
        "GitHub 搜索": f"https://github.com/search?q={encoded}&type=repositories",
        "arXiv 搜索": f"https://arxiv.org/search/?query={encoded}&searchtype=all",
        "Google/Bing 组合搜索": f"https://www.bing.com/search?q={encoded}%20%E9%9D%A2%E7%BB%8F%20JD%20%E6%8A%80%E6%9C%AF%E6%A0%88",
    }


def _guess_role_title(jd_text: str) -> str:
    for line in jd_text.splitlines()[:12]:
        line = line.strip(" #：:")
        if 2 <= len(line) <= 40 and any(x in line for x in ("算法", "工程师", "LLM", "推荐", "搜索", "Agent")):
            return line
    return "JD 岗位"


def generate_tailored_resume(
    config: Config,
    jd_text: str,
    role_title: str = "",
    github_items: list[SearchItem] | None = None,
) -> str:
    """根据JD+简历+GitHub项目信息，用LLM生成定制化简历项目描述。

    流程参考简历项目丰富.md：
    1. 从JD提取关键词
    2. 搜索匹配的GitHub项目
    3. 用LLM理解项目并生成STAR法则简历描述
    """
    role_title = (role_title or "").strip() or _guess_role_title(jd_text)
    resume_text = extract_resume_text(config.root)
    keywords = extract_jd_keywords(jd_text)
    query = build_search_query(role_title, keywords)

    if github_items is None:
        try:
            github_items = search_github_repos(query, limit=6)
        except Exception:
            github_items = []

    # 构建GitHub项目信息
    github_info = ""
    if github_items:
        github_info = "\n".join(
            f"- [{item.title}]({item.url}): {item.summary} ({item.extra})"
            for item in github_items[:5]
        )

    prompt = f"""你是一位资深简历优化顾问，帮助求职者根据目标JD定制简历。

## 任务
根据以下信息，为求职者生成3-4个适配JD的项目描述（每个4-5行bullet point），使用STAR法则（Situation-Task-Action-Result），必须包含量化指标。

## 目标岗位
- 岗位名称：{role_title}
- JD关键词：{', '.join(keywords)}

## JD原文（关键段落）
{jd_text[:3000]}

## 求职者当前简历
{resume_text[:4000] if resume_text else '未找到简历文本，请基于JD和GitHub项目生成通用版本'}

## 参考GitHub项目（可选用作项目基础）
{github_info or '无搜索结果'}

## 输出要求
1. 生成3-4个项目描述，每个项目：
   - 项目名称（简洁有力，8字以内）
   - 4-5行bullet point，每行格式：动词开头+具体做了什么+量化结果
   - STAR法则：情境、任务、行动、结果缺一不可
   - 必须包含至少2个量化指标（如准确率提升X%、延迟降低Y%、处理N条数据等）
2. 前1-2个项目基于求职者现有简历中最匹配的项目重写（如果有简历）
3. 后1-2个项目可基于GitHub开源项目改编（标明参考来源）
4. 技术栈必须与JD强关联
5. 最后给出一段"简历适配度分析"：哪些点是强匹配、哪些需要面试时圆回来

## 格式
输出纯Markdown，项目描述用二级标题，bullet用 - 开头。
"""

    if not config.llm_api_key:
        return f"## 简历定制化（未配置LLM）\n\n需要配置 LLM_API_KEY 才能生成。\n\n关键词：{', '.join(keywords)}\n\n推荐参考项目：\n{github_info}"

    try:
        client = LLMClient(LLMConfig(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            model=config.llm_model,
            timeout=max(config.llm_timeout, 180),
        ))
        result = client.chat(
            prompt=prompt,
            system="你是资深简历优化顾问，擅长将技术项目经历改写为面试导向的STAR格式描述。输出必须量化、具体、可追问。",
            model=config.llm_model,
            max_tokens=4000,
            temperature=0.3,
        )
        header = f"# 定制简历 - {role_title}\n\n生成时间：{datetime.now().isoformat(timespec='seconds')}\n\n"
        return header + result
    except LLMError as exc:
        return f"## 简历定制化失败\n\nLLM错误：{exc}\n\n关键词：{', '.join(keywords)}\n\n推荐参考项目：\n{github_info}"
