"""Three-step beta chain for factor cards, checked out of sample.

    analysis/.venv/bin/python analysis/scripts/check_beta_chain.py \
        --daily ~/Desktop/trackit/data/daily --listing ~/Desktop/trackit/data/listing.csv

A factor move reaches a stock only through the market:
    index  (KOSPI or KOSDAQ, the stock's market) = b1 x factor move
    sector (KRICS group within that market, equal weight) = b2 x index move
    stock  = b3 x sector move
All betas are monthly OLS. b3 uses the sector index without the stock itself and is shrunk
toward 1 (empirical Bayes). A group with fewer than 5 listed stocks in either market is one
cell across both (build_stress_bundle.assign_cells, which also holds the chain functions). "down" b1 is fitted only on the quarters when the factor moved
most adversely (its worst 25% of 3-month moves).

Test: betas from 2006-2015 only. Every 2016+ 3-month window in which the factor really moved
past its training 75th percentile (one per episode) is predicted from the factor's ACTUAL
move in that window and compared with realized stock moves. Methods:
* chain1  index step only (every stock in a market moves alike)
* chain2  index + sector (b3 = 1)
* chain3  all three steps
* chain3_down  chain3 with the "down" b1
* factor5 the current 5-factor model, other factors at their usual co-moves with this one
Writes analysis/outputs/beta_chain_oos.csv (per window and method) and
analysis/outputs/beta_chain_cards.csv (what each card does, betas from 2006 to the last month).
"""

from __future__ import annotations

import argparse
import importlib.util
import re
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "analysis" / "data" / "raw" / "factors"
OUT = ROOT / "analysis" / "outputs"
spec = importlib.util.spec_from_file_location("bsb", Path(__file__).with_name("build_stress_bundle.py"))
bsb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bsb)

DRIVERS, INDEXES, MIN_CELL = bsb.DRIVERS, bsb.INDEXES, bsb.MIN_CELL
monthly, fit_chain, get, chain_predict = bsb.monthly, bsb.fit_chain, bsb.get, bsb.chain_predict
TRAIN = ("2006-01", "2015-12")
H = bsb.FACTOR_HORIZON  # months
TIERS = [("약함", 75), ("보통", 90), ("강함", 95), ("극단", 100)]
METHODS = ["chain1", "chain2", "chain3", "chain3_down", "factor5"]
rng = np.random.default_rng(0)


def chain_sd(ch, d, syms, cell_of, market_of, weights) -> float:
    """Log-return sd of a weighted holding over H months: market, sector and stock noise."""
    common_m, common_c, own = {}, {}, 0.0
    for s, w in zip(syms, weights):
        c, m = cell_of[s], market_of[s]
        b2, b3 = get(ch["b2"], (c, m), 1.0), get(ch["b3"], s, 1.0)
        common_m[m] = common_m.get(m, 0.0) + w * b3 * b2
        common_c[c, m] = common_c.get((c, m), 0.0) + w * b3
        own += (w * get(ch["s3"], s, 0.1)) ** 2
    var = sum(ch["s1"][d, m] ** 2 * v ** 2 for m, v in common_m.items())
    var += sum(get(ch["s2"], k, 0.05) ** 2 * v ** 2 for k, v in common_c.items())
    return float(np.sqrt(H * (var + own)))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--daily", type=Path, required=True)
    parser.add_argument("--listing", type=Path, required=True)
    args = parser.parse_args()
    listing = pd.read_csv(args.listing, dtype={"Code": str}).set_index("Code")
    group_of = pd.read_csv(bsb.KRICS_PATH, dtype={"symbol": str, "group_code": str}).set_index("symbol")["group_code"].to_dict()
    taxonomy = (ROOT / "app" / "krics" / "taxonomy.py").read_text(encoding="utf-8")
    group_name = dict(re.findall(r'KricsEntry\("(\d{4})", 2, "([^"]+)"', taxonomy))

    stock_m, _ = bsb.load_stocks(args.daily, list(listing.index))
    drv_m = pd.DataFrame({d: monthly(f, c) for d, (f, c, _, _) in DRIVERS.items()})
    idx_m = pd.DataFrame({m: monthly(f, c) for m, (f, c) in INDEXES.items()})
    last = idx_m.dropna().index.max()
    stock_m, drv_m, idx_m = stock_m.loc["2006-01":str(last)], drv_m.loc["2006-01":str(last)], idx_m.loc["2006-01":str(last)]

    market_of, cell_of = bsb.assign_cells(listing, group_of, stock_m.columns)
    syms = list(cell_of)

    # ---------- out of sample ----------
    ch = fit_chain(stock_m, idx_m, drv_m, cell_of, *TRAIN)
    levels = bsb.load_factor_levels()
    fac_m = bsb.monthly_changes(levels)
    F, fits, _, _ = bsb.estimate(stock_m, fac_m, group_of, *TRAIN)
    print("level-1 betas 2006-2015 (normal / down):",
          {f"{d}>{m}": (round(ch["b1"][d, m], 2), round(ch["b1_down"][d, m], 2)) for d in DRIVERS for m in INDEXES})

    real3 = stock_m.rolling(H, min_periods=H).sum()
    D3, I3 = drv_m.rolling(H).sum(), idx_m.rolling(H).sum()
    rows = []
    for d, (_, _, sign, label) in DRIVERS.items():
        thr = (sign * D3[d].loc[TRAIN[0]:TRAIN[1]]).quantile(0.75)
        months = D3[d].loc["2016-01":][(sign * D3[d].loc["2016-01":]) >= thr].index
        keep = []
        for m in months:
            if not keep or (m - keep[-1]).n >= H:
                keep.append(m)
        x = drv_m[d].reindex(F.index)
        co = {}
        for f in bsb.FACTORS:
            ok = x.notna() & F[f].notna()
            co[f] = stats.linregress(x[ok], F[f][ok]).slope
        for t in keep:
            move = float(D3[d][t])
            r = real3.loc[t, syms].dropna()
            if len(r) < 200:
                continue
            idx = r.index
            preds = {
                "chain1": chain_predict(ch, d, move, idx, cell_of, market_of, steps=1),
                "chain2": chain_predict(ch, d, move, idx, cell_of, market_of, steps=2),
                "chain3": chain_predict(ch, d, move, idx, cell_of, market_of, steps=3),
                "chain3_down": chain_predict(ch, d, move, idx, cell_of, market_of, steps=3, down=True),
            }
            shock = np.array([co[f] * move for f in bsb.FACTORS])
            preds["factor5"] = pd.Series({s: float(fits[s]["beta_post"] @ shock) if s in fits else np.nan for s in idx})
            cells = pd.Series({s: cell_of[s] for s in idx})
            pools = [cells.index[cells == c] for c in cells.unique() if (cells == c).sum() >= 10]
            real_pct = np.expm1(r)
            for method, p in preds.items():
                p = p.reindex(idx)
                ok = p.notna()
                pp, rr = np.expm1(p[ok]), real_pct[ok]
                g = pd.DataFrame({"p": p[ok], "r": r[ok], "g": [group_of[s] for s in p[ok].index]}).groupby("g").median()
                rand = [abs(rr[pick].mean() - pp[pick].mean()) for pick in (rng.choice(pp.index, 10, replace=False) for _ in range(500))]
                same = []
                for pool in pools:
                    valid = [s for s in pool if ok[s]]
                    if len(valid) < 10:
                        continue
                    for _ in range(50):
                        pick = rng.choice(valid, 10, replace=False)
                        same.append(abs(rr[pick].mean() - pp[pick].mean()))
                row = {"driver": d, "month": str(t), "move_%": 100 * np.expm1(move), "kospi_%": 100 * np.expm1(I3["KOSPI"][t]),
                       "method": method, "stock_rho": stats.spearmanr(p[ok], r[ok]).statistic,
                       "sector_rho": stats.spearmanr(g["p"], g["r"]).statistic,
                       "avg_err_%p": 100 * (rr.mean() - pp.mean()), "real_avg_%": 100 * rr.mean(),
                       "port10_err_%p": 100 * np.median(rand), "port10_within10": np.mean(np.array(rand) <= 0.10),
                       "sector10_err_%p": 100 * np.median(same) if same else np.nan}
                if method == "chain3":
                    sd_i = pd.Series({s: chain_sd(ch, d, [s], cell_of, market_of, [1.0]) for s in p[ok].index})
                    row["stock_in_90"] = float(((r[ok] - p[ok]).abs() <= 1.645 * sd_i).mean())
                    hits = []
                    for _ in range(300):
                        pick = rng.choice(p[ok].index, 10, replace=False)
                        sd = chain_sd(ch, d, list(pick), cell_of, market_of, [0.1] * 10)
                        hits.append(abs(r[pick].mean() - p[pick].mean()) <= 1.645 * sd)
                    row["port10_in_90"] = float(np.mean(hits))
                    for m in INDEXES:
                        row[f"{m}_err_%p"] = 100 * (np.expm1(I3[m][t]) - np.expm1(ch["b1"][d, m] * move))
                rows.append(row)
        print("done", label, len(keep), "windows")
    T = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    T.to_csv(OUT / "beta_chain_oos.csv", index=False)
    cols = ["stock_rho", "sector_rho", "port10_err_%p", "port10_within10", "sector10_err_%p"]
    T["abs_avg_err"] = T["avg_err_%p"].abs()
    with pd.option_context("display.width", 250, "display.max_columns", 30, "display.float_format", "{:.2f}".format):
        print("\n== all windows, mean over windows ==")
        print(T.groupby("method")[cols + ["abs_avg_err"]].mean().reindex(METHODS))
        print("\n== by driver (port10 error %p / sector rho) ==")
        print(T.pivot_table(index="driver", columns="method", values="port10_err_%p").reindex(columns=METHODS))
        print(T.pivot_table(index="driver", columns="method", values="sector_rho").reindex(columns=METHODS))
        c3 = T[T.method == "chain3"]
        print("\n== chain3 ranges and index step ==")
        print(c3.groupby("driver")[["stock_in_90", "port10_in_90", "KOSPI_err_%p", "KOSDAQ_err_%p"]]
              .agg(lambda s: s.abs().mean() if s.name.endswith("%p") else s.mean()))

    # ---------- the cards, betas from 2006 to the last month ----------
    full = fit_chain(stock_m, idx_m, drv_m, cell_of, "2006-01", str(last))
    D3 = drv_m.rolling(H).sum()
    card_rows = []
    for d, (_, _, sign, label) in DRIVERS.items():
        adverse = (sign * D3[d]).dropna()
        for tier, pct in TIERS:
            move = sign * float(adverse.max() if pct == 100 else np.percentile(adverse, pct))
            down = False  # the "down" betas ranked sectors a little better but missed the size more (see the OOS table)
            p = np.expm1(chain_predict(full, d, move, syms, cell_of, market_of, steps=3, down=down))
            b1 = full["b1_down" if down else "b1"]
            by_group = p.groupby(pd.Series({s: group_name.get(group_of[s], group_of[s]) for s in syms})).median().sort_values()
            card_rows.append({
                "card": f"{label} ({tier})", "factor_move_%": 100 * np.expm1(move),
                "KOSPI_%": 100 * np.expm1(b1[d, "KOSPI"] * move), "KOSDAQ_%": 100 * np.expm1(b1[d, "KOSDAQ"] * move),
                "median_stock_%": 100 * p.median(), "semis_%": 100 * by_group.get("반도체 및 디스플레이", np.nan),
                "worst": ", ".join(f"{k} {100 * v:+.1f}%" for k, v in by_group.head(2).items()),
                "least": ", ".join(f"{k} {100 * v:+.1f}%" for k, v in by_group.tail(2).items()),
            })
    C = pd.DataFrame(card_rows)
    C.to_csv(OUT / "beta_chain_cards.csv", index=False)
    with pd.option_context("display.width", 250, "display.max_columns", 30, "display.max_colwidth", 60, "display.float_format", "{:.1f}".format):
        print("\n== cards (2006 to now) ==")
        print(C.to_string(index=False))


if __name__ == "__main__":
    main()
