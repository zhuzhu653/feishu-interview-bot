# 🎯 Feishu Interview Bot — 飞书面试助手

一个基于飞书机器人 + LLM 的全流程面试准备工具。从 JD 分析、简历定制、模拟面试到面后复盘，一条龙搞定。

## ✨ 功能概览

| 阶段 | 命令 | 功能 |
|------|------|------|
| **投递** | `/jd` `/resume` `/apply` `/salary` `/research` | JD分析、简历定制、求职信、薪资分析、公司调研 |
| **面试** | `/mock` `/mock_start` `/prep` `/pitch` `/concerns` `/questions` `/hype` | 模拟面试(支持多轮交互)、准备大纲、项目讲稿 |
| **面后** | `/debrief` `/reflect` `/feedback` `/negotiate` `/calibrate` | AI复盘、深度反思、谈薪策略 |
| **积累** | `/stories` `/doc` `/link` `/search` `/practice` | STAR故事库、项目手册、知识导入 |
| **系统** | `/help` `/stats` `/model` `/progress` `/ready` | 命令面板、统计、模型切换、进度追踪 |

**共 59 个命令** — 详见飞书中发 `/help`

### 核心亮点

- 🤖 **飞书原生**：直接在飞书对话中使用，无需切换工具
- 🧠 **多轮交互模拟面试**：AI出题→你回答→AI追问→逐题评分→总评
- 📊 **JD 智能分析**：自动提取要求 + 和你的简历做匹配度打分
- 📝 **简历定制引擎**：根据 JD 重写项目经历，突出匹配点
- 🔄 **知识库积累**：自动采集小红书/B站/知乎/公众号面经并入库
- 💬 **自由对话**：不用命令也能直接聊天问问题

## 🚀 快速开始

### 前提条件

- Python 3.10+
- 一个 LLM API（DeepSeek / OpenAI 兼容接口）
- 飞书自建应用 + [lark-cli](https://github.com/nicepkg/lark-cli)（用于机器人模式）

### 1. 克隆项目

```bash
git clone https://github.com/YOUR_USERNAME/feishu-interview-bot.git
cd feishu-interview-bot
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

### 3. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env，填入你的 API key 和飞书应用信息
```

**必填项：**
- `LLM_API_KEY` — 任意 OpenAI 兼容接口的 key
- `LLM_BASE_URL` — API 地址（如 `https://api.deepseek.com/v1`）
- `FEISHU_APP_ID` / `FEISHU_APP_SECRET` — 飞书自建应用凭据

### 4. 初始化项目

```bash
python -m llm_interview_kb.cli init
```

这会创建 `data/` 目录和 SQLite 数据库。

### 5. 启动服务

#### 方式 A：飞书机器人（推荐）

需要先安装 [lark-cli](https://github.com/nicepkg/lark-cli) 并完成登录：

```bash
npm install -g lark-cli
lark-cli auth login
```

启动机器人：

```bash
# Linux/Mac
bash scripts/start_bot.sh

# Windows
.\scripts\start_bot.ps1
```

#### 方式 B：Web UI（Gradio）

```bash
python -m llm_interview_kb.gradio_app
```

然后访问 `http://localhost:7860`

#### 方式 C：命令行

```bash
# 导入链接
python -m llm_interview_kb.cli import-link "https://..."

# 搜索知识库
python -m llm_interview_kb.cli search "transformer"

# 导出 Markdown
python -m llm_interview_kb.cli export
```

## 📁 项目结构

```
feishu-interview-bot/
├── llm_interview_kb/       # 核心代码包
│   ├── feishu_bot.py       # 飞书机器人主入口（命令分发 + 原始处理器）
│   ├── bot_handlers.py     # 36个新增命令处理器
│   ├── config.py           # 配置管理（从 .env 加载）
│   ├── llm_client.py       # LLM 客户端（OpenAI 兼容）
│   ├── jd_analyzer.py      # JD 分析引擎
│   ├── resume.py           # 简历处理
│   ├── pipeline.py         # 数据采集管道
│   ├── db.py               # SQLite 数据层
│   ├── extract.py          # 内容提取
│   ├── gradio_app.py       # Web UI
│   └── ...                 # 其他模块
├── tests/                  # 单元测试
├── templates/              # 模板文件
├── scripts/                # 启动/部署脚本
├── .env.example            # 环境变量模板
├── requirements.txt        # Python 依赖
└── pytest.ini              # 测试配置
```

## ⚙️ 飞书应用配置

### 创建应用

1. 访问 [飞书开放平台](https://open.feishu.cn/app)，创建「自建应用」
2. 在「凭证与基础信息」中获取 App ID 和 App Secret
3. 在「权限管理」中申请以下权限：
   - `im:message` / `im:message:send_as_bot` — 收发消息
   - `im:chat` — 群聊管理
   - `drive:drive` — 云文档（如需同步知识库到飞书文档）

### 配置事件订阅

1. 在「事件与回调」中添加事件：`im.message.receive_v1`
2. 本项目使用 lark-cli 的 long-polling 模式，**无需配置公网回调 URL**

### 添加机器人

1. 在「应用能力」中开启「机器人」
2. 在飞书中搜索你的应用名，发送消息即可使用

## 🔧 高级配置

### LLM 模型

支持任何 OpenAI 兼容接口：

| 提供商 | BASE_URL | 说明 |
|--------|----------|------|
| DeepSeek | `https://api.deepseek.com/v1` | 推荐，性价比高 |
| OpenRouter | `https://openrouter.ai/api/v1` | 聚合多模型 |
| 本地 Ollama | `http://localhost:11434/v1` | 完全离线 |
| 交大API | `https://models.sjtu.edu.cn/api/v1` | 校内免费 |

### 备用模型

配置 `LLM_BACKUP_*` 系列环境变量，主模型超时/失败时自动切换。

### 知识库采集

支持从以下来源导入面经：

- 小红书（Edge浏览器自动化）
- B站视频（字幕提取 + Whisper 转写）
- 知乎文章
- 微信公众号（通过 WeRSS）
- 任意网页链接

## 🧪 运行测试

```bash
pytest
```

## 📋 命令完整列表

<details>
<summary>点击展开全部 59 个命令</summary>

**核心流程：**
- `/jd <JD文本或链接>` — 分析JD + 匹配度评分
- `/jd_batch` — 批量分析已存储的JD
- `/jd_rerun` — 重新分析某个JD
- `/resume <JD>` — 针对JD定制简历
- `/resume_base` — 生成基础通用简历
- `/mock [JD]` — 静态模拟面试(一次性出题+答案)
- `/mock_start <JD>` — 交互式多轮模拟面试
- `/mock_end` — 结束交互面试并获取总评
- `/mock_mode` — 切换面试模式设置

**项目讲述：**
- `/pitch [项目]` — 中文项目讲稿
- `/pitch_en [项目]` — 英文项目讲稿
- `/present <项目>` — 项目演示要点
- `/angle <项目>` — 差异化角度挖掘

**面试准备：**
- `/prep <JD编号>` — 面试准备大纲
- `/research <公司>` — 公司调研报告
- `/intel <公司>` — 竞争情报
- `/concerns [JD]` — 面试官顾虑预判
- `/questions [JD]` — 反问面试官的好问题
- `/hype` — 面试前信心boost

**面后复盘：**
- `/debrief <经过>` — AI面试复盘
- `/reflect <经历>` — 深度反思
- `/feedback <记录>` — 保存面试反馈
- `/calibrate` — 校准面试状态

**求职管理：**
- `/apply <JD>` — 生成求职信
- `/salary` — 薪资竞争力分析
- `/negotiate` — 谈薪策略
- `/trace` — 投递追踪
- `/kickoff` — 开启求职冲刺
- `/progress` — 查看整体进度
- `/ready` — 面试就绪检查
- `/assess` — 综合评估

**知识积累：**
- `/doc <GitHub URL>` — 项目深度手册
- `/docx` — 导出为 docx
- `/link <URL>` — 导入链接到知识库
- `/link_rerun` — 重新处理链接
- `/search <关键词>` — 搜索知识库
- `/wxsearch <关键词>` — 搜索公众号
- `/wechat` — 拉取公众号文章
- `/stories` — STAR故事库管理
- `/story_map` — 故事地图
- `/practice <题型>` — 练习特定题型
- `/material <类型>` — 素材管理
- `/github_proj <关键词>` — 推荐开源项目

**简历工具：**
- `/review` — 简历审查
- `/profile` — 个人画像
- `/import_resume` — 导入简历文件
- `/mod <部分> <指令>` — 修改简历某段
- `/pack <编号>` — 打包完整求职材料
- `/template` — 简历模板
- `/audit` — 简历一致性审计
- `/guide` — 使用指南

**策略与分析：**
- `/analyze` — 分析面试表现数据
- `/meta` — 面试策略建议
- `/directness` — 沟通风格调节

**系统：**
- `/model [名称]` — 查看/切换LLM模型
- `/stats` — 使用统计
- `/daily` — 每日摘要
- `/changelog` — 更新日志
- `/help` — 命令面板

</details>

## 📄 License

MIT

## 🤝 Contributing

欢迎 PR！请确保通过 `pytest` 测试。
