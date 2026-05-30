"""扩展 Bot 命令处理器 – 36个新功能统一实现。

包含以下命令组:
- 面试辅助: /salary, /negotiate, /apply, /present, /reflect, /feedback, /research,
             /prep, /review, /angle, /analyze, /thankyou, /practice
- 求职策略: /kickoff, /progress, /stories, /linkedin(未实现), /outreach(未实现)
- 项目包装: /github_proj, /jd_batch, /audit, /guide, /mod, /pack, /ready, /assess
- 简历相关: /resume_review, /profile, /material, /resume_base, /docx
- 系统增强: /directness, /meta_check, /calibrate, /story_map, /intel
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .config import Config

logger = logging.getLogger(__name__)


# ===========================================================================
# 共享工具
# ===========================================================================

def _llm_call(prompt: str, system: str = "", max_tokens: int = 2048, temperature: float = 0.6) -> tuple[str, str]:
    """统一 LLM 调用。返回 (response_text, model_info_suffix)。"""
    from .llm_client import LLMClient
    client = LLMClient()
    result = client.chat(prompt, system=system, max_tokens=max_tokens, temperature=temperature)
    model_info = f"\n\n---\n_模型: {client.last_model} ({client.last_provider})_"
    return result, model_info


def _get_resume_text(config: Config) -> str:
    from .resume import extract_resume_text
    return extract_resume_text(config.root) or "(简历未配置)"


def _resolve_jd(config: Config, arg: str) -> str:
    """解析JD参数 - 复用 feishu_bot 中的逻辑。"""
    arg = arg.strip()
    jd_dir = config.data_dir / "jd_files"
    if jd_dir.exists():
        jd_files = sorted(jd_dir.glob("*.txt"))
        if arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(jd_files):
                return jd_files[idx].read_text(encoding="utf-8")
        elif arg and len(arg) < 50:
            for f in jd_files:
                if arg.lower() in f.stem.lower():
                    return f.read_text(encoding="utf-8")
    return arg


# ===========================================================================
# #13 薪酬谈判教练 /salary
# ===========================================================================

def handle_salary(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """薪酬谈判教练：面试中如何回应薪酬问题。"""
    resume = _get_resume_text(config)
    jd_text = _resolve_jd(config, arg) if arg else ""

    prompt = f"""作为薪酬谈判教练，帮助候选人准备面试中的薪酬话题。

候选人简历:
{resume[:2000]}

{f'目标职位JD:{chr(10)}{jd_text[:2000]}' if jd_text else ''}

请提供:
### 1. 薪酬预期回答策略
面试官问"期望薪资"时的3种回答话术（分别用于不同阶段）

### 2. 市场参考范围
基于简历背景和目标岗位，给出合理薪酬区间建议（标注数据来源局限性）

### 3. 谈判要点
- 什么时候谈薪最有利
- 如何锚定高点
- 非现金福利可以谈什么（期权/RSU/签字费/远程/假期）

### 4. 常见陷阱
- "你上一份薪资多少"怎么回避
- 被压价时怎么应对
- 对方说"超出预算"怎么办

### 5. 完整话术示例
给出一段30秒话术模板。"""

    try:
        result, model_info = _llm_call(prompt, system="你是资深薪酬谈判教练，熟悉中国互联网/AI行业薪酬体系。")
        reply_fn(message_id, f"💰 **薪酬谈判建议**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Salary handler failed")
        reply_fn(message_id, f"❌ 薪酬建议生成失败: {exc}")


# ===========================================================================
# #14 Offer谈判教练 /negotiate
# ===========================================================================

def handle_negotiate(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """Offer谈判教练：拿到offer后如何谈判。"""
    prompt = f"""作为Offer谈判教练，帮助候选人拿到offer后最大化package。

候选人背景: {_get_resume_text(config)[:1500]}

{f'Offer详情/情况: {arg}' if arg else '请提供通用Offer谈判框架'}

请提供:
### 1. 谈判时间窗口
- 什么时候开始谈
- 可以拖多久
- 如何表达需要时间考虑

### 2. Package拆解谈判
| 项目 | 谈判空间 | 策略 |
|------|----------|------|
| Base薪资 | | |
| 签字费 | | |
| 年终奖 | | |
| 股权/RSU | | |
| Title/级别 | | |

### 3. 多Offer博弈
- 如何leverage其他offer
- 话术模板："我手上还有..."
- 什么情况不要bluff

### 4. 邮件/话术模板
给出一段谈判counter-offer的邮件模板。

### 5. 红线
- 什么情况直接接
- 什么情况可以走
- 谈崩了怎么收场"""

    try:
        result, model_info = _llm_call(prompt, system="你是猎头级Offer谈判专家。")
        reply_fn(message_id, f"🤝 **Offer谈判攻略**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Negotiate handler failed")
        reply_fn(message_id, f"❌ Offer谈判建议生成失败: {exc}")


# ===========================================================================
# #23 网申问答代写 /apply
# ===========================================================================

def handle_apply(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """网申问答代写：回答申请中的Why us / Why you等问题。"""
    if not arg:
        reply_fn(message_id, "用法: /apply <问题内容>\n\n例如:\n/apply Why do you want to join Google?\n/apply 请描述一次你解决复杂问题的经历(500字以内)")
        return

    resume = _get_resume_text(config)
    prompt = f"""帮候选人回答网申中的筛选问题。

候选人简历:
{resume[:2000]}

网申问题: {arg}

请生成:
### 回答（中文版）
控制在 300-500 字，突出匹配度和差异化。

### Answer（英文版）
200-350 words, same content adapted for English application.

### 写作要点
- 用了什么策略
- 如何体现匹配度
- 如何避免假大空"""

    try:
        result, model_info = _llm_call(prompt, system="你是求职文书专家，擅长写应用型问题回答。")
        reply_fn(message_id, f"✍️ **网申回答**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Apply handler failed")
        reply_fn(message_id, f"❌ 网申回答生成失败: {exc}")


# ===========================================================================
# #20 Presentation面准备 /present
# ===========================================================================

def handle_present(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """Presentation面准备：展示轮coaching。"""
    resume = _get_resume_text(config)
    topic = arg if arg else "你的核心项目/研究"

    prompt = f"""作为Presentation面试教练，帮助准备展示轮面试。

候选人简历:
{resume[:2000]}

展示主题: {topic}

请提供完整的Presentation准备方案:

### 1. 叙事框架（15-20分钟）
| 时间 | 章节 | 核心信息 | 技巧 |
|------|------|----------|------|
| 0-2min | 开场 | | |
| 2-8min | 主体1 | | |
| 8-14min | 主体2 | | |
| 14-17min | 技术深度 | | |
| 17-20min | 总结+Q&A准备 | | |

### 2. Slides结构建议
每页slide的标题+核心信息点（bullet形式）

### 3. 可能的Q&A问题
列出5-8个面试官可能追问的问题+建议回答方向

### 4. 时间管理Tips
- 超时怎么办
- 被打断怎么处理
- 时间不够如何取舍

### 5. 开场白示例
给出一段30秒开场话术。"""

    try:
        result, model_info = _llm_call(prompt, system="你是演讲和面试展示教练。", max_tokens=3000)
        reply_fn(message_id, f"🎤 **Presentation面准备**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Present handler failed")
        reply_fn(message_id, f"❌ 展示准备生成失败: {exc}")


# ===========================================================================
# #21 求职回顾 /reflect
# ===========================================================================

def handle_reflect(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """求职回顾：整个求职过程的复盘。"""
    # 获取历史数据
    history = state_mgr.get_mock_history(sender_id, limit=10) if sender_id else []
    state = state_mgr.get_state(sender_id) if sender_id else {}

    context = arg if arg else "请基于已有记录生成回顾"
    history_text = ""
    if history:
        history_text = "\n已有mock历史:\n"
        for h in history[:5]:
            history_text += f"- {h['timestamp']}: {h['jd_summary']}\n"

    prompt = f"""作为求职教练，帮助做求职全程回顾。

候选人补充说明: {context}
{history_text}
用户状态: {json.dumps(state, ensure_ascii=False)[:500] if state else '(无历史状态)'}

请生成求职回顾报告:

### 1. 时间线回顾
按阶段梳理求职全程（如果信息不足，给出结构化模板让用户填写）

### 2. 数据总结
- 投递数 / 面试数 / Offer数（如有记录）
- 各环节转化率

### 3. 成长与收获
- 技能提升
- 认知变化
- 面试表现趋势

### 4. 经验教训
- 什么策略有效
- 什么策略无效
- 哪些判断失误

### 5. 对未来的建议
- 下一份工作/求职的改进点
- 持续积累方向"""

    try:
        result, model_info = _llm_call(prompt, system="你是职业发展教练。")
        reply_fn(message_id, f"🔍 **求职回顾**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Reflect handler failed")
        reply_fn(message_id, f"❌ 求职回顾生成失败: {exc}")


# ===========================================================================
# #22 反馈记录 /feedback
# ===========================================================================

def handle_feedback(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """记录面试反馈/结果。"""
    if not arg:
        reply_fn(message_id, "用法: /feedback <反馈内容>\n\n例如:\n/feedback 字节二面通过，面试官说项目深度ok但系统设计需要加强\n/feedback 阿里简历挂，可能是背景不匹配")
        return

    if not sender_id:
        reply_fn(message_id, "⚠️ 无法识别用户身份，无法保存反馈。")
        return

    # 保存到用户状态
    state = state_mgr.get_state(sender_id)
    feedbacks = state.get("feedbacks", [])
    from .models import now_iso
    feedbacks.append({"time": now_iso(), "content": arg})
    state["feedbacks"] = feedbacks[-20:]  # 保留最近20条
    state_mgr.set_state(sender_id, state)

    # AI分析反馈
    all_fb = "\n".join(f"- {f['time'][:10]}: {f['content']}" for f in feedbacks[-10:])
    prompt = f"""用户记录了新的面试反馈:
最新: {arg}

历史反馈:
{all_fb}

请简短分析:
1. 反馈要点总结（1-2句）
2. 模式识别（如果多条反馈有共同点）
3. 建议的下一步行动"""

    try:
        result, model_info = _llm_call(prompt, system="你是面试教练。简洁分析反馈。", max_tokens=512)
        reply_fn(message_id, f"📝 反馈已记录 ✓\n\n{result}{model_info}")
    except Exception:
        reply_fn(message_id, "📝 反馈已记录 ✓（AI分析跳过）")


# ===========================================================================
# #11 公司调研 /research
# ===========================================================================

def handle_research(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """公司调研：技术栈+面试流程+文化。"""
    if not arg:
        reply_fn(message_id, "用法: /research <公司名称>\n\n例如: /research 字节跳动\n/research Google Brain")
        return

    prompt = f"""对以下公司进行面试导向的深度调研:

目标公司: {arg}

请提供:

### 1. 公司概况
- 主营业务 & 最新动态
- 技术团队规模 & 组织架构
- 核心技术方向

### 2. 技术栈
- 主要编程语言 & 框架
- 基础设施 & 云服务
- AI/ML相关技术（如适用）

### 3. 面试流程
- 典型面试轮次和重点
- 常见面试题类型
- 面试风格（追问型/发散型/编码型）

### 4. 文化特点
- 工作节奏 & WLB
- 技术氛围 & 成长空间
- 内部晋升 & 技术影响力

### 5. 面试建议
- 这家公司最看重什么
- 面试时应该突出什么
- 需要避免的雷区

### 6. 参考信息
标注哪些信息可能过时，建议用户自行验证。"""

    try:
        result, model_info = _llm_call(prompt, system="你是求职调研专家。基于公开信息提供面试导向的公司分析。标注信息可能的时效性局限。", max_tokens=3000)
        reply_fn(message_id, f"🏢 **{arg} 面试调研**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Research handler failed")
        reply_fn(message_id, f"❌ 公司调研生成失败: {exc}")


# ===========================================================================
# #12 面试前Prep Brief /prep
# ===========================================================================

def handle_prep(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """面试前1-2小时快速准备材料。"""
    jd_text = _resolve_jd(config, arg) if arg else ""
    resume = _get_resume_text(config)

    if not jd_text:
        reply_fn(message_id, "用法: /prep <JD文本|编号|公司名>\n\n面试前1-2小时的全面准备Brief。")
        return

    prompt = f"""为候选人生成面试前快速准备Brief（面试前1-2小时阅读）。

简历:
{resume[:2000]}

目标JD:
{jd_text[:2500]}

请生成一份面试准备Brief:

### ⏰ 时间分配建议（总计90分钟）
| 时间 | 任务 | 重点 |
|------|------|------|

### 🎯 关键匹配点
列出简历与JD最匹配的3-5个亮点，每个配一句话术

### ⚠️ 潜在弱点
面试官可能质疑的2-3点 + 防御话术

### 📋 必备故事(STAR)
为最可能的3个行为面试题准备story outline

### ❓ 技术热身题
5道这个岗位最可能问到的技术题（含答题要点）

### 🙋 你该问面试官的
3个能展示你认真准备的问题

### 💪 开场自我介绍
60秒版本的self-intro（针对此JD定制）"""

    try:
        result, model_info = _llm_call(prompt, system="你是面试准备专家。生成简洁实用的prep材料。", max_tokens=3000)
        reply_fn(message_id, f"📋 **面试准备Brief**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Prep handler failed")
        reply_fn(message_id, f"❌ Prep Brief生成失败: {exc}")


# ===========================================================================
# #52 项目叙事角度切换 /angle
# ===========================================================================

def handle_angle(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """同一项目从不同角度讲述。"""
    resume = _get_resume_text(config)

    if not arg:
        reply_fn(message_id, "用法: /angle <项目名或描述>\n\n从产品/技术/运营/商业四个角度讲同一个项目。\n也可以指定角度: /angle 项目名 技术")
        return

    # 解析是否指定了角度
    angles = ["技术深度", "产品思维", "运营增长", "商业价值"]
    specified_angle = ""
    for a in ["技术", "产品", "运营", "商业"]:
        if arg.endswith(a):
            specified_angle = a
            arg = arg[:-len(a)].strip()
            break

    prompt = f"""将以下项目从{'多个' if not specified_angle else specified_angle}角度重新讲述。

候选人简历:
{resume[:2000]}

目标项目: {arg}

{'请从以下4个角度各写一版讲述:' if not specified_angle else f'请从{specified_angle}角度深度讲述:'}

### 技术深度视角
强调: 架构选型、技术挑战、性能优化、创新点
话术模板: "这个项目的核心技术挑战是..."

### 产品思维视角
强调: 用户痛点、需求分析、方案权衡、数据验证
话术模板: "我们发现用户的核心问题是..."

### 运营增长视角
强调: 指标体系、增长策略、用户反馈、迭代过程
话术模板: "上线后核心指标表现为..."

### 商业价值视角
强调: ROI、成本优化、营收贡献、市场影响
话术模板: "这个项目为公司带来了..."

每个角度: 一段3-5句话的面试回答 + 可能的追问"""

    try:
        result, model_info = _llm_call(prompt, system="你是面试叙事教练。帮助从不同角度讲项目故事。", max_tokens=2500)
        reply_fn(message_id, f"🔄 **项目多角度讲述**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Angle handler failed")
        reply_fn(message_id, f"❌ 角度切换生成失败: {exc}")


# ===========================================================================
# #53 面试模式选择 /mock_mode
# ===========================================================================

def handle_mock_mode(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """设置面试模式：友好/标准/高压。"""
    modes = {"friendly": "友好复盘模式", "standard": "标准模式", "hard": "高压追问模式"}
    if not arg or arg not in modes:
        current = "standard"
        if sender_id:
            state = state_mgr.get_state(sender_id)
            current = state.get("mock_mode", "standard")
        text = "🎯 面试模式设置:\n\n"
        for k, v in modes.items():
            marker = " ← 当前" if k == current else ""
            text += f"  /mock_mode {k} – {v}{marker}\n"
        text += "\n- friendly: 温和反馈，多鼓励\n- standard: 客观评价\n- hard: 高压追问，挑刺"
        reply_fn(message_id, text)
        return

    if sender_id:
        state = state_mgr.get_state(sender_id)
        state["mock_mode"] = arg
        state_mgr.set_state(sender_id, state)

    reply_fn(message_id, f"✓ 面试模式已切换为: **{modes[arg]}**\n后续 /mock_start 将使用此模式。")


# ===========================================================================
# #28 Directness分级 /directness
# ===========================================================================

def handle_directness(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """设置反馈直接程度。"""
    levels = {"1": "温和（多鼓励少批评）", "2": "委婉（先肯定再建议）", "3": "客观（优缺点均衡）",
              "4": "直白（不留情面指出问题）", "5": "极度直白（模拟最严格面试官）"}
    if not arg or arg not in levels:
        current = "3"
        if sender_id:
            state = state_mgr.get_state(sender_id)
            current = state.get("directness", "3")
        text = "🎚️ 反馈直接程度设置:\n\n"
        for k, v in levels.items():
            marker = " ← 当前" if k == current else ""
            text += f"  /directness {k} – {v}{marker}\n"
        reply_fn(message_id, text)
        return

    if sender_id:
        state = state_mgr.get_state(sender_id)
        state["directness"] = arg
        state_mgr.set_state(sender_id, state)

    reply_fn(message_id, f"✓ 反馈直接程度已设为 Level {arg}: **{levels[arg]}**")


# ===========================================================================
# #26 教练元检查 /meta
# ===========================================================================

def handle_meta(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """教练元检查：回顾使用情况+调整建议。"""
    state = state_mgr.get_state(sender_id) if sender_id else {}
    history = state_mgr.get_mock_history(sender_id, limit=10) if sender_id else []

    prompt = f"""作为AI面试教练的元检查模块，分析用户使用情况。

用户状态: {json.dumps(state, ensure_ascii=False)[:1000] if state else '(无状态)'}
Mock历史数: {len(history)}
{f"最近mock: {history[0]['jd_summary']}" if history else ''}

请进行元检查:

### 1. 使用概况
- 活跃程度评估
- 常用功能
- 准备阶段判断（早期/中期/冲刺期）

### 2. 进度评估
- 你觉得用户目前处于什么阶段
- 是否需要调整教练方向

### 3. 建议
- 接下来应该重点练习什么
- 哪些功能还没用但应该用
- 准备节奏是否合理

### 4. 自问
"这个方向对吗？要调整吗？"—— 给用户一个反思提示"""

    try:
        result, model_info = _llm_call(prompt, system="你是元教练。定期帮用户review准备方向。", max_tokens=1024)
        reply_fn(message_id, f"🔄 **教练元检查**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 元检查失败: {exc}")


# ===========================================================================
# #3 面试转录分析 /analyze
# ===========================================================================

def handle_analyze(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """面试转录分析：粘贴面试文字稿，逐题评分。"""
    if not arg or len(arg) < 50:
        reply_fn(message_id, "用法: /analyze <面试文字稿>\n\n将面试录音转文字后粘贴，AI会逐题评分+诊断根因。\n文字稿长度建议 200字以上。")
        return

    resume = _get_resume_text(config)

    prompt = f"""你是面试评估专家。以下是一段面试转录文字稿，请逐题分析。

候选人简历:
{resume[:1500]}

面试文字稿:
{arg[:6000]}

请按以下格式分析:

### 逐题评分

对每道识别到的面试题:
| # | 问题摘要 | 评分(1-5) | 亮点 | 问题 | 根因 |
|---|----------|-----------|------|------|------|

根因分类(12种):
缺深度/表达差/紧张/离题/缺准备/逻辑混乱/过于冗长/缺具体数据/没有STAR/自信不足/没听清题/时间分配差

### 五维总评
| 维度 | 得分 | 说明 |
|------|------|------|
| 内容实质(Substance) | /5 | |
| 表达结构(Structure) | /5 | |
| 相关性(Relevance) | /5 | |
| 可信度(Credibility) | /5 | |
| 差异化(Differentiation) | /5 | |

### 关键改进点
最重要的3个可操作改进建议

### 如果重来一次
对表现最差的那道题，给出一个完整的示范回答"""

    try:
        result, model_info = _llm_call(prompt, system="你是面试评估专家。严格客观打分。", max_tokens=3000)
        reply_fn(message_id, f"📊 **面试转录分析**\n\n{result}{model_info}")
    except Exception as exc:
        logger.exception("Analyze handler failed")
        reply_fn(message_id, f"❌ 转录分析失败: {exc}")


# ===========================================================================
# #2 分级练习训练 /practice
# ===========================================================================

def handle_practice(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """分级练习训练：8阶段。"""
    stages = {
        "1": "暖身基础题", "2": "标准行为面试", "3": "技术深度追问",
        "4": "即兴应变题", "5": "角色扮演(面试官视角)", "6": "高压连续追问",
        "7": "Case面试/系统设计", "8": "综合模拟(全流程)"
    }

    if not arg or arg not in stages:
        current = "1"
        if sender_id:
            state = state_mgr.get_state(sender_id)
            current = state.get("practice_level", "1")
        text = "🎓 **分级练习训练**\n\n"
        text += "阶段 | 类型 | 状态\n---|---|---\n"
        for k, v in stages.items():
            marker = " ← 当前" if k == current else ""
            text += f"{k} | {v}{marker}\n"
        text += f"\n使用: /practice <阶段编号>\n当前阶段: {current}"
        reply_fn(message_id, text)
        return

    stage = arg
    stage_name = stages[stage]
    jd_text = ""
    if sender_id:
        state = state_mgr.get_state(sender_id)
        state["practice_level"] = stage
        state_mgr.set_state(sender_id, state)

    resume = _get_resume_text(config)

    prompts_by_stage = {
        "1": "生成3道简单的暖身题（自我介绍、职业规划、优缺点类），附答题要点。",
        "2": "生成3道标准行为面试题（STAR类：困难项目、团队冲突、失败经历），附评分标准。",
        "3": "生成3道技术深度追问题（基于简历项目，追问架构/性能/原理），附追问链。",
        "4": "生成3道即兴应变题（意外情况、压力测试、创意问题），附评价维度。",
        "5": "角色反转：假设候选人是面试官，给他3个候选人回答让他评分（训练面试官视角）。",
        "6": "生成1道题+5层追问链（模拟面试官连续追问直到答不出），附每层期望答案。",
        "7": "生成1道系统设计题/Case题（含需求澄清、方案设计、trade-off分析），附评分维度。",
        "8": "模拟完整30分钟面试流程：开场→行为题→技术题→设计题→提问环节，每环节1题。"
    }

    prompt = f"""为候选人生成第{stage}阶段({stage_name})的练习题。

简历:
{resume[:2000]}

要求: {prompts_by_stage[stage]}

对每道题:
1. 题目
2. 考察点
3. 答题框架/要点
4. 好答案示例（要点，非完整回答）"""

    try:
        result, model_info = _llm_call(prompt, system="你是面试训练教练。根据阶段难度出题。", max_tokens=2500)
        reply_fn(message_id, f"🎓 **阶段{stage}: {stage_name}**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 练习题生成失败: {exc}")


# ===========================================================================
# #7 STAR故事库 /stories
# ===========================================================================

def handle_stories(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """STAR故事库：录入/管理/匹配个人故事。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份才能使用故事库。")
        return

    state = state_mgr.get_state(sender_id)
    stories = state.get("stories", [])

    # 子命令解析
    if not arg:
        text = "📖 **STAR故事库**\n\n"
        if stories:
            for i, s in enumerate(stories, 1):
                text += f"{i}. **{s['title']}** [{s.get('tags', '未分类')}]\n"
                text += f"   {s['content'][:80]}...\n\n"
        else:
            text += "_故事库为空_\n\n"
        text += "命令:\n"
        text += "  /stories add <标题>|<STAR内容> – 录入新故事\n"
        text += "  /stories match <JD|面试题> – 匹配合适的故事\n"
        text += "  /stories del <编号> – 删除故事\n"
        text += "  /stories tag <编号> <标签> – 打标签"
        reply_fn(message_id, text)
        return

    if arg.startswith("add "):
        parts = arg[4:].split("|", 1)
        title = parts[0].strip()
        content = parts[1].strip() if len(parts) > 1 else ""
        if not title:
            reply_fn(message_id, "格式: /stories add <标题>|<STAR内容>")
            return

        # 如果没有content，用LLM帮忙生成STAR结构
        if not content:
            reply_fn(message_id, "格式: /stories add <标题>|<STAR内容>\n\n示例: /stories add 性能优化|S:电商系统QPS翻倍需求 T:3天内完成 A:引入缓存+异步 R:QPS提升300%")
            return

        # 自动打标签
        tags = "未分类"
        try:
            tag_result, _ = _llm_call(
                f"给这个故事打1-2个标签(从以下选择): 领导力/技术难题/团队协作/创新/失败教训/客户导向/抗压/沟通\n\n故事: {title} - {content[:200]}",
                system="只输出标签，用逗号分隔。",
                max_tokens=50
            )
            tags = tag_result.strip()
        except Exception:
            pass

        stories.append({"title": title, "content": content, "tags": tags})
        state["stories"] = stories
        state_mgr.set_state(sender_id, state)
        reply_fn(message_id, f"✓ 故事已录入: **{title}** [标签: {tags}]\n当前共 {len(stories)} 个故事。")

    elif arg.startswith("match "):
        query = arg[6:].strip()
        if not stories:
            reply_fn(message_id, "故事库为空，先用 /stories add 录入故事。")
            return

        stories_text = "\n".join(f"{i+1}. [{s.get('tags','')}] {s['title']}: {s['content'][:100]}" for i, s in enumerate(stories))
        prompt = f"""从故事库中匹配适合回答以下面试题的故事:

面试题/JD: {query}

故事库:
{stories_text}

请:
1. 推荐最匹配的1-2个故事（编号+理由）
2. 给出怎么用这个故事回答的话术框架
3. 如果没有完美匹配，建议补录什么类型的故事"""

        try:
            result, model_info = _llm_call(prompt, system="你是面试故事匹配专家。", max_tokens=1024)
            reply_fn(message_id, f"🎯 **故事匹配**\n\n{result}{model_info}")
        except Exception as exc:
            reply_fn(message_id, f"❌ 匹配失败: {exc}")

    elif arg.startswith("del "):
        try:
            idx = int(arg[4:].strip()) - 1
            if 0 <= idx < len(stories):
                removed = stories.pop(idx)
                state["stories"] = stories
                state_mgr.set_state(sender_id, state)
                reply_fn(message_id, f"✓ 已删除故事: {removed['title']}")
            else:
                reply_fn(message_id, "编号无效。")
        except ValueError:
            reply_fn(message_id, "格式: /stories del <编号>")

    elif arg.startswith("tag "):
        parts = arg[4:].strip().split(None, 1)
        if len(parts) < 2:
            reply_fn(message_id, "格式: /stories tag <编号> <标签>")
            return
        try:
            idx = int(parts[0]) - 1
            if 0 <= idx < len(stories):
                stories[idx]["tags"] = parts[1]
                state["stories"] = stories
                state_mgr.set_state(sender_id, state)
                reply_fn(message_id, f"✓ 故事 #{idx+1} 标签已更新为: {parts[1]}")
            else:
                reply_fn(message_id, "编号无效。")
        except ValueError:
            reply_fn(message_id, "格式: /stories tag <编号> <标签>")
    else:
        reply_fn(message_id, "未知子命令。用 /stories 查看帮助。")


# ===========================================================================
# #24 Kickoff建档 /kickoff
# ===========================================================================

def handle_kickoff(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """初始化个人档案+制定教练计划。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份。")
        return

    resume = _get_resume_text(config)
    state = state_mgr.get_state(sender_id)

    if state.get("kickoff_done") and not arg:
        reply_fn(message_id, "已完成建档。发 /kickoff reset 重置，或 /kickoff update <补充信息> 更新。")
        return

    if arg == "reset":
        state.pop("kickoff_done", None)
        state.pop("profile", None)
        state_mgr.set_state(sender_id, state)
        reply_fn(message_id, "✓ 已重置建档信息。重新发 /kickoff 开始。")
        return

    extra = arg if arg and arg != "reset" else ""

    prompt = f"""作为AI面试教练，为用户建立初始档案。

简历:
{resume[:2000]}

用户补充信息: {extra if extra else '(无额外信息)'}

请生成:

### 1. 个人档案摘要
- 背景定位（一句话）
- 核心技能栈
- 经验年限 & 级别判断
- 求职阶段判断

### 2. 优劣势分析
| 优势 | 劣势 | 建议 |
|------|------|------|

### 3. 教练计划（4周）
| 周 | 重点 | 每日任务 | 里程碑 |
|---|------|----------|---------|
| 1 | | | |
| 2 | | | |
| 3 | | | |
| 4 | | | |

### 4. 推荐使用路径
按顺序建议使用哪些命令：
1. 先做什么
2. 然后做什么
3. 最后做什么

### 5. 下一步
给出立即可以做的一个动作。"""

    try:
        result, model_info = _llm_call(prompt, system="你是系统性的面试教练。建立档案并制定计划。", max_tokens=2500)
        state["kickoff_done"] = True
        state["profile"] = {"resume_hash": hash(resume[:500]), "extra": extra}
        state_mgr.set_state(sender_id, state)
        reply_fn(message_id, f"🚀 **教练建档完成**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 建档失败: {exc}")


# ===========================================================================
# #27 校准引擎 /calibrate
# ===========================================================================

def handle_calibrate(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """校准引擎：对比AI评分与实际面试结果。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份。")
        return

    state = state_mgr.get_state(sender_id)
    feedbacks = state.get("feedbacks", [])
    history = state_mgr.get_mock_history(sender_id, limit=10)

    if not arg and not feedbacks and not history:
        reply_fn(message_id, "📐 **校准引擎**\n\n用法:\n  /calibrate <实际面试结果>\n\n例如: /calibrate 字节二面通过了，之前mock评分3.5\n\n需要积累mock记录+真实反馈才能校准。先用 /mock_start 练习，用 /feedback 记录结果。")
        return

    if arg:
        calibrations = state.get("calibrations", [])
        from .models import now_iso
        calibrations.append({"time": now_iso(), "content": arg})
        state["calibrations"] = calibrations[-20:]
        state_mgr.set_state(sender_id, state)

    calibrations = state.get("calibrations", [])
    fb_text = "\n".join(f"- {f['content']}" for f in feedbacks[-5:])
    cal_text = "\n".join(f"- {c['content']}" for c in calibrations[-5:])
    hist_text = "\n".join(f"- {h['jd_summary']}: mock评价片段..." for h in history[:5])

    prompt = f"""分析AI评分与真实面试结果的偏差，进行校准。

Mock历史:
{hist_text if hist_text else '(无)'}

真实反馈:
{fb_text if fb_text else '(无)'}

校准数据:
{cal_text if cal_text else '(无)'}

请分析:
### 1. 校准结果
- AI评分倾向（偏高/准确/偏低）
- 哪些维度偏差最大

### 2. 偏差原因
- 可能的系统性偏差

### 3. 调整建议
- 用户应该如何解读AI评分
- 哪些信号更可靠"""

    try:
        result, model_info = _llm_call(prompt, system="你是评分校准专家。", max_tokens=1024)
        reply_fn(message_id, f"📐 **校准分析**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 校准失败: {exc}")


# ===========================================================================
# #29 故事映射引擎 /story_map
# ===========================================================================

def handle_story_map(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """故事映射：面试前自动匹配故事到问题。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份。")
        return

    state = state_mgr.get_state(sender_id)
    stories = state.get("stories", [])
    resume = _get_resume_text(config)

    jd_text = _resolve_jd(config, arg) if arg else ""
    if not jd_text:
        reply_fn(message_id, "用法: /story_map <JD|编号>\n\n自动将你的故事映射到这个JD可能的面试题上。\n\n先用 /stories add 录入故事。")
        return

    stories_text = ""
    if stories:
        stories_text = "已有故事:\n" + "\n".join(f"  {i+1}. [{s.get('tags','')}] {s['title']}: {s['content'][:80]}" for i, s in enumerate(stories))
    else:
        stories_text = "(故事库为空，将基于简历推测)"

    prompt = f"""面试前故事映射：为JD可能的面试题匹配故事。

JD:
{jd_text[:2000]}

简历:
{resume[:1500]}

{stories_text}

请生成:
### 面试题 → 故事映射表
| 可能的面试题 | 推荐故事 | 讲法要点 |
|-------------|---------|---------|
| (列出8-10道最可能的题) | | |

### 空缺分析
- 哪些可能的题目没有合适的故事覆盖
- 建议补录什么类型的故事

### 万能故事
如果有一个故事可以万能覆盖多题，标注出来。"""

    try:
        result, model_info = _llm_call(prompt, system="你是面试故事映射专家。", max_tokens=2500)
        reply_fn(message_id, f"🗺️ **故事映射**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 故事映射失败: {exc}")


# ===========================================================================
# #30 面试智能数据库 /intel
# ===========================================================================

def handle_intel(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """面试智能数据库：记录各公司面试模式。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份。")
        return

    state = state_mgr.get_state(sender_id)
    intel_db = state.get("intel", {})

    if not arg:
        if not intel_db:
            reply_fn(message_id, "🗂️ **面试情报库**\n\n_(空)_\n\n用法:\n  /intel add <公司> | <情报内容>\n  /intel <公司名> – 查看该公司情报\n  /intel list – 列出所有公司")
        else:
            text = "🗂️ **面试情报库**\n\n"
            for company, entries in intel_db.items():
                text += f"- **{company}** ({len(entries)}条记录)\n"
            text += "\n发 /intel <公司名> 查看详情"
            reply_fn(message_id, text)
        return

    if arg.startswith("add "):
        parts = arg[4:].split("|", 1)
        if len(parts) < 2:
            reply_fn(message_id, "格式: /intel add <公司名> | <情报内容>\n\n例如: /intel add 字节 | 三面制，第二面是team lead，喜欢问系统设计")
            return
        company = parts[0].strip()
        content = parts[1].strip()
        from .models import now_iso
        if company not in intel_db:
            intel_db[company] = []
        intel_db[company].append({"time": now_iso(), "content": content})
        state["intel"] = intel_db
        state_mgr.set_state(sender_id, state)
        reply_fn(message_id, f"✓ 已记录 **{company}** 情报。当前该公司共 {len(intel_db[company])} 条。")

    elif arg == "list":
        if not intel_db:
            reply_fn(message_id, "情报库为空。")
        else:
            text = "公司列表:\n" + "\n".join(f"  - {c} ({len(e)}条)" for c, e in intel_db.items())
            reply_fn(message_id, text)

    else:
        # 查看某公司
        company = arg.strip()
        entries = intel_db.get(company)
        if not entries:
            # 模糊匹配
            for c in intel_db:
                if company.lower() in c.lower() or c.lower() in company.lower():
                    entries = intel_db[c]
                    company = c
                    break
        if not entries:
            reply_fn(message_id, f"未找到 '{company}' 的情报。用 /intel add {company} | <内容> 录入。")
            return

        text = f"🗂️ **{company} 面试情报**\n\n"
        for e in entries:
            text += f"- [{e['time'][:10]}] {e['content']}\n"
        reply_fn(message_id, text)


# ===========================================================================
# #32 按JD找开源项目 /github_proj
# ===========================================================================

def handle_github_proj(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """按JD技术词搜索GitHub项目推荐。"""
    if not arg:
        reply_fn(message_id, "用法: /github_proj <JD文本|技术关键词>\n\n根据JD技术栈在GitHub搜索适合写进简历的项目。")
        return

    jd_text = _resolve_jd(config, arg) if arg else arg

    prompt = f"""根据以下JD/技术关键词，推荐3-5个适合做简历项目的GitHub开源项目。

JD/关键词:
{jd_text[:2000]}

对每个推荐项目，请提供:

### 项目 1: [名称]
- **GitHub搜索关键词**: (用户可直接搜索的词)
- **为什么适合**: 与JD技术栈的匹配点
- **Stars范围**: 推荐多大规模的项目(太大难改，太小没价值)
- **改造空间**: 可以做什么改进/扩展
- **面试可讲点**: 做了这个项目面试时可以怎么讲
- **学习成本**: 上手需要多久

### 选择建议
- 哪个项目性价比最高
- 应该避免什么类型的项目
- 时间有限只能做1个选哪个"""

    try:
        result, model_info = _llm_call(prompt, system="你是开源项目推荐专家，帮助求职者找到适合包装的项目。", max_tokens=2500)
        reply_fn(message_id, f"🔍 **GitHub项目推荐**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 项目推荐失败: {exc}")


# ===========================================================================
# #31 批量JD分流 /jd_batch
# ===========================================================================

def handle_jd_batch(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """批量JD对比分流。"""
    jd_dir = config.data_dir / "jd_files"
    if not jd_dir.exists():
        reply_fn(message_id, "没有找到已存储的JD文件。先用 /jd 分析几个JD。")
        return

    jd_files = sorted(jd_dir.glob("*.txt"))
    if len(jd_files) < 2:
        reply_fn(message_id, "至少需要2个已存储的JD才能对比。当前只有1个。")
        return

    resume = _get_resume_text(config)

    # 读取所有JD
    jds_text = ""
    for i, f in enumerate(jd_files[:8], 1):  # 最多对比8个
        content = f.read_text(encoding="utf-8")[:800]
        jds_text += f"\n---\nJD #{i}: {f.stem}\n{content}\n"

    prompt = f"""批量对比以下JD，帮候选人决定投递优先级。

候选人简历:
{resume[:1500]}

已存储的JD:
{jds_text}

请生成:
### JD对比矩阵
| # | 职位 | 匹配度 | 难度 | 薪资潜力 | 成长性 | 推荐指数 |
|---|------|--------|------|----------|--------|----------|

### 优先级排序
1. 最值得投的（理由）
2. ...

### 策略建议
- 哪些可以海投
- 哪些需要重点准备
- 哪些建议放弃（理由）

### 准备计划
按优先级建议准备顺序和时间分配。"""

    try:
        result, model_info = _llm_call(prompt, system="你是求职策略顾问。帮助候选人做JD优先级决策。", max_tokens=2500)
        reply_fn(message_id, f"📊 **JD批量分流**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 批量分流失败: {exc}")


# ===========================================================================
# #34 项目代码审计 /audit
# ===========================================================================

def handle_audit(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """项目代码审计：分析项目结构。"""
    if not arg:
        reply_fn(message_id, "用法: /audit <GitHub URL 或项目描述>\n\n分析项目结构，找出核心链路、入口点和面试可讲点。")
        return

    prompt = f"""作为代码审计专家，对以下项目/仓库进行面试导向的分析。

项目信息: {arg}

请分析（如果是URL可以推测项目结构，如果是描述则给出通用分析框架）:

### 1. 项目概览
- 主要功能
- 技术栈
- 代码规模估算

### 2. 核心架构
- 入口文件
- 核心数据流
- 关键模块划分

### 3. 可讲的技术亮点
- 设计模式使用
- 性能优化点
- 工程实践

### 4. 面试切入点
- 如果面试官问"介绍下这个项目"怎么答
- 可能的追问方向
- 需要准备的底层原理

### 5. 改造建议
- 低成本高回报的改进点
- 可以加什么feature来增加深度

### ⚠️ 注意
如果无法确定具体代码，会基于常见同类项目给出通用分析。建议clone后实际阅读确认。"""

    try:
        result, model_info = _llm_call(prompt, system="你是代码审计和面试包装专家。", max_tokens=2500)
        reply_fn(message_id, f"🔎 **项目审计分析**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 审计分析失败: {exc}")


# ===========================================================================
# #35 项目跑通指导 /guide
# ===========================================================================

def handle_guide(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """项目跑通指导：从clone到运行。"""
    if not arg:
        reply_fn(message_id, "用法: /guide <项目URL或名称> [级别]\n\n级别:\n  quick – 只跑核心demo\n  full – 完整本地部署\n  prod – 生产级部署")
        return

    # 解析级别
    level = "quick"
    for lv in ["quick", "full", "prod"]:
        if arg.endswith(lv):
            level = lv
            arg = arg[:-len(lv)].strip()
            break

    levels_desc = {"quick": "快速Demo（最少步骤跑起来）", "full": "完整本地部署", "prod": "生产级部署"}

    prompt = f"""作为DevOps导师，指导用户将以下项目跑通。

项目: {arg}
目标级别: {levels_desc[level]}

请生成分步指南:

### 环境准备
- 系统要求
- 依赖安装（精确命令）
- 配置文件模板

### 分步操作
```bash
# Step 1: Clone
# Step 2: 安装依赖
# Step 3: 配置
# Step 4: 运行
```

### 常见问题
| 错误 | 原因 | 解决 |
|------|------|------|

### 验证方法
怎么确认跑通了

### 下一步
跑通后可以做什么改动来理解代码"""

    try:
        result, model_info = _llm_call(prompt, system="你是项目部署专家。给出精确可执行的步骤。", max_tokens=2500)
        reply_fn(message_id, f"📖 **项目跑通指南 [{levels_desc[level]}]**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 跑通指南生成失败: {exc}")


# ===========================================================================
# #36 魔改方案推荐 /mod
# ===========================================================================

def handle_mod(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """魔改方案推荐：低/中/高风险的改造菜单。"""
    if not arg:
        reply_fn(message_id, "用法: /mod <项目名或描述>\n\n为已有开源项目推荐改造方案（面试可讲版）。")
        return

    resume = _get_resume_text(config)

    prompt = f"""为以下项目推荐面试导向的魔改方案。

项目: {arg}
候选人背景: {resume[:1000]}

请按风险级别给出改造菜单:

### 🟢 低风险改造（1-2天）
| 改造项 | 技术点 | 面试可讲 | 验收标准 |
|--------|--------|----------|----------|
| | | | |

### 🟡 中风险改造（3-5天）
| 改造项 | 技术点 | 面试可讲 | 验收标准 |
|--------|--------|----------|----------|
| | | | |

### 🔴 高风险改造（1-2周）
| 改造项 | 技术点 | 面试可讲 | 验收标准 |
|--------|--------|----------|----------|
| | | | |

### 推荐路径
- 时间有限只做1个选哪个
- 时间充裕的最优组合
- 每个改造的面试讲法（一句话版）"""

    try:
        result, model_info = _llm_call(prompt, system="你是开源项目包装专家。", max_tokens=2500)
        reply_fn(message_id, f"🔧 **魔改方案**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 魔改方案生成失败: {exc}")


# ===========================================================================
# #37 Interview Pack生成 /pack
# ===========================================================================

def handle_pack(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """一键生成Interview Pack。"""
    resume = _get_resume_text(config)
    jd_text = _resolve_jd(config, arg) if arg else ""

    if not arg:
        reply_fn(message_id, "用法: /pack <JD文本|编号>\n\n一键生成完整面试准备包：简历亮点+讲稿+Q&A+技术要点。")
        return

    prompt = f"""一键生成完整的Interview Preparation Pack。

简历:
{resume[:2000]}

JD:
{jd_text[:2000]}

请生成:

### 📄 简历亮点卡
针对此JD的3-5个核心卖点，每个一句话

### 🎤 项目讲稿
核心项目的1分钟版面试讲稿

### ❓ 预期Q&A
| 面试题 | 答题要点 | 陷阱 |
|--------|----------|------|
| (列10题) | | |

### 🧠 技术热身
5个必须复习的技术知识点（含要点）

### 💡 差异化亮点
你与其他候选人相比的2-3个独特卖点

### 🙋 你的提问
3个该问面试官的问题

### ⏰ 面试当天Checklist
面试前30分钟的准备清单"""

    try:
        result, model_info = _llm_call(prompt, system="你是面试准备专家。生成完整一站式准备包。", max_tokens=3500)
        reply_fn(message_id, f"📦 **Interview Pack**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ Pack生成失败: {exc}")


# ===========================================================================
# #38 投递就绪检查 /ready
# ===========================================================================

def handle_ready(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """投递就绪检查：能投/能面/能讲的检查表。"""
    resume = _get_resume_text(config)
    jd_text = _resolve_jd(config, arg) if arg else ""

    prompt = f"""投递就绪度检查（Readiness Gate）。

简历:
{resume[:2000]}

{f'目标JD:{chr(10)}{jd_text[:1500]}' if jd_text else '(通用检查)'}

请逐项检查:

### ✅ 投递就绪 (Resume Ready)
| 检查项 | 状态 | 建议 |
|--------|------|------|
| 简历与JD匹配度 | ✓/✗ | |
| 关键词覆盖 | ✓/✗ | |
| 项目数量充足 | ✓/✗ | |
| 量化数据有说服力 | ✓/✗ | |
| 格式ATS友好 | ✓/✗ | |

### ✅ 面试就绪 (Interview Ready)
| 检查项 | 状态 | 建议 |
|--------|------|------|
| 自我介绍准备 | ✓/✗ | |
| STAR故事准备 | ✓/✗ | |
| 技术基础复习 | ✓/✗ | |
| 项目深度准备 | ✓/✗ | |
| 公司了解 | ✓/✗ | |

### ✅ 讲述就绪 (Presentation Ready)
| 检查项 | 状态 | 建议 |
|--------|------|------|
| 核心项目讲稿 | ✓/✗ | |
| 技术方案能画出来 | ✓/✗ | |
| demo/代码可展示 | ✓/✗ | |

### 📊 总体就绪度
X/15 通过 → 建议：可以投递/还需准备/暂缓投递

### 🚨 阻塞项
必须解决的问题（如果有）"""

    try:
        result, model_info = _llm_call(prompt, system="你是求职准备度评估专家。", max_tokens=2500)
        reply_fn(message_id, f"✅ **投递就绪检查**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 就绪检查失败: {exc}")


# ===========================================================================
# #39 用户水平评估 /assess
# ===========================================================================

def handle_assess(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """用户水平评估：判断准备阶段。"""
    resume = _get_resume_text(config)

    prompt = f"""评估候选人当前的面试准备水平。

简历:
{resume[:2000]}

额外信息: {arg if arg else '(仅基于简历评估)'}

请评估:

### 1. 总体级别判定
| 级别 | 描述 | 是否匹配 |
|------|------|----------|
| L0-入门 | 0基础，没做过项目 | |
| L1-课程 | 有课程项目，无实习 | |
| L2-项目 | 有个人/开源项目 | |
| L3-实习 | 有实习经历 | |
| L4-初级 | 1-2年工作经验 | |
| L5-中级 | 3-5年，有独立负责的系统 | |

**判定: L?**

### 2. 各维度打分
| 维度 | 分数(1-5) | 说明 |
|------|-----------|------|
| 技术深度 | | |
| 项目经验 | | |
| 表达能力 | | |
| 面试技巧 | | |
| 市场竞争力 | | |

### 3. 适合的目标岗位
- 保底目标
- 冲刺目标
- 梦想目标

### 4. 提升路径
从当前级别到下一级需要做什么"""

    try:
        result, model_info = _llm_call(prompt, system="你是人才评估专家。客观评估候选人水平。")
        reply_fn(message_id, f"📊 **水平评估**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 水平评估失败: {exc}")


# ===========================================================================
# #42 多模板简历系统 /template
# ===========================================================================

def handle_template(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """多模板简历系统。"""
    templates = {
        "standard": "中文标准（适合国内互联网）",
        "ats": "英文ATS友好（适合外企）",
        "academic": "学术简历（适合研究岗）",
        "brief": "一页精简版"
    }

    if not arg or arg.split()[0] not in templates:
        text = "📝 **简历模板系统**\n\n"
        for k, v in templates.items():
            text += f"  /template {k} [JD] – {v}\n"
        text += "\n示例: /template ats 字节AI工程师"
        reply_fn(message_id, text)
        return

    parts = arg.split(None, 1)
    tmpl = parts[0]
    jd_hint = parts[1] if len(parts) > 1 else ""
    resume = _get_resume_text(config)
    jd_text = _resolve_jd(config, jd_hint) if jd_hint else ""

    template_instructions = {
        "standard": "中文标准简历格式：教育背景/工作经历/项目经验/技能，一页半以内。用中文，每条用动词开头+量化结果。",
        "ats": "英文ATS格式：Education/Experience/Projects/Skills。用英文，Bullet points以action verb开头。无表格无图片。",
        "academic": "学术CV格式：Education/Publications/Research/Teaching/Awards。突出研究成果和引用。",
        "brief": "一页精简版：只保留最核心的3-4个亮点，每个2-3行。适合初筛。"
    }

    prompt = f"""按照指定模板格式重新组织简历。

原始简历:
{resume[:3000]}

{f'目标JD:{chr(10)}{jd_text[:1500]}' if jd_text else ''}

模板要求: {template_instructions[tmpl]}

请直接输出格式化后的简历内容（可直接复制使用）。
最后附上: 3条与原简历的主要改动说明。"""

    try:
        result, model_info = _llm_call(prompt, system="你是简历排版专家。严格按模板格式输出。", max_tokens=3000)
        reply_fn(message_id, f"📝 **{templates[tmpl]}简历**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 模板生成失败: {exc}")


# ===========================================================================
# #43 事实溯源 /trace
# ===========================================================================

def handle_trace(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """事实溯源：简历每条经历标注来源。"""
    resume = _get_resume_text(config)

    prompt = f"""对简历中的每一条claim进行溯源分析。

简历:
{resume[:3000]}

请对每条经历/数据/成就标注:

### 事实溯源表 (Claim Source Map)
| # | 简历原文 | 可信度 | 来源类型 | 面试追问风险 |
|---|----------|--------|----------|-------------|
| 1 | (逐条列出) | 高/中/低/存疑 | 可验证/自述/推测 | 高/低 |

来源类型:
- ✅ 可验证: 有公开数据/论文/开源代码支撑
- 📝 自述: 来自本人描述，无外部验证
- ⚠️ 推测: 看起来是估算或美化
- ❓ 存疑: 可能夸大或无法验证

### 高风险项
面试官最可能追问"怎么证明"的3-5条

### 建议
- 哪些数据需要准备支撑材料
- 哪些表述需要调整措辞
- 如何应对"这个数字怎么来的"追问"""

    try:
        result, model_info = _llm_call(prompt, system="你是简历审计专家。严格标注每条claim的可信度。", max_tokens=3000)
        reply_fn(message_id, f"🔍 **事实溯源**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 溯源分析失败: {exc}")


# ===========================================================================
# #44 多格式简历输入 /import_resume
# ===========================================================================

def handle_import_resume(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """多格式简历输入支持说明。"""
    text = """📥 **简历导入说明**

支持的输入格式:
1. **纯文本** – 直接粘贴简历文本到对话框
2. **飞书文档** – 发送飞书文档链接
3. **Markdown** – 直接粘贴MD格式

导入方法:
- 直接发送简历文本（系统自动识别）
- 发送飞书文档链接（自动提取）
- 使用 /link <简历URL> 导入在线简历

导入后:
- 所有命令自动使用导入的简历
- 用 /resume 查看当前简历
- 简历存储在项目根目录的 txt 文件中

💡 Tips:
- 建议保持简历为纯文本/Markdown格式
- 确保包含: 教育/经历/项目/技能 四大模块
- 量化数据越多越好"""

    if arg and len(arg) > 100:
        # 用户可能直接粘贴了简历内容
        resume_path = config.root / "resume.txt"
        try:
            resume_path.write_text(arg, encoding="utf-8")
            text = f"✓ 简历已导入并保存！({len(arg)}字)\n\n现在可以使用 /resume, /mock, /pitch 等命令。"
        except Exception as exc:
            text = f"❌ 保存失败: {exc}"

    reply_fn(message_id, text)


# ===========================================================================
# #45 简历审查检查表 /review
# ===========================================================================

def handle_review(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """简历审查检查表。"""
    resume = _get_resume_text(config)
    jd_text = _resolve_jd(config, arg) if arg else ""

    prompt = f"""对简历进行全面审查。

简历:
{resume[:3000]}

{f'目标JD:{chr(10)}{jd_text[:1500]}' if jd_text else '(通用审查)'}

### ATS风险检查
| 检查项 | 状态 | 说明 |
|--------|------|------|
| 关键词覆盖率 | ✓/✗ | |
| 格式兼容性 | ✓/✗ | |
| 页数合理 | ✓/✗ | |
| 联系方式完整 | ✓/✗ | |
| 无表格/图片 | ✓/✗ | |

### 内容质量检查
| 检查项 | 状态 | 说明 |
|--------|------|------|
| 每条有量化数据 | ✓/✗ | |
| 动词开头 | ✓/✗ | |
| 时间线清晰 | ✓/✗ | |
| 无拼写/语法错误 | ✓/✗ | |
| 技能分类合理 | ✓/✗ | |

### 策略检查
| 检查项 | 状态 | 说明 |
|--------|------|------|
| 与JD匹配度 | ✓/✗ | |
| 差异化明显 | ✓/✗ | |
| 成长轨迹清晰 | ✓/✗ | |
| 无信息冗余 | ✓/✗ | |

### 📊 总分: X/15
### 🚨 必须修改
### 💡 建议优化
### ✅ 可以保持"""

    try:
        result, model_info = _llm_call(prompt, system="你是简历审查专家。逐项打分。", max_tokens=2500)
        reply_fn(message_id, f"📋 **简历审查报告**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 简历审查失败: {exc}")


# ===========================================================================
# #47 素材库系统 /material
# ===========================================================================

def handle_material(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """素材库：一次录入，多次按JD调用。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份。")
        return

    state = state_mgr.get_state(sender_id)
    materials = state.get("materials", [])

    if not arg:
        text = "📦 **素材库**\n\n"
        if materials:
            for i, m in enumerate(materials, 1):
                text += f"{i}. **{m['title']}** [{m.get('type', '通用')}]\n"
                text += f"   {m['content'][:60]}...\n"
        else:
            text += "_素材库为空_\n"
        text += "\n命令:\n"
        text += "  /material add <标题>|<类型>|<内容> – 录入\n"
        text += "  /material use <编号> <JD编号> – 针对JD改写\n"
        text += "  /material del <编号> – 删除\n"
        text += "\n类型: 项目/技能/成就/经历/其他"
        reply_fn(message_id, text)
        return

    if arg.startswith("add "):
        parts = arg[4:].split("|")
        if len(parts) < 2:
            reply_fn(message_id, "格式: /material add <标题>|<内容>\n或: /material add <标题>|<类型>|<内容>")
            return
        title = parts[0].strip()
        if len(parts) == 2:
            mat_type, content = "通用", parts[1].strip()
        else:
            mat_type, content = parts[1].strip(), parts[2].strip()

        materials.append({"title": title, "type": mat_type, "content": content})
        state["materials"] = materials
        state_mgr.set_state(sender_id, state)
        reply_fn(message_id, f"✓ 素材已录入: **{title}** [{mat_type}]\n当前共 {len(materials)} 条素材。")

    elif arg.startswith("use "):
        parts = arg[4:].strip().split(None, 1)
        if len(parts) < 2:
            reply_fn(message_id, "格式: /material use <素材编号> <JD编号或文本>")
            return
        try:
            idx = int(parts[0]) - 1
            if idx < 0 or idx >= len(materials):
                reply_fn(message_id, "编号无效。")
                return
        except ValueError:
            reply_fn(message_id, "编号无效。")
            return

        mat = materials[idx]
        jd_text = _resolve_jd(config, parts[1])

        prompt = f"""将以下素材针对目标JD进行改写，使其最匹配。

素材: [{mat['type']}] {mat['title']}
{mat['content']}

目标JD:
{jd_text[:2000]}

请:
1. 改写后的版本（直接可用于简历）
2. 改了什么、为什么改"""

        try:
            result, model_info = _llm_call(prompt, system="你是简历改写专家。", max_tokens=1024)
            reply_fn(message_id, f"📦 **素材改写: {mat['title']}**\n\n{result}{model_info}")
        except Exception as exc:
            reply_fn(message_id, f"❌ 改写失败: {exc}")

    elif arg.startswith("del "):
        try:
            idx = int(arg[4:].strip()) - 1
            if 0 <= idx < len(materials):
                removed = materials.pop(idx)
                state["materials"] = materials
                state_mgr.set_state(sender_id, state)
                reply_fn(message_id, f"✓ 已删除: {removed['title']}")
            else:
                reply_fn(message_id, "编号无效。")
        except ValueError:
            reply_fn(message_id, "格式: /material del <编号>")
    else:
        reply_fn(message_id, "未知子命令。发 /material 查看帮助。")


# ===========================================================================
# #48 个人档案 /profile
# ===========================================================================

def handle_profile(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """个人档案管理。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份。")
        return

    state = state_mgr.get_state(sender_id)
    profile = state.get("self_profile", {})

    if not arg:
        if not profile:
            reply_fn(message_id, "👤 **个人档案**\n\n_(未建档)_\n\n用法:\n  /profile set <字段> <值>\n  /profile show – 显示档案\n  /profile auto – 从简历自动提取\n\n字段: name/background/skills/target/preference")
        else:
            text = "👤 **个人档案**\n\n"
            for k, v in profile.items():
                text += f"**{k}**: {v}\n"
            text += "\n修改: /profile set <字段> <值>"
            reply_fn(message_id, text)
        return

    if arg == "show":
        if profile:
            text = "👤 **个人档案**\n\n" + "\n".join(f"**{k}**: {v}" for k, v in profile.items())
        else:
            text = "档案为空。用 /profile auto 自动生成。"
        reply_fn(message_id, text)

    elif arg == "auto":
        resume = _get_resume_text(config)
        prompt = f"""从简历中自动提取个人档案信息。

简历:
{resume[:2500]}

请提取以下字段(JSON格式):
{{
  "name": "姓名",
  "background": "一句话背景（学历+年限+方向）",
  "skills": "核心技能（逗号分隔）",
  "experience_years": "经验年限",
  "target_role": "目标岗位类型",
  "strengths": "3个优势",
  "weaknesses": "2个需要注意的弱点"
}}

只输出JSON。"""

        try:
            result, _ = _llm_call(prompt, system="从简历提取结构化信息。只输出JSON。", max_tokens=512)
            # 尝试解析JSON
            import re
            json_match = re.search(r'\{[^}]+\}', result, re.DOTALL)
            if json_match:
                profile = json.loads(json_match.group())
                state["self_profile"] = profile
                state_mgr.set_state(sender_id, state)
                text = "✓ 档案已自动生成:\n\n" + "\n".join(f"**{k}**: {v}" for k, v in profile.items())
                reply_fn(message_id, text)
            else:
                state["self_profile"] = {"raw": result}
                state_mgr.set_state(sender_id, state)
                reply_fn(message_id, f"✓ 档案已保存（非结构化）:\n{result[:500]}")
        except Exception as exc:
            reply_fn(message_id, f"❌ 自动提取失败: {exc}")

    elif arg.startswith("set "):
        parts = arg[4:].strip().split(None, 1)
        if len(parts) < 2:
            reply_fn(message_id, "格式: /profile set <字段> <值>")
            return
        key, value = parts[0], parts[1]
        profile[key] = value
        state["self_profile"] = profile
        state_mgr.set_state(sender_id, state)
        reply_fn(message_id, f"✓ 档案已更新: **{key}** = {value}")
    else:
        reply_fn(message_id, "未知子命令。发 /profile 查看帮助。")


# ===========================================================================
# #49 简历母版 /resume_base
# ===========================================================================

def handle_resume_base(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """简历母版：全量简历按JD裁剪。"""
    resume = _get_resume_text(config)
    if not arg:
        reply_fn(message_id, f"📄 **简历母版** ({len(resume)}字)\n\n用法: /resume_base <JD文本|编号>\n\n从全量简历中按JD裁剪出最匹配的精简版。\n\n当前母版前200字:\n{resume[:200]}...")
        return

    jd_text = _resolve_jd(config, arg)

    prompt = f"""从全量简历母版中，针对目标JD裁剪出最精简匹配的版本。

全量简历:
{resume[:4000]}

目标JD:
{jd_text[:2000]}

规则:
1. 只保留与JD相关的经历/项目
2. 重新排序（最相关的放前面）
3. 每条经历针对JD微调措辞
4. 总长度控制在一页（约800字中文 / 500词英文）
5. 删除的内容列在最后（备用）

请输出:
### 裁剪后简历
(直接可用的版本)

### 裁剪说明
- 保留了什么（理由）
- 删除了什么（理由）
- 顺序调整说明"""

    try:
        result, model_info = _llm_call(prompt, system="你是简历裁剪专家。", max_tokens=3000)
        reply_fn(message_id, f"✂️ **JD定制简历**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 裁剪失败: {exc}")


# ===========================================================================
# #51 Docx简历输出 /docx (说明性)
# ===========================================================================

def handle_docx(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """Docx简历输出说明。"""
    text = """📄 **简历文件导出**

当前支持的导出方式:
1. **飞书文档** – 使用 /resume 生成后复制到飞书文档
2. **Markdown** – 所有简历输出均为Markdown格式，可直接渲染
3. **复制为Word** – 将Markdown粘贴到Word/Google Docs

💡 推荐工作流:
1. /resume <JD> 生成定制简历
2. 复制输出到飞书文档
3. 在飞书中导出为PDF/Docx

如需纯文本版: /template standard <JD>
如需英文版: /template ats <JD>"""
    reply_fn(message_id, text)


# ===========================================================================
# #54 简历修改说明 /changelog
# ===========================================================================

def handle_changelog(config: Config, arg: str, message_id: str, reply_fn) -> None:
    """简历修改说明。"""
    resume = _get_resume_text(config)
    jd_text = _resolve_jd(config, arg) if arg else ""

    if not jd_text:
        reply_fn(message_id, "用法: /changelog <JD文本|编号>\n\n输出简历针对JD的修改建议时，附带\"改了什么、为什么\"。")
        return

    prompt = f"""对比简历与JD，给出详细的修改建议及理由。

当前简历:
{resume[:2500]}

目标JD:
{jd_text[:1500]}

请输出:
### 修改记录

| # | 修改位置 | 原文 | 修改后 | 修改理由 |
|---|----------|------|--------|----------|
| 1 | | | | |
| 2 | | | | |
| ... | | | | |

### 修改策略说明
- 整体修改思路
- 为什么这样优先排序
- 哪些是必改项，哪些是可选优化"""

    try:
        result, model_info = _llm_call(prompt, system="你是简历修改顾问。每条修改都要解释理由。", max_tokens=2500)
        reply_fn(message_id, f"📝 **简历修改说明**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 修改说明生成失败: {exc}")


# ===========================================================================
# #17 进步趋势追踪 /progress
# ===========================================================================

def handle_progress(config: Config, arg: str, message_id: str, sender_id: str, reply_fn, state_mgr) -> None:
    """进步趋势追踪。"""
    if not sender_id:
        reply_fn(message_id, "⚠️ 需要用户身份。")
        return

    history = state_mgr.get_mock_history(sender_id, limit=20)
    state = state_mgr.get_state(sender_id)
    feedbacks = state.get("feedbacks", [])

    if not history and not feedbacks:
        reply_fn(message_id, "📈 **进步追踪**\n\n暂无数据。先用 /mock_start 做模拟面试，用 /feedback 记录真实面试反馈。")
        return

    history_text = ""
    for h in history:
        history_text += f"- [{h['timestamp'][:10]}] {h['jd_summary']}: {h.get('feedback', '')[:100]}\n"

    fb_text = "\n".join(f"- [{f['time'][:10]}] {f['content']}" for f in feedbacks[-10:])

    prompt = f"""分析用户的面试准备进步趋势。

Mock练习记录({len(history)}次):
{history_text[:2000]}

真实面试反馈({len(feedbacks)}条):
{fb_text[:1000]}

请分析:
### 📈 趋势图(文字版)
描述各维度的变化趋势

### 📊 数据摘要
- 练习频率
- 平均分趋势
- 最擅长的题型
- 最薄弱的领域

### 🎯 里程碑
- 已达成
- 下一个目标

### 💡 建议
- 接下来重点练什么
- 是否可以开始投递"""

    try:
        result, model_info = _llm_call(prompt, system="你是数据分析型面试教练。", max_tokens=1500)
        reply_fn(message_id, f"📈 **进步追踪**\n\n{result}{model_info}")
    except Exception as exc:
        reply_fn(message_id, f"❌ 趋势分析失败: {exc}")
