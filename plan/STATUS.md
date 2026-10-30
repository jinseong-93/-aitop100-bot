# 현재 상태 (다른 PC·새 세션에서 이어 하기용)

> 마지막 갱신: 2026-10-29 21:30 KST. **비밀값은 이 파일에 쓰지 않는다** (`.env`·`.pem`은 따로 옮긴다).
> 새 세션에서는 "CLAUDE.md와 plan/STATUS.md 읽고 이어서 하자"로 시작한다.

## 1. 한눈에
| 항목 | 상태 |
|---|---|
| 뼈대 (STEP 0~8) | ✅ 완료 — 단위 테스트 72개, 시나리오 18개(일반)+12개(더미) 통과 |
| 서버 | ✅ EC2에서 동작 중 (`main` 더미 데이터 버전) |
| 알림 | ✅ 텔레그램 워치독 (장애·복구·실패율·하루 상한) |
| 리허설 | ⏸ 문제·액션 서버 명세만 받고 **인터뷰 전 중단** (`rehearsal` 브랜치) |
| 남은 일 | 리허설 이어 하기, 응시 환경 점검, 채널 인사말 설정, Anthropic 크레딧 확인 |

## 2. 서버 (AWS EC2)
| 항목 | 값 |
|---|---|
| 인스턴스 | t3.micro, 서울(ap-northeast-2), Ubuntu 24.04, 이름 `aitop100-bot` |
| 고정 IP | 탄력적 IP `3.39.251.178` (카카오 호출 허용 IP 등록됨) |
| 접속 | `ssh -i <pem경로>/aitop100-bot.pem ubuntu@3.39.251.178` (보안 그룹 SSH는 **등록된 PC IP만** 허용) |
| 앱 위치 | `~/aitop100` (`.env`, `.venv`, `data/memory.db`, `logs/`) |
| 서비스 | `aitop100-bot.service` (Restart=always, exit 2면 재시작 안 함), `aitop100-watchdog.timer` (1분) |
| 배포 | 로컬 Git Bash: `bash deploy/push.sh 3.39.251.178 <pem경로>` (`.env` 바꿨으면 `--env`) |
| 로그 | `journalctl -u aitop100-bot -f`, `~/aitop100/logs/events.jsonl`, `logs/health.json` |
| 대화 기억 초기화 | `sqlite3 ~/aitop100/data/memory.db 'DELETE FROM turns'` (심사 시작 전 1회) |
| 비용 | AWS 무료 플랜 크레딧(12/8까지)으로 충당. **대회 후 인스턴스 종료 + 탄력적 IP 해제** |
| 같은 계정의 다른 인스턴스 | `boogi-run-server` — 다른 프로젝트, 건드리지 않음 |

⚠️ **어느 PC에서든 `uv run bot` 금지** — 같은 토큰으로 두 곳이 붙으면 4004로 서버 봇이 끊긴다. 로컬 확인은 `scripts/local_chat.py`만.

## 3. 다른 PC 준비
1. `git clone https://github.com/jinseong-93/-aitop100-bot.git` (비공개 — GitHub 로그인), `uv sync`
2. git에 없는 파일 옮기기: **`.env`**, **`aitop100-bot.pem`** (안전한 경로로)
3. 서버 배포·SSH가 필요하면 AWS 콘솔 → EC2 보안 그룹 → SSH(22)에 **그 PC 공인 IP 추가**
4. (선택) 로컬 `preflight`의 카카오 점검까지 통과하려면 카카오 콘솔 **호출 허용 IP**에 그 PC IP 추가
5. 배포는 Git Bash 필요 (Git for Windows)

## 4. 카카오 실측 결과 (문서에 없는 동작)
| 항목 | 결과 |
|---|---|
| 카드(textCard·listCard)·카드 버튼 | ✅ PC·모바일 모두 표시, 버튼의 `messageText` 정상 전송 |
| `buttons: []` 빈 배열 | ✅ 허용 |
| 말풍선 3개 분할 | ✅ |
| **퀵리플라이** | ❌ **PC·모바일 모두 화면에 안 보임** (형식은 문서 그대로, 콜백 200/errorCount 0). 원인 미상 → **메뉴는 카드 버튼으로** (`menu.json` `menu_card`) |
| 입장 이벤트 `CHAT_JOIN`·`ENTRANCE` | ❌ 채널 채팅방을 나갔다 들어와도 안 옴 → 첫 메시지 답변에 인사말 + 메뉴 카드 |
| 연속 메시지 15건/7초 | ✅ 전부 응답 |
| 응답 속도 | 에코 50~200ms, Claude 3~10초 |

## 5. 주요 설정 (값은 `.env`)
- LLM: `claude-opus-5-5`, effort `medium`, 거절 시 서버측 fallback on, 도구 반복 최대 6
- 비용 실측: 메시지당 평균 약 $0.01 (도구 사용 시 $0.016). 심사 예상 $3~30
- 속도 제한: 사용자 10분 30건, 하루 3,000건 (초과 시 LLM 없이 안내, 하루 상한 도달 시 텔레그램 알림)
- 메뉴: "메뉴"·"도움말"·"처음"·"시작" 입력 → LLM 없이 메뉴 카드. 첫 대화엔 답변 아래 메뉴 카드
- 액션 서버 인증: `ACTION_SERVER_AUTH_HEADER` / `ACTION_SERVER_AUTH_SCHEME` (`none`이면 토큰만)

## 6. 브랜치
| 브랜치 | 용도 |
|---|---|
| `main` | **당일 출발점.** 범용 개선은 여기에 커밋 후 `rehearsal`로 cherry-pick |
| `rehearsal` | 리허설 진행분: 가짜 명세 v0.9 엔드포인트 3개, `knowledge/_dummy` 삭제. **main에 병합하지 않는다** |

## 7. 리허설 이어 하기 (`rehearsal` 브랜치)
- 출제: claude.ai 새 채팅에 `prompts/rehearsal.md` 코드블록 붙여 넣기 → 이미 받은 과제: 교동마을 영농조합(박영수 조합장 / 이수진 사무 / 최만석 농민), 갯마을 어촌계(김덕배 계장 / 정해림 직판 / 오순자 어민), 액션 서버 명세 v0.9 (재고 조회·주문 등록·상태 변경, 인증 `X-Team-Token`)
- 가짜 액션 서버: `uv run python scripts/mock_action_server.py --port 8900`
  - `.env`: `ACTION_SERVER_BASE_URL=http://127.0.0.1:8900/api/v1`, `ACTION_SERVER_API_KEY=rehearsal-token`, `ACTION_SERVER_AUTH_HEADER=X-Team-Token`, `ACTION_SERVER_AUTH_SCHEME=none`
  - 검증됨: 등급별 확정/추정 구분, box→kg 환산(배추 1box=10kg), 재고 부족 시 미접수, 확인 후 주문, 취소 전 재확인
- 인터뷰에서 확인할 함정: 품목별 박스 환산(마스터 API 없음), `estimated` 재고로 주문 가능 여부, 등급 표기(특/상 vs A/B), **날씨 취소 시 고객 통보(`notified_customer:false`)**, 주문 채널 5종, 봇 사용자가 고객인지 직원인지 (지금은 주문번호만 알면 누구나 취소 가능)
- 남은 순서: 인터뷰 → CSV 정제 + `plan/cleaning_log.md` → `system.md` → `menu.json` → `scenarios.yaml` → `replay_tests` → (배포) → `preflight --strict` → 디브리프 초안
- 리허설 결과물을 서버에 배포하면 서버가 리허설 버전이 됨 → 끝나면 `main`으로 다시 배포

## 8. 남은 일
- [ ] 리허설 (위 7장)
- [ ] 카카오톡 채널 관리자센터에서 **채팅방 인사말/소개글** 설정 가능한지 확인 (입장 시 안내용, 봇 API 밖)
- [ ] Anthropic 콘솔: 잔액 $10~20 + 자동 충전 소액, 사용 한도 확인
- [ ] 응시 환경: 1인 공간, 개인 네트워크, 책상 1m 정리, 환경 인증 사진 각도 연습 (재제출 불가)
- [ ] (선택) healthchecks.io — 서버 자체 다운 알림
- [ ] (선택) 상태 변경 도구(주문·취소)의 "사용자 확인 후 실행"을 코드로 강제 — 지금은 프롬프트 규칙만
- [x] 디브리프 5장(설계·안전장치) 초안 → `plan/debrief.md` (당일 1·2·3·4·6·7·8장과 5.2 액션 서버 도구, 5.6 통과 결과 채우기)

## 9. 당일
`plan/D-DAY.md`(최종 점검·당일 프롬프트 팩·컷오프) + `plan/RUNBOOK.md`(시간표·인터뷰 질문) + `plan/day-of-swap.md`(교체 파일·명령) + CLAUDE.md 9장(**예상·임의 데이터 금지**).
