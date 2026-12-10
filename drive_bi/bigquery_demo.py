"""Alimente un bac à sable BigQuery et compare deux plans sur données fictives."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from .benchmark import END_DATE, START_DATE
from .fixtures import PRODUCTS, demo_batches


PURPOSE = "carrefour_drive_demo"
SCHEMA = {
    "raw_orders": (
        ("event_id", "STRING"), ("line_id", "STRING"), ("store", "STRING"), ("sku", "STRING"),
        ("ordered_at", "TIMESTAMP"), ("recorded_at", "TIMESTAMP"), ("ordered_units", "INT64"),
        ("picked_units", "INT64"), ("substituted_units", "INT64"), ("promotion", "INT64"),
    ),
    "raw_stocks": (
        ("event_id", "STRING"), ("store", "STRING"), ("sku", "STRING"),
        ("stock_at", "TIMESTAMP"), ("available_units", "INT64"),
    ),
    "raw_products": (("sku", "STRING"), ("label", "STRING"), ("category", "STRING"), ("price_cents", "INT64")),
}


def _validate_identifiers(project, dataset):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise ValueError("Indiquez un identifiant de projet Google Cloud explicite.")
    if not re.fullmatch(r"demo_carrefour_drive_[a-z][a-z0-9_]{0,40}", dataset):
        raise ValueError("Utilisez un dataset dédié nommé demo_carrefour_drive_<suffixe>.")


def fixture_records(scenario="incident"):
    batches = demo_batches()
    keys = ["baseline", "incident"]
    if scenario != "incident":
        keys.append(scenario)
    return {
        "raw_orders": [row for key in keys for row in batches[key].orders],
        "raw_stocks": [row for key in keys for row in batches[key].stocks],
        "raw_products": [dict(zip(("sku", "label", "category", "price_cents"), row, strict=True)) for row in PRODUCTS],
    }


def export_fixtures(output: Path, scenario: str):
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in fixture_records(scenario).items():
        path = output / f"{name}.jsonl"
        with path.open("w", encoding="utf-8") as file:
            for row in rows:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{path.name} · {len(rows)} lignes")


def _dataset(bigquery, client, project, name, location, *, create=False):
    reference = f"{project}.{name}"
    if create:
        target = bigquery.Dataset(reference)
        target.location = location
        target.labels = {"purpose": PURPOSE}
        target.default_table_expiration_ms = 24 * 60 * 60 * 1000
        client.create_dataset(target, exists_ok=True)
    found = client.get_dataset(reference)
    if found.labels.get("purpose") != PURPOSE or found.location.upper() != location.upper():
        raise ValueError("Le dataset existe sans le marquage de démonstration attendu ou dans une autre région.")
    return reference


def seed(bigquery, client, args):
    dataset = _dataset(bigquery, client, args.project, args.dataset, args.location, create=True)
    result = {}
    for table, records in fixture_records(args.scenario).items():
        schema = [bigquery.SchemaField(field, dtype, mode="REQUIRED") for field, dtype in SCHEMA[table]]
        config = bigquery.LoadJobConfig(
            schema=schema, write_disposition=bigquery.WriteDisposition.WRITE_EMPTY,
            labels={"app": PURPOSE, "step": "seed"},
        )
        job = client.load_table_from_json(records, f"{dataset}.{table}", job_config=config, location=args.location)
        job.result()
        result[table] = job.output_rows
    print(json.dumps({"dataset": dataset, "source_rows": result}, indent=2))


def seed_benchmark(bigquery, client, args):
    if not 3600 <= args.rows <= 5_000_000:
        raise ValueError("Choisir de 3 600 à 5 000 000 lignes pour la mesure.")
    dataset = _dataset(bigquery, client, args.project, args.dataset, args.location, create=True)
    query = f"""
        CREATE TABLE `{dataset}.benchmark_flat`
        AS WITH grid AS (
            SELECT first * 1000 + second AS i
            FROM UNNEST(GENERATE_ARRAY(0, {args.rows // 1000})) first,
                 UNNEST(GENERATE_ARRAY(0, 999)) second
            WHERE first * 1000 + second < {args.rows}
        ),
        lines AS (
            SELECT i, DATE_ADD(DATE '2026-07-01', INTERVAL MOD(i, 180) DAY) AS event_date,
                   CONCAT('D', CAST(MOD(DIV(i,180),4)+1 AS STRING)) AS store,
                   1 + ABS(MOD(FARM_FINGERPRINT(CAST(i AS STRING)),21)) AS ordered_units,
                   49 + ABS(MOD(FARM_FINGERPRINT(CAST(i * 181 + 3 AS STRING)),5000)) AS unit_price_cents
            FROM grid
        )
        SELECT event_date, store, ordered_units, unit_price_cents,
               ordered_units - IF(MOD(i,11) = 0 AND ordered_units > 1, 1, 0) AS picked_units
        FROM lines
    """
    mirror = f"""
        CREATE TABLE `{dataset}.benchmark_partitioned`
        PARTITION BY event_date CLUSTER BY store
        OPTIONS (require_partition_filter = true)
        AS SELECT * FROM `{dataset}.benchmark_flat`
    """
    remaining = args.max_bytes_billed
    for name, statement in (("flat", query), ("partitioned", mirror)):
        if remaining <= 0:
            raise RuntimeError("Le budget de préparation est épuisé.")
        config = bigquery.QueryJobConfig(
            maximum_bytes_billed=remaining, use_query_cache=False, labels={"app": PURPOSE, "step": f"seed_{name}"}
        )
        job = client.query(statement, job_config=config, location=args.location)
        job.result()
        consumed = job.total_bytes_billed
        if consumed is None:
            raise RuntimeError("La préparation a renvoyé un job sans facturation mesurable.")
        remaining -= consumed
        print(f"{name} · {consumed} octets facturés pour la préparation")


def query_benchmark(bigquery, client, dataset, location, cap, execute):
    plans = {
        label: f"""
            SELECT event_date, store, COUNT(*) AS line_count, SUM(ordered_units) AS ordered_units,
                   SUM(picked_units) AS picked_units, SUM(picked_units * unit_price_cents) AS picked_value_cents
            FROM `{dataset}.benchmark_{label}`
            WHERE event_date BETWEEN DATE '{START_DATE}' AND DATE '{END_DATE}'
            GROUP BY event_date, store ORDER BY event_date, store
        """ for label in ("flat", "partitioned")
    }
    estimates = {}
    for label, sql in plans.items():
        config = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)
        job = client.query(sql, job_config=config, location=location)
        if job.total_bytes_processed is None:
            raise RuntimeError("Le dry-run ne donne pas une estimation exploitable.")
        estimates[label] = job.total_bytes_processed
    if not execute:
        return {"mode": "dry_run", "estimated_bytes_processed": estimates,
                "max_bytes_billed": cap, "note": "Estimation uniquement. Aucune mesure de facturation."}
    if sum(estimates.values()) > cap:
        raise RuntimeError("La somme des estimations dépasse l'enveloppe d'octets déclarée.")
    observations, rows = {}, {}
    remaining = cap
    for label, sql in plans.items():
        if remaining <= 0:
            raise RuntimeError("Le budget d'octets facturés est épuisé.")
        config = bigquery.QueryJobConfig(
            maximum_bytes_billed=remaining, use_query_cache=False,
            labels={"app": PURPOSE, "step": "benchmark", "variant": label},
        )
        job = client.query(sql, job_config=config, location=location)
        rows[label] = [tuple(row.values()) for row in job.result()]
        if job.total_bytes_billed is None or job.total_bytes_processed is None:
            raise RuntimeError("Ce job n'expose pas l'ensemble des statistiques de consommation requises.")
        remaining -= job.total_bytes_billed
        observations[label] = {
            "job_id": job.job_id, "total_bytes_processed": job.total_bytes_processed,
            "total_bytes_billed": job.total_bytes_billed, "slot_ms": job.slot_millis,
            "duration_ms": round((job.ended - job.started).total_seconds() * 1000) if job.ended and job.started else None,
        }
    if rows["flat"] != rows["partitioned"]:
        raise RuntimeError("Les résultats métier divergent : la comparaison n'est pas valide.")
    digest = hashlib.sha256(json.dumps(rows["flat"], default=str).encode()).hexdigest()
    return {"mode": "executed", "same_results": True, "business_rows": len(rows["flat"]),
            "result_sha256": digest, "estimated_bytes_processed": estimates,
            "measured": observations, "max_bytes_billed": cap,
            "note": "Les octets facturés ne constituent pas une facture en euros."}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", help="Projet Google Cloud cible explicite")
    parser.add_argument("--dataset", help="Dataset de démonstration dédié")
    parser.add_argument("--location", default="EU")
    parser.add_argument("--max-bytes-billed", type=int, default=128 * (1024 ** 2))
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="Préparer des JSONL pour Cloud Storage sans appel réseau")
    export.add_argument("--scenario", choices=["incident", "reprise", "invalide"], default="incident")
    export.add_argument("--output", type=Path, required=True)
    raw = commands.add_parser("seed", help="Charger le scénario en BigQuery sans écraser d'anciennes tables")
    raw.add_argument("--scenario", choices=["incident", "reprise", "invalide"], default="incident")
    bench_seed = commands.add_parser("seed-benchmark", help="Créer les deux tables du benchmark")
    bench_seed.add_argument("--rows", type=int, default=360_000)
    measure = commands.add_parser("benchmark", help="Dry-run, ou mesure réelle avec --execute")
    measure.add_argument("--execute", action="store_true")
    measure.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "export":
        return export_fixtures(args.output, args.scenario)
    if not args.project or not args.dataset or args.max_bytes_billed <= 0:
        parser.error("Pour une opération Cloud, indiquer --project, --dataset et un budget d'octets positif.")
    _validate_identifiers(args.project, args.dataset)
    from google.cloud import bigquery

    client = bigquery.Client(project=args.project, location=args.location)
    if args.command == "seed":
        seed(bigquery, client, args)
    elif args.command == "seed-benchmark":
        seed_benchmark(bigquery, client, args)
    else:
        dataset = _dataset(bigquery, client, args.project, args.dataset, args.location)
        output = query_benchmark(bigquery, client, dataset, args.location, args.max_bytes_billed, args.execute)
        encoded = json.dumps(output, indent=2, ensure_ascii=False)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(encoded + "\n", encoding="utf-8")
        print(encoded)


if __name__ == "__main__":
    main()
