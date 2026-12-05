"""Validate original CSVs and atomically load a local or explicitly configured DB."""
import argparse
import os
from pathlib import Path
from sqlalchemy import create_engine
try:
    from .retail_data import ValidationError, validate_datasets
    from .retail_store import normalize_database_url, replace_datasets
except ImportError:
    from retail_data import ValidationError, validate_datasets
    from retail_store import normalize_database_url, replace_datasets

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "The_Complete_Retail_Journey_Sample")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", "sqlite:///" + str(ROOT / "instance" / "users.db")))
    args = parser.parse_args()
    try:
        data = validate_datasets(args.data_dir / "400_households.csv", args.data_dir / "400_transactions.csv", args.data_dir / "400_products.csv")
    except ValidationError as exc:
        parser.exit(1, str(exc) + "\n" + exc.counts.summary() + "\nNo replacement committed.\n")
    print(data.counts.summary())
    url = normalize_database_url(args.database_url)
    if url == "sqlite:///" + str(ROOT / "instance" / "users.db"):
        (ROOT / "instance").mkdir(exist_ok=True)
    engine = create_engine(url)
    try:
        replace_datasets(engine, data)
    except Exception as exc:
        parser.exit(1, f"Retail replacement failed ({type(exc).__name__}). No retail changes committed. Verify schema and database configuration.\n")
    finally:
        engine.dispose()
    print(f"Loaded {len(data.households):,} households, {len(data.products):,} products, {len(data.transactions):,} transactions. User accounts preserved.")


if __name__ == "__main__":
    main()
