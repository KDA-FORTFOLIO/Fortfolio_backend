"""Estimate model B for every stock and export app/data/stress_bundle.json.

    analysis/.venv/bin/python analysis/scripts/build_stress_bundle.py \
        --daily ~/Desktop/trackit/data/daily --listing ~/Desktop/trackit/data/listing.csv
    analysis/.venv/bin/python analysis/scripts/build_stress_bundle.py ... --backtest

Inputs (all observed data, nothing hand-typed):
* daily/<symbol>.csv  Date,Open,High,Low,Close,Volume (adjusted closes)
* analysis/data/raw/factors/  FRED DGS10, NASDAQCOM, DEXKOUS, DCOILWTICO; KOSPI.csv
* app/data/krics_stocks.csv  KRICS industry group per symbol
* app/data/stock_sector_overrides.csv  rows with market "ETF": domestic sector ETFs and their group (our call)
* analysis/data/raw/etf_daily.csv  their closes, from fetch_kiwoom_prices.py --output (needed when there are ETF rows)

Model: the mentor's method. Sector = KRICS group x market (KOSPI / KOSDAQ; one cell across both
when a market has fewer than 5 of the group), equal weight.
  stock log move = beta_i x sector move of its cell (+ the stock's own noise in the game)
* beta_i  daily beta to its cell index without itself, last 3 years (1.0 below 120 days)
* event / sector cards replay the cell's real move in the card window (sector_moves):
          each card's top and bottom 2.5% of stock moves are pressed to the cut-off, and a
          cell's mean counts 5 extra stocks at the card's all-stock move, so a thin or
          runaway-led sector leans on the market (dot-com real estate: 2 stocks, +71% -> -36%)
* factor cards: driver move -> KOSPI / KOSDAQ (b1) -> cell (b2), monthly OLS since 2006
* noise   monthly residuals against the cell, bootstrapped by the engine
* ETF     a basket of one group: beta 1.0 to that group's index and its own (much smaller) noise;
          never part of a cell average, so it moves no card. A whole-market ETF (group 0010, ours,
          not KRICS) follows the equal-weight average of KOSPI or of KOSDAQ

Cards come from analysis/card_specs.json (people write the text and dates; every
number is computed here):
* event   a real period, replayed
* sector  an event whose sector story is checked: the build stops unless the group moved
          clearly apart from the rest (p < 0.001, at least 1%p, in the expected direction)
* factor  one variable moves by its 75th/90th/95th percentile or worst 3-month change
confidence: event/sector cards replayed on their own event without each stock's own move
(betas from the 3 years before): median miss on random 10-stock villages as a share of the
all-stock move (at least 5%). Factor cards: the same share for the all-stock average, out of
sample in analysis/outputs/beta_chain_oos.csv (run check_beta_chain.py first).
<= 25% high, <= 50% medium, else low; low cards are not published (the build prints them).
Writes analysis/outputs/replay_check.csv.

The 5-factor model (rate, nasdaq, usdkrw, oil, kr) still fills each card's factor moves for
display (shock), and --backtest re-runs its pre-event backtest as the benchmark that
compare_sector_replay.py reads.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
FACTOR_DIR = ROOT / "analysis" / "data" / "raw" / "factors"
KRICS_PATH = ROOT / "app" / "data" / "krics_stocks.csv"
OVERRIDES_PATH = ROOT / "app" / "data" / "stock_sector_overrides.csv"
ETF_PRICES_PATH = ROOT / "analysis" / "data" / "raw" / "etf_daily.csv"
BUNDLE_PATH = ROOT / "app" / "data" / "stress_bundle.json"
OUTPUTS = ROOT / "analysis" / "outputs"

MACRO = ["rate", "nasdaq", "usdkrw", "oil"]
FACTORS = MACRO + ["kr"]
FRED = {"rate": "DGS10", "nasdaq": "NASDAQCOM", "usdkrw": "DEXKOUS", "oil": "DCOILWTICO", "vix": "VIXCLS"}
# Labels the card text uses before each number; the build rewrites those numbers.
TEXT_LABELS = {"rate": "금리", "nasdaq": "나스닥", "usdkrw": "원/달러", "oil": "유가", "kr": "한국고유", "vix": "VIX"}
SPECS_PATH = ROOT / "analysis" / "card_specs.json"
TIERS = [("weak", 75, "약함"), ("normal", 90, "보통"), ("strong", 95, "강함"), ("extreme", 100, "극단")]
FACTOR_HORIZON = 3  # months
RARITY_FROM = "2006-01-01"  # same history as the model and the factor-card tiers
FIT_START = "2006-01"  # 20 years, GFC included
RESIDUAL_MONTHS = 120  # bootstrap pool: the last 10 years, shared by every stock
MIN_MONTHS = 12
CRASH_QUANTILE = 0.10
PRE_EVENT_MONTHS = 180
TAU_FLOOR = 1e-4


# ---------- data ----------

def load_factor_levels() -> pd.DataFrame:
    """Daily levels: rate (%), nasdaq, usdkrw, oil, kospi."""
    cols = {}
    for code, sid in FRED.items():
        raw = pd.read_csv(FACTOR_DIR / f"{sid}.csv")
        cols[code] = pd.Series(pd.to_numeric(raw[sid], errors="coerce").values, index=pd.to_datetime(raw.iloc[:, 0]))
    kospi = pd.read_csv(FACTOR_DIR / "KOSPI.csv", parse_dates=["date"]).set_index("date")["kospi"]
    cols["kospi"] = kospi
    china = pd.read_csv(FACTOR_DIR / "SHANGHAI.csv", parse_dates=["date"]).set_index("date")["shanghai"]
    cols["shanghai"] = china
    levels = pd.DataFrame(cols).sort_index()
    levels.loc[levels["oil"] <= 0, "oil"] = np.nan  # WTI 2020-04-20 settled below zero
    return levels


def monthly_changes(levels: pd.DataFrame) -> pd.DataFrame:
    month_end = levels.groupby(levels.index.to_period("M")).last()
    out = pd.DataFrame(index=month_end.index)
    out["rate"] = month_end["rate"].diff()
    for code in ["nasdaq", "usdkrw", "oil", "kospi", "vix", "shanghai"]:
        out[code] = np.log(month_end[code]).diff()
    return out


def load_stocks(daily_dir: Path, symbols: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Monthly log returns and daily closes, only from days that actually traded."""
    closes = {}
    for symbol in symbols:
        path = daily_dir / f"{symbol}.csv"
        if not path.exists():
            continue
        df = pd.read_csv(path, usecols=["Date", "Close", "Volume"], parse_dates=["Date"])
        df = df[(df["Date"] >= "1995-01-01") & (df["Volume"] > 0) & (df["Close"] > 0)]
        if len(df):
            closes[symbol] = df.set_index("Date")["Close"].astype(float)
    daily = pd.DataFrame(closes).sort_index()
    # A month with no trading day stays NaN, so returns across a halt are dropped, not set to 0.
    month_end = daily.groupby(daily.index.to_period("M")).last()
    return np.log(month_end).diff(), daily


# ---------- estimation ----------

def kr_regression(fac_m: pd.DataFrame) -> tuple[pd.Series, float, np.ndarray]:
    data = fac_m[MACRO + ["kospi"]].dropna()
    X = np.column_stack([np.ones(len(data)), data[MACRO].values])
    coef, *_ = np.linalg.lstsq(X, data["kospi"].values, rcond=None)
    kr = data["kospi"] - X @ coef
    return kr, float(coef[0]), coef[1:]


def ols(y: np.ndarray, X: np.ndarray):
    A = np.column_stack([np.ones(len(y)), X])
    coef, *_ = np.linalg.lstsq(A, y, rcond=None)
    resid = y - A @ coef
    dof = len(y) - A.shape[1]
    s2 = resid @ resid / dof
    cov = s2 * np.linalg.inv(A.T @ A)
    return coef[0], coef[1:], cov[1:, 1:]


def fit_all(stock_m: pd.DataFrame, F: pd.DataFrame) -> dict[str, dict]:
    fits = {}
    for symbol in stock_m.columns:
        y = stock_m[symbol].reindex(F.index)
        ok = y.notna().values
        n = int(ok.sum())
        if n < MIN_MONTHS:
            continue
        alpha, beta, cov = ols(y.values[ok], F.values[ok])
        if not np.all(np.isfinite(beta)):
            continue
        fits[symbol] = {"n": n, "alpha": alpha, "beta": beta, "cov": cov}
    return fits


def shrink(fits: dict[str, dict], group_of: dict[str, str]) -> dict[str, dict]:
    """Per group and factor: b_post = w b + (1 - w) m, w = tau^2 / (tau^2 + se^2)."""
    priors = {}
    members: dict[str, list[str]] = {}
    for symbol in fits:
        members.setdefault(group_of.get(symbol, "market"), []).append(symbol)
    members["market"] = list(fits)
    for group, syms in members.items():
        if len(syms) < 5:
            continue
        betas = np.array([fits[s]["beta"] for s in syms])
        se2 = np.array([np.diag(fits[s]["cov"]) for s in syms])
        mean = np.median(betas, axis=0)
        tau2 = np.maximum(betas.var(axis=0) - se2.mean(axis=0), TAU_FLOOR)
        priors[group] = {"mean": mean, "tau2": tau2, "count": len(syms)}
    for symbol, fit in fits.items():
        prior = priors.get(group_of.get(symbol, "market"), priors["market"])
        se2 = np.diag(fit["cov"])
        w = prior["tau2"] / (prior["tau2"] + se2)
        fit["beta_post"] = w * fit["beta"] + (1 - w) * prior["mean"]
        D = np.diag(np.sqrt(w))
        # shortcut: posterior cov approximated as D cov D (keeps correlations); exact needs full prior cov.
        fit["cov_post"] = D @ fit["cov"] @ D
        fit["prior"] = group_of.get(symbol, "market") if group_of.get(symbol, "market") in priors else "market"
    return priors


def residuals(stock_m: pd.DataFrame, F: pd.DataFrame, fits: dict[str, dict]) -> None:
    for symbol, fit in fits.items():
        y = stock_m[symbol].reindex(F.index)
        e = y - F.values @ fit["beta_post"]
        e = e - e.mean()
        fit["resid"] = e
        fit["sigma"] = float(e.std())


def estimate(stock_m, fac_m, group_of, start, end):
    window = fac_m.loc[start:end]
    kr, a, b = kr_regression(window)
    F = window[MACRO].copy()
    F["kr"] = kr
    F = F.dropna()
    fits = fit_all(stock_m.loc[start:end], F)
    priors = shrink(fits, group_of)
    residuals(stock_m, F, fits)
    return F, fits, priors, (a, b)


# ---------- cards ----------

def level_at(series: pd.Series, day) -> float:
    s = series.loc[: pd.Timestamp(day)].dropna()
    return float(s.iloc[-1])


def card_shock(levels: pd.DataFrame, start, end, kr_coef) -> dict[str, float]:
    a, b = kr_coef
    shock = {"rate": level_at(levels["rate"], end) - level_at(levels["rate"], start)}
    for code in ["nasdaq", "usdkrw", "oil"]:
        shock[code] = math.log(level_at(levels[code], end) / level_at(levels[code], start))
    kospi = math.log(level_at(levels["kospi"], end) / level_at(levels["kospi"], start))
    months = (pd.Timestamp(end) - pd.Timestamp(start)).days / 30.44
    shock["kr"] = kospi - a * months - float(np.dot(b, [shock[c] for c in MACRO]))
    return {k: round(v, 6) for k, v in shock.items()}


def signed(value: float, digits: int) -> str:
    text = f"{abs(value):.{digits}f}"
    if float(text) == 0:
        return text  # no "−0.0"
    return ("−" if value < 0 else "+") + text


def fmt_change(code: str, value: float) -> str:
    return signed(value, 2) + "%p" if code == "rate" else signed(100 * math.expm1(value), 1) + "%"


def level_change(levels: pd.DataFrame, code: str, start, end) -> float:
    a, b = level_at(levels[code], start), level_at(levels[code], end)
    return b - a if code == "rate" else math.log(b / a)


def fill(text: str, numbers: dict[str, str]) -> str:
    for key, value in numbers.items():
        text = text.replace("{" + key + "}", value)
    return text


def rarity(series: pd.Series, days: int, move: float, diff: bool = False) -> tuple[str, float]:
    """How often the series moved at least `move` (same direction) within `days` calendar days.

    Counted as separate episodes (hits more than `days` apart) since RARITY_FROM. diff=True for
    rates (%p), otherwise log changes.
    """
    series = series.loc[RARITY_FROM:].dropna()
    lagged = series.reindex(series.index - pd.Timedelta(days=max(days, 1)), method="ffill").values
    change = series.values - lagged if diff else np.log(series.values / lagged)
    hit = np.sign(move) * change >= abs(move) - 1e-9
    dates = series.index[hit]
    episodes = 1 + int((np.diff(dates.values).astype("timedelta64[D]").astype(int) > max(days, 1)).sum()) if len(dates) else 1
    years = (series.index[-1] - series.index[0]).days / 365.25
    every = years / episodes
    text = "거의 매년" if every < 1.5 else f"약 {round(every)}년에 1번"
    return text, round(100 * float(np.nanmean(hit)), 2)


def size_error(pred_log: float, real_log: float) -> float:
    """Miss on the all-stock average move, as a share of the real move (at least 5%, so a tiny move is not judged on noise)."""
    pred, real = math.expm1(pred_log), math.expm1(real_log)
    return abs(pred - real) / max(abs(real), 0.05)


def grade(err: float) -> str:
    return "high" if err <= 0.25 else "medium" if err <= 0.5 else "low"


def card_base(spec: dict) -> dict:
    keys = ["code", "name", "kind", "event_type", "summary", "event", "commentary"]
    return {k: spec[k] for k in keys}


def sector_vs_market(daily: pd.DataFrame, group_of: dict, group: str) -> pd.Series:
    """Equal-weight daily index of one KRICS group divided by the equal-weight index of all stocks."""
    log_ret = np.log(daily.loc[RARITY_FROM:]).diff()
    members = [s for s in log_ret.columns if group_of.get(s) == group]
    return np.exp((log_ret[members].mean(axis=1) - log_ret.mean(axis=1)).cumsum())


def event_card(spec, levels, kr_coef, check: dict) -> dict:
    start, end = spec["baseline"]["start"], spec["baseline"]["end"]
    shock = card_shock(levels, start, end, kr_coef)
    numbers = {c: fmt_change(c, v) for c, v in shock.items()}
    vix, kospi = level_change(levels, "vix", start, end), level_change(levels, "kospi", start, end)
    numbers.update(vix=signed(100 * math.expm1(vix), 0) + "%", kospi=fmt_change("kospi", kospi))
    days = (pd.Timestamp(end) - pd.Timestamp(start)).days
    code = spec["rarity_factor"]
    text, top_pct = rarity(levels[code], days, level_change(levels, code, start, end), diff=code == "rate")
    card = card_base(spec) | {
        "rarity_text": text, "extremity_top_pct": top_pct, "baseline": spec["baseline"],
        "horizon_months": max(1, math.ceil(days / 30.44)), "shock": shock,
        "context": {"vix_change_pct": round(100 * math.expm1(vix)), "kospi_change_pct": round(100 * math.expm1(kospi), 1)},
        "causal_chain": [{"cause": c["cause"], "effect": fill(c["effect"], numbers)} for c in spec["causal_chain"]],
        "sector_effects": [], "confidence": grade(check["rel_err"]),
        "confidence_note": (
            f"이 사건 때 실제 업종 움직임에 사건 전 3년으로 잰 업종 베타를 곱해 무작위 10종목 마을의 피해를 재현해 보니, "
            f"오차가 보통 {check['port10_err_%p']:.1f}%p였어요(그때 전체 종목 평균 {signed(check['real_avg_%'], 0)}%)."
        ),
    }
    return card


def sector_effect(effect_spec, card, daily, group_of, group_name) -> dict:
    """Sector-only move in the card window: the group's median move minus everyone else's.

    The replay already plays this move; the check keeps a sector card's story honest.
    """
    move = window_move(daily, card["baseline"]["start"], card["baseline"]["end"])
    df = pd.DataFrame({"g": [group_of.get(s) for s in move.index], "resid": move.values}).dropna()
    inside, rest = df[df.g == effect_spec["group"]].resid, df[df.g != effect_spec["group"]].resid
    excess = float(inside.median() - rest.median())
    p = float(stats.ttest_ind(inside, rest, equal_var=False).pvalue)
    name = group_name[effect_spec["group"]]
    print(f"  {card['code']}: {name} {100 * math.expm1(excess):+.1f}% beyond the market (p={p:.1e}, n={len(inside)})")
    if p >= 0.001 or abs(excess) < 0.01 or (excess > 0) != (effect_spec["expect"] == "up"):
        raise SystemExit(f"{card['code']}: {name} effect is not clear enough to publish; fix analysis/card_specs.json")
    return {"sector": name, "log_return": round(excess, 4), "narrative": effect_spec["narrative"]}


def factor_cards(spec, levels, fac_m, F, chain, cell_of, groups, oos) -> list[dict]:
    """Tiers of one driver's adverse 3-month move. Stocks: 3-step beta chain (driver -> index -> cell -> stock).
    The other factors (display only) at their usual co-moves."""
    driver, direction = spec["driver"], spec["direction"]
    x = fac_m[driver].reindex(F.index)

    def co_move(y: pd.Series, move: float) -> float:
        ok = x.notna() & y.notna()
        return float(stats.linregress(x[ok], y[ok]).slope * move)

    # out of sample (check_beta_chain.py): miss on the all-stock average as a share of the real move (at least 5%)
    err = float(np.median(oos["avg_err_%p"].abs() / oos["real_avg_%"].abs().clip(lower=5)))
    x3 = x.rolling(FACTOR_HORIZON).sum().dropna()
    cards = []
    for tier, pct, label in TIERS:
        adverse = direction * x3
        move = direction * float(adverse.max() if pct == 100 else np.percentile(adverse, pct))
        shock = {}
        for f in FACTORS:
            # the driver itself moves by `move`; others by their usual co-move with it
            shock[f] = move if f == driver else co_move(F[f], move)
        co = {"vix": co_move(fac_m["vix"].reindex(F.index), move)}
        sectors, markets = chain_moves(chain, driver, move, cell_of, groups)
        co["kospi"] = markets["KOSPI"]
        text, top_pct = rarity(levels[driver], 91, move, diff=driver == "rate")
        others = ", ".join(
            f"{TEXT_LABELS[f]} {fmt_change(f, shock[f])}" for f in FACTORS if f != driver and fmt_change(f, shock[f])[0] in "+−"
        )
        cards.append({
            "code": f"{spec['family']}_{tier}", "name": f"{spec['name']} ({label})", "kind": "factor", "tier": tier,
            "event_type": "chronic", "summary": spec["summary"], "event": spec["event"], "commentary": spec["commentary"],
            "rarity_text": text, "extremity_top_pct": top_pct, "baseline": None, "horizon_months": FACTOR_HORIZON,
            "shock": {k: round(v, 6) for k, v in shock.items()},
            "sector_moves": {k: round(v, 6) for k, v in sectors.items()},
            "market_moves": {k: round(v, 6) for k, v in markets.items()},
            "context": {"kospi_change_pct": round(100 * math.expm1(co["kospi"]), 1), "vix_change_pct": round(100 * math.expm1(co["vix"]))},
            "causal_chain": [
                {"cause": f"석 달 동안 {spec['driver_label']} 변화 (2006년 이후 상위 {100 - pct}%)" if pct < 100
                 else f"석 달 동안 {spec['driver_label']} 변화 (2006년 이후 최악)", "effect": f"{spec['driver_label']} {fmt_change(driver, move)}"},
                {"cause": "과거에 이럴 때 평균적으로 함께 움직인 것", "effect": others},
                {"cause": f"{spec['driver_label']} 민감도로 본 한국 시장",
                 "effect": f"코스피 {fmt_change('kospi', markets['KOSPI'])}, 코스닥 {fmt_change('kospi', markets['KOSDAQ'])}"},
            ],
            "sector_effects": [], "confidence": grade(err),
            "confidence_note": (
                f"2015년까지 데이터로 만든 3단 베타(요인 → 코스피·코스닥 → 업종 → 종목)로 2016년 이후 "
                f"{spec['driver_label']} 하락이 컸던 {len(oos)}번의 석 달을 예측해 보니, "
                f"전체 종목 평균 움직임의 오차가 보통 실제 크기의 {err:.0%}였어요."
            ),
        })
    return cards


def add_sector_sentence(card: dict, group_name: dict) -> None:
    """Append which sectors move most in this card: the real moves for an event, the chain for a factor card."""
    hits = sorted(
        (math.expm1(v), group_name[k.split("|")[0]])
        for k, v in card["sector_moves"].items()
        if k.endswith("|ALL") and k.split("|")[0] in group_name and k.split("|")[0] != MARKET_GROUP
    )
    show = lambda pair: f"{pair[1]}({100 * pair[0]:+.0f}%)".replace("-", "−")
    worst, least = ("이 사건 때 가장 크게 다친 업종은", "가장 덜 다친 업종은") if card["kind"] != "factor" \
        else ("이 카드에서 가장 크게 다치는 업종은", "가장 덜 다치는 업종은")
    card["commentary"] += f" {worst} {show(hits[0])}·{show(hits[1])}, {least} {show(hits[-2])}·{show(hits[-1])}입니다."


# ---------- mentor method: sector replay (event cards), 3-step beta chain (factor cards) ----------

# code: (file, column, adverse direction, label)
DRIVERS = {
    "nasdaq": ("NASDAQCOM", "NASDAQCOM", -1, "나스닥"),
    "sox": ("SOX", "sox", -1, "필라델피아 반도체"),
    "oil": ("DCOILWTICO", "DCOILWTICO", -1, "유가"),
    "shanghai": ("SHANGHAI", "shanghai", -1, "상하이종합"),
    "usdkrw": ("DEXKOUS", "DEXKOUS", 1, "원/달러"),
}
INDEXES = {"KOSPI": ("KOSPI", "kospi"), "KOSDAQ": ("KOSDAQ", "kosdaq")}
MARKET_GROUP = "0010"  # app/krics/taxonomy.py MARKET_GROUP: its "cells" are the markets themselves
MIN_CELL = 5  # a group with fewer listed stocks than this in either market is one cell across both
TAIL = 0.025  # each card's top and bottom share of stock moves, pressed to the cut-off before any average
PRIOR_STOCKS = 5  # extra stocks at the card's all-stock move in every sector average
BETA_YEARS = 3
MIN_BETA_DAYS = 120
CHAIN_MIN_MONTHS = 24
CHAIN_OOS_PATH = OUTPUTS / "beta_chain_oos.csv"


def assign_cells(listing: pd.DataFrame, group_of: dict, symbols) -> tuple[dict, dict]:
    """market_of: KOSPI/KOSDAQ. cell_of: 'group|KOSPI', 'group|KOSDAQ', or 'group|ALL' for a small group."""
    market_of = {
        s: listing.at[s, "Market"] for s in symbols
        if s in listing.index and s in group_of and listing.at[s, "Market"] in INDEXES
    }
    size = Counter((group_of[s], m) for s, m in market_of.items())
    small = {g for g in set(group_of[s] for s in market_of) if min(size[g, m] for m in INDEXES) < MIN_CELL}
    cell_of = {s: f"{group_of[s]}|{'ALL' if group_of[s] in small else m}" for s, m in market_of.items()}
    return market_of, cell_of


def loo_cell_index(ret: pd.DataFrame, cell_of: dict) -> pd.DataFrame:
    """Each stock's cell index (equal weight) without the stock itself, same shape as ret."""
    cols = [s for s in ret.columns if s in cell_of]
    X = ret[cols]
    cells = pd.Series({s: cell_of[s] for s in cols})
    sums = X.T.groupby(cells).sum(min_count=1).T
    counts = X.notna().T.groupby(cells).sum().T
    S, N = sums[cells.values].set_axis(cols, axis=1), counts[cells.values].set_axis(cols, axis=1)
    others = N - X.notna()
    return ((S - X.fillna(0)) / others).where(others > 0)


def sector_betas(ret: pd.DataFrame, cell_of: dict) -> pd.Series:
    """Daily beta of each stock to its cell index without itself; 1.0 with fewer than MIN_BETA_DAYS shared days."""
    x = loo_cell_index(ret, cell_of)
    y = ret[x.columns]
    ok = x.notna() & y.notna()
    x, y = x.where(ok), y.where(ok)
    cov = (x * y).mean() - x.mean() * y.mean()
    var = (x * x).mean() - x.mean() ** 2
    return (cov / var).where(ok.sum() >= MIN_BETA_DAYS).fillna(1.0)


def monthly_residuals(stock_m: pd.DataFrame, beta: pd.Series, cell_of: dict) -> pd.DataFrame:
    """Monthly log move not explained by beta x own cell index (without the stock)."""
    index = loo_cell_index(stock_m, cell_of)
    return stock_m[index.columns] - index * beta.reindex(index.columns)


def market_cells(markets: dict) -> dict:
    """The market group's entries in sector_moves: a whole-market ETF's "sector" is the market it holds.

    KOSPI and KOSDAQ only. An average across both was the closer daily match for the KOSPI 200 ETFs,
    yet missed their real moves in the card windows by more (4.0 log points against 3.5, 2026-12-08).
    """
    return {f"{MARKET_GROUP}|{m}": markets[m] for m in INDEXES}


def etf_models(prices_path: Path, ret: pd.DataFrame, stock_m: pd.DataFrame, cell_of: dict, market_of: dict, group_name: dict, pool) -> dict:
    """Bundle entries for the domestic ETFs (market "ETF" in stock_sector_overrides.csv).

    Without an entry an ETF takes the whole-market move and single-stock noise. Its cell is whichever
    index of its group (KOSPI, KOSDAQ or both) its daily returns follow most closely. ETFs are not in
    cell_of, so they never move a cell average or a card.

    Beta is 1.0, not the daily beta the stocks get: a large-cap basket's daily beta to an equal-weight
    index runs 1.1 to 1.45, and over the 46 card windows that missed the real ETF moves by 5.0 log
    points on average against 4.3 for 1.0 (2026-12-08, 15 ETFs).
    """
    etfs = pd.read_csv(OVERRIDES_PATH, dtype=str)
    etfs = etfs[etfs["market"] == "ETF"].set_index("symbol")
    if etfs.empty:
        return {}
    if not prices_path.exists():
        raise SystemExit(f"ETF rows in {OVERRIDES_PATH.name} need prices: run fetch_kiwoom_prices.py --output {prices_path}")
    px = pd.read_csv(prices_path, dtype={"ticker": str}, parse_dates=["date"])
    px = px[(px["volume"] > 0) & (px["close"] > 0)].pivot(index="date", columns="ticker", values="close")
    etf_ret = np.log(px).diff()
    etf_m = np.log(px.groupby(px.index.to_period("M")).last()).diff()

    cells = pd.Series(cell_of)
    group_all = cells.str.split("|").str[0] + "|ALL"
    market = MARKET_GROUP + "|" + pd.Series(market_of).reindex(cells.index)

    def indexes(frame: pd.DataFrame) -> pd.DataFrame:
        """Equal-weight index per cell, per whole group ("<group>|ALL") and per market (the market group)."""
        both = pd.concat([frame.T.groupby(key).mean().T for key in (cells, group_all, market)], axis=1)
        return both.loc[:, ~both.columns.duplicated()]

    daily_idx = indexes(ret.loc[ret.index.max() - pd.DateOffset(years=BETA_YEARS):, cells.index])
    month_idx = indexes(stock_m[cells.index])
    out = {}
    for symbol, etf in etfs.iterrows():
        if symbol not in px:
            raise SystemExit(f"{symbol} {etf['name']}: no prices in {prices_path}")
        fits = []
        for cell in [c for c in daily_idx.columns if c.split("|")[0] == etf["group_code"]]:
            both = pd.concat([etf_ret[symbol], daily_idx[cell]], axis=1, keys=["y", "x"]).dropna()
            if len(both) >= MIN_BETA_DAYS:
                fits.append((both["y"].corr(both["x"]), cell))
        if not fits:
            raise SystemExit(f"{symbol} {etf['name']}: fewer than {MIN_BETA_DAYS} days shared with group {etf['group_code']}")
        corr, cell = max(fits)
        resid = (etf_m[symbol] - month_idx[cell]).reindex(pool)
        if resid.notna().sum() < MIN_MONTHS:
            raise SystemExit(f"{symbol} {etf['name']}: fewer than {MIN_MONTHS} months of prices")
        out[symbol] = stock_json(
            etf["name"], group_name[etf["group_code"]], cell, 1.0, resid.std(),
            (resid - resid.mean()).values if resid.notna().all() else None,
        )
        out[symbol]["etf"] = True
        print(f"  ETF {symbol} {etf['name']:<22} {cell:<12} daily corr {corr:.2f}  sigma {resid.std():.3f}  months {resid.notna().sum()}")
    return out


def window_move(daily: pd.DataFrame, start, end) -> pd.Series:
    """Log move of every stock that traded in [start, end], from the last close before start."""
    a, b = pd.Timestamp(start), pd.Timestamp(end)
    before, after = daily.loc[:a].ffill().iloc[-1], daily.loc[:b].ffill().iloc[-1]
    traded = daily.loc[a:b].notna().any()
    move = np.log(after / before)
    return move[traded & np.isfinite(move)]


def weighted_mean(values: dict, weights: Counter) -> float:
    total = sum(weights[k] for k in values)
    return sum(v * weights[k] for k, v in values.items()) / total


def press_tails(move: pd.Series) -> pd.Series:
    """Every stock move of one card, its top and bottom TAIL pressed to the cut-off (no stock dropped).

    In the 2022 tightening card three utilities that later turned out to be manipulated rose 64-171%
    and lifted the 12-stock sector to +19% (median +0.4%); pressed, they count as +47%.
    """
    return move.clip(move.quantile(TAIL), move.quantile(1 - TAIL))


def prior_mean(total, count, toward: float):
    """Mean of `count` moves summing to `total`, with PRIOR_STOCKS extra moves at `toward` (the market).

    Weight on the sector's own stocks: 2 -> 29%, 12 -> 71%, 155 -> 97%. Cells are split by today's
    listing, but an old event saw far fewer stocks: dot-com real estate was 2 stocks, one of them a
    textile maker then, and played +71% for all 31 of today's real-estate stocks.
    """
    return (total + PRIOR_STOCKS * toward) / (count + PRIOR_STOCKS)


def event_moves(move: pd.Series, cell_of: dict, market_of: dict, groups) -> tuple[dict, dict]:
    """Sector moves (per cell, 'group|ALL' and 'ALL') and market moves of one real window, equal weight,
    after press_tails; each sector mean leans on 'ALL' through prior_mean."""
    move = press_tails(move[[s for s in move.index if s in cell_of]])
    market = float(move.mean())
    group = move.groupby(lambda s: cell_of[s].split("|")[0]).agg(["sum", "size"])
    cell = move.groupby(lambda s: cell_of[s]).agg(["sum", "size"])
    sectors = {"ALL": market}
    for g in groups:
        sectors[f"{g}|ALL"] = float(prior_mean(group.at[g, "sum"], group.at[g, "size"], market)) if g in group.index else market
    for c in sorted(set(cell_of.values())):  # sorted: the same bundle text on every build
        g = c.split("|")[0]
        enough = c in cell.index and cell.at[c, "size"] >= MIN_CELL
        sectors[c] = float(prior_mean(cell.at[c, "sum"], cell.at[c, "size"], market)) if enough else sectors[f"{g}|ALL"]
    markets = {m: float(move[[s for s in move.index if market_of[s] == m]].mean()) for m in INDEXES}
    markets["ALL"] = sectors["ALL"]
    sectors.update(market_cells(markets))
    return sectors, markets


def chain_moves(chain: dict, driver: str, move: float, cell_of: dict, groups) -> tuple[dict, dict]:
    """Sector and market moves for a driver move: b1 (index) x b2 (cell) x move."""
    b1, b2 = chain["b1"], chain["b2"]
    count = Counter(cell_of.values())
    sectors = {}
    for c in count:
        # shortcut: a 'group|ALL' cell takes the KOSPI step; its KOSDAQ members are few by construction.
        m = "KOSPI" if c.endswith("|ALL") else c.split("|")[1]
        sectors[c] = b1[driver, m] * move * get(b2, (c, m), 1.0)
    for g in groups:
        if f"{g}|ALL" not in sectors:
            own = {c: v for c, v in sectors.items() if c.split("|")[0] == g}
            sectors[f"{g}|ALL"] = weighted_mean(own, count) if own else b1[driver, "KOSPI"] * move
    sectors["ALL"] = weighted_mean({c: sectors[c] for c in count}, count)
    markets = {m: b1[driver, m] * move for m in INDEXES}
    by_market = Counter(m for m in (c.split("|")[1] for c in cell_of.values()) if m in INDEXES)
    markets["ALL"] = weighted_mean(markets, by_market)
    sectors.update(market_cells(markets))
    return sectors, markets


def monthly(file: str, col: str) -> pd.Series:
    raw = pd.read_csv(FACTOR_DIR / f"{file}.csv")
    s = pd.Series(pd.to_numeric(raw[col], errors="coerce").values, index=pd.to_datetime(raw.iloc[:, 0])).dropna()
    s = s[s > 0]
    return np.log(s.groupby(s.index.to_period("M")).last()).diff()


def chain_ols(x: pd.Series, y: pd.Series):
    """slope, its variance, residual sd; NaN when too few months."""
    ok = x.notna() & y.notna()
    if ok.sum() < CHAIN_MIN_MONTHS:
        return np.nan, np.nan, np.nan
    r = stats.linregress(x[ok], y[ok])
    return r.slope, r.stderr ** 2, float((y[ok] - r.intercept - r.slope * x[ok]).std())


def fit_chain(stock_m, idx_m, drv_m, cell_of, lo, hi) -> dict:
    """Monthly OLS: b1 driver -> index, b2 index -> cell index, b3 cell (without the stock) -> stock (EB-shrunk to 1)."""
    S, I, D = stock_m.loc[lo:hi], idx_m.loc[lo:hi], drv_m.loc[lo:hi]
    b1, s1, b1_down = {}, {}, {}
    D3, I3 = D.rolling(FACTOR_HORIZON).sum(), I.rolling(FACTOR_HORIZON).sum()
    for d, (_, _, sign, _) in DRIVERS.items():
        worst = sign * D3[d] >= (sign * D3[d]).quantile(0.75)
        for m in I:
            b1[d, m], _, s1[d, m] = chain_ols(D[d], I[m])
            ok = worst & I3[m].notna()
            b1_down[d, m] = stats.linregress(D3[d][ok], I3[m][ok]).slope
    syms = [s for s in cell_of if s in S.columns]
    cells = pd.Series({s: cell_of[s] for s in syms})
    X = S[syms]
    sums = X.T.groupby(cells).sum(min_count=1).T
    cnts = X.notna().T.groupby(cells).sum().T
    cell_idx = sums / cnts.replace(0, np.nan)
    b2, s2 = {}, {}
    for c in cell_idx:
        for m in I:
            b2[c, m], _, s2[c, m] = chain_ols(I[m], cell_idx[c])
    b3, se3, s3 = {}, {}, {}
    for s in syms:
        c = cell_of[s]
        own = X[s]
        loo = ((sums[c] - own.fillna(0)) / (cnts[c] - own.notna())).where(cnts[c] - own.notna() > 0)
        b3[s], se3[s], s3[s] = chain_ols(loo, own)
    b3, se3, s3 = pd.Series(b3), pd.Series(se3), pd.Series(s3)
    ok = b3.notna()
    tau2 = max(float(b3[ok].var() - se3[ok].mean()), TAU_FLOOR)
    w = tau2 / (tau2 + se3)
    b3 = (w * b3 + (1 - w) * 1.0).fillna(1.0)
    s3 = s3.fillna(s3.median())
    return {"b1": b1, "b1_down": b1_down, "s1": s1, "b2": b2, "s2": s2, "b3": b3, "s3": s3}


def get(table: dict, key, default: float) -> float:
    value = table.get(key, default)
    return default if value is None or not np.isfinite(value) else float(value)


def chain_predict(ch, d, move, syms, cell_of, market_of, steps=3, down=False) -> pd.Series:
    b1 = ch["b1_down" if down else "b1"]
    out = {}
    for s in syms:
        c, m = cell_of[s], market_of[s]
        x = b1[d, m] * move
        if steps >= 2:
            x *= get(ch["b2"], (c, m), 1.0)
        if steps >= 3:
            x *= get(ch["b3"], s, 1.0)
        out[s] = x
    return pd.Series(out)


def replay_check(spec, daily, ret, stock_m, cell_of, rng) -> tuple[pd.DataFrame, dict]:
    """The event card replayed on its own event, honestly: each stock gets beta (3 years before the event,
    daily) x its cell's move in the event from the OTHER members, averaged the way event_moves does
    (press_tails, prior_mean). Graded against the real, unpressed moves on random 10-stock villages."""
    start, end = pd.Timestamp(spec["baseline"]["start"]), pd.Timestamp(spec["baseline"]["end"])
    move = window_move(daily, start, end)
    move = move[[s for s in move.index if s in cell_of]]
    pressed = press_tails(move)
    cells = move.index.map(cell_of)
    s_sum, s_n = pressed.groupby(cells).transform("sum"), pressed.groupby(cells).transform("size")
    loo = prior_mean(s_sum - pressed, s_n - 1, float(pressed.mean())).where(s_n > 1)
    pre = ret.loc[start - pd.DateOffset(years=BETA_YEARS):start - pd.Timedelta(days=1)]
    beta = sector_betas(pre, cell_of)
    pre_m = stock_m.loc[str((start - pd.DateOffset(years=BETA_YEARS)).to_period("M")):str(start.to_period("M") - 1)]
    sigma = monthly_residuals(pre_m, beta, cell_of).std().where(pre_m.notna().sum() >= MIN_MONTHS)
    T = max(1, math.ceil((end - start).days / 30.44))
    df = pd.DataFrame({
        "card": spec["code"], "cell": cells, "realized_log": move,
        "pred_log": beta.reindex(move.index).fillna(1.0) * loo,
        "noise_sd": sigma.reindex(move.index).fillna(sigma.median()) * math.sqrt(T),
    }).dropna()
    real, pred = np.expm1(df["realized_log"].values), np.expm1(df["pred_log"].values)
    errs = np.array([abs(real[p].mean() - pred[p].mean()) for p in (rng.choice(len(df), 10, replace=False) for _ in range(1000))])
    real_avg = float(real.mean())
    stats_row = {
        "card": spec["code"], "stocks": len(df), "real_avg_%": 100 * real_avg,
        "port10_err_%p": 100 * float(np.median(errs)), "port10_within10": float((errs <= 0.10).mean()),
        "stock_rho": stats.spearmanr(df["pred_log"], df["realized_log"]).statistic,
        "stock_in_90%_band": float(((df["realized_log"] - df["pred_log"]).abs() <= 1.645 * df["noise_sd"]).mean()),
        "rel_err": float(np.median(errs)) / max(abs(real_avg), 0.05),
    }
    return df.reset_index(names="symbol"), stats_row


# ---------- export ----------

def r(x, nd=4):
    return round(float(x), nd)


def stock_json(name, sector, cell, beta, sigma, resid=None):
    out = {"name": name, "sector": sector, "cell": cell, "beta": r(beta), "sigma": r(sigma)}
    if resid is not None:
        out["residuals"] = [r(v) for v in resid]
    return out


def dump(bundle: dict) -> str:
    """Cards and fallbacks indented, one stock per line: a PR diff shows which cards and stocks changed."""
    head = {k: v for k, v in bundle.items() if k not in ("residual_months", "stocks")}
    text = json.dumps(head, ensure_ascii=False, indent=2)[: -len("\n}")]
    stocks = ",\n".join(
        f"    {json.dumps(k)}: {json.dumps(v, ensure_ascii=False, separators=(',', ':'))}"
        for k, v in bundle["stocks"].items()
    )
    return f'{text},\n  "residual_months": {json.dumps(bundle["residual_months"])},\n  "stocks": {{\n{stocks}\n  }}\n}}\n'


def pre_event_rows(card, levels, fac_m, stock_m, daily, group_of) -> pd.DataFrame:
    """Predict the card window with betas estimated only from the 15 years before it."""
    start, end = pd.Timestamp(card["baseline"]["start"]), pd.Timestamp(card["baseline"]["end"])
    last = start.to_period("M") - 1  # strictly before the event
    F, fits, priors, kr_coef = estimate(stock_m, fac_m, group_of, str(last - PRE_EVENT_MONTHS + 1), str(last))
    shock = card_shock(levels, start, end, kr_coef)
    s = np.array([shock[c] for c in FACTORS])
    T = max(1, math.ceil((end - start).days / 30.44))
    before = daily.loc[:start].ffill().iloc[-1]
    after = daily.loc[:end].ffill().iloc[-1]
    traded = daily.loc[start:end].notna().any()
    rows = []
    for symbol, fit in fits.items():
        if not (traded.get(symbol, False) and np.isfinite(before.get(symbol, np.nan))):
            continue
        rows.append({
            "card": card["code"], "symbol": symbol, "group": group_of.get(symbol, "market"),
            "pred_log": float(fit["beta_post"] @ s),
            "realized_log": math.log(after[symbol] / before[symbol]),
            "beta_sd": math.sqrt(float(s @ fit["cov_post"] @ s)),
            "noise_sd": fit["sigma"] * math.sqrt(T),
        })
    return pd.DataFrame(rows)


def is_crash(card, levels, fac_m) -> bool:
    start, end = card["baseline"]["start"], card["baseline"]["end"]
    kospi = math.log(level_at(levels["kospi"], end) / level_at(levels["kospi"], start))
    months = max(1.0, (pd.Timestamp(end) - pd.Timestamp(start)).days / 30.44)
    return kospi / months <= fac_m.loc[FIT_START:, "kospi"].quantile(CRASH_QUANTILE)


def leave_one_out(moves: dict[str, tuple[float, float]]) -> dict[str, float]:
    """Each crash card's scale: realized ~ k * predicted average move over the OTHER crash cards.

    Least squares through the origin, k = sum(p r) / sum(p^2): big crashes weigh most, and a
    short event with a small predicted move cannot blow the scale up the way a plain ratio does.
    """
    scales = {}
    for code in moves:
        others = [pr for c, pr in moves.items() if c != code]
        k = sum(p * r for p, r in others) / sum(p * p for p, r in others) if others else 1.0
        scales[code] = round(max(1.0, float(k)), 3)
    return scales


def build(args) -> None:
    listing = pd.read_csv(args.listing, dtype={"Code": str}).set_index("Code")
    krics = pd.read_csv(KRICS_PATH, dtype={"symbol": str, "group_code": str}).set_index("symbol")
    group_of = krics["group_code"].to_dict()
    # The analysis venv runs Python 3.9, which cannot import app/ (PEP 604 types); read the names as text.
    taxonomy = (ROOT / "app" / "krics" / "taxonomy.py").read_text(encoding="utf-8")
    group_name = dict(re.findall(r'KricsEntry\("(\d{4})", 2, "([^"]+)"', taxonomy))
    levels = load_factor_levels()
    fac_m = monthly_changes(levels)
    stock_m, daily = load_stocks(args.daily, list(listing.index))
    last_full = (pd.Timestamp(daily.index.max()).to_period("M") - 1)
    specs = json.loads(SPECS_PATH.read_text(encoding="utf-8"))
    dated = specs["events"] + specs["sector_events"]

    if args.backtest:
        # The factor model's pre-event backtest, kept as the benchmark compare_sector_replay.py reads.
        rows = {spec["code"]: pre_event_rows(spec, levels, fac_m, stock_m, daily, group_of) for spec in dated}
        crash = [spec["code"] for spec in dated if is_crash(spec, levels, fac_m)]
        moves = {code: (rows[code]["pred_log"].mean(), rows[code]["realized_log"].mean()) for code in crash}
        backtest(dated, leave_one_out(moves), rows)
        return

    market_of, cell_of = assign_cells(listing, group_of, stock_m.columns)
    groups = sorted(set(group_of[s] for s in cell_of))
    ret = np.log(daily).diff()

    # Event and sector cards replayed on their own event, without each stock's own move: confidence.
    checks, frames = {}, []
    for spec in dated:
        # seeded per card, so adding a card never moves another card's grade
        rng = np.random.default_rng(list(spec["code"].encode()))
        df, row = replay_check(spec, daily, ret, stock_m, cell_of, rng)
        frames.append(df)
        checks[spec["code"]] = row
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    pd.concat(frames).to_csv(OUTPUTS / "replay_check_stocks.csv", index=False)
    table = pd.DataFrame(list(checks.values())).set_index("card")
    table.to_csv(OUTPUTS / "replay_check.csv")
    with pd.option_context("display.float_format", "{:.2f}".format, "display.width", 220):
        print(table)

    # Stocks: beta to its own cell over the last BETA_YEARS (daily); noise = monthly residuals against the cell.
    beta = sector_betas(ret.loc[daily.index.max() - pd.DateOffset(years=BETA_YEARS):], cell_of)
    resid = monthly_residuals(stock_m.loc[:str(last_full)], beta, cell_of).iloc[-RESIDUAL_MONTHS:]
    pool = resid.index
    sigma = resid.std().where(resid.notna().sum() >= MIN_MONTHS)
    sigma = sigma.fillna(sigma.median())
    stocks = {}
    for symbol in sorted(cell_of):
        r = resid[symbol]
        name = listing.loc[symbol, "Name"] if symbol in listing.index else symbol
        stocks[symbol] = stock_json(
            name, group_name.get(group_of[symbol]), cell_of[symbol], beta[symbol], sigma[symbol],
            (r - r.mean()).values if r.notna().all() else None,
        )
    etfs = etf_models(args.etf_prices, ret, stock_m, cell_of, market_of, group_name, pool)
    stocks.update(etfs)  # after the stocks, so a PR diff shows them as one block
    members = {}
    for symbol in cell_of:
        members.setdefault(group_of[symbol], []).append(symbol)
    sector_fallbacks = {
        g: stock_json(f"{group_name[g]} 평균", group_name[g], f"{g}|ALL", 1.0, sigma[syms].median())
        for g, syms in members.items()
    }

    window = fac_m.loc[FIT_START:str(last_full)]
    kr, a, b = kr_regression(window)
    F = window[MACRO].assign(kr=kr).dropna()
    kr_coef = (a, b)

    cards = []
    for spec in dated:
        card = event_card(spec, levels, kr_coef, checks[spec["code"]])
        sectors, markets = event_moves(window_move(daily, spec["baseline"]["start"], spec["baseline"]["end"]), cell_of, market_of, groups)
        card["sector_moves"] = {k: round(v, 6) for k, v in sectors.items()}
        card["market_moves"] = {k: round(v, 6) for k, v in markets.items()}
        if spec["kind"] == "sector":
            card["sector_effects"] = [sector_effect(e, card, daily, group_of, group_name) for e in spec["sector_effects"]]
            measured = ", ".join(
                f"{e['sector']} {fmt_change('x', e['log_return'])} (시장 평균보다 따로)" for e in card["sector_effects"]
            )
            for step in card["causal_chain"]:
                step["effect"] = fill(step["effect"], {"sector": measured})
            # rarity of a sector card: how often its group fell this far behind the market
            group = spec["sector_effects"][0]["group"]
            relative = sector_vs_market(daily, group_of, group)
            move = level_change(pd.DataFrame({"x": relative}), "x", spec["baseline"]["start"], spec["baseline"]["end"])
            card["rarity_text"], card["extremity_top_pct"] = rarity(relative, (pd.Timestamp(spec["baseline"]["end"]) - pd.Timestamp(spec["baseline"]["start"])).days, move)
            card["rarity_text"] = f"{group_name[group]} 업종이 시장보다 이만큼 {'뒤처진' if move < 0 else '앞선'} 건 {card['rarity_text']}"
        cards.append(card)

    drv_m = pd.DataFrame({d: monthly(f, c) for d, (f, c, _, _) in DRIVERS.items()})
    idx_m = pd.DataFrame({m: monthly(f, c) for m, (f, c) in INDEXES.items()})
    chain = fit_chain(stock_m, idx_m, drv_m, cell_of, FIT_START, str(last_full))
    oos = pd.read_csv(CHAIN_OOS_PATH)
    oos = oos[oos["method"] == "chain3"]
    for spec in specs["factor_cards"]:
        cards.extend(factor_cards(spec, levels, fac_m, F, chain, cell_of, groups, oos[oos["driver"] == spec["driver"]]))
    # Only cards the method reproduces well enough are published (team decision 2026-12-07).
    dropped = [card["code"] for card in cards if card["confidence"] == "low"]
    cards = [card for card in cards if card["confidence"] != "low"]
    print("not published (confidence low):", dropped)
    for card in cards:
        add_sector_sentence(card, group_name)
        for text in [card["commentary"]] + [step["effect"] for step in card["causal_chain"]]:
            if "{" in text:
                raise SystemExit(f"{card['code']}: unfilled placeholder in card text: {text}")

    bundle = json.loads(BUNDLE_PATH.read_text(encoding="utf-8"))  # factors and params are kept
    bundle.update(
        analysis_version=f"trackit-{last_full}",
        notes=(
            f"build_stress_bundle.py, 기준 {last_full}. 주가: trackit daily(수정주가, 거래량 0인 날 제외, 현재 상장 종목만이라 "
            "생존자 편향 있음). 업종 = KRICS 중분류 × 시장(코스피·코스닥, 한 시장에 5종목 미만이면 합침), 동일가중. "
            "사건·업종 카드: 그 기간 실제 업종 움직임(sector_moves)을 재생. 카드마다 종목 움직임의 위아래 "
            f"{100 * TAIL:g}%는 경계값으로 누르고, 업종 평균에는 그 카드의 전체 평균만큼 움직인 가상 종목 {PRIOR_STOCKS}개를 "
            "더해 종목이 적은 업종이 한두 종목에 끌려가지 않게 함. 요인 카드: 요인 → 코스피·코스닥 → 업종 "
            f"월간 베타({FIT_START}~). 종목: 최근 {BETA_YEARS}년 일간 수익률로 잰 자기 업종(자신 제외) 베타, 흔들림은 업종 대비 "
            f"월간 잔차(최근 {RESIDUAL_MONTHS}개월 전부 있는 종목만, 나머지는 σ√T 정규분포). "
            f"ETF {len(etfs)}개(etf: true): 국내 섹터·시장 ETF, 키움 수정주가, 자기 KRICS 중분류 지수(시장 ETF는 0010: 코스피 또는 코스닥 종목 평균)를 베타 1.0으로 따르고 흔들림은 그 지수 대비 월간 잔차(업종 평균에는 넣지 않음). 요인 표시값: FRED DGS10·NASDAQCOM·"
            "DEXKOUS·DCOILWTICO·VIXCLS, 코스피·코스닥(야후), 상하이종합(야후). 카드 문구·기간은 analysis/card_specs.json, 숫자는 모두 데이터에서 계산."
        ),
        residual_months=[str(p) for p in pool],
        stocks=stocks,
        sector_fallbacks=sector_fallbacks,
        market_fallback=stock_json("시장 평균", None, "ALL", 1.0, sigma.median()),
        cards=cards,
    )
    args.out.write_text(dump(bundle), encoding="utf-8")

    with_resid = sum("residuals" in s for s in stocks.values())
    print(f"{args.out}: {len(stocks)} stocks ({with_resid} with residuals), {len(sector_fallbacks)} group fallbacks, {len(cards)} cards")
    print("stock beta quantiles:", beta.reindex(list(cell_of)).quantile([0, 0.01, 0.25, 0.5, 0.75, 0.99, 1]).round(2).to_dict())
    for card in cards:
        print(f"  {card['code']:<22} {card['kind']:<6} {card['confidence']:<6} {card['rarity_text']:<10} "
              f"코스피 {card['context']['kospi_change_pct']:+.1f}%  종목 평균 {100 * math.expm1(card['sector_moves']['ALL']):+.1f}%")


# ---------- backtest ----------

def backtest(dated, scales, rows) -> None:
    """Factor part only: a sector card's sector move is measured in the same window, so it is not tested here."""
    frames, summary = [], []
    for spec in dated:
        df = rows[spec["code"]]
        scale = scales.get(spec["code"], 1.0)
        df = df.assign(crash_scale=scale, pred_log=df["pred_log"] * scale)
        sd = np.sqrt((scale * df["beta_sd"]) ** 2 + df["noise_sd"] ** 2)
        frames.append(df)
        by_group = df.groupby("group")[["pred_log", "realized_log"]].median()
        naive = df["realized_log"].mean()  # benchmark: everyone falls by the average
        summary.append({
            "card": spec["code"], "kind": spec["kind"], "stocks": len(df), "crash_scale": scale,
            "spearman_stock": stats.spearmanr(df["pred_log"], df["realized_log"]).statistic,
            "spearman_group": stats.spearmanr(by_group["pred_log"], by_group["realized_log"]).statistic,
            "pred_median_%": 100 * np.expm1(df["pred_log"].median()),
            "real_median_%": 100 * np.expm1(df["realized_log"].median()),
            "size_err": size_error(df["pred_log"].mean(), df["realized_log"].mean()),
            "bias": (df["realized_log"] - df["pred_log"]).mean(),
            "mae_model": (df["pred_log"] - df["realized_log"]).abs().mean(),
            "mae_naive": (naive - df["realized_log"]).abs().mean(),
            "in_90%_band": ((df["realized_log"] - df["pred_log"]).abs() <= 1.645 * sd).mean(),
        })
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    pd.concat(frames).to_csv(OUTPUTS / "stress_backtest_stocks.csv", index=False)
    table = pd.DataFrame(summary).set_index("card")
    table.to_csv(OUTPUTS / "stress_backtest_summary.csv")
    with pd.option_context("display.float_format", "{:.2f}".format, "display.width", 220, "display.max_columns", 20):
        print(table)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--daily", type=Path, required=True)
    parser.add_argument("--listing", type=Path, required=True)
    parser.add_argument("--etf-prices", type=Path, default=ETF_PRICES_PATH)
    parser.add_argument("--out", type=Path, default=BUNDLE_PATH)
    parser.add_argument("--backtest", action="store_true")
    build(parser.parse_args())


if __name__ == "__main__":
    main()
