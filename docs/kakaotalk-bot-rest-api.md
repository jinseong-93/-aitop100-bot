---
title: 카카오톡 봇 REST API 레퍼런스
source: https://developers.kakao.com/docs/ko/bot/rest-api
retrieved: 2026-10-27
related: kakaotalk-bot-overview.md (개념·흐름·쿼터)
purpose: AI 코딩 에이전트가 카카오톡 봇 REST API 호출 코드를 작성할 때 참조하는 명세
---

# 카카오톡 봇 REST API 레퍼런스

> 원문의 필드 명세, 제약, 예제를 빠짐없이 옮겼습니다. 원문에 없는 내용은 `[NOTE]`로 표시했습니다.

## 0. 공통 사항

| 항목 | 값 |
|---|---|
| Base URL | `https://kapi.kakao.com` |
| 인증 헤더 | `Authorization: KakaoAK ${BOT_TOKEN}` (봇 생성 시 발급되는 **봇 인증 토큰**) |
| 콘텐츠 타입 | `Content-Type: application/json` (POST 요청) |
| 응답 타입 | `application/json;charset=UTF-8` |
| 사전 요구 사항 | 봇 생성 |

### 엔드포인트 목록

| ID | 기능 | Method | Path | 추가 헤더 | 쿼터 |
|---|---|---|---|---|---|
| `callback` | 메시지 콜백 (답장) | POST | `/v1/bot/callback` | `X-Bot-Callback-Token` | 초당 200 / 일 18,000,000 |
| `send_message` | 메시지 전송 (봇이 먼저 보냄) | POST | `/v1/bot/send_message` | - | 초당 200 / 일 1,000 |
| `commands_get` | 명령어 전체 조회 | GET | `/v1/bot/commands` | - | 초당 20 |
| `commands_update` | 명령어 전체 수정 | POST | `/v1/bot/commands/update` | - | 초당 20 |
| `guide_get` | 도움말 조회 | GET | `/v1/bot/guide` | - | 초당 20 |
| `guide_update` | 도움말 수정 | POST | `/v1/bot/guide/update` | - | 초당 20 |

### 에러 응답 형식 (원문 예시)

```json
// HTTP/1.1 400 Bad Request
{
  "code": -870,
  "msg": "TalkBotCommonException",
  "extras": {
    "code": 10001,
    "message": "유효하지 않은 앱입니다."
  }
}
```

- 상세 원인은 `extras.code`와 `extras.message`로 판단합니다. 코드 목록은 카카오톡 봇 > 에러 코드 문서에 있습니다.

---

## 1. 메시지

### 1.1 메시지 콜백 — `POST /v1/bot/callback`

사용자 메시지 등 이벤트에 대한 **응답 메시지**를 봇으로 발송합니다.

**헤더**

| 이름 | 필수 | 설명 |
|---|:-:|---|
| `Authorization` | O | `KakaoAK ${BOT_TOKEN}` |
| `X-Bot-Callback-Token` | O | 봇 콜백 토큰. 메시지 발송 권한 검증용 커스텀 헤더. 이벤트 페이로드의 `d.callbackToken` 값. **카카오톡 서버에서 전달받은 뒤 5분 후 만료** |

**본문**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `skillResponse` | `SkillResponse` | O | 발송할 스킬 응답 객체 (카카오 i 오픈빌더 스킬 응답 포맷, 메시지 전송 API 본문과 동일) |

**응답** → `SendResult` (아래 공통 응답)

**예제**

```bash
curl -X POST "https://kapi.kakao.com/v1/bot/callback" \
  -H "Authorization: KakaoAK ${BOT_TOKEN}" \
  -H "X-Bot-Callback-Token: ${BOT_CALLBACK_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "skillResponse": {
      "version": "2.0",
      "template": {
        "outputs": [
          { "simpleText": { "text": "처리가 완료되었습니다." } }
        ]
      }
    }
  }'
```

```json
// HTTP/1.1 200 OK
{ "totalCount": 1, "sendCount": 1, "errorCount": 0 }
```

### 1.2 메시지 전송 — `POST /v1/bot/send_message`

봇이 있는 방에 **봇이 먼저** 메시지를 보냅니다.

- 채널채팅: 수신자가 **채널 친구**여야 함
- 일반채팅·오픈채팅: 봇이 **방에 초대**되어 있어야 함

**헤더**

| 이름 | 필수 | 설명 |
|---|:-:|---|
| `Authorization` | O | `KakaoAK ${BOT_TOKEN}` |

**본문**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `botUserKey` | String | 택1* | 채널채팅으로 발송할 때 사용 |
| `botGroupKey` | String | 택1* | 일반채팅·오픈채팅·팀채팅으로 발송할 때 사용 |
| `skillResponse` | `SkillResponse` | O | 발송할 스킬 응답 객체 |

\* `botUserKey`와 `botGroupKey` 중 하나는 반드시 넣어야 합니다.

**응답** → `SendResult`

**예제**

```bash
curl -X POST "https://kapi.kakao.com/v1/bot/send_message" \
  -H "Authorization: KakaoAK ${BOT_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "botGroupKey": "grp456",
    "skillResponse": {
      "version": "2.0",
      "template": {
        "outputs": [
          { "simpleText": { "text": "안녕하세요!" } }
        ]
      }
    }
  }'
```

```json
// HTTP/1.1 200 OK
{ "totalCount": 1, "sendCount": 1, "errorCount": 0 }
```

### 1.3 공통 응답 `SendResult` (콜백과 전송이 같음)

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `totalCount` | Integer | O | 전체 발송 대상 말풍선 수 |
| `sendCount` | Integer | O | 발송 성공 수 |
| `errorCount` | Integer | O | 발송 실패 수 |

> [NOTE] HTTP 200이어도 `errorCount > 0`이면 일부 말풍선이 실패한 것이므로 함께 확인해야 합니다.

---

## 2. SkillResponse 구조

### 2.1 SkillResponse

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `version` | String | O | 스킬 응답 버전. **`"2.0"`만 지원** |
| `template` | `SkillTemplate` | O | 말풍선과 퀵리플라이 템플릿 |
| `extra` | JSON | X | 부가 정보(키는 String, 값은 Object). 사용자 멘션 시 멘션할 사용자 정보를 넣음 (→ 4.1) |

### 2.2 SkillTemplate

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `outputs` | `Component[]` | O | 말풍선 컴포넌트 목록. **최소 1개, 최대 3개** |
| `quickReplies` | `QuickReply[]` | X | 빠른 답장 목록. **최대 10개** |

### 2.3 Component (outputs의 각 원소)

원소 하나에 아래 키 중 **하나만** 넣습니다.

| 키 | 타입 |
|---|---|
| `simpleText` | `SimpleText` |
| `simpleImage` | `SimpleImage` |
| `textCard` | `TextCard` |
| `basicCard` | `BasicCard` |
| `commerceCard` | `CommerceCard` |
| `listCard` | `ListCard` |
| `itemCard` | `ItemCard` |
| `carousel` | `Carousel` (채널채팅만 지원) |

### 2.4 QuickReply

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `label` | String | O | 사용자에게 보이는 바로가기 응답 문구 |
| `action` | Enum | O | `message`: 선택한 발화가 그대로 전달됨 |
| `messageText` | String | X | 사용자에게 보이는 발화 |
| `extra` | JSON | X | 블록 호출 시 스킬 서버로 추가 전달하는 정보 |

> 이해하기 문서 기준으로 퀵리플라이는 채널채팅에서 사용합니다.

---

## 3. 말풍선 컴포넌트 명세

### 3.1 SimpleText

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `text` | String | O | 최대 1,000자. 500자를 넘으면 이후 글자는 생략되고 '전체 보기' 버튼으로 확인. 멘션은 `{{#mentions.{userKey}}}` 형식으로 삽입 |

### 3.2 SimpleImage

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `imageUrl` | String | O | 이미지 URL. 카카오가 이 URL을 스크랩해서 전달 |
| `altText` | String | X | 스크린 리더 대체 텍스트, 최대 50자 |

### 3.3 TextCard

채널채팅 캐러셀을 텍스트 카드로 구성할 때도 사용합니다.

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `title` | String | O | 최대 50자, 검정색 |
| `description` | String | O | 단일형은 title 포함 400자, 캐러셀형은 128자. title과 함께 쓰면 회색으로 표시 |
| `buttons` | `Button[]` | O | 가로 정렬 최대 2개, 세로 정렬 최대 3개 |
| `buttonLayout` | Enum | X | `vertical` 또는 `horizontal` |

### 3.4 BasicCard

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `title` | String | O | 최대 50자 |
| `description` | String | O | 최대 230자. title과 함께 쓰면 회색 |
| `thumbnail` | `Thumbnail` | O | 카드 상단 이미지 |
| `buttons` | `Button[]` | O | 가로 최대 2개, 세로 최대 3개 |
| `buttonLayout` | Enum | X | `vertical` 또는 `horizontal` |

### 3.5 ListCard

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `header` | `ListItem` | O | 카드 상단 항목 (title만 적용) |
| `items` | `ListItem[]` | O | 단일형 최대 5개, 캐러셀형 최대 4개 |
| `buttons` | `Button[]` | O | 가로 최대 2개, 세로 최대 3개 |
| `buttonLayout` | Enum | X | `vertical` 또는 `horizontal` |

**ListItem**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `title` | String | O | header에 쓰면 카드 제목, items에 쓰면 항목 제목 |
| `imageUrl` | String | X | items 항목의 오른쪽 이미지 |
| `link` | `Link` | X | 선택 시 이동할 링크. PC는 pc → web, 모바일은 mobile → web 순으로 적용 |
| `description` | String | X | items 항목 설명 (header에는 적용 안 됨) |
| `messageText` | String | X | action이 `message`일 때 사용자 발화로 보낼 텍스트 |
| `extra` | JSON | X | 블록 호출 시 스킬 서버로 추가 전달하는 정보 |
| `action` | Enum | X | `message` |

### 3.6 ItemCard

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `itemList` | `Item[]` | O | 단일형 최대 10개, 캐러셀형 최대 5개 |
| `title` | String | O* | 단일형 200자·12줄, 캐러셀형 100자·12줄 |
| `description` | String | O* | 단일형 200자·12줄, 캐러셀형 100자·12줄 |
| `head` | `Head` | O* | `profile`과 함께 쓸 수 없음. 캐러셀에서는 모든 카드에 일괄 적용해야 함 |
| `imageTitle` | `ImageTitle` | X | 이미지를 포함한 제목·설명 (이미지는 오른쪽 고정). 캐러셀에서는 일괄 적용 |
| `itemListAlignment` | Enum | X | `left` 또는 `right` |
| `itemListSummary` | `ItemListSummary` | X | 아이템 가격 정보 |
| `thumbnail` | `Thumbnail` | X | 단일형은 2:1(800x400) 또는 1:1(800x800), 캐러셀형은 2:1만. 캐러셀에서는 일괄 적용 |
| `profile` | `Profile` | X | `head`와 함께 쓸 수 없음. 캐러셀에서는 일괄 적용 |
| `buttons` | `Button[]` | O | 가로 최대 2개, 세로 최대 3개. `share` 액션은 일부 필드만 공유됨 |
| `buttonLayout` | Enum | X | `vertical` 또는 `horizontal` |

> [NOTE] 원문 표에서는 `title`, `description`, `head`가 필수인데, 원문 예제(3.9)에는 이 세 필드가 없고 `imageTitle`만 있습니다. 실제 API에서 필수인지 검증이 필요합니다.

**ImageTitle**: `title`(String, O), `description`(String, X), `imageUrl`(String, X)
**Head**: `title`(String, O)
**Item**: `title`(String, O, 최대 6자), `description`(String, O, 최대 2줄)
**ItemListSummary**: `title`(String, O, 최대 6자), `description`(String, O, 최대 14자, 통화기호·숫자·콤마·소수점·공백만 허용)

### 3.7 CommerceCard

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `price` | Integer | O | 제품 가격 |
| `currency` | String | O | `"won"` 고정 |
| `thumbnails` | `Thumbnail[]` | O | 현재 **1개만** 가능 |
| `buttons` | `Button[]` | O | 가로 최대 2개, 세로 최대 3개 |
| `title` | String | X | 최대 30자 |
| `description` | String | X | 최대 40자 |
| `discount` | Integer | X | 할인 금액 |
| `discountRate` | Integer | X | 할인율 |
| `discountedPrice` | Integer | X | 할인가 |
| `profile` | `Profile` | X | 판매자 프로필 |
| `buttonLayout` | Enum | X | `vertical` 또는 `horizontal` |

### 3.8 Carousel (채널채팅 전용)

| 이름 | 타입 | 필수 | 제약 / 설명 |
|---|---|:-:|---|
| `type` | Enum | O | `basicCard`, `commerceCard`, `listCard`, `itemCard`, `textCard` |
| `items` | `Card[]` | O | 최대 10개 (`listCard`는 최대 5개). 각 원소는 `type`에 맞는 카드 객체 |
| `header` | `CarouselHeader` | O | 캐러셀 커버. **`textCard`, `listCard` 캐러셀은 지원 안 함** |

**CarouselHeader**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `title` | String | O | 최대 2줄 |
| `description` | String | O | 최대 3줄 |
| `thumbnail` | `Thumbnail` | O | 배경 이미지. 현재 `imageUrl`만 지원. 캐러셀 안의 모든 이미지는 1:1 또는 2:1로 통일해야 함 |

### 3.9 컴포넌트별 예제 (`template.outputs` 값)

원문 콜백 API 예제 탭에서 추출했습니다. 요청 본문 전체는 `{"skillResponse":{"version":"2.0","template":{"outputs": <아래 배열>}}}` 형태입니다.

```json
// SimpleText
[{ "simpleText": { "text": "처리가 완료되었습니다." } }]
```

```json
// SimpleImage
[{ "simpleImage": {
    "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/lj3JUcmrzC53YIjNDkqbWK.jpg",
    "altText": "보물상자입니다"
}}]
```

```json
// TextCard
[{ "textCard": {
    "title": "카카오디벨로퍼스에 오신 것을 환영합니다.",
    "description": "카카오디벨로퍼스에서 다양한 API를 만나보세요.",
    "buttons": [
      { "action": "webLink", "label": "소개 보러가기", "webLinkUrl": "https://developers.kakao.com/" }
    ]
}}]
```

```json
// BasicCard
[{ "basicCard": {
    "title": "보물상자",
    "description": "보물상자 안에는 뭐가 있을까",
    "thumbnail": { "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/lj3JUcmrzC53YIjNDkqbWK.jpg" },
    "buttons": [
      { "action": "message", "label": "열어보기", "messageText": "짜잔! 우리가 찾던 보물입니다" }
    ]
}}]
```

```json
// CommerceCard
[{ "commerceCard": {
    "title": "빈티지 목재 보물 상자",
    "description": "보물 상자 안에는 무엇이?",
    "price": 10000,
    "discount": 1000,
    "currency": "won",
    "thumbnails": [{ "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/lj3JUcmrzC53YIjNDkqbWK.jpg" }],
    "buttons": [
      { "action": "webLink", "label": "구매하기", "webLinkUrl": "https://developers.kakao.com/" },
      { "action": "webLink", "label": "더 알아보기", "webLinkUrl": "https://developers.kakao.com/" }
    ]
}}]
```

```json
// ListCard
[{ "listCard": {
    "header": { "title": "카카오디벨로퍼스를 소개합니다." },
    "items": [
      { "title": "카카오톡 채널", "description": "채널을 통해 소식을 전해보세요", "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/img_001.jpg" },
      { "title": "카카오 로그인", "description": "간편하게 로그인을 구현하세요", "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/img_002.jpg" },
      { "title": "카카오맵", "description": "지도 API를 활용해보세요", "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/img_003.jpg" }
    ],
    "buttons": [
      { "action": "webLink", "label": "더 알아보기", "webLinkUrl": "https://developers.kakao.com/" }
    ]
}}]
```

```json
// ItemCard
[{ "itemCard": {
    "imageTitle": { "title": "DOFQTK", "description": "Boarding Number" },
    "thumbnail": { "imageUrl": "http://dev-mk.kakao.com/dn/bot/scripts/with_barcode_blue_1x1.png", "width": 800, "height": 800 },
    "itemList": [
      { "title": "Flight", "description": "KE0605" },
      { "title": "Date", "description": "2026-07-13" },
      { "title": "From", "description": "ICN" },
      { "title": "To", "description": "SFO" },
      { "title": "Boards", "description": "8:50 AM" }
    ],
    "itemListAlignment": "right",
    "itemListSummary": { "title": "Total", "description": "$4,032.54" },
    "buttons": [
      { "action": "webLink", "label": "예매 확인하기", "webLinkUrl": "https://developers.kakao.com/" }
    ]
}}]
```

> [NOTE] 위 예제의 `thumbnail.width`와 `thumbnail.height`는 Thumbnail 명세에 없는 필드입니다.

```json
// Carousel (basicCard, 채널채팅 전용)
[{ "carousel": {
    "type": "basicCard",
    "header": {
      "title": "카카오디벨로퍼스 추천 서비스",
      "description": "다양한 API를 확인해보세요",
      "thumbnail": { "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/lj3JUcmrzC53YIjNDkqbWK.jpg" }
    },
    "items": [
      { "title": "카카오톡 채널", "description": "채널을 통해 소식을 전해보세요",
        "thumbnail": { "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/img_001.jpg" },
        "buttons": [{ "action": "webLink", "label": "자세히 보기", "webLinkUrl": "https://developers.kakao.com/" }] },
      { "title": "카카오 로그인", "description": "간편하게 로그인을 구현하세요",
        "thumbnail": { "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/img_002.jpg" },
        "buttons": [{ "action": "webLink", "label": "자세히 보기", "webLinkUrl": "https://developers.kakao.com/" }] },
      { "title": "카카오맵", "description": "지도 API를 활용해보세요",
        "thumbnail": { "imageUrl": "https://t1.kakaocdn.net/openbuilder/sample/img_003.jpg" },
        "buttons": [{ "action": "webLink", "label": "자세히 보기", "webLinkUrl": "https://developers.kakao.com/" }] }
    ]
}}]
```

---

## 4. 사용자 멘션

### 4.1 규칙

- **SimpleText에서만** 동작합니다. 채널채팅은 지원하지 않습니다.
- 한 응답에 **최대 15명**까지 멘션할 수 있습니다.
- `text`의 멘션 위치에 `{{#mentions.{userKey}}}`를 넣고, `SkillResponse.extra.mentions.{userKey}`에 사용자 정보를 넣습니다.
- `userKey`는 임의로 정하는 값입니다. `extra.mentions.{userKey}`의 `type`과 `id`를 참조해 실제 멘션으로 바뀝니다.

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `extra.mentions.{userKey}` | JSON | O | text에서 지정한 멘션 키 |
| `extra.mentions.{userKey}.type` | String | O | `"botUserKey"` 고정 |
| `extra.mentions.{userKey}.id` | String | O | 사용자 ID 값 (botUserKey) |

### 4.2 예제

```json
{
  "version": "2.0",
  "template": {
    "outputs": [
      { "simpleText": {
          "text": "🚀 주간 리더보드\n * 1위: {{#mentions.user1}}: 210점\n * 2위: {{#mentions.user2}}: 110점\n * 3위: {{#mentions.user3}}: 70점"
      } }
    ]
  },
  "extra": {
    "mentions": {
      "user1": { "type": "botUserKey", "id": "123abc456def789ghi" },
      "user2": { "type": "botUserKey", "id": "234b5c6d7e8f9g0h1i2j3k4l" },
      "user3": { "type": "botUserKey", "id": "345c6d7e8f9g0h1i2j3k4l5m" }
    }
  }
}
```

---

## 5. 공통 객체

### 5.1 Button

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `action` | Enum | O | 아래 action 표 참고 |
| `label` | String | O | 버튼 문구. 최대 14자, 가로로 2개를 배치하면 최대 8자 |
| `messageText` | String | 조건부 | 사용자 발화로 보낼 텍스트. **action이 `message`이면 필수** |
| `webLinkUrl` | String | 조건부 | 이동할 URL. **action이 `webLink`이면 필수** |
| `phoneNumber` | String | 조건부 | 전화번호. **action이 `phone`이면 필수**. PC 카카오톡에서는 보이지 않음 |
| `extra` | JSON | X | message 액션으로 블록을 호출할 때 스킬 서버로 추가 전달하는 정보 |

**action 값**

| 값 | 동작 | 일반·오픈·팀채팅 | 채널채팅 |
|---|---|:-:|:-:|
| `message` | 사용자 발화 전송 | O | O |
| `webLink` | 웹 링크 열기 | O | O |
| `share` | 메시지 공유 | O | O |
| `phone` | 전화 걸기 (PC에서는 보이지 않으므로 모바일에서 확인 권장) | X | O |
| `operator` | 채널 1:1 채팅이나 상담톡으로 상담사 연결 | X | O |
| `invite` | 봇을 채팅방에 초대 | O | X |
| `mention` | 입력창에 봇 멘션 입력 | O | X |
| `inviteMember` | 현재 채팅방에 멤버 초대 | O | X |
| `settings` | 봇 설정 페이지 열기 | O | X |
| `guide` | 봇 도움말 페이지 열기 | O | X |

> 채팅방별 지원 범위는 이해하기 문서의 플러그인 표에서 가져왔습니다.

**webLinkUrl 쿼리 파라미터 자동 추가**: 버튼을 선택하면 `botGroupKey`, `botUserKey`가 쿼리 파라미터로 붙습니다.
- PC에서 로그인하지 않은 상태면 `botUserKey`는 전달되지 않습니다.
- 채널채팅은 제외입니다.

### 5.2 Profile

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `nickname` | String | O | 프로필 이름 |
| `imageUrl` | String | O | 프로필 이미지 URL, 180x180 권장 |

### 5.3 Link

Thumbnail이나 ListItem을 선택하면 `botGroupKey`, `botUserKey`가 쿼리 파라미터로 붙습니다. 예외는 Button의 webLinkUrl과 같습니다(PC 비로그인 시 botUserKey 없음, 채널채팅 제외).

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `mobile` | String | X | 모바일 웹 URL |
| `pc` | String | X | PC 웹 URL |
| `web` | String | X | 모든 기기 공통 웹 URL |

적용 순서는 PC가 `pc` → `web`, 모바일이 `mobile` → `web`입니다.

### 5.4 Thumbnail

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `imageUrl` | String | O | 이미지 URL. 캐러셀 안의 모든 이미지는 1:1 또는 2:1로 통일 |
| `link` | `Link` | X | 선택 시 이동할 링크 |
| `fixedRatio` | Boolean | X | `true`면 1:1 유지, `false`(기본값)면 2:1로 가운데를 잘라냄 |
| `altText` | String | X | 스크린 리더 대체 텍스트, 최대 50자 |

---

## 6. 명령어

### 6.1 명령어 전체 조회 — `GET /v1/bot/commands`

앱과 연결된 봇이 사용 중인 명령어를 모두 반환합니다.

**응답 본문**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `utterances` | `UtteranceResponse[]` | O | 명령어 목록 |

**UtteranceResponse**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `id` | String | O | 명령어 ID |
| `type` | Enum | O | `TEXT`: 텍스트 발화 |
| `value` | String | O | 명령어 이름 |
| `buttonName` | String | O | 버튼 이름 |
| `description` | String | X | 명령어 내용. 설정하지 않으면 `null` |

```bash
curl -X GET "https://kapi.kakao.com/v1/bot/commands" \
  -H "Authorization: KakaoAK ${BOT_TOKEN}"
```

```json
// HTTP/1.1 200 OK
{
  "utterances": [
    { "id": "66a1b2c3d4e5f6a7b8c9d0e1", "type": "TEXT", "value": "도움말", "buttonName": "도움말", "description": null }
  ]
}
```

### 6.2 명령어 전체 수정 — `POST /v1/bot/commands/update`

명령어를 새로 등록하거나 수정합니다. 이름 그대로 **전체 교체** 방식입니다.

> [NOTE] 요청에 없는 기존 명령어는 삭제될 것으로 보입니다(원문에 명시되어 있지 않음). 일부만 바꿀 때도 전체 목록을 보내는 편이 안전합니다.

**요청 본문**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `utterances` | `UtteranceRequest[]` | O | 명령어 목록, **최대 30개** |

**UtteranceRequest**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `buttonName` | String | O | 버튼 이름 |
| `description` | String | X | 명령어 설명. 설정하지 않으면 `null` |

**응답**: 성공하면 6.1과 같은 형식입니다.

```bash
curl -X POST "https://kapi.kakao.com/v1/bot/commands/update" \
  -H "Authorization: KakaoAK ${BOT_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{
    "utterances": [
      { "buttonName": "도움말", "description": null },
      { "buttonName": "상담원 연결", "description": "상담원과 연결합니다." }
    ]
  }'
```

```json
// HTTP/1.1 200 OK
{
  "utterances": [
    { "id": "66a1b2c3d4e5f6a7b8c9d0e1", "type": "TEXT", "value": "도움말", "buttonName": "도움말", "description": null },
    { "id": "66a1b2c3d4e5f6a7b8c9d0e2", "type": "TEXT", "value": "상담 연결", "buttonName": "상담원 연결", "description": "상담원과 연결합니다." }
  ]
}
```

> [NOTE] 원문 예제에서는 요청 `buttonName`이 "상담원 연결"인데 응답 `value`는 "상담 연결"입니다. `value`가 어떻게 정해지는지는 원문에 설명이 없으므로, 명령어를 매칭할 때는 실제 응답값을 기준으로 삼아야 합니다.

```json
// 실패 예: HTTP/1.1 400 Bad Request
{ "code": -870, "msg": "TalkBotCommonException", "extras": { "code": 10001, "message": "유효하지 않은 앱입니다." } }
```

---

## 7. 도움말

채널채팅은 도움말을 지원하지 않습니다(이해하기 문서 기준).

### 7.1 도움말 조회 — `GET /v1/bot/guide`

**응답 본문**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `contents` | String | O | 도움말 내용 |
| `createdAt` | Datetime | O | 생성 일시 (ISO 8601, `+09:00`) |
| `updatedAt` | Datetime | X | 수정 일시. 수정한 적이 없으면 `null` |

```bash
curl -X GET "https://kapi.kakao.com/v1/bot/guide" \
  -H "Authorization: KakaoAK ${BOT_TOKEN}"
```

```json
// HTTP/1.1 200 OK
{ "contents": "🤖 저와 함께 이런 것들을 할 수 있어요.", "createdAt": "2024-03-01T09:00:00+09:00", "updatedAt": null }
```

### 7.2 도움말 수정 — `POST /v1/bot/guide/update`

**요청 본문**

| 이름 | 타입 | 필수 | 설명 |
|---|---|:-:|---|
| `contents` | String | O | 수정할 도움말 내용 |

**응답**: 성공하면 7.1과 같은 형식입니다.

```bash
curl -X POST "https://kapi.kakao.com/v1/bot/guide/update" \
  -H "Authorization: KakaoAK ${BOT_TOKEN}" \
  -H "Content-Type: application/json" \
  -d '{ "contents": "안녕하세요! 저는 카카오 챗봇입니다." }'
```

```json
// HTTP/1.1 200 OK
{ "contents": "안녕하세요! 저는 카카오 챗봇입니다.", "createdAt": "2024-03-01T09:00:00+09:00", "updatedAt": "2024-03-10T15:30:00+09:00" }
```

---

## 8. 타입 정의 (TypeScript)

원문 명세를 그대로 타입으로 옮겼습니다. 코드를 생성할 때 바로 사용할 수 있습니다.

```ts
type ButtonAction =
  | "message" | "webLink" | "phone" | "share" | "operator"
  | "invite" | "mention" | "inviteMember" | "settings" | "guide";
type ButtonLayout = "vertical" | "horizontal";
type Extra = Record<string, unknown>;

interface Link { mobile?: string; pc?: string; web?: string }
interface Thumbnail { imageUrl: string; link?: Link; fixedRatio?: boolean; altText?: string /* ≤50 */ }
interface Profile { nickname: string; imageUrl: string /* 180x180 권장 */ }

interface Button {
  action: ButtonAction;
  label: string;          // ≤14자 (가로 2개면 ≤8자)
  messageText?: string;   // action=message일 때 필수
  webLinkUrl?: string;    // action=webLink일 때 필수
  phoneNumber?: string;   // action=phone일 때 필수
  extra?: Extra;
}

interface SimpleText { text: string /* ≤1000, 500자 넘으면 접힘 */ }
interface SimpleImage { imageUrl: string; altText?: string /* ≤50 */ }

interface TextCard {
  title: string;          // ≤50
  description: string;    // 단일형: title 포함 ≤400 / 캐러셀형: ≤128
  buttons: Button[];      // 가로 ≤2, 세로 ≤3
  buttonLayout?: ButtonLayout;
}

interface BasicCard {
  title: string;          // ≤50
  description: string;    // ≤230
  thumbnail: Thumbnail;
  buttons: Button[];
  buttonLayout?: ButtonLayout;
}

interface ListItem {
  title: string;
  imageUrl?: string;
  link?: Link;
  description?: string;   // header에는 적용 안 됨
  messageText?: string;
  extra?: Extra;
  action?: "message";
}
interface ListCard {
  header: ListItem;
  items: ListItem[];      // 단일형 ≤5, 캐러셀형 ≤4
  buttons: Button[];
  buttonLayout?: ButtonLayout;
}

interface Item { title: string /* ≤6 */; description: string /* ≤2줄 */ }
interface ItemCard {
  itemList: Item[];       // 단일형 ≤10, 캐러셀형 ≤5
  title: string;          // 원문 표 기준 필수
  description: string;    // 원문 표 기준 필수
  head: { title: string }; // 원문 표 기준 필수, profile과 함께 못 씀
  imageTitle?: { title: string; description?: string; imageUrl?: string };
  itemListAlignment?: "left" | "right";
  itemListSummary?: { title: string /* ≤6 */; description: string /* ≤14 */ };
  thumbnail?: Thumbnail;  // 단일형 2:1 또는 1:1, 캐러셀형 2:1
  profile?: Profile;      // head와 함께 못 씀
  buttons: Button[];
  buttonLayout?: ButtonLayout;
}

interface CommerceCard {
  price: number;
  currency: "won";
  thumbnails: [Thumbnail]; // 현재 1개만
  buttons: Button[];
  title?: string;          // ≤30
  description?: string;    // ≤40
  discount?: number;
  discountRate?: number;
  discountedPrice?: number;
  profile?: Profile;
  buttonLayout?: ButtonLayout;
}

interface CarouselHeader { title: string /* ≤2줄 */; description: string /* ≤3줄 */; thumbnail: Thumbnail }
type Carousel =                       // 채널채팅 전용, items ≤10 (listCard ≤5)
  | { type: "basicCard";    items: BasicCard[];    header: CarouselHeader }
  | { type: "commerceCard"; items: CommerceCard[]; header: CarouselHeader }
  | { type: "itemCard";     items: ItemCard[];     header: CarouselHeader }
  | { type: "listCard";     items: ListCard[] }  // header 미지원
  | { type: "textCard";     items: TextCard[] }; // header 미지원

type Component =
  | { simpleText: SimpleText } | { simpleImage: SimpleImage }
  | { textCard: TextCard } | { basicCard: BasicCard }
  | { commerceCard: CommerceCard } | { listCard: ListCard }
  | { itemCard: ItemCard } | { carousel: Carousel };

interface QuickReply { label: string; action: "message"; messageText?: string; extra?: Extra }

interface SkillResponse {
  version: "2.0";
  template: { outputs: Component[] /* 1~3개 */; quickReplies?: QuickReply[] /* ≤10 */ };
  extra?: { mentions?: Record<string, { type: "botUserKey"; id: string }> /* ≤15명 */ } & Extra;
}

// 요청·응답
interface CallbackRequest { skillResponse: SkillResponse }   // + 헤더 X-Bot-Callback-Token
interface SendMessageRequest {
  botUserKey?: string;    // 채널채팅
  botGroupKey?: string;   // 일반·오픈·팀채팅 (둘 중 하나 필수)
  skillResponse: SkillResponse;
}
interface SendResult { totalCount: number; sendCount: number; errorCount: number }

interface UtteranceResponse { id: string; type: "TEXT"; value: string; buttonName: string; description: string | null }
interface CommandsResponse { utterances: UtteranceResponse[] }
interface CommandsUpdateRequest { utterances: { buttonName: string; description?: string | null }[] /* ≤30 */ }

interface GuideResponse { contents: string; createdAt: string; updatedAt: string | null }
interface GuideUpdateRequest { contents: string }

interface KakaoBotError { code: number; msg: string; extras?: { code: number; message: string } }
```

---

## 9. 구현 체크리스트

- [ ] 모든 요청에 `Authorization: KakaoAK ${BOT_TOKEN}` 헤더를 넣었는가
- [ ] 콜백 API에 `X-Bot-Callback-Token`을 넣었는가 (이벤트 수신 후 **5분 안에** 호출)
- [ ] `send_message`에 `botUserKey`(채널채팅)나 `botGroupKey`(일반·오픈·팀채팅) 중 하나를 넣었는가
- [ ] `version`이 `"2.0"`인가
- [ ] `outputs`가 1~3개, `quickReplies`가 10개 이하인가
- [ ] Button의 action별 필수 필드를 넣었는가 (`message`→messageText, `webLink`→webLinkUrl, `phone`→phoneNumber)
- [ ] 버튼 label 길이(14자, 가로 2개면 8자)와 버튼 개수(가로 2, 세로 3)를 지켰는가
- [ ] Carousel·phone·operator·quickReplies는 채널채팅에서만, 멘션·도움말·invite 계열 버튼은 채널채팅 외 방에서만 쓰는가
- [ ] 멘션은 SimpleText에만, 한 응답에 15명 이하인가
- [ ] 응답의 `errorCount`를 확인하는가
- [ ] 쿼터를 지키는가: `send_message`는 **일 1,000건**, 명령어·도움말 API는 초당 20건
- [ ] 광고성 메시지를 보내지 않는가 (정책 위반 시 이용 제한)
