# FortFolio 프론트 연동 가이드

프론트(지금 `ux/fortfolio/` 시제품)를 백엔드에 붙일 때 읽는 문서예요. 아래 응답 예시는 2026-12-04 로컬 서버에서 실제 키움 시세로 받은 값이에요.

## 1. 정한 방향

| 항목 | 결정 |
|---|---|
| 프레임워크 | React + TypeScript로 옮겨요. 지금 화면이 기준본이에요. 새로 디자인하지 않고 HTML 구조·CSS·아이콘·동작을 그대로 가져가요. |
| 옮기는 순서 | 홈 + 자산 시트 한 세트만 먼저 옮기고, 전후 캡처를 나란히 비교해요. 건물 탭과 시트 드래그가 그대로 되면 나머지로 넓혀요. |
| 마을 | 지금처럼 `.glb` 건물을 Three.js로 띄워요. PixiJS는 성능이나 연출이 부족할 때만 건물 한 채로 비교해 봐요. |
| 계산 | 피해율·손익·마을 가치는 서버가 확정해요. 프론트는 받은 값으로 건물 상태와 애니메이션만 보여줘요. 프론트에서 다시 계산하지 마세요. |
| 첫 작업 | 지금 홈 디자인 그대로 `GET /portfolio/me` 하나 붙이기. |

**결정(2026-12-04): 앱으로 가요.** 로그인은 당분간 닉네임 + PIN 그대로예요.
- 저사양 폰에서 Three.js가 버티는지 봐야 해요. 건물은 9섹터 × 3크기 = 27개예요. `.glb`를 압축(Draco 등)하고, 2D로 대체되는 경로가 실제로 동작하는지 시험해 주세요.

## 2. 붙이는 방법

1. **`api.ts`(또는 지금은 `api.js`)를 하나 만들어요.** `fetch`와 응답 타입만 담아요. 지금 화면에 붙일 때 쓰고, React로 옮길 때 그대로 가져가요.
2. **`data.js`의 예시값을 API 응답으로 바꿔요.** 데이터를 공급하는 부분만 바꾸고 화면 코드는 건드리지 않아요.
3. **`localStorage`에는 화면 상태만 남겨요.** 보유 종목이나 돈 같은 게임 데이터는 서버에서 받아요.

```js
const API = "http://localhost:8000/api/v1"; // Render 주소로 바꿔서 배포

export async function api(path, options = {}) {
  const token = localStorage.getItem("token");
  const response = await fetch(API + path, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      ...(token && { Authorization: `Bearer ${token}` }),
      ...options.headers,
    },
  });
  if (response.status === 401) localStorage.removeItem("token"); // 입장 화면으로 보내요
  if (!response.ok) throw new Error(`${response.status} ${await response.text()}`);
  return response.json();
}

// 입장 화면: 처음 쓰는 닉네임이면 등록, 이미 있으면 PIN이 맞아야 들어가요.
export async function enter(nickname, pin) {
  const body = await api("/auth/enter", { method: "POST", body: JSON.stringify({ nickname, pin }) });
  localStorage.setItem("token", body.token);
  return body; // { nickname, token, created }
}
```

### 입장(로그인): `POST /api/v1/auth/enter`

회원가입 화면은 없어요. 닉네임과 숫자 4자리 PIN을 받는 화면 하나예요.

```json
{ "nickname": "개미왕", "pin": "1234" }
```

| 응답 | 뜻 |
|---|---|
| 200 `{ "nickname": "개미왕", "token": "...", "created": true }` | 새 닉네임을 등록했어요 (`created: false`면 기존 플레이어로 들어간 거예요) |
| 401 | 이미 있는 닉네임인데 PIN이 틀렸어요. "이미 쓰는 닉네임이거나 PIN이 틀렸어요"라고 보여주세요 |
| 429 | PIN을 5번 틀려서 15분 동안 잠겼어요 |
| 422 | 닉네임은 한글·영문·숫자·`_`로 2–16자, PIN은 숫자 4자리여야 해요 |

- 받은 `token`을 `localStorage`에 두고 모든 요청에 `Authorization: Bearer <token>`으로 붙여요.
- 다른 기기에서 같은 닉네임으로 들어가면 예전 토큰은 401이 나요. 그때 입장 화면으로 보내면 돼요.
- 앱을 열 때 `GET /api/v1/auth/me`로 토큰이 아직 유효한지 확인할 수 있어요(`{ "nickname": "개미왕" }`).
- 닉네임이 곧 플레이어 ID예요. 포트폴리오의 `owner_id`, 공격의 `defender_id`에 닉네임을 써요.

**알아둘 규칙**
- **개발용 우회:** 로컬과 Render 테스트 서버에서는 토큰 대신 `X-Debug-User-ID: dev-yourname` 헤더를 붙여도 그 사용자로 처리돼요. 입장 화면 없이 여러 사용자를 오가며 테스트할 때 써요. 실서버(`production`)에서는 거부돼요.
- **숫자는 문자열로 와요** (`"209000"`). 돈 계산 정확도 때문이에요. 화면에 보여줄 때만 `Number()`로 바꿔요.
- **`seed`는 그대로 쓰지 마세요.** JS 숫자 범위를 넘어서 값이 틀어져요. 화면에 쓸 일도 없어요.
- **CORS:** 프론트를 여는 주소(예: `http://localhost:5500`)를 백엔드 `CORS_ORIGINS`에 넣어야 브라우저가 요청을 막지 않아요. 주소를 알려주면 백엔드에서 추가할게요.
- **전체 형식:** 백엔드를 로컬에서 띄우면 `http://localhost:8000/docs`에 모든 API와 필드가 나와요. 필드명은 이걸 기준으로 해요. 나중에 여기서 TS 타입을 자동으로 뽑을 수 있어요(`openapi-typescript`).

## 3. 포트폴리오 조회 (홈·자산 시트)

`GET /api/v1/portfolio/me`. 아직 마을이 없으면 404예요(튜토리얼을 시작하면 생겨요). 건물은 매수·매도(8장)로 바뀌어요.

```json
{
  "owner_id": "local-check",
  "synced_at": "2026-12-04T00:53:36.526411Z",
  "total_value": "4100000.00000000",
  "current_total_value": "5779000.00000000",
  "holdings": [
    {
      "symbol": "005930",
      "name": "삼성전자",
      "quantity": "10.00000000",
      "price": "70000.00000000",
      "asset_group": null,
      "market_value": "700000.00000000",
      "weight": "0.1707317073170731707317073171",
      "sector_code": "50",
      "sector_name": "정보기술",
      "sector_slug": "information_technology",
      "group_code": "5030",
      "group_name": "반도체 및 디스플레이",
      "current_price": "209000",
      "current_value": "2090000.00000000",
      "price_as_of": "2026-12-04T00:53:36.891553Z"
    }
  ]
}
```

| 필드 | 뜻 | 화면에서 |
|---|---|---|
| `current_total_value` | 지금 시세로 계산한 마을 가치. **보유 종목만 합쳐요, 현금은 빠져요** | 홈의 마을 가치 |
| `current_price`, `current_value` | 실시간 현재가, 그 가격 × 수량 | 자산 시트 |
| `price`, `market_value`, `total_value` | 평균 매입가, 매입 금액, 매입 금액 합계 | 수익률 계산의 기준 |
| `weight` | 매입 금액 기준 비중(0–1) | 건물 크기 3단계 |
| `sector_code`, `sector_slug` | KRICS 대분류(9개) | 건물 종류(`.glb` 선택) |
| `group_name` | KRICS 중분류(24개) | 건물 정보 팝업 |

- **값이 `null`일 때:** 키움 시세를 못 받으면 `current_price`가 `null`이에요. 이때 `current_total_value`는 저장 가격으로 대신 계산돼요. 종목 마스터에 없는 종목은 `sector_*`가 `null`이에요. 이런 종목은 기본 건물로 보여주세요.
- **두 가지 금액:** `weight`는 매입 금액 기준이라, 실시간 금액(`current_value`)으로 계산한 비중과 다를 수 있어요.

**건물 종류: `sector_code` → 섹터**

| 코드 | slug | 섹터 | 중분류 |
|---|---|---|---|
| 10 | energy_chemicals | 에너지화학 | 에너지, 기초 화학, 유틸리티 |
| 20 | materials | 소재 | 소재 |
| 30 | industrials | 산업재 | 자본재, 배터리 및 전기 장비, 기업 서비스, 무역 및 물류 서비스, 복합 기업 |
| 40 | mobility | 모빌리티 | 자동차 및 부품, 모빌리티 서비스 |
| 50 | information_technology | 정보기술 | IT 소프트웨어, IT 하드웨어, 반도체 및 디스플레이, IT 서비스 |
| 60 | financials_real_estate | 금융 및 부동산 | 금융, 부동산 |
| 70 | consumer | 소비재 | 필수소비재, 자유소비재 |
| 80 | healthcare | 헬스케어 | 헬스케어 제품 및 서비스, 제약 및 바이오 |
| 90 | media_content | 미디어·콘텐츠 | 통신 서비스, 미디어, 콘텐츠 |

건물 파일 이름을 slug와 맞추면 편해요(예: `information_technology_large.glb`).

## 4. 모델 B 결과 (공격 연출·분석 화면)

모델 B 결과를 주는 API는 두 개예요. 화면마다 쓰는 쪽이 달라요.

| 화면 | API | 주는 값 |
|---|---|---|
| 공격 애니메이션, 승패 | `POST /api/v1/attacks` | 한 번 실행해서 확정된 결과(저장됨) |
| 내 포트폴리오 위험 분석 | `POST /api/v1/stress-tests/me` | 수천 번 돌린 분포: 나쁠 때(`p05`) / 보통(`median`) / 좋을 때(`p95`) |

카드 목록은 `GET /api/v1/cards`예요. 카드 코드는 `tightening_shock`(긴축 쇼크), `financial_crisis`(금융위기), `pandemic`(팬데믹), `war_outbreak`(전쟁 발발), `supply_oil_shock`(공급발 유가 쇼크), `won_crash`(원화 급락)예요.

### 4-1. 공격: `POST /api/v1/attacks`

요청: `{"defender_id": "상대 사용자 ID", "card_code": "tightening_shock"}`

```json
{
  "id": "32c3f70b-6ddd-4b13-849a-5eb1b44c02d4",
  "attacker_id": "local-attacker",
  "defender_id": "local-check",
  "attacked_at": "2026-12-04T00:53:42.958731Z",
  "portfolio_synced_at": "2026-12-04T00:53:36.526411Z",
  "base_value": "4100000.00000000",
  "weighted_return_pct": "-0.41017876",
  "equal_weight_return_pct": "-0.41515791",
  "won": true,
  "reward": "50000",
  "card_results": [
    {
      "card_code": "tightening_shock",
      "card_name": "긴축 쇼크",
      "play_order": 1,
      "weighted_return_pct": "-0.41017876",
      "impact_details": [
        {
          "symbol": "005930",
          "name": "삼성전자",
          "weight": 0.17073171,
          "sector": "반도체",
          "model_source": "symbol",
          "impact_pct": -0.32024672,
          "factor_contributions": { "rate": -0.0484, "nasdaq": -0.176448, "usdkrw": -0.016409, "oil": 0.004446, "kr": -0.006041 },
          "top_factor": "nasdaq",
          "reason": "삼성전자: 나스닥 하락(나스닥 민감도 0.47) 영향이 가장 컸습니다.",
          "sector_effect": null
        }
      ]
    }
  ]
}
```

- **승패와 보상:** `won`, `reward`. 이기면 공격자 현금에 `reward`가 들어가요. 지금 규칙은 임시예요: 마을 피해율(`weighted_return_pct`)이 -10% 이하면 승리, 보상 50,000원.
- **마을 전체 피해율:** `weighted_return_pct` (-0.41 = 41% 하락)
- **건물별 피해율:** `impact_details[].impact_pct`. 건물이 부서지는 정도에 써요.
- **원 단위 손익:** `base_value × weighted_return_pct`. 건물별 손익은 `보유금액 × impact_pct`예요.
- **"더보기" 해설:** `reason`, 그리고 가장 큰 원인인 `top_factor`
- **`model_source`가 `"unmodeled"`인 종목:** 아직 모델에 없는 종목이라 피해가 0이에요. 지금 모델에 있는 종목은 11개뿐이에요: 삼성전자, SK하이닉스, NAVER, 카카오, 삼성SDI, 현대차, 기아, S-Oil, 대한항공, 아모레퍼시픽, POSCO홀딩스.
- 지난 공격은 `GET /api/v1/attacks/{id}`로 다시 열어요. 방어자에게만 `holdings`가 채워져 와요.

### 4-2. 위험 분석: `POST /api/v1/stress-tests/me`

요청: `{"card_code": "tightening_shock"}`. 내 저장된 포트폴리오로 돌리고, 결과는 저장하지 않아요.

```json
{
  "card_code": "tightening_shock",
  "card_name": "긴축 쇼크",
  "analysis_version": "draft-2026-12-03",
  "simulations": 1000,
  "weighted_return": { "p05": -0.45697, "median": -0.264254, "p95": -0.00452, "mean": -0.252642 },
  "equal_weight_return": { "p05": -0.405419, "median": -0.2559, "p95": -0.080716, "mean": -0.253659 },
  "holdings": [
    {
      "symbol": "005930",
      "name": "삼성전자",
      "weight": 0.17073171,
      "sector": "반도체",
      "model_source": "symbol",
      "impact": { "p05": -0.414682, "median": -0.215328, "p95": 0.035226, "mean": -0.20588 },
      "factor_contributions": { "rate": -0.0484, "nasdaq": -0.176448, "usdkrw": -0.016409, "oil": 0.004446, "kr": -0.006041 },
      "top_factor": "nasdaq",
      "reason": "삼성전자: 나스닥 하락(나스닥 민감도 0.47) 영향이 가장 컸습니다.",
      "sector_effect": null
    }
  ]
}
```

여기 `sector`("반도체")는 모델 B가 쓰는 분류라, KRICS `sector_name`과 달라요. 건물 종류는 포트폴리오 응답의 `sector_code`로 정해요.

## 5. 시세, 종목, 차트

### 5-1. 현재가: `GET /api/v1/prices`

`GET /api/v1/prices?symbols=005930,000660` (한 번에 최대 50개). 매수 화면처럼 포트폴리오 밖 종목의 가격이 필요할 때 써요. 키움 키가 없는 서버에서는 503이에요.

```json
{
  "quotes": [
    { "symbol": "005930", "price": "209250", "change": "8250", "change_rate": "4.10", "as_of": "2026-12-04T00:44:26.866508Z", "source": "rest" }
  ],
  "missing": [],
  "realtime": false
}
```

### 5-2. 종목 검색·섹터별 목록: `GET /api/v1/stocks`

시가총액이 큰 순서로 와요. 조건은 함께 써도 돼요.
- 검색: `GET /api/v1/stocks?q=현대` (이름 일부, 또는 코드 앞자리 `q=0059`)
- 섹터별 상위 10개: `GET /api/v1/stocks?sector_code=50&limit=10`
- 2단계 업종별: `GET /api/v1/stocks?group_code=5030&limit=10` (반도체 및 디스플레이)
- `limit`는 1~100이고, 기본값은 20이에요.
- 다음 페이지: `offset`만큼 건너뛰어요. 예: `?sector_code=50&limit=10&offset=10` 은 11~20번째예요.

```json
[{ "symbol": "005930", "name": "삼성전자", "market": "KOSPI", "sector_code": "50", "sector_name": "정보기술", "group_code": "5030", "group_name": "반도체 및 디스플레이", "market_cap": 1175102000208000, "market_cap_as_of": "2026-12-04T10:02:25Z" }]
```

- `market_cap`은 원 단위 정수예요. 계산식은 상장주식수 × **전일 종가**예요. 서버가 하루 한 번 키움에서 받아 와요. 첫 갱신 전에는 `null`이고, 목록 맨 뒤에 와요.
- ETF는 아직 없어요.

### 5-3. 차트: `GET /api/v1/charts/{symbol}?interval=minute|day`

```json
{
  "symbol": "005930", "interval": "day", "as_of": "…",
  "candles": [{ "time": "2026-12-04T00:00:00+09:00", "open": "207500", "high": "210500", "low": "188400", "close": "189700", "volume": "25758006" }]
}
```

- `candles`는 오래된 것부터 와요. 가격은 수정주가예요.
- `minute`: 1분봉 약 900개(이틀 정도, 시간외 포함)이고, 서버가 30초마다 새로 받아요. `day`: 일봉 약 600개이고, 10분마다 새로 받아요.
- 실시간처럼 보이게 하려면 차트 화면에서 30초마다 다시 부르세요. 그 사이 마지막 봉은 `GET /prices`의 현재가로 움직여도 돼요.
- 502: 키움이 차트를 못 줬어요(없는 종목 등). 503: 서버에 키움 키가 없어요.

## 6. 현금: `GET /api/v1/cash/me`

```json
{
  "balance": "1200000.00000000",
  "entries": [
    { "amount": "1100000.00000000", "reason": "tutorial_sell", "ref": "TUTORIAL", "created_at": "2026-12-04T10:02:11Z" }
  ]
}
```

- `balance`가 지금 현금이에요. `entries`는 최근 50건(최신순)이에요.
- `reason`: `tutorial_grant`, `tutorial_buy`, `tutorial_reward`, `tutorial_sell`, `buy`, `sell`, `attack_reward`, `quest_reward`
- 마을 가치(`current_total_value`)에는 현금이 들어가지 않아요. 홈에서 둘을 따로 보여줘요.

## 7. 튜토리얼 (첫 방문)

순서대로 불러요. 순서가 틀리면 409예요. 지금 단계는 `GET /api/v1/tutorial`의 `step`으로 알 수 있어요. 앱을 열 때 이걸 보고 `done`이 아니면 튜토리얼로 보내요.

| `step` | 부를 API | 결과 |
|---|---|---|
| `start` | `POST /api/v1/tutorial/start` | 현금 1,000,000원 |
| `buy` | `POST /api/v1/tutorial/buy` | 굳건주식 1주(1,000,000원), 마을에 첫 건물, 현금 0 |
| `attack` | `POST /api/v1/tutorial/attack` `{"card_code": "pandemic"}` | 튜토리얼 마을(`tutorial-npc`) 공격, 무조건 승리, 현금 +100,000원 |
| `sell` | `POST /api/v1/tutorial/sell` | 굳건주식이 1,100,000원(+10%)으로 올라 있고, 팔면 현금 1,200,000원 |
| `done` | | 일반 게임 시작 |

```json
{ "step": "sell", "stock_symbol": "TUTORIAL", "stock_name": "굳건주식", "stock_price": "1100000", "cash_balance": "100000.00000000" }
```

- 공격 응답에는 위 필드에 `defender_id`, `won`, `reward`, `result`가 더 와요. `result`는 일반 공격의 `card_results[0]`과 같은 모양이라 같은 애니메이션을 쓰면 돼요.
- 굳건주식은 `GET /portfolio/me`에 건물로 나와요(`symbol: "TUTORIAL"`, 섹터 없음). 공격에 이기면 `current_price`가 1,100,000으로 바뀌어요.

## 8. 매수·매도: `POST /api/v1/orders`

```json
{ "symbol": "005930", "side": "buy", "quantity": 3 }
```

```json
{
  "order": { "id": "…", "symbol": "005930", "name": "삼성전자", "side": "buy", "quantity": "3", "price": "189700", "amount": "569100", "fee": "85", "tax": "0", "realized_pnl": null, "created_at": "…" },
  "cash_balance": "630815.00000000"
}
```

- 키움 현재가로 바로 체결돼요. 장이 닫혀 있어도 주문할 수 있고, 그때는 마지막 체결가로 체결돼요.
- 수수료와 세금은 한국 기준 그대로예요. 원 미만은 버려요.
  - 수수료: 매수와 매도 모두 0.015%(키움 비대면 온라인)
  - 증권거래세: 매도만 0.20%(2026년 기준. 코스피는 거래세 0.05%와 농특세 0.15%이고, 코스닥은 0.20%)
- 현금 변화는 매수가 `amount + fee`, 매도가 `amount − fee − tax`예요. 위 예시를 그대로 팔면 `fee` 85, `tax` 1138, `realized_pnl` −1223이에요.
- `quantity`는 1 이상의 정수예요.
- 매도하면 `realized_pnl`이 와요. 실현 손익 = (판 가격 − 평균 매입가) × 수량 − 매도 수수료 − 세금. 매수 수수료는 평균 매입가에 넣지 않아요.
- 체결되면 `GET /portfolio/me`의 건물이 바뀌어요. 여기서 `price`는 **평균 매입가**, `market_value`는 매입 금액이에요.
- 409: 현금이나 보유 수량이 모자라요. 404: 종목 마스터에 없는 종목(ETF는 아직 없어요). 503: 키움 시세를 못 받았어요.
- 주문 내역: `GET /api/v1/orders/me` (최신순 100건)
- 마을은 주문으로만 바뀌어요. 현금으로 건물(주식)을 사서 마을을 만들어요. 예전 `PUT /portfolio/me`는 없어졌어요(405).

## 9. 퀘스트

미션이 아직 정해지지 않아서 틀만 있어요. 퀘스트는 KRICS 섹터마다 하나씩 9개예요(`sector_10` … `sector_90`). 제목·미션 문구·장(`chapter`)은 `app/data/quests.json`에서 바꿔요.

- 보상은 장마다 올라가요: 1장 100,000원, 2장 200,000원, … (`chapter` × 100,000). 장 구성이 아직 없어서 지금은 모두 1장이에요.
- `GET /api/v1/quests`: `[{ "code": "sector_50", "title": "정보기술 위기 학습", "sector_code": "50", "mission": "…", "chapter": 1, "reward": "100000", "completed": false, "completed_at": null }]`
- `POST /api/v1/quests/{code}/complete`: 앱이 미션을 끝냈다고 알리면 완료 처리하고 보상을 줘요. 한 번만 돼요(두 번째는 409).

## 10. PvP

1. **상대 찾기:** `GET /api/v1/villages` → 건물이 있는 다른 마을 최대 20개(무작위): `[{ "owner_id": "개미왕", "buildings": 3 }]`
2. **상대 마을 보기:** `GET /api/v1/villages/{owner_id}` → `GET /portfolio/me`와 같은 모양이에요. 종목·섹터·실시간 가치를 보여줘요.
3. **공격:** `POST /api/v1/attacks` (4-1). `won`, `reward`가 와요.
4. **받은 공격 기록:** `GET /api/v1/attacks/received` → 최신순 50건. 하나를 열 때는 `GET /api/v1/attacks/{id}`.

```json
[{ "id": "…", "attacker_id": "개미왕", "defender_id": "나", "attacked_at": "…", "card_code": "financial_crisis", "card_name": "금융위기", "weighted_return_pct": "-0.18851023", "won": true }]
```

- 공격받아도 방어자의 보유 종목과 현금은 바뀌지 않아요(기획서에서 논의 중).
- 같은 상대를 계속 공격하는 것도 지금은 막지 않아요(쿨타임 미정).

## 11. 아직 백엔드에 없는 것

이 기능들이 필요한 화면은 지금은 예시 데이터로 두세요.
- ETF, 티어
- 진지 모드의 편집본·비교·프리셋
