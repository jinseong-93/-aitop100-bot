"""프로세스 밖 헬스 체크 + 알림. systemd timer가 1분마다 실행한다 (deploy/aitop100-watchdog.timer).

판단 기준
  - systemd 서비스가 active가 아님 (종료 코드 2 = 게이트웨이 4001/4003/4004 치명 종료 → 사람이 확인해야 함)
  - logs/health.json이 STALE_SEC 넘게 갱신 안 됨 (프로세스 멈춤)
  - 게이트웨이 미연결 또는 HEARTBEAT_ACK가 ACK_STALE_SEC 넘게 없음 (READY 이후 연결 이상)
  - 최근 ERROR_WINDOW_SEC 동안 답변 실패(error/timeout)나 콜백 실패가 몰림
    (LLM 크레딧 소진·API 키 문제처럼 프로세스는 살아 있는데 답이 안 되는 경우)

테스트: python scripts/watchdog.py --test  → 설정된 채널로 테스트 알림 1회

알림 (.env에 설정한 것만 사용, 표준 라이브러리만 써서 봇 패키지가 망가져도 동작)
  ALERT_TELEGRAM_BOT_TOKEN + ALERT_TELEGRAM_CHAT_ID   텔레그램
  ALERT_WEBHOOK_URL                                   디스코드/슬랙 웹훅 ({"content","text"} 동시 전송)
  HEALTHCHECK_PING_URL                                healthchecks.io 등 dead-man's switch.
      정상일 때 매분 ping → 서버(VM) 자체가 죽어 ping이 끊기면 그 서비스가 이메일로 알려 준다.

상태가 바뀔 때(정상→이상, 이상→정상)와 이상이 계속되면 REPEAT_SEC마다 알린다. 재시작은 하지 않는다 (systemd 담당).
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = "aitop100-bot.service"
STALE_SEC = 150          # health.json은 30초마다 갱신
ACK_STALE_SEC = 150      # HEARTBEAT 주기 ~37초
REPEAT_SEC = 1800
STARTUP_GRACE_SEC = 90   # 재시작 직후 연결될 때까지 유예
ERROR_WINDOW_SEC = 600
ERROR_MIN_COUNT = 3      # 창 안에서 실패가 이 이상이고
ERROR_MIN_RATIO = 0.5    # 전체 답변의 이 비율 이상이면 알림
EVENTS_TAIL_BYTES = 300_000


def load_env() -> dict[str, str]:
    env: dict[str, str] = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip("\"'")
    env.update({k: v for k, v in os.environ.items() if k.startswith(("ALERT_", "HEALTHCHECK_", "LOG_DIR"))})
    return env


def service_state() -> tuple[str, str]:
    """(ActiveState, ExecMainStatus)."""
    try:
        out = subprocess.run(["systemctl", "show", SERVICE, "-p", "ActiveState", "-p", "ExecMainStatus"],
                             capture_output=True, text=True, timeout=10).stdout
        kv = dict(line.split("=", 1) for line in out.strip().splitlines() if "=" in line)
        return kv.get("ActiveState", "unknown"), kv.get("ExecMainStatus", "")
    except (OSError, subprocess.SubprocessError):
        return "unknown", ""


def recent_failures(log_dir: Path) -> list[str]:
    """events.jsonl 끝부분에서 최근 답변 실패율을 본다."""
    path = log_dir / "events.jsonl"
    try:
        with open(path, "rb") as fp:
            fp.seek(0, 2)
            fp.seek(max(fp.tell() - EVENTS_TAIL_BYTES, 0))
            lines = fp.read().decode("utf-8", errors="replace").splitlines()[1:]
    except OSError:
        return []
    now = datetime.now(timezone.utc)
    total, failed, cb_failed, reasons = 0, 0, 0, {}
    for line in lines:
        try:
            e = json.loads(line)
            if e.get("type") != "message_out":
                continue
            if (now - datetime.fromisoformat(e["ts"])).total_seconds() > ERROR_WINDOW_SEC:
                continue
        except (ValueError, KeyError, TypeError):
            continue
        total += 1
        if e.get("status") in ("error", "timeout"):
            failed += 1
            key = (e.get("error") or e.get("status") or "")[:80]
            reasons[key] = reasons.get(key, 0) + 1
        cb = e.get("callback") or {}
        if cb and not cb.get("ok"):
            cb_failed += 1
            key = f"callback {cb.get('category')} {cb.get('code') or cb.get('status')}"
            reasons[key] = reasons.get(key, 0) + 1
    out = []
    if any(_recent_daily_limit(lines, now)):
        out.append("하루 메시지 상한(RATE_DAILY_MAX) 도달 — 이후 메시지는 안내 문구로만 응답 중 (남용 또는 대량 평가 의심)")
    bad = failed + cb_failed
    if total and bad >= ERROR_MIN_COUNT and bad / total >= ERROR_MIN_RATIO:
        top = max(reasons, key=reasons.get) if reasons else "?"
        out.append(f"최근 {ERROR_WINDOW_SEC // 60}분 답변 {total}건 중 실패 {bad}건 (주 원인: {top})")
    return out


def _recent_daily_limit(lines: list[str], now: datetime):
    for line in lines:
        if '"limit"' not in line:
            continue
        try:
            e = json.loads(line)
            if e.get("type") == "limit" and (now - datetime.fromisoformat(e["ts"])).total_seconds() < ERROR_WINDOW_SEC:
                yield True
        except (ValueError, KeyError, TypeError):
            continue


def diagnose(log_dir: Path) -> list[str]:
    problems: list[str] = recent_failures(log_dir)
    active, status = service_state()
    if active not in ("active", "activating", "unknown"):
        msg = f"서비스 {active} (exit={status})"
        if status == "2":
            msg += " — 게이트웨이 치명 종료(4001 토큰/4003 페이로드/4004 중복 연결). 자동 재시작 안 함, 확인 필요"
        problems.append(msg)
        return problems

    hp = log_dir / "health.json"
    try:
        h = json.loads(hp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        if active == "active":
            problems.append("health.json 없음/손상")
        return problems
    age = (datetime.now(timezone.utc) - datetime.fromisoformat(h["written_at"])).total_seconds()
    if age > STALE_SEC:
        problems.append(f"health.json {age:.0f}초째 갱신 안 됨 (프로세스 멈춤 의심)")
        return problems
    uptime = h.get("uptime_sec", 0) + age  # 스냅샷 이후 흐른 시간까지 포함
    if uptime < STARTUP_GRACE_SEC:
        return problems  # 막 (재)시작해 연결 중 — systemd가 재시작했다면 다음 회차에 판단
    if not h.get("connected"):
        problems.append(f"게이트웨이 미연결 (재연결 {h.get('reconnects')}회)")
    ack = h.get("last_ack_ago_sec")
    if uptime > ACK_STALE_SEC and (ack is None or ack + age > ACK_STALE_SEC):
        problems.append(f"HEARTBEAT_ACK {ack}초째 없음")
    return problems


def post(url: str, data: dict | None = None, timeout: float = 10) -> None:
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method="POST" if body else "GET",
                                 headers={"Content-Type": "application/json"} if body else {})
    urllib.request.urlopen(req, timeout=timeout).read()


def notify(env: dict[str, str], text: str) -> None:
    sent = False
    tok, chat = env.get("ALERT_TELEGRAM_BOT_TOKEN"), env.get("ALERT_TELEGRAM_CHAT_ID")
    try:
        if tok and chat:
            q = urllib.parse.urlencode({"chat_id": chat, "text": text})
            urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage?{q}", timeout=10).read()
            sent = True
    except Exception as e:
        print(f"telegram 실패: {type(e).__name__}", file=sys.stderr)
    try:
        if env.get("ALERT_WEBHOOK_URL"):
            post(env["ALERT_WEBHOOK_URL"], {"content": text, "text": text})
            sent = True
    except Exception as e:
        print(f"webhook 실패: {type(e).__name__}", file=sys.stderr)
    if not sent:
        print(f"[알림 채널 없음] {text}", file=sys.stderr)


def main() -> int:
    env = load_env()
    if "--test" in sys.argv:
        notify(env, f"🔔 [{socket.gethostname()}] 워치독 테스트 알림입니다.")
        print("테스트 알림 전송 시도 완료")
        return 0
    log_dir = Path(env.get("LOG_DIR") or "logs")
    log_dir = log_dir if log_dir.is_absolute() else ROOT / log_dir
    state_path = log_dir / "watchdog_state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {"ok": True, "last_alert": 0}

    problems = diagnose(log_dir)
    ok = not problems
    now = time.time()
    host = socket.gethostname()

    ping = env.get("HEALTHCHECK_PING_URL")
    if ping:
        try:
            post(ping.rstrip("/") + ("" if ok else "/fail"), {"problems": problems})
        except Exception as e:
            print(f"healthcheck ping 실패: {type(e).__name__}", file=sys.stderr)

    if ok and not state.get("ok"):
        notify(env, f"✅ [{host}] 봇 정상 복구")
        state = {"ok": True, "last_alert": now}
    elif not ok and (state.get("ok") or now - state.get("last_alert", 0) > REPEAT_SEC):
        notify(env, f"🚨 [{host}] 봇 이상: " + " / ".join(problems))
        state = {"ok": False, "last_alert": now}
    else:
        state["ok"] = ok

    try:
        state_path.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass
    print(("OK" if ok else "PROBLEM: " + " / ".join(problems)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
