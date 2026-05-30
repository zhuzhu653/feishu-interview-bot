"""LLM 重写问答：对 questions 表中 pending 的题目调用 LLM 生成详细答案。

要求按 task.md 5+10：
- 算法 trick（解题关键洞察）
- 代码示例（Python 可运行）
- 数据流转：输入 -> 中间状态 -> 输出，最好带形状/类型注解
"""
from __future__ import annotations

from dataclasses import dataclass

from .db import InterviewDB
from .extract import build_answer_stub, classify_tags, render_concept_teaching_answer
from .llm_client import LLMClient, LLMError


SYSTEM_PROMPT = """你是一名顶尖大厂算法/LLM 面试官 + 资深刷题教练。
你要为用户把一道面试题写成「面试现场可以直接背诵」的高质量解析。
严格按以下要求输出 Markdown，不要写多余寒暄。
"""


USER_TEMPLATE = """题目（分类：{category}）：
{question}

请按以下 6 段结构写答案，不要遗漏任何一段：

## 1. 一句话核心 trick
（用一句话点出本题最关键的算法思想或数学洞察）

## 2. 数据流转
- 输入：类型 + 形状 + 含义
- 中间状态：关键变量随每一步如何变化（最好画 ASCII 流图或列表）
- 输出：类型 + 形状 + 含义

## 3. 推导/原理
（讲清楚为什么这个 trick 成立。LLM 题要写公式；推荐题要写召回/排序链路；算法题要写复杂度推导）

## 4. 代码示例
请用 Python 写一份**可直接运行**的最小实现。
- 必须有完整的函数签名 + 类型注解
- 必须有 1-2 个 doctest 风格的样例输入输出
- 不要省略关键步骤

```python
# 你的代码
```

## 5. 复杂度与边界
- 时间复杂度、空间复杂度
- 易踩的边界条件 / 数值稳定性 / OOM 风险

## 6. 面试官追问
列 3 个最可能的 follow-up 问题以及一句话答题方向。
"""


@dataclass
class RewriteResult:
    total: int
    rewritten: int
    skipped: int
    failed: int


def rewrite_pending_answers(
    db: InterviewDB,
    client: LLMClient | None = None,
    limit: int = 10,
    categories: list[str] | None = None,
    max_tokens: int = 2048,
    temperature: float = 0.2,
    local_fallback: bool = False,
    empty_only: bool = False,
) -> RewriteResult:
    client = client or (None if local_fallback else LLMClient())
    if not local_fallback and client and not client.config.is_configured():
        raise LLMError("LLM_API_KEY 未配置，请先在 .env 中填好。")

    questions = db.list_pending_questions(limit=limit * 3)  # 取多一些以便过滤
    if categories:
        questions = [q for q in questions if (q["category"] or "") in categories]
    if empty_only:
        questions = [q for q in questions if not (q["answer_md"] or "").strip()]
    questions = questions[:limit]

    rewritten = skipped = failed = 0
    for q in questions:
        # 跳过已经有较长答案的（>800 字符），避免覆盖人工答案
        if len((q["answer_md"] or "").strip()) > 800:
            skipped += 1
            continue
        prompt = USER_TEMPLATE.format(
            category=q["category"] or "未分类",
            question=q["question_text"] or "",
        )
        if local_fallback:
            reply = build_local_fallback_answer(
                question=q["question_text"] or "",
                category=q["category"] or "未分类",
                leetcode_id=q["leetcode_id"] or "",
            )
            db.set_answer(q["id"], reply, status="answered")
            rewritten += 1
            print(f"  [LOCAL] qid={q['id']} ({q['category']}) {q['question_text'][:30]}…")
            continue
        try:
            if client is None:
                raise LLMError("LLM client is not initialized.")
            reply = client.chat(
                prompt=prompt,
                system=SYSTEM_PROMPT,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        except LLMError as exc:
            print(f"  [失败] qid={q['id']}: {exc}")
            failed += 1
            continue
        except Exception as exc:  # noqa: BLE001
            print(f"  [失败] qid={q['id']}: {type(exc).__name__}: {exc}")
            failed += 1
            continue
        db.set_answer(q["id"], reply, status="answered")
        rewritten += 1
        print(f"  [OK] qid={q['id']} ({q['category']}) {q['question_text'][:30]}…")

    return RewriteResult(
        total=len(questions),
        rewritten=rewritten,
        skipped=skipped,
        failed=failed,
    )


def build_local_fallback_answer(question: str, category: str, leetcode_id: str = "") -> str:
    answer = build_answer_stub(question, category, leetcode_id)
    if answer:
        return answer
    tags = classify_tags(question)
    for tag in ("后训练/RLHF", "RAG/AI搜索", "生成式推荐", "推理部署", "LLM基础"):
        if tag in tags:
            return render_concept_teaching_answer(question, tag)
    return (
        "### 本地兜底解答\n\n"
        "#### 一句话核心\n"
        "这道题先抓主线：定义输入输出，再按数据流、核心机制、工程取舍和追问来回答。\n\n"
        "#### 数据流转\n"
        "输入问题 -> 抽取关键词 -> 对齐到相关模块 -> 说明机制 -> 给出工程落地风险。\n\n"
        "#### 面试回答模板\n"
        "1. 先用一句话定义概念或问题背景。\n"
        "2. 再说明它解决什么痛点，以及和相近方案的区别。\n"
        "3. 最后结合项目讲一次实际链路、指标和失败案例。\n\n"
        "#### Python 伪代码\n"
        "```python\n"
        "def answer_flow(question: str) -> list[str]:\n"
        "    keywords = question.split()\n"
        "    return ['define', 'mechanism', 'tradeoff', 'project_example']\n"
        "```\n\n"
        "#### 追问方向\n"
        "- 和相近技术的差异是什么？\n"
        "- 工程上线时最容易失败在哪里？\n"
        "- 如果效果不好，优先排查数据、模型还是部署？\n\n"
        f"原始问题：{question}\n"
    )
