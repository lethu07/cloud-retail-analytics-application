#  filter transactions dataset to only include the last seven days of transaction data for each of the following five months: August, September, October, November, and December

import pandas as pd

transactions = pd.read_csv("400_transactions.csv")

# Strip leading/trailing whitespace from column names
transactions.columns = transactions.columns.str.strip()

# Look for a date column like 'PURCHASE_' or 'DATE'
date_col = next(
    (c for c in transactions.columns if c.lower().rstrip("_") in {"date", "purchase"}),
    None,
)

if date_col:
    parsed_date = pd.to_datetime(transactions[date_col], errors="coerce")
    target_months = {8, 9, 10, 11, 12}
    last_day_of_month = parsed_date.dt.days_in_month
    mask = parsed_date.dt.month.isin(target_months) & (
        parsed_date.dt.day >= (last_day_of_month - 6)
    )
    filtered_transactions = transactions[mask]
else:
    raise KeyError(f"Could not find date/purchase column in: {list(transactions.columns)}")

filtered_transactions.to_csv("filtered_transactions.csv", index=False)
print(f"Using column '{date_col}' -> Saved {len(filtered_transactions)} rows to filtered_transactions.csv")