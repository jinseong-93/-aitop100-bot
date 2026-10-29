# CLAUDE.md — AI_TOP_100 [2026] 예선용 카카오톡 AI 에이전트

이 파일은 Claude Code가 이 저장소에서 작업할 때 항상 먼저 읽는 지침이다.
답변·주석·커밋 메시지는 **한국어**로 쓴다.

---

## 1. 프로젝트 목적

AI_TOP_100 [2026] 온라인 예선(2026-10-31 토 10:00~15:00)에 제출할 AI 에이전트를 만든다.

- 미션: 교동마을(제철 농산물)·갯마을(수산물) 두 조합의 업무를 개선하는 AI 에이전트
- 제출 형태: **카카오톡 봇 API로 만든 채널 챗봇**에 에이전트를 연결 → App ID + 디브리프 제출
- **운영진 액션 서버(API) 연동 필수** — 스펙은 대회 당일 공개
- 심사: 2026-10-31 16:00 ~ 11-01 24:00. 이 기간 **무중단 응답 필수**, **코드·프롬프트·배포 변경 금지**

### 지금(대회 전) 만드는 것
문제 내용과 무관한 **범용 뼈대**: 게이트웨이 연결, 비동기 답장, LLM 에이전트 루프, 도구 호출 구조, 지식 데이터 로딩, 로깅, 안정성 장치, 로컬 테스트 도구.

### 대회 당일 채우는 것
`prompts/system.md`, `knowledge/` 데이터, `tools/` 안의 액션 서버 클라이언트, 퀵리플라이 메뉴. **코드 구조는 거의 건드리지 않고 파일 교체로 끝나게** 만드는 것이 이 뼈대의 목표다.

---

## 2. 참조 문서 (`docs/`)

| 파일 | 언제 읽나 |
|---|---|
| `docs/kakaotalk-bot-gateway.md` | 게이트웨이 연결·HEARTBEAT·RESUME·Close code, **DISPATCH 이벤트 페이로드 필드** |
| `docs/kakaotalk-bot-rest-api.md` | 콜백 API, SkillResponse·말풍선 명세와 글자 수 제한, 버튼·퀵리플라이 |
| `docs/kakaotalk-bot-error-codes.md` | 봇 API 에러 코드, 재시도 판단 |
| `docs/kakaotalk-bot-setup.md` | 봇 생성·토큰·**호출 허용 IP**·웹훅 등록 |
| `docs/kakaotalk-bot-webhook.md` | 웹훅 방식 (대안, 기본은 쓰지 않음) |
| `docs/kakaotalk-bot-overview.md` | 전체 개념, 채팅방별 지원 기능, 쿼터 |
| `docs/aitop100-2026-guide.md` | 대회 규정·일정·제출·부정행위 기준 |

**카카오 API 관련 코드를 짤 때는 추측하지 말고 반드시 위 문서의 필드명·제약을 확인한다.** 문서에 없는 동작은 `[NOTE]` 표시를 참고하고, 불확실하면 사용자에게 묻는다.

---

## 3. 확정된 설계 결정

| 항목 | 결정 | 이유 |
|---|---|---|
| 언어 | Python 3.11+, `uv` | 공식 에코봇 예제가 Python. 가장 빨리 검증 가능 |
| 수신 방식 | **게이트웨이(WebSocket)** | 공개 URL·HTTPS 불필요. 상시 워커에 적합 |
| 답장 | 메시지 콜백 API만 사용 | 전송 API(선발신)는 일 1,000건 제한이라 쓰지 않음 |
| 대상 채팅방 | **채널채팅 기준** | 제출 형태가 채널 챗봇. 멘션·도움말 미지원, 퀵리플라이·캐러셀 지원 |
| 배포 | 고정 공인 IP가 있는 상시 구동 환경 (클라우드 VM 등) + `systemd Restart=always` | 봇 API는 **호출 허용 IP 등록 필수**. 서버리스는 출구 IP가 고정되지 않아 부적합 |
| LLM | 제공자 교체 가능한 얇은 인터페이스 (`llm.py`) | 당일 상황에 따라 모델 변경 가능하게 |

---

## 4. 반드시 지킬 카카오 제약 (코드에 강제할 것)

1. **콜백 토큰은 이벤트당 1회, 5분 안에** 사용. 재사용 시 `-881`. → 메시지 하나에 답장도 정확히 하나. "잠시만요" 같은 선응답 후 본응답 구조 불가.
2. **한 연결만**: 같은 봇 토큰으로 두 프로세스가 동시에 게이트웨이에 붙으면 `4004`로 기존 연결이 끊긴다. → **서버가 떠 있는 동안 로컬에서 게이트웨이 테스트 금지.** 로컬 검증은 `scripts/local_chat.py`(카카오 없이 에이전트만 호출)로 한다.
3. `outputs` 말풍선 **1~3개**, `quickReplies` **최대 10개**.
4. `simpleText.text` **최대 1,000자** (500자 넘으면 접힘). 긴 답은 문단 단위로 나눠 최대 3개 말풍선, 그래도 넘치면 요약.
5. 버튼 `label` 최대 14자 (가로 2개면 8자), 퀵리플라이 `label`도 짧게.
6. `d.id`(MESSAGE_CREATE)는 64비트 정수. 문자열로 다룬다.
7. HEARTBEAT는 `heartbeat_interval`보다 약간 짧게. ACK 미수신 감지 시 재연결.
8. Close code: `1001`·네트워크 끊김 → RESUME / `4009` → 세션 초기화 후 IDENTIFY / `4001`·`4003`·`4004` → **재시도 금지, 종료 후 알림**.
9. 재연결은 지수 백오프 1→2→4…최대 30초. (공식 예제의 고정 3초는 쓰지 않는다)
10. 콜백 응답이 HTTP 200이어도 `errorCount > 0`이면 실패로 로그.

---

## 5. 목표 구조

```
AI_TOP_100/
├─ CLAUDE.md
├─ docs/                     # 카카오·대회 문서 (읽기 전용)
├─ plan/                     # 일정·당일 런북·디브리프 템플릿
├─ prompts/
│  ├─ system.md              # 에이전트 시스템 프롬프트 (당일 작성)
│  └─ system.template.md     # 템플릿 (인젝션 방어 포함)
├─ knowledge/                # 당일 정제한 데이터 (CSV/JSON/MD)
├─ src/bot/
│  ├─ main.py                # 진입점: 설정 로드 → 게이트웨이 실행
│  ├─ config.py              # .env 로드, 필수값 검증
│  ├─ gateway.py             # WebSocket: HELLO/IDENTIFY/READY/HEARTBEAT/RESUME/백오프
│  ├─ handler.py             # DISPATCH 분기, 중복 제거(d.id), 사용자별 순서 보장, 데드라인
│  ├─ kakao.py               # 콜백 API 호출, SkillResponse 빌더, 길이 분할, 에러코드 처리
│  ├─ agent.py               # LLM + 도구 호출 루프 (최대 반복 횟수 제한)
│  ├─ llm.py                 # LLM 제공자 추상화
│  ├─ memory.py              # botUserKey별 최근 대화 N턴 (SQLite)
│  ├─ guard.py               # 입력 길이 제한, 인젝션 패턴 탐지, 출력 누출 검사
│  ├─ knowledge.py           # knowledge/ 로딩·검색
│  └─ tools/
│     ├─ __init__.py         # 도구 레지스트리 (이름·설명·JSON 스키마·핸들러)
│     ├─ knowledge_search.py # 지식 데이터 조회 도구
│     └─ action_server.py    # 운영진 액션 서버 클라이언트 (당일 구현, 지금은 스텁)
├─ scripts/
│  ├─ local_chat.py          # 카카오 없이 터미널에서 에이전트와 대화
│  ├─ replay_tests.py        # tests/scenarios.yaml 일괄 실행 → 결과 리포트
│  └─ preflight.py           # 배포 전 점검 (토큰·IP·LLM·지식 로딩·프롬프트 존재)
├─ tests/
│  └─ scenarios.yaml         # 정상·경계·악성(인젝션) 시나리오
├─ deploy/
│  ├─ bot.service            # systemd (Restart=always)
│  └─ deploy.sh              # 한 줄 재배포
├─ logs/                     # JSONL 대화·이벤트 로그 (git 제외)
├─ .env.example
└─ pyproject.toml
```

---

## 6. 처리 흐름 (handler)

```
DISPATCH 수신 (receive 루프는 절대 블로킹하지 않는다)
 └─ t == MESSAGE_CREATE && callbackToken 있음
     ├─ d.id 중복이면 무시
     ├─ asyncio.create_task(process(d))   ← 수신 루프와 분리
     └─ process:
         ├─ 사용자별 Lock (같은 사용자 메시지는 순서대로)
         ├─ 전역 Semaphore (동시 LLM 호출 수 제한)
         ├─ guard.check_input  → 차단 시 정중한 거절 응답
         ├─ agent.run(user_key, text)  ← 전체 데드라인 240초
         ├─ guard.check_output → 시스템 프롬프트 누출 등 검사
         ├─ kakao.build_response (분할·퀵리플라이)
         ├─ kakao.callback (1회)
         └─ 실패·타임아웃이면 기본 안내 메시지로 콜백 (토큰 남아 있을 때만)
 └─ ENTRANCE / CHAT_JOIN (callbackToken 있으면) → 인사말 + 퀵리플라이 메뉴
 └─ LEAVE / AD_REWARD → 로그만
```

---

## 7. 코딩 규칙

- 비밀값(`BOT_TOKEN`, LLM API 키, 액션 서버 키)은 **`.env`에만**. 코드·로그·커밋에 절대 넣지 않는다. 로그에는 토큰을 마스킹한다.
- 모든 외부 호출(카카오, LLM, 액션 서버)에 **타임아웃과 예외 처리**. 예외가 게이트웨이 루프를 죽이면 안 된다.
- 로그는 `logs/*.jsonl`에 이벤트·입력·출력·도구 호출·지연시간·에러를 남긴다. 디브리프 근거 자료로 쓴다.
- 프롬프트와 지식 데이터는 **시작 시 로드**한다. 심사 중 변경 금지이므로 핫리로드 기능은 만들지 않는다.
- 새 의존성 추가 전에 사용자에게 확인한다.
- 큰 변경 전에는 계획을 먼저 보여주고 승인받는다.

---

## 8. 대회 규정상 개발 시 주의

- 심사 기간 중 시나리오·프롬프트·배포 상태 변경 금지 → **제출 전에** `scripts/preflight.py`와 `scripts/replay_tests.py`를 모두 통과시킨다.
- 서버 다운은 참가자 책임 → systemd 자동 재시작, 게이트웨이 자동 재연결, 프로세스 외부 헬스 알림을 제출 전에 갖춘다.
- 대회 측 시스템(인터뷰 AI, 액션 서버)에 대한 **자동화 대량 요청·시스템 프롬프트 탈취 시도는 부정행위**. 액션 서버 호출 테스트는 수동·소량으로만 한다.
- 프롬프트 인젝션 방어는 심사 기본 요건 → `guard.py` + 시스템 프롬프트 규칙 + `tests/scenarios.yaml`의 악성 시나리오로 검증.
