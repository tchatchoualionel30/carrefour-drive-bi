"""Rejoue le pipeline sur un entrepôt temporaire et exporte les preuves de recette."""

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from . import Warehouse, demo_batches
from .fixtures import INCIDENT_DATE


def run(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory() as folder:
        warehouse = Warehouse(Path(folder) / "rehearsal.sqlite3")
        batches = demo_batches()
        baseline = warehouse.publish(batches["baseline"])
        incident = warehouse.publish(batches["incident"])
        before = warehouse.incidents(start=INCIDENT_DATE)
        invalid = warehouse.publish(batches["invalide"])
        retained = before == warehouse.incidents(start=INCIDENT_DATE)
        correction = warehouse.publish(batches["reprise"])
        after = warehouse.incidents(start=INCIDENT_DATE)
        replay = warehouse.publish(batches["reprise"])
        if not (baseline["rows"] == 1040 and incident["rows"] == correction["rows"] == 1048
                and invalid["status"] == "blocked" and retained and replay["replayed"]):
            raise RuntimeError("Échec des assertions de recette.")
        expected = {"D01": "rupture", "D02": "flux_perime", "D03": "ecart_stock", "D04": "stock_inconnu"}
        if {row["store"]: row["state"] for row in before} != expected:
            raise RuntimeError("Les incidents du scénario ne correspondent pas aux attendus.")
        for name, rows in (("avant_reprise.csv", before), ("apres_reprise.csv", after), ("indicateurs.csv", warehouse.kpis())):
            with (output / name).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys(), delimiter=";")
                writer.writeheader()
                writer.writerows(rows)
    summary = {"baseline": baseline, "incident": incident, "invalide": invalid, "reprise": correction,
               "replay": replay, "publication_conservee": retained, "incidents_promotion": expected}
    encoded = json.dumps(summary, indent=2, ensure_ascii=False)
    (output / "recette.json").write_text(encoded + "\n", encoding="utf-8")
    print(encoded)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("runtime/recette"))
    run(parser.parse_args().output)
