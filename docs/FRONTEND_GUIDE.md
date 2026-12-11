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
| 200 `{ "nickname": "개미왕", "icon": null, "token": "...", "created": true }` | 새 닉네임을 등록했어요 (`created: false`면 기존 플레이어로 들어간 거예요) |
| 401 | 이미 있는 닉네임인데 PIN이 틀렸어요. "이미 쓰는 닉네임이거나 PIN이 틀렸어요"라고 보여주세요 |
| 429 | PIN을 5번 틀려서 15분 동안 잠겼어요 |
| 422 | 닉네임은 한글·영문·숫자·`_`로 2–16자, PIN은 숫자 4자리여야 해요 |

- 받은 `token`을 `localStorage`에 두고 모든 요청에 `Authorization: Bearer <token>`으로 붙여요.
- 다른 기기에서 같은 닉네임으로 들어가면 예전 토큰은 401이 나요. 그때 입장 화면으로 보내면 돼요.
- 앱을 열 때 `GET /api/v1/auth/me`로 토큰이 아직 유효한지 확인할 수 있어요(`{ "nickname": "개미왕", "icon": "battle" }`). `icon`은 프로필 아이콘이에요(13장).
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
| `sector_code`, `sector_slug` | KRICS 대분류(9개)와 우리가 만든 `00 시장` | 건물 종류(`.glb` 선택) |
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
| 00 | market | 시장 | 시장 지수 |

`00 시장`은 KRICS가 아니에요. 시장 ETF용으로 만들었는데 **ETF를 뺐어요(2026-12-09)**. 지금은 이 섹터에 종목이 없어서 건물과 상점 탭을 만들 필요가 없어요.

건물 파일 이름을 slug와 맞추면 편해요(예: `information_technology_large.glb`).

## 4. 모델 B 결과 (공격 연출)

모델 B 결과는 공격(`POST /api/v1/attacks`)으로만 받아요. 한 번 실행해서 확정된 결과가 저장돼요. 진지 모드(위험 분석)는 하지 않기로 해서 없앴어요(2026-12-05).

계산은 업종 방식이에요(2026-12-06부터). **건물 피해 = 그 카드에서 업종(KRICS 중분류 × 코스피·코스닥)이 움직인 폭 × 종목의 업종 베타 + 종목 고유 흔들림.**
- **흔들림은 꺼 두었어요(2026-12-08, `params.game_noise_scale` = 0).** 같은 마을에 같은 카드를 쓰면 결과가 언제나 같아요. 응답의 `noise_scale`은 0이고, `seed`는 저장되지만 결과를 바꾸지 않아요.
- 사건·업종 카드: 그 기간에 업종이 **실제로** 움직인 폭을 써요. 한두 종목만 튀었거나 그때 종목이 적었던 업종은 시장 평균 쪽으로 조금 당겨요(2026-12-08).
- 요인 카드: 요인 → 코스피·코스닥 → 업종으로 베타를 이어 곱해요.
- 업종 베타는 최근 3년 일간 수익률로 잰, 업종이 1% 움직일 때 그 종목이 움직이는 비율이에요.

카드 목록은 `GET /api/v1/cards`예요. 지금 57장이고, `kind`로 나눠요. **신뢰도가 낮은 카드는 내보내지 않아요**(2026-12-07). 그래서 요인 카드(`factor`)는 지금 없어요.

| kind | 장수 | 뜻 | 카드 코드 |
|---|---|---|---|
| `event` | 41 | 실제 있었던 기간을 그대로 재생 | `tightening_shock`, `financial_crisis`, `us_downgrade`, `taper_tantrum`, `yuan_devaluation`, `brexit_vote`, `trade_war`, `svb_collapse`, `yen_carry_unwind`, `memory_winter`, `dotcom_crash`, `card_crisis`, `china_shock_2004`, `emerging_selloff_2006`, `shanghai_crash_2007`, `euro_debt_2010`, `china_crash_2016`, `volatility_shock_2018`, `tariff_shock_2025`, `subprime_2007`, `euro_debt_2011`, `euro_debt_2012`, `trade_talks_2019`, `higher_for_longer_2023`, `japan_export_curbs`, `china_tightening_2010`, `note7_turmoil_2016`, `fed_tightening_2018`, `covid_second_wave_2020`, `retail_frenzy_2021`, `ai_bubble_fear_2025`, `mideast_missile_2006`, `bear_stearns_funds_2007`, `swine_flu_2009`, `fire_and_fury_2017`, `msci_outflow_2019`, `covid_korea_2020`, `us_election_2020`, `iran_israel_2024`, `tax_reform_2025`, `midterm_ai_rout_2026` |
| `sector` | 16 | 한 업종만 시장보다 따로 크게 움직인 사건. 그 몫은 `sector_effects`에 설명으로 와요(피해 계산에는 이미 들어 있어요) | `pf_credit_crunch`, `oil_recession_2022`, `china_commodity_crackdown_2021`, `trump_ira_2024`, `nk_summit_cancel_2018`, `us_232_autos_2018`, `apple_car_2021`, `deepseek_2025`, `memory_winter_2024`, `us_fdpr_2024`, `ex_dividend_2021`, `sillajen_trial_2019`, `hlb_trial_2019`, `samsung_bio_audit_2018`, `china_hallyu_ban_2016`, `china_game_rule_2023` |
| `factor` | 0 | 한 변수가 석 달 동안 크게 움직이는 가상 상황, 강도 4단계. 신뢰도가 낮아 지금은 내보내지 않아요 | |

**새 업종 카드 15장(2026-12-09)은 PvP 손패의 '특화 카드'예요(10번 4).** 상대 마을에서 비중이 가장 큰 업종을 노린 카드가 1장 와요. 앱은 그림이 있는 카드만 보여 줘요(`app.js`의 `filter(previewCard)`). 카드마다 `docs/attack-cards/proposals/p3d/cards-data.js`에 한 줄, `art/{code}.jpg` 그림, 연출(`attack-fx/index.js`의 `CODE_FX`)을 넣으면 서버를 고치지 않아도 바로 나와요. 피해 계산은 다른 사건 카드와 같아요(종목 베타 × 그 칸의 실제 움직임).

필드:

- `tier`: factor 카드만 있어요(`weak`/`normal`/`strong`/`extreme`). 지금 카드는 모두 `null`이에요.
- `baseline`: event·sector 카드의 실제 기간.
- `confidence`: `high` 또는 `medium`. 카드가 일어날 확률이 아니라, **이 계산이 마을 피해를 얼마나 비슷하게 재현하는지**예요. 근거 문장은 `confidence_note`에 있어요.
  - 그 사건을 다시 돌려 봐요. 종목마다 자기 움직임은 빼고, 업종의 실제 움직임과 사건 전 3년 업종 베타로 계산해서 무작위 10종목 마을의 실제 피해와 비교해요.
  - 오차가 실제 크기의 25% 이내면 `high`, 50% 이내면 `medium`이에요. 지금 `high` 22, `medium` 26장이에요.
  - 화면에 그대로 보여 주는 걸 권해요.
- `sector_impacts`: KRICS 대분류 9개 업종이 이 카드에서 **평균적으로** 얼마나 다치는지예요(2026-12-08). 가장 크게 다치는 업종이 맨 앞이에요.
  - 값은 그 업종의 지금 상장 종목마다 `업종 베타 × 그때 업종 움직임`을 피해로 바꿔 평균 낸 거예요. 흔들림이 꺼져 있어서 실제 공격도 종목마다 이 값과 같은 방식으로 계산돼요. 화면에는 "평균"이라고 써 주세요.
  - `average_impact_pct`는 비율이에요(`-0.36`은 −36%). `code`는 KRICS 대분류 코드라 `krics_sectors`와 맞아요.

```json
"sector_impacts": [
  {"code": "90", "name": "미디어·콘텐츠", "stock_count": 135, "average_impact_pct": -0.40},
  {"code": "50", "name": "정보기술", "stock_count": 573, "average_impact_pct": -0.36},
  "...",
  {"code": "10", "name": "에너지화학", "stock_count": 74, "average_impact_pct": -0.10}
]
```

### 4-1. 공격: `POST /api/v1/attacks`

요청: `{"defender_id": "상대 사용자 ID", "card_codes": ["pandemic", "trade_war", "memory_winter"]}`

- 마을을 예약했으면(10-1) 요청에 `"reservation_id": "…"`를 꼭 같이 보내요. `reservation_id` 없이 보내는 공격은 아무도 예약하지 않은 마을에만 돼요. 예약 중이면 내 예약이어도 `409`예요.
- 내 패(`GET /api/v1/hand/me`, 8장)에서 **서로 다른 3장**을 골라요. 보낸 순서대로 1·2·3번 카드예요. 3장이 아니거나 같은 카드가 있으면 `422`, 패에 없는 카드면 `409`예요.
- 공격하면 패를 다 써요. 다음 공격 전에 `GET /api/v1/hand/me`를 다시 부르면 새 8장을 줘요.

**규칙(2026-12-08).** 총자산은 `GET /tier/me`와 같아요: 현금 + 마을(실시간 가격).

| 항목 | 규칙 |
|---|---|
| 출정비 | 공격자 총자산의 0.1%. 현금이 모자라면 `409`이고 아무것도 바뀌지 않아요(패도 그대로). |
| 별 | 카드 1장마다, 그 카드로 마을이 빠진 비율(`weighted_return_pct`)이 카드의 시장수익률(`market_return_pct`, 전체 종목 평균)보다 더 크게 빠지면 별 1개. 한 판 최대 3개. |
| 공격자 수익 | 별 1개 = 공격자 총자산의 1%. 한 판 최대 3%, 하루(한국 시간 자정 기준) 최대 30%(별 30개). |
| 방어자 손해 | 별 1개 = 방어자 총자산의 1/3%. 한 판 최대 1%, 하루 최대 10%(별 30개). 현금에서 빼요. |
| 현금이 모자란 방어자 | 종목을 무작위로 골라 **모자란 만큼만** 실시간 가격에 팔아요(수수료·거래세는 일반 매도처럼 떼요). 판 건물은 "부서진 건물"로 남아요(아래). 팔 수 있는 걸 다 팔아도 모자라면 있는 만큼만 가져가요. |
| 하루 수익 30%를 다 채운 공격자 | 계속 공격할 수 있어요. 출정비를 내지 않고, 별은 보이지만 수익도 방어자 손해도 없어요(`fee`, `reward`, `loss` 모두 0). |
| 횟수·쿨타임 | 없어요. 같은 마을을 계속 공격해도 매번 보상이 나와요. |

공격자·방어자의 하루 한도는 따로 세요. 공격자가 한도 직전이면 남은 별만큼만 수익이 나고(`reward_stars`), 방어자도 남은 한도만큼만 잃어요(`loss_stars`). 출정비를 낸 공격이면 방어자 손해는 공격자 한도와 상관없이 방어자 한도로만 정해요.

```json
{
  "id": "…",
  "attacker_id": "pg-att",
  "defender_id": "pg-def",
  "base_value": "700000.00000000",
  "weighted_return_pct": "-0.71953429",
  "equal_weight_return_pct": "-0.71953429",
  "destruction_pct": "0.71953429",
  "stars": 1,
  "fee": "1000.00000000",
  "reward_stars": 1,
  "reward": "10000.00000000",
  "loss_stars": 1,
  "loss": "6193.00000000",
  "card_results": [
    { "card_code": "pandemic", "card_name": "팬데믹", "play_order": 1, "weighted_return_pct": "-0.41755176", "market_return_pct": "-0.42256015", "star": false, "impact_details": ["…"] },
    { "card_code": "trade_war", "card_name": "미중 무역전쟁", "play_order": 2, "weighted_return_pct": "-0.18093812", "market_return_pct": "-0.23456195", "star": false, "impact_details": ["…"] },
    { "card_code": "memory_winter", "card_name": "메모리 겨울", "play_order": 3, "weighted_return_pct": "-0.12104441", "market_return_pct": "-0.11348213", "star": true, "impact_details": ["…"] }
  ],
  "broken_buildings": [
    { "id": "…", "attack_id": "…", "attacker_id": "pg-att", "symbol": "005930", "name": "삼성전자", "quantity": "1.00000000", "price": "185800.00000000", "created_at": "…" }
  ],
  "holdings": []
}
```

(2026-12-08 로컬 DB에서 실제 시세로 받은 값이에요. 출정비만 0.1%로 바꾼 뒤의 값으로 고쳤어요. 방어자는 현금 0, 삼성전자 10주(185,800원)라 총자산 1,858,000원 → 손해 6,193원을 내려고 1주를 팔았어요.)

- **파괴율 연출:** 카드 3장의 피해를 **더해서**(곱하지 않아요) 누적으로 보여 줘요. 1번 카드 뒤 `-card_results[0].weighted_return_pct`, 2번 뒤 앞 두 장의 합, … 마지막이 `destruction_pct`예요. 화면에는 100%까지만 보여 주세요(`destruction_pct`는 0~1로 잘라서 와요. 마을이 오히려 오른 경우 0이에요). 중간 단계도 0~100%로 잘라 주세요.
- **결과 화면:** 카드마다 `weighted_return_pct`(마을 피해)와 `market_return_pct`(시장), `star`, 건물별 `impact_details`를 보여 줘요. 아래 필드 설명은 카드 하나(`card_results[]`) 기준이에요.
- **미리보기 카드(`POST /stress-test`)도 같은 선을 보내요(2026-12-10):** `market_return_pct`와 `star`가 공격 결과와 같은 규칙으로 와요. 첫째·둘째 카드에 코스피 변화(`context.kospi_change_pct`)를 쓰면 33장에서 2%p 넘게 달라 별이 뒤집힐 수 있으니 이 값을 쓰세요.
- **돈:** 공격자는 `fee`를 내고 `reward`를 받아요. 방어자는 `loss`를 잃어요. 현금 기록 `reason`은 `attack_fee`, `attack_reward`, `attack_loss`, `forced_sell`이에요.
- 지난 공격은 `GET /api/v1/attacks/{id}`로 다시 열어요. 방어자에게만 `holdings`가 채워져 와요.

#### 부서진 건물과 복수

- `GET /api/v1/broken-buildings/me` → 공격 때문에 팔린 내 건물 중 아직 확인하지 않은 것, 최신순: `[{ "id", "attack_id", "attacker_id", "symbol", "name", "quantity", "price", "created_at" }]`. 접속하면 불러서 그 종목 건물을 부서진 모습으로 보여 주세요. 전부 팔린 종목은 `GET /portfolio/me`에서 사라지니, 이 목록으로 자리에 부서진 건물을 그려야 해요.
- 누르면 `attacker_id`(누가 공격했는지)와 "복수하기" 버튼을 보여 줘요. 복수는 `POST /attacks`에 `defender_id: attacker_id`로 보내는 일반 공격이에요(출정비·한도 똑같아요).
- 닫거나 복수하기를 누르면 `POST /api/v1/broken-buildings/{id}/dismiss`(204)를 불러요. 그 뒤로는 목록에 안 나와요. 내 것이 아니면 `404`예요.
- 강제 매도는 `GET /orders/me`에 일반 매도처럼 나와요. 현금 기록에서는 `reason: "forced_sell"`로 구분돼요.

#### 카드 한 장(`card_results[]`)의 필드

- **카드 한 장의 마을 피해율:** `weighted_return_pct` (-0.41 = 41% 하락)
- **건물별 피해율:** `impact_details[].impact_pct`. 건물이 부서지는 정도에 써요.
- **원 단위 피해(연출용):** `base_value × weighted_return_pct`. 건물별은 `보유금액 × impact_pct`예요. 실제로 오가는 돈은 위의 `fee`·`reward`·`loss`뿐이에요.
- **"더보기" 해설:** `reason`
- **피해를 시장 → 업종 → 종목으로 나눈 값:** `factor_contributions`. 로그 값이고, 셋을 더하면 흔들림을 뺀 예상 피해예요.
  - `market`: 시장 평균이 움직인 몫
  - `sector`: 업종이 시장보다 더(덜) 움직인 몫
  - `stock`: 종목 베타가 1이 아니라서 생긴 몫
  - `top_factor`: 셋 중 가장 큰 것
  - 흔들림이 꺼져 있어서 `impact_pct`와 같아요(로그를 %로 바꾼 차이만 있어요).
- **`model_source`:** `"symbol"`은 그 종목의 과거 주가로 추정한 값이에요(코스피·코스닥 약 2,570종목). `"market"`은 이력이 없는 종목(신규 상장 등)이라 시장 평균 움직임을 쓴 값이에요. 해설에 "시장 평균으로 계산"처럼 구분해 주세요. `"unmodeled"`(피해 0)는 지금 번들에서는 나오지 않아요.
`impact_details[].sector`("반도체 및 디스플레이")는 모델 B가 쓰는 KRICS 중분류 이름이라, KRICS `sector_name`과 달라요. 건물 종류는 포트폴리오 응답의 `sector_code`로 정해요.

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
- 인기순: `GET /api/v1/stocks?sector_code=50&sort=popular`. 보유 수량에 관계없이 종목을 보유한 마을 수(`holders`)가 큰 순서예요. 동률이면 시가총액순이에요.
- 검색: `GET /api/v1/stocks?q=현대` (이름 일부, 또는 코드 앞자리 `q=0059`)
- 섹터별 상위 10개: `GET /api/v1/stocks?sector_code=50&limit=10`
- 2단계 업종별: `GET /api/v1/stocks?group_code=5030&limit=10` (반도체 및 디스플레이)
- `limit`는 1~100이고, 기본값은 20이에요.
- 다음 페이지: `offset`만큼 건너뛰어요. 예: `?sector_code=50&limit=10&offset=10` 은 11~20번째예요.

```json
[{ "symbol": "005930", "name": "삼성전자", "market": "KOSPI", "sector_code": "50", "sector_name": "정보기술", "group_code": "5030", "group_name": "반도체 및 디스플레이", "market_cap": 1175102000208000, "market_cap_as_of": "2026-12-04T10:02:25Z" }]
```

- `market_cap`은 원 단위 정수예요. 계산식은 상장주식수 × **전일 종가**예요. 서버가 하루 한 번 키움에서 받아 와요. 첫 갱신 전에는 `null`이고, 목록 맨 뒤에 와요.
- **ETF는 없어요(2026-12-09).** 목록·검색·매수 모두 코스피·코스닥 개별주만 나와요. 그전에 산 ETF는 매입 금액만큼 현금으로 돌려줬어요(`cash_ledger` 사유 `etf_refund`).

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

### 5-4. 종목 정보: `GET /api/v1/stocks/{symbol}/info`

상점이나 보유 종목에서 종목을 눌렀을 때 보여 줄 정보예요. `GET /stocks` 한 줄과 같은 칸에 아래가 더 붙어요.

```json
{
  "symbol": "440110", "name": "파두", "group_name": "반도체 및 디스플레이", "holders": 3, "…": "…",
  "unit": "백만원",
  "financials_source": "DART OpenAPI 주요계정 (사업보고서, 연간)",
  "financials": [
    { "year": 2025, "statement": "연결", "revenue": 92419, "operating_income": -65470, "pretax_income": -75672,
      "net_income": -76218, "current_assets": 96118, "assets": 122427, "current_liabilities": 90068,
      "liabilities": 102633, "capital_stock": 4949, "retained_earnings": -217132, "equity": 19794,
      "debt_ratio": 518.5, "operating_margin": -70.8, "net_margin": -82.5, "current_ratio": 106.7 }
  ],
  "indicators": { "per": null, "pbr": "81.00", "eps": "-1530", "bps": "391", "roe": "-131.1",
    "market_cap": 1584500000000, "listed_shares": 50064000, "float_rate": "82.7", "foreign_exhaustion_rate": "26.00",
    "high_250": "129400", "high_250_date": "2026-05-22", "low_250": "21200", "low_250_date": "2025-12-18", "as_of": "…" },
  "peers": [{ "symbol": "005930", "name": "삼성전자", "market_cap": 1, "latest": { "year": 2025, "…": "…" } }]
}
```

- **`financials`**: DART 사업보고서(연간) 주요 계정이에요. 오래된 해부터 와요(2014년부터). 새 사업보고서가 나오면(보통 3월) 서버가 DART에서 받아 와서 해가 늘어나요. 그래서 처음 여는 사람은 1~2초 더 기다릴 수 있어요. 금액 단위는 **백만원**이에요(억원은 ÷100). 연결 재무제표가 있으면 연결, 없으면 별도예요(`statement`).
  - 비율은 %예요. `debt_ratio`(부채 ÷ 자본)는 자본이 0 이하면 `null`, `operating_margin`·`net_margin`은 매출이 없으면 `null`이에요.
  - DART에 사업보고서가 없는 종목은 빈 목록이에요. 분기 실적, 매출원가·판관비, 현금흐름은 아직 없어요.
- **`indicators`**: 키움 주식기본정보(ka10001) 값이에요. 서버가 종목마다 10분 동안 기억해요. 적자면 `per`가 `null`이에요. 키움이 응답하지 않거나 서버에 키가 없으면 `indicators` 전체가 `null`이고, 나머지는 그대로 와요.
- **`peers`**: 같은 KRICS 중분류에서 시가총액이 큰 5종목(자기 자신 빼고)과 각자의 최근 연도 재무예요.
- 없는 종목은 `404`예요.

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
- `reason`: `tutorial_grant`, `tutorial_buy`, `tutorial_reward`, `tutorial_sell`, `buy`, `sell`, `attack_fee`, `attack_reward`, `attack_loss`, `forced_sell`(공격 손해를 내려고 판 종목), `quest_reward`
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
- 409: 현금이나 보유 수량이 모자라요. 404: 종목 마스터에 없는 종목(ETF 포함). 503: 키움 시세를 못 받았어요.
- 주문 내역: `GET /api/v1/orders/me` (최신순 100건)
- 마을은 주문으로만 바뀌어요. 현금으로 건물(주식)을 사서 마을을 만들어요. 예전 `PUT /portfolio/me`는 없어졌어요(405).

## 9. 학습 모드 (퀘스트)

2026-12-09 요청서(모험 1~8단계)대로 바꿨어요. 단계는 15개, 코드는 `stage_1`~`stage_15`예요. `chapter`는 앱처럼 0부터예요: 0 = 1~4단계, 1 = 5~8단계, 2 = 9~15단계.

| 단계 | 마을 | 방식 |
|---|---|---|
| 1~8 | 반도체 골짜기, 화학 항구, 바퀴 언덕, 금고 광장, 약초 마을, 쇳물 마을, 한류 거리, 기계 공단 | 카드 맞히기(`quiz`), 고정 카드 4장 |
| 9~15 | 방송탑 마을, 조선소 포구, 무역 성, 쌍둥이 마을, 방패 마을, 시소 마을, 마지막 성 | 전투(`battle`), 패에서 3장 |

- 별은 없어요. 결과는 성공/실패예요.
- **보상:** **처음 성공할 때만** 1장 60,000원, 2장 100,000원, 3장 200,000원이에요(옛 별 2개분). 다시 성공하면 0원이에요. 현금 기록 `reason`은 `quest_reward`(`ref`가 단계 코드)예요.
- 예전 기록은 마을을 따라 옮겼어요: 약초 마을(옛 7) → `stage_5`, 쇳물 마을(옛 8) → `stage_6`. 네 갈래 요새·상점 거리 기록은 없앴어요. 마지막 성(`stage_15`)은 ETF 없이 앱과 같은 종목으로 돌아왔어요.

- `GET /api/v1/quests`: `[{ "code": "stage_1", "title": "반도체 골짜기", "chapter": 0, "sector_code": "50", "holdings": [{ "symbol": "005930", "name": "삼성전자", "weight": 0.5 }, …], "mode": "quiz", "cards": ["china_hallyu_ban_2016", "ex_dividend_2021", "hlb_trial_2019", "memory_winter_2024"], "reward": "60000", "cleared": false }, …]`
  - `cards`: 카드 맞히기 단계의 고정 4장이에요. 코드 순서라 정답 위치는 드러나지 않아요. 전투 단계는 `null`. 카드 그림·설명은 `GET /cards`의 같은 `code`를 쓰면 돼요.
  - 정답은 응답에 없어요. 서버가 `app/data/quests.json`에 갖고 판정해요(요청서 표와 같아요).
- **카드 맞히기(1~8단계):** `POST /api/v1/quests/{code}/play` `{"card_code": "…"}`로 한 장씩 내요.
  - 응답: `{ "card_code": "memory_winter_2024", "card_name": "모건스탠리 '겨울이 온다' 보고서", "correct": true, "impact": { "weighted_return_pct": "-0.0238", "holdings": [{ "symbol": "005930", "name": "삼성전자", "weight": 0.5, "impact_pct": -0.025 }, …] }, "reward": "60000", "quest": {…갱신된 단계}, "cash_balance": "…" }`
  - 오답이면 `correct: false`이고 서버는 아무것도 기록하지 않아요. 쓴 카드를 지우는 건 앱이 해요. 남은 카드로 다시 내면 돼요.
  - `impact`는 **그 카드가 노린 업종만 따로 움직인 몫**이에요(카드의 `sector_effects`, 시장 전체가 같이 빠진 몫은 빼요). 그래서 오답 카드는 항상 0이고, 정답 카드만 마을을 때려요. 값은 실제 데이터라 −0.4~−6% 정도예요. 앱 임시값(−28~−32%)보다 훨씬 작으니 연출 크기는 앱에서 정해 주세요.
  - 없는 단계 `404`, 전투 단계 `409`, 그 단계 4장에 없는 카드 `422`.
- **전투(9~15단계):** `POST /api/v1/quests/{code}/attack` `{"card_codes": [패에서 3장]}`. `GET /hand/me`의 패 8장에서 서로 다른 3장을 내고, 공격하면 패를 다 써요.
  - 카드 한 장이라도 마을 피해가 카드의 시장수익률보다 크면(PvP의 별 1개 조건, 4-1) **성공**이에요.
  - 응답: `{ "quest": {…}, "success": true, "reward": "200000", "weighted_return_pct": "-0.43", "destruction_pct": "0.43", "card_results": [4-1과 같은 모양 3개], "cash_balance": "…" }`.
  - 없는 단계 `404`, 카드 맞히기 단계·패에 없는 카드 `409`, 같은 카드·3장이 아님 `422`.

### 9-1. 서브 퀘스트 (2026-12-09)

1~6단계이고 단계마다 과제 5개(모험·전투·상점 2개·마을)가 있어요. 다섯 개를 다 하면 그 단계 상자를 열 수 있어요. 1단계부터 차례로 열고, **지금 단계**(아직 상자를 안 연 첫 단계)의 과제만 세요(2026-12-10). 상자는 **1주 가격이 구간 안인 종목 1주**를 무작위로 마을에 넣어요(현금은 그대로, 평단은 연 때 현재가).

| 단계 | `tier` | 1주 가격 | 모험 | 전투 | 상점 ① | 상점 ② | 마을 |
|---|---|---|---|---|---|---|---|
| 1 첫걸음 | `bronze` | 1만~3만 원 | 1-2 화학 항구 | 별 1개 받기 | 시가총액 1조 원 이상 사기 | PER 15배 이하 사기 | 서로 다른 종목 2개 |
| 2 섹터·업종 알기 | `silver` | 30,001~5만 원 | 1장 마을 모두(1~4단계) | 한 판에 별 2개 | 서로 다른 섹터 3곳 건물 | 같은 업종 시총 1위 사기 | 총자산 200만 원 이상 |
| 3 숫자 읽기 | `gold` | 50,001~8만 원 | 2-1 약초 마을 | 2번 연속 별 2개 이상 | ROE 10% 이상 사기 | 3년 연속 영업이익 흑자 사기 | 총자산 500만 원 이상 |
| 4 위험 보기 | `platinum` | 80,001~13만 원 | 2장 모두(5~8단계) | 한 판에 별 3개 | 부채비율 100% 이하 사기 | 유동비율 150% 이상 사기 | 서로 다른 종목 5개 |
| 5 값 따져 보기 | `diamond` | 130,001~22만 원 | 3-5 방패 마을 | 3번 연속 별 3개 | PBR 1배 이하 + 흑자 사기 | 매출 3년 연속 증가 사기 | 산 값보다 비싸게 팔아 수익 |
| 6 고수의 길 | `master`(영웅) | 22만 원 초과 | 15곳 모두 | 5번 연속 별 3개 | PER ≤15·ROE ≥10%·부채비율 ≤100% 모두 | 같은 업종 영업이익률 1위 사기 | 섹터 도감(9곳 모두 1종목 이상) |

- **판정**
  - **지금 단계가 열린 뒤(앞 단계 상자를 연 뒤)에 한 것만 세요.** 모험·전투·사기·팔아 수익이 그래요. 1단계는 처음부터 세요. 갖고 있는 종목·섹터와 총자산은 지금 상태로 봐요.
  - 모험: 학습 모드 단계 성공. 전에 깬 마을은 한 번 더 깨야 세요(보상은 처음 한 번만, 요청은 그대로 `POST /quests/{code}/play`·`/attack`). 새 단계표에서 약초 마을은 2-1, 방패 마을은 3-5라 마을 이름 기준으로 맞췄어요.
  - 전투: PvP 공격(`POST /attacks`)만 세요. 학습 모드 공격은 안 세요. "연속"은 내 공격 기록에서 바로 이어진 판들이에요.
  - "사기": **살 때** 판정해요. 그 순간 종목 정보 화면과 같은 값(PER·PBR·ROE는 키움, 부채비율·유동비율·영업이익·매출은 DART 최근 사업보고서)을 봐요. 이 기능 전에 산 종목은 안 세요. "매출 3년 연속 증가"는 4년 치 매출이 해마다 늘어난 거예요. "업종"은 KRICS 업종(`group_code`)이에요.
  - 마을·섹터 과제는 `GET /subquests`를 부를 때의 마을과 총자산(티어와 같은 계산)으로 판정해요.
  - **한 번 한 과제는 계속 완료예요.** 나중에 팔거나 자산이 줄어도 안 풀려요.
  - 아직 안 열린 단계의 과제는 모두 `done: false`예요. 상자를 연 단계는 모두 `done: true`예요.
- `GET /api/v1/subquests`: `[{ "stage": 1, "tier": "bronze", "min_price": "10000", "max_price": "30000", "tasks": [{ "key": "adventure", "title": "1-2 화학 항구 깨기", "done": true }, …5개], "cleared": false, "box": null }, …]`
  - `max_price`는 영웅이면 `null`(상한 없음). `key`는 `adventure`·`battle`·`shop1`·`shop2`·`village`.
  - `box`는 연 상자예요: `{ "symbol": "000660", "name": "SK하이닉스", "price": "20500", "opened_at": "…" }`. 안 열었으면 `null`.
- `POST /api/v1/subquests/{stage}/open`: 상자를 열어요. 응답은 위 한 단계 모양이에요(`box` 채워짐). 마을은 `GET /villages/me`로 다시 불러요.
  - 없는 단계 `404`, 이미 염·과제가 남음 `409`, 지금 구간 안 현재가 종목을 못 찾음 `503`(다시 시도).

## 10. PvP

화면 흐름(둘러보기): "전투"를 누르면 무작위 상대 마을 하나를 바로 보여 줘요. "다음"을 누르면 다른 마을, "공격하기"를 누르면 카드 8장 중 3장을 골라 공격해요. 닉네임 검색으로 특정 상대를 바로 열 수도 있어요.

- 앱은 1번 목록(20개)을 받아 한 곳씩 보여 주고, 다 보면 1번을 다시 불러요(직전 마을은 빼고).

1. **상대 목록:** `GET /api/v1/villages` → 건물이 있는 다른 마을 최대 20개(무작위): `[{ "owner_id": "개미왕", "buildings": 3 }]`. 새로고침하면 다른 20명이 나와요.
2. **닉네임 검색:** `GET /api/v1/villages?q=개미` → 닉네임에 `q`가 들어간 마을 최대 20개예요. 정확히 같은 닉네임, 짧은 닉네임이 먼저 와요. 모양은 1번과 같아요. `q`는 1~16자이고, 빈 문자열은 `422`라서 검색어가 비면 1번을 부르세요. 건물이 없는 플레이어와 나 자신은 나오지 않아요.
3. **상대 마을 보기:** `GET /api/v1/villages/{owner_id}` → `GET /portfolio/me`와 같은 모양이에요. 종목·섹터·실시간 가치를 보여줘요.
4. **카드 패:** `GET /api/v1/hand/me?target={owner_id}` → 그 마을 기준으로 나눠 준 카드 8장이에요(2026-12-10). 모양은 `GET /cards`의 카드와 같아요. 같은 상대로 다시 부르면 공격하기 전까지 같은 8장이에요(다시 뽑기 없음). 다른 상대나 `target` 없이 부르면 새로 나눠요. 이 패로는 그 마을만 공격할 수 있어요(다른 마을이면 `409`). 내 마을이면 `422`, 마을이 없으면 `404`예요.
   - 8장 구성(이기는 쪽 3 · 지는 쪽 3 · 중간 2): **특화 1장**(마을에서 평가액 비중이 가장 큰 업종(KRICS 24개 업종)을 노린 업종 카드 중 그 마을에서 별이 나는 카드에서 무작위, 없으면 아래 46장 중 1위) + **상위 10장 중 2장**(업종 카드 15장을 뺀 46장을 '마을 하락 − 카드의 시장 평균'으로 줄 세운 상위 10장. 1장은 별이 나는 카드, 1장은 무작위) + **하위 10장 중 3장**(2장은 별이 안 나는 카드, 1장은 무작위) + **중간 2장**(나머지에서 무작위). 상위 10장에 별 나는 카드가 없거나 하위 10장에 별 안 나는 카드가 2장보다 적으면 그 안의 가장 센(약한) 카드로 채워요. 순서는 섞여 있어요. 규칙은 `app/services/raid_hand.py`.
   - 퀘스트·튜토리얼은 지금처럼 `target` 없이 불러요(무작위 8장).
5. **공격:** `POST /api/v1/attacks` (4-1). 패에서 3장을 내요. 별·출정비·수익·손해가 와요.
6. **받은 공격 기록:** `GET /api/v1/attacks/received` → 최신순 50건. 하나를 열 때는 `GET /api/v1/attacks/{id}`.

```json
[{ "id": "…", "attacker_id": "개미왕", "attacker_icon": "battle", "defender_id": "나", "attacked_at": "…", "card_codes": ["financial_crisis", "brexit_vote", "trade_war"], "card_names": ["금융위기", "브렉시트", "미중 무역전쟁"], "weighted_return_pct": "-0.61", "destruction_pct": "0.61", "stars": 2, "loss": "12000.00000000" }]
```

- 공격받으면 별만큼 현금을 잃고, 현금이 모자라면 종목이 팔려 부서진 건물이 생겨요(4-1).
- 같은 상대를 횟수 제한 없이 계속 공격할 수 있어요. 출정비와 하루 한도만 있어요.

### 10-1. 공격 중 마을 예약

한 마을을 두 사람이 동시에 공격하지 않게, 카드를 고르는 동안 마을을 잡아 둬요.

| 요청 | 응답 |
|---|---|
| `POST /api/v1/villages/{owner_id}/raid-reservation` | `201` `{ "reservation_id": "…" }`. 다른 사람이 잡고 있으면 `409`, 내 마을이면 `422`, 건물이 없으면 `404` |
| `DELETE /api/v1/villages/{owner_id}/raid-reservation/{reservation_id}` | 항상 `204`. 내 것이고 토큰이 같을 때만 풀려요(여러 번 불러도 돼요) |

- 예약은 **5분** 뒤 저절로 풀려요. 연장 API는 없어요.
- 한 사람은 한 곳만 잡아요. 다시 예약하면(같은 마을도) 새 토큰이 나오고 이전 토큰은 못 써요. 5분도 새로 시작해요.
- 남이 예약한 마을은 `GET /villages`(검색 포함)에 나오지 않아요. 공격이나 거래가 마을 데이터를 갱신하는 동안에도 목록에서 빠져요. 마을 보기(`GET /villages/{owner_id}`)는 그대로 돼요.
- 공격이 성공하면 예약이 풀려요. 실패하면(출정비 부족 등) 남아 있어요.
- 예약하고 보낸 공격이 처리되는 동안 해제(`DELETE`)나 다른 마을 예약(`POST`)을 보내면 공격이 끝난 뒤에 처리돼요(응답이 그만큼 늦어요). 그래서 해제나 이동 때문에 처리 중인 마을이 목록에 다시 나오지는 않아요.
- 예약 관련 `409`의 `detail`은 두 가지예요: `Target village is busy`(다른 사람이 잡고 있거나, 내 예약이 있는데 `reservation_id` 없이 공격했어요), `Raid reservation expired`(보낸 토큰이 만료·해제·교체됐어요).

## 11. 티어: `GET /api/v1/tier/me`

```json
{ "cash": "1200000.00000000", "village_value": "0", "total_assets": "1200000.00000000", "tier": "bronze", "next_tier": "silver", "next_tier_at": "10000000",
  "ladder": [{ "tier": "bronze", "floor": "0" }, { "tier": "silver", "floor": "10000000" }, { "tier": "gold", "floor": "30000000" }, { "tier": "platinum", "floor": "100000000" }, { "tier": "diamond", "floor": "1000000000" }, { "tier": "master", "floor": null }] }
```

- 총자산(`total_assets`) = 현금 + 마을 가치(실시간 시세)예요.
- `tier`: `bronze`, `silver`, `gold`, `platinum`, `diamond`, `master` 중 하나예요. `master`가 앱의 **영웅**이에요.
- **영웅(2026-12-09):** **서버 전체 총자산 TOP 10이면서 다이아 기준 금액(10억) 이상**인 플레이어예요. TOP 10 안이어도 다이아 금액이 안 되면 영웅이 아니에요. 그래서 영웅은 10명보다 적을 수 있고, 0명일 수도 있어요. 10등 밖으로 밀리거나 금액이 다이아 아래로 내려가면 금액 구간 티어로 돌아가요.
  - 영웅이면 `next_tier`, `next_tier_at`이 `null`이에요. 다이아몬드면 `next_tier: "master"`, `next_tier_at: null`(금액만이 아니라 TOP 10 자리도 필요해서)이에요.
  - `ladder`의 `master` 구간도 `floor: null`이에요. 카드에는 "TOP 10"이라고 보여 주세요.
- 다른 구간(2026-12-11 결정): 실버 1천만, 골드 3천만, 플래티넘 1억, 다이아 10억. 한국예탁결제원의 개인투자자 상장주식 보유액 구간과 같은 금액이에요(근거는 `BACKEND_ROADMAP.md` 8번).

### 11-2. 티어 보상 상자 (2026-12-10)

서브 퀘스트 상자와 똑같이 **구간 안 종목 1주를 바로 마을에 넣어요**(평단은 연 때 현재가). 티어 순서(0 브론즈 … 5 영웅)의 구간은 9-1의 같은 단계 상자 구간이에요.

- 첫 달성 상자 `f0`~`f5`: 가장 높았던 티어(`best_tier`)까지, 건너뛴 티어도 하나씩. 티어마다 한 번.
- 월간 상자 `m`: 한국 시간으로 달마다 한 번, **지금 티어** 구간.
- `GET /api/v1/tier/boxes`: 연 상자 목록, 최근 것부터 `[{ "box": "f1", "rank": 1, "symbol": "035720", "name": "카카오", "price": "45000", "opened_at": "…" }, { "box": "m2026-12", … }]`. 월간 상자는 `m` + 그달(`YYYY-MM`)로 저장돼요.
- `POST /api/v1/tier/boxes/{box}/open`: `box`는 `f0`~`f5` 또는 `m`. 응답은 위 한 줄 모양이에요.
  - 없는 상자 `404`, 이미 염·아직 안 오른 티어 `409`, 구간 안 현재가 종목을 못 찾음 `503`(다시 시도).

### 11-1. 영웅 TOP 10: `GET /api/v1/tier/top`

```json
[{ "rank": 1, "nickname": "마스터2" }, { "rank": 2, "nickname": "마스터1" }, "…"]
```

- 서버 전체 플레이어(`players`에 있는 닉네임)를 총자산으로 줄 세운 상위 10명 중 **다이아 기준 금액(10억) 이상인 사람만** 와요. 순위와 닉네임만 와요(금액은 보내지 않아요). 총자산이 같으면 닉네임 순이에요.
- 그래서 **10명보다 적게, 또는 빈 배열 `[]`로** 올 수 있어요. 빈 배열이면 "아직 영웅이 없어요"처럼 보여 주세요. 시세는 1분 캐시라 순위가 1분 안에서는 조금 늦을 수 있어요.
- 티어 화면의 "영웅 TOP 10" 칸("순위는 아직 서버에서 집계하지 않아요" 자리)에 이 목록을 넣으면 돼요.
- 테스트용 더미 30명도 순위에 들어가요(2026-12-08 결정). 지금은 TOP 10이 대부분 더미예요.

## 12. 푸시 알림 (공격받았을 때)

누가 내 마을을 공격하면(`POST /attacks`) 서버가 웹 푸시를 보내요. 받는 곳은 그 닉네임으로 **지금 로그인해 있는 기기 하나**예요.

| 요청 | 응답 | 언제 |
|---|---|---|
| `GET /api/v1/push/key` | `{ "public_key": "B…" }` | 구독하기 직전. 로그인 없이 돼요. 서버에 키가 없으면 `503`(로컬 서버는 보통 없어요) |
| `PUT /api/v1/push/subscription` | `{ "subscribed": true }` | 알림을 켤 때, 그리고 권한이 이미 있으면 **로그인 직후와 앱을 열 때마다**. 여러 번 불러도 돼요 |
| `DELETE /api/v1/push/subscription` | `{ "subscribed": false }` | 로그아웃할 때 **토큰을 지우기 전에** |

- `PUT`의 body는 브라우저가 준 구독 그대로예요: `JSON.stringify(subscription)` → `{ "endpoint": "https://…", "keys": { "p256dh": "…", "auth": "…" } }`. `endpoint`가 크롬·사파리·파이어폭스·엣지의 푸시 서비스 주소가 아니면 `422`예요.
- 한 기기는 한 닉네임에게만 알려요. 같은 폰에서 다른 닉네임으로 들어가 `PUT`하면 앞 닉네임의 알림은 그 폰으로 가지 않아요.
- 다른 기기에서 입장하면(`POST /auth/enter`) 서버가 이전 기기의 구독을 지워요. 그래서 입장한 뒤에는 `PUT`을 다시 불러야 해요.
- 알림에 담기는 JSON: `{ "title": "마을이 공격받았어요", "body": "개미왕님이 금융위기 카드로 공격했어요", "attack_id": "…" }`. `attack_id`로 `GET /attacks/{id}`를 열 수 있어요.
- 아이폰은 홈 화면에 추가한 앱에서만 받아요(iOS 16.4 이상). 권한 요청은 버튼을 누른 순간에 해야 해요. 폰이 꺼져 있으면 하루 안에 켜질 때 도착해요.

`public/sw.js` (알림을 띄우는 서비스 워커):

```js
self.addEventListener("push", (event) => {
  const data = event.data.json();
  event.waitUntil(self.registration.showNotification(data.title, { body: data.body, icon: "icon-192.png", data }));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(clients.openWindow(self.registration.scope));
});
```

앱 쪽:

```js
// "알림 켜기" 버튼에서 불러요. Notification.permission이 이미 "granted"면 앱을 열 때도 불러서 서버와 맞춰요.
export async function enablePush() {
  if (!("PushManager" in window) || (await Notification.requestPermission()) !== "granted") return false;
  const registration = await navigator.serviceWorker.register(import.meta.env.BASE_URL + "sw.js");
  await navigator.serviceWorker.ready;
  const { public_key } = await api("/push/key");
  const subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: public_key });
  await api("/push/subscription", { method: "PUT", body: JSON.stringify(subscription) });
  return true;
}

// 로그아웃: 실패해도 로그아웃은 계속해요.
await api("/push/subscription", { method: "DELETE" }).catch(() => {});
localStorage.removeItem("token");
```

## 13. 프로필 아이콘과 친구 (2026-12-08)

**프로필 아이콘**
- `PUT /api/v1/profile/me` `{"icon": "battle"}` → `{ "nickname": "개미왕", "icon": "battle" }`. 서버에 저장돼서 다른 기기에서도 같아요.
- `GET /api/v1/tier/me`의 `best_tier`는 서버가 확인한 최고 티어예요. 현재 티어가 내려가도 최고 기록은 유지돼요. 서버는 현재 티어를 조회할 때 기록을 갱신해요.
- 프로필에서 `tier_bronze`, `tier_silver`, `tier_gold`, `tier_platinum`, `tier_diamond`, `tier_master` 문장을 선택할 수 있어요. 최고 기록보다 높은 문장을 저장하면 `403`이 와요.
- `icon`은 앱의 아이콘 키(`BADGES` 키, 키우마 자세 `hello`·`point`…)예요. 서버는 목록을 모르고 영문 소문자·숫자·`_`·`-` 1~32자만 확인해요(아니면 `422`). 모르는 키가 오면 앱이 기본 그림으로 보여 주세요.
- 고르기 전에는 `null`이에요. `GET /auth/me`, `POST /auth/enter`, 친구 목록, 받은 공격(`attacker_icon`)에 같이 와요.
- 마을 이름은 지금처럼 앱(`localStorage`)에만 있어요. 서버에 저장하지 않아요.

**친구**
- `GET /api/v1/friends` → `{ "friends": [...], "incoming": [...], "outgoing": [...] }`. 줄마다 `{ "nickname", "icon", "buildings" }`이고 닉네임 순이에요. `incoming`은 내가 받은 요청, `outgoing`은 내가 보낸 요청이에요.
- `POST /api/v1/friends` `{"nickname": "고래"}` → `{"status": "requested"}`. 상대가 이미 나에게 요청했으면 바로 `{"status": "friends"}`예요.
  - 없는 닉네임 `404`, 나 자신이거나 닉네임 형식이 틀리면 `422`, 이미 친구이거나 이미 보냈으면 `409`.
- `POST /api/v1/friends/{닉네임}/accept` → `{"status": "friends"}`. 그 사람이 보낸 요청이 없으면 `404`.
- `DELETE /api/v1/friends/{닉네임}` → `{"status": "removed"}`. 친구 삭제, 받은 요청 거절, 보낸 요청 취소 모두 이거예요. 양쪽 목록에서 다 없어져요. 없으면 `404`.
  - `?pending=true`를 붙이면 요청만 지워요. 그 사이 친구가 됐으면 지우지 않고 `409`예요.
- 친구는 바로가기 목록이에요. 친구가 아니어도 마을 구경(`GET /villages/{id}`)과 공격은 그대로 돼요.
- **친구 알림(12장과 같은 구독):** 요청을 받으면 `{"title": "친구 요청이 왔어요", "body": "개미왕님이 친구를 신청했어요", "friend": "개미왕"}`, 내 요청이 수락되면 `{"title": "친구 요청을 수락했어요", "body": "고래님과 친구가 됐어요", "friend": "고래"}`이 가요. 서로 요청해서 바로 친구가 된 경우에는 먼저 요청한 사람이 수락 알림을 받아요. `friend` 키가 있으면 친구 화면(요청함)을 열어 주세요.

### 13-1. 1대1 대전 (2026-12-09, 번갈아 공격 2026-12-10)

아무에게나 대전을 요청할 수 있어요(친구가 아니어도 돼요). **요청한 사람이 선공**이에요. 각자 카드 8장을 받아 3장을 내는데, **한 장씩 번갈아** 상대 마을을 공격해요: 선공 → 후공 → 선공 → 후공 → 선공 → 후공(2026-12-10, 전에는 3장을 한꺼번에 냈어요). 별은 PvP와 같은 규칙이고(카드가 시장보다 마을을 더 때리면 1개), **별이 많은 쪽이 이겨요.** 같으면 무승부라서 둘 다 "재경기"를 고르면 같은 순서로 새 카드 8장(상대 마을 기준)을 받아 다시 해요. 한 명이라도 "안 해요"면 무승부로 끝나요.
- **돈은 PvP와 똑같아요.** 카드 한 장이 공격 하나예요. 출정비(총자산 0.1%)는 판마다 **내 첫 공격에서 한 번만**(시간 초과한 차례 다음이어도) 내서 3장짜리 PvP 공격 한 번과 같아요. 별 1개마다 공격자 +1%, 방어자 −1/3%, 하루 한도도 같이 세요(4-1). 현금이 모자라 팔린 건물은 PvP처럼 `broken_buildings`에 남아요. 대전 공격은 받은 공격 목록(`/attacks/received`)과 공격 알림에는 나오지 않아요(대전 화면에서 보여요).
- **대전 요청 알림:** 요청을 받으면 상대 기기로 푸시가 가요(12장과 같은 구독). 내용은 `{"title": "대전 요청이 왔어요", "body": "개미왕님이 1대1 대전을 신청했어요", "duel_id": "…"}`예요. 누르면 요청함이나 그 대전을 열어 주세요(공격 알림은 `attack_id`, 대전 요청은 `duel_id`로 구분).
- **차례마다 1분이에요(2026-12-10).** 1분 안에 카드를 내지 않으면 그 차례는 **별 0개로 넘어가요**: 공격 없이 내 차례 3번 중 한 번을 쓴 셈이고, 카드는 그대로 남아요. 대전 웹소켓(아래)이 열려 있으면 1분이 지나는 순간 서버가 차례를 넘기고 알려 줘요. 아무도 연결해 있지 않으면 다음 `GET /duels/{id}`나 행동 때 넘겨요. 서버는 표시한 마감보다 3초 더 받아 줘요. 진행 중에는 각자 포기(`/forfeit`)할 수 있고, 포기하면 상대가 이겨요.
- **실시간: 대전 웹소켓(2026-12-10).** 대전 화면에 있는 동안 웹소켓을 하나 열어 두세요. 서버는 대전이 바뀔 때마다 `{"type": "changed"}` 한 줄만 보내요. 받으면 `GET /duels/{id}`를 불러 화면을 바꾸면 돼요(데이터는 지금처럼 `GET`으로 받아요). 상대 차례가 끝나면 `attacks`에 한 장짜리 공격이 하나 늘어요: 그 공격을 내 마을에 연출하고, `turn`이 나로 바뀌면 마을을 전환해요.
  1. `new WebSocket("wss://<서버>/api/v1/duels/{id}/ws")`로 열고, `onopen`에서 **첫 메시지로** `JSON.stringify({"token": "<POST /auth/enter 토큰>"})`를 보내요. 토큰은 주소에 넣지 마세요(서버 로그에 남아요). 개발 서버에서는 `{"debug_user": "닉네임"}`도 돼요. 10초 안에 안 보내면 닫혀요.
  2. 연결되면 서버가 곧바로 `changed`를 한 번 보내요. 그때 `GET`해서 처음 화면을 그리면, 연결 전에 바뀐 것도 놓치지 않아요.
  3. 그 뒤로 내가 카드를 냈을 때, 상대가 냈을 때, 시간 초과로 차례가 넘어갔을 때, 수락·재경기·포기·거절·취소 때마다 `changed`가 와요. 거절·취소로 대전이 없어지면 그다음 `GET`이 `404`예요.
  4. 닫힘 코드: `4401` 첫 메시지가 없거나 토큰이 틀림, `4404` 내 대전이 아니거나 없는 대전. 그 밖의 이유로 끊기면(네트워크, 서버 재시작, 앱이 백그라운드에 갔다 옴) 몇 초 뒤 다시 연결하세요. 다시 연결하면 2번처럼 `changed`가 와서 놓친 걸 따라잡아요.
  5. 앱이 보내는 메시지는 첫 메시지 말고는 읽지 않아요. 연결 유지는 서버가 알아서 핑을 보내요.
  - 대전 화면을 나가면 `close()` 해 주세요. 웹소켓이 끊겨 있는 동안만 10초마다 `GET`으로 대신 확인하면 안전해요.

**요청함(친구 아이콘)**
- `GET /api/v1/duels` → 끝나지 않은 내 대전 목록(최신순). 줄마다 `{ id, challenger, challenger_icon, opponent, opponent_icon, status, round, turn, created_at }`예요.
  - `status == "pending"`이고 `opponent == 나`인 줄이 **받은 대전 요청**이에요. `GET /friends`의 `incoming`(받은 친구 요청)과 합쳐서 "친구 요청"·"대전 요청"으로 구분해 보여 주세요.
  - `status == "pending"`이고 `challenger == 나`면 내가 보낸 요청, `playing`·`tied`면 진행 중인 대전이에요.
- `POST /api/v1/duels` `{"nickname": "고래"}` → `201`, 대전 하나(아래 모양, `status: "pending"`).
  - 없는 닉네임 `404`, 상대 마을이 없으면 `404`, 나 자신 `422`, 내 마을이 없으면 `409`, 이 사람과 이미 요청했거나 대전 중이면(누가 보냈든) `409`.
- `POST /api/v1/duels/{id}/accept` → 받은 사람만. `status: "playing"`, 두 사람에게 카드 8장씩 나눠요. 전투 패처럼 각자 **상대 마을 기준으로** 짜요(이기는 쪽 3 · 지는 쪽 3 · 중간 2, 10번 4, 2026-12-10). 내가 받은 요청이 아니면 `404`.
  - 수락하면 요청한 사람(선공)에게 푸시가 가요: `{"title": "대전 요청을 수락했어요", "body": "고래님이 대전을 수락했어요. 먼저 공격하세요", "duel_id": "…"}`.
- `DELETE /api/v1/duels/{id}` → `204`. 받은 요청 거절, 보낸 요청 취소 모두 이거예요. 이미 시작했으면 `409`(포기를 쓰세요).

**대전 화면: `GET /api/v1/duels/{id}`** (두 사람만 볼 수 있어요, 아니면 `404`)
```json
{
  "id": "…", "challenger": "개미왕", "challenger_icon": "battle", "opponent": "고래", "opponent_icon": null,
  "status": "playing", "round": 1, "turn": "고래", "turn_deadline": "2026-12-10T05:01:00Z", "turn_seconds_left": 52.4, "created_at": "…",
  "challenger_stars": 2, "opponent_stars": 0,
  "winner": null, "forfeited_by": null,
  "challenger_rematch": null, "opponent_rematch": null,
  "my_cards": [ /* GET /cards 의 카드 모양, 아직 안 낸 내 카드 */ ], "my_turns_left": 3,
  "attacks": [ /* 이번 판 공격, 낸 순서대로(선공·후공 번갈아). 한 개가 카드 한 장, 4-1의 POST /attacks 응답 모양 */ ]
}
```
- `status`: `pending`(수락 전) → `playing` → `done`(끝) 또는 `tied`(무승부, 재경기 답 기다림) → 재경기면 다시 `playing`(`round` + 1).
- `turn`: 지금 공격할 사람 닉네임(`playing`일 때만, 아니면 `null`). 한 장 낼 때마다 바뀌어요. 상단 닉네임 표시는 **내 닉네임을 왼쪽**에 두고, `turn`인 쪽 테두리를 둘러 주세요.
- `turn_deadline`: 지금 차례가 끝나는 시각(UTC). 남은 시간 = 이 시각 − 지금이에요. 카드를 내거나 시간이 지나 차례가 넘어가면 새 1분으로 바뀌어요. `playing`이 아니면 `null`이에요. 판의 첫 1분은 **먼저 공격하는 사람이 대전(`GET /duels/{id}`)을 열 때** 시작해서, 그 전에는 `playing`이어도 `null`이에요(수락한 사람이 먼저 들어와 기다려도 선공의 시간이 줄지 않아요). 그때 바로 1분이 흐르지 않고, **10초 둘러보는 시간** 뒤에 1분이 시작돼요: 첫 `turn_deadline`은 선공이 연 시각 + 70초예요. 남은 시간이 60초보다 많은 동안은 타이머를 1:00에 멈춰 두고 "○○님의 마을을 공략할 전략을 세워보세요"를 보여 주면 돼요. 이 10초 동안은 카드를 보여 주지 마세요: `attack`은 `409 Still looking over the villages`예요. 목록(`GET /duels`)에도 같이 와요.
  - 차례가 넘어갔는데 `attacks`가 늘지 않았으면 시간 초과로 넘어간 거예요("시간 초과" 표시).
- `turn_seconds_left`: 응답을 만든 순간부터 `turn_deadline`까지 남은 초예요. 휴대폰 시계는 서버와 몇십 초씩 다를 수 있어서, 타이머는 이 값을 받은 시각에 더해서 세세요. `turn_deadline`이 `null`이면 같이 `null`이에요.
- **마을 두 개 보여 주기:** 공격받는 마을(`turn`이 아닌 사람)을 메인 화면에, 공격하는 사람(`turn`)의 마을을 왼쪽 아래 작은 창에 두면 돼요. 두 마을 모두 대전 시작 때 `GET /villages/{challenger}`·`GET /villages/{opponent}`로 한 번씩 받아 두고, `turn`이 바뀔 때 두 자리만 바꿔 주세요. 공격으로 건물이 팔리면(`broken_buildings`) 그 마을만 다시 받으면 돼요.
- `my_cards`: 아직 내지 않은 내 카드. 낸 카드만 빠지고(시간 초과로는 빠지지 않아요), 차례 3번을 다 쓰면(그리고 수락 전·판이 끝난 뒤에는) `[]`예요. 상대 카드는 오지 않아요.
- `my_turns_left`: 이번 판에 남은 내 차례(처음 3). 카드를 내거나 시간 초과로 넘어가면 하나 줄어요.
- `attacks`: 이번 판 공격 0~6개(시간 초과한 차례는 빠져요), 낸 순서대로예요(선공·후공 번갈아). 한 개가 카드 한 장이고 `POST /attacks` 응답과 같은 모양이에요(`card_results` 1개, `destruction_pct`, `stars`, 돈 필드 `fee`·`reward`·`loss`). **결과 팝업은 `attacker_id`로 나눠 두 사람 것(각 3개)을 넘겨 보며 보여 주면 돼요.**
- `winner`: 끝났을 때 이긴 사람. **내 닉네임이면 "승리!", 아니면 "패배!"**, `status == "done"`인데 `null`이면 무승부예요. `forfeited_by`가 있으면 그 사람이 포기한 거예요.
- `challenger_stars`·`opponent_stars`: 이번 판 각자 얻은 별(카드마다 0 또는 1, 최대 3).
- `challenger_rematch`·`opponent_rematch`: 무승부 뒤 각자의 답(`null` = 아직).

**행동** (모두 바뀐 대전 전체를 돌려줘요)
- `POST /api/v1/duels/{id}/attack` `{"card_code": "a"}` → 내 차례에 내 카드 한 장. 바로 정산되고 `turn`이 상대로 넘어가요. 후공의 셋째 장(여섯 번째 공격)이 들어가면 바로 승패(`done`) 또는 무승부(`tied`)가 정해져요.
  - 내 차례가 아니거나(1분이 지나 넘어간 경우 포함) `playing`이 아니면 `409`, 내 카드에 없는(이미 낸) 카드 `409`, 첫 장에서 출정비를 낼 현금이 없으면 `409`("Not enough game cash"), 모르는 카드 `404`. 상대가 그 사이 건물을 다 팔았으면 `404`(포기만 할 수 있어요).
  - **바뀐 점(2026-12-10):** `card_codes`(3장) 대신 `card_code`(1장)예요. `POST /duels/{id}/play`와 `played` 필드는 없어졌어요(한 장씩 정산되니 필요 없어요).
- `POST /api/v1/duels/{id}/rematch` `{"again": true}` → `tied`일 때만. 둘 다 `true`면 새 판이 시작되고, 누구든 `false`면 무승부로 끝나요.
- `POST /api/v1/duels/{id}/forfeit` → `playing`일 때만. 상대가 이겨요.

## 14. 아직 백엔드에 없는 것

이 기능들이 필요한 화면은 지금은 예시 데이터로 두세요.
- ETF(2026-12-09에 뺐어요)
