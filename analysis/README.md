# 과거 주가 데이터 분석

이 폴더는 카드 효과 후보를 조사하기 위한 오프라인 분석 공간입니다. FastAPI 런타임과 분석 패키지를 분리해 관리합니다. 분석 결과를 실제 카드 효과로 사용하기 전에는 팀에서 검토하고 게임 밸런스에 맞게 확정합니다.

## 분석 환경 설치

저장소 루트에서 실행합니다.

```bash
python3 -m venv analysis/.venv
source analysis/.venv/bin/activate
python -m pip install --upgrade pip
pip install -r analysis/requirements.txt
cd analysis
jupyter lab
```

Jupyter가 열리면 `notebooks/01_explore_prices.ipynb`를 선택합니다. 저장소 루트에서 실행할 때는 `analysis/.venv/bin/jupyter lab --notebook-dir=analysis`를 사용할 수 있습니다.

## 데이터 형식

첫 노트북은 `data/raw/prices.csv`를 읽습니다. 최소 필드는 다음과 같습니다.

| 컬럼 | 설명 |
|---|---|
| `date` | 거래일 |
| `ticker` | 종목 코드 또는 식별자 |
| `close` | 종가. 가능하면 액면분할·배당 등 기업행동을 반영한 수정주가 사용 |

선택 필드로 `name`, `market`, `sector`, `volume`을 추가할 수 있습니다. 컬럼명을 키움 응답 필드와 똑같이 맞출 필요는 없습니다. 수집한 파일을 이 표준 형식으로 변환한 뒤 넣습니다.

## 폴더

- `data/raw/`: 원본 입력 데이터. Git에 저장되지 않습니다.
- `data/processed/`: 정제·분석 중간 데이터. Git에 저장되지 않습니다.
- `notebooks/`: 탐색 분석과 시각화 노트북.
- `outputs/`: 공유할 표·그림·카드 효과 후보.

현재는 데이터 제공처의 사용 조건과 키움 과거 데이터 응답 형식이 확정되지 않아, 특정 제공처에 직접 연결하거나 데이터를 자동 다운로드하지 않습니다. 분석 결과는 상관관계나 과거 동행성을 보여줄 수 있지만, 그 자체로 특정 사건이 주가 변동의 원인임을 증명하지는 않습니다.

## 키움 일봉 데이터 가져오기

루트 `.env`에 `KIWOOM_MODE=mock`, `KIWOOM_APP_KEY`, `KIWOOM_SECRET_KEY`를 설정한 뒤 저장소 루트에서 실행합니다.

```bash
analysis/.venv/bin/python analysis/scripts/fetch_kiwoom_prices.py \
  --start-date 2021-01-01
```

기본 샘플은 삼성전자, SK하이닉스, 셀트리온, 삼성바이오로직스, KODEX 200입니다. 종목을 지정하려면 `--tickers 005930,000660,069500`처럼 입력합니다. 이 스크립트는 수정주가 일봉을 요청하고 `data/raw/prices.csv`에 저장·갱신합니다. 원본 데이터는 Git에 포함되지 않습니다.

실계좌용이 아닌 모의투자 API 주소를 사용합니다. 최초에는 소수 종목만 가져와 호출·응답을 확인한 뒤 범위를 늘리세요.

## 백엔드에 결과 반영하기 (모델 B 번들)

게임 서버는 분석 결과를 `app/data/stress_bundle.json` 파일 하나로 읽습니다. 서버는 회귀나 충격 측정을 직접 하지 않습니다. 계산은 형 방식(업종 방식)입니다. 종목 피해는 카드에서 업종(KRICS 중분류 × 코스피·코스닥)이 움직인 폭 × 종목의 업종 베타입니다. 사건·업종 카드는 그 기간의 실제 업종 움직임을 재생하고(카드마다 위아래 2.5% 종목은 경계값으로 누르고, 종목이 적은 업종은 시장 평균 쪽으로 당김), 요인 카드는 요인 → 코스피·코스닥 → 업종 베타를 이어 곱합니다. 이 파일을 바꾸는 PR이 곧 카드·모델 검토이고, `main`에 머지되면 배포와 함께 반영됩니다. DB에 카드를 직접 넣는 경로는 없습니다.

현재 파일은 `scripts/build_stress_bundle.py`가 만든 `trackit-2026-11`입니다. 다시 만들 때는 요인 파일(`data/raw/factors/`: FRED `DGS10`·`NASDAQCOM`·`DEXKOUS`·`DCOILWTICO`·`VIXCLS` CSV, 야후 `KOSPI.csv`·`KOSDAQ.csv`·`SHANGHAI.csv`·`SOX.csv`)을 받아 둔 뒤 실행합니다. 카드의 이름·글·날짜는 `card_specs.json`에 사람이 쓰고(숫자 자리는 `{nasdaq}` 같은 자리표시), 충격·문구 속 숫자·희귀도·신뢰도·업종 문장은 스크립트가 데이터로 채웁니다. 업종 카드는 그 업종이 나머지 종목보다 따로 움직인 몫이 p < 0.001, 1%p 이상, 적어 둔 방향과 같을 때만 만들어지고 아니면 빌드가 멈춥니다. 기준을 못 넘은 카드는 `rejected`에 이유와 함께 남깁니다.

```bash
analysis/.venv/bin/python analysis/scripts/check_beta_chain.py \
  --daily ~/Desktop/trackit/data/daily --listing ~/Desktop/trackit/data/listing.csv   # 요인 카드 신뢰도의 근거 (먼저 실행)
analysis/.venv/bin/python analysis/scripts/fetch_kiwoom_prices.py --start-date 2015-01-01 \
  --output analysis/data/raw/etf_daily.csv --tickers 091160,091230,...   # app/data/stock_sector_overrides.csv의 ETF 전부 (없으면 빌드가 멈춤)
analysis/.venv/bin/python analysis/scripts/build_stress_bundle.py \
  --daily ~/Desktop/trackit/data/daily --listing ~/Desktop/trackit/data/listing.csv
analysis/.venv/bin/python analysis/scripts/build_stress_bundle.py ... --backtest   # 옛 5요인 모델의 이벤트 이전 15년 검증 (비교 기준)
```

섹터 ETF(`stock_sector_overrides.csv`에서 `market`이 `ETF`인 줄)는 번들 `stocks`에 `etf: true`로 들어갑니다. 업종 칸은 그 중분류의 코스피·코스닥·전체 지수 중 최근 3년 일간 수익률 상관이 가장 높은 것이고, 베타는 1.0, 흔들림은 그 지수 대비 월간 잔차입니다. 개별주처럼 일간 베타를 쓰면 대형주 묶음이라 1.1~1.45가 나오는데, 카드 46장 기간의 실제 ETF 움직임과는 1.0이 더 잘 맞았습니다(평균 오차 4.3%p 대 5.0%p, 2026-12-08). ETF는 업종 평균과 카드 숫자에는 들어가지 않습니다. 시장 ETF(중분류 `0010`, KRICS가 아닌 우리 분류)는 업종 대신 시장을 따릅니다. 카드의 `sector_moves`에 `0010|KOSPI`·`0010|KOSDAQ`(그 시장 종목 평균)가 들어가고, 둘 중 일간 상관이 높은 쪽이 그 ETF의 칸입니다.

빌드는 사건·업종 카드를 그 사건에 다시 돌려 본 결과(종목 자기 움직임 제외, 사건 전 3년 베타)를 `outputs/replay_check.csv`에 남기고 신뢰도로 씁니다. 요인 카드 3단 베타 검증은 `scripts/check_beta_chain.py`가 합니다. 옛 5요인 모델 진단은 `scripts/check_card_evidence.py`입니다. 업종 지수 재생 방식과 요인 모델 비교, VaR·ES·포트 베타 검증은 `scripts/compare_sector_replay.py`가 합니다(`--backtest` 다음에 실행). 요인 카드 후보 선별은 `scripts/screen_factors.py`가 합니다(요인 카드의 `driver`인 `SHANGHAI.csv`는 빌드에도 필요)(추가 요인 파일: FRED `DGS2`·`IRLTLT01KRM156N`·`BAA10Y`·`DEXCHUS`·`DEXJPUS`·`DTWEXBGS`·`PCOPPUSDM`, 야후 `SP500.csv`·`SOX.csv`·`SHANGHAI.csv`).

형식은 아래와 같습니다.

| 필드 | 내용 | 단위 |
|---|---|---|
| `analysis_version` | 바꿀 때마다 새 값 (공격 기록에 함께 저장됨) | 문자열 |
| `factors[]` | 카드에 보여 줄 거시 요인 (`rate`, `nasdaq`, `usdkrw`, `oil`, `kr`). 계산에는 안 씀 | `unit`: `pp` 또는 `log` |
| `cards[].shock` | 표시용 요인 움직임. **금리는 %p 차이, 나머지는 ln(끝/시작)** (표의 % 아님) | 예: 나스닥 −31.3% → `ln(0.687)` = −0.3754 |
| `cards[].sector_moves` | 업종 칸(`<중분류>\|KOSPI`, `<중분류>\|KOSDAQ`, 작은 업종은 `<중분류>\|ALL`, 모든 중분류의 `\|ALL`, 전체 `ALL`)별 움직임. 사건 카드는 실제, 요인 카드는 3단 베타 | 로그 |
| `cards[].market_moves` | `KOSPI`·`KOSDAQ`·`ALL` 종목 평균 움직임 (해설용) | 로그 |
| `cards[].horizon_months` | 기간 T (거래일 ÷ 21 올림) | 개월 |
| `cards[].kind`, `tier` | `event`·`sector`·`factor`. `tier`는 factor 카드만(`weak`·`normal`·`strong`·`extreme`) | |
| `cards[].baseline` | event·sector 카드의 실제 기간. factor 카드는 `null` | 날짜 |
| `cards[].confidence`, `confidence_note` | 마을 피해를 얼마나 비슷하게 재현하는지(high/medium/low). 사건·업종: 그 사건에 다시 돌린 10종목 마을 오차, 요인: 2016년 이후 표본 밖 전체 평균 오차가 실제 크기의 25%·50% 이내인지. `low` 카드는 빌드가 내보내지 않음 | |
| `cards[].sector_effects[]` | 업종 카드의 이야기: `sector`, `log_return`(그 업종이 따로 움직인 몫, 설명용), `narrative`(해설 추가 문장). 피해 계산에는 이미 `sector_moves`로 들어 있음 | 로그 |
| `stocks.<종목코드>` | `name`, `sector`, `cell`(업종 칸), `beta`(자기 빼고 잰 업종 지수에 대한 최근 3년 일간 베타), `sigma`(업종 대비 월 잔차 표준편차, 로그) | |
| `residual_months` + `stocks.<종목코드>.residuals` | 월별 잔차. 모든 종목이 같은 달 목록을 공유하고 빈 값 없이 맞춰야 함. 있으면 같은 달 부트스트랩, 없으면 정규분포 σ√T로 대신함 | 로그 |
| `sector_fallbacks.<중분류 코드>` / `market_fallback` | 번들에 없는 종목용 대리 모델 (업종 `\|ALL` → 시장 `ALL` 순, 베타 1). 없으면 그 종목 피해는 0 | |
| `params.game_noise_scale` | 게임 모드 흔들림 배율 (팀 결정 대기, 기본 1.0) | |

종목 키는 키움 계좌와 같은 6자리 종목코드입니다. 서버 계산식은 `영향률 = exp(업종 베타 × 업종 움직임 + 흔들림) − 1`이고, 로그 공간에서 계산하므로 −100% 아래로 내려가지 않습니다.

내보낸 뒤 저장소 루트에서 검사합니다. 형식 오류가 있으면 실패하고, 통과하면 카드별 점추정 영향률을 출력하니 노트북 값과 비교하세요.

```bash
.venv/bin/python -m app.stress app/data/stress_bundle.json
```

최근 120개월 이력이 모두 있는 종목만 잔차를 갖고, 나머지는 σ√T 정규분포를 씁니다. 급락 사건에서는 흔들림이 실제보다 좁습니다(팬데믹 때 종목 90% 범위 적중 46%, 금융위기 75%).
