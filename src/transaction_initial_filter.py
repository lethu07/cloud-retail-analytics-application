"""Validate all original datasets; optionally export eligible transactions to a NEW file."""
import argparse
import csv
from pathlib import Path
try:
    from .retail_data import SCHEMAS, ValidationError, validate_datasets
except ImportError:
    from retail_data import SCHEMAS, ValidationError, validate_datasets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Path(__file__).resolve().parents[1] / "The_Complete_Retail_Journey_Sample")
    parser.add_argument("--output", type=Path, help="New output CSV; existing files are never overwritten")
    args = parser.parse_args()
    try:
        data = validate_datasets(args.data_dir / "400_households.csv", args.data_dir / "400_transactions.csv", args.data_dir / "400_products.csv")
    except ValidationError as exc:
        parser.exit(1, str(exc) + "\n" + exc.counts.summary() + "\n")
    print(data.counts.summary())
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=SCHEMAS["transactions"])
            writer.writeheader()
            writer.writerows(data.transactions)
        print(f"Created {args.output}; original datasets unchanged.")


if __name__ == "__main__":
    main()
