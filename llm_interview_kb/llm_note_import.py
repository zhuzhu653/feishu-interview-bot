from __future__ import annotations

import hashlib
from pathlib import Path

from .db import InterviewDB
from .models import InterviewQuestion


SOURCE_BASE_URL = "https://github.com/wdndev/llm_interview_note/blob/main"
OUTPUT_NAME = "LLM面试知识科普.md"


# \u8def\u5f84\u5173\u952e\u8bcd -> \u8003\u9898\u5206\u7c7b\uff08\u4e0e extract.CATEGORY_TAGS \u4e00\u81f4\uff09
_CATEGORY_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("rag", "\u68c0\u7d22", "embedding", "vector", "\u5411\u91cf", "search"), "RAG/AI\u641c\u7d22"),
    (("recsys", "\u63a8\u8350", "ranking", "ctr", "cvr", "din", "deepfm"), "\u751f\u6210\u5f0f\u63a8\u8350"),
    (("rlhf", "dpo", "ppo", "grpo", "reward", "sft", "lora", "qlora", "\u540e\u8bad\u7ec3", "rl"), "\u540e\u8bad\u7ec3/RLHF"),
    (("infer", "deploy", "vllm", "kvcache", "kv_cache", "quant", "\u91cf\u5316", "\u63a8\u7406", "\u90e8\u7f72", "\u663e\u5b58"), "\u63a8\u7406\u90e8\u7f72"),
    (("agent", "tool", "\u667a\u80fd\u4f53"), "RAG/AI\u641c\u7d22"),
    (("\u4ee3\u7801", "leetcode", "\u624b\u649a", "algorithm"), "\u624b\u649a\u7b97\u6cd5"),
)
_DEFAULT_CATEGORY = "LLM\u57fa\u7840"


def classify_note(rel_path: str) -> str:
    """\u6839\u636e\u76f8\u5bf9\u8def\u5f84\u4e2d\u7684\u5173\u952e\u8bcd\u5224\u5b9a\u5206\u7c7b\u3002"""
    low = rel_path.lower()
    for keys, cat in _CATEGORY_RULES:
        if any(k in low for k in keys):
            return cat
    return _DEFAULT_CATEGORY


def import_llm_note_to_db(repo_path: Path, db: InterviewDB) -> dict[str, int]:
    """\u628a wdndev/llm_interview_note \u5404\u7ae0\u8282\u63d2\u5165 questions \u8868\uff0c\u5e76\u6839\u636e\u8def\u5f84\u8def\u7531\u5230 13 \u6876\u3002

    \u6bcf\u4e2a .md \u6587\u4ef6\u53d8\u4e3a\u4e00\u6761 question\uff0c\u4ee5\u6587\u4ef6\u6807\u9898\u4f5c\u4e3a\u95ee\u9898\uff0c\u6b63\u6587\u4f5c\u4e3a answer\u3002
    \u8fd4\u56de\u6309\u5206\u7c7b\u7edf\u8ba1\u7684 dict\u3002
    """
    repo_path = repo_path.resolve()
    if not repo_path.exists():
        raise FileNotFoundError(f"llm_interview_note repo not found: {repo_path}")
    markdown_files = _collect_markdown_files(repo_path)
    if not markdown_files:
        raise FileNotFoundError(f"No Markdown files found in {repo_path}")

    counts: dict[str, int] = {}
    questions: list[InterviewQuestion] = []
    for path in markdown_files:
        rel = path.relative_to(repo_path).as_posix()
        title = _title_from_path(path)
        content = path.read_text(encoding="utf-8", errors="replace").strip()
        if not content:
            continue
        category = classify_note(rel)
        post_hash = hashlib.sha1(f"llm_interview_note::{rel}".encode("utf-8")).hexdigest()[:16]
        # post_hash \u662f FK \u5230 posts.hash\uff0c\u4f46 questions \u8868\u4e0a\u6ca1\u6709 FK \u7ea6\u675f\u3002\u4e3a\u4fdd\u9669\u8d77\u89c1\u63d2 stub post\u3002
        questions.append(
            InterviewQuestion(
                post_hash=post_hash,
                question_text=f"{title}\uff08\u6765\u81ea wdndev/llm_interview_note\uff09",
                category=category,
                source_url=f"{SOURCE_BASE_URL}/{rel}",
                answer_md=content,
                status="answered",
                tags=["llm_interview_note", category],
            )
        )
        counts[category] = counts.get(category, 0) + 1

    db.upsert_questions(questions)
    return counts


def write_llm_interview_note_export(repo_path: Path, export_dir: Path) -> Path:
    """\u65e7\u903b\u8f91\uff1a\u5408\u5e76\u4e3a\u5355\u4e2a\u5305\u88f9 markdown\u3002\u4fdd\u7559\u4f5c\u4e3a\u53cd\u5411\u517c\u5bb9\u3002"""
    repo_path = repo_path.resolve()
    if not repo_path.exists():
        raise FileNotFoundError(f"llm_interview_note repo not found: {repo_path}")
    markdown_files = _collect_markdown_files(repo_path)
    if not markdown_files:
        raise FileNotFoundError(f"No Markdown files found in {repo_path}")
    export_dir.mkdir(parents=True, exist_ok=True)
    output_path = export_dir / OUTPUT_NAME
    output_path.write_text(render_markdown_bundle(repo_path, markdown_files), encoding="utf-8")
    return output_path


def render_markdown_bundle(repo_path: Path, markdown_files: list[Path]) -> str:
    lines = [
        "# LLM 面试知识科普",
        "",
        f"- 来源仓库：{SOURCE_BASE_URL.rsplit('/blob/main', 1)[0]}",
        "- 用途：转换为飞书知识库素材，方便按章节学习、检索和二次整理。",
        "",
        "## 文件索引",
        "",
    ]
    for path in markdown_files:
        rel = path.relative_to(repo_path).as_posix()
        title = _title_from_path(path)
        lines.append(f"- [{title}](#{_anchor(title)}) | [源文件]({SOURCE_BASE_URL}/{rel})")

    for path in markdown_files:
        rel = path.relative_to(repo_path).as_posix()
        title = _title_from_path(path)
        content = path.read_text(encoding="utf-8", errors="replace").strip()
        lines.extend(
            [
                "",
                "---",
                "",
                f"## {title}",
                "",
                f"- 源文件：[{rel}]({SOURCE_BASE_URL}/{rel})",
                "",
                _demote_headings(content),
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def _collect_markdown_files(repo_path: Path) -> list[Path]:
    files = [
        path
        for path in repo_path.rglob("*.md")
        if ".git" not in path.parts and "node_modules" not in path.parts
    ]
    return sorted(files, key=_sort_key)


def _sort_key(path: Path) -> tuple[int, str]:
    name = path.name.lower()
    if name == "readme.md":
        return (0, path.as_posix())
    if name == "readme.en.md":
        return (2, path.as_posix())
    return (1, path.as_posix())


def _title_from_path(path: Path) -> str:
    stem = path.stem.replace("_", " ").strip()
    return stem or path.name


def _demote_headings(markdown: str) -> str:
    lines = []
    for line in markdown.splitlines():
        if line.startswith("#"):
            lines.append("##" + line)
        else:
            lines.append(line)
    return "\n".join(lines)


def _anchor(title: str) -> str:
    return title.strip().lower().replace(" ", "-")
