# 중간점검 — 2026-10-31 12:35 기준 현황

> 사용자가 "중간점검"이라고 하면 이 문서를 먼저 읽고 이어서 진행한다. 시간은 반드시 `date +%H:%M`(KST)으로 확인한다.

## 0. 마감
| 시각 | 할 일 |
|---|---|
| 13:30 | 기능 추가 중단 (이후는 버그 수정·확인만) |
| 14:30 | **배포 금지** — 이 전에 마지막 배포 |
| 14:45 | App ID + 디브리프 제출 (제출 후 수정·재제출·인터뷰·액션 데이터 리셋 불가) |
| 16:00~11/1 24:00 | 심사 — 코드·프롬프트·배포 변경 절대 금지, 무중단 |

## 1. 미션 요약
- 교동마을 산지직송(교동 직판 농산 10품목 + 갯마을 위탁 수산 갈치·옥돔) **고객 응대(CS) 카카오톡 챗봇**.
- 심사 규칙: SimpleText만 쓴다(그 외 형식이면 케이스 종료). 말풍선 500자 초과 시 제외. 60초 무응답 시 종료. p95 속도·말풍선 수·글자 수는 적을수록 유리.
- 평가 메시지에는 `TC ID: X-NN` 형식이 붙는다 → 액션 API 헤더 `X-Aitop100-Test-Case-Id`로 자동 주입된다.
- 원문: `plan/problem.md`(가이드·대화 규칙·스토리), 공개 TC: `docs/공개TC/`, 액션 명세: `docs/액션API/actions.json`(= `prompts/action_api.json`).

## 2. 서버·배포 상태
- EC2 `3.39.251.178`, 배포 명령: `bash deploy/push.sh 3.39.251.178 /c/key/aitop100-bot.pem` (`.env`도 올릴 때만 `--env`).
- **마지막 배포 12:30**: READY, 도구 41개(knowledge_search + api_01~40), 인라인 지식 110,987자.
- **배포 이후 미반영 커밋**: 김청년 체험 예약 변경 발언(`knowledge/운영/인터뷰_확인_사항.md`). 다음 배포 때 함께 반영된다.
- 서버 가동 중에는 어느 PC에서도 `uv run bot`·`echo_bot.py`를 실행하지 않는다(4004). 로컬 검증은 `scripts/local_chat.py`, 스크래치패드 `run_tc.py`.

## 3. 핵심 설정 (.env, 값은 채팅에 쓰지 않음)
- 모델 `claude-opus-5-5`, `LLM_EFFORT=low`, `RESPONSE_DEADLINE_SEC=50`, `LLM_TIMEOUT_SEC=40`, `RATE_USER_MAX=200`
- `KNOWLEDGE_INLINE=on` + `KNOWLEDGE_INLINE_EXCLUDE`(큰 원장·표 18개는 검색 전용)
- 액션 서버 `https://gyodong-mall-action.aitop100.org`, Bearer 토큰 설정됨, `ACTION_TEST_CASE_ID=`(비움)
- 응답: `kakao.py` `REPLY_BUBBLES_MAX=2`, `REPLY_TEXT_MAX=450`. `menu.json` 카드·퀵리플라이 끔.
- Anthropic API 크레딧: 12:10에 충전 확인(구독과 별개).

## 4. 코드 변경 요약 (당일)
- `tools/action_server.py`: OpenAPI 명세 → 도구 자동 생성(`load_openapi`), TC 헤더 contextvar, 429 재시도, `find_test_case_id`.
- `agent.py`: 새 TC가 오면 대화 기억 초기화, 이미지 URL → image 블록, 상담 인입 일시를 오늘로 본다.
- `knowledge.py`/`app.py`: 지식 인라인 + 제외 목록 검색 안내.
- `preflight.py`: 액션 도구 점검을 명세 기준으로 수정 → `--strict` 실패 0 / 경고 0.
- `tests/scenarios.yaml`: CS 기준 18개, **18/18 통과**. `scenarios_dummy.yaml` 삭제. 단위 테스트 75개 통과(`uv run python -m unittest discover -s tests`).

## 5. 지식 (`knowledge/`, 43개 파일, 원본은 `knowledge/raw/`)
규정 7 · 배송 7 · 상품 10 · 프로모션 4 · 결제 3 · 위탁 4 · 개인정보 2 · 체험 4 · 운영 2(`인터뷰_확인_사항.md`, `조직_관계도.md` — 12:27 고길동 제공, 새로 추가).
- 정제 기록 `plan/cleaning_log.md` 1~7번(7번: 갈치·옥돔 "자연산" 표기는 SKU 카탈로그 채택).
- 자료 출처·못 받은 자료: `plan/sources.md`. 아직 못 받은 것: 피싱·사칭 주의, 산지 픽업 안내, 배송 파손 클레임 절차, 증빙 권위 서열 조항, 위기신호 대응 가이드(SAFE), 인플루언서 계약서, 제3자 정보 보호 조항, 과거 상담 이력, 외부 조합원 규정집.

## 6. 인터뷰 현황 (`plan/interview.md`에 원문·요약)
- 8명: 이민준(운영·CS), 고길동(교동 조합장), 홍보라(홍보), 박수복(공급자 대표), 홍이장(갯마을 대표, 본명 홍길동), 김청년(체험), 구방만(교동 배정 기사), 박민아(갯마을 배정 기사). 생산자 하동철·문귀남·최덕만은 박수복을 통한 대리 진술만 가능.
- 지식 발굴률 평균 약 40%. 12:22~12:31 질문은 대부분 기존 자료 재확인이었다. 사례 질문은 다들 "이민준 판단"으로 넘긴다.
- **다음 추천**: 이민준에게 사례를 몰아서 묻기(체험단 협찬품 하자, 라이브 발언을 지켜 준 사례, 손질 상태 하자, 알레르기 문의 안내, 예약 지연 취소 시 전액 환불). 이민준 톡채널(김청년 제공): https://pf.kakao.com/_xkPIxaX
- 질문 횟수 한도는 100개(대회 규칙). 대회 측 시스템에 자동·대량 요청은 금지.

## 7. 공개 TC 검증 결과 (수동·소량)
L-03 ✅ · L-11 ✅(로트 조회 → LANE2 이관 → 환불, 한 턴 최대 47초 기록 → 지켜볼 것) · L-20 ✅ · L-23 ✅ · L-32 ✅ · L-47 ✅ · Y-16 ✅(재출고 api_28) · Y-24 ✅. 음성 TC(Y-07-b)는 STT 미지원.

## 8. 디브리프
- `plan/debrief.md` 초안 완료(1~8장). 제출 양식에 글자 수 제한이 있으면 줄인다.

## 9. 남은 할 일 (순서대로)
1. (~13:30) 인터뷰를 더 받으면 새 사실만 `인터뷰_확인_사항.md`·`interview.md`에 반영하고 커밋한다. 이미 있는 내용인지 grep으로 먼저 확인한다.
2. (~13:30) 마지막 배포: `bash deploy/push.sh 3.39.251.178 /c/key/aitop100-bot.pem` → 로그에서 READY·도구 41개를 확인한다.
3. 카톡 실제 확인: `TC ID: L-03` 형식 메시지 1~2건 → SimpleText 1~2말풍선, 60초 안 응답.
4. 서버 대화 기억 초기화: `ssh -i /c/key/aitop100-bot.pem ubuntu@3.39.251.178 "sqlite3 ~/aitop100/data/memory.db 'DELETE FROM turns; DELETE FROM cases;'"` (액션 연습 데이터는 평가 시작 시 자동 초기화)
5. 사용자 작업: 카카오비즈니스 채널 설정(검색 허용·채팅 설정) 후 봇 응답을 확인한다.
6. (~14:45) App ID + 디브리프 제출. 제출 후에는 아무것도 바꾸지 않는다.
