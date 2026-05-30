# 启动 Web UI（Gradio 界面）
# 用法: .\scripts\start_web.ps1

Set-Location $PSScriptRoot\..
python -m llm_interview_kb.gradio_app
