#!/bin/bash
set -euo pipefail
[[ "$(uname -s)" == Darwin ]] || { echo "仅支持 macOS"; exit 1; }
cd "$(dirname "$0")"
umask 077
if [[ ! -f config.json ]]; then
    cp -n config.example.json config.json
    echo "请先编辑 config.json，填写可信服务端的完整 HTTPS 上报地址和 Skill 配置，再重新运行安装脚本。" >&2
    exit 1
fi
chmod 600 config.json
if command -v uv >/dev/null; then
    if [[ ! -x .venv/bin/python ]]; then uv venv --python 3.13; fi
    uv pip install --python .venv/bin/python -r requirements.txt
elif command -v python3.13 >/dev/null; then
    python3.13 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt
else
    echo "请安装 uv 或 Python 3.13 后重试"
    exit 1
fi
if [[ "${1:-}" == --login || ! -f "$HOME/.codex/skill-collector/device.json" ]]; then
    .venv/bin/python collect.py --login
fi
.venv/bin/python agent.py install
for attempt in {1..15}; do
    if launchctl print "gui/$(id -u)/local.skill-collector" | grep 'state = running'; then
        status="$(.venv/bin/python collect.py --status)"
        if [[ "$status" == *"pending, rejected:"* ]]; then
            echo "$status"
            exit 0
        fi
    fi
    sleep 1
done
echo "后台任务未就绪，请检查 ~/Library/Logs/local.skill-collector.log" >&2
exit 1
