#!/usr/bin/env bash
# 서버 최초 1회 설정 (Ubuntu 24.04, ubuntu 사용자). push.sh --setup 이 자동으로 실행한다.
set -euo pipefail
APP=/home/ubuntu/aitop100

echo "== 시간대·기본 패키지"
sudo timedatectl set-timezone Asia/Seoul
sudo apt-get update -y -qq
sudo apt-get install -y -qq curl ca-certificates sqlite3

echo "== 스왑 1GB (t3.micro 1GB RAM 보호)"
if ! swapon --show | grep -q /swapfile; then
  sudo fallocate -l 1G /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
fi

echo "== journald 용량 제한"
sudo mkdir -p /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=300M\n' | sudo tee /etc/systemd/journald.conf.d/aitop100.conf >/dev/null
sudo systemctl restart systemd-journald

echo "== uv · Python 3.11"
if ! command -v ~/.local/bin/uv >/dev/null; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
~/.local/bin/uv python install 3.11

echo "== systemd 유닛 설치"
sudo cp "$APP/deploy/aitop100-bot.service" "$APP/deploy/aitop100-watchdog.service" \
        "$APP/deploy/aitop100-watchdog.timer" /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable aitop100-bot.service aitop100-watchdog.timer

echo "== setup 완료"
