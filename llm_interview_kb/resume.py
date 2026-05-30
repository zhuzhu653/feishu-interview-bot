from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path


RESUME_PLAN = """# 简历差距与学习计划

## 你的当前优势

- LLM 应用算法项目密度高：RAG、Agent、LoRA、DPO、GRPO、评测、分布式训练都有可讲项目。
- 项目有量化指标：Hit@1、MRR、hallucination_guard、over_generation、Bootstrap CI 等，适合算法面试追问。
- 搜推/数据分析底子不错：SQL 漏斗、A/B Test、RFM、CTR/CVR、选品建模能迁移到推荐算法岗位。

## 需要恶补的知识点

- 手撕算法：数组/链表/二叉树/堆/二分/滑窗/动态规划/图，目标是 150 道高频题能白板写出。
- 搜索推荐工业链路：召回、粗排、精排、重排、特征工程、负采样、线上指标、A/B、冷启动、探索利用。
- LLM 基础可追问：Transformer、RoPE、GQA/MQA、RMSNorm、SwiGLU、NTP loss、KV Cache、FlashAttention。
- 后训练细节：SFT、DPO、PPO、GRPO 的目标函数、数据构造、reward 设计、训练稳定性和评测。
- RAG/AI Search：Query rewrite、hybrid search、RRF、reranker、chunking、召回评估、幻觉归因。
- PyTorch 工程：Dataset/DataLoader、nn.Module、autograd、混合精度、DDP、ZeRO、LoRA 参数量计算。

## 28 天任务拆分

- Day 1-3：Python/PyTorch + 手撕基础，每天 8-10 题。
- Day 4-7：Transformer/LLM 基础，手写 attention、RoPE、KV Cache 伪代码。
- Day 8-11：RAG/AI Search，复盘你的博物馆项目，准备 20 个项目追问答案。
- Day 12-15：推荐系统，补召回/排序/重排/DIN/DeepFM/序列推荐/生成式推荐。
- Day 16-19：后训练，整理 SFT/DPO/PPO/GRPO 对比表，复现一个 LoRA 或 LLaMA-Factory 小实验。
- Day 20-23：推理部署与分布式，补 vLLM、FlashAttention、量化、DDP/ZeRO。
- Day 24-28：模拟面试，按采集题库做自测，把不会的题回灌到飞书。

## 自测标准

- 每道手撕题：5 分钟讲思路，15 分钟写 Python，能说明复杂度和边界条件。
- 每个 LLM 概念：一句话定义、公式/流程、项目例子、常见坑。
- 每个简历项目：背景、方法、指标、消融、失败尝试、线上/工程化限制都能回答。

## 代码能力快速恢复 —— 项目总手册 Prompt

> 当你感觉代码生疏、看不懂一个项目时，把下面这段 Prompt 连同代码仓库一起扔给 AI，它会帮你生成一份「可复盘的总手册」，而不是泛泛的 README 扩写。
>
> 完整版（含数据流、实验复盘、方法论反思等七部分）存放在项目根目录：`09_project_doc_prompt_template.md`

```
基于当前代码仓库，帮我写一份「项目总手册」，不是 README 扩写。
要求：
1. 面向我本人，目标是复盘、恢复上下文、重新理解代码、指导实验。
2. 按「导览 / 任务目标 / 数据流 / 核心算法 / 手撕代码 / 实验复盘 / 方法论反思」来组织。
3. 手撕代码必须同时包含：老师讲课视角（输入/输出/张量形状/设计动机）+ debug 调用栈视角（从 train step 沿调用路径向下追）。
4. 对每个核心模块写清输入、输出、张量形状、设计动机、调用关系。
5. 对每个失败实验分析：是想法错了还是实现错了？
6. 每个大部分结尾加 3-5 个「自己重新写一遍」的练习题。
7. 先给完整大纲，再按 Part 分批写，每批 1-2 个 Part，尽量详细。
```

### 什么时候用

| 场景 | 操作 |
|------|------|
| 重新捡起一个几周没碰的项目 | Prompt + 仓库 → AI 生成手册 → 飞书存档 |
| 面试前复盘简历上的项目 | 重点补「实验复盘」和「失败分析」两部分 |
| 学习开源项目（如 verl、LLaMA-Factory） | 重点要「数据流全链路」+ 「手撕代码」 |
| 代码能力练习 | 读完手册后，不看代码手写骨架实现 |
"""


def _newest(paths: list[Path]) -> Path | None:
    existing = [path for path in paths if path.exists()]
    if not existing:
        return None
    return max(existing, key=lambda path: path.stat().st_mtime)


def extract_resume_text(root: Path) -> str:
    # 优先 docx；其次扫 copilot_extract / *cv*.txt / *简历*.txt 等纯文本
    docx_files = list(root.glob("*cv*.docx")) + list(root.glob("*简历*.docx"))
    path = _newest(docx_files)
    if path:
        with zipfile.ZipFile(path) as zf:
            root_xml = ET.fromstring(zf.read("word/document.xml"))
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paragraphs = []
        for para in root_xml.findall(".//w:p", ns):
            text = "".join(t.text or "" for t in para.findall(".//w:t", ns)).strip()
            if text:
                paragraphs.append(text)
        return "\n".join(paragraphs)

    txt_candidates = (
        list(root.glob("*copilot_extract*.txt"))
        + list(root.glob("*cv*.txt"))
        + list(root.glob("*简历*.txt"))
    )
    for path in sorted(txt_candidates, key=lambda item: item.stat().st_mtime if item.exists() else 0, reverse=True):
        try:
            return path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
    return ""


def build_resume_plan(root: Path) -> str:
    text = extract_resume_text(root)
    if not text:
        return RESUME_PLAN

    detected = []
    for label, pattern in [
        ("RAG/Agent", r"RAG|Agent|检索|rerank|BM25"),
        ("后训练", r"DPO|GRPO|SFT|LoRA|Reward"),
        ("分布式训练", r"DeepSpeed|ZeRO|DDP"),
        ("推荐/搜推", r"推荐|CTR|CVR|召回|排序|RFM"),
        ("多模态", r"Qwen.*VL|多模态|ViT|点云"),
    ]:
        if re.search(pattern, text, re.IGNORECASE):
            detected.append(label)

    detected_line = "、".join(detected) if detected else "待进一步识别"
    return RESUME_PLAN + f"\n## 简历自动识别标签\n\n{detected_line}\n"

