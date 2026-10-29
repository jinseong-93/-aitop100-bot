# Claude Code 작업 프롬프트 (순서대로 사용)

> VSCode의 Claude Code에 단계별로 하나씩 붙여 넣는다. 한 단계가 **실제로 동작하는 것을 확인한 뒤** 다음으로 넘어간다.
> 각 단계 끝에 "변경 파일 목록과 실행·확인 방법을 알려줘"가 붙어 있다.

---

## STEP 0. 착수 확인

```
CLAUDE.md와 docs/ 문서를 모두 읽어줘. 읽은 뒤 다음을 정리해서 보여줘. 코드는 아직 쓰지 마.
1) 게이트웨이 연결부터 콜백 답장까지 흐름을 네 말로 요약
2) CLAUDE.md 4장의 카카오 제약 중 코드로 강제해야 하는 항목과 어느 모듈에서 처리할지
3) 문서에서 불확실하거나 서로 안 맞는 부분 (예: RESUME 성공 응답 프레임, extras.code 타입)
4) STEP 1~8 진행 계획에 대한 의견
```

## STEP 1. 프로젝트 골격 + 공식 에코봇 검증

```
uv 기반 Python 3.11 프로젝트를 만들어줘. pyproject.toml, .env.example(BOT_TOKEN, LLM 관련 키, LOG_DIR), .gitignore(.env, logs/, *.db)를 포함해.
먼저 docs/kakaotalk-bot-gateway.md 4장의 공식 에코봇 코드를 scripts/echo_bot.py에 원문 그대로 옮겨줘. 이걸로 내 봇 토큰·호출 허용 IP·웹훅 미등록 상태를 검증할 거야.
실행 방법과, READY 로그가 안 뜨거나 콜백이 실패할 때 확인할 순서(4001, 웹훅 등록 여부, 허용 IP, -881 등)를 알려줘.
```

> 확인: 카카오톡 채널에 메시지 → `echo: ...` 답장. **확인 후 echo_bot은 반드시 종료** (4004 방지).

## STEP 2. 게이트웨이 모듈 (운영 품질)

```
src/bot/gateway.py, config.py, main.py를 만들어줘. 공식 예제를 기반으로 하되 다음을 고쳐줘.
- 지수 백오프(1→2→4…최대 30초, 성공 시 초기화)
- HEARTBEAT를 interval보다 약간 짧게, ACK 미수신 감지 시 연결 끊고 재연결
- Close code별 처리: 1001·네트워크→RESUME, 4009→reset 후 IDENTIFY, 4001·4003·4004→재시도 없이 종료(종료 코드 비정상)
- RESUME 후 응답 프레임은 문서에 없으니, 들어오는 프레임을 그대로 로그로 남겨 확인할 수 있게
- 수신 루프는 블로킹하지 않고, DISPATCH를 handler에 넘기기만
- 토큰은 로그에서 마스킹
handler는 일단 에코만 하는 임시 구현으로 연결해줘.
```

> 확인: 서버 실행 중 네트워크를 잠깐 끊었다 연결 → 재연결 로그. 메시지 연속 전송해도 모두 답장.

## STEP 3. 카카오 응답 모듈

```
src/bot/kakao.py를 만들어줘. docs/kakaotalk-bot-rest-api.md와 error-codes.md 기준으로.
- callback(token, skill_response): 타임아웃, 응답 errorCount 검사, 에러코드 분류 로그(-881은 재시도 금지)
- 빌더: text(), quick_replies(), basic_card(), list_card() 등 자주 쓸 것만. 글자 수·개수 제한을 빌더에서 검증해 초과 시 자르거나 예외
- split_text(): 긴 답을 문단 기준으로 최대 3개 말풍선(각 1000자 이하)으로 나누고, 넘치면 마지막에 "더 필요하시면 말씀해 주세요"
- 마크다운 기호(**, ##, 표)를 카톡용 평문으로 정리하는 sanitize()
단위 테스트도 같이 만들어줘.
```

## STEP 4. 핸들러

```
src/bot/handler.py를 CLAUDE.md 6장 흐름대로 만들어줘.
- MESSAGE_CREATE: d.id 중복 제거(최근 N개), create_task로 분리, botUserKey별 Lock, 전역 Semaphore
- 전체 데드라인 240초. 넘으면 기본 안내 메시지로 콜백
- 어떤 예외든 사용자에게는 "일시적인 오류" 안내 1회, 로그엔 스택트레이스
- ENTRANCE/CHAT_JOIN: 인사말 + 퀵리플라이 (문구는 config나 prompts 파일에서 로드)
- 모든 이벤트·입출력·지연시간을 logs/events.jsonl에 기록
에이전트 호출 부분은 인터페이스만 두고 지금은 에코로.
```

## STEP 5. LLM + 에이전트 루프 + 도구 레지스트리

```
src/bot/llm.py, agent.py, tools/를 만들어줘.
- llm.py: 제공자 교체 가능한 인터페이스. 우선 {{사용할 LLM 제공자}} 구현. 타임아웃·재시도(백오프 2회)
- agent.py: 시스템 프롬프트(prompts/system.md) + 대화 기록 + 도구 호출 루프. 최대 도구 호출 반복 6회, 반복 초과 시 지금까지 결과로 답
- tools/__init__.py: 이름·설명·JSON 스키마·async 핸들러로 등록하는 레지스트리. 도구 실행 예외는 에러 메시지로 LLM에 돌려주기
- tools/knowledge_search.py: knowledge/ 폴더의 CSV·JSON·MD를 로드해 키워드/필터 조회
- tools/action_server.py: 당일 스펙을 받아 채울 스텁. base_url·인증 헤더·타임아웃·재시도·응답 로깅까지 범용으로 미리 구현
- memory.py: botUserKey별 최근 10턴 SQLite 저장 (재시작해도 유지)
prompts/system.md가 없으면 시작을 거부하게 해줘.
```

## STEP 6. 가드 + 로컬 테스트 도구

```
src/bot/guard.py, scripts/local_chat.py, scripts/replay_tests.py, tests/scenarios.yaml을 만들어줘.
- guard: 입력 길이 상한(예: 1000자), 흔한 인젝션 패턴 탐지 시 플래그(차단보다는 플래그 + 시스템 프롬프트가 처리), 출력에 시스템 프롬프트 문장이 일정 길이 이상 포함되면 차단하고 거절 문구로 교체
- local_chat.py: 카카오 없이 터미널에서 agent.run을 호출. 가짜 botUserKey 지정 가능
- replay_tests.py: scenarios.yaml의 각 시나리오를 실행해 응답·사용 도구·지연시간을 표로 출력하고, expect 조건(포함/미포함 문자열, 사용해야 할 도구) 검사
tests/scenarios.yaml에는 정상·경계·악성 예시를 넣어줘 (악성은 plan/RUNBOOK.md 6장 참고).
```

## STEP 7. 배포·운영

```
deploy/bot.service(systemd, Restart=always, RestartSec=5, 환경파일 지정, 로그), deploy/deploy.sh(git pull → uv sync → preflight → restart), scripts/preflight.py를 만들어줘.
preflight 점검 항목: .env 필수값, prompts/system.md 존재·비어있지 않음, knowledge 로드 건수, LLM 1회 호출 성공, 카카오 명령어 조회 API로 토큰·허용 IP 확인(GET /v1/bot/commands), 디스크·로그 폴더 쓰기 가능.
그리고 게이트웨이가 READY 이후 N분 동안 이벤트도 HEARTBEAT_ACK도 없으면 알림을 보내는 간단한 워치독(외부 알림 방법은 내게 물어봐)도 제안해줘.
```

> 확인: 서버에서 `kill -9`로 프로세스를 죽여도 5초 후 자동 복구되고 카톡 답장이 다시 오는지.

## STEP 8. 리허설용 더미 데이터로 전체 점검

```
교동마을·갯마을을 가정한 가짜 지식 데이터(knowledge/_dummy/)와 임시 system.md를 만들어서 local_chat과 replay_tests로 전체 흐름을 돌려줘. 이건 대회 당일 다 지울 거야.
끝나면 당일에 내가 교체해야 하는 파일 목록과 순서를 plan/day-of-swap.md로 정리해줘.
```

---

## 대회 당일 Claude Code에 주는 프롬프트 예시

```
[데이터 정제]
knowledge/raw/에 대회에서 받은 파일을 넣었어. 각 파일의 구조, 단위, 결측·중복·이상치, 파일 간 불일치를 표로 보고해줘. 수정은 하지 말고 보고만.
```
```
[정제 실행]
방금 보고한 문제 중 1,3,4번은 이 기준으로 고쳐줘: {{기준}}. 원본은 보존하고 knowledge/에 정제본과 변경 로그(cleaning_log.md)를 남겨줘.
```
```
[액션 서버 연동]
문제 페이지의 액션 서버 스펙이야: {{붙여넣기}}. tools/action_server.py에 도구로 구현하고, 각 엔드포인트를 1회씩만 수동 호출해서 응답 형식을 확인해줘. 반복 호출은 하지 마.
```
```
[최종 점검]
replay_tests 전체 실행하고 실패 항목만 보여줘. 그다음 preflight 실행.
```
