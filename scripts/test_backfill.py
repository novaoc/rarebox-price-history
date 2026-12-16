import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ingest


class BackfillTest(unittest.TestCase):
    def test_fills_historical_days_without_repricing_existing_observations(self):
        before = [[100, 3.25], [108, 8.0], [115, 13.0]]
        actual = ingest.merge_backfill(before, [[103, 5], [100, 80], [108, 25]], 150)
        self.assertEqual(actual, [[100, 3.25], [103, 5], [108, 8.0], [115, 13.0]])

    def test_adds_only_one_point_per_empty_older_week(self):
        before = [[100, 2], [115, 7]]
        incoming = [[105, 20], [108, 5], [111, 6], [116, 8], [102, 50]]
        self.assertEqual(ingest.merge_backfill(before, incoming, 300),
                         [[100, 2], [111, 6], [115, 7]])

    def test_flush_is_idempotent_and_never_rolls_back_freshness(self):
        with tempfile.TemporaryDirectory() as d, patch.object(ingest, "DATA", Path(d)):
            p = Path(d) / "pokemon" / "base1.json"
            updated = "2026-12-15"
            before, middle, after = [ingest.day_num(dt.date.fromisoformat(s))
                                     for s in ("2026-09-15","2026-10-08","2026-11-01")]
            ingest.save_json(p, {"schema":1, "updated":updated,
                                 "cards":{"1":{"holofoil":[[before, 5], [after, 7]]}}})
            patch_data = {("pokemon","base1"): {"1":{"holofoil":[[middle, 6], [after, 99]]}}}
            ingest.flush(patch_data, dt.date(2026, 10, 8), backfill=True)
            result = ingest.load_json(p, {})
            self.assertEqual(result["updated"], updated)
            self.assertEqual(result["cards"]["1"]["holofoil"], [[before, 5], [middle, 6], [after, 7]])
            ingest.flush(patch_data, dt.date(2026, 10, 8), backfill=True)
            self.assertEqual(ingest.load_json(p, {}), result)


if __name__ == "__main__":
    unittest.main()
