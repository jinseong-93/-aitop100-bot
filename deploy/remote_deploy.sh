#!/usr/bin/env bash
# 서버에서 실행: 의존성 동기화 → preflight → 재시작 → 상태 확인. preflight가 실패하면 재시작하지 않는다.
set -euo pipefail
APP=/home/ubuntu/aitop100
export PATH="$HOME/.local/bin:$PATH"
cd "$APP"

echo "== uv sync"
uv sync --frozen --no-dev -q

# 유닛 파일이 바뀌었을 수 있으니 매번 반영
sudo cp deploy/aitop100-bot.service deploy/aitop100-watchdog.service deploy/aitop100-watchdog.timer /etc/systemd/system/
sudo systemctl daemon-reload

echo "== preflight ${PREFLIGHT_ARGS:-}"
uv run --no-sync python scripts/preflight.py ${PREFLIGHT_ARGS:-}

echo "== restart"
sudo systemctl restart aitop100-bot.service
sudo systemctl start aitop100-watchdog.timer
sleep 8
systemctl is-active aitop100-bot.service
journalctl -u aitop100-bot.service -n 15 --no-pager -o cat
