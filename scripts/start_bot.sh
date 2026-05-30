#!/bin/bash
# 启动飞书机器人（Linux 服务器）
# 用法: bash scripts/start_bot.sh

set -e
cd "$(dirname "$0")/.."

# 确保 lark-cli 在 PATH 中
# export PATH=/path/to/node/bin:$PATH

echo "启动飞书面试助手机器人..."
python -m llm_interview_kb.feishu_bot
