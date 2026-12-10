"""Exporte la dernière version validée dans un format importable dans les outils BI."""

import argparse
import csv
from io import StringIO
from pathlib import Path

from drive_bi import Warehouse, demo_batches


KPI_COLUMNS = (
    "date", "store", "category", "ordered_units", "picked_units", "substituted_units",
    "unfulfilled_units", "fill_rate", "stockout_lines", "stale_lines", "suspect_lines", "unknown_lines",
)
INCIDENT_COLUMNS = (
    "date", "store", "category", "sku", "product", "state", "stock", "freshness_minutes",
    "order_line", "ordered_units", "picked_units", "substituted_units", "unfulfilled_units",
    "promotion", "ordered_at", "recorded_at", "stock_at",
)


def csv_bytes(rows, columns):
    content = StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return content.getvalue().encode("utf-8-sig")


def kpis_csv(rows):
    return csv_bytes(rows, KPI_COLUMNS)


def incidents_csv(rows):
    return csv_bytes(rows, INCIDENT_COLUMNS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="runtime/drive.sqlite3")
    parser.add_argument("--out", type=Path, default=Path("runtime/exports"))
    parser.add_argument("--avec-incident", action="store_true", help="Joue les données fictives du scénario promotion.")
    args = parser.parse_args()
    warehouse = Warehouse(args.db)
    batches = demo_batches()
    if not warehouse.has_publish():
        warehouse.publish(batches["baseline"])
    if args.avec_incident:
        warehouse.publish(batches["incident"])
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "drive_kpis.csv").write_bytes(kpis_csv(warehouse.kpis()))
    (args.out / "drive_incidents.csv").write_bytes(incidents_csv(warehouse.incidents()))
    print(f"Exports BI écrits dans {args.out}")


if __name__ == "__main__":
    main()
