"""Vérifie l'équivalence des agrégats et mesure un partitionnement Parquet avec DuckDB."""

import argparse
import hashlib
import json
import statistics
import time
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory


START_DATE = date(2026, 11, 25)
END_DATE = date(2026, 12, 1)


def _literal(path):
    return "'" + Path(path).as_posix().replace("'", "''") + "'"


def run(rows=360_000, rounds=5, output=None):
    if not 3600 <= rows <= 5_000_000 or not 1 <= rounds <= 30:
        raise ValueError("Choisir de 3 600 à 5 000 000 lignes et de 1 à 30 répétitions.")
    try:
        import duckdb
    except ImportError as exc:
        raise SystemExit("Installer l'extension facultative : python -m pip install duckdb") from exc

    with TemporaryDirectory() as folder, duckdb.connect() as conn:
        root = Path(folder)
        conn.execute("SET threads=1")
        conn.execute(
            """
            CREATE TABLE demo AS WITH inputs AS (
                SELECT i, DATE '2026-07-01' + CAST(i % 180 AS INTEGER) AS event_date,
                       CONCAT('D', CAST((i // 180) % 4 + 1 AS VARCHAR)) AS store,
                       CAST(hash(i) % 21 + 1 AS INTEGER) AS ordered_units,
                       CAST(hash(i * 181 + 3) % 5000 + 49 AS INTEGER) AS unit_price_cents
                FROM range(?) n(i)
            )
            SELECT event_date, store, ordered_units, unit_price_cents,
                   ordered_units - CAST(i % 11 = 0 AND ordered_units > 1 AS INTEGER) AS picked_units
            FROM inputs
            """, [rows])
        full = root / "flat.parquet"
        partitions = root / "hive"
        conn.execute(f"COPY demo TO {_literal(full)} (FORMAT PARQUET, COMPRESSION ZSTD)")
        conn.execute(f"COPY demo TO {_literal(partitions)} (FORMAT PARQUET, COMPRESSION ZSTD, PARTITION_BY (event_date))")
        sources = {
            "fichier_unique": f"read_parquet({_literal(full)})",
            "partitions_jour": f"read_parquet({_literal(partitions / '*' / '*.parquet')}, hive_partitioning = true)",
        }
        outputs, measured, plans = {}, {}, {}
        for key, source in sources.items():
            query = f"""
                SELECT event_date, store, COUNT(*) AS line_count, SUM(ordered_units) AS ordered_units,
                       SUM(picked_units) AS picked_units, SUM(picked_units * unit_price_cents) AS picked_value_cents
                FROM {source}
                WHERE event_date BETWEEN DATE '{START_DATE}' AND DATE '{END_DATE}'
                GROUP BY event_date, store ORDER BY event_date, store
            """
            outputs[key] = conn.execute(query).fetchall()
            timings = []
            for _ in range(rounds):
                start = time.perf_counter_ns()
                conn.execute(query).fetchall()
                timings.append((time.perf_counter_ns() - start) / 1_000_000)
            measured[key] = round(statistics.median(timings), 3)
            plans[key] = conn.execute("EXPLAIN ANALYZE " + query).fetchone()[1].replace(root.as_posix(), "[repertoire]")
        if outputs["fichier_unique"] != outputs["partitions_jour"]:
            raise RuntimeError("Les résultats métier de référence et optimisés divergent.")
        files = list(partitions.glob("*/*.parquet"))
        eligible = [
            path for path in files if START_DATE <= date.fromisoformat(path.parent.name.split("=")[1]) <= END_DATE
        ]
        if not (len(files) == 180 and len(eligible) == 7):
            raise RuntimeError("Le partitionnement produit des fichiers inattendus.")
        digest = hashlib.sha256(json.dumps(outputs["fichier_unique"], default=str).encode()).hexdigest()
        report = {
            "engine": f"DuckDB {duckdb.__version__}", "rows_loaded": rows,
            "filters": {"from": str(START_DATE), "to": str(END_DATE)}, "rounds_after_warmup": rounds,
            "same_results": True, "business_rows": len(outputs["fichier_unique"]), "result_sha256": digest,
            "flat": {"fichiers_eligibles": 1, "taille_compressee_octets": full.stat().st_size,
                     "latence_mediane_ms": measured["fichier_unique"]},
            "partitioned": {"fichiers_total": len(files), "fichiers_eligibles": len(eligible),
                            "taille_compressee_octets_eligibles": sum(path.stat().st_size for path in eligible),
                            "latence_mediane_ms": measured["partitions_jour"]},
            "note": "La taille des fichiers éligibles n'est pas le nombre d'octets lus ni un coût BigQuery. "
                    "Les latences locales sont indicatives et peuvent favoriser le fichier unique.",
        }
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for name, plan in plans.items():
            output.with_name(f"plan_{name}.txt").write_text(plan, encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=360_000)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.rows, args.rounds, args.output), indent=2, ensure_ascii=False))
