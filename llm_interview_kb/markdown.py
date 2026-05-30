from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path


# 14 份知识库文档定义（按 task.md 28 天学习路径 + 横向赛道组织）。
DOC_TITLES: dict[str, str] = {
    "index":          "目录索引",
    "raw":            "面经原文库",
    "qa_basics":      "解析-Python与Transformer基础",
    "qa_model":       "解析-LLM模型结构-NTP-RoPE-GQA-MoE",
    "qa_training":    "解析-训练-SFT-LoRA-RL-分布式",
    "qa_inference":   "解析-推理与部署-vLLM-KVCache-量化",
    "qa_agent_rag":   "解析-Agent与RAG",
    "qa_recsys":      "解析-搜广推与生成式推荐",
    "leetcode":       "手撕题库",
    "projects":       "项目追问库",
    "study":          "简历差距与学习计划",
    "daily":          "每日早报",
    "single_link_index": "单链接解析索引",
    "single_link":    "单链接解读库",
}


# extract.classify_tags 的标签 -> 文档 key
CATEGORY_TO_DOC: dict[str, str] = {
    "LLM基础":      "qa_basics",
    "后训练/RLHF":  "qa_training",
    "推理部署":     "qa_inference",
    "RAG/AI搜索":   "qa_agent_rag",
    "生成式推荐":   "qa_recsys",
    "项目追问":     "projects",
    "手撕算法":     "leetcode",
    "力扣/手撕":    "leetcode",
}


def route_question_to_doc(category: str, tags: list[str], leetcode_id: str) -> str:
    if leetcode_id:
        return "leetcode"
    if category and category in CATEGORY_TO_DOC:
        return CATEGORY_TO_DOC[category]
    for tag in tags:
        if tag in CATEGORY_TO_DOC:
            return CATEGORY_TO_DOC[tag]
    return "qa_basics"


def write_exports(
    export_dir: Path,
    stats: dict[str, int],
    posts: list[sqlite3.Row],
    questions: list[sqlite3.Row],
    resume_plan: str,
) -> dict[str, Path]:
    export_dir.mkdir(parents=True, exist_ok=True)

    bucket_keys = ("qa_basics", "qa_model", "qa_training", "qa_inference",
                   "qa_agent_rag", "qa_recsys", "leetcode", "projects")
    buckets: dict[str, list[sqlite3.Row]] = {key: [] for key in bucket_keys}
    for q in questions:
        tags = json.loads(q["tags_json"] or "[]")
        target = route_question_to_doc(q["category"] or "", tags, q["leetcode_id"] or "")
        buckets.setdefault(target, []).append(q)

    single_link_posts = [p for p in posts if (p["keyword"] or "") in {"single-link", "video-link"}]

    docs: dict[str, str] = {
        "index":        render_index(stats),
        "raw":          render_raw_posts(posts),
        "qa_basics":    render_questions(DOC_TITLES["qa_basics"],    buckets["qa_basics"]),
        "qa_model":     render_questions(DOC_TITLES["qa_model"],     buckets["qa_model"]),
        "qa_training":  render_questions(DOC_TITLES["qa_training"],  buckets["qa_training"]),
        "qa_inference": render_questions(DOC_TITLES["qa_inference"], buckets["qa_inference"]),
        "qa_agent_rag": render_questions(DOC_TITLES["qa_agent_rag"], buckets["qa_agent_rag"]),
        "qa_recsys":    render_questions(DOC_TITLES["qa_recsys"],    buckets["qa_recsys"]),
        "leetcode":     render_leetcode(buckets["leetcode"]),
        "projects":     render_projects(buckets["projects"]),
        "study":        resume_plan,
        "daily":        render_daily(stats, posts, questions),
        "single_link_index": render_single_link_index(single_link_posts, questions),
        "single_link":  render_single_link(single_link_posts),
    }

    paths: dict[str, Path] = {}
    for key, content in docs.items():
        path = export_dir / f"{DOC_TITLES[key]}.md"
        # 移除孤立代理对（xhs/抖音抓到的异常 emoji 字符），避免 utf-8 写入失败
        safe = "".join(ch for ch in (content or "") if not (0xD800 <= ord(ch) <= 0xDFFF))
        path.write_text(safe, encoding="utf-8")
        paths[key] = path
    return paths


# ---------------- 各文档渲染 ----------------

def render_index(stats: dict[str, int]) -> str:
    lines = [
        "# 目录索引",
        "",
        f"- 更新时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 已采集帖子：{stats.get('posts', 0)}",
        f"- 已抽取题目：{stats.get('questions', 0)}",
        f"- 力扣/手撕题：{stats.get('leetcode', 0)}",
        "",
        "## 知识库文档导航",
        "",
        "| # | 文档 | 用途 |",
        "| - | ---- | ---- |",
        "| 1 | 面经原文库 | 所有平台采集到的原始面经 |",
        "| 2 | 解析-Python与Transformer基础 | 对应 28 天 step1-2 |",
        "| 3 | 解析-LLM模型结构 | step3-4 (NTP/RoPE/GQA/MoE) |",
        "| 4 | 解析-训练 | step5-7 (SFT/LoRA/RL/分布式) |",
        "| 5 | 解析-推理与部署 | step8 (vLLM/KVCache/量化) |",
        "| 6 | 解析-Agent与RAG | step9 |",
        "| 7 | 解析-搜广推与生成式推荐 | 横向赛道 |",
        "| 8 | 手撕题库 | 力扣 + 算法八股 |",
        "| 9 | 项目追问库 | STAR + 代码讲解 + 追问 |",
        "| 10 | 简历差距与学习计划 | 简历短板 + 28 天日程 |",
        "| 11 | 每日早报 | 当日新增 + 推荐 1 题 |",
        "| 12 | 单链接解析索引 | 每个单链接的原文落点、抽题数量和解析文档落点 |",
        "| 13 | 单链接解读库 | XHS / B站 / 知乎链接解读 |",
        "",
        "> 飞书同步成功后，请把每个文档 URL 回填到 `.env`，并在这里追加链接。",
        "",
    ]
    return "\n".join(lines) + "\n"


def render_raw_posts(posts: list[sqlite3.Row]) -> str:
    lines = ["# 面经原文库", ""]
    for post in posts:
        tags = ", ".join(json.loads(post["tags_json"] or "[]"))
        images = json.loads(post["image_urls_json"] or "[]")
        lines.extend(
            [
                f"## {post['title'] or '(无标题)'}",
                "",
                f"- 来源：{post['source_platform']}",
                f"- 关键词：{post['keyword']}",
                f"- 作者：{post['author'] or '-'}",
                f"- 链接：{post['source_url'] or '-'}",
                f"- 标签：{tags}",
                f"- 内容 hash：`{post['content_hash']}`",
                "",
                post["content"] or "",
            ]
        )
        if post["ocr_text"]:
            lines.extend(["", "### 图片 OCR", "", post["ocr_text"]])
        if images:
            lines.extend(["", "### 图片链接", ""])
            lines.extend(f"- {url}" for url in images)
        lines.append("")
    return "\n".join(lines)


def render_questions(title: str, questions: list[sqlite3.Row]) -> str:
    lines = [f"# {title}", ""]
    if not questions:
        lines.extend(["> 暂无题目。运行采集或单链接解析后会自动填充。", ""])
        return "\n".join(lines)
    for q in questions:
        tags = ", ".join(json.loads(q["tags_json"] or "[]"))
        lines.extend(
            [
                f"## {q['question_text']}",
                "",
                f"- 分类：{q['category'] or '-'}",
                f"- 标签：{tags}",
                f"- 来源：{q['source_url'] or '-'}",
                f"- 状态：{q['status']}",
                "",
                q["answer_md"] or "待解答。",
                "",
            ]
        )
    return "\n".join(lines)


def render_leetcode(questions: list[sqlite3.Row]) -> str:
    lines = ["# 手撕题库", ""]
    if not questions:
        lines.extend(["> 暂无手撕题。", ""])
        return "\n".join(lines)
    for q in questions:
        lc = q["leetcode_id"] or "?"
        lines.extend(
            [
                f"## LC {lc} - {q['question_text']}",
                "",
                f"- 力扣链接：{q['leetcode_url'] or '-'}",
                f"- 面经来源：{q['source_url'] or '-'}",
                "",
                q["answer_md"] or "待补题解。",
                "",
            ]
        )
    return "\n".join(lines)


def render_projects(questions: list[sqlite3.Row]) -> str:
    template_hint = _load_project_doc_prompt_hint()
    lines = [
        "# 项目追问库",
        "",
        "> 借鉴 shushu-internship-tool 的 `interview_pack` 思路：每个简历项目生成 STAR 表述 + 核心代码讲解 + 面试官追问 Q&A。",
        "",
        "## 项目总文档 Prompt 模板（task.md 11）",
        "",
        template_hint,
        "",
        "## 待汇集的项目",
        "",
        "- ALGR / MiniOneRec（生成式推荐 0 基础项目）",
        "- 你简历里的 PCQA / 多媒体方向",
        "- 后续用 `repo-audit <github_url>` 自动生成",
        "",
        "## 已采集的项目追问题目",
        "",
    ]
    if not questions:
        lines.extend(["> 暂无。`repo-audit` 命令上线后会自动填充。", ""])
    else:
        for q in questions:
            lines.extend(
                [
                    f"### {q['question_text']}",
                    "",
                    f"- 来源：{q['source_url'] or '-'}",
                    "",
                    q["answer_md"] or "待补解答。",
                    "",
                ]
            )
    return "\n".join(lines)


def _load_project_doc_prompt_hint() -> str:
    """\u8bfb\u53d6 09_project_doc_prompt_template.md \u4e2d\u6700\u91cd\u8981\u7684\u300c\u4f7f\u7528\u539f\u5219\u300d+\u300c\u901a\u7528\u6a21\u677f\u300d\u7247\u6bb5\u3002"""
    template_path = Path(__file__).resolve().parents[1] / "09_project_doc_prompt_template.md"
    if not template_path.exists():
        return "> \u672a\u627e\u5230 09_project_doc_prompt_template.md\uff0c\u8bf7\u68c0\u67e5\u4ed3\u5e93\u6839\u76ee\u5f55\u3002"
    text = template_path.read_text(encoding="utf-8", errors="replace")
    # \u53d6\u524d 4KB \u7247\u6bb5\u4f5c\u4e3a\u63d0\u793a\uff0c\u907f\u514d\u6587\u6863\u8fc7\u80d6
    snippet = text[:4000]
    if len(text) > 4000:
        snippet += "\n\n> ……（\u7565\uff0c\u5168\u6587\u89c1\u4ed3\u5e93 09_project_doc_prompt_template.md\uff09"
    return snippet


def render_daily(stats: dict[str, int], posts: list[sqlite3.Row], questions: list[sqlite3.Row]) -> str:
    today = datetime.now().date().isoformat()
    today_posts = [p for p in posts if (p["created_at"] or "").startswith(today)]
    pending = [q for q in questions if q["status"] == "pending_answer"]
    pick = questions[0] if questions else None

    lines = [
        f"# 每日早报 · {today}",
        "",
        f"- 新增帖子：{len(today_posts)}",
        f"- 题目总数：{stats.get('questions', 0)}",
        f"- 待解答题：{len(pending)}",
        "",
        "## 今日推荐 1 题",
        "",
    ]
    if pick:
        lines.extend(
            [
                f"### {pick['question_text']}",
                "",
                f"- 分类：{pick['category'] or '-'}",
                f"- 来源：{pick['source_url'] or '-'}",
                "",
                pick["answer_md"] or "（暂无解答）",
                "",
            ]
        )
    else:
        lines.extend(["> 暂无题目。", ""])

    lines.extend(["## 今日新增帖子", ""])
    if today_posts:
        for p in today_posts:
            tags = ", ".join(json.loads(p["tags_json"] or "[]"))
            lines.append(f"- [{p['title'] or p['feed_id']}]({p['source_url']}) | {p['keyword']} | {tags}")
    else:
        lines.append("> 今天还没有新内容。")
    lines.append("")
    return "\n".join(lines)


def render_single_link_index(posts: list[sqlite3.Row], questions: list[sqlite3.Row]) -> str:
    lines = [
        "# 单链接解析索引",
        "",
        f"- 更新时间：{datetime.now().isoformat(timespec='seconds')}",
        "- 覆盖范围：`import-link` / 网页「单链接解析」导入的 XHS、B站、飞书文档、知乎和普通网页。",
        "- 原文落点：所有单链接原文都会进入 `面经原文库` 和 `单链接解读库`。",
        "- 题目落点：抽取出的题目会按分类进入下表里的解析文档。",
        "",
        "## 链接到文档落点",
        "",
        "| # | 标题 | 平台 | 原链接 | 原文落点 | 抽题数 | 题目解析落点 | 内容 hash |",
        "| - | ---- | ---- | ------ | -------- | ------ | ------------ | --------- |",
    ]
    if not posts:
        lines.extend(["| - | 暂无 | - | - | - | 0 | - | - |", ""])
        return "\n".join(lines)

    questions_by_post: dict[str, list[sqlite3.Row]] = {}
    for question in questions:
        questions_by_post.setdefault(question["post_hash"] or "", []).append(question)

    for idx, post in enumerate(posts, 1):
        post_questions = questions_by_post.get(post["content_hash"] or "", [])
        target_docs: list[str] = []
        for question in post_questions:
            tags = json.loads(question["tags_json"] or "[]")
            doc_key = route_question_to_doc(question["category"] or "", tags, question["leetcode_id"] or "")
            target_docs.append(DOC_TITLES.get(doc_key, doc_key))
        target_doc_text = "、".join(dict.fromkeys(target_docs)) or "未抽题 / 待抽题"
        source_url = post["source_url"] or "-"
        source_link = f"[{_cell(source_url)}]({source_url})" if source_url.startswith(("http://", "https://")) else _cell(source_url)
        lines.append(
            "| "
            + " | ".join(
                [
                    str(idx),
                    _cell(post["title"] or "(无标题)"),
                    _cell(post["source_platform"] or "-"),
                    source_link,
                    "面经原文库、单链接解读库",
                    str(len(post_questions)),
                    _cell(target_doc_text),
                    f"`{post['content_hash']}`",
                ]
            )
            + " |"
        )
    lines.extend([
        "",
        "## 去重和更新口径",
        "",
        "- 单链接按 `content_hash` 去重：同一链接抓到的标题、正文、图片等内容一致时会更新已有帖子，不会新增重复行。",
        "- 如果同一 URL 的网页正文发生明显变化，内容 hash 可能变化，此时会作为新版本入库；索引中可以同时看到新旧版本。",
        "- 同一帖子下重复抽出的相同题目按 `(post_hash, question_text)` 去重，不重复写入题库。",
        "",
    ])
    return "\n".join(lines)


def _cell(value: str) -> str:
    return (value or "-").replace("\n", " ").replace("|", "\\|")


def render_single_link(posts: list[sqlite3.Row]) -> str:
    """\u6309\u4e3b\u9898\u5206\u7c7b\u6e32\u67d3\u3002\u4e00\u7ea7\u6807\u9898=\u5206\u7c7b\uff0c\u4e8c\u7ea7\u6807\u9898=\u5e16\u5b50\u6807\u9898\u3002

    \u5206\u7c7b\u5b9a\u4e49\uff08\u4f18\u5148\u7ea7\u4ece\u5de6\u5230\u53f3\uff0c\u9996\u5339\u914d\u4e3a\u4e3b\u5206\u7c7b\uff09\uff1a
        \u5f3a\u5316\u5b66\u4e60(RL), Agent\u4e0eRAG, \u63a8\u7406/\u90e8\u7f72, \u8bad\u7ec3/\u5fae\u8c03,
        \u6a21\u578b\u7ed3\u6784, \u641c\u5e7f\u63a8/\u751f\u6210\u5f0f\u63a8\u8350, \u9762\u8bd5\u516b\u80a1&\u624b\u649b, \u5176\u4ed6
    """
    # tag → 分类映射（顺序即优先级；首个命中即归类）
    cat_rules: list[tuple[str, list[str]]] = [
        ("强化学习 (RL / RLHF / DPO / PPO / GRPO)",
            ["RLHF", "DPO", "PPO", "GRPO", "强化学习", "后训练", "Reward", "奖励模型"]),
        ("Agent / 多智能体",
            ["Agent", "智能体", "ReAct", "Tool", "工具调用", "Function Call", "Plan"]),
        ("RAG / 检索增强",
            ["RAG", "检索增强", "向量检索", "Embedding", "知识库", "Rerank"]),
        ("AI 搜索",
            ["AI搜索", "AI 搜索", "Perplexity", "搜索引擎", "Search"]),
        ("推理 / 部署 / 加速",
            ["推理", "部署", "vLLM", "KVCache", "KV Cache", "量化", "投机", "推理加速", "TensorRT", "TGI"]),
        ("SFT / 微调 / LoRA",
            ["SFT", "LoRA", "微调", "PEFT", "QLoRA", "指令微调"]),
        ("分布式 / 预训练",
            ["分布式", "DDP", "FSDP", "DeepSpeed", "Megatron", "预训练", "Pretrain"]),
        ("模型结构 (Transformer / RoPE / MoE / GQA)",
            ["LLM基础", "LLM 基础", "Transformer", "Attention", "RoPE", "MoE", "GQA", "MLA", "归一化"]),
        ("多模态 / VLM",
            ["多模态", "VLM", "CLIP", "视觉", "图文", "MLLM"]),
        ("搜广推 / 生成式推荐",
            ["生成式推荐", "搜广推", "推荐", "召回", "排序", "CTR"]),
        ("数据 / 评测",
            ["数据集", "评测", "Benchmark", "数据合成", "评估"]),
        ("面试八股 & 手撕",
            ["手撕算法", "手撕", "面经", "面试", "项目追问", "力扣", "LeetCode", "八股"]),
    ]
    def classify(tags: list[str]) -> str:
        for cat, keys in cat_rules:
            for k in keys:
                if any(k.lower() in t.lower() for t in tags):
                    return cat
        return "其他"

    lines = [
        "# \u5355\u94fe\u63a5\u89e3\u8bfb\u5e93",
        "",
        "> \u7531 `import-link` \u547d\u4ee4\u4ea7\u751f\u3002\u6309\u4e3b\u9898\u5206\u7c7b\uff1a\u4e00\u7ea7\u6807\u9898=\u5206\u7c7b\uff0c\u4e8c\u7ea7=\u5e16\u5b50\u6807\u9898\u3002",
        "",
    ]
    if not posts:
        lines.extend([
            "> \u6682\u65e0\u3002\u8fd0\u884c `python -m llm_interview_kb.cli import-link <url>` \u5373\u53ef\u586b\u5145\u3002",
            "",
        ])
        return "\n".join(lines)

    # \u5206\u7ec4
    buckets: dict[str, list[sqlite3.Row]] = {}
    for p in posts:
        tags = json.loads(p["tags_json"] or "[]")
        cat = classify(tags)
        buckets.setdefault(cat, []).append(p)

    # 按 cat_rules 顺序输出；其他放最后；标题加 1./2./...
    order = [c for c, _ in cat_rules] + ["其他"]
    idx = 0
    for cat in order:
        if cat not in buckets:
            continue
        idx += 1
        items = buckets[cat]
        lines.extend([f"## {idx}. {cat}", "", f"共 {len(items)} 条", ""])
        for j, p in enumerate(items, 1):
            tags = ", ".join(json.loads(p["tags_json"] or "[]"))
            src = p["source_url"] or "-"
            lines.extend(
                [
                    f"### {idx}.{j} {p['title'] or '(无标题)'}",
                    "",
                    f"- 平台：{p['source_platform']}",
                    f"- 🔗 原贴链接：[{src}]({src})",
                    f"- 作者：{p['author'] or '-'}",
                    f"- 标签：{tags}",
                    "",
                    "#### 原文/字幕",
                    "",
                    p["content"] or "",
                    "",
                ]
            )
            if p["ocr_text"]:
                lines.extend(["#### 图片 OCR", "", p["ocr_text"], ""])
            # transcript_text 列可能不存在（旧数据库），用 try
            try:
                tr = p["transcript_text"]
            except (KeyError, IndexError):
                tr = None
            if tr:
                lines.extend(["#### 视频字幕 (Whisper)", "", tr, ""])
    return "\n".join(lines)
