"""Collect a timestamped, read-only Pocket Option DEMO asset/payout snapshot."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.pocket_option_catalog import PocketOptionCatalog


async def collect():
    return await PocketOptionCatalog().fetch()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="artifacts/pocket-option-catalog")
    args = parser.parse_args()

    catalog = asyncio.run(collect())
    output = Path(args.output_dir)
    output.mkdir(parents=True, exist_ok=True)
    json_path = output / "pocket_option_catalog.json"
    csv_path = output / "pocket_option_catalog.csv"

    json_path.write_text(json.dumps(catalog, indent=2), encoding="utf-8")
    fields = [
        "symbol", "name", "market", "asset_type", "is_active", "sdk_model_compatible",
        "sdk_symbol_declared", "payout_percent", "payout_verified", "payout_source",
        "retrieved_at", "source_scheduled_at",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(catalog["assets"])

    print("SPECTRA-AI POCKET OPTION DEMO CATALOGUE")
    print(f"Retrieved at: {catalog['retrieved_at']}")
    print(f"Assets: {catalog['summary']['total_assets']}")
    print(f"NORMAL: {catalog['summary']['normal_assets']}")
    print(f"OTC: {catalog['summary']['otc_assets']}")
    print(f"SDK model-compatible assets: {catalog['summary']['sdk_model_compatible_assets']}")
    print(f"Statically declared SDK symbols: {catalog['summary']['sdk_declared_assets']}")
    print(f"Active model-compatible assets: {sum(row['is_active'] and row['sdk_model_compatible'] for row in catalog['assets'])}")
    print(f"Verified payouts: {catalog['summary']['assets_with_verified_payout']}")
    print(f"JSON: {json_path}")
    print(f"CSV: {csv_path}")
    print("Account mode: DEMO")
    print("Research only: true")
    print("Trading enabled: false")
    print("No orders were placed.")
    if not catalog["assets"]:
        raise SystemExit("No active assets returned; refusing to treat the catalogue as usable.")


if __name__ == "__main__":
    main()
