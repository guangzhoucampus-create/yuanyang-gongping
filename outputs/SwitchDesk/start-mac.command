#!/bin/zsh
cd "$(dirname "$0")" || exit 1
if [[ -x .venv/bin/python ]]; then
  exec .venv/bin/python -m switchdesk
fi
if command -v python3 >/dev/null && python3 -c 'import cryptography' 2>/dev/null; then
  exec python3 -m switchdesk
fi
# Codex desktop can supply a bundled Python during local development.
TASK_PYTHON="$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3"
if [[ -x "$TASK_PYTHON" ]] && "$TASK_PYTHON" -c 'import cryptography' 2>/dev/null; then
  exec "$TASK_PYTHON" -m switchdesk
fi
printf '\n请安装 Python 3.11 或更新版本，然后在本目录运行：\npython3 -m venv .venv\n.venv/bin/python -m pip install -r requirements.txt\n\n'
read '?按回车关闭'
