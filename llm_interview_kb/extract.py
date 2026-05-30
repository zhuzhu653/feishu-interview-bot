from __future__ import annotations

import re

from .models import InterviewQuestion


TAG_RULES = {
    "LLM基础": ["transformer", "qkv", "attention", "rope", "位置编码", "token", "embedding", "llm", "大模型"],
    "后训练/RLHF": ["sft", "lora", "dpo", "ppo", "grpo", "rlhf", "reward", "偏好", "强化学习"],
    "RAG/AI搜索": ["rag", "检索", "召回", "rerank", "bm25", "embedding", "向量", "faiss", "chroma", "搜索"],
    "生成式推荐": ["推荐", "召回", "排序", "ctr", "cvr", "din", "deepfm", "生成式推荐", "序列推荐"],
    "推理部署": ["vllm", "kv cache", "flashattention", "量化", "推理", "吞吐", "显存"],
    "手撕算法": ["手撕", "leetcode", "力扣", "链表", "二叉树", "动态规划", "dp", "滑动窗口", "堆", "图"],
    "项目追问": ["项目", "简历", "实习", "论文", "agent", "评测", "ab test", "分布式"],
}

LEETCODE_RE = re.compile(r"(?:力扣|leetcode|LeetCode|LC)\s*[:#：第题\s-]*(\d{1,4})", re.IGNORECASE)


def classify_tags(text: str) -> list[str]:
    lowered = text.lower()
    tags = []
    for tag, keywords in TAG_RULES.items():
        if any(keyword.lower() in lowered for keyword in keywords):
            tags.append(tag)
    return tags or ["待分类"]


def extract_questions(
    post_hash: str,
    source_url: str,
    title: str,
    text: str,
    tags: list[str],
) -> list[InterviewQuestion]:
    body = "\n".join(part for part in [title, text] if part)
    candidates = _question_candidates(body)
    if not candidates and any(tag in tags for tag in ("LLM基础", "RAG/AI搜索", "生成式推荐", "手撕算法")):
        candidates = [title or body[:120]]

    questions: list[InterviewQuestion] = []
    seen: set[str] = set()
    for candidate in candidates[:25]:
        normalized = re.sub(r"\s+", " ", candidate).strip(" -:：。")
        if len(normalized) < 4 or normalized in seen:
            continue
        seen.add(normalized)
        leetcode_id = _find_leetcode_id(normalized)
        category = _category_from_tags(tags, leetcode_id)
        answer_md = build_answer_stub(normalized, category, leetcode_id)
        questions.append(
            InterviewQuestion(
                post_hash=post_hash,
                question_text=normalized,
                category=category,
                source_url=source_url,
                leetcode_id=leetcode_id,
                leetcode_url=leetcode_url(leetcode_id) if leetcode_id else "",
                tags=tags,
                answer_md=answer_md,
                status="answered_stub" if answer_md else "pending_answer",
            )
        )
    return questions


def _question_candidates(text: str) -> list[str]:
    lines = [line.strip() for line in re.split(r"[\n\r]+", text) if line.strip()]
    candidates: list[str] = []
    for line in lines:
        if "?" in line or "？" in line:
            candidates.extend(re.split(r"(?<=[?？])\s*", line))
            continue
        if re.match(r"^(q|Q|问|问题|题目)\s*[:：]", line):
            candidates.append(re.sub(r"^(q|Q|问|问题|题目)\s*[:：]\s*", "", line))
            continue
        if re.match(r"^\d+[\.、)]\s*", line) and len(line) <= 180:
            candidates.append(re.sub(r"^\d+[\.、)]\s*", "", line))
            continue
        if LEETCODE_RE.search(line):
            candidates.append(line)
    return [item for item in candidates if item]


def _find_leetcode_id(text: str) -> str:
    match = LEETCODE_RE.search(text)
    return match.group(1) if match else ""


def leetcode_url(problem_id: str) -> str:
    return f"https://leetcode.cn/problemset/?search={problem_id}"


def _category_from_tags(tags: list[str], leetcode_id: str) -> str:
    if leetcode_id or "手撕算法" in tags:
        return "力扣/手撕"
    for tag in ("RAG/AI搜索", "生成式推荐", "后训练/RLHF", "推理部署", "LLM基础", "项目追问"):
        if tag in tags:
            return tag
    return tags[0] if tags else "待分类"


COMMON_LEETCODE = {
    "1": (
        "两数之和",
        "哈希表记录已访问数字，遍历到 x 时查 target-x 是否出现。",
        "def twoSum(nums, target):\n    seen = {}\n    for i, x in enumerate(nums):\n        if target - x in seen:\n            return [seen[target - x], i]\n        seen[x] = i\n    return []",
        "时间 O(n)，空间 O(n)。",
        "输入：nums=[2,7,11,15], target=9；输出：[0,1]。",
        "遍历到 2 时记录 {2:0}；遍历到 7 时发现 target-7=2 已出现，直接返回两个下标。",
        "先查 complement，再写入当前数；这样不会把同一个元素用两次。",
    ),
    "3": (
        "无重复字符的最长子串",
        "滑动窗口维护每个字符最近位置，左端点只右移。",
        "def lengthOfLongestSubstring(s):\n    last = {}\n    left = ans = 0\n    for right, ch in enumerate(s):\n        if ch in last and last[ch] >= left:\n            left = last[ch] + 1\n        last[ch] = right\n        ans = max(ans, right - left + 1)\n    return ans",
        "时间 O(n)，空间 O(|charset|)。",
        "输入：s='abcabcbb'；输出：3，对应子串 'abc'。",
        "right 逐个扩张窗口；遇到重复字符时，left 跳到该字符上次位置后一格。",
        "left 只能右移，更新时要判断 last[ch] >= left，避免被窗口外的旧重复字符影响。",
    ),
    "206": (
        "反转链表",
        "迭代维护 prev/curr，把 curr.next 指回 prev。",
        "def reverseList(head):\n    prev, curr = None, head\n    while curr:\n        nxt = curr.next\n        curr.next = prev\n        prev, curr = curr, nxt\n    return prev",
        "时间 O(n)，空间 O(1)。",
        "输入：1->2->3->None；输出：3->2->1->None。",
        "每轮先保存 curr.next 到 nxt，再把 curr.next 指向 prev，最后 prev/curr 同步右移。",
        "一定先保存 nxt，否则改指针后会丢掉原链表后半段。",
    ),
}


def build_answer_stub(question: str, category: str, leetcode_id: str) -> str:
    if leetcode_id in COMMON_LEETCODE:
        title, idea, code, complexity, example, dataflow, trick = COMMON_LEETCODE[leetcode_id]
        return render_coding_teaching_answer(title, idea, code, complexity, example, dataflow, trick)
    if leetcode_id:
        return render_unknown_leetcode_answer(question, leetcode_id)
    if category in {"LLM基础", "后训练/RLHF", "RAG/AI搜索", "生成式推荐", "推理部署"}:
        return render_concept_teaching_answer(question, category)
    return ""


def render_coding_teaching_answer(
    title: str,
    idea: str,
    code: str,
    complexity: str,
    example: str,
    dataflow: str,
    trick: str,
) -> str:
    return (
        f"### {title}\n\n"
        f"#### 小白解释\n{idea}\n\n"
        f"#### 输入输出例子\n{example}\n\n"
        f"#### 数据流转\n{dataflow}\n\n"
        "#### Python 手写模板\n"
        f"```python\n{code}\n```\n\n"
        f"#### Trick / 易错点\n{trick}\n\n"
        f"#### 复杂度\n{complexity}\n\n"
        "#### 自测\n"
        "- 你能不能不用 IDE 写出函数签名和循环变量？\n"
        "- 空输入、单元素、重复值场景会不会出错？\n"
        "- 能不能口述为什么这个复杂度成立？\n"
    )


def render_unknown_leetcode_answer(question: str, leetcode_id: str) -> str:
    return (
        "### 待补全手撕题\n\n"
        f"- 题号：{leetcode_id}\n"
        f"- 链接：{leetcode_url(leetcode_id)}\n\n"
        "#### 小白拆题\n"
        "先把题目翻译成：输入是什么、输出是什么、限制条件是什么。\n\n"
        "#### 数据流转模板\n"
        "输入 -> 选择核心数据结构 -> 循环/递归状态变化 -> 输出答案。\n\n"
        "#### Python 手写占位\n"
        "```python\n"
        "def solve(...):\n"
        "    # 1. 处理边界\n"
        "    # 2. 初始化状态/数据结构\n"
        "    # 3. 遍历或递归转移\n"
        "    # 4. 返回答案\n"
        "    pass\n"
        "```\n\n"
        "#### 待补\n"
        "- 题意、核心思路、Python/C++ 代码、复杂度、易错点。\n"
        f"- 原始问题：{question}\n"
    )


CONCEPT_TEMPLATES = {
    "LLM基础": {
        "plain": "先把文本切成 token，再变成向量，经过多层注意力和 MLP，最后输出下一个 token 的概率。",
        "io": "输入：一句话的 token ids；输出：每个位置对词表的 logits。",
        "flow": "token ids -> embedding -> attention(Q/K/V) -> MLP -> logits -> softmax/采样。",
        "code": "def next_token_step(input_ids, model):\n    logits = model(input_ids)\n    next_logits = logits[:, -1, :]\n    return next_logits.argmax(dim=-1)",
        "trick": "面试常追问 Q/K/V 形状、mask、RoPE、KV Cache，以及训练时 teacher forcing 和推理时自回归的区别。",
    },
    "后训练/RLHF": {
        "plain": "后训练是在基座模型会说话之后，让它更符合任务、偏好和格式要求。",
        "io": "输入：prompt 和 chosen/rejected 或 reward；输出：更新后的策略模型。",
        "flow": "prompt -> 采样回答 -> 计算监督/偏好/reward 信号 -> loss -> 反向传播更新 LoRA/全参。",
        "code": "def preference_pair(chosen_score, rejected_score, beta=0.1):\n    margin = chosen_score - rejected_score\n    return -log_sigmoid(beta * margin)",
        "trick": "SFT 学格式，DPO 学偏好边界，PPO/GRPO 用 reward 做策略优化；要能讲清楚是否需要 critic、KL 约束和 reward 稀疏问题。",
    },
    "RAG/AI搜索": {
        "plain": "RAG 是先找资料再回答，让模型少凭空编。AI 搜索重点是 query、召回、排序、证据组织和生成。",
        "io": "输入：用户问题；输出：带证据引用的答案。",
        "flow": "query rewrite -> dense/BM25 召回 -> RRF 融合 -> rerank -> evidence pack -> LLM answer -> verify。",
        "code": "def rag(query, retriever, reranker, llm):\n    docs = retriever.search(query, top_k=50)\n    docs = reranker.rank(query, docs)[:5]\n    context = '\\n'.join(d.text for d in docs)\n    return llm.generate(query, context)",
        "trick": "Hit@k/MRR 评召回，faithfulness/引用覆盖评生成；chunk 太小丢上下文，太大召回噪声高。",
    },
    "生成式推荐": {
        "plain": "推荐系统是从海量物品里找出用户最可能喜欢的内容；生成式推荐会把用户历史和物品序列建模成可生成/可排序的序列任务。",
        "io": "输入：用户画像、历史行为、候选物品；输出：排序后的 item list 或下一个 item。",
        "flow": "用户历史 -> 特征/序列编码 -> 召回候选 -> 排序打分 -> 重排约束 -> 曝光列表。",
        "code": "def rank(user_vec, item_vecs):\n    scores = item_vecs @ user_vec\n    return scores.argsort(descending=True)",
        "trick": "要能区分召回/粗排/精排/重排，解释负采样、曝光偏差、冷启动、CTR/CVR/GMV 与长期留存的冲突。",
    },
    "推理部署": {
        "plain": "推理部署是在有限显存和延迟要求下，把模型回答跑得快、稳、省。",
        "io": "输入：prompt tokens 和历史 KV；输出：下一个 token 及更新后的 KV Cache。",
        "flow": "prefill -> KV Cache -> decode loop -> sampling -> stop condition。",
        "code": "while not stop:\n    logits, kv_cache = model(input_ids, kv_cache=kv_cache)\n    next_id = sample(logits[:, -1])\n    input_ids = next_id",
        "trick": "prefill 吃算力，decode 吃访存；KV Cache 省重复计算但占显存；FlashAttention 降低 attention 中间矩阵内存。",
    },
}


def render_concept_teaching_answer(question: str, category: str) -> str:
    item = CONCEPT_TEMPLATES[category]
    return (
        "### 解答骨架\n\n"
        f"#### 小白解释\n{item['plain']}\n\n"
        f"#### 输入输出例子\n{item['io']}\n\n"
        f"#### 数据流转\n{item['flow']}\n\n"
        "#### Python 伪代码\n"
        f"```python\n{item['code']}\n```\n\n"
        f"#### Trick / 面试追问\n{item['trick']}\n\n"
        "#### 结合你的简历怎么讲\n"
        "优先把答案落到你的 PCQA-R1、博物馆 RAG/Agent、DPO/Reranker 蒸馏项目上，避免只背概念。\n\n"
        "#### 自测\n"
        "- 能不能用一句话讲给非技术同学听？\n"
        "- 能不能画出输入到输出的数据流？\n"
        "- 能不能写出最小 Python 伪代码？\n\n"
        "#### 待补权威来源\n"
        "后续自动化会补官方文档、论文、GitHub 或高质量题解引用。\n\n"
        f"原始问题：{question}\n"
    )
