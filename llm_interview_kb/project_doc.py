"""Generate deep project documentation (09-template level) for GitHub projects.

Given a GitHub URL, fetches README + key file structure, then uses LLM to produce
a comprehensive "project handbook" suitable for interview prep and code review.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime

from .config import Config
from .llm_client import LLMClient, LLMConfig, LLMError


def _fetch_github_readme(owner: str, repo: str) -> str:
    """Fetch README content from GitHub API."""
    url = f"https://api.github.com/repos/{owner}/{repo}/readme"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "llm-interview-kb",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8", errors="ignore")[:15000]
    except Exception:
        return ""


def _fetch_github_tree(owner: str, repo: str) -> str:
    """Fetch top-level file tree from GitHub API."""
    url = f"https://api.github.com/repos/{owner}/{repo}/git/trees/HEAD?recursive=1"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "llm-interview-kb",
    })
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return ""
    tree = data.get("tree", [])
    # Filter to key files (max 80 entries for context window)
    key_patterns = re.compile(
        r"(model|train|data|config|loss|attention|forward|main|run|serve|infer|eval)",
        re.IGNORECASE,
    )
    important = []
    other = []
    for item in tree:
        path = item.get("path", "")
        if item.get("type") != "blob":
            continue
        if key_patterns.search(path):
            important.append(path)
        else:
            other.append(path)
    # Prioritize important files
    selected = important[:50] + other[:30]
    return "\n".join(sorted(selected)[:80])


def _fetch_github_info(owner: str, repo: str) -> dict:
    """Fetch repo metadata."""
    url = f"https://api.github.com/repos/{owner}/{repo}"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "llm-interview-kb",
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return {}


def _parse_github_url(url: str) -> tuple[str, str]:
    """Extract owner/repo from GitHub URL."""
    # https://github.com/owner/repo or github.com/owner/repo/...
    match = re.search(r"github\.com/([^/]+)/([^/]+)", url)
    if not match:
        raise ValueError(f"无法解析 GitHub URL: {url}")
    owner = match.group(1)
    repo = match.group(2).rstrip(".git")
    return owner, repo


def generate_project_doc(config: Config, github_url: str) -> str:
    """Generate 09-template level project documentation for a GitHub project.

    Fetches README, file tree, and repo info, then uses LLM to generate
    comprehensive project handbook.
    """
    owner, repo = _parse_github_url(github_url)

    # Gather project information
    info = _fetch_github_info(owner, repo)
    readme = _fetch_github_readme(owner, repo)
    tree = _fetch_github_tree(owner, repo)

    description = info.get("description", "") or ""
    language = info.get("language", "") or ""
    stars = info.get("stargazers_count", 0)
    topics = info.get("topics", []) or []

    context = f"""## 项目基本信息
- 名称: {owner}/{repo}
- 描述: {description}
- 主语言: {language}
- Stars: {stars}
- Topics: {', '.join(topics) if topics else '无'}
- URL: {github_url}

## 文件结构 (关键文件)
```
{tree[:3000] if tree else '无法获取'}
```

## README
{readme[:12000] if readme else '无法获取README'}
"""

    prompt = f"""你现在不是在写 README 扩写，你要为这个项目写一份"总手册型文档"。

目标：让我在面试前快速理解这个项目的核心思想、数据流、关键代码、可能的面试追问。

{context}

请严格按以下结构输出（Markdown格式）：

# {repo} 项目总手册

## 1. 导览
- 这个项目解决什么问题
- 核心创新点/卖点是什么
- 关键词定义（术语表）

## 2. 任务与目标
- 问题定义（输入→输出）
- 约束条件和假设
- 评估指标

## 3. 数据流全链路
- 从原始数据到模型输入的完整流程
- 关键数据结构和张量形状
- 数据预处理/增强策略

## 4. 核心算法原理
- 每个核心模块为什么存在
- 模块之间的衔接关系
- 与baseline的区别

## 5. 代码架构讲解
- 按调用关系画出核心代码路径
- 关键类/函数的输入输出
- "老师讲课视角"：设计动机 + "debug视角"：调用栈

## 6. 面试追问准备
- 面试官可能问的10个问题
- 每个问题的回答要点
- 常见坑和易错点

## 7. 练习题
- 5个"不看代码重新实现"的练习
- 帮助验证是否真正理解

## 8. 一句话总结
- 用1-2句话向面试官介绍这个项目

要求：
1. 必须基于README和文件结构的真实信息，不要编造
2. 技术术语准确，逻辑清晰
3. 重点关注可面试追问的点
4. 如果README信息不足，标明"需进一步阅读源码确认"
"""

    if not config.llm_api_key:
        return f"# {repo} 项目总手册\n\n需要配置 LLM_API_KEY。\n\n{context}"

    try:
        client = LLMClient(LLMConfig(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            model=config.llm_model,
            timeout=max(config.llm_timeout, 240),
        ))
        result = client.chat(
            prompt=prompt,
            system="你是一位资深AI工程师和技术面试官，擅长快速理解开源项目并提炼面试关键点。输出必须结构化、准确、实用。",
            model=config.llm_model,
            max_tokens=6000,
            temperature=0.2,
        )
        header = f"<!-- 项目: {owner}/{repo} | 生成: {datetime.now().isoformat(timespec='seconds')} -->\n\n"
        return header + result
    except LLMError as exc:
        return f"# {repo} 项目总手册\n\nLLM生成失败: {exc}\n\n{context}"
