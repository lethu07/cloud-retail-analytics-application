# upload the 3 dataset to the database using sqlalchemy

import os
import pandas as pd
from sqlalchemy import create_engine


def main():
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        raise RuntimeError("DATABASE_URL is not set.")

    engine = create_engine(db_url, fast_executemany=True)

    households = pd.read_csv("../400_households.csv")
    transactions = pd.read_csv("../filtered_transactions.csv")
    products = pd.read_csv("../400_products.csv")

    for df in (households, transactions, products):
        df.columns = df.columns.str.strip()
        df.replace({"null": None, "NULL": None, "": None}, inplace=True)

    households.to_sql("households", con=engine, schema="dbo", if_exists="replace", index=False)
    transactions.to_sql("transactions", con=engine, schema="dbo", if_exists="replace", index=False)
    products.to_sql("products", con=engine, schema="dbo", if_exists="replace", index=False)

    print("Upload complete.")


if __name__ == "__main__":
    main()