"""Explicit, transactional CSV import. Does not create assets or modify EDMP's baseline."""

import argparse
import csv
from pathlib import Path

from .models import FeatureRow


def load_csv(connection, path: Path) -> int:
    with path.open(newline="") as handle:
        rows = [
            FeatureRow.model_validate({k: None if v == "" else v for k, v in row.items()})
            for row in csv.DictReader(handle)
        ]
    columns = list(FeatureRow.model_fields)
    # All SQL identifiers below come from the static model, never the CSV header.
    insert_columns = ["asset_id"] + [c for c in columns if c != "symbol"]
    update_columns = [c for c in columns if c.startswith("sentiment_")]
    statement = (
        f"INSERT INTO analytics.sentiment_features ({','.join(insert_columns)}) "
        f"VALUES ({','.join(['%s'] * len(insert_columns))}) "
        "ON CONFLICT (asset_id, trading_date, as_of, window_hours, scorer) DO UPDATE SET "
        + ",".join(f"{c}=EXCLUDED.{c}" for c in update_columns)
    )
    with connection.transaction():
        with connection.cursor() as cursor:
            cursor.execute("SELECT symbol, asset_id FROM staging.assets")
            assets = dict(cursor.fetchall())
            unknown = {row.symbol for row in rows} - assets.keys()
            if unknown:
                raise ValueError(f"Unknown EDMP symbols: {sorted(unknown)}")
            for row in rows:
                values = row.model_dump()
                cursor.execute(
                    statement, [assets[row.symbol]] + [values[c] for c in columns if c != "symbol"]
                )
    return len(rows)


def main():
    import os

    import psycopg

    parser = argparse.ArgumentParser(
        description="Load feature CSV after applying sql/001_sentiment.sql"
    )
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    # libpq defaults work too; keep connection secrets out of command history.
    with psycopg.connect(os.environ.get("DATABASE_URL", "dbname=edmp_engine")) as connection:
        count = load_csv(connection, args.csv)
    print(f"Loaded {count} sentiment snapshots")


if __name__ == "__main__":
    main()
