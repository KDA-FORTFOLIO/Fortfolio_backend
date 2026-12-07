"""Validate a bundle and print point-estimate impacts per card.

    python -m app.stress [path/to/stress_bundle.json]

Use it before opening a PR that changes the bundle: the table should match the
notebook's point estimates (noise excluded).
"""

import sys

import numpy as np

from app.stress.bundle import DEFAULT_BUNDLE_PATH, load_bundle


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else str(DEFAULT_BUNDLE_PATH)
    bundle = load_bundle(path)
    print(f"OK {bundle.analysis_version}: {len(bundle.cards)} cards, {len(bundle.stocks)} stocks, "
          f"{len(bundle.residual_months)} residual months")
    missing = sum(m.residuals is None for m in bundle.stocks.values())
    print(f"  {missing} stocks without residuals (normal noise used), {len(bundle.sector_fallbacks)} sector fallbacks")
    if bundle.market_fallback is None:
        print("  no market_fallback: holdings outside the bundle get no impact")
    for card in bundle.cards:
        print(f"\n[{card.code}] {card.name}  T={card.horizon_months}")
        rows = sorted((np.expm1(m.beta * card.sector_moves[m.cell]), m.name) for m in bundle.stocks.values())
        print(f"  median {rows[len(rows) // 2][0]:+.1%}")
        for impact, name in rows[:5] + rows[-5:]:
            print(f"  {name:<12} {impact:+.1%}")


if __name__ == "__main__":
    main()
