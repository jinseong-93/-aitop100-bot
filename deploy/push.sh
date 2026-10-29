#!/usr/bin/env bash
# 로컬(Git Bash)에서 서버로 한 줄 재배포.
#   deploy/push.sh <서버IP> <pem경로>                 # 코드만 갱신 + 재시작
#   deploy/push.sh <서버IP> <pem경로> --setup --env   # 최초: .env 전송 + 서버 설정 + 시작
# 옵션: --env (로컬 .env를 서버로 복사), --setup (deploy/setup.sh 실행)
# 주의: 심사 기간(10/31 16:00 ~ 11/1 24:00)에는 실행 금지 (배포 변경 금지 규정).
set -euo pipefail
HOST="${1:?서버 IP}"; KEY="${2:?pem 경로}"; shift 2
WITH_ENV=0; SETUP=0
for a in "$@"; do
  case "$a" in --env) WITH_ENV=1 ;; --setup) SETUP=1 ;; *) echo "알 수 없는 옵션 $a"; exit 1 ;; esac
done

cd "$(dirname "$0")/.."
SSH=(ssh -i "$KEY" -o StrictHostKeyChecking=accept-new -o ServerAliveInterval=15 "ubuntu@$HOST")
SCP=(scp -i "$KEY" -o StrictHostKeyChecking=accept-new)
PKG="$(mktemp -d)/aitop100.tgz"

echo "== 패키징 (.env·.venv·logs·data·knowledge/raw 제외)"
tar czf "$PKG" \
  --exclude=./.venv --exclude=./logs --exclude=./data --exclude=./.env \
  --exclude='__pycache__' --exclude=./knowledge/raw --exclude=./.git \
  .

echo "== 전송"
"${SCP[@]}" "$PKG" "ubuntu@$HOST:/tmp/aitop100.tgz"
# 코드 폴더만 교체 (.venv·data·logs·.env는 서버에 그대로 둔다)
"${SSH[@]}" 'set -e; mkdir -p ~/aitop100 && cd ~/aitop100 &&
  rm -rf src scripts prompts knowledge tests deploy &&
  tar xzf /tmp/aitop100.tgz -C ~/aitop100 && rm /tmp/aitop100.tgz &&
  find deploy scripts -type f \( -name "*.sh" -o -name "*.service" -o -name "*.timer" -o -name "*.py" \) -exec sed -i "s/\r\$//" {} +'  # Windows 편집기 CRLF 방지

if [ "$WITH_ENV" = 1 ]; then
  echo "== .env 전송"
  "${SCP[@]}" .env "ubuntu@$HOST:aitop100/.env"
  "${SSH[@]}" 'chmod 600 ~/aitop100/.env'
fi

if [ "$SETUP" = 1 ]; then
  echo "== 서버 최초 설정"
  "${SSH[@]}" 'bash ~/aitop100/deploy/setup.sh'
fi

echo "== 배포"
"${SSH[@]}" "PREFLIGHT_ARGS='${PREFLIGHT_ARGS:-}' bash ~/aitop100/deploy/remote_deploy.sh"
echo "== 완료"
