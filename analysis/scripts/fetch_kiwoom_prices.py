"""Fetch adjusted daily candles from Kiwoom and merge them into analysis/data/raw/prices.csv."""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUTPUT_PATH = ROOT / "analysis" / "data" / "raw" / "prices.csv"
API_PATH = "/api/dostk/chart"
TOKEN_PATH = "/oauth2/token"
API_ID = "ka10081"
MAX_PAGES = 10
REQUEST_DELAY_SECONDS = 0.25
RATE_LIMIT_RETRY_SECONDS = (2.0, 5.0, 12.0)

SAMPLE_TICKERS = {
    "005930": "삼성전자",
    "000660": "SK하이닉스",
    "068270": "셀트리온",
    "207940": "삼성바이오로직스",
    "069500": "KODEX 200",
}


def get_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="키움 REST API에서 수정주가 일봉을 받아 CSV로 저장합니다.")
    parser.add_argument("--start-date", default="2021-01-01", help="포함할 시작일 (YYYY-MM-DD)")
    parser.add_argument("--end-date", default=date.today().isoformat(), help="포함할 종료일 (YYYY-MM-DD)")
    parser.add_argument(
        "--tickers",
        default=",".join(SAMPLE_TICKERS),
        help="쉼표로 구분한 종목 코드. 기본값은 대표 주식·ETF 5개",
    )
    parser.add_argument("--output", default=str(OUTPUT_PATH), help="저장할 CSV 경로")
    return parser.parse_args()


def validate_date(value: str, label: str) -> str:
    try:
        return date.fromisoformat(value).strftime("%Y%m%d")
    except ValueError as exc:
        raise ValueError(f"{label}은 YYYY-MM-DD 형식이어야 합니다: {value}") from exc


def load_credentials() -> tuple[str, str, str]:
    env_file = ROOT / ".env"
    if env_file.exists():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            os.environ.setdefault(key.strip(), value)
    mode = os.getenv("KIWOOM_MODE", "mock").strip().lower()
    app_key = os.getenv("KIWOOM_APP_KEY", "").strip()
    secret_key = os.getenv("KIWOOM_SECRET_KEY", "").strip()
    if mode not in {"mock", "live"}:
        raise ValueError("KIWOOM_MODE는 mock 또는 live여야 합니다.")
    if not app_key or not secret_key:
        raise ValueError("루트 .env에 KIWOOM_APP_KEY와 KIWOOM_SECRET_KEY를 설정하세요.")
    base_url = "https://mockapi.kiwoom.com" if mode == "mock" else "https://api.kiwoom.com"
    return base_url, app_key, secret_key


def post_with_rate_limit_retry(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str],
    json: dict[str, str],
) -> httpx.Response:
    for retry_index in range(len(RATE_LIMIT_RETRY_SECONDS) + 1):
        response = client.post(url, headers=headers, json=json)
        if response.status_code != 429 or retry_index == len(RATE_LIMIT_RETRY_SECONDS):
            response.raise_for_status()
            return response

        retry_after = response.headers.get("Retry-After")
        try:
            delay = float(retry_after) if retry_after else RATE_LIMIT_RETRY_SECONDS[retry_index]
        except ValueError:
            delay = RATE_LIMIT_RETRY_SECONDS[retry_index]
        delay = min(max(delay, 1.0), 30.0)
        print(f"키움 요청 제한(429). {delay:g}초 후 재시도합니다.", file=sys.stderr)
        time.sleep(delay)

    raise RuntimeError("키움 API 요청 재시도 한도를 초과했습니다.")


def issue_token(client: httpx.Client, base_url: str, app_key: str, secret_key: str) -> str:
    response = post_with_rate_limit_retry(
        client,
        f"{base_url}{TOKEN_PATH}",
        headers={"Content-Type": "application/json;charset=UTF-8"},
        json={"grant_type": "client_credentials", "appkey": app_key, "secretkey": secret_key},
    )
    body = response.json()
    if body.get("return_code") not in (None, 0, "0"):
        raise RuntimeError(f"키움 토큰 발급 실패 (응답 코드 {body.get('return_code')}).")
    token = body.get("token")
    if not token:
        raise RuntimeError("키움 토큰 응답에 token 필드가 없습니다.")
    return str(token)


def fetch_ticker(
    client: httpx.Client,
    base_url: str,
    token: str,
    ticker: str,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    headers = {
        "Content-Type": "application/json;charset=UTF-8",
        "authorization": f"Bearer {token}",
        "api-id": API_ID,
    }
    payload = {"stk_cd": ticker, "base_dt": end_date, "upd_stkpc_tp": "1"}
    rows: list[dict[str, Any]] = []

    for page in range(MAX_PAGES):
        response = post_with_rate_limit_retry(
            client,
            f"{base_url}{API_PATH}",
            headers=headers,
            json=payload,
        )
        body = response.json()
        code = body.get("return_code")
        if code not in (None, 0, "0"):
            message = body.get("return_msg", "응답 오류")
            raise RuntimeError(f"{ticker} 일봉 조회 실패 (응답 코드 {code}: {message}).")

        candles = body.get("stk_dt_pole_chart_qry", [])
        if not isinstance(candles, list):
            raise RuntimeError(f"{ticker} 응답의 일봉 데이터 형식이 예상과 다릅니다.")

        for candle in candles:
            day = str(candle.get("dt", ""))
            if day and start_date <= day <= end_date:
                rows.append(
                    {
                        "date": day,
                        "ticker": ticker,
                        "name": SAMPLE_TICKERS.get(ticker, ticker),
                        "close": candle.get("cur_prc"),
                        "open": candle.get("open_pric"),
                        "high": candle.get("high_pric"),
                        "low": candle.get("low_pric"),
                        "volume": candle.get("trde_qty"),
                        "market": "KRX",
                        "adjusted_price": True,
                    }
                )

        dates = [str(candle.get("dt", "")) for candle in candles if candle.get("dt")]
        oldest_on_page = min(dates) if dates else None
        if oldest_on_page and oldest_on_page <= start_date:
            break

        more = response.headers.get("cont-yn", "N").upper() == "Y"
        next_key = response.headers.get("next-key", "")
        if not more or not next_key:
            break
        if page + 1 == MAX_PAGES:
            print(f"{ticker}: 페이지 상한({MAX_PAGES})에 도달해 일부 기간만 저장했을 수 있습니다.", file=sys.stderr)
            break

        headers["cont-yn"] = "Y"
        headers["next-key"] = next_key
        time.sleep(REQUEST_DELAY_SECONDS)

    return rows


def normalize(rows: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame

    frame["date"] = pd.to_datetime(frame["date"], format="%Y%m%d", errors="coerce").dt.strftime("%Y-%m-%d")
    for column in ("close", "open", "high", "low", "volume"):
        # Kiwoom numeric fields can include a leading sign and zero padding.
        values = frame[column].astype("string").str.replace(",", "", regex=False).str.replace("+", "", regex=False)
        frame[column] = pd.to_numeric(values, errors="coerce").abs()
    return frame.dropna(subset=["date", "close"]).sort_values(["ticker", "date"])


def main() -> int:
    args = get_args()
    try:
        start_date = validate_date(args.start_date, "--start-date")
        end_date = validate_date(args.end_date, "--end-date")
        if start_date > end_date:
            raise ValueError("--start-date는 --end-date보다 늦을 수 없습니다.")
        tickers = [item.strip() for item in args.tickers.split(",") if item.strip()]
        if not tickers:
            raise ValueError("조회할 종목 코드를 하나 이상 지정하세요.")
        base_url, app_key, secret_key = load_credentials()

        output_path = Path(args.output)
        if not output_path.is_absolute():
            output_path = ROOT / output_path
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with httpx.Client(timeout=30.0) as client:
            token = issue_token(client, base_url, app_key, secret_key)
            new_rows: list[dict[str, Any]] = []
            for index, ticker in enumerate(tickers):
                ticker_rows = fetch_ticker(client, base_url, token, ticker, start_date, end_date)
                print(f"{ticker} ({SAMPLE_TICKERS.get(ticker, ticker)}): {len(ticker_rows):,}개 거래일")
                new_rows.extend(ticker_rows)
                if index + 1 < len(tickers):
                    time.sleep(REQUEST_DELAY_SECONDS)

        fetched = normalize(new_rows)
        if fetched.empty:
            raise RuntimeError("지정한 기간에 저장할 일봉 데이터가 없습니다.")

        if output_path.exists():
            existing = pd.read_csv(output_path, dtype={"ticker": str})
            combined = pd.concat([existing, fetched], ignore_index=True)
        else:
            combined = fetched
        combined = (
            combined.drop_duplicates(subset=["date", "ticker"], keep="last")
            .sort_values(["ticker", "date"])
            .reset_index(drop=True)
        )
        combined.to_csv(output_path, index=False)
        print(f"저장 완료: {output_path.relative_to(ROOT)} ({len(combined):,}행 전체)")
        return 0
    except (ValueError, RuntimeError, httpx.HTTPError) as exc:
        print(f"가져오기 실패: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
