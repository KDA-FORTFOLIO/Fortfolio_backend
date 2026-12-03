"""Validate a bundle and print point-estimate impacts per card.

    python -m app.stress [path/to/stress_bundle.json]

Use it before opening a PR that changes the bundle: the table should match the
notebook's point estimates (noise and layer 3 excluded).
"""

import sys

import numpy as np

from app.stress.bundle import DEFAULT_BUNDLE_PATH, load_bundle


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else str(DEFAULT_BUNDLE_PATH)
    bundle = load_bundle(path)
    print(f"OK {bundle.analysis_version}: {len(bundle.cards)} cards, {len(bundle.stocks)} stocks, "
          f"{len(bundle.residual_months)} residual months")
    missing = [s for s, m in bundle.stocks.items() if m.residuals is None]
    if missing:
        print(f"  no residuals (normal noise used): {', '.join(missing)}")
    if bundle.market_fallback is None:
        print("  no market_fallback: holdings outside the bundle get no impact")
    codes = bundle.factor_codes
    for card in bundle.cards:
        shock = np.array([card.shock[c] for c in codes])
        print(f"\n[{card.code}] {card.name}  T={card.horizon_months}")
        rows = sorted(
            ((np.expm1(np.array([m.betas[c] for c in codes]) @ shock), m.name) for m in bundle.stocks.values())
        )
        for impact, name in rows:
            print(f"  {name:<12} {impact:+.1%}")


if __name__ == "__main__":
    main()
