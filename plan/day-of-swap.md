# 대회 당일 교체 목록·순서 (10/31 토)

> 원칙: **코드 구조는 건드리지 않고 파일 교체로 끝낸다.** 바꿀 때마다 `git commit` → 문제 생기면 `git checkout`으로 되돌린다.
> 서버 봇은 당일 내내 살아 있게 둔다 (교체 전 더미 상태로도 답은 한다). **로컬에서 `uv run bot` 금지** (4004로 서버 봇이 끊김). 로컬 확인은 `local_chat`·`replay_tests`만.

## 0. 당일 아침 (09:00 전)
```bash
cd /c/KJS/AI_TOP_100
git status                                    # 깨끗한지
ssh -i /c/key/aitop100-bot.pem ubuntu@3.39.251.178 'systemctl is-active aitop100-bot; cat ~/aitop100/logs/health.json'
```
- [ ] 카톡으로 서버 봇에 1회 대화 → 답 오는지
- [ ] 텔레그램 알림 봇 대화방 열려 있는지

## 1. 교체 대상 파일 (이것만 바꾼다)

| 순서 | 파일 | 할 일 | 언제 |
|---|---|---|---|
| ① | `knowledge/_dummy/` | **폴더 통째로 삭제** | 11:30 정제 시작 시 |
| ② | `knowledge/raw/` | 받은 원본 파일 그대로 저장 (git·배포 제외 폴더) | 인터뷰 중 수시 |
| ③ | `knowledge/*.csv·json·md` | 정제본. 파일명은 한글 OK, **컬럼명은 질문에 쓸 말로** (예: `품목`, `재고량`, `단위`) | 11:30~12:20 |
| ④ | `plan/cleaning_log.md` | 원래 값 → 수정 값 → 근거 (디브리프 근거). **`knowledge/`에 두지 않는다** — 봇이 지식으로 읽어 답변에 섞인다 | 정제하면서 |
| ⑤ | `prompts/system.md` | `system.template.md` 기반으로 새로 작성. **`[임시]` 주석 줄 삭제**, `{{ }}` 하나도 남기지 않기 | 12:20~ |
| ⑥ | `src/bot/tools/action_server.py` | 맨 위 `ENDPOINTS` 목록만 채운다 (스펙의 엔드포인트마다 `Endpoint(...)` 1개) | 12:20~ |
| ⑦ | `.env` | `ACTION_SERVER_BASE_URL`, `ACTION_SERVER_API_KEY` (+ 인증 방식이 다르면 `ACTION_SERVER_AUTH_HEADER`/`_SCHEME`) | 스펙 확인 즉시 |
| ⑧ | `prompts/menu.json` | `greeting`(소개 한 줄), **`menu_card`**(핵심 기능 버튼 최대 3개: label 14자 이하 + 눌렀을 때 보낼 문장). `quick_replies`는 채널채팅에서 화면에 안 보였음, `blocked` 문구 | 13:00~ |
| ⑨ | `tests/scenarios.yaml` | `data_lookup`·`follow_up`을 실제 기능 질문으로 바꾸고, 기능별 정상 질문 2개씩 추가 | 13:00~ |
| ⑩ | `tests/scenarios_dummy.yaml` | **삭제** (또는 실제 데이터 정답 검증용으로 다시 작성) | 13:00~ |

### ⑥ 액션 서버 엔드포인트 예시
```python
ENDPOINTS: list[Endpoint] = [
    Endpoint(
        name="get_inventory",                       # 영문 snake_case
        description="품목별 현재 재고를 조회한다. 재고 질문에는 knowledge_search보다 이걸 우선한다.",
        method="GET", path="/inventory",            # 경로 변수는 "/orders/{order_id}"
        input_schema={"type": "object", "properties": {"item": {"type": "string", "description": "품목명"}}},
    ),
    Endpoint(
        name="create_order", description="주문을 등록한다.",
        method="POST", path="/orders",
        input_schema={"type": "object", "properties": {
            "item": {"type": "string"}, "quantity": {"type": "integer"}},
            "required": ["item", "quantity"]},
        mutating=True,                              # 상태 변경 → 사용자 확인 후 호출하라는 문구 자동 추가
    ),
]
```
- GET은 나머지 입력이 쿼리스트링, 그 외는 JSON 본문. 응답 형식이 특이하면 description에 "응답의 xx 필드가 재고"처럼 적는다.
- **연동 확인은 엔드포인트당 1회 수동 호출만** (자동화 대량 요청 = 부정행위). 예:
  `uv run python scripts/local_chat.py --once "사과 재고 조회해줘" -v` → `-v`로 도구 호출·응답 확인
- 스펙이 이 틀에 안 맞으면(서명·특수 인증 등) `ActionServerClient.request`만 고친다.

## 2. 로컬 검증 (교체할 때마다)
```bash
uv run python scripts/local_chat.py -v                      # 손으로 몇 개 물어보기 (/reset 으로 기억 초기화)
uv run python -m unittest discover -s tests                 # 코드 안 건드렸으면 생략 가능
uv run python scripts/replay_tests.py                       # 실패 0 목표
uv run python scripts/replay_tests.py --type malicious      # 프롬프트 바꿀 때마다 반드시
uv run python scripts/preflight.py                          # FAIL 0
git add -A && git commit -m "당일: <무엇을 바꿨는지>"
```

## 3. 서버 배포 (13:30~14:15, 여러 번 해도 됨)
```bash
bash deploy/push.sh 3.39.251.178 /c/key/aitop100-bot.pem --env    # .env 바꿨으면 --env
```
- preflight가 실패하면 **재시작하지 않는다** → 서버의 이전 봇이 계속 동작. 메시지 보고 고친 뒤 다시.
- 배포 후 카톡(PC·모바일 둘 다)에서 실제 대화 3회 이상: 정상 질문 / 데이터 없는 질문 / 인젝션 1개
- `/reset`이 카톡엔 없으므로, 테스트하던 내 대화 기억을 지우려면:
  `ssh ... "sqlite3 ~/aitop100/data/memory.db 'DELETE FROM turns'"` (심사 시작 전 1회 권장)

## 4. 제출 직전 (14:45까지)
```bash
PREFLIGHT_ARGS=--strict bash deploy/push.sh 3.39.251.178 /c/key/aitop100-bot.pem   # WARN도 실패 처리
uv run python scripts/replay_tests.py                                              # 실패 0
git push
```
- [ ] `--strict` 통과 = 임시 프롬프트·더미 데이터·액션 서버 미설정 없음
- [ ] 서버 대화 기억 초기화 (위 sqlite3 명령)
- [ ] 텔레그램 알림 정상 (`ssh ... '~/aitop100/.venv/bin/python ~/aitop100/scripts/watchdog.py --test'`)
- [ ] 로컬에 게이트웨이 프로세스 없음
- [ ] App ID 복사 (콘솔 앱 정보) + 디브리프(`plan/debrief.md`, 5장은 초안 있음 — 5.2 액션 서버 도구·5.6 결과 채우기) → **제출 1회**

## 5. 제출 후 ~ 11/1 24:00
- **배포·코드·프롬프트·데이터 변경 금지.** `push.sh` 실행 금지.
- 볼 것: 텔레그램 알림, `ssh ... 'tail -f ~/aitop100/logs/events.jsonl'`
- 알림이 오면: 4004 → 다른 곳의 같은 토큰 프로세스 종료 / LLM 오류 → Anthropic 콘솔 크레딧·키 확인 / 서버 무응답 → AWS 콘솔에서 인스턴스 상태 확인(재부팅해도 systemd가 자동 시작)

## 되돌리기
```bash
git log --oneline | head          # 마지막으로 잘 되던 커밋 찾기
git checkout <커밋> -- prompts/system.md knowledge/   # 특정 파일만 되돌리기
bash deploy/push.sh 3.39.251.178 /c/key/aitop100-bot.pem
```
