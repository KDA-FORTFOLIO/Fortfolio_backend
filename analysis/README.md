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

게임 서버는 분석 결과를 `app/data/stress_bundle.json` 파일 하나로 읽습니다. 서버는 회귀나 충격 측정을 직접 하지 않습니다. 이 파일을 바꾸는 PR이 곧 카드·모델 검토이고, `main`에 머지되면 배포와 함께 반영됩니다. DB에 카드를 직접 넣는 경로는 없습니다.

현재 파일은 `스트레스테스트_전체정리.md`(2026-12-03)의 표를 옮긴 **초안**(`draft-2026-12-03`)입니다. 노트북 결과로 다시 내보낼 때 아래 형식을 지켜 주세요.

| 필드 | 내용 | 단위 |
|---|---|---|
| `analysis_version` | 바꿀 때마다 새 값 (공격 기록에 함께 저장됨) | 문자열 |
| `factors[]` | 요인 코드·이름·해설용 라벨 (`rate`, `nasdaq`, `usdkrw`, `oil`, `kr`) | `unit`: `pp` 또는 `log` |
| `cards[].shock` | 요인 충격. **금리는 %p 차이, 나머지는 ln(끝/시작)** (표의 % 아님) | 예: 나스닥 −31.3% → `ln(0.687)` = −0.3754 |
| `cards[].horizon_months` | 기간 T (거래일 ÷ 21 올림) | 개월 |
| `cards[].sector_effects[]` | 3층: `sector`, `log_return`(로그 수익률 보정), `narrative`(해설 추가 문장) | 로그 |
| `stocks.<종목코드>` | `name`, `sector`, `betas`(요인별), `sigma`(월 잔차 표준편차, 로그) | 금리 1%p당 / 로그 1당 |
| `stocks.<종목코드>.beta_cov` | 민감도 추정 공분산 (요인 순서대로 5×5). 있으면 시뮬레이션마다 민감도를 새로 뽑음 | |
| `residual_months` + `stocks.<종목코드>.residuals` | 월별 잔차. 모든 종목이 같은 달 목록을 공유하고 빈 값 없이 맞춰야 함. 있으면 같은 달 부트스트랩, 없으면 정규분포 σ√T로 대신함 | 로그 |
| `sector_fallbacks.<업종>` / `market_fallback` | 번들에 없는 종목용 대리 모델 (업종 → 시장 순). 없으면 그 종목 피해는 0 | |
| `params.game_noise_scale` | 게임 모드 흔들림 배율 (팀 결정 대기, 기본 1.0) | |

종목 키는 키움 계좌와 같은 6자리 종목코드입니다. 서버 계산식은 `영향률 = exp(민감도·충격 + 흔들림 + 3층) − 1`이고, 3층은 로그 공간에서 더하므로 −100% 아래로 내려가지 않습니다.

내보낸 뒤 저장소 루트에서 검사합니다. 형식 오류가 있으면 실패하고, 통과하면 카드별 점추정 영향률을 출력하니 노트북 값과 비교하세요.

```bash
.venv/bin/python -m app.stress app/data/stress_bundle.json
```

**아직 초안에 없는 것:** 월별 잔차 표(같은 달 흔들림), 민감도 공분산, 시장·업종 대리 모델, 3층 값. 특히 시장 대리 모델이 없으면 분석하지 않은 종목을 들고 있는 마을은 피해를 받지 않습니다.
