import tempfile
import unittest
from pathlib import Path

from drive_bi import Batch, Warehouse, demo_batches
from drive_bi.fixtures import INCIDENT_DATE


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "drive.sqlite3"
        self.warehouse = Warehouse(self.path)
        self.batches = demo_batches()

    def publish_promotion(self):
        self.warehouse.publish(self.batches["baseline"])
        return self.warehouse.publish(self.batches["incident"])

    def test_exact_replay_does_not_duplicate_lines_or_history(self):
        initial = self.publish_promotion()
        replay = self.warehouse.publish(self.batches["incident"])
        self.assertEqual((initial["version"], initial["rows"]), (2, 1048))
        self.assertTrue(replay["replayed"])
        self.assertEqual((replay["version"], replay["rows"], len(self.warehouse.history())), (2, 1048, 2))
        self.assertEqual(initial["issues"][0]["rule"], "DOUBLON_IDENTIQUE")

    def test_distinguishes_four_states_without_using_future_stock(self):
        self.publish_promotion()
        rows = self.warehouse.incidents(start=INCIDENT_DATE)
        by_store = {row["store"]: row for row in rows}
        self.assertEqual({key: row["state"] for key, row in by_store.items()}, {
            "D01": "rupture", "D02": "flux_perime", "D03": "ecart_stock", "D04": "stock_inconnu",
        })
        promo = self.batches["incident"]
        row = dict(promo.stocks[0], event_id="stock-futur-D04", store="D04",
                   stock_at="2026-11-28T10:01:00+00:00", available_units=0)
        self.warehouse.publish(Batch("future", "Futur", "", (), (row,)))
        self.assertEqual(self.warehouse.incidents(store="D04", start=INCIDENT_DATE)[0]["state"], "stock_inconnu")

    def test_bad_batch_is_audited_and_holds_published_data(self):
        self.publish_promotion()
        before = self.warehouse.kpis()
        blocked = Warehouse(self.path).publish(self.batches["invalide"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual({item["rule"] for item in blocked["issues"]}, {"DOUBLON_CONFLICTUEL", "QUANTITES", "HORODATAGE"})
        self.assertEqual(self.warehouse.active_version(), 2)
        self.assertEqual(self.warehouse.kpis(), before)
        self.assertEqual(self.warehouse.history()[0]["version"], 2)

    def test_late_revision_recomputes_order_and_stock(self):
        self.publish_promotion()
        corrected = self.warehouse.publish(self.batches["reprise"])
        self.assertEqual((corrected["version"], corrected["rows"]), (3, 1048))
        rows = self.warehouse.incidents(start=INCIDENT_DATE, category="Frais", store="D02")
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["state"], rows[0]["unfulfilled_units"], rows[0]["event_id"]),
                         ("rupture", 6, "PROMO-D02-F01-v2"))
        row = self.warehouse.kpis(start=INCIDENT_DATE, store="D02", category="Frais")[0]
        self.assertAlmostEqual(row["fill_rate"], 22 / 28)
        self.assertAlmostEqual(row["original_fill_rate"], 18 / 28)

    def test_mixed_known_and_conflicting_updates_are_atomic(self):
        self.publish_promotion()
        valid = self.batches["reprise"]
        conflict = dict(self.batches["incident"].orders[0], event_id="another-id", picked_units=1)
        combined = Batch("test-conflict", "Mixte", "", valid.orders + (conflict,), valid.stocks)
        outcome = self.warehouse.publish(combined)
        self.assertEqual(outcome["status"], "blocked")
        self.assertIn("VERSION_AMBIGUE", [item["rule"] for item in outcome["issues"]])
        self.assertEqual(self.warehouse.incidents(start=INCIDENT_DATE, category="Frais", store="D02")[0]["state"],
                         "flux_perime")
        self.assertEqual(self.warehouse.publish(valid)["version"], 3)

    def test_bad_reference_unknown_timezone_and_negative_stock_block_first_batch(self):
        source = self.batches["baseline"]
        malformed = Batch("bad", "Avant publication", "", (
            dict(source.orders[0], sku="unknown"),
            dict(source.orders[1], recorded_at="2026-11-02T10:00:00"),
        ), (dict(source.stocks[0], available_units=-1),))
        outcome = self.warehouse.publish(malformed)
        self.assertEqual(outcome["status"], "blocked")
        self.assertFalse(self.warehouse.has_publish())
        self.assertEqual(self.warehouse.kpis(), [])
        self.assertEqual({item["rule"] for item in outcome["issues"]}, {"REFERENTIEL", "HORODATAGE", "QUANTITES"})

    def test_empty_batch_does_not_publish(self):
        result = self.warehouse.publish(Batch("empty", "Vide", "", (), ()))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["issues"][0]["rule"], "LOT_VIDE")


if __name__ == "__main__":
    unittest.main()
